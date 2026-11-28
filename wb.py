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
from workbench.env import build_subprocess_env, compiler_version, detect_toolchain
from workbench.git_ops import (
    ensure_reflect_cpp_mirror,
    ensure_target_checkout,
    resolve_reflect_cpp_variant,
)
from workbench.inject import prepare_injection
from workbench.report import write_ab_report

ROOT = Path(__file__).resolve().parent


def _work_dir(args: argparse.Namespace) -> Path:
    return Path(args.work_dir).resolve() if getattr(args, "work_dir", None) else (ROOT / ".work")


def cmd_doctor(args: argparse.Namespace) -> int:
    tc = detect_toolchain(cxx_override=args.compiler, generator_override=args.generator)
    env = build_subprocess_env(tc, _work_dir(args))
    print(f"Platform   : {tc.platform}")
    print(f"Git        : {tc.git or 'MISSING'}")
    print(f"CMake      : {tc.cmake or 'MISSING'}")
    print(f"CTest      : {tc.ctest or 'MISSING'}")
    print(f"Ninja      : {tc.ninja or 'missing (will fall back)'}")
    print(f"Generator  : {tc.generator}")
    print(f"C++ Comp.  : {tc.cxx or 'MISSING'} ({compiler_version(tc.cxx, env)})")
    print(f"C Comp.    : {tc.cc or 'auto'}")
    print(f"Cache      : {tc.compiler_launcher or 'none (install ccache or sccache)'}")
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
    print(f"{'TARGET':<18} {'TIER':<5} {'INJECTION':<15} {'PLATFORMS':<22} NOTES")
    print("-" * 96)
    for t in corpus.targets.values():
        plats = ",".join(t.platforms)
        marker = "" if tc.platform in t.platforms else " [other OS]"
        print(f"{t.name:<18} {t.tier:<5} {t.injection:<15} {plats:<22} {t.notes}{marker}")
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


def cmd_ab(args: argparse.Namespace) -> int:
    corpus = load_corpus(ROOT)
    tc = detect_toolchain(cxx_override=args.compiler, generator_override=args.generator)
    work_dir = _work_dir(args)
    env = build_subprocess_env(tc, work_dir)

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

    var_a = resolve_reflect_cpp_variant("A", baseline_spec, corpus.reflect_cpp, work_dir, env, refresh=args.refresh)
    var_b = resolve_reflect_cpp_variant("B", candidate_spec, corpus.reflect_cpp, work_dir, env, refresh=args.refresh)

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    report_dir = work_dir / "reports" / stamp
    logs_root = report_dir / "logs"

    print(f"=== refl-cpp-workbench A/B Run ({stamp}) ===")
    print(f"  Baseline  A : {var_a.spec} -> {var_a.path} ({var_a.rev})")
    print(f"  Candidate B : {var_b.spec} -> {var_b.path} ({var_b.rev})")
    print(f"  Targets     : {', '.join(t.name for t in targets)}")
    print(f"  Compiler    : {compiler_version(tc.cxx, env)} | {args.build_type} | ccache={not args.no_ccache}\n")

    results_a: dict[str, RunResult] = {}
    results_b: dict[str, RunResult] = {}

    for t in targets:
        base_checkout = ensure_target_checkout(t, ROOT, work_dir, env)
        for var, bucket in ((var_a, results_a), (var_b, results_b)):
            plan = prepare_injection(
                target=t,
                base_checkout=base_checkout,
                variant=var,
                tc=tc,
                work_dir=work_dir,
                build_type=args.build_type,
                jobs=args.jobs,
                env=env,
                no_vcpkg=args.no_vcpkg,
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
                jobs=args.jobs,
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
        "generator": tc.generator,
        "build_type": args.build_type,
        "ccache": "off" if args.no_ccache else (tc.compiler_launcher or "unavailable"),
        "baseline_spec": var_a.spec,
        "baseline_rev": var_a.rev,
        "candidate_spec": var_b.spec,
        "candidate_rev": var_b.rev,
    }
    md_path, json_path, has_regression = write_ab_report(report_dir, meta, results_a, results_b)
    print("\n" + md_path.read_text(encoding="utf-8"))
    print(f"Report written to:\n  {md_path}\n  {json_path}")
    return 2 if has_regression else 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="wb.py", description="reflect-cpp A/B regression & benchmark workbench")
    p.add_argument("--work-dir", help="Override .work directory location")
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
    p_fetch.add_argument("--max-tier", type=int, default=1, help="Max tier to select when --target/--tier omitted (default: 1)")
    p_fetch.add_argument("--all-platforms", action="store_true", help="Include targets not marked for this OS")
    p_fetch.add_argument("--refresh", action="store_true", help="Fetch latest commits into reflect-cpp mirror")
    p_fetch.set_defaults(func=cmd_fetch)

    p_ab = sub.add_parser("ab", help="Run A/B build, test, and benchmark comparison")
    p_ab.add_argument("--baseline", help="Baseline reflect-cpp git ref or local path (default: corpus.toml default_rev)")
    p_ab.add_argument("--candidate", help="Candidate reflect-cpp git ref or local path (default: same as baseline)")
    p_ab.add_argument("--target", action="append", default=[], help="Specific target name (repeatable)")
    p_ab.add_argument("--tier", type=int, help="Exact tier to select")
    p_ab.add_argument("--max-tier", type=int, default=0, help="Max tier when --target/--tier omitted (default: 0)")
    p_ab.add_argument("--all-platforms", action="store_true", help="Include targets not marked for this OS")
    p_ab.add_argument("--compiler", help="Override C++ compiler (e.g. clang++, g++, cl)")
    p_ab.add_argument("--generator", help="Override CMake generator")
    p_ab.add_argument("--build-type", default="Release", choices=["Debug", "RelWithDebInfo", "Release"])
    p_ab.add_argument("--jobs", type=int, default=os.cpu_count() or 4, help="Parallel build/test jobs")
    p_ab.add_argument("--clean", action="store_true", help="Clean build dirs before configuring")
    p_ab.add_argument("--no-ccache", action="store_true", help="Disable ccache/sccache (recommended for compile-time A/B)")
    p_ab.add_argument("--time-trace", action="store_true", help="Enable Clang -ftime-trace or MSVC /Bt+")
    p_ab.add_argument("--no-vcpkg", action="store_true", help="Skip vcpkg for vcpkg_overlay targets (use pre-installed reflect-cpp)")
    p_ab.add_argument("--skip-tests", action="store_true", help="Skip ctest execution (compile-only A/B)")
    p_ab.add_argument("--refresh", action="store_true", help="Fetch latest commits into reflect-cpp mirror")
    p_ab.add_argument("--cmake-arg", action="append", default=[], help="Extra -D... arg forwarded to CMake")
    p_ab.set_defaults(func=cmd_ab)

    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
