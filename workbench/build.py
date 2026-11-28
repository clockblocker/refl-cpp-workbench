from __future__ import annotations

import json
import re
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

from .config import TargetConfig
from .env import Toolchain, exe_ext
from .git_ops import ResolvedVariant
from .inject import InjectionPlan


@dataclass
class RunResult:
    target: str
    variant: str
    rev: str
    configure_ok: bool = False
    build_ok: bool = False
    test_ok: bool | None = None
    configure_sec: float = 0.0
    build_sec: float = 0.0
    test_sec: float = 0.0
    tests_passed: int = 0
    tests_failed: int = 0
    tests_total: int = 0
    binary_sizes: dict[str, int] = field(default_factory=dict)
    bench_metrics: dict[str, float] = field(default_factory=dict)
    golden_hashes: dict[str, str] = field(default_factory=dict)
    error_summary: str = ""
    log_dir: str = ""


def _run_logged(
    cmd: list[str],
    log_path: Path,
    cwd: Path | None,
    env: dict[str, str],
) -> tuple[int, float, str]:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    t0 = time.perf_counter()
    proc = subprocess.run(
        cmd,
        cwd=str(cwd) if cwd else None,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        errors="replace",
    )
    elapsed = time.perf_counter() - t0
    header = f"$ {' '.join(cmd)}\n# exit={proc.returncode} elapsed={elapsed:.3f}s\n\n"
    log_path.write_text(header + proc.stdout, encoding="utf-8")
    return proc.returncode, elapsed, proc.stdout


def _extract_error_tail(output: str, max_lines: int = 12) -> str:
    err_lines = [
        line for line in output.splitlines()
        if any(tok in line.lower() for tok in ("error:", "fatal error", "cmake error", "failed", "undefined reference"))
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


def _collect_artifact_sizes(build_dir: Path, target_names: list[str]) -> dict[str, int]:
    sizes: dict[str, int] = {}
    ext = exe_ext()
    for name in target_names:
        candidates = [
            build_dir / f"{name}{ext}",
            build_dir / f"lib{name}.a",
            build_dir / f"lib{name}.so",
            build_dir / f"{name}.lib",
            build_dir / f"{name}.dll",
        ]
        # Also search one level down for multi-config / subdir outputs
        for cand in candidates:
            if cand.exists() and cand.is_file():
                sizes[name] = cand.stat().st_size
                break
        if name not in sizes:
            for found in build_dir.rglob(f"{name}{ext}"):
                if found.is_file():
                    sizes[name] = found.stat().st_size
                    break
    return sizes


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
    build_dir = work_dir / "builds" / target.name / f"{variant.label}-{build_type}"
    if clean and build_dir.exists():
        shutil.rmtree(build_dir)
    build_dir.mkdir(parents=True, exist_ok=True)

    run_logs = logs_root / f"{target.name}_{variant.label}"
    run_logs.mkdir(parents=True, exist_ok=True)
    res = RunResult(
        target=target.name,
        variant=variant.label,
        rev=variant.rev,
        log_dir=str(run_logs),
    )

    run_env = env.copy()
    run_env.update(plan.extra_env)

    # 1. Configure
    cfg_cmd = [
        tc.cmake,
        "-S", str(plan.source_dir),
        "-B", str(build_dir),
        "-G", tc.generator,
        f"-DCMAKE_BUILD_TYPE={build_type}",
    ]
    if tc.cxx:
        cfg_cmd.append(f"-DCMAKE_CXX_COMPILER={tc.cxx}")
    if tc.cc:
        cfg_cmd.append(f"-DCMAKE_C_COMPILER={tc.cc}")

    if use_ccache and tc.compiler_launcher:
        cfg_cmd.append(f"-DCMAKE_CXX_COMPILER_LAUNCHER={tc.compiler_launcher}")
        cfg_cmd.append(f"-DCMAKE_C_COMPILER_LAUNCHER={tc.compiler_launcher}")
    elif not use_ccache:
        # Explicitly clear launcher so targets like moqx don't auto-enable ccache.
        cfg_cmd.append("-DCMAKE_CXX_COMPILER_LAUNCHER=")
        cfg_cmd.append("-DCMAKE_C_COMPILER_LAUNCHER=")

    if time_trace and tc.cxx:
        cname = Path(tc.cxx).name.lower()
        if "clang" in cname:
            cfg_cmd.append("-DCMAKE_CXX_FLAGS=-ftime-trace")
        elif cname in ("cl", "cl.exe"):
            cfg_cmd.append("-DCMAKE_CXX_FLAGS=/Bt+")

    cfg_cmd.extend(target.cmake_args)
    cfg_cmd.extend(plan.extra_cmake_args)
    if extra_cmake_args:
        cfg_cmd.extend(extra_cmake_args)

    print(f"[{target.name}][{variant.label}:{variant.rev}] configure...")
    rc, elapsed, out = _run_logged(cfg_cmd, run_logs / "01_configure.log", cwd=None, env=run_env)
    res.configure_sec = elapsed
    res.configure_ok = rc == 0
    if not res.configure_ok:
        res.error_summary = _extract_error_tail(out)
        print(f"  -> configure FAILED ({elapsed:.2f}s)")
        return res

    # 2. Build
    build_cmd = [
        tc.cmake,
        "--build", str(build_dir),
        "--parallel", str(jobs),
        "--config", build_type,
    ]
    if target.build_targets:
        build_cmd.append("--target")
        build_cmd.extend(target.build_targets)

    print(f"[{target.name}][{variant.label}:{variant.rev}] build...")
    rc, elapsed, out = _run_logged(build_cmd, run_logs / "02_build.log", cwd=None, env=run_env)
    res.build_sec = elapsed
    res.build_ok = rc == 0
    if not res.build_ok:
        res.error_summary = _extract_error_tail(out)
        print(f"  -> build FAILED ({elapsed:.2f}s)")
        return res

    res.binary_sizes = _collect_artifact_sizes(build_dir, target.build_targets)

    # 3. Tests (ctest)
    if target.ctest_enabled and not skip_tests:
        ctest_bin = tc.ctest or "ctest"
        test_jobs = target.ctest_jobs if target.ctest_jobs is not None else jobs
        test_cmd = [
            ctest_bin,
            "--test-dir", str(build_dir),
            "--output-on-failure",
            "--parallel", str(test_jobs),
            "-C", build_type,
        ]
        if target.ctest_regex:
            test_cmd.extend(["-R", target.ctest_regex])

        print(f"[{target.name}][{variant.label}:{variant.rev}] ctest...")
        rc, elapsed, out = _run_logged(test_cmd, run_logs / "03_ctest.log", cwd=None, env=run_env)
        res.test_sec = elapsed
        res.test_ok = rc == 0
        passed, failed, total = _parse_ctest_summary(out)
        res.tests_passed = passed
        res.tests_failed = failed
        res.tests_total = total
        if not res.test_ok:
            res.error_summary = _extract_error_tail(out)
            print(f"  -> ctest FAILED ({passed}/{total} passed, {elapsed:.2f}s)")

    # 4. Optional benchmark / golden command
    if target.bench_command:
        bcmd = [
            tok.format(build_dir=str(build_dir), exe_ext=exe_ext())
            for tok in target.bench_command
        ]
        print(f"[{target.name}][{variant.label}:{variant.rev}] bench...")
        rc, _, out = _run_logged(bcmd, run_logs / "04_bench.log", cwd=build_dir, env=run_env)
        if rc == 0:
            for line in out.splitlines():
                line = line.strip()
                if line.startswith("WB_JSON:"):
                    payload = json.loads(line[len("WB_JSON:"):])
                    res.bench_metrics.update(payload.get("metrics", {}))
                    res.golden_hashes.update(payload.get("golden", {}))
        else:
            res.error_summary = (res.error_summary + "\n" + _extract_error_tail(out)).strip()

    status = "OK" if (res.build_ok and (res.test_ok in (True, None))) else "FAIL"
    print(
        f"  -> {status} | cfg={res.configure_sec:.2f}s build={res.build_sec:.2f}s "
        f"test={res.test_sec:.2f}s ({res.tests_passed}/{res.tests_total})"
    )
    return res
