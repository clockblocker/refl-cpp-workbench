#!/usr/bin/env python3
"""
BSSan Content-Addressed Dep-Hash Cache for Pass 1 & Pass 2 (`bssan/cache.py`).

Two-stage manifest cache (Pass 1 & Pass 2 ONLY — NEVER caches Pass 3):
  - Stage 1 manifest key: SHA-256 of `(cache_v1, pass_id, compiler_sig,
    canonical_flags, include_tree_hash, header_rel, header_sha256, pass_opts)`.
  - Stage 2 transitive dep check: 4-slot LRU per `manifests/<key>.json` storing
    `{proj_deps: [[canon_rel, sha256], ...], sys_deps: [[abs, size, mtime_ns], ...], result}`.
  - Root canonicalization replaces `header_root` / `repo_root` prefixes with
    `<ROOT>` / `<REPO>` so identical headers share cache hits across worktrees,
    `git archive` exports, and `--vs` comparisons while keeping external absolute
    include paths verbatim.
  - `include_tree_hash` hashes sorted `(search_dir_index, rel_path)` across all
    user `-I`/`-isystem`/`-iquote` project directories to close `-I` shadowing
    and `#if __has_include(...)` traps.
  - Atomic writes via `<file>.tmp.<pid>.<tid>` + `os.replace()`.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import threading
from pathlib import Path
from typing import Any

from .trace import run_subprocess_guarded

CACHE_SCHEMA_VERSION = 3
MAX_LRU_SLOTS = 4

_CACHE_BLOCK_COMMENT_RE = re.compile(r"/\*.*?\*/", re.S)
_CACHE_LINE_COMMENT_RE = re.compile(r"//[^\n]*")
_HAS_INCLUDE_CALL_RE = re.compile(r"\b__has_include\s*\(([^)\n]*)\)")
_HAS_INCLUDE_NEXT_RE = re.compile(r"\b__has_include_next\b")
_HAS_INCLUDE_LITERAL_RE = re.compile(r'^\s*(<([^>\n]+)>|"([^"\n]+)")\s*$')

_SYSTEM_PREFIXES = ("/usr/", "/lib/", "/Library/Developer/")

_TOOL_SIG_LOCK = threading.Lock()
_TOOL_SIG_MEMO: dict[str, dict[str, Any]] = {}


def resolve_cache_dir(explicit: Path | str | None = None) -> Path:
    """Resolve `${BSSAN_CACHE_DIR:-${XDG_CACHE_HOME:-~/.cache}/bssan}/v1/`."""
    if explicit is not None:
        base = Path(explicit).expanduser().resolve()
    elif os.environ.get("BSSAN_CACHE_DIR"):
        base = Path(os.environ["BSSAN_CACHE_DIR"]).expanduser().resolve()
    elif os.environ.get("XDG_CACHE_HOME"):
        base = Path(os.environ["XDG_CACHE_HOME"]).expanduser().resolve() / "bssan"
    else:
        base = Path.home() / ".cache" / "bssan"
    return base / f"v{CACHE_SCHEMA_VERSION}"


def _is_system_include_dir(norm_path: str) -> bool:
    return (
        any(norm_path.startswith(pref) for pref in _SYSTEM_PREFIXES)
        or "/include/c++/" in norm_path
        or "/lib/clang/" in norm_path
        or "/lib/gcc/" in norm_path
    )


def resolve_canon_roots(
    header_root: Path | None, include_dirs: list[Path]
) -> tuple[Path | None, Path | None]:
    """Return `(header_root_anchor, repo_root_anchor)` for cross-worktree canonicalization."""
    hr: Path | None = header_root.resolve() if header_root is not None else None
    if hr is None:
        for d in include_dirs:
            rd = d.resolve()
            if not _is_system_include_dir(os.path.normpath(str(rd))):
                hr = rd
                break
    if hr is None:
        return (None, None)
    if hr.name == "include" and hr.parent != hr:
        rr = hr.parent.resolve()
    else:
        rr = hr
    return (hr, rr)


def canonicalize_path(
    raw_path: str | Path,
    header_root: Path | None,
    repo_root: Path | None,
) -> str:
    """Replace header_root/repo_root prefixes with `<ROOT>`/`<REPO>`; keep externals verbatim."""
    norm = os.path.normpath(str(Path(raw_path).resolve()))
    if header_root is not None:
        hr = os.path.normpath(str(header_root.resolve()))
        if norm == hr:
            return "<ROOT>"
        if norm.startswith(hr + os.sep):
            rel = norm[len(hr) + 1 :].replace(os.sep, "/")
            return f"<ROOT>/{rel}"
    if repo_root is not None:
        rr = os.path.normpath(str(repo_root.resolve()))
        if norm == rr:
            return "<REPO>"
        if norm.startswith(rr + os.sep):
            rel = norm[len(rr) + 1 :].replace(os.sep, "/")
            return f"<REPO>/{rel}"
    return norm


def resolve_canonical_path(
    canon: str,
    header_root: Path | None,
    repo_root: Path | None,
) -> Path | None:
    """Rehydrate a `<ROOT>`/`<REPO>` canonical path back to the live filesystem path."""
    if canon == "<ROOT>":
        return header_root.resolve() if header_root is not None else None
    if canon.startswith("<ROOT>/"):
        return (header_root.resolve() / canon[7:]) if header_root is not None else None
    if canon == "<REPO>":
        return repo_root.resolve() if repo_root is not None else None
    if canon.startswith("<REPO>/"):
        return (repo_root.resolve() / canon[7:]) if repo_root is not None else None
    return Path(canon)


def canonicalize_flags(
    flags: list[str],
    header_root: Path | None,
    repo_root: Path | None,
) -> list[str]:
    """Canonicalize `-I`, `-isystem`, and `-iquote` paths in compiler flag list."""
    out: list[str] = []
    i = 0
    n = len(flags)
    while i < n:
        tok = flags[i]
        if tok in ("-I", "-isystem", "-iquote") and i + 1 < n:
            out.append(tok)
            out.append(canonicalize_path(flags[i + 1], header_root, repo_root))
            i += 2
            continue
        if tok.startswith("-I") and len(tok) > 2:
            out.append("-I" + canonicalize_path(tok[2:], header_root, repo_root))
            i += 1
            continue
        if tok.startswith("-isystem") and len(tok) > 8:
            out.append(
                "-isystem" + canonicalize_path(tok[8:], header_root, repo_root)
            )
            i += 1
            continue
        if tok.startswith("-iquote") and len(tok) > 7:
            out.append("-iquote" + canonicalize_path(tok[7:], header_root, repo_root))
            i += 1
            continue
        out.append(tok)
        i += 1
    return out


def extract_user_include_dirs(flags: list[str]) -> list[Path]:
    """Extract ordered `-I`/`-isystem`/`-iquote` user project directories from flags."""
    dirs: list[Path] = []
    i = 0
    n = len(flags)
    while i < n:
        tok = flags[i]
        raw: str | None = None
        if tok in ("-I", "-isystem", "-iquote") and i + 1 < n:
            raw = flags[i + 1]
            i += 2
        elif tok.startswith("-I") and len(tok) > 2:
            raw = tok[2:]
            i += 1
        elif tok.startswith("-isystem") and len(tok) > 8:
            raw = tok[8:]
            i += 1
        elif tok.startswith("-iquote") and len(tok) > 7:
            raw = tok[7:]
            i += 1
        else:
            i += 1
            continue
        if raw:
            p = Path(raw).resolve()
            norm = os.path.normpath(str(p))
            if p.is_dir() and not _is_system_include_dir(norm):
                dirs.append(p)
    return dirs


def compute_include_tree_hash(
    flags: list[str],
    pruned_dirs: frozenset[str],
) -> str:
    """
    Hash sorted `(search_dir_index, rel_path)` for all files under every user
    `-I`/`-isystem`/`-iquote` project directory (filenames only, ~2ms per scan).
    Closes `-I` shadowing and `#if __has_include(...)` false cache hits.
    """
    search_dirs = extract_user_include_dirs(flags)
    entries: list[tuple[int, str]] = []
    for idx, root in enumerate(search_dirs):
        root_str = str(root)
        prefix_len = len(root_str) + (0 if root_str.endswith(os.sep) else 1)
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = sorted(d for d in dirnames if d not in pruned_dirs)
            rel_dir = (
                dirpath[prefix_len:].replace(os.sep, "/")
                if len(dirpath) > prefix_len
                else ""
            )
            for fn in filenames:
                rel_p = f"{rel_dir}/{fn}" if rel_dir else fn
                entries.append((idx, rel_p))
    entries.sort()
    h = hashlib.sha256()
    for idx, rel_p in entries:
        h.update(f"{idx}:{rel_p}\n".encode("utf-8", errors="replace"))
    return h.hexdigest()


def get_tool_signature(tool_bin: str) -> dict[str, Any]:
    """Return `(realpath, size, mtime_ns, --version)` for a compiler or clang-tidy binary."""
    resolved = shutil.which(tool_bin) or tool_bin
    real = os.path.realpath(resolved)
    with _TOOL_SIG_LOCK:
        cached = _TOOL_SIG_MEMO.get(real)
        if cached is not None:
            try:
                st = os.stat(real)
                if st.st_size == cached["size"] and st.st_mtime_ns == cached["mtime_ns"]:
                    return cached
            except OSError:
                return cached

    size = 0
    mtime_ns = 0
    try:
        st = os.stat(real)
        size = int(st.st_size)
        mtime_ns = int(st.st_mtime_ns)
    except OSError:
        pass

    ver = ""
    try:
        proc = run_subprocess_guarded([real, "--version"], timeout_s=10.0)
        if proc.returncode == 0 and not proc.timed_out:
            ver = "\n".join(proc.stdout.splitlines()[:2]).strip()
    except OSError:
        pass

    sig = {
        "realpath": real,
        "size": size,
        "mtime_ns": mtime_ns,
        "version": ver,
    }
    with _TOOL_SIG_LOCK:
        _TOOL_SIG_MEMO[real] = sig
    return sig


def compute_manifest_key(
    *,
    pass_id: str,
    compiler_sig: dict[str, Any],
    canonical_flags: list[str],
    include_tree_hash: str = "",
    header_rel: str,
    header_sha256: str,
    pass_opts: Any,
) -> str:
    # Note: `include_tree_hash` is intentionally enforced in Stage 2 ONLY for
    # headers whose transitive project deps use `__has_include(...)`, so adding
    # unrelated headers in another worktree/branch never invalidates unchanged
    # headers.
    _ = include_tree_hash
    payload = {
        "v": f"cache_v{CACHE_SCHEMA_VERSION}",
        "pass_id": pass_id,
        "compiler_sig": compiler_sig,
        "canonical_flags": canonical_flags,
        "header_rel": header_rel,
        "header_sha256": header_sha256,
        "pass_opts": pass_opts,
    }
    blob = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()


class DepHashCache:
    """Thread-safe 2-stage content-addressed dep-hash cache for a single scan."""

    def __init__(
        self,
        *,
        enabled: bool,
        cache_dir: Path | str | None,
        header_root: Path | None,
        repo_root: Path | None,
    ) -> None:
        self.enabled = enabled
        self.cache_dir = resolve_cache_dir(cache_dir) if enabled else None
        self.manifests_dir = (
            (self.cache_dir / "manifests") if self.cache_dir is not None else None
        )
        self.header_root = header_root.resolve() if header_root is not None else None
        self.repo_root = repo_root.resolve() if repo_root is not None else None

        self._lock = threading.Lock()
        self._sha_memo: dict[str, str | None] = {}
        self._has_inc_memo: dict[str, tuple[list[tuple[str, str]], bool]] = {}
        self._stat_memo: dict[str, tuple[int, int] | None] = {}
        self._dot_tidy_memo: dict[str, str | None] = {}

        if self.enabled and self.manifests_dir is not None:
            try:
                self.manifests_dir.mkdir(parents=True, exist_ok=True)
            except OSError:
                self.enabled = False

    def sha256_file(self, path: Path | str) -> str | None:
        norm = os.path.normpath(str(Path(path).resolve()))
        with self._lock:
            if norm in self._sha_memo:
                return self._sha_memo[norm]
        digest: str | None
        try:
            h = hashlib.sha256()
            with open(norm, "rb") as fh:
                while True:
                    chunk = fh.read(65536)
                    if not chunk:
                        break
                    h.update(chunk)
            digest = h.hexdigest()
        except OSError:
            digest = None
        with self._lock:
            self._sha_memo[norm] = digest
        return digest

    def stat_file(self, path: str | Path) -> tuple[int, int] | None:
        norm = os.path.normpath(str(path))
        with self._lock:
            if norm in self._stat_memo:
                return self._stat_memo[norm]
        val: tuple[int, int] | None
        try:
            st = os.stat(norm)
            val = (int(st.st_size), int(st.st_mtime_ns))
        except OSError:
            val = None
        with self._lock:
            self._stat_memo[norm] = val
        return val

    def dot_clang_tidy_sha256(self, header: Path) -> str | None:
        """Hash nearest `.clang-tidy` walking upward from `header.parent`."""
        parent_str = os.path.normpath(str(header.resolve().parent))
        with self._lock:
            if parent_str in self._dot_tidy_memo:
                return self._dot_tidy_memo[parent_str]
        cur = Path(parent_str)
        found_sha: str | None = None
        while True:
            cand = cur / ".clang-tidy"
            if cand.is_file():
                found_sha = self.sha256_file(cand)
                break
            if cur.parent == cur:
                break
            cur = cur.parent
        with self._lock:
            self._dot_tidy_memo[parent_str] = found_sha
        return found_sha

    def _manifest_path(self, key: str) -> Path | None:
        if not self.enabled or self.manifests_dir is None:
            return None
        return self.manifests_dir / f"{key}.json"

    def _read_slots(self, path: Path) -> list[dict[str, Any]]:
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return []
        if (
            not isinstance(raw, dict)
            or raw.get("cache_version") != CACHE_SCHEMA_VERSION
            or not isinstance(raw.get("slots"), list)
        ):
            return []
        return [s for s in raw["slots"] if isinstance(s, dict)]

    def _write_slots_atomic(self, path: Path, slots: list[dict[str, Any]]) -> None:
        payload = {
            "cache_version": CACHE_SCHEMA_VERSION,
            "slots": slots[:MAX_LRU_SLOTS],
        }
        tmp = path.parent / f".{path.name}.tmp.{os.getpid()}.{threading.get_ident()}"
        try:
            tmp.write_text(
                json.dumps(payload, separators=(",", ":"), sort_keys=True),
                encoding="utf-8",
            )
            os.replace(tmp, path)
        except OSError:
            try:
                if tmp.exists():
                    tmp.unlink()
            except OSError:
                pass

    def extract_has_include_probes(
        self, path: Path | str
    ) -> tuple[list[tuple[str, str]], bool]:
        """
        Parse `__has_include(...)` occurrences from a C++ header (ignoring comments).

        Returns `(literal_probes, needs_full_tree_hash)` where each literal probe is
        `("<" | '"', target)`. Macro-computed `__has_include(MACRO)` or
        `__has_include_next(...)` sets `needs_full_tree_hash = True`.
        """
        norm = os.path.normpath(str(Path(path).resolve()))
        with self._lock:
            cached = self._has_inc_memo.get(norm)
            if cached is not None:
                return cached
        probes: list[tuple[str, str]] = []
        needs_tree = False
        try:
            raw_bytes = Path(norm).read_bytes()
        except OSError:
            raw_bytes = b""
        if b"__has_include" in raw_bytes:
            text = raw_bytes.decode("utf-8", errors="replace")
            cleaned = _CACHE_LINE_COMMENT_RE.sub(
                "", _CACHE_BLOCK_COMMENT_RE.sub("", text)
            )
            if _HAS_INCLUDE_NEXT_RE.search(cleaned):
                needs_tree = True
            seen_p: set[tuple[str, str]] = set()
            for m in _HAS_INCLUDE_CALL_RE.finditer(cleaned):
                arg = m.group(1)
                lm = _HAS_INCLUDE_LITERAL_RE.match(arg)
                if lm:
                    if lm.group(2) is not None:
                        pair = ("<", lm.group(2).strip())
                    else:
                        pair = ('"', lm.group(3).strip())
                    if pair[1] and pair not in seen_p:
                        seen_p.add(pair)
                        probes.append(pair)
                else:
                    needs_tree = True
            # Handle multiline `__has_include(\n ...)` safely by falling back to tree hash
            if not needs_tree and re.search(r"\b__has_include\s*\([^)\n]*$", cleaned, re.M):
                needs_tree = True
        probes.sort()
        res = (probes, needs_tree)
        with self._lock:
            self._has_inc_memo[norm] = res
        return res

    def _probe_exists_in_user_dirs(
        self,
        kind: str,
        target: str,
        canon_prober_dir: str,
        search_dirs: list[Path],
    ) -> bool:
        if kind == '"' and canon_prober_dir:
            prober_dir = resolve_canonical_path(
                canon_prober_dir, self.header_root, self.repo_root
            )
            if prober_dir is not None and (prober_dir / target).is_file():
                return True
        for sd in search_dirs:
            if (sd / target).is_file():
                return True
        return False

    def lookup(
        self,
        key: str,
        *,
        include_tree_hash: str | None = None,
        search_dirs: list[Path] | None = None,
    ) -> dict[str, Any] | None:
        """Stage 2 transitive dep check across up to 4 LRU slots."""
        mpath = self._manifest_path(key)
        if mpath is None or not mpath.is_file():
            return None

        resolved_sdirs = [d.resolve() for d in (search_dirs or ())]
        slots = self._read_slots(mpath)
        for idx, slot in enumerate(slots):
            proj_deps = slot.get("proj_deps")
            sys_deps = slot.get("sys_deps")
            result = slot.get("result")
            if (
                not isinstance(proj_deps, list)
                or not isinstance(sys_deps, list)
                or not isinstance(result, dict)
            ):
                continue

            slot_tree_hash = slot.get("include_tree_hash")
            if slot_tree_hash is not None:
                if include_tree_hash is None or slot_tree_hash != include_tree_hash:
                    continue

            hi_probes = slot.get("has_include_probes")
            if isinstance(hi_probes, list) and hi_probes:
                if search_dirs is None:
                    continue
                probe_changed = False
                for pr in hi_probes:
                    if not isinstance(pr, list) or len(pr) != 4:
                        probe_changed = True
                        break
                    p_kind, p_target, p_cdir, p_expected = pr
                    if (
                        not isinstance(p_kind, str)
                        or not isinstance(p_target, str)
                        or not isinstance(p_cdir, str)
                        or not isinstance(p_expected, bool)
                    ):
                        probe_changed = True
                        break
                    live_exists = self._probe_exists_in_user_dirs(
                        p_kind, p_target, p_cdir, resolved_sdirs
                    )
                    if live_exists != p_expected:
                        probe_changed = True
                        break
                if probe_changed:
                    continue

            shadow_checks = slot.get("shadow_checks")
            if isinstance(shadow_checks, list) and shadow_checks:
                if not resolved_sdirs:
                    continue
                shadowed = False
                for sc in shadow_checks:
                    if not isinstance(sc, list) or len(sc) != 2:
                        shadowed = True
                        break
                    dir_idx, rel_in_dir = sc[0], sc[1]
                    if not isinstance(dir_idx, int) or not isinstance(rel_in_dir, str):
                        shadowed = True
                        break
                    for earlier_i in range(min(dir_idx, len(resolved_sdirs))):
                        if (resolved_sdirs[earlier_i] / rel_in_dir).exists():
                            shadowed = True
                            break
                    if shadowed:
                        break
                if shadowed:
                    continue

            matched = True
            for item in proj_deps:
                if not isinstance(item, list) or len(item) != 2:
                    matched = False
                    break
                canon_dep, expected_sha = item[0], item[1]
                live_p = resolve_canonical_path(
                    str(canon_dep), self.header_root, self.repo_root
                )
                if live_p is None or self.sha256_file(live_p) != expected_sha:
                    matched = False
                    break
            if not matched:
                continue

            for item in sys_deps:
                if not isinstance(item, list) or len(item) != 3:
                    matched = False
                    break
                abs_p, exp_sz, exp_mt = str(item[0]), item[1], item[2]
                st = self.stat_file(abs_p)
                if st is None or st[0] != exp_sz or st[1] != exp_mt:
                    matched = False
                    break
            if not matched:
                continue

            # LRU promotion if matched slot was not already at index 0
            if idx > 0:
                reordered = [slot, *slots[:idx], *slots[idx + 1 :]]
                self._write_slots_atomic(mpath, reordered)
            return json.loads(json.dumps(result))

        return None

    def store(
        self,
        key: str,
        *,
        proj_dep_paths: set[str],
        sys_dep_paths: set[str],
        result: dict[str, Any],
        header_path: Path | str | None = None,
        include_tree_hash: str | None = None,
        search_dirs: list[Path] | None = None,
    ) -> None:
        """Persist a verified clean result into the 4-slot LRU manifest atomically."""
        mpath = self._manifest_path(key)
        if mpath is None:
            return

        proj_deps: list[list[str]] = []
        seen_proj: set[str] = set()
        needs_full_tree_hash = False
        hi_probe_entries: set[tuple[str, str, str, bool]] = set()
        shadow_checks_set: set[tuple[int, str]] = set()
        resolved_search_dirs = [d.resolve() for d in (search_dirs or ())]

        def _record_probes(src_path: Path | str) -> None:
            nonlocal needs_full_tree_hash
            probes, needs_tree = self.extract_has_include_probes(src_path)
            if needs_tree:
                needs_full_tree_hash = True
            if probes and not needs_full_tree_hash:
                rp = Path(src_path).resolve()
                cdir = canonicalize_path(rp.parent, self.header_root, self.repo_root)
                for p_kind, p_target in probes:
                    p_cdir = cdir if p_kind == '"' else ""
                    exists_now = self._probe_exists_in_user_dirs(
                        p_kind, p_target, p_cdir, resolved_search_dirs
                    )
                    hi_probe_entries.add((p_kind, p_target, p_cdir, exists_now))

        if header_path is not None:
            _record_probes(header_path)

        for raw_p in sorted(proj_dep_paths):
            sha = self.sha256_file(raw_p)
            if sha is None:
                return  # Never cache if any project dependency could not be hashed
            _record_probes(raw_p)
            if len(resolved_search_dirs) > 1:
                rp = Path(raw_p).resolve()
                for sd_idx, sd in enumerate(resolved_search_dirs):
                    try:
                        rel_sd = rp.relative_to(sd).as_posix()
                    except ValueError:
                        continue
                    if sd_idx > 0:
                        shadow_checks_set.add((sd_idx, rel_sd))
                    break
            canon = canonicalize_path(raw_p, self.header_root, self.repo_root)
            if canon not in seen_proj:
                seen_proj.add(canon)
                proj_deps.append([canon, sha])
        proj_deps.sort(key=lambda x: x[0])

        sys_deps: list[list[Any]] = []
        for raw_p in sorted(sys_dep_paths):
            norm_p = os.path.normpath(raw_p)
            st = self.stat_file(norm_p)
            if st is None:
                return  # Never cache if any system dependency could not be stat'd
            sys_deps.append([norm_p, st[0], st[1]])
        sys_deps.sort(key=lambda x: x[0])

        shadow_checks = [[i, r] for i, r in sorted(shadow_checks_set)]
        slot_tree_hash = include_tree_hash if needs_full_tree_hash else None
        has_include_probes = (
            []
            if needs_full_tree_hash
            else [[k, t, d, ex] for k, t, d, ex in sorted(hi_probe_entries)]
        )

        new_slot = {
            "proj_deps": proj_deps,
            "sys_deps": sys_deps,
            "include_tree_hash": slot_tree_hash,
            "has_include_probes": has_include_probes,
            "shadow_checks": shadow_checks,
            "result": result,
        }
        existing = self._read_slots(mpath) if mpath.is_file() else []
        filtered = [
            s
            for s in existing
            if not (
                s.get("proj_deps") == proj_deps
                and s.get("sys_deps") == sys_deps
                and s.get("include_tree_hash") == slot_tree_hash
                and (s.get("has_include_probes") or []) == has_include_probes
                and (s.get("shadow_checks") or []) == shadow_checks
            )
        ]
        updated = [new_slot, *filtered][:MAX_LRU_SLOTS]
        self._write_slots_atomic(mpath, updated)


def prepare_pass1_for_cache(res: dict[str, Any]) -> dict[str, Any]:
    """Strip live abs_path and serialize internal cut-edge sets for Pass 1 caching."""
    cached = {
        k: v
        for k, v in res.items()
        if k not in ("_system_include_set", "_direct_sys_subtrees", "_project_include_paths")
    }
    cached["abs_path"] = ""
    cached["_system_include_set"] = sorted(res.get("_system_include_set") or ())
    cached["_direct_sys_subtrees"] = {
        k: sorted(v)
        for k, v in sorted((res.get("_direct_sys_subtrees") or {}).items())
    }
    return cached


def rehydrate_pass1_from_cache(
    cached: dict[str, Any], header: Path, rel_label: str
) -> dict[str, Any]:
    """Rehydrate live `abs_path` and internal cut-edge sets from a cached Pass 1 payload."""
    out = dict(cached)
    out["header"] = rel_label
    out["abs_path"] = os.path.normpath(str(header))
    out["_system_include_set"] = set(out.get("_system_include_set") or ())
    out["_direct_sys_subtrees"] = {
        k: set(v) for k, v in (out.get("_direct_sys_subtrees") or {}).items()
    }
    return out


def prepare_pass2_for_cache(res: dict[str, Any]) -> dict[str, Any]:
    """Strip internal dep-tracking sets before writing a Pass 2 payload to cache."""
    return {
        k: v
        for k, v in res.items()
        if k not in ("_proj_dep_paths", "_sys_dep_paths")
    }


def rehydrate_pass2_from_cache(
    cached: dict[str, Any], rel_label: str
) -> dict[str, Any]:
    """Rehydrate a cached Pass 2 header payload."""
    out = dict(cached)
    out["header"] = rel_label
    return out
