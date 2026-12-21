#!/usr/bin/env python3
"""Replay OBS and qBittorrent workloads. Use a subcommand's --help for inputs."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shlex
import statistics
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
SOURCES = {
    "obs": HERE.parent / "json-guinea-pigs/suite_obs_ws.cpp",
    "preferences": HERE / "qbt/preferences.cpp",
    "sync": HERE / "qbt/sync.cpp",
}
OBS_SOURCES = (
    "src/requesthandler/RequestHandler_Inputs.cpp",
    "src/requesthandler/RequestHandler_SceneItems.cpp",
    "src/eventhandler/EventHandler_Inputs.cpp",
    "src/websocketserver/WebSocketServer_Protocol.cpp",
    "tools/obs-protocol-export.cpp",
)
CODECS = ("preferences_write_codec", "preferences_patch_codec", "sync_codec")
CASES = {"obs_ws_frames_read", "obs_ws_frames_write", "obs_ws_rpc_read",
         "obs_ws_rpc_write", "preferences_write_240", "preferences_patch_8_of_241",
         "sync_snapshot", "sync_delta"}
TOOLS = {
    "qbt-webui": "webui.py",
    "qbt-build": "build_inproc_bench.py",
    "qbt-inproc": "run_inproc_bench.py",
    "qbt-http": "bench_http_scale.py",
    "qbt-resync": "test_live_stale_rid_resync.py",
}


def positive(value):
    count = int(value)
    if count < 1:
        raise argparse.ArgumentTypeError("must be positive")
    return count


def prefixes(args):
    roots = {"base": args.base.resolve()}
    if args.candidate:
        roots["candidate"] = args.candidate.resolve()
    for root in roots.values():
        if not (root / "include/rfl/json.hpp").is_file():
            raise SystemExit(f"Missing reflect-cpp headers under {root}/include")
    return roots


def headers_digest(root):
    # Installed prefixes can live inside an unrelated Git checkout. Hash the
    # actual headers instead of attributing them to the enclosing workbench.
    digest = hashlib.sha256()
    include = root / "include"
    for path in sorted((include / "rfl").rglob("*")) + [include / "rfl.hpp"]:
        if path.is_file():
            digest.update(path.relative_to(include).as_posix().encode() + b"\0")
            digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def compile_matrix(args):
    roots = prefixes(args)
    refs = ",".join(f"{key}={root}" for key, root in roots.items())
    cmd = ["bssan", "matrix", "--suite", "none", "--refs", refs,
           "--compilers", f"{args.cxx}:-O2", "--std", "c++20", "-D", "NDEBUG",
           "--no-stats", "--rounds", str(args.rounds), "--strip-tool", "strip",
           "-I", "{ref}/include", "-I", "{ref}/include/rfl/thirdparty"]
    # OBS mocks have their own QString and QList. Never leak these -I flags
    # into real Qt builds, or either application's flags into the shape probes.
    groups = {"portable": (SOURCES.copy(), [])}
    if args.flatten:
        groups["portable"][0].update(flat=HERE / "qbt/flatten.cpp", flatten=HERE / "qbt/sections.cpp")
    if args.obs:
        flags = []
        for folder in ("tests/plugin_smoke", "tests/plugin_smoke/mocks", "lib", "src"):
            flags += ["-I", str(args.obs.resolve() / folder)]
        groups["obs"] = ({Path(f).stem: args.obs.resolve() / f for f in OBS_SOURCES}, flags)
    if args.qbt:
        if not args.qt:
            raise SystemExit("--qbt requires --qt /path/to/qt6")
        flags = ["--extra-flag=-fPIC", "-D", "QT_CORE_LIB", "-D", "QT_NO_DEBUG"]
        for folder in ("include", "include/QtCore", "mkspecs/linux-g++"):
            flags += ["-I", str(args.qt.resolve() / folder)]
        dto = args.qbt.resolve() / "src/webui/api/dto"
        groups["qbt"] = ({name: dto / f"{name}.cpp" for name in CODECS}, flags)
    args.out.mkdir()
    identities = {name: {"path": str(root), "headers_sha256": headers_digest(root)}
                  for name, root in roots.items()}
    (args.out / "prefixes.json").write_text(json.dumps(identities, indent=2) + "\n")
    for group, (sources, flags) in groups.items():
        measure(cmd + flags, sources, roots, args.out / f"{group}.json")


def measure(cmd, sources, roots, path):
    for label, src in sources.items():
        if not src.is_file():
            raise SystemExit(f"Missing source {src}")
        cmd += ["--tu", f"{label}={src}"]
    subprocess.run(cmd + ["--json", str(path)], check=True)
    data = json.loads(path.read_text())
    passed = {(row["variant"], row["tu"]) for row in data["rows"] if row["ok"]}
    expected = {(variant, tu) for variant in roots for tu in sources}
    if expected != passed or not all(row["ok"] for row in data["rows"]):
        raise SystemExit(f"Missing or failed compiler cells: {sorted(expected - passed)}")


def build(root, binary, cxx):
    lib = root / "lib/libreflectcpp.a"
    if not lib.is_file():
        raise SystemExit(f"Missing matching static library {lib}")
    subprocess.run([cxx, "-std=c++20", "-O2", "-DNDEBUG",
                    "-isystem", root / "include", "-isystem", root / "include/rfl/thirdparty",
                    HERE / "driver.cpp", *SOURCES.values(), lib, "-o", binary], check=True)
    return hashlib.sha256(lib.read_bytes()).hexdigest()


def read_sample(output, iterations):
    fields = {}
    ns = {}
    for line in output.splitlines():
        case, digest, check, size, elapsed = line.split()
        if case in fields or min(int(check), int(size), int(elapsed)) <= 0:
            raise ValueError(f"Invalid sample {line}")
        fields[case] = [digest, int(check), int(size)]
        ns[case] = int(elapsed) / iterations
    if fields.keys() != CASES:
        raise ValueError(f"Unexpected workload inventory: {fields.keys() ^ CASES}")
    return fields, ns


def portable(args):
    if args.scale < 2:
        raise SystemExit("Use at least two torrents for the removal fixture")
    roots = prefixes(args)
    with tempfile.TemporaryDirectory(prefix="consumer-check-") as work:
        binaries = {name: Path(work) / name for name in roots}
        hashes = {key: build(path, binaries[key], args.cxx) for key, path in roots.items()}
        reference = None

        def sample(key, count):
            nonlocal reference
            raw = subprocess.check_output([binaries[key], str(count), str(args.scale)], text=True)
            fields, timings = read_sample(raw, count)
            if reference is None:
                reference = fields
            for case, values in fields.items():
                if values != reference[case]:
                    raise ValueError(f"{key} {case} changed wire hash, result or size: "
                                     f"{reference[case]} -> {values}")
            return timings

        for key in roots:
            sample(key, 1)
        if args.command == "check":
            print(f"Passed {len(CASES)} workloads across {len(roots)} build(s)")
            return

        slots = []
        order = list(roots)
        for _ in range(args.rounds):
            for key in order + order[::-1]:
                slots.append({"variant": key, "ns_per_iteration": sample(key, args.iterations)})
        medians = {
            k: {case: statistics.median(s["ns_per_iteration"][case] for s in slots
                                      if s["variant"] == k) for case in sorted(CASES)}
            for k in roots
        }
        report = {"compiler": subprocess.check_output([args.cxx, "--version"], text=True).splitlines()[0],
                  "headers_sha256": {k: headers_digest(v) for k, v in roots.items()},
                  "static_library_sha256": hashes, "prefixes": {k: str(v) for k, v in roots.items()},
                  "torrents": args.scale, "iterations": args.iterations,
                  "wire_fnv64_result_bytes": reference, "median_ns": medians, "slots": slots}
        args.out.write_text(json.dumps(report, indent=2) + "\n")
        print(json.dumps(medians, indent=2))


def rebuild(args):
    build_dir = args.build.resolve()
    cache = {}
    for line in (build_dir / "CMakeCache.txt").read_text().splitlines():
        if line.startswith(("#", "//")) or "=" not in line:
            continue
        key, value = line.split("=", 1)
        cache[key.split(":")[0]] = value
    source = Path(cache["CMAKE_HOME_DIRECTORY"])
    options = []
    if args.project == "obs":
        target = "obs-ws-loopback-server"
        files = OBS_SOURCES[:-1]
        if source.parts[-2:] != ("tests", "protocol"):
            raise SystemExit("Expected an OBS tests/protocol Ninja build")
        # Copy the whole plugin, including src/ and mocks, into the sandbox.
        source = source.parent.parent
        if not args.dry_run:
            rfl = cache.get("FETCHCONTENT_SOURCE_DIR_REFLECTCPP")
            if not rfl or not (Path(rfl) / "include/rfl/json.hpp").exists():
                raise SystemExit("Use an OBS build with a local reflect-cpp override")
            config = ["cmake", "-S", "{src}/tests/protocol", "-B", "{build}", "-G", "Ninja",
                      "-DOBS_WS_BUILD_PLUGIN_SMOKE=ON", "-DFETCHCONTENT_FULLY_DISCONNECTED=ON"]
            for key in ("CMAKE_BUILD_TYPE", "CMAKE_CXX_COMPILER", "CMAKE_CXX_FLAGS",
                        "CMAKE_EXE_LINKER_FLAGS", "FETCHCONTENT_SOURCE_DIR_REFLECTCPP",
                        "OBS_WS_REQUEST_HANDLER_PCH"):
                if key in cache:
                    config.append(f"-D{key}={cache[key]}")
            options = ["--configure-cmd", shlex.join(config)]
    else:
        target = "qbittorrent-nox"
        for key in ("CMAKE_PREFIX_PATH", "GUI", "WEBUI", "PLUGINS", "STACKTRACE", "TESTING"):
            if key in cache:
                options += ["--cmake-arg", f"-D{key}={cache[key]}"]
        files = ["src/webui/api/" + name for name in (
            "appcontroller.cpp", "synccontroller.cpp", "dto/preferences_response_dto.h",
            "dto/preferences_patch_dto.h", "dto/sync_dto.h", "dto/qbt_api_exporter.cpp")]
    args.out.mkdir()
    if args.only:
        files = [file for file in files if Path(file).name == args.only]
        if not files:
            raise SystemExit(f"Unknown edit {args.only}")
    for file in files:
        cmd = ["bssan", "rebuild", str(build_dir), "--target", target, "-j", "1",
               "--comment", file, "--json", str(args.out / (Path(file).name + ".json"))]
        cmd.extend(["--source-dir", str(source), "--timeout", "900", *options])
        # Static fanout includes the exporter object even for a runtime-only target.
        if not args.dry_run and file.endswith("qbt_api_exporter.cpp"):
            cmd += ["--max-recompiles", "0", "--max-relinks", "0"]
        if args.dry_run:
            cmd.append("--dry-run")
        subprocess.run(cmd, check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("check", "bench", "compile"):
        p = sub.add_parser(name)
        p.add_argument("--base", required=True, type=Path, help="reflect-cpp install prefix")
        p.add_argument("--candidate", type=Path, help="optional second install prefix")
        p.add_argument("--cxx", default=os.environ.get("CXX", "clang++"))
        if name != "check":
            p.add_argument("--rounds", type=positive, default=3)
            p.add_argument("--out", type=Path, required=True)
        if name != "compile":
            p.add_argument("--scale", type=positive, default=50)
        if name == "bench":
            p.add_argument("--iterations", type=positive, default=100)
        if name == "compile":
            p.add_argument("--flatten", action="store_true", help="compare flat and sectioned DTOs")
            p.add_argument("--obs", type=Path, help="add five OBS plugin and exporter sources")
            p.add_argument("--qbt", type=Path, help="add the three qBittorrent codec sources")
            p.add_argument("--qt", type=Path)
    p = sub.add_parser("obs-frames")
    p.add_argument("baseline", type=Path)
    p.add_argument("candidate", type=Path)
    p.add_argument("--out", type=Path, required=True)
    p = sub.add_parser("rebuild", help="probe incremental edit fanout in a Ninja build")
    p.add_argument("project", choices=("obs", "qbt"))
    p.add_argument("build", type=Path)
    p.add_argument("--only", help="limit to one edited file by basename")
    p.add_argument("--dry-run", action="store_true", help="predict fanout without rebuilding")
    p.add_argument("--out", type=Path, required=True)
    for name, tool in TOOLS.items():
        sub.add_parser(name, help=tool)
        if sys.argv[1:2] == [name]:
            return subprocess.call([sys.executable, HERE / "qbt" / tool, *sys.argv[2:]])
    args = parser.parse_args()
    if hasattr(args, "out"):
        if args.out.exists():
            parser.error(f"Choose a fresh result path instead of {args.out}")
        args.out.parent.mkdir(parents=True, exist_ok=True)
    if args.command == "compile":
        compile_matrix(args)
    elif args.command == "rebuild":
        rebuild(args)
    elif args.command == "obs-frames":
        reports = {}
        for case in ("standard", "transform", "dynamic", "targets"):
            cmd = ["node", HERE / "obs/frame-ab.mjs", args.baseline.resolve(), args.candidate.resolve()]
            if case != "standard":
                cmd.append("--" + case)
            reports[case] = json.loads(subprocess.check_output(cmd, text=True))
        args.out.write_text(json.dumps(reports, indent=2) + "\n")
    else:
        portable(args)


if __name__ == "__main__":
    sys.exit(main())
