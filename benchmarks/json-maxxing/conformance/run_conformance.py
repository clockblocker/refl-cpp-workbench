#!/usr/bin/env python3
"""
Unified 3-Tier External JSON Conformance & OSS Torture Guard Runner (Issue #103).

Compiles and runs Tier 0 (inline conformance + guard-page + Waves 1-4 + compile
probes), Tier 1 (611 MIT ibireme/yyjson fixtures), and/or Tier 2 (extended
nightly IEEE-754 + Unicode oracle) against ANY reflect-cpp checkout (Core #335
or Stack +3 tip) and writes a structured JSON summary report.

Example:
  python3 benchmarks/json-maxxing/conformance/run_conformance.py \
      --reflect-cpp /path/to/reflect-cpp \
      --tier 0 --sanitizers --compiler clang++ --jobs 1 \
      --out /tmp/conformance_report.json
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

CONFORMANCE_DIR = Path(__file__).resolve().parent
WORKBENCH_ROOT = CONFORMANCE_DIR.parents[2]
FIXTURES_DIR = CONFORMANCE_DIR / "fixtures" / "yyjson_mit"
PROBES_DIR = CONFORMANCE_DIR / "probes"

COMPILE_PROBES: list[tuple[str, str, str]] = [
    ("PROBE-LR1", "wave2", "probe_lr1_skip_incomplete.cpp"),
    ("PROBE-W2R4", "wave2-3", "probe_w2r4_clang_op_lshift.cpp"),
    ("PROBE-W3C6", "wave3", "probe_w3c6_stream_io_include_order.cpp"),
    ("PROBE-W3A1", "wave3", "probe_w3a1_const_move_only.cpp"),
    ("PROBE-NEW1", "new-finding", "probe_new1_wrapper_extra_fields_atomic.cpp"),
]


def resolve_work_dir() -> Path:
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


def run_cmd(
    cmd: list[str],
    *,
    env: dict[str, str] | None = None,
    capture: bool = True,
    check: bool = False,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        check=check,
        text=True,
        env=env,
        stdout=subprocess.PIPE if capture else None,
        stderr=subprocess.PIPE if capture else None,
    )


def infer_c_compiler(cxx: str) -> str:
    base = Path(cxx).name
    if "clang++" in base:
        cand = cxx.replace("clang++", "clang")
        if shutil.which(cand):
            return cand
        return "clang"
    if "g++" in base:
        cand = cxx.replace("g++", "gcc")
        if shutil.which(cand):
            return cand
        return "gcc"
    return "cc"


def get_compiler_version(cxx: str) -> str:
    res = run_cmd([cxx, "--version"])
    return res.stdout.splitlines()[0].strip() if res.stdout else cxx


def get_git_head(repo: Path) -> str:
    try:
        res = run_cmd(["git", "-C", str(repo), "rev-parse", "--short=12", "HEAD"])
        if res.returncode == 0 and res.stdout.strip():
            return res.stdout.strip()
    except Exception:
        pass
    return "unknown"


def compute_lib_fingerprint(
    src: Path, cxx: str, cc: str, cxx_version: str, sanitizers: bool
) -> dict[str, Any]:
    head = get_git_head(src)
    h = hashlib.sha256()
    for part in (head, cxx, cc, cxx_version, f"san={sanitizers}"):
        h.update(part.encode())
        h.update(b"\0")

    watched = [src / "include", src / "src", src / "CMakeLists.txt", src / "cmake"]
    entries: list[str] = []
    for root in watched:
        if not root.exists():
            continue
        if root.is_file():
            st = root.stat()
            entries.append(f"{root.relative_to(src)}:{st.st_size}:{st.st_mtime_ns}")
        else:
            for p in sorted(root.rglob("*")):
                if p.is_file():
                    st = p.stat()
                    entries.append(
                        f"{p.relative_to(src)}:{st.st_size}:{st.st_mtime_ns}"
                    )
    for line in entries:
        h.update(line.encode())
        h.update(b"\n")
    return {
        "git_head": head,
        "cxx": cxx,
        "cc": cc,
        "cxx_version": cxx_version,
        "sanitizers": sanitizers,
        "tree_digest": h.hexdigest(),
        "file_count": len(entries),
    }


def build_libreflectcpp(
    src: Path,
    bdir: Path,
    *,
    cxx: str,
    cc: str,
    cxx_version: str,
    sanitizers: bool,
    rebuild: bool,
    jobs: int,
) -> tuple[Path, dict[str, Any]]:
    lib_path = bdir / "libreflectcpp.a"
    fp_path = bdir / ".lib_fingerprint.json"
    fp = compute_lib_fingerprint(src, cxx, cc, cxx_version, sanitizers)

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

        generator = "Ninja" if shutil.which("ninja") else "Unix Makefiles"
        build_type = "RelWithDebInfo" if sanitizers else "Release"
        san_flags = (
            "-O1 -gline-tables-only -fno-omit-frame-pointer "
            "-fsanitize=address,undefined -fno-sanitize-recover=all"
            if sanitizers
            else ""
        )
        cmake_cmd = [
            "cmake",
            "-S", str(src),
            "-B", str(bdir),
            "-G", generator,
            f"-DCMAKE_BUILD_TYPE={build_type}",
            f"-DCMAKE_CXX_COMPILER={cxx}",
            f"-DCMAKE_C_COMPILER={cc}",
            "-DREFLECTCPP_BUILD_SHARED=OFF",
            "-DREFLECTCPP_BUILD_TESTS=OFF",
            "-DREFLECTCPP_BUILD_BENCHMARKS=OFF",
            "-DREFLECTCPP_USE_VCPKG=OFF",
            "-DREFLECTCPP_USE_BUNDLED_DEPENDENCIES=ON",
            "-DREFLECTCPP_JSON=ON",
        ]
        if sanitizers:
            cmake_cmd.extend([
                f"-DCMAKE_CXX_FLAGS={san_flags}",
                f"-DCMAKE_C_FLAGS={san_flags}",
            ])

        cfg_res = run_cmd(cmake_cmd)
        if cfg_res.returncode != 0:
            sys.stderr.write(cfg_res.stdout + "\n" + cfg_res.stderr + "\n")
            raise RuntimeError(f"cmake configure failed for {src}")

        bld_res = run_cmd(["cmake", "--build", str(bdir), f"-j{jobs}"])
        if bld_res.returncode != 0:
            sys.stderr.write(bld_res.stdout + "\n" + bld_res.stderr + "\n")
            raise RuntimeError(f"cmake build failed for {src}")

        if not lib_path.is_file():
            # Some generators place archives in a nested path
            found = list(bdir.rglob("libreflectcpp.a"))
            if found:
                lib_path = found[0]
            else:
                raise FileNotFoundError(f"Expected libreflectcpp.a in {bdir}")
        fp_path.write_text(json.dumps(fp, indent=2))
    elapsed_s = time.perf_counter() - t0
    return lib_path, {
        "cached": cached,
        "git_head": fp["git_head"],
        "build_s": round(elapsed_s, 3),
        "lib_path": str(lib_path),
        "lib_bytes": lib_path.stat().st_size,
    }


def compile_binary(
    cxx: str,
    src_checkout: Path,
    lib_bdir: Path,
    lib_path: Path,
    cpp_path: Path,
    bin_path: Path,
    *,
    sanitizers: bool,
    extra_defines: list[str] | None = None,
) -> tuple[bool, float, str]:
    bin_path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [cxx, "-std=c++20"]
    if sanitizers:
        cmd.extend([
            "-O1", "-gline-tables-only", "-fno-omit-frame-pointer",
            "-fsanitize=address,undefined", "-fno-sanitize-recover=all",
        ])
    else:
        cmd.extend(["-O2", "-DNDEBUG"])

    cmd.extend([
        "-Wall", "-Wextra", "-Wno-unused-parameter",
        f"-I{CONFORMANCE_DIR}",
        f"-I{src_checkout / 'include'}",
        f"-I{lib_bdir / 'include'}",
        f"-I{src_checkout / 'include' / 'rfl' / 'thirdparty'}",
    ])
    for d in extra_defines or []:
        cmd.append(f"-D{d}")
    cmd.extend([str(cpp_path), str(lib_path), "-o", str(bin_path)])

    t0 = time.perf_counter()
    res = run_cmd(cmd)
    elapsed_s = time.perf_counter() - t0
    diag = (res.stderr or res.stdout or "").strip()
    return res.returncode == 0, elapsed_s, diag


def sanitizer_env(sanitizers: bool) -> dict[str, str]:
    env = dict(os.environ)
    if sanitizers:
        env.setdefault("ASAN_OPTIONS", "detect_leaks=1:abort_on_error=0:halt_on_error=1")
        env.setdefault("UBSAN_OPTIONS", "print_stacktrace=1:halt_on_error=1")
    return env


def run_compile_probes(
    cxx: str,
    src_checkout: Path,
    lib_bdir: Path,
    lib_path: Path,
    bin_dir: Path,
    *,
    sanitizers: bool,
) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    env = sanitizer_env(sanitizers)

    for probe_id, category, filename in COMPILE_PROBES:
        cpp_path = PROBES_DIR / filename
        bin_path = bin_dir / f"{probe_id.lower()}"
        ok, compile_s, diag = compile_binary(
            cxx, src_checkout, lib_bdir, lib_path, cpp_path, bin_path,
            sanitizers=sanitizers,
        )
        if not ok:
            first_err = ""
            for line in diag.splitlines():
                if "error:" in line:
                    first_err = line.strip()
                    break
            if not first_err and diag:
                first_err = diag.splitlines()[0].strip()
            rec = {
                "id": probe_id,
                "category": category,
                "file": filename,
                "status": "fail",
                "stage": "compile",
                "compile_s": round(compile_s, 3),
                "run_ms": 0.0,
                "error": first_err,
            }
            print(
                f"[FAIL] {probe_id} ({filename}) compile failed in {compile_s:.2f}s | {first_err}"
            )
            results.append(rec)
            continue

        t0 = time.perf_counter()
        run_res = run_cmd([str(bin_path)], env=env)
        run_ms = (time.perf_counter() - t0) * 1000.0
        passed = run_res.returncode == 0
        err_msg = (run_res.stderr or run_res.stdout or "").strip()
        rec = {
            "id": probe_id,
            "category": category,
            "file": filename,
            "status": "pass" if passed else "fail",
            "stage": "run" if not passed else "complete",
            "compile_s": round(compile_s, 3),
            "run_ms": round(run_ms, 2),
            "error": "" if passed else err_msg[:400],
        }
        tag = "PASS" if passed else "FAIL"
        print(
            f"[{tag}] {probe_id} ({filename}) compile={compile_s:.2f}s run={run_ms:.2f}ms"
            + (f" | {rec['error']}" if rec["error"] else "")
        )
        results.append(rec)
    return results


def run_tier_binary(
    tier_name: str,
    cxx: str,
    src_checkout: Path,
    lib_bdir: Path,
    lib_path: Path,
    cpp_path: Path,
    bin_path: Path,
    json_out_path: Path,
    *,
    sanitizers: bool,
    extra_defines: list[str] | None = None,
    extra_args: list[str] | None = None,
) -> dict[str, Any]:
    print(f"\n--- Building {tier_name} ({cpp_path.name}) ---", flush=True)
    ok, compile_s, diag = compile_binary(
        cxx, src_checkout, lib_bdir, lib_path, cpp_path, bin_path,
        sanitizers=sanitizers, extra_defines=extra_defines,
    )
    if not ok:
        sys.stderr.write(diag + "\n")
        return {
            "tier": tier_name,
            "status": "compile_error",
            "compile_s": round(compile_s, 3),
            "diagnostic_tail": "\n".join(diag.splitlines()[-30:]),
        }

    print(f"Built {tier_name} in {compile_s:.2f}s; running...", flush=True)
    cmd = [str(bin_path), "--json-out", str(json_out_path)] + (extra_args or [])
    t0 = time.perf_counter()
    res = subprocess.run(cmd, env=sanitizer_env(sanitizers), check=False)
    wall_ms = (time.perf_counter() - t0) * 1000.0

    suite_data: dict[str, Any] = {}
    if json_out_path.is_file():
        try:
            suite_data = json.loads(json_out_path.read_text())
        except Exception as exc:
            suite_data = {"parse_error": str(exc)}

    status = "pass" if res.returncode == 0 else "fail"
    if res.returncode < 0:
        status = f"crashed_signal_{-res.returncode}"
    return {
        "tier": tier_name,
        "status": status,
        "returncode": res.returncode,
        "compile_s": round(compile_s, 3),
        "wall_ms": round(wall_ms, 2),
        "report": suite_data,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run the 3-Tier External JSON Conformance & OSS Torture Guard Suite."
    )
    parser.add_argument(
        "--reflect-cpp",
        type=Path,
        required=True,
        help="Path to reflect-cpp checkout (Core #335 or Stack +3 tip).",
    )
    parser.add_argument(
        "--tier",
        choices=("0", "1", "2", "all"),
        default="0",
        help="Which conformance tier(s) to run (default: 0).",
    )
    parser.add_argument(
        "--sanitizers",
        action="store_true",
        help="Build and run with ASan + UBSan (-fsanitize=address,undefined).",
    )
    parser.add_argument(
        "--compiler",
        default="clang++",
        help="C++ compiler (e.g. clang++, g++, default: clang++).",
    )
    parser.add_argument("--cc", default=None, help="Optional C compiler override.")
    parser.add_argument(
        "--jobs",
        type=int,
        default=1,
        help="CMake build parallelism (default: 1 for host CPU etiquette).",
    )
    parser.add_argument(
        "--build-dir",
        type=Path,
        default=None,
        help="Build cache directory (default: .work/conformance-build/<key>).",
    )
    parser.add_argument(
        "--cache-dir",
        type=Path,
        default=resolve_work_dir() / "conformance-cache",
        help="Tier 2 dataset cache directory (default: .work/conformance-cache).",
    )
    parser.add_argument(
        "--fixtures-dir",
        type=Path,
        default=FIXTURES_DIR,
        help="Tier 1 MIT yyjson fixtures directory.",
    )
    parser.add_argument("--rebuild", action="store_true", help="Force clean lib rebuild.")
    parser.add_argument(
        "--enable-compile-gated-tests",
        action="store_true",
        help="Pass compile-gated regression macros directly to Tier 0 TU.",
    )
    parser.add_argument(
        "--skip-probes",
        action="store_true",
        help="Skip standalone compile-check probes during Tier 0.",
    )
    parser.add_argument(
        "--no-fetch",
        action="store_true",
        help="For Tier 2: do not download missing external datasets.",
    )
    parser.add_argument(
        "--max-fxx-rows",
        type=int,
        default=0,
        help="For Tier 2: cap parse-number-fxx rows (0 = all 5.9M+).",
    )
    parser.add_argument("--filter", default="", help="Optional test name/ID substring filter.")
    parser.add_argument("--verbose", action="store_true")
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Write structured JSON summary report to this path.",
    )
    args = parser.parse_args(argv)

    src_checkout = args.reflect_cpp.expanduser().resolve()
    if not (src_checkout / "CMakeLists.txt").is_file() or not (
        src_checkout / "include" / "rfl.hpp"
    ).is_file():
        sys.stderr.write(f"Error: not a reflect-cpp checkout: {src_checkout}\n")
        return 2

    cxx = args.compiler
    cc = args.cc or infer_c_compiler(cxx)
    cxx_version = get_compiler_version(cxx)

    key_hash = hashlib.sha256(
        f"{src_checkout}|{cxx}|{cc}|san={args.sanitizers}".encode()
    ).hexdigest()[:12]
    broot = (
        args.build_dir.expanduser().resolve()
        if args.build_dir
        else (resolve_work_dir() / "conformance-build" / key_hash)
    )
    lib_bdir = broot / "lib"
    bin_dir = broot / "bin"

    print(
        f"=== JSON Conformance Suite | checkout={src_checkout} "
        f"(HEAD={get_git_head(src_checkout)}) | compiler={cxx} "
        f"| sanitizers={args.sanitizers} | jobs={args.jobs} ===",
        flush=True,
    )

    lib_path, lib_info = build_libreflectcpp(
        src_checkout,
        lib_bdir,
        cxx=cxx,
        cc=cc,
        cxx_version=cxx_version,
        sanitizers=args.sanitizers,
        rebuild=args.rebuild,
        jobs=args.jobs,
    )
    print(
        f"libreflectcpp.a ready (cached={lib_info['cached']}, "
        f"{lib_info['build_s']:.2f}s, {lib_info['lib_bytes']:,} bytes)",
        flush=True,
    )

    tiers_to_run = ["0", "1", "2"] if args.tier == "all" else [args.tier]
    common_args: list[str] = []
    if args.filter:
        common_args.extend(["--filter", args.filter])
    if args.verbose:
        common_args.append("--verbose")

    summary: dict[str, Any] = {
        "schema_version": 1,
        "timestamp_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "host": {
            "platform": platform.platform(),
            "machine": platform.machine(),
            "compiler": cxx,
            "c_compiler": cc,
            "compiler_version": cxx_version,
            "sanitizers": args.sanitizers,
            "jobs": args.jobs,
        },
        "reflect_cpp": {
            "path": str(src_checkout),
            **lib_info,
        },
        "tiers": {},
        "probes": [],
        "overall_status": "pass",
    }

    any_failed = False

    if "0" in tiers_to_run:
        t0_defines: list[str] = []
        if args.enable_compile_gated_tests:
            t0_defines.extend([
                "RFL_CONFORMANCE_TEST_SKIP_INCOMPLETE",
                "RFL_CONFORMANCE_TEST_CLANG_OP_LSHIFT",
                "RFL_CONFORMANCE_TEST_W3A1_CONST_MOVE_ONLY",
            ])
        t0_res = run_tier_binary(
            "tier0",
            cxx,
            src_checkout,
            lib_bdir,
            lib_path,
            CONFORMANCE_DIR / "test_json_conformance_tier0.cpp",
            bin_dir / "test_json_conformance_tier0",
            bin_dir / "tier0_report.json",
            sanitizers=args.sanitizers,
            extra_defines=t0_defines,
            extra_args=common_args,
        )
        summary["tiers"]["tier0"] = t0_res
        if t0_res["status"] != "pass":
            any_failed = True

        if not args.skip_probes:
            print("\n--- Running Tier 0 standalone compile+run probes ---", flush=True)
            probes = run_compile_probes(
                cxx, src_checkout, lib_bdir, lib_path, bin_dir,
                sanitizers=args.sanitizers,
            )
            summary["probes"] = probes
            if any(p["status"] != "pass" for p in probes):
                any_failed = True

    if "1" in tiers_to_run:
        t1_args = ["--fixtures-dir", str(args.fixtures_dir)] + common_args
        t1_res = run_tier_binary(
            "tier1",
            cxx,
            src_checkout,
            lib_bdir,
            lib_path,
            CONFORMANCE_DIR / "test_json_conformance_tier1.cpp",
            bin_dir / "test_json_conformance_tier1",
            bin_dir / "tier1_report.json",
            sanitizers=args.sanitizers,
            extra_args=t1_args,
        )
        summary["tiers"]["tier1"] = t1_res
        if t1_res["status"] != "pass":
            any_failed = True

    if "2" in tiers_to_run:
        if not args.no_fetch:
            import run_tier2_extended  # local sibling module

            run_tier2_extended.ensure_datasets(
                args.cache_dir, ["fxx", "yyjson_num", "nlohmann_unicode", "special_real"]
            )
        t2_args = ["--cache-dir", str(args.cache_dir)] + common_args
        if args.max_fxx_rows > 0:
            t2_args.extend(["--max-fxx-rows", str(args.max_fxx_rows)])
        t2_res = run_tier_binary(
            "tier2",
            cxx,
            src_checkout,
            lib_bdir,
            lib_path,
            CONFORMANCE_DIR / "test_json_conformance_tier2.cpp",
            bin_dir / "test_json_conformance_tier2",
            bin_dir / "tier2_report.json",
            sanitizers=args.sanitizers,
            extra_args=t2_args,
        )
        summary["tiers"]["tier2"] = t2_res
        if t2_res["status"] != "pass":
            any_failed = True

    summary["overall_status"] = "pass" if not any_failed else "fail"

    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(summary, indent=2) + "\n")
        print(f"\nStructured JSON summary written to: {args.out}")

    print(f"\n=== OVERALL CONFORMANCE STATUS: {summary['overall_status'].upper()} ===")
    return 0 if not any_failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
