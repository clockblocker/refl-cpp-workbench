"""Hardened disposable loopback-only harness for running qbittorrent-nox safely.

Defense-in-depth isolation enforced from process startup through shutdown:
  1. Linux network namespace isolation (CLONE_NEWNET via libc unshare + lo up),
     removing all non-loopback interfaces and routes for this process and all
     spawned children without any host-wide changes.
  2. Hardened pre-launch qBittorrent.conf disabling GeoIP (including legacy
     Connection\\ResolvePeerCountries=false), hostname lookups, DHT/PeX/LSD,
     UPnP/NAT-PMP, DynDNS, RSS, MailNotification, AutoRun, STUN, DHT bootstrap
     nodes, and binding both BitTorrent and WebUI strictly to 127.0.0.1 / lo.
  3. Continuous startup-through-shutdown /proc/<pid>/fd + /proc/<pid>/net/*
     socket auditor that records all observed sockets and raises RuntimeError
     if any non-loopback remote endpoint or non-loopback bound address appears.
"""

from __future__ import annotations

import ctypes
import hashlib
import ipaddress
import os
import pathlib
import shutil
import socket
import struct
import subprocess
import tempfile
import threading
import time
from typing import Any

import requests

if not __debug__:
    raise RuntimeError("The live tests require Python assertions. Remove -O and PYTHONOPTIMIZE.")

CLONE_NEWNET = 0x40000000
_NETNS_LOCK = threading.Lock()


def _list_netns_interfaces() -> list[str]:
    """List network interfaces in the calling thread's actual Linux network namespace."""
    out = subprocess.check_output(["ip", "-o", "link", "show"], text=True)
    return sorted(
        line.split(":")[1].strip().split("@")[0]
        for line in out.splitlines()
        if ":" in line
    )


def ensure_loopback_netns() -> dict[str, Any]:
    """Isolate the calling thread (and its spawned children) into a private loopback-only Linux netns.

    Always inspects the calling thread's live network namespace via `ip -o link show`
    (never stale `/sys/class/net` or a process-global boolean cache, since Linux
    `unshare(CLONE_NEWNET)` is per-thread). Makes zero host-wide changes and fails
    closed if loopback-only network isolation cannot be established.
    """
    with _NETNS_LOCK:
        ifaces = _list_netns_interfaces()
        if ifaces == ["lo"]:
            # Already inside an isolated loopback-only network namespace on this thread.
            subprocess.run(["ip", "link", "set", "lo", "up"], check=True)
            return {"mode": "loopback_netns", "interfaces": ifaces}

        libc = ctypes.CDLL(None, use_errno=True)
        rc = libc.unshare(CLONE_NEWNET)
        if rc != 0:
            err = ctypes.get_errno()
            raise RuntimeError(
                f"Failed to enter private loopback-only network namespace (unshare CLONE_NEWNET errno={err}: {os.strerror(err)}). "
                "Refusing to launch qbittorrent-nox without enforced loopback isolation."
            )

        # Bring loopback interface up inside the new private namespace.
        subprocess.run(["ip", "link", "set", "lo", "up"], check=True)
        ns_ifaces = _list_netns_interfaces()
        if ns_ifaces != ["lo"]:
            raise RuntimeError(f"Expected only ['lo'] in isolated netns, got {ns_ifaces}")

        return {"mode": "CLONE_NEWNET", "interfaces": ns_ifaces}


def _decode_proc_addr(hex_addr: str, ipv6: bool) -> tuple[str, int]:
    addr_hex, port_hex = hex_addr.split(":")
    port = int(port_hex, 16)
    raw = bytes.fromhex(addr_hex)
    if not ipv6:
        # /proc/net/tcp stores IPv4 in host byte order (little-endian on x86_64).
        ip_bytes = struct.pack("!I", struct.unpack("=I", raw)[0])
        return socket.inet_ntop(socket.AF_INET, ip_bytes), port
    # /proc/net/tcp6 stores four 32-bit words in host byte order.
    words = struct.unpack("=4I", raw)
    ip_bytes = struct.pack("!4I", *words)
    return socket.inet_ntop(socket.AF_INET6, ip_bytes), port


def _is_loopback_or_unspecified(ip_str: str) -> tuple[bool, bool]:
    """Return (is_loopback, is_unspecified)."""
    addr = ipaddress.ip_address(ip_str)
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    return addr.is_loopback, addr.is_unspecified


def inspect_pid_sockets(pid: int) -> list[dict[str, Any]]:
    """Return all TCP/UDP sockets currently open by `pid` via /proc/<pid>/fd & net/*."""
    inodes: set[str] = set()
    fd_dir = pathlib.Path(f"/proc/{pid}/fd")
    try:
        for entry in fd_dir.iterdir():
            try:
                target = os.readlink(entry)
            except OSError:
                continue
            if target.startswith("socket:[") and target.endswith("]"):
                inodes.add(target[8:-1])
    except OSError:
        return []

    if not inodes:
        return []

    found: list[dict[str, Any]] = []
    for proto, ipv6 in (("tcp", False), ("tcp6", True), ("udp", False), ("udp6", True)):
        table_path = pathlib.Path(f"/proc/{pid}/net/{proto}")
        try:
            lines = table_path.read_text(encoding="ascii", errors="ignore").splitlines()[1:]
        except OSError:
            continue
        for line in lines:
            parts = line.split()
            if len(parts) < 10:
                continue
            inode = parts[9]
            if inode not in inodes:
                continue
            local_ip, local_port = _decode_proc_addr(parts[1], ipv6)
            remote_ip, remote_port = _decode_proc_addr(parts[2], ipv6)
            state = parts[3]
            found.append(
                {
                    "proto": proto,
                    "local_ip": local_ip,
                    "local_port": local_port,
                    "remote_ip": remote_ip,
                    "remote_port": remote_port,
                    "state": state,
                    "inode": inode,
                }
            )
    return found


def find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def bencode(obj: Any) -> bytes:
    if isinstance(obj, int):
        return f"i{obj}e".encode("ascii")
    if isinstance(obj, bytes):
        return f"{len(obj)}:".encode("ascii") + obj
    if isinstance(obj, str):
        raw = obj.encode("utf-8")
        return f"{len(raw)}:".encode("ascii") + raw
    if isinstance(obj, list):
        return b"l" + b"".join(bencode(x) for x in obj) + b"e"
    if isinstance(obj, dict):
        items = sorted(
            ((k.encode("utf-8") if isinstance(k, str) else k, v) for k, v in obj.items()),
            key=lambda kv: kv[0],
        )
        return b"d" + b"".join(bencode(k) + bencode(v) for k, v in items) + b"e"
    raise TypeError(f"Unsupported bencode type: {type(obj)}")


def make_synthetic_torrent(
    name: str = "synthetic-fixture.bin",
    payload: bytes | None = None,
    tracker_url: str | None = "http://127.0.0.1:1/announce",
    private: bool = True,
    comment: str = "synthetic local test fixture",
    created_by: str = "refl-cpp-workbench",
    creation_date: int = 1700000000,
) -> tuple[bytes, str]:
    """Build a valid v1 .torrent in memory with zero external network impact.

    Returns (torrent_bytes, sha1_infohash_hex).
    """
    data = payload if payload is not None else (b"qbt-ssot-test-payload-" * 1024)
    piece_len = 16384
    pieces = bytearray()
    for off in range(0, len(data), piece_len):
        pieces.extend(hashlib.sha1(data[off : off + piece_len]).digest())

    info: dict[bytes, Any] = {
        b"length": len(data),
        b"name": name.encode("utf-8"),
        b"piece length": piece_len,
        b"pieces": bytes(pieces),
    }
    if private:
        info[b"private"] = 1

    info_bytes = bencode(info)
    infohash = hashlib.sha1(info_bytes).hexdigest()

    root: dict[bytes, Any] = {
        b"comment": comment.encode("utf-8"),
        b"created by": created_by.encode("utf-8"),
        b"creation date": creation_date,
        b"info": info,
    }
    if tracker_url:
        root[b"announce"] = tracker_url.encode("utf-8")

    return bencode(root), infohash


class QbtInstance:
    def __init__(
        self,
        binary: str | pathlib.Path,
        *,
        qt_lib_dir: str | pathlib.Path | None = None,
        port: int | None = None,
        bypass_local_auth: bool = True,
    ) -> None:
        self.binary = pathlib.Path(binary).resolve()
        self.qt_lib_dir = pathlib.Path(qt_lib_dir) if qt_lib_dir else None
        self._requested_port = port
        self.port = port or 0
        self.bypass_local_auth = bypass_local_auth
        self.profile_dir = pathlib.Path(tempfile.mkdtemp(prefix="qbt-profile-"))
        self.downloads_dir = self.profile_dir / "downloads"
        self.proc: subprocess.Popen[str] | None = None
        self.log_path = self.profile_dir / "qbittorrent-nox.log"
        self._log_file = None
        self._netns_info: dict[str, Any] = {}
        self._monitor_stop = threading.Event()
        self._monitor_thread: threading.Thread | None = None
        self._monitor_lock = threading.Lock()
        self._samples_taken = 0
        self._observed_sockets: set[tuple[str, str, int, str, int, str]] = set()
        self._violations: list[dict[str, Any]] = []
        self.isolation_report: dict[str, Any] = {}

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def _record_socket_sample(self, pid: int) -> None:
        socks = inspect_pid_sockets(pid)
        with self._monitor_lock:
            self._samples_taken += 1
            for s in socks:
                sig = (
                    s["proto"],
                    s["local_ip"],
                    s["local_port"],
                    s["remote_ip"],
                    s["remote_port"],
                    s["state"],
                )
                self._observed_sockets.add(sig)
                loc_lo, loc_unspec = _is_loopback_or_unspecified(s["local_ip"])
                rem_lo, rem_unspec = _is_loopback_or_unspecified(s["remote_ip"])
                # Remote endpoint must be unspecified (0.0.0.0 / :: for listeners/unbound) or loopback.
                if not (rem_lo or rem_unspec):
                    self._violations.append({"reason": "non_loopback_remote", **s})
                # Local bound endpoint must be loopback, or unspecified only when unbound (port 0).
                if not loc_lo and not (loc_unspec and s["local_port"] == 0):
                    self._violations.append({"reason": "non_loopback_local_bind", **s})

    def _monitor_loop(self, pid: int) -> None:
        while not self._monitor_stop.is_set():
            self._record_socket_sample(pid)
            self._monitor_stop.wait(0.025)

    def _write_initial_config(self) -> None:
        cfg_dir = self.profile_dir / "qBittorrent" / "config"
        cfg_dir.mkdir(parents=True, exist_ok=True)
        self.downloads_dir.mkdir(parents=True, exist_ok=True)
        cfg_path = cfg_dir / "qBittorrent.conf"
        local_auth = "false" if self.bypass_local_auth else "true"
        cfg_path.write_text(
            f"""[AutoRun]
OnTorrentAdded\\Enabled=false
enabled=false

[BitTorrent]
Session\\AddTrackersEnabled=false
Session\\AddTrackersFromURLEnabled=false
Session\\DHTBootstrapNodes=
Session\\DHTEnabled=false
Session\\DefaultSavePath={self.downloads_dir}
Session\\DisableAutoTMMByDefault=true
Session\\Interface=lo
Session\\InterfaceAddress=127.0.0.1
Session\\InterfaceName=lo
Session\\LSDEnabled=false
Session\\PeXEnabled=false
Session\\Port=0
Session\\ReannounceWhenAddressChanged=false
Session\\SSL\\Enabled=false
Session\\WebTorrentSTUNServer=

[LegalNotice]
Accepted=true

[Meta]
MigrationVersion=12

[Network]
PortForwardingEnabled=false
Proxy\\Type=None

[Preferences]
Advanced\\AnnounceToAllTiers=false
Advanced\\AnnounceToAllTrackers=false
Advanced\\TrackerEnabled=false
Advanced\\TrackerPortForwarding=false
Connection\\ResolvePeerCountries=false
Connection\\ResolvePeerHostNames=false
Connection\\UPnP=false
DynDNS\\Enabled=false
General\\StatusbarExternalIPDisplayed=false
MailNotification\\enabled=false

[RSS]
AutoDownloader\\EnableProcessing=false
Session\\EnableProcessing=false

[WebUI]
Address=127.0.0.1
CSRFProtection=false
ClickjackingProtection=true
HostHeaderValidation=false
LocalHostAuth={local_auth}
Port={self.port}
UseUPnP=false
""",
            encoding="utf-8",
        )

    def start(self, timeout: float = 15.0) -> "QbtInstance":
        self._netns_info = ensure_loopback_netns()
        # This process is dedicated to loopback tests. Ignore inherited HTTP proxies.
        os.environ["NO_PROXY"] = os.environ["no_proxy"] = "127.0.0.1,localhost,::1"
        # Pick port AFTER entering isolated netns so port availability matches the namespace.
        if self._requested_port is None:
            self.port = find_free_port()

        self._write_initial_config()
        env = os.environ.copy()
        env["HOME"] = str(self.profile_dir)
        env["XDG_CONFIG_HOME"] = str(self.profile_dir / "xdg-config")
        env["XDG_DATA_HOME"] = str(self.profile_dir / "xdg-data")
        env["XDG_CACHE_HOME"] = str(self.profile_dir / "xdg-cache")
        if self.qt_lib_dir:
            prev = env.get("LD_LIBRARY_PATH", "")
            env["LD_LIBRARY_PATH"] = f"{self.qt_lib_dir}:{prev}" if prev else str(self.qt_lib_dir)

        self._log_file = open(self.log_path, "w", encoding="utf-8")
        cmd = [
            str(self.binary),
            f"--profile={self.profile_dir}",
            f"--webui-port={self.port}",
            "--confirm-legal-notice",
        ]
        self.proc = subprocess.Popen(
            cmd,
            env=env,
            stdout=self._log_file,
            stderr=subprocess.STDOUT,
            text=True,
        )
        self._monitor_stop.clear()
        self._monitor_thread = threading.Thread(
            target=self._monitor_loop, args=(self.proc.pid,), daemon=True
        )
        self._monitor_thread.start()

        try:
            deadline = time.monotonic() + timeout
            last_err: Exception | None = None
            while time.monotonic() < deadline:
                if self.proc.poll() is not None:
                    log_txt = self.log_path.read_text(encoding="utf-8", errors="replace")
                    raise RuntimeError(f"qbittorrent-nox exited early ({self.proc.returncode}):\n{log_txt}")
                try:
                    r = requests.get(f"{self.base_url}/api/v2/app/webapiVersion", timeout=0.5)
                    if r.status_code in (200, 403):
                        self._record_socket_sample(self.proc.pid)
                        self.assert_isolated()
                        return self
                except Exception as e:
                    last_err = e
                time.sleep(0.05)
            raise RuntimeError(f"Timed out waiting for qbittorrent-nox on {self.base_url}: {last_err}")
        except BaseException:
            try:
                self.stop()
            except Exception:
                pass
            raise

    def assert_isolated(self) -> None:
        with self._monitor_lock:
            if self._violations:
                sample = self._violations[:5]
                raise RuntimeError(
                    f"Non-loopback socket activity detected for {self.binary.name}: {sample}"
                )

    def stop(self) -> None:
        if self.proc is not None:
            pid = self.proc.pid
            self._record_socket_sample(pid)
            try:
                requests.post(f"{self.base_url}/api/v2/app/shutdown", timeout=1.0)
            except Exception:
                pass
            try:
                self.proc.wait(timeout=5.0)
            except subprocess.TimeoutExpired:
                self.proc.terminate()
                try:
                    self.proc.wait(timeout=3.0)
                except subprocess.TimeoutExpired:
                    self.proc.kill()
                    self.proc.wait(timeout=3.0)
            self._monitor_stop.set()
            if self._monitor_thread is not None:
                self._monitor_thread.join(timeout=2.0)
                self._monitor_thread = None
            self.proc = None

        with self._monitor_lock:
            self.isolation_report = {
                "binary": self.binary.name,
                "netns": self._netns_info,
                "samples_taken": self._samples_taken,
                "unique_sockets_observed": [
                    {
                        "proto": p,
                        "local": f"{lip}:{lport}",
                        "remote": f"{rip}:{rport}",
                        "state": st,
                    }
                    for (p, lip, lport, rip, rport, st) in sorted(self._observed_sockets)
                ],
                "non_loopback_violations": list(self._violations),
                "isolated": len(self._violations) == 0,
            }

        if self._log_file is not None:
            self._log_file.close()
            self._log_file = None
        if self.profile_dir.exists():
            shutil.rmtree(self.profile_dir, ignore_errors=True)

        self.assert_isolated()

    def __enter__(self) -> "QbtInstance":
        try:
            return self.start()
        except BaseException:
            self.stop()
            raise

    def __exit__(self, exc_type, exc, tb) -> None:
        self.stop()
