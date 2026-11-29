#!/usr/bin/env python3
"""refl-cpp-workbench CLI: fetch, single-variant test, and A/B regression runner."""
from __future__ import annotations

import argparse
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

from workbench.build import RunResult, run_target_variant
from workbench.config import load_corpus, select_targets
from workbench.env import (
    build_subprocess_env,
    compiler_version,
    detect_toolchain,
    find_vcpkg_toolchain,
    resolve_target_jobs,
)
from workbench.git_ops import (
    ensure_reflect_cpp_mirror,
    ensure_target_checkout,
    resolve_reflect_cpp_variant,
)
from workbench.inject import prepare_injection
from workbench.interleaved import parse_variant_specs, run_interleaved
from workbench.report import format_issue_post_hint, write_ab_report, write_single_report

ROOT = Path(__file__).resolve().parent


def _work_dir(args: argparse.Namespace) -> Path:
    return Path(args.work_dir).resolve() if getattr(args, "work_dir", None) else (ROOT / ".work")


def _results_dir(args: argparse.Namespace) -> Path:
    return (
        Path(args.results_dir).resolve()
        if getattr(args, "results_dir", None)
        else (ROOT / "results")
    )


def _resolve_report_dir(
    args: argparse.Namespace, kind: str, stamp: str, compiler_slug: str, build_type: str
) -> Path:
    if getattr(args, "output_dir", None):
        return Path(args.output_dir).resolve()
    return _results_dir(args) / f"{kind}-{stamp}-{compiler_slug}-{build_type}"


def cmd_doctor(args: argparse.Namespace) -> int:
    tc = detect_toolchain(cxx_override=args.compiler, generator_override=args.generator)
    env = build_subprocess_env(tc, _work_dir(args))
    vcpkg_tc = find_vcpkg_toolchain(env)
    print(f"Platform   : {tc.platform}")
    print(f"Git        : {tc.git or 'MISSING'}")
    print(f"CMake      : {tc.cmake or 'MISSING'}")
    print(f"CTest      : {tc.ctest or 'MISSING'}")
    print(f"Ninja      : {tc.ninja or 'missing (will fall back)'}")
    print(f"Generator  : {tc.generator}")
    print(f"C++ Comp.  : {tc.cxx or 'MISSING'} ({compiler_version(tc.cxx, env)}) [slug={tc.compiler_slug}]")
    print(f"C Comp.    : {tc.cc or 'auto'}")
    print(f"Cache      : {tc.compiler_launcher or 'none (install ccache or sccache)'}")
    print(f"GNU time   : {tc.gnu_time or 'missing (peak RSS disabled)'}")
    print(f"vcpkg      : {vcpkg_tc or 'not found'}")
    missing = [k for k, v in (("git", tc.git), ("cmake", tc.cmake), ("cxx", tc.cxx)) if not v]
    if missing:
        print(f"\nWARNING: Missing required tool(s): {', '.join(missing)}")
        return 1
    return 0


def cmd_list(args: argparse.Namespace) -> int:
    corpus = load_corpus(ROOT)
    tc = detect_toolchain(use_msvc_env=False)
    print(f"Host platform: {tc.platform}")
    print(f"reflect-cpp  : {corpus.reflect_cpp.repo} (default_rev={corpus.reflect_cpp.default_rev[:12]})\n")
    print(f"{'TARGET':<24} {'TIER':<5} {'JOBS':<6} {'INJECTION':<15} {'PLATFORMS':<22} NOTES")
    print("-" * 109)
    for t in corpus.targets.values():
        plats = ",".join(t.platforms)
        marker = "" if tc.platform in t.platforms else " [other OS]"
        jobs_hint = str(t.recommended_jobs) if t.recommended_jobs is not None else "auto"
        print(
            f"{t.name:<24} {t.tier:<5} {jobs_hint:<6} {t.injection:<15} {plats:<22} {t.notes}{marker}"
        )
    return 0


def cmd_fetch(args: argparse.Namespace) -> int:
    corpus = load_corpus(ROOT)
    tc = detect_toolchain(use_msvc_env=False)
    work_dir = _work_dir(args)
    env = build_subprocess_env(tc, work_dir)
    if not tc.git:
        print("ERROR: git not found on PATH.", file=sys.stderr)
        return 1

    ensure_reflect_cpp_mirror(corpus.reflect_cpp, work_dir, env, refresh=args.refresh)
    targets = select_targets(
        corpus,
        platform=tc.platform,
        names=args.target or None,
        max_tier=args.max_tier,
        exact_tier=args.tier,
        include_unsupported=args.all_platforms,
    )
    for t in targets:
        print(f"[fetch] {t.name} (tier {t.tier}, {t.kind})")
        ensure_target_checkout(t, ROOT, work_dir, env)
    print("[fetch] done.")
    return 0


def _vcpkg_concurrency_env(requested_jobs: int | None) -> dict[str, str] | None:
    if "VCPKG_MAX_CONCURRENCY" in os.environ:
        return None
    if requested_jobs is None:
        return {"VCPKG_MAX_CONCURRENCY": "2"}
    return {"VCPKG_MAX_CONCURRENCY": str(max(1, min(requested_jobs, 4)))}


def cmd_run(args: argparse.Namespace) -> int:
    corpus = load_corpus(ROOT)
    tc = detect_toolchain(cxx_override=args.compiler, generator_override=args.generator)
    work_dir = _work_dir(args)
    env = build_subprocess_env(tc, work_dir, extra=_vcpkg_concurrency_env(args.jobs))

    if not tc.git or not tc.cmake:
        print("ERROR: git and cmake are required on PATH. Run `wb.py doctor`.", file=sys.stderr)
        return 1

    targets = select_targets(
        corpus,
        platform=tc.platform,
        names=args.target or None,
        max_tier=args.max_tier,
        exact_tier=args.tier,
        include_unsupported=args.all_platforms,
    )
    if not targets:
        print("No matching targets for this platform/filter.")
        return 1

    rev_spec = args.rev or corpus.reflect_cpp.default_rev
    var = resolve_reflect_cpp_variant(
        "A", rev_spec, corpus.reflect_cpp, work_dir, env, refresh=args.refresh
    )

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    report_dir = _resolve_report_dir(args, "run", stamp, tc.compiler_slug, args.build_type)
    logs_root = report_dir / "logs"

    print(f"=== refl-cpp-workbench Single Run ({stamp}) ===")
    print(f"  Variant  : {var.spec} -> {var.path} ({var.rev})")
    print(f"  Targets  : {', '.join(t.name for t in targets)}")
    jobs_desc = str(args.jobs) if args.jobs is not None else "adaptive"
    print(
        f"  Compiler : {compiler_version(tc.cxx, env)} | {args.build_type} | "
        f"jobs={jobs_desc} | ccache={not args.no_ccache}\n"
    )

    results: dict[str, RunResult] = {}
    for t in targets:
        eff_jobs = resolve_target_jobs(t, args.jobs, args.build_type)
        base_checkout = ensure_target_checkout(t, ROOT, work_dir, env)
        plan = prepare_injection(
            target=t,
            base_checkout=base_checkout,
            variant=var,
            tc=tc,
            work_dir=work_dir,
            build_type=args.build_type,
            jobs=eff_jobs,
            env=env,
            no_vcpkg=args.no_vcpkg,
            corpus_root=ROOT,
            clean=args.clean,
        )
        results[t.name] = run_target_variant(
            target=t,
            variant=var,
            plan=plan,
            tc=tc,
            work_dir=work_dir,
            logs_root=logs_root,
            env=env,
            build_type=args.build_type,
            jobs=eff_jobs,
            clean=args.clean,
            use_ccache=not args.no_ccache,
            time_trace=args.time_trace,
            skip_tests=args.skip_tests,
            extra_cmake_args=args.cmake_arg,
        )

    meta = {
        "timestamp": stamp,
        "platform": tc.platform,
        "compiler": compiler_version(tc.cxx, env),
        "compiler_slug": tc.compiler_slug,
        "generator": tc.generator,
        "build_type": args.build_type,
        "jobs": jobs_desc,
        "ccache": "off" if args.no_ccache else (tc.compiler_launcher or "unavailable"),
        "variant_spec": var.spec,
        "variant_rev": var.rev,
        "issue": args.issue,
    }
    md_path, json_path, has_failure = write_single_report(report_dir, meta, results)
    issue_md = report_dir / "issue-comment.md"
    print("\n" + md_path.read_text(encoding="utf-8"))
    print(
        f"Results written to (gitignored):\n"
        f"  {md_path}\n"
        f"  {issue_md}\n"
        f"  {json_path}\n"
        f"Post to GitHub issue:\n"
        f"  {format_issue_post_hint(issue_md, args.issue)}"
    )
    return 1 if has_failure else 0


def cmd_ab(args: argparse.Namespace) -> int:
    corpus = load_corpus(ROOT)
    tc = detect_toolchain(cxx_override=args.compiler, generator_override=args.generator)
    work_dir = _work_dir(args)
    env = build_subprocess_env(tc, work_dir, extra=_vcpkg_concurrency_env(args.jobs))

    if not tc.git or not tc.cmake:
        print("ERROR: git and cmake are required on PATH. Run `wb.py doctor`.", file=sys.stderr)
        return 1

    targets = select_targets(
        corpus,
        platform=tc.platform,
        names=args.target or None,
        max_tier=args.max_tier,
        exact_tier=args.tier,
        include_unsupported=args.all_platforms,
    )
    if not targets:
        print("No matching targets for this platform/filter.")
        return 1

    baseline_spec = args.baseline or corpus.reflect_cpp.default_rev
    candidate_spec = args.candidate or baseline_spec

    var_a = resolve_reflect_cpp_variant(
        "A", baseline_spec, corpus.reflect_cpp, work_dir, env, refresh=args.refresh
    )
    var_b = resolve_reflect_cpp_variant(
        "B", candidate_spec, corpus.reflect_cpp, work_dir, env, refresh=args.refresh
    )

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    report_dir = _resolve_report_dir(args, "ab", stamp, tc.compiler_slug, args.build_type)
    logs_root = report_dir / "logs"

    print(f"=== refl-cpp-workbench A/B Run ({stamp}) ===")
    print(f"  Baseline  A : {var_a.spec} -> {var_a.path} ({var_a.rev})")
    print(f"  Candidate B : {var_b.spec} -> {var_b.path} ({var_b.rev})")
    print(f"  Targets     : {', '.join(t.name for t in targets)}")
    jobs_desc = str(args.jobs) if args.jobs is not None else "adaptive"
    print(
        f"  Compiler    : {compiler_version(tc.cxx, env)} | {args.build_type} | "
        f"jobs={jobs_desc} | ccache={not args.no_ccache}\n"
    )

    results_a: dict[str, RunResult] = {}
    results_b: dict[str, RunResult] = {}

    for t in targets:
        eff_jobs = resolve_target_jobs(t, args.jobs, args.build_type)
        base_checkout = ensure_target_checkout(t, ROOT, work_dir, env)
        for var, bucket in ((var_a, results_a), (var_b, results_b)):
            plan = prepare_injection(
                target=t,
                base_checkout=base_checkout,
                variant=var,
                tc=tc,
                work_dir=work_dir,
                build_type=args.build_type,
                jobs=eff_jobs,
                env=env,
                no_vcpkg=args.no_vcpkg,
                corpus_root=ROOT,
                clean=args.clean,
            )
            bucket[t.name] = run_target_variant(
                target=t,
                variant=var,
                plan=plan,
                tc=tc,
                work_dir=work_dir,
                logs_root=logs_root,
                env=env,
                build_type=args.build_type,
                jobs=eff_jobs,
                clean=args.clean,
                use_ccache=not args.no_ccache,
                time_trace=args.time_trace,
                skip_tests=args.skip_tests,
                extra_cmake_args=args.cmake_arg,
            )

    meta = {
        "timestamp": stamp,
        "platform": tc.platform,
        "compiler": compiler_version(tc.cxx, env),
        "compiler_slug": tc.compiler_slug,
        "generator": tc.generator,
        "build_type": args.build_type,
        "jobs": jobs_desc,
        "ccache": "off" if args.no_ccache else (tc.compiler_launcher or "unavailable"),
        "baseline_spec": var_a.spec,
        "baseline_rev": var_a.rev,
        "candidate_spec": var_b.spec,
        "candidate_rev": var_b.rev,
        "issue": args.issue,
    }
    md_path, json_path, has_regression = write_ab_report(report_dir, meta, results_a, results_b)
    issue_md = report_dir / "issue-comment.md"
    print("\n" + md_path.read_text(encoding="utf-8"))
    print(
        f"Results written to (gitignored):\n"
        f"  {md_path}\n"
        f"  {issue_md}\n"
        f"  {json_path}\n"
        f"Post to GitHub issue:\n"
        f"  {format_issue_post_hint(issue_md, args.issue)}"
    )
    return 2 if has_regression else 0


def cmd_interleaved(args: argparse.Namespace) -> int:
    corpus = load_corpus(ROOT)
    tc = detect_toolchain(cxx_override=args.compiler, generator_override=args.generator)
    work_dir = _work_dir(args)
    env = build_subprocess_env(tc, work_dir, extra=_vcpkg_concurrency_env(args.jobs))

    if not args.skip_build and (not tc.git or not tc.cmake):
        print("ERROR: git and cmake are required on PATH. Run `wb.py doctor`.", file=sys.stderr)
        return 1

    raw_specs = [*(args.variants or []), *(args.variant or [])]
    try:
        variant_specs = parse_variant_specs(raw_specs)
    except ValueError as ex:
        print(f"ERROR: {ex}", file=sys.stderr)
        return 2

    mode = args.mode
    if mode == "auto":
        mode = "tu" if args.tu else "runtime"

    md_path, json_path, has_failure = run_interleaved(
        corpus=corpus,
        root=ROOT,
        work_dir=work_dir,
        tc=tc,
        env=env,
        variant_specs=variant_specs,
        target_names=args.target or [],
        mode=mode,
        repeats=args.repeats,
        warmup=args.warmup,
        tu_patterns=args.tu or [],
        control_tu=args.control_tu,
        build_type=args.build_type,
        requested_jobs=args.jobs,
        clean=args.clean,
        use_ccache=not args.no_ccache,
        no_vcpkg=args.no_vcpkg,
        refresh=args.refresh,
        skip_build=args.skip_build,
        extra_cmake_args=args.cmake_arg or [],
        extra_bench_args=args.bench_arg or [],
        results_dir=_results_dir(args),
        output_dir=Path(args.output_dir) if args.output_dir else None,
        issue=args.issue,
    )
    issue_md = md_path.parent / "issue-comment.md"
    print("\n" + md_path.read_text(encoding="utf-8"))
    print(
        f"Interleaved results written to (gitignored):\n"
        f"  {md_path}\n"
        f"  {issue_md}\n"
        f"  {json_path}\n"
        f"Post to GitHub issue:\n"
        f"  {format_issue_post_hint(issue_md, args.issue)}"
    )
    return 2 if has_failure else 0


def _add_common_build_flags(p: argparse.ArgumentParser) -> None:
    p.add_argument("--target", action="append", default=[], help="Specific target name (repeatable)")
    p.add_argument("--tier", type=int, help="Exact tier to select")
    p.add_argument(
        "--max-tier",
        type=int,
        default=0,
        help="Max tier when --target/--tier omitted (default: 0)",
    )
    p.add_argument(
        "--all-platforms", action="store_true", help="Include targets not marked for this OS"
    )
    p.add_argument("--compiler", help="Override C++ compiler (e.g. clang++, g++, cl)")
    p.add_argument("--generator", help="Override CMake generator")
    p.add_argument(
        "--build-type", default="Release", choices=["Debug", "RelWithDebInfo", "Release"]
    )
    p.add_argument(
        "--jobs",
        type=int,
        default=None,
        help="Parallel build/test jobs (default: adaptive per-target recommended_jobs)",
    )
    p.add_argument("--clean", action="store_true", help="Clean build dirs before configuring")
    p.add_argument(
        "--no-ccache",
        action="store_true",
        help="Disable ccache/sccache (recommended for compile-time A/B)",
    )
    p.add_argument(
        "--time-trace", action="store_true", help="Enable Clang -ftime-trace or MSVC /Bt+"
    )
    p.add_argument(
        "--no-vcpkg",
        action="store_true",
        help="Skip vcpkg for vcpkg_overlay targets (use pre-installed reflect-cpp)",
    )
    p.add_argument(
        "--skip-tests", action="store_true", help="Skip ctest execution (compile-only run)"
    )
    p.add_argument(
        "--refresh", action="store_true", help="Fetch latest commits into reflect-cpp mirror"
    )
    p.add_argument(
        "--cmake-arg", action="append", default=[], help="Extra -D... arg forwarded to CMake"
    )
    p.add_argument("--output-dir", help="Override run output directory inside results/")
    p.add_argument(
        "--issue",
        help="Related GitHub issue number/ref (e.g. 14) for report metadata and gh comment hint",
    )


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="wb.py", description="reflect-cpp A/B regression & benchmark workbench"
    )
    p.add_argument("--work-dir", help="Override .work directory location")
    p.add_argument("--results-dir", help="Override gitignored results/ output root directory")
    sub = p.add_subparsers(dest="cmd", required=True)

    p_doc = sub.add_parser("doctor", help="Check host toolchain and caches")
    p_doc.add_argument("--compiler", help="Override C++ compiler (e.g. clang++, g++, cl)")
    p_doc.add_argument("--generator", help="Override CMake generator")
    p_doc.set_defaults(func=cmd_doctor)

    p_list = sub.add_parser("list", help="List configured corpus targets")
    p_list.set_defaults(func=cmd_list)

    p_fetch = sub.add_parser("fetch", help="Clone/sync reflect-cpp mirror and selected target repos")
    p_fetch.add_argument("--target", action="append", default=[], help="Specific target name (repeatable)")
    p_fetch.add_argument("--tier", type=int, help="Exact tier to select")
    p_fetch.add_argument(
        "--max-tier",
        type=int,
        default=1,
        help="Max tier to select when --target/--tier omitted (default: 1)",
    )
    p_fetch.add_argument(
        "--all-platforms", action="store_true", help="Include targets not marked for this OS"
    )
    p_fetch.add_argument(
        "--refresh", action="store_true", help="Fetch latest commits into reflect-cpp mirror"
    )
    p_fetch.set_defaults(func=cmd_fetch)

    p_run = sub.add_parser("run", help="Run single-variant build, test, and benchmark bring-up")
    p_run.add_argument(
        "--rev",
        help="reflect-cpp git ref or local path (default: corpus.toml default_rev)",
    )
    _add_common_build_flags(p_run)
    p_run.set_defaults(func=cmd_run)

    p_ab = sub.add_parser("ab", help="Run A/B build, test, and benchmark comparison")
    p_ab.add_argument(
        "--baseline",
        help="Baseline reflect-cpp git ref or local path (default: corpus.toml default_rev)",
    )
    p_ab.add_argument(
        "--candidate",
        help="Candidate reflect-cpp git ref or local path (default: same as baseline)",
    )
    _add_common_build_flags(p_ab)
    p_ab.set_defaults(func=cmd_ab)

    p_int = sub.add_parser(
        "interleaved",
        aliases=["bench-interleaved"],
        help="Run strictly interleaved N>=3 runtime benchmarks and/or surgical single-TU compiles",
    )
    p_int.add_argument(
        "--variants",
        nargs="+",
        default=[],
        metavar="NAME=SPEC",
        help="Ordered variants to interleave (e.g. --variants A=main B=feat/a C=feat/b)",
    )
    p_int.add_argument(
        "--variant",
        action="append",
        default=[],
        metavar="NAME=SPEC",
        help="Repeatable variant spec (alternative to --variants)",
    )
    p_int.add_argument(
        "--target",
        action="append",
        default=[],
        help="Target name(s) to benchmark (repeatable; default: synthetic)",
    )
    p_int.add_argument(
        "--mode",
        default="auto",
        choices=["auto", "runtime", "tu", "both"],
        help="Benchmark mode: runtime, tu (surgical single-TU), both, or auto (tu if --tu given else runtime)",
    )
    p_int.add_argument(
        "--repeats",
        type=int,
        default=3,
        help="Number of strictly interleaved cycles (default: 3; use N >= 3 for rigor)",
    )
    p_int.add_argument(
        "--warmup",
        type=int,
        default=0,
        help="Optional unrecorded warmup cycles before timed repeats (default: 0)",
    )
    p_int.add_argument(
        "--tu",
        action="append",
        default=[],
        help="TU filename/substring/regex from compile_commands.json for surgical compile (repeatable)",
    )
    p_int.add_argument(
        "--control-tu",
        help="No-op / reflect-cpp-independent control TU from compile_commands.json to measure host noise floor",
    )
    p_int.add_argument("--compiler", help="Override C++ compiler (e.g. clang++, g++, cl)")
    p_int.add_argument("--generator", help="Override CMake generator")
    p_int.add_argument(
        "--build-type", default="Release", choices=["Debug", "RelWithDebInfo", "Release"]
    )
    p_int.add_argument(
        "--jobs",
        type=int,
        default=None,
        help="Parallel jobs for prep builds (default: adaptive per-target recommended_jobs)",
    )
    p_int.add_argument("--clean", action="store_true", help="Clean build dirs before prep configure")
    p_int.add_argument(
        "--no-ccache",
        action="store_true",
        help="Disable ccache during prep builds (surgical TU compiles ALWAYS strip ccache)",
    )
    p_int.add_argument(
        "--no-vcpkg",
        action="store_true",
        help="Skip vcpkg for vcpkg_overlay targets during prep builds",
    )
    p_int.add_argument(
        "--refresh", action="store_true", help="Fetch latest commits into reflect-cpp mirror"
    )
    p_int.add_argument(
        "--skip-build",
        action="store_true",
        help="Reuse existing built artifacts & compile_commands.json without rebuilding",
    )
    p_int.add_argument(
        "--cmake-arg", action="append", default=[], help="Extra -D... arg forwarded to CMake"
    )
    p_int.add_argument(
        "--bench-arg", action="append", default=[], help="Extra arg forwarded to runtime benchmark binary"
    )
    p_int.add_argument("--output-dir", help="Override output directory for interleaved report")
    p_int.add_argument(
        "--issue",
        help="Related GitHub issue number/ref (e.g. 14) for report metadata and gh comment hint",
    )
    p_int.set_defaults(func=cmd_interleaved)

    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
