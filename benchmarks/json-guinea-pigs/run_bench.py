#!/usr/bin/env python3
"""
Standalone held-out guinea-pig JSON benchmark & golden-parity suite for
clockblocker/reflect-cpp (transmission, solidity, obs-websocket, osmium-tool).

Completely isolated from benchmarks/json-maxxing/ and .work/json-maxxing-build/.

Examples:
  # Measure baseline A (main)
  python3 benchmarks/json-guinea-pigs/run_bench.py \
      --variants V0_main=.work/reflect-cpp/wt-A \
      --rounds 15 --core 2 \
      --out .work/json-guinea-pigs-build/baseline_A_main.json

  # Interleaved A vs B (main vs perf/json-maxxing)
  python3 benchmarks/json-guinea-pigs/run_bench.py \
      --variants V0_main=.work/reflect-cpp/wt-A V_B=.work/reflect-cpp/wt-json-max \
      --rounds 15 --core 0 \
      --out .work/json-guinea-pigs-build/ab_main_vs_json_max.json
"""

from __future__ import annotations

import argparse
import concurrent.futures
import datetime
import hashlib
import json
import math
import os
import platform
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any


SUITE_DIR = Path(__file__).resolve().parent
WORKBENCH_ROOT = SUITE_DIR.parents[1]
WORK_DIR = WORKBENCH_ROOT / ".work"
DATA_DIR = SUITE_DIR / "upstream_refs"

TU_SPECS: list[tuple[str, str]] = [
    ("transmission", "suite_transmission.cpp"),
    ("solidity", "suite_solidity.cpp"),
    ("obs_ws", "suite_obs_ws.cpp"),
    ("osmium", "suite_osmium.cpp"),
    ("registry", "suite_registry.cpp"),
]


def run_cmd(cmd: list[str], *, capture: bool = True, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        check=check,
        text=True,
        stdout=subprocess.PIPE if capture else None,
        stderr=subprocess.PIPE if capture else None,
    )


def get_compiler_version(cxx: str) -> str:
    res = run_cmd([cxx, "--version"])
    return res.stdout.splitlines()[0].strip() if res.stdout else cxx


def get_git_head(repo: Path) -> str:
    try:
        res = run_cmd(["git", "-C", str(repo), "rev-parse", "--short=12", "HEAD"])
        return res.stdout.strip()
    except Exception:
        return "unknown"


def compute_lib_fingerprint(src: Path, cxx: str, cc: str, cxx_version: str) -> dict[str, Any]:
    head = get_git_head(src)
    h = hashlib.sha256()
    h.update(head.encode())
    h.update(cxx.encode())
    h.update(cc.encode())
    h.update(cxx_version.encode())
    entries: list[str] = []
    for root in (src / "include", src / "src", src / "CMakeLists.txt", src / "cmake"):
        if not root.exists():
            continue
        if root.is_file():
            st = root.stat()
            entries.append(f"{root.relative_to(src)}:{st.st_size}:{st.st_mtime_ns}")
        else:
            for p in sorted(root.rglob("*")):
                if p.is_file():
                    st = p.stat()
                    entries.append(f"{p.relative_to(src)}:{st.st_size}:{st.st_mtime_ns}")
    for line in entries:
        h.update(line.encode())
        h.update(b"\n")
    return {
        "git_head": head,
        "cxx_version": cxx_version,
        "tree_digest": h.hexdigest(),
        "file_count": len(entries),
    }


def parse_variant_arg(raw: str) -> tuple[str, Path]:
    if "=" in raw:
        label, path_str = raw.split("=", 1)
    elif ":" in raw:
        label, path_str = raw.split(":", 1)
    else:
        raise ValueError(f"Invalid variant spec '{raw}'; expected LABEL=/path/to/reflect-cpp")
    label = label.strip()
    path = Path(path_str).expanduser().resolve()
    if not label:
        raise ValueError(f"Empty variant label in '{raw}'")
    if not (path / "CMakeLists.txt").is_file() or not (path / "include" / "rfl.hpp").is_file():
        raise FileNotFoundError(f"Not a reflect-cpp checkout: {path}")
    return label, path


def build_libreflectcpp(
    label: str,
    src: Path,
    bdir: Path,
    *,
    cxx: str,
    cc: str,
    cxx_version: str,
    rebuild: bool,
    jobs: int,
) -> tuple[Path, dict[str, Any]]:
    lib_path = bdir / "libreflectcpp.a"
    fp_path = bdir / ".lib_fingerprint.json"
    fp = compute_lib_fingerprint(src, cxx, cc, cxx_version)

    cached = False
    if not rebuild and lib_path.is_file() and fp_path.is_file():
        try:
            if json.loads(fp_path.read_text()) == fp:
                cached = True
        except Exception:
            cached = False

    t0 = time.perf_counter()
    if not cached:
        if rebuild and bdir.exists():
            shutil.rmtree(bdir)
        bdir.mkdir(parents=True, exist_ok=True)
        cmake_cmd = [
            "cmake",
            "-S", str(src),
            "-B", str(bdir),
            "-G", "Ninja",
            "-DCMAKE_BUILD_TYPE=Release",
            f"-DCMAKE_CXX_COMPILER={cxx}",
            f"-DCMAKE_C_COMPILER={cc}",
            "-DCMAKE_POSITION_INDEPENDENT_CODE=ON",
            "-DREFLECTCPP_BUILD_SHARED=OFF",
            "-DREFLECTCPP_BUILD_TESTS=OFF",
            "-DREFLECTCPP_BUILD_BENCHMARKS=OFF",
            "-DREFLECTCPP_USE_BUNDLED_DEPENDENCIES=ON",
            "-DREFLECTCPP_USE_VCPKG=OFF",
            "-DREFLECTCPP_JSON=ON",
            "-DREFLECTCPP_BUILD_JSON=ON",
        ]
        res = run_cmd(cmake_cmd, check=False)
        if res.returncode != 0:
            raise RuntimeError(f"cmake configure failed for {label}:\n{res.stdout}\n{res.stderr}")
        res = run_cmd(["cmake", "--build", str(bdir), "--target", "reflectcpp", "-j", str(jobs)], check=False)
        if res.returncode != 0:
            raise RuntimeError(f"cmake build failed for {label}:\n{res.stdout}\n{res.stderr}")
        fp_path.write_text(json.dumps(fp, indent=2))
    elapsed = time.perf_counter() - t0
    if not lib_path.is_file():
        raise FileNotFoundError(f"Missing built library: {lib_path}")
    return lib_path, {
        "cached": cached,
        "git_head": fp["git_head"],
        "lib_build_s": round(elapsed, 3),
        "lib_bytes": lib_path.stat().st_size,
    }


def compile_tu(
    cxx: str,
    src_file: Path,
    obj_file: Path,
    include_dirs: list[Path],
    extra_flags: list[str],
) -> tuple[str, float, int]:
    cmd = [
        cxx,
        "-std=c++20",
        "-O3",
        "-DNDEBUG",
        "-fPIC",
        "-fvisibility=hidden",
        "-c",
        str(src_file),
        "-o",
        str(obj_file),
    ]
    for inc in include_dirs:
        cmd.extend(["-I", str(inc)])
    cmd.extend(extra_flags)
    t0 = time.perf_counter()
    res = run_cmd(cmd, check=False)
    dt = time.perf_counter() - t0
    if res.returncode != 0:
        raise RuntimeError(f"Compile failed for {src_file.name}:\n{' '.join(cmd)}\n{res.stdout}\n{res.stderr}")
    return src_file.name, dt, obj_file.stat().st_size


def build_variant_so(
    label: str,
    src: Path,
    lib_path: Path,
    build_root: Path,
    *,
    cxx: str,
    jobs: int,
) -> tuple[Path, dict[str, Any]]:
    obj_dir = build_root / f"objs_{label}"
    if obj_dir.exists():
        shutil.rmtree(obj_dir)
    obj_dir.mkdir(parents=True, exist_ok=True)
    so_path = build_root / f"{label}.so"

    include_dirs = [
        SUITE_DIR,
        src / "include",
        src / "include" / "rfl" / "thirdparty",
    ]

    tu_metrics: dict[str, dict[str, Any]] = {}
    obj_paths: list[Path] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(jobs, len(TU_SPECS))) as ex:
        futs = []
        for tu_key, filename in TU_SPECS:
            src_file = SUITE_DIR / filename
            obj_file = obj_dir / f"{tu_key}.o"
            obj_paths.append(obj_file)
            extra = ["-fvisibility=default"] if tu_key == "registry" else []
            futs.append((tu_key, ex.submit(compile_tu, cxx, src_file, obj_file, include_dirs, extra)))
        for tu_key, fut in futs:
            fname, dt, sz = fut.result()
            tu_metrics[tu_key] = {"file": fname, "compile_s": round(dt, 3), "obj_bytes": sz}

    link_cmd = [
        cxx,
        "-shared",
        "-O3",
        "-o", str(so_path),
        *[str(p) for p in obj_paths],
        "-Wl,--whole-archive", str(lib_path), "-Wl,--no-whole-archive",
        "-Wl,-Bsymbolic",
    ]
    t0 = time.perf_counter()
    res = run_cmd(link_cmd, check=False)
    link_s = time.perf_counter() - t0
    if res.returncode != 0:
        raise RuntimeError(f"Link failed for {label}:\n{res.stdout}\n{res.stderr}")

    total_compile_s = sum(m["compile_s"] for m in tu_metrics.values())
    total_obj_bytes = sum(m["obj_bytes"] for m in tu_metrics.values())
    return so_path, {
        "tus": tu_metrics,
        "total_compile_s": round(total_compile_s, 3),
        "total_obj_bytes": total_obj_bytes,
        "link_s": round(link_s, 3),
        "so_bytes": so_path.stat().st_size,
    }


def build_driver(cxx: str, build_root: Path) -> Path:
    drv = build_root / "driver"
    cmd = [
        cxx,
        "-std=c++20",
        "-O2",
        "-I", str(SUITE_DIR),
        str(SUITE_DIR / "driver.cpp"),
        "-o", str(drv),
        "-ldl",
    ]
    res = run_cmd(cmd, check=False)
    if res.returncode != 0:
        raise RuntimeError(f"driver build failed:\n{res.stdout}\n{res.stderr}")
    return drv


def geomean(xs: list[float]) -> float:
    vals = [x for x in xs if x > 0.0]
    if not vals:
        return 1.0
    return math.exp(sum(math.log(x) for x in vals) / len(vals))


def main() -> int:
    ap = argparse.ArgumentParser(description="Held-out guinea-pig JSON benchmark suite")
    ap.add_argument("--variants", nargs="+", required=True, help="LABEL=/path/to/reflect-cpp ...")
    ap.add_argument("--rounds", type=int, default=15)
    ap.add_argument("--core", type=int, default=0, help="CPU core for taskset -c")
    ap.add_argument("--cxx", default="clang++")
    ap.add_argument("--cc", default="clang")
    ap.add_argument("--jobs", type=int, default=min(6, os.cpu_count() or 4))
    ap.add_argument("--rebuild-libs", action="store_true")
    ap.add_argument("--build-dir", default=str(WORK_DIR / "json-guinea-pigs-build"))
    ap.add_argument("--out", required=True, help="Path for combined JSON receipt")
    args = ap.parse_args()

    variants = [parse_variant_arg(v) for v in args.variants]
    build_root = Path(args.build_dir).resolve()
    build_root.mkdir(parents=True, exist_ok=True)
    cxx_ver = get_compiler_version(args.cxx)

    print(f"Compiler: {cxx_ver}")
    print(f"Build root: {build_root}")
    print(f"Variants: {', '.join(f'{k}={p}' for k, p in variants)}")

    drv = build_driver(args.cxx, build_root)
    build_info: dict[str, Any] = {}
    so_args: list[str] = []

    for label, src in variants:
        lib_dir = build_root / f"lib_{label}"
        lib_path, lib_meta = build_libreflectcpp(
            label, src, lib_dir,
            cxx=args.cxx, cc=args.cc, cxx_version=cxx_ver,
            rebuild=args.rebuild_libs, jobs=args.jobs,
        )
        so_path, suite_meta = build_variant_so(
            label, src, lib_path, build_root,
            cxx=args.cxx, jobs=args.jobs,
        )
        build_info[label] = {
            "source_dir": str(src),
            "lib": lib_meta,
            "suite": suite_meta,
        }
        so_args.append(f"{label}:{so_path}")
        print(
            f"  [{label}] head={lib_meta['git_head']} "
            f"lib={lib_meta['lib_bytes']/1024:.1f}KiB "
            f"objs={suite_meta['total_obj_bytes']/1024:.1f}KiB "
            f"so={suite_meta['so_bytes']/1024:.1f}KiB "
            f"compile={suite_meta['total_compile_s']:.2f}s"
        )

    raw_json = build_root / "driver_raw.json"
    cmd = [
        "taskset", "-c", str(args.core),
        str(drv),
        str(DATA_DIR),
        str(args.rounds),
        str(raw_json),
        *so_args,
    ]
    print(f"\nRunning on core {args.core} ({args.rounds} rounds)...")
    res = subprocess.run(cmd, check=False)
    if res.returncode != 0:
        return res.returncode

    driver_data = json.loads(raw_json.read_text())

    # Compute geomeans vs V0
    labels = driver_data["variants"]
    geomeans: dict[str, dict[str, float]] = {}
    for lbl in labels:
        all_r = [c["variants"][lbl]["speedup_vs_v0"] for c in driver_data["cases"]]
        read_r = [c["variants"][lbl]["speedup_vs_v0"] for c in driver_data["cases"] if c["direction"] == "read"]
        write_r = [c["variants"][lbl]["speedup_vs_v0"] for c in driver_data["cases"] if c["direction"] == "write"]
        geomeans[lbl] = {
            "all_vs_v0": round(geomean(all_r), 4),
            "read_vs_v0": round(geomean(read_r), 4),
            "write_vs_v0": round(geomean(write_r), 4),
        }

    if len(labels) >= 2:
        print("\nGeomean speedups vs", labels[0] + ":")
        for lbl in labels[1:]:
            g = geomeans[lbl]
            print(f"  {lbl}: All={g['all_vs_v0']:.3f}x | Read={g['read_vs_v0']:.3f}x | Write={g['write_vs_v0']:.3f}x")

    out_path = Path(args.out).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    combined = {
        "timestamp_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "host": {
            "platform": platform.platform(),
            "machine": platform.machine(),
            "cxx": args.cxx,
            "cxx_version": cxx_ver,
            "pinned_core": args.core,
        },
        "rounds": driver_data["rounds"],
        "golden_parity": driver_data["golden_parity"],
        "variants": labels,
        "build": build_info,
        "geomeans": geomeans,
        "cases": driver_data["cases"],
    }
    out_path.write_text(json.dumps(combined, indent=2) + "\n")
    print(f"\nSaved receipt: {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
