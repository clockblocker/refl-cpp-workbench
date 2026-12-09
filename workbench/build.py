from __future__ import annotations

import json
import os
import platform
import re
import shutil
import subprocess
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .config import TargetConfig
from .env import Toolchain, ensure_citm_catalog, exe_ext
from .git_ops import ResolvedVariant
from .inject import InjectionPlan
from .timetrace import summarize_time_traces


@dataclass
class RunResult:
    target: str
    variant: str
    rev: str
    effective_build_type: str = ""
    compiler_slug: str = ""
    configure_ok: bool = False
    build_ok: bool = False
    test_ok: bool | None = None
    configure_sec: float = 0.0
    build_sec: float = 0.0
    build_peak_rss_kb: int = 0
    test_sec: float = 0.0
    tests_passed: int = 0
    tests_failed: int = 0
    tests_skipped: int = 0
    tests_total: int = 0
    passed_tests: list[str] = field(default_factory=list)
    failed_tests: list[str] = field(default_factory=list)
    skipped_tests: list[str] = field(default_factory=list)
    object_count: int = 0
    object_total_bytes: int = 0
    object_max_bytes: int = 0
    object_max_file: str = ""
    object_sizes: dict[str, int] = field(default_factory=dict)
    binary_sizes: dict[str, int] = field(default_factory=dict)
    bench_metrics: dict[str, float] = field(default_factory=dict)
    golden_hashes: dict[str, str] = field(default_factory=dict)
    time_trace: dict[str, Any] = field(default_factory=dict)
    ninja_top_tus_sec: dict[str, float] = field(default_factory=dict)
    error_summary: str = ""
    log_dir: str = ""


def _parse_max_rss_kb(time_stats_path: Path) -> int:
    if not time_stats_path.is_file():
        return 0
    try:
        text = time_stats_path.read_text(encoding="utf-8", errors="replace")
        m = re.search(r"Maximum resident set size \(kbytes\):\s*(\d+)", text)
        if m:
            return int(m.group(1))
        # macOS BSD `/usr/bin/time -l` reports maximum resident set size in bytes.
        m_bsd = re.search(r"(\d+)\s+maximum resident set size", text)
        if m_bsd:
            return int(m_bsd.group(1)) // 1024
    except OSError:
        pass
    return 0


def _is_bsd_time(time_bin: str) -> bool:
    return platform.system().lower() == "darwin" and Path(time_bin).name == "time"


def _run_logged(
    cmd: list[str],
    log_path: Path,
    cwd: Path | None,
    env: dict[str, str],
    gnu_time: str | None = None,
    time_stats_path: Path | None = None,
) -> tuple[int, float, str, int]:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    exec_cmd = cmd
    if gnu_time and time_stats_path is not None:
        time_stats_path.parent.mkdir(parents=True, exist_ok=True)
        flag = "-l" if _is_bsd_time(gnu_time) else "-v"
        exec_cmd = [gnu_time, flag, "-o", str(time_stats_path), *cmd]

    t0 = time.perf_counter()
    proc = subprocess.run(
        exec_cmd,
        cwd=str(cwd) if cwd else None,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    elapsed = time.perf_counter() - t0
    peak_rss_kb = _parse_max_rss_kb(time_stats_path) if (gnu_time and time_stats_path) else 0
    rss_note = f" peak_rss_kb={peak_rss_kb}" if peak_rss_kb > 0 else ""
    header = f"$ {' '.join(cmd)}\n# exit={proc.returncode} elapsed={elapsed:.3f}s{rss_note}\n\n"
    log_path.write_text(header + proc.stdout, encoding="utf-8")
    return proc.returncode, elapsed, proc.stdout, peak_rss_kb


def _extract_error_tail(output: str, max_lines: int = 12) -> str:
    err_lines = [
        line
        for line in output.splitlines()
        if any(
            tok in line.lower()
            for tok in ("error:", "fatal error", "cmake error", "failed", "undefined reference")
        )
    ]
    picked = err_lines[:max_lines] if err_lines else output.splitlines()[-max_lines:]
    return "\n".join(picked).strip()


def _parse_ctest_summary(output: str) -> tuple[int, int, int]:
    # CMake 3.x: "100% tests passed, 0 tests failed out of 42"
    m = re.search(r"(\d+)\s+tests?\s+failed\s+out\s+of\s+(\d+)", output)
    if m:
        failed = int(m.group(1))
        total = int(m.group(2))
        return total - failed, failed, total
    # CMake 4.x when 0 failed: "100% tests passed out of 42"
    m = re.search(r"100%\s+tests?\s+passed\s+out\s+of\s+(\d+)", output)
    if m:
        total = int(m.group(1))
        return total, 0, total
    return 0, 0, 0


def _parse_ctest_junit(junit_path: Path) -> tuple[list[str], list[str], list[str]] | None:
    """Parse ctest --output-junit XML into (passed, failed, skipped) test name lists."""
    if not junit_path.is_file():
        return None
    try:
        tree = ET.parse(str(junit_path))
        root = tree.getroot()
    except Exception:
        return None

    passed: list[str] = []
    failed: list[str] = []
    skipped: list[str] = []

    for tc in root.iter("testcase"):
        name = tc.attrib.get("name", "").strip()
        if not name:
            continue
        status = tc.attrib.get("status", "").lower()
        has_fail = tc.find("failure") is not None or tc.find("error") is not None
        has_skip = tc.find("skipped") is not None
        if has_fail or status in ("fail", "failed", "notrun"):
            failed.append(name)
        elif has_skip or status in ("disabled", "skipped"):
            skipped.append(name)
        else:
            passed.append(name)

    return passed, failed, skipped


def _should_skip_build_path(parts: tuple[str, ...]) -> bool:
    if any(p in ("vcpkg_installed", "CMakeTmp", "CompilerIdC", "CompilerIdCXX") for p in parts):
        return True
    for idx, p in enumerate(parts[:-1]):
        if p == "CMakeFiles" and idx + 1 < len(parts) and parts[idx + 1][0:1].isdigit():
            return True
    return False


def _collect_object_sizes(
    build_dir: Path, top_n: int = 25
) -> tuple[int, int, int, str, dict[str, int]]:
    """Scan build_dir for .o / .obj files; return (count, total, max_bytes, max_file, top_map)."""
    objs: list[tuple[int, str]] = []
    total = 0
    for suffix in ("*.o", "*.obj"):
        for path in build_dir.rglob(suffix):
            if not path.is_file():
                continue
            try:
                rel = path.relative_to(build_dir)
            except ValueError:
                continue
            if _should_skip_build_path(rel.parts):
                continue
            try:
                sz = path.stat().st_size
            except OSError:
                continue
            total += sz
            objs.append((sz, rel.as_posix()))

    if not objs:
        return 0, 0, 0, "", {}

    objs.sort(key=lambda item: item[0], reverse=True)
    max_bytes, max_file = objs[0]
    top_map = {rel: sz for sz, rel in objs[:top_n]}
    return len(objs), total, max_bytes, max_file, top_map


def _collect_artifact_sizes(build_dir: Path, target_names: list[str]) -> dict[str, int]:
    sizes: dict[str, int] = {}
    ext = exe_ext()
    seen_names: list[str] = []
    for n in target_names:
        if n not in seen_names:
            seen_names.append(n)

    for name in seen_names:
        patterns = [
            f"{name}{ext}",
            f"lib{name}.a",
            f"lib{name}.so",
            f"lib{name}.dylib",
            f"{name}.lib",
            f"{name}.dll",
        ]
        # Direct top-level check first
        for pat in patterns:
            cand = build_dir / pat
            if cand.is_file():
                sizes[name] = cand.stat().st_size
                break
        if name in sizes:
            continue
        # Recursive search skipping CMakeFiles / vcpkg_installed
        for pat in patterns:
            for found in build_dir.rglob(pat):
                if not found.is_file():
                    continue
                try:
                    rel = found.relative_to(build_dir)
                except ValueError:
                    continue
                if "CMakeFiles" in rel.parts or "vcpkg_installed" in rel.parts:
                    continue
                sizes[name] = found.stat().st_size
                break
            if name in sizes:
                break

    # Fallback auto-discovery if no explicit artifact names were provided or matched
    if not sizes:
        discovered: list[tuple[int, str]] = []
        for path in build_dir.rglob("*"):
            if not path.is_file():
                continue
            try:
                rel = path.relative_to(build_dir)
            except ValueError:
                continue
            if (
                "CMakeFiles" in rel.parts
                or "vcpkg_installed" in rel.parts
                or "_deps" in rel.parts
            ):
                continue
            is_lib = path.suffix in (".a", ".so", ".dylib", ".lib", ".dll")
            is_exe = (
                (ext and path.suffix == ext)
                or (not ext and path.suffix == "" and os.access(str(path), os.X_OK))
            )
            if is_lib or is_exe:
                try:
                    sz = path.stat().st_size
                except OSError:
                    continue
                discovered.append((sz, rel.as_posix()))
        discovered.sort(key=lambda item: item[0], reverse=True)
        for sz, rel in discovered[:10]:
            sizes[rel] = sz

    return sizes


def _collect_ninja_top_tus(build_dir: Path, top_n: int = 15) -> dict[str, float]:
    """Parse .ninja_log to report the slowest compiled .o/.obj translation units (seconds)."""
    ninja_log = build_dir / ".ninja_log"
    if not ninja_log.is_file():
        return {}
    # Keep latest entry per output path
    latest: dict[str, float] = {}
    try:
        for line in ninja_log.read_text(encoding="utf-8", errors="replace").splitlines():
            if not line or line.startswith("#"):
                continue
            parts = line.split("\t")
            if len(parts) < 4:
                continue
            try:
                start_ms = int(parts[0])
                end_ms = int(parts[1])
            except ValueError:
                continue
            output = parts[3]
            if not (output.endswith(".o") or output.endswith(".obj")):
                continue
            dur_sec = max(0.0, (end_ms - start_ms) / 1000.0)
            latest[output] = dur_sec
    except OSError:
        return {}

    ranked = sorted(latest.items(), key=lambda kv: kv[1], reverse=True)[:top_n]
    return {k: round(v, 3) for k, v in ranked}


def _parse_gbench_json(output: str) -> tuple[dict[str, float], list[str]]:
    """Parse Google Benchmark --benchmark_format=json stdout into normalized metrics."""
    metrics: dict[str, float] = {}
    errors: list[str] = []
    start = output.find("{")
    if start == -1:
        return metrics, errors
    try:
        payload = json.loads(output[start:])
    except json.JSONDecodeError:
        return metrics, errors
    benchmarks = payload.get("benchmarks")
    if not isinstance(benchmarks, list):
        return metrics, errors

    for b in benchmarks:
        if not isinstance(b, dict):
            continue
        name = str(b.get("name", "")).strip()
        if not name:
            continue
        if b.get("error_occurred"):
            errors.append(f"{name}: {b.get('error_message', 'error')}")
            continue
        unit = str(b.get("time_unit", "ns"))
        if "real_time" in b and isinstance(b["real_time"], (int, float)):
            metrics[f"{name}.real_time_{unit}"] = float(b["real_time"])
        if "bytes_per_second" in b and isinstance(b["bytes_per_second"], (int, float)):
            metrics[f"{name}.MB_s"] = float(b["bytes_per_second"]) / 1e6
    return metrics, errors


def resolve_bench_command(
    bench_command: list[str],
    build_dir: Path,
    build_type: str,
    citm_path: Path | None = None,
) -> list[str]:
    """Format a target bench_command, falling back to <build_dir>/<Config>/<exe> for multi-config generators."""
    ext = exe_ext()
    bcmd = [
        tok.format(
            build_dir=str(build_dir),
            exe_ext=ext,
            citm_catalog=str(citm_path) if citm_path else "",
        )
        for tok in bench_command
    ]
    if bcmd:
        exe_path = Path(bcmd[0])
        if not exe_path.is_file():
            multi_cfg = build_dir / build_type / exe_path.name
            if multi_cfg.is_file():
                bcmd[0] = str(multi_cfg)
    return bcmd


def _inject_time_trace_flag(cfg_cmd: list[str], cxx: str | None) -> None:
    """Append Clang -ftime-trace or MSVC /Bt+ without clobbering existing CMAKE_CXX_FLAGS."""
    if not cxx:
        return
    cname = Path(cxx).name.lower()
    flag = ""
    if "clang" in cname:
        flag = "-ftime-trace"
    elif cname in ("cl", "cl.exe"):
        flag = "/Bt+"
    if not flag:
        return

    for idx, arg in enumerate(cfg_cmd):
        if arg.startswith("-DCMAKE_CXX_FLAGS="):
            existing = arg[len("-DCMAKE_CXX_FLAGS="):]
            if flag not in existing:
                cfg_cmd[idx] = f"-DCMAKE_CXX_FLAGS={existing} {flag}".strip()
            return
    cfg_cmd.append(f"-DCMAKE_CXX_FLAGS_INIT={flag}")


def run_target_variant(
    target: TargetConfig,
    variant: ResolvedVariant,
    plan: InjectionPlan,
    tc: Toolchain,
    work_dir: Path,
    logs_root: Path,
    env: dict[str, str],
    build_type: str = "Release",
    jobs: int = 4,
    clean: bool = False,
    use_ccache: bool = True,
    time_trace: bool = False,
    skip_tests: bool = False,
    extra_cmake_args: list[str] | None = None,
) -> RunResult:
    assert tc.cmake is not None
    eff_build_type = target.effective_build_type(build_type)
    comp_slug = tc.compiler_slug
    build_dir = work_dir / "builds" / target.name / f"{variant.label}-{comp_slug}-{eff_build_type}"
    if clean and build_dir.exists():
        shutil.rmtree(build_dir)
    build_dir.mkdir(parents=True, exist_ok=True)

    run_logs = logs_root / f"{target.name}_{variant.label}_{comp_slug}_{eff_build_type}"
    run_logs.mkdir(parents=True, exist_ok=True)
    res = RunResult(
        target=target.name,
        variant=variant.label,
        rev=variant.rev,
        effective_build_type=eff_build_type,
        compiler_slug=comp_slug,
        log_dir=str(run_logs),
    )

    run_env = env.copy()
    run_env.update(plan.extra_env)

    citm_path: Path | None = None
    if target.needs_citm_catalog:
        citm_path = ensure_citm_catalog(work_dir)
        if citm_path is not None:
            run_env["WB_CITM_CATALOG_PATH"] = str(citm_path)

    # 1. Configure
    cfg_cmd = [
        tc.cmake,
        "-S",
        str(plan.source_dir),
        "-B",
        str(build_dir),
        "-G",
        tc.generator,
        f"-DCMAKE_BUILD_TYPE={eff_build_type}",
        "-DCMAKE_EXPORT_COMPILE_COMMANDS=ON",
    ]
    if tc.cxx:
        cfg_cmd.append(f"-DCMAKE_CXX_COMPILER={tc.cxx}")
    if tc.cc:
        cfg_cmd.append(f"-DCMAKE_C_COMPILER={tc.cc}")

    if use_ccache and tc.compiler_launcher:
        cfg_cmd.append(f"-DCMAKE_CXX_COMPILER_LAUNCHER={tc.compiler_launcher}")
        cfg_cmd.append(f"-DCMAKE_C_COMPILER_LAUNCHER={tc.compiler_launcher}")
    elif not use_ccache:
        # Explicitly clear launcher and disable ccache in env so targets like moqx/wolf
        # (and nested FetchContent deps like inputtino) never silently hit ccache.
        cfg_cmd.append("-DCMAKE_CXX_COMPILER_LAUNCHER=")
        cfg_cmd.append("-DCMAKE_C_COMPILER_LAUNCHER=")
        run_env["CCACHE_DISABLE"] = "1"

    cfg_cmd.extend(target.cmake_args)
    cfg_cmd.extend(target.platform_cmake_args(tc.platform))
    cfg_cmd.extend(plan.extra_cmake_args)
    if extra_cmake_args:
        cfg_cmd.extend(extra_cmake_args)

    if time_trace:
        _inject_time_trace_flag(cfg_cmd, tc.cxx)

    bt_note = f" ({eff_build_type})" if eff_build_type != build_type else ""
    print(f"[{target.name}][{variant.label}:{variant.rev}][{comp_slug}]{bt_note} configure...")
    rc, elapsed, out, _ = _run_logged(cfg_cmd, run_logs / "01_configure.log", cwd=build_dir, env=run_env)
    res.configure_sec = elapsed
    res.configure_ok = rc == 0
    if not res.configure_ok:
        res.error_summary = _extract_error_tail(out)
        print(f"  -> configure FAILED ({elapsed:.2f}s)")
        return res

    # 2. Build (wrapped with /usr/bin/time -v for peak compiler RSS when available)
    build_cmd = [
        tc.cmake,
        "--build",
        str(build_dir),
        "--parallel",
        str(jobs),
        "--config",
        eff_build_type,
    ]
    if target.build_targets:
        build_cmd.append("--target")
        build_cmd.extend(target.build_targets)

    print(f"[{target.name}][{variant.label}:{variant.rev}][{comp_slug}] build...")
    rc, elapsed, out, peak_rss_kb = _run_logged(
        build_cmd,
        run_logs / "02_build.log",
        cwd=None,
        env=run_env,
        gnu_time=tc.gnu_time,
        time_stats_path=run_logs / "02_build_time.txt",
    )
    res.build_sec = elapsed
    res.build_peak_rss_kb = peak_rss_kb
    res.build_ok = rc == 0
    if not res.build_ok:
        res.error_summary = _extract_error_tail(out)
        print(f"  -> build FAILED ({elapsed:.2f}s)")
        return res

    # Collect .o sizes, binary/lib sizes, ninja TU timings, and optional Clang -ftime-trace
    (
        res.object_count,
        res.object_total_bytes,
        res.object_max_bytes,
        res.object_max_file,
        res.object_sizes,
    ) = _collect_object_sizes(build_dir)
    res.binary_sizes = _collect_artifact_sizes(
        build_dir, [*target.size_artifacts, *target.build_targets]
    )
    res.ninja_top_tus_sec = _collect_ninja_top_tus(build_dir)
    if time_trace and tc.cxx and "clang" in Path(tc.cxx).name.lower():
        res.time_trace = summarize_time_traces(build_dir)

    # 3. Tests (ctest with JUnit XML for per-test pass/fail diffing)
    if target.ctest_enabled and not skip_tests:
        ctest_bin = tc.ctest or "ctest"
        test_jobs = target.ctest_jobs if target.ctest_jobs is not None else jobs
        junit_path = run_logs / "ctest.xml"
        if junit_path.exists():
            junit_path.unlink()
        test_cmd = [
            ctest_bin,
            "--test-dir",
            str(build_dir),
            "--output-on-failure",
            "--timeout",
            "180",
            "--output-junit",
            str(junit_path),
            "--parallel",
            str(test_jobs),
            "-C",
            eff_build_type,
        ]
        if target.ctest_regex:
            test_cmd.extend(["-R", target.ctest_regex])
        if target.ctest_exclude_regex:
            test_cmd.extend(["-E", target.ctest_exclude_regex])

        print(f"[{target.name}][{variant.label}:{variant.rev}][{comp_slug}] ctest...")
        rc, elapsed, out, _ = _run_logged(
            test_cmd, run_logs / "03_ctest.log", cwd=None, env=run_env
        )
        res.test_sec = elapsed
        res.test_ok = rc == 0

        junit_parsed = _parse_ctest_junit(junit_path)
        if junit_parsed is not None:
            passed_names, failed_names, skipped_names = junit_parsed
            res.passed_tests = passed_names
            res.failed_tests = failed_names
            res.skipped_tests = skipped_names
            res.tests_passed = len(passed_names)
            res.tests_failed = len(failed_names)
            res.tests_skipped = len(skipped_names)
            res.tests_total = res.tests_passed + res.tests_failed + res.tests_skipped
        else:
            passed, failed, total = _parse_ctest_summary(out)
            res.tests_passed = passed
            res.tests_failed = failed
            res.tests_total = total

        if not res.test_ok:
            res.error_summary = _extract_error_tail(out)
            print(f"  -> ctest FAILED ({res.tests_passed}/{res.tests_total} passed, {elapsed:.2f}s)")

    # 4. Optional benchmark / golden command (supports WB_JSON: lines and Google Benchmark JSON)
    if target.bench_command:
        bcmd = resolve_bench_command(
            target.bench_command, build_dir, eff_build_type, citm_path=citm_path
        )
        print(f"[{target.name}][{variant.label}:{variant.rev}][{comp_slug}] bench...")
        rc, _, out, _ = _run_logged(
            bcmd, run_logs / "04_bench.log", cwd=build_dir, env=run_env
        )
        if rc == 0:
            parsed_wb = False
            for line in out.splitlines():
                line = line.strip()
                if line.startswith("WB_JSON:"):
                    payload = json.loads(line[len("WB_JSON:") :])
                    res.bench_metrics.update(payload.get("metrics", {}))
                    res.golden_hashes.update(payload.get("golden", {}))
                    parsed_wb = True
            if not parsed_wb:
                gb_metrics, gb_errors = _parse_gbench_json(out)
                res.bench_metrics.update(gb_metrics)
                if gb_errors:
                    res.error_summary = (
                        res.error_summary + "\n" + "\n".join(gb_errors)
                    ).strip()
        else:
            res.error_summary = (res.error_summary + "\n" + _extract_error_tail(out)).strip()

    status = "OK" if (res.build_ok and (res.test_ok in (True, None))) else "FAIL"
    rss_str = (
        f" rss={res.build_peak_rss_kb / 1024.0:.1f}MiB" if res.build_peak_rss_kb > 0 else ""
    )
    obj_str = (
        f" .o={res.object_total_bytes / (1024.0 * 1024.0):.1f}MiB({res.object_count})"
        if res.object_count > 0
        else ""
    )
    print(
        f"  -> {status} | cfg={res.configure_sec:.2f}s build={res.build_sec:.2f}s{rss_str}{obj_str} "
        f"test={res.test_sec:.2f}s ({res.tests_passed}/{res.tests_total})"
    )
    return res
