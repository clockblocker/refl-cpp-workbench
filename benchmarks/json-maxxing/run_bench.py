#!/usr/bin/env python3
"""
Core-pinned single-process dlopen() real-project JSON benchmark & golden-parity suite
for clockblocker/reflect-cpp.

Example:
  python3 benchmarks/json-maxxing/run_bench.py \
      --variants V0_main=.work/reflect-cpp/wt-A V1_uq=.work/reflect-cpp/wt-B \
      --rounds 15 --out /tmp/json_maxxing_results.json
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


def _resolve_work_dir() -> Path:
    local = WORKBENCH_ROOT / ".work"
    if local.exists():
        return local
    try:
        common = subprocess.check_output(
            ["git", "-C", str(WORKBENCH_ROOT), "rev-parse", "--git-common-dir"],
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
        cand = (WORKBENCH_ROOT / common).resolve().parent / ".work"
        if cand.exists():
            return cand
    except Exception:
        pass
    return local


WORK_DIR = _resolve_work_dir()
REPOS_DIR = WORK_DIR / "repos"
STUBS_DIR = WORKBENCH_ROOT / "targets" / "consumer-runtime" / "stubs"
DATA_DIR = SUITE_DIR / "data"

TU_SPECS: list[tuple[str, str]] = [
    ("official", "suite_official.cpp"),
    ("slang", "suite_slang.cpp"),
    ("fanuc", "suite_fanuc.cpp"),
    ("wolf", "suite_wolf.cpp"),
    ("moqx", "suite_moqx.cpp"),
    ("holoscan", "suite_holoscan.cpp"),
    ("glaze_pub", "suite_glaze_pub.cpp"),
    ("registry", "suite_registry.cpp"),
]

GLAZE_TU_SPECS: list[tuple[str, str]] = [
    ("official", "glaze/suite_glaze_official.cpp"),
    ("fanuc", "glaze/suite_glaze_fanuc.cpp"),
    ("wolf", "glaze/suite_glaze_wolf.cpp"),
    ("moqx", "glaze/suite_glaze_moqx.cpp"),
    ("holoscan", "glaze/suite_glaze_holoscan.cpp"),
    ("glaze_pub", "glaze/suite_glaze_pub.cpp"),
    ("registry", "glaze/suite_glaze_registry.cpp"),
]

INREPO_TU_SPECS: list[tuple[str, str]] = [
    ("strings", "inrepo/rfl_strings.cpp"),
    ("big_mixed", "inrepo/rfl_big_mixed.cpp"),
    ("discord", "inrepo/rfl_discord.cpp"),
    ("numbers", "inrepo/rfl_numbers.cpp"),
    ("generic", "inrepo/rfl_generic.cpp"),
    ("registry", "inrepo/rfl_registry.cpp"),
]

INREPO_GLAZE_TU_SPECS: list[tuple[str, str]] = [
    ("strings", "inrepo/glaze_strings.cpp"),
    ("big_mixed", "inrepo/glaze_big_mixed.cpp"),
    ("discord", "inrepo/glaze_discord.cpp"),
    ("numbers", "inrepo/glaze_numbers.cpp"),
    ("generic", "inrepo/glaze_generic.cpp"),
    ("registry", "inrepo/glaze_registry.cpp"),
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


def get_git_describe(repo: Path) -> str:
    try:
        res = run_cmd(["git", "-C", str(repo), "describe", "--tags", "--always"])
        return res.stdout.strip()
    except Exception:
        return get_git_head(repo)


def compute_lib_fingerprint(src: Path, cxx: str, cc: str, cxx_version: str) -> dict[str, Any]:
    """Fingerprint reflect-cpp checkout by git HEAD + mtimes/sizes of source tree."""
    head = get_git_head(src)
    h = hashlib.sha256()
    h.update(head.encode())
    h.update(cxx.encode())
    h.update(cc.encode())
    h.update(cxx_version.encode())

    watched_roots = [src / "include", src / "src", src / "CMakeLists.txt", src / "cmake"]
    entries: list[str] = []
    for root in watched_roots:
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


def parse_variant_arg(raw: str) -> tuple[str, str, Path]:
    if "=" in raw:
        label, rhs = raw.split("=", 1)
    elif ":" in raw:
        label, rhs = raw.split(":", 1)
    else:
        raise ValueError(
            f"Invalid variant spec '{raw}'; expected LABEL=/path/to/checkout "
            f"or LABEL=glaze:/path/to/glaze or LABEL=glaze-default:/path/to/glaze"
        )
    label = label.strip()
    if not label:
        raise ValueError(f"Empty variant label in '{raw}'")

    explicit_kind: str | None = None
    path_str = rhs
    for prefix, mapped in (
        ("glaze-strict:", "glaze-strict"),
        ("glaze-default:", "glaze-default"),
        ("glaze:", "glaze-strict"),
        ("rfl:", "reflect-cpp"),
        ("reflect-cpp:", "reflect-cpp"),
    ):
        if rhs.startswith(prefix):
            explicit_kind = mapped
            path_str = rhs[len(prefix):]
            break

    path = Path(path_str).expanduser().resolve()
    is_glaze = (path / "include" / "glaze" / "glaze.hpp").is_file()
    is_rfl = (path / "CMakeLists.txt").is_file() and (path / "include" / "rfl.hpp").is_file()

    if explicit_kind in ("glaze-strict", "glaze-default"):
        if not is_glaze:
            raise FileNotFoundError(f"Not a Glaze checkout (missing include/glaze/glaze.hpp): {path}")
        return label, explicit_kind, path
    if explicit_kind == "reflect-cpp":
        if not is_rfl:
            raise FileNotFoundError(f"Not a reflect-cpp checkout: {path}")
        return label, "reflect-cpp", path

    if is_rfl:
        return label, "reflect-cpp", path
    if is_glaze:
        return label, "glaze-strict", path
    raise FileNotFoundError(f"Not a reflect-cpp or Glaze checkout: {path}")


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
            old_fp = json.loads(fp_path.read_text())
            if old_fp == fp:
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
            "-DREFLECTCPP_USE_VCPKG=OFF",
            "-DREFLECTCPP_USE_BUNDLED_DEPENDENCIES=ON",
            "-DREFLECTCPP_JSON=ON",
        ]
        res = run_cmd(cmake_cmd, check=False)
        if res.returncode != 0:
            sys.stderr.write(res.stdout + "\n" + res.stderr + "\n")
            raise RuntimeError(f"cmake configure failed for {label}")
        build_res = run_cmd(["cmake", "--build", str(bdir), f"-j{jobs}"], check=False)
        if build_res.returncode != 0:
            sys.stderr.write(build_res.stdout + "\n" + build_res.stderr + "\n")
            raise RuntimeError(f"cmake build failed for {label}")
        if not lib_path.is_file():
            raise FileNotFoundError(f"Expected {lib_path} after build")
        fp_path.write_text(json.dumps(fp, indent=2))
    build_s = time.perf_counter() - t0

    return lib_path, {
        "cached": cached,
        "git_head": fp["git_head"],
        "lib_build_s": round(build_s, 3),
        "lib_bytes": lib_path.stat().st_size,
    }


def tu_extra_includes(tu_name: str) -> list[Path]:
    slang = REPOS_DIR / "slang-server"
    fanuc = REPOS_DIR / "fanuc-libs"
    wolf = REPOS_DIR / "wolf"
    moqx = REPOS_DIR / "moqx"
    if tu_name == "slang":
        return [slang / "include", slang / "include" / "lsp"]
    if tu_name == "fanuc":
        return [fanuc / "fanuc_libs" / "rmi" / "include"]
    if tu_name == "wolf":
        return [STUBS_DIR, wolf / "src" / "moonlight-server"]
    if tu_name == "moqx":
        return [
            moqx / "src",
            fanuc / "fanuc_libs" / "dependencies" / "yaml-cpp" / "include",
        ]
    return []


def compile_single_tu(
    cxx: str,
    src_checkout: Path,
    lib_bdir: Path,
    tu_name: str,
    tu_file: str,
    obj_path: Path,
    write_reuse: bool = False,
) -> tuple[str, float, int]:
    cmd = [
        cxx,
        "-O3",
        "-DNDEBUG",
        "-std=c++20",
        "-fPIC",
        "-fvisibility=hidden",
        f"-DBENCH_WRITE_REUSE={1 if write_reuse else 0}",
        f"-I{SUITE_DIR}",
        f"-I{src_checkout / 'include'}",
        f"-I{lib_bdir / 'include'}",
        f"-I{src_checkout / 'include' / 'rfl' / 'thirdparty'}",
    ]
    for inc in tu_extra_includes(tu_name):
        cmd.append(f"-I{inc}")
    cmd.extend(["-c", str(SUITE_DIR / tu_file), "-o", str(obj_path)])

    t0 = time.perf_counter()
    res = run_cmd(cmd, check=False)
    elapsed = time.perf_counter() - t0
    if res.returncode != 0:
        sys.stderr.write(f"FAILED compiling {tu_file}:\n{res.stderr}\n")
        raise RuntimeError(f"compile failed for {tu_file}")
    return tu_name, elapsed, obj_path.stat().st_size


def build_variant_so(
    label: str,
    src: Path,
    lib_bdir: Path,
    lib_path: Path,
    out_dir: Path,
    *,
    cxx: str,
    compile_jobs: int,
    tu_specs: list[tuple[str, str]] = TU_SPECS,
    write_reuse: bool = False,
) -> tuple[Path, dict[str, Any]]:
    obj_dir = out_dir / f"objs_{label}"
    obj_dir.mkdir(parents=True, exist_ok=True)
    so_path = out_dir / f"{label}.so"

    tu_metrics: dict[str, dict[str, Any]] = {}
    obj_paths: list[Path] = []

    if compile_jobs <= 1:
        for tu_name, tu_file in tu_specs:
            obj_path = obj_dir / f"{tu_name}.o"
            _, elapsed, sz = compile_single_tu(
                cxx, src, lib_bdir, tu_name, tu_file, obj_path, write_reuse=write_reuse
            )
            tu_metrics[tu_name] = {"compile_s": round(elapsed, 3), "obj_bytes": sz}
            obj_paths.append(obj_path)
    else:
        with concurrent.futures.ThreadPoolExecutor(max_workers=compile_jobs) as pool:
            futs = {}
            for tu_name, tu_file in tu_specs:
                obj_path = obj_dir / f"{tu_name}.o"
                obj_paths.append(obj_path)
                futs[
                    pool.submit(
                        compile_single_tu,
                        cxx,
                        src,
                        lib_bdir,
                        tu_name,
                        tu_file,
                        obj_path,
                        write_reuse,
                    )
                ] = tu_name
            for fut in concurrent.futures.as_completed(futs):
                tu_name, elapsed, sz = fut.result()
                tu_metrics[tu_name] = {"compile_s": round(elapsed, 3), "obj_bytes": sz}
        # Preserve canonical TU ordering
        tu_metrics = {tu_name: tu_metrics[tu_name] for tu_name, _ in tu_specs}

    t_link0 = time.perf_counter()
    link_cmd = [
        cxx,
        "-O3",
        "-shared",
        "-fPIC",
        "-Wl,--exclude-libs,ALL",
        *[str(p) for p in obj_paths],
        str(lib_path),
        "-o",
        str(so_path),
    ]
    res = run_cmd(link_cmd, check=False)
    link_s = time.perf_counter() - t_link0
    if res.returncode != 0:
        sys.stderr.write(res.stderr + "\n")
        raise RuntimeError(f"link failed for {label}.so")

    total_compile_s = sum(m["compile_s"] for m in tu_metrics.values())
    total_obj_bytes = sum(m["obj_bytes"] for m in tu_metrics.values())
    return so_path, {
        "tus": tu_metrics,
        "total_compile_s": round(total_compile_s, 3),
        "total_obj_bytes": total_obj_bytes,
        "link_s": round(link_s, 3),
        "so_bytes": so_path.stat().st_size,
    }


def glaze_tu_extra_includes(tu_name: str) -> list[Path]:
    if tu_name == "fanuc":
        return [REPOS_DIR / "fanuc-libs" / "fanuc_libs" / "rmi" / "include"]
    return []


def compile_single_glaze_tu(
    cxx: str,
    glaze_checkout: Path,
    strict: bool,
    tu_name: str,
    tu_file: str,
    obj_path: Path,
    write_reuse: bool = False,
) -> tuple[str, float, int]:
    cmd = [
        cxx,
        "-O3",
        "-DNDEBUG",
        "-std=c++23",
        "-fPIC",
        "-fvisibility=hidden",
        f"-DGLAZE_BENCH_STRICT={1 if strict else 0}",
        f"-DBENCH_WRITE_REUSE={1 if write_reuse else 0}",
        f"-I{SUITE_DIR}",
        f"-I{SUITE_DIR / 'glaze'}",
        f"-I{glaze_checkout / 'include'}",
    ]
    for inc in glaze_tu_extra_includes(tu_name):
        cmd.append(f"-I{inc}")
    cmd.extend(["-c", str(SUITE_DIR / tu_file), "-o", str(obj_path)])

    t0 = time.perf_counter()
    res = run_cmd(cmd, check=False)
    elapsed = time.perf_counter() - t0
    if res.returncode != 0:
        sys.stderr.write(f"FAILED compiling {tu_file}:\n{res.stderr}\n")
        raise RuntimeError(f"compile failed for {tu_file}")
    return tu_name, elapsed, obj_path.stat().st_size


def build_glaze_variant_so(
    label: str,
    src: Path,
    strict: bool,
    out_dir: Path,
    *,
    cxx: str,
    compile_jobs: int,
    tu_specs: list[tuple[str, str]] = GLAZE_TU_SPECS,
    write_reuse: bool = False,
) -> tuple[Path, dict[str, Any]]:
    obj_dir = out_dir / f"objs_{label}"
    obj_dir.mkdir(parents=True, exist_ok=True)
    so_path = out_dir / f"{label}.so"

    tu_metrics: dict[str, dict[str, Any]] = {}
    obj_paths: list[Path] = []

    if compile_jobs <= 1:
        for tu_name, tu_file in tu_specs:
            obj_path = obj_dir / f"{tu_name}.o"
            _, elapsed, sz = compile_single_glaze_tu(
                cxx, src, strict, tu_name, tu_file, obj_path, write_reuse=write_reuse
            )
            tu_metrics[tu_name] = {"compile_s": round(elapsed, 3), "obj_bytes": sz}
            obj_paths.append(obj_path)
    else:
        with concurrent.futures.ThreadPoolExecutor(max_workers=compile_jobs) as pool:
            futs = {}
            for tu_name, tu_file in tu_specs:
                obj_path = obj_dir / f"{tu_name}.o"
                obj_paths.append(obj_path)
                futs[
                    pool.submit(
                        compile_single_glaze_tu,
                        cxx,
                        src,
                        strict,
                        tu_name,
                        tu_file,
                        obj_path,
                        write_reuse,
                    )
                ] = tu_name
            for fut in concurrent.futures.as_completed(futs):
                tu_name, elapsed, sz = fut.result()
                tu_metrics[tu_name] = {"compile_s": round(elapsed, 3), "obj_bytes": sz}
        tu_metrics = {tu_name: tu_metrics[tu_name] for tu_name, _ in tu_specs}

    t_link0 = time.perf_counter()
    link_cmd = [
        cxx,
        "-O3",
        "-shared",
        "-fPIC",
        "-Wl,--exclude-libs,ALL",
        *[str(p) for p in obj_paths],
        "-o",
        str(so_path),
    ]
    res = run_cmd(link_cmd, check=False)
    link_s = time.perf_counter() - t_link0
    if res.returncode != 0:
        sys.stderr.write(res.stderr + "\n")
        raise RuntimeError(f"link failed for {label}.so")

    total_compile_s = sum(m["compile_s"] for m in tu_metrics.values())
    total_obj_bytes = sum(m["obj_bytes"] for m in tu_metrics.values())
    return so_path, {
        "tus": tu_metrics,
        "total_compile_s": round(total_compile_s, 3),
        "total_obj_bytes": total_obj_bytes,
        "link_s": round(link_s, 3),
        "so_bytes": so_path.stat().st_size,
    }


def build_driver(cxx: str, out_dir: Path, rebuild: bool) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    driver_bin = out_dir / "driver"
    driver_src = SUITE_DIR / "driver.cpp"
    api_hdr = SUITE_DIR / "suite_api.h"
    need = rebuild or not driver_bin.is_file()
    if not need:
        bin_mtime = driver_bin.stat().st_mtime_ns
        if driver_src.stat().st_mtime_ns > bin_mtime or api_hdr.stat().st_mtime_ns > bin_mtime:
            need = True
    if need:
        res = run_cmd(
            [cxx, "-O3", "-DNDEBUG", "-std=c++20", f"-I{SUITE_DIR}", str(driver_src), "-ldl", "-o", str(driver_bin)],
            check=False,
        )
        if res.returncode != 0:
            sys.stderr.write(res.stderr + "\n")
            raise RuntimeError("Failed compiling driver.cpp")
    return driver_bin


def locate_datasets(variants: list[tuple[str, str, Path]]) -> tuple[Path, Path, Path]:
    citm = WORK_DIR / "caches" / "datasets" / "citm_catalog.json"
    if not citm.is_file():
        raise FileNotFoundError(f"Missing CITM dataset: {citm}")

    canada = None
    licenses = None
    candidates = [src for _, kind, src in variants if kind == "reflect-cpp"] + [
        WORK_DIR / "reflect-cpp" / "wt-A"
    ]
    for cand in candidates:
        c = cand / "benchmarks" / "data" / "canada.json"
        l = cand / "benchmarks" / "data" / "licenses.json"
        if canada is None and c.is_file():
            canada = c
        if licenses is None and l.is_file():
            licenses = l
    if canada is None or licenses is None:
        raise FileNotFoundError("Could not locate canada.json and licenses.json in reflect-cpp checkouts")
    return citm, canada, licenses


def geomean(vals: list[float]) -> float:
    if not vals:
        return 1.0
    return math.exp(sum(math.log(v) for v in vals) / len(vals))


def build_buckets(cases: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    raw: dict[str, list[dict[str, Any]]] = {
        "All": cases,
        "Reads": [c for c in cases if c["direction"] == "read"],
        "Writes": [c for c in cases if c["direction"] == "write"],
        "Real-Consumers": [c for c in cases if c["category"] == "consumer"],
        "Official": [c for c in cases if c["category"] in ("official", "synthetic")],
        "Glaze-Published": [c for c in cases if c["category"] == "glaze_pub"],
    }
    buckets = {k: v for k, v in raw.items() if v}
    # Add per-consumer sub-buckets (main suite)
    for cons in ("slang", "fanuc", "wolf", "moqx", "holoscan"):
        sub = [c for c in cases if c.get("consumer") == cons]
        if sub:
            buckets[f"Consumer:{cons}"] = sub
    # Add per-group sub-buckets (glaze-inrepo suite)
    for grp in ("strings", "big_mixed", "discord", "numbers", "generic"):
        sub = [c for c in cases if c.get("category") == "inrepo" and c.get("consumer") == grp]
        if sub:
            buckets[f"InRepo:{grp}"] = sub
    return buckets


def compute_geomeans(
    cases: list[dict[str, Any]],
    variant_labels: list[str],
    ratio_key: str = "speedup_vs_v0",
) -> dict[str, dict[str, float]]:
    buckets = build_buckets(cases)
    out: dict[str, dict[str, float]] = {}
    for bname, bcases in buckets.items():
        out[bname] = {}
        for label in variant_labels:
            ratios = [c["variants"][label][ratio_key] for c in bcases]
            out[bname][label] = round(geomean(ratios), 4)
    return out


def fmt_kib(nbytes: int) -> str:
    return f"{nbytes / 1024.0:,.1f} KiB"


def print_markdown_report(
    variant_labels: list[str],
    build_info: dict[str, Any],
    cases: list[dict[str, Any]],
    geomeans: dict[str, dict[str, float]],
    rounds: int,
    core: int,
    cxx_version: str,
    *,
    suite_name: str = "main",
    tu_specs: list[tuple[str, str]] = TU_SPECS,
) -> None:
    base = variant_labels[0]
    title_tag = "GLAZE IN-REPO BENCHMARK REPORT" if suite_name == "glaze-inrepo" else "JSON-MAXXING BENCHMARK REPORT"
    print("\n" + "=" * 80)
    print(f"{title_tag} ({len(cases)} workloads, {rounds} cyclic rounds, core={core})")
    print(f"Compiler: {cxx_version}")
    print("=" * 80)

    # 1. Build & binary size summary
    print("\n### Build & Binary Sizes\n")
    print("| Variant | Kind | Commit | Library | Total `.o` | `.so` | Total Compile (s) |")
    print("|---|---|---|---:|---:|---:|---:|")
    for label in variant_labels:
        bi = build_info[label]
        kind = bi.get("kind", "reflect-cpp")
        commit_str = bi["lib"].get("git_describe") or bi["lib"]["git_head"]
        if kind != "reflect-cpp":
            lib_col = "header-only"
        else:
            cached_tag = " (cached)" if bi["lib"]["cached"] else ""
            lib_col = f"{fmt_kib(bi['lib']['lib_bytes'])}{cached_tag}"
        print(
            f"| `{label}` | `{kind}` | `{commit_str}` | "
            f"{lib_col} | "
            f"{fmt_kib(bi['suite']['total_obj_bytes'])} | "
            f"{fmt_kib(bi['suite']['so_bytes'])} | "
            f"{bi['suite']['total_compile_s']:.2f}s |"
        )

    # 2. Per-TU compile time & .o size
    print("\n### Per-TU Compile Time & Object Size\n")
    hdr = "| TU |" + "".join(f" `{lbl}` time / `.o` |" for lbl in variant_labels)
    sep = "|---|" + "---|" * len(variant_labels)
    print(hdr)
    print(sep)
    for tu_name, _ in tu_specs:
        row = f"| `{tu_name}` |"
        for label in variant_labels:
            tus = build_info[label]["suite"]["tus"]
            if tu_name in tus:
                m = tus[tu_name]
                row += f" {m['compile_s']:.2f}s / {fmt_kib(m['obj_bytes'])} |"
            else:
                row += " — |"
        print(row)

    # 3. Per-workload performance table
    print("\n### Per-Workload Performance (Median, Cyclic-Interleaved)\n")
    hdr = f"| Workload | Group | Dir | Bytes | `{base}` us | `{base}` MB/s |"
    sep = "|---|---|---|---:|---:|---:|"
    for label in variant_labels[1:]:
        hdr += f" `{label}` us | `{label}` MB/s | `{label}` vs `{base}` | IQR% |"
        sep += "---:|---:|---:|---:|"
    print(hdr)
    print(sep)

    for c in cases:
        v0 = c["variants"][base]
        group = c["consumer"] if c["category"] in ("consumer", "inrepo", "glaze_pub") else c["category"]
        row = (
            f"| `{c['name']}` | {group} | {c['direction']} | "
            f"{int(round(c['bytes_per_iter'])):,} | "
            f"{v0['med_us']:.2f} | {v0['med_mb_s']:.1f} |"
        )
        for label in variant_labels[1:]:
            vk = c["variants"][label]
            row += (
                f" {vk['med_us']:.2f} | {vk['med_mb_s']:.1f} | "
                f"**{vk['speedup_vs_v0']:.2f}x** | {vk['iqr_ratio_v0_pct']:.1f}% |"
            )
        print(row)

    # 4. Geomeans table
    print("\n### Speedup Geomeans (vs `" + base + "`)\n")
    hdr = "| Bucket | Count |" + "".join(f" `{lbl}` |" for lbl in variant_labels)
    sep = "|---|---:|" + "---:|" * len(variant_labels)
    print(hdr)
    print(sep)
    bucket_counts = {k: len(v) for k, v in build_buckets(cases).items()}

    for bname, gm_map in geomeans.items():
        row = f"| **{bname}** | {bucket_counts[bname]} |"
        for label in variant_labels:
            row += f" **{gm_map[label]:.3f}x** |"
        print(row)
    print()


def main() -> int:
    parser = argparse.ArgumentParser(description="Core-pinned single-process dlopen() reflect-cpp JSON benchmark suite")
    parser.add_argument(
        "--variants",
        nargs="+",
        required=True,
        help="List of LABEL=/path/to/reflect-cpp entries (first variant is V0 baseline)",
    )
    parser.add_argument("--rounds", type=int, default=15, help="Micro-interleaved cyclic rounds (default: 15)")
    parser.add_argument("--out", type=Path, default=None, help="Output JSON results path")
    parser.add_argument("--rebuild", action="store_true", help="Force rebuild of libreflectcpp.a and driver")
    parser.add_argument(
        "--build-dir",
        type=Path,
        default=WORK_DIR / "json-maxxing-build",
        help="Build cache directory (default: .work/json-maxxing-build)",
    )
    parser.add_argument("--core", type=int, default=0, help="CPU core for taskset pinning (-1 to disable, default: 0)")
    parser.add_argument("--cxx", default="clang++", help="C++ compiler (default: clang++)")
    parser.add_argument("--cc", default="clang", help="C compiler (default: clang)")
    parser.add_argument(
        "--compile-jobs",
        type=int,
        default=1,
        help="Parallel jobs when compiling suite TUs (default: 1 for clean per-TU compile times)",
    )
    parser.add_argument(
        "--lib-jobs",
        type=int,
        default=max(1, min(os.cpu_count() or 4, 8)),
        help="Parallel jobs for building libreflectcpp.a",
    )
    parser.add_argument(
        "--allow-subset",
        action="store_true",
        help="Match common workloads by name across variants with different case counts",
    )
    parser.add_argument(
        "--allow-golden-diff",
        action="store_true",
        help="Allow cross-library formatting differences in golden_hex while requiring ok=1",
    )
    parser.add_argument(
        "--suite",
        choices=("main", "glaze-inrepo", "forum", "base64"),
        default="main",
        help="Run the historical suite, Glaze comparison, V2EX forum replay or Bytestring codec",
    )
    parser.add_argument(
        "--cross-lib",
        action="store_true",
        help="Shorthand for --allow-subset --allow-golden-diff (auto-enabled when mixing libraries)",
    )
    parser.add_argument(
        "--write-mode",
        choices=("alloc", "reuse"),
        default="alloc",
        help="Write API mode: 'alloc' (1-arg write(obj), default) or 'reuse' (2-arg write(obj, buf) reusing capacity)",
    )
    parser.add_argument("--forum-snapshot", type=Path, help="Local V2EX cache for --suite forum")
    args = parser.parse_args()

    if args.suite in ("forum", "base64"):
        from replay_suite import run_suite
        variants = [parse_variant_arg(v) for v in args.variants]
        return run_suite(args, variants, build_libreflectcpp, get_compiler_version(args.cxx))

    write_reuse = args.write_mode == "reuse"

    variants = [parse_variant_arg(v) for v in args.variants]
    variant_labels = [lbl for lbl, _, _ in variants]
    if len(set(variant_labels)) != len(variant_labels):
        raise ValueError("Duplicate variant labels provided")

    rfl_tu_specs = INREPO_TU_SPECS if args.suite == "glaze-inrepo" else TU_SPECS
    glaze_tu_specs = INREPO_GLAZE_TU_SPECS if args.suite == "glaze-inrepo" else GLAZE_TU_SPECS

    lib_families = {"reflect-cpp" if kind == "reflect-cpp" else "glaze" for _, kind, _ in variants}
    auto_cross_lib = len(lib_families) > 1
    allow_subset = args.allow_subset or args.cross_lib or auto_cross_lib
    allow_golden_diff = args.allow_golden_diff or args.cross_lib or auto_cross_lib

    cxx_version = get_compiler_version(args.cxx)
    citm_json, canada_json, licenses_json = locate_datasets(variants)
    build_dir = args.build_dir.expanduser().resolve()
    build_dir.mkdir(parents=True, exist_ok=True)
    suite_out_dir = (build_dir / "inrepo") if args.suite == "glaze-inrepo" else build_dir
    if write_reuse:
        suite_out_dir = suite_out_dir / "reuse"
    suite_out_dir.mkdir(parents=True, exist_ok=True)

    print(f"Suite: {args.suite} (write_mode={args.write_mode})")
    print(f"Compiler: {cxx_version}")
    print(f"Build dir: {build_dir}" + (f" (suite objs: {suite_out_dir})" if suite_out_dir != build_dir else ""))
    print(f"Datasets: citm={citm_json.name}, canada={canada_json.name}, licenses={licenses_json.name}, data_dir={DATA_DIR}")

    build_info: dict[str, Any] = {}
    so_args: list[str] = []

    for label, kind, src in variants:
        print(f"\n=== [{label}] ({kind}) {src} ===")
        if kind == "reflect-cpp":
            lib_bdir = build_dir / f"lib_{label}"
            lib_path, lib_meta = build_libreflectcpp(
                label,
                src,
                lib_bdir,
                cxx=args.cxx,
                cc=args.cc,
                cxx_version=cxx_version,
                rebuild=args.rebuild,
                jobs=args.lib_jobs,
            )
            status = "reused cache" if lib_meta["cached"] else f"built in {lib_meta['lib_build_s']:.2f}s"
            print(f"  libreflectcpp.a ({lib_meta['git_head']}): {fmt_kib(lib_meta['lib_bytes'])} [{status}]")

            so_path, suite_meta = build_variant_so(
                label,
                src,
                lib_bdir,
                lib_path,
                suite_out_dir,
                cxx=args.cxx,
                compile_jobs=args.compile_jobs,
                tu_specs=rfl_tu_specs,
                write_reuse=write_reuse,
            )
        else:
            strict = (kind == "glaze-strict")
            git_head = get_git_head(src)
            git_desc = get_git_describe(src)
            lib_meta = {
                "cached": True,
                "git_head": git_head,
                "git_describe": git_desc,
                "strict": strict,
                "lib_build_s": 0.0,
                "lib_bytes": 0,
            }
            print(f"  glaze header-only ({git_desc}, strict={strict})")
            so_path, suite_meta = build_glaze_variant_so(
                label,
                src,
                strict,
                suite_out_dir,
                cxx=args.cxx,
                compile_jobs=args.compile_jobs,
                tu_specs=glaze_tu_specs,
                write_reuse=write_reuse,
            )

        print(
            f"  {label}.so: {fmt_kib(suite_meta['so_bytes'])} "
            f"(objs={fmt_kib(suite_meta['total_obj_bytes'])}, "
            f"compile={suite_meta['total_compile_s']:.2f}s, link={suite_meta['link_s']:.2f}s)"
        )
        build_info[label] = {
            "kind": kind,
            "source_dir": str(src),
            "lib": lib_meta,
            "suite": suite_meta,
        }
        so_args.append(f"{label}:{so_path}")

    driver_bin = build_driver(args.cxx, build_dir, args.rebuild)
    raw_driver_json = suite_out_dir / "driver_raw.json"

    cmd: list[str] = []
    if args.core >= 0 and shutil.which("taskset"):
        cmd.extend(["taskset", "-c", str(args.core)])
    cmd.append(str(driver_bin))
    cmd.append("--quiet-table")
    if allow_subset and allow_golden_diff:
        cmd.append("--cross-lib")
    else:
        if allow_subset:
            cmd.append("--allow-subset")
        if allow_golden_diff:
            cmd.append("--allow-golden-diff")
    cmd.extend(
        [
            str(citm_json),
            str(canada_json),
            str(licenses_json),
            str(DATA_DIR),
            str(args.rounds),
            str(raw_driver_json),
            *so_args,
        ]
    )

    print(f"\n=== Running driver ({args.rounds} rounds, core={args.core}) ===")
    res = subprocess.run(cmd, check=False)
    if res.returncode != 0:
        sys.stderr.write(f"Driver failed with exit code {res.returncode}\n")
        return res.returncode

    driver_data = json.loads(raw_driver_json.read_text())
    cases = driver_data["cases"]
    geomeans = compute_geomeans(cases, variant_labels, "speedup_vs_v0")
    geomeans_vs_v2 = (
        compute_geomeans(cases, variant_labels, "speedup_vs_v2")
        if len(variant_labels) >= 3
        else None
    )

    print_markdown_report(
        variant_labels,
        build_info,
        cases,
        geomeans,
        args.rounds,
        args.core,
        cxx_version,
        suite_name=args.suite,
        tu_specs=rfl_tu_specs,
    )

    full_results: dict[str, Any] = {
        "suite": args.suite,
        "write_mode": args.write_mode,
        "timestamp_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "host": {
            "platform": platform.platform(),
            "machine": platform.machine(),
            "cxx": args.cxx,
            "cxx_version": cxx_version,
            "core": args.core,
        },
        "rounds": args.rounds,
        "golden_parity": driver_data["golden_parity"],
        "all_ok": driver_data.get("all_ok", True),
        "golden_exact_matches": driver_data.get("golden_exact_matches", len(cases)),
        "golden_diffs": driver_data.get("golden_diffs", 0),
        "variants": variant_labels,
        "build": build_info,
        "geomeans": geomeans,
        "cases": cases,
    }
    if geomeans_vs_v2 is not None:
        full_results["geomeans_vs_v2"] = geomeans_vs_v2
    if args.out is not None:
        out_path = args.out.expanduser().resolve()
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(full_results, indent=2) + "\n")
        print(f"Wrote results JSON to {out_path}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
