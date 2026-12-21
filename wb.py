#!/usr/bin/env python3
"""refl-cpp-workbench CLI: fetch, single-variant test, and A/B regression runner."""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

try:
    from workbench.bssan import (
        BSSAN_SUBCOMMANDS,
        Colors as BssanColors,
        add_bssan_flags,
        compute_diff as bssan_compute_diff,
        configure_for_repo_dir as bssan_configure_for_repo,
        dispatch_workbench_bssan_subcommand,
        evaluate_budgets as bssan_evaluate_budgets,
        print_report as bssan_print_report,
        run_scan as bssan_run_scan,
    )
    _HAS_PY_BSSAN = True
except ImportError:
    _HAS_PY_BSSAN = False
    BSSAN_SUBCOMMANDS = (
        "build",
        "trace",
        "matrix",
        "diff",
        "what-if-drop",
        "guide",
        "scan",
        "graph",
        "explore",
    )
    BssanColors = None  # type: ignore[assignment]
    add_bssan_flags = None  # type: ignore[assignment]
    bssan_compute_diff = None  # type: ignore[assignment]
    bssan_configure_for_repo = None  # type: ignore[assignment]
    dispatch_workbench_bssan_subcommand = None  # type: ignore[assignment]
    bssan_evaluate_budgets = None  # type: ignore[assignment]
    bssan_print_report = None  # type: ignore[assignment]
    bssan_run_scan = None  # type: ignore[assignment]
from workbench.build import RunResult, run_target_variant
from workbench.config import load_corpus, select_targets
from workbench.env import (
    build_subprocess_env,
    compiler_version,
    detect_host_resources,
    detect_toolchain,
    find_vcpkg_toolchain,
    resolve_target_jobs,
)
from workbench.gh_cli import detect_github_cli_status
from workbench.git_ops import (
    ensure_reflect_cpp_mirror,
    ensure_target_checkout,
    resolve_reflect_cpp_variant,
)
from workbench.inject import prepare_injection
from workbench.interleaved import parse_variant_specs, run_interleaved
from workbench.presets import PRESETS, RunPreset, resolve_preset_targets
from workbench.qualify import (
    ALL_STAGES as QUALIFY_ALL_STAGES,
    PROFILE_STAGES as QUALIFY_PROFILE_STAGES,
    merge_qualify_receipts,
    run_qualify,
)
from workbench.queue_manifest import (
    DEFAULT_MANIFEST_REL,
    DEFAULT_MIRROR_REL,
    assign_ranks,
    audit_queue_manifest,
    compile_check_description_snippets,
    fetch_queue_status,
    format_audit_findings,
    format_queue_status,
    load_manifest,
    mark_merged,
    render_agent_comments,
    render_descriptions_comments,
    render_fork_pr_body,
    render_merged_comment,
    render_pr_body,
    save_manifest,
    sync_comment,
    sync_fork_prs,
    validate_manifest,
)
from workbench.report import format_issue_post_hint, write_ab_report, write_single_report
from workbench.scheduler import ScheduledJob, build_parallel_plan, run_lpt_scheduler
from workbench.tracked_bench import (
    DEFAULT_CANDIDATE_REF,
    DEFAULT_ISSUE_REPO,
    load_tracked_bench_results,
    publish_tracked_bench,
    run_tracked_bench,
    update_queue_from_tracked_bench,
)

def _detect_root() -> Path:
    """Resolve workbench repo root from CWD (if inside a checkout) or next to wb.py."""
    here = Path(__file__).resolve().parent
    if (here / "corpus.toml").is_file():
        return here
    cwd = Path.cwd().resolve()
    for cand in (cwd, *cwd.parents):
        if (cand / "corpus.toml").is_file():
            return cand
    return here


ROOT = _detect_root()

_MAIN_HELP_DESC = """\
reflect-cpp A/B regression, compile-time, and benchmark workbench.

Presets (start here):
  quick <candidate>     Fast iteration check (~1-2 min): Tier 0 A/B with warm ccache
  bench <candidate>     Publishable signal (~10-15 min): N=3 interleaved compile+runtime medians
  full  <candidate>     Full battle-test (~30-60 min): cold clean A/B across Tier 0-2 OSS targets
                        (alias: battle; add --parallel-targets for fast correctness sweeps)
  tracked-bench         Automated tracked A/B + interleaved receipts, GitHub issue publishing & PR sync
  qualify [candidate]   Cross-platform (Linux/macOS/Windows) PR & release qualification matrix
  bssan [candidate]     HeaderBS & compile-time pitfall sanitizer (includes, hygiene, AST/symbol bloat)
  json-impact           Compare two or three reflect-cpp revisions and generate JSON benchmark charts and bssan reports

Setup & Discovery:
  doctor                Check host CPUs, RAM, disk, compilers, and caches
  list                  List configured corpus targets and presets
  fetch                 Pre-clone reflect-cpp mirror and selected target repos

Low-Level Commands:
  run                   Single-variant build, test, and benchmark run
  ab                    Custom A/B comparison on explicit targets/flags
  interleaved           Custom N>=3 strictly interleaved runtime / surgical-TU sweep

Queue Manifest:
  queue                 Validate, render, check, or sync the upstream PR queue comment"""

_MAIN_HELP_EPILOG = """\
Examples:
  refl-wb doctor
  refl-wb quick /path/to/reflect-cpp
  refl-wb quick pr/789 --baseline upstream/main
  refl-wb quick https://github.com/munich-data-engineering/reflect-cpp/pull/789
  refl-wb bench my-branch --compiler clang++ --issue 14
  refl-wb full  my-branch --parallel-targets --dry-run
  refl-wb tracked-bench origin/upstream-queue --summary-issue 34 --dry-run
  refl-wb qualify origin/queue/my-pr --vs origin/main --profile fast --dry-run
  refl-wb bssan
  refl-wb bssan origin/upstream-queue --vs upstream/main

Variant specs accepted anywhere a ref/path is expected:
  local path | branch/tag/SHA | upstream/<branch> | pr/<N> | #<N> |
  owner/repo#<N> | owner/repo@<ref> | GitHub PR/tree/commit URL

Run `refl-wb <command> --help` for full options on any command."""

_PRESET_EPILOGS: dict[str, str] = {
    "quick": """\
Examples:
  refl-wb quick pr/789
  refl-wb quick https://github.com/munich-data-engineering/reflect-cpp/pull/789
  refl-wb quick my-branch
  refl-wb quick /path/to/reflect-cpp --compiler clang++ --issue 14
  refl-wb quick my-branch --extra-target fanuc-libs --dry-run""",
    "bench": """\
Examples:
  refl-wb bench pr/789 --baseline upstream/main --compiler clang++
  refl-wb bench my-branch --compiler clang++ --issue 14
  refl-wb bench --variants A=upstream/main B=pr/789 C=my-branch --repeats 5
  refl-wb bench my-branch --dry-run""",
    "full": """\
Examples:
  refl-wb full pr/789 --baseline upstream/main --compiler clang++
  refl-wb full my-branch --parallel-targets --issue 14
  refl-wb battle my-branch --build-type Debug --dry-run""",
}

_QUEUE_HELP_DESC = """\
Manage the code-generated upstream PR queue manifest, PR body, and comments.

Commands:
  validate              Validate queue/upstream-queue.json, descriptions, and git mirror
  render [target]       Render 'body', 'descriptions', 'agents' (default), or 'merged'
  check                 Check live GitHub PR body & comments for drift (read-only)
  sync                  Update (or create) PR body & comments on GitHub in place
  mark-merged <id>      Move a merged commit/PR out of the queue & unblock children

Defaults:
  --manifest            queue/upstream-queue.json
  --git-dir             Auto-detected from .work/reflect-cpp/mirror.git (skip: --no-git)
  --target              all (for check/sync); agents (for render)"""

_QUEUE_HELP_EPILOG = """\
Examples:
  refl-wb queue validate
  refl-wb queue check
  refl-wb queue sync
  refl-wb queue sync --dry-run
  refl-wb queue mark-merged 804
  refl-wb queue render body

Run `refl-wb queue <action> --help` for full options on any action."""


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
    work_dir = _work_dir(args)
    env = build_subprocess_env(tc, work_dir)
    host = detect_host_resources(work_dir)
    vcpkg_tc = find_vcpkg_toolchain(env)
    print(f"Platform   : {tc.platform}")
    print(
        f"Host       : {host.cpu_count} CPUs | RAM {host.available_ram_gib:.1f}/{host.total_ram_gib:.1f} GiB "
        f"(usable {host.usable_ram_gib:.1f} GiB)"
        + (f" | Disk free {host.free_disk_gib:.1f} GiB" if host.free_disk_gib is not None else "")
    )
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
    gh_info = detect_github_cli_status(env)
    if gh_info["bgh_path"]:
        bgh_label = gh_info["bgh_version"] or "bgh"
        fb_txt = f" | fallback: {gh_info['gh_version'] or 'gh'}" if gh_info["gh_path"] else ""
        print(
            f"GitHub CLI : {bgh_label} ({gh_info['bgh_path']}){fb_txt} "
            f"[auth: {gh_info['auth_status']} — {gh_info['auth_detail']}]"
        )
    elif gh_info["gh_path"]:
        gh_label = gh_info["gh_version"] or "gh"
        print(
            f"GitHub CLI : {gh_label} ({gh_info['gh_path']}) "
            f"[install bgh for batched GraphQL; auth: {gh_info['auth_status']} — {gh_info['auth_detail']}]"
        )
    else:
        print("GitHub CLI : not found (install bgh or gh for --publish / queue sync / queue status)")
    missing = [k for k, v in (("git", tc.git), ("cmake", tc.cmake), ("cxx", tc.cxx)) if not v]
    if missing:
        print(f"\nWARNING: Missing required tool(s): {', '.join(missing)}")
        return 1
    return 0


def cmd_list(args: argparse.Namespace) -> int:
    corpus = load_corpus(ROOT)
    tc = detect_toolchain(use_msvc_env=False)
    print(f"Host platform: {tc.platform}")
    if corpus.reflect_cpp.upstream and corpus.reflect_cpp.upstream != corpus.reflect_cpp.repo:
        print(f"reflect-cpp  : upstream={corpus.reflect_cpp.upstream}")
        print(
            f"               origin  ={corpus.reflect_cpp.repo} "
            f"(default_rev={corpus.reflect_cpp.default_rev[:12]})\n"
        )
    else:
        print(
            f"reflect-cpp  : {corpus.reflect_cpp.repo} "
            f"(default_rev={corpus.reflect_cpp.default_rev[:12]})\n"
        )
    print(f"{'TARGET':<24} {'TIER':<5} {'JOBS':<6} {'INJECTION':<15} {'PLATFORMS':<22} NOTES")
    print("-" * 109)
    for t in corpus.targets.values():
        plats = ",".join(t.platforms)
        marker = "" if tc.platform in t.platforms else " [other OS]"
        jobs_hint = str(t.recommended_jobs) if t.recommended_jobs is not None else "auto"
        print(
            f"{t.name:<24} {t.tier:<5} {jobs_hint:<6} {t.injection:<15} {plats:<22} {t.notes}{marker}"
        )
    print("\nPRESET (aliases)         ENGINE        SUMMARY")
    print("-" * 109)
    for preset in PRESETS.values():
        alias_txt = f" ({', '.join(preset.aliases)})" if preset.aliases else ""
        label = f"{preset.name}{alias_txt}"
        print(f"{label:<24} {preset.engine:<13} {preset.summary}")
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

    host = detect_host_resources(work_dir)
    parallel_targets = bool(getattr(args, "parallel_targets", False))
    print(f"=== refl-cpp-workbench Single Run ({stamp}) ===")
    print(f"  Variant  : {var.spec} -> {var.path} ({var.rev})")
    print(f"  Targets  : {', '.join(t.name for t in targets)}")
    jobs_desc = str(args.jobs) if args.jobs is not None else "adaptive"
    print(
        f"  Host     : {host.cpu_count} CPUs | usable RAM {host.usable_ram_gib:.1f} GiB"
        + (" | mode=parallel-targets (LPT)" if parallel_targets else " | mode=sequential")
    )
    print(
        f"  Compiler : {compiler_version(tc.cxx, env)} | {args.build_type} | "
        f"jobs={jobs_desc} | ccache={not args.no_ccache}\n"
    )

    results: dict[str, RunResult] = {}
    scheduler_meta: dict[str, object] | None = None
    if parallel_targets and len(targets) > 1:
        checkouts = {t.name: ensure_target_checkout(t, ROOT, work_dir, env) for t in targets}
        target_by_name = {t.name: t for t in targets}
        plan_jobs = build_parallel_plan(
            targets, [var.label], host, args.build_type, requested_jobs=args.jobs
        )

        def _worker(job: ScheduledJob) -> RunResult:
            t = target_by_name[job.target_name]
            plan = prepare_injection(
                target=t,
                base_checkout=checkouts[t.name],
                variant=var,
                tc=tc,
                work_dir=work_dir,
                build_type=args.build_type,
                jobs=job.cpu_slots,
                env=env,
                no_vcpkg=args.no_vcpkg,
                corpus_root=ROOT,
                clean=args.clean,
            )
            return run_target_variant(
                target=t,
                variant=var,
                plan=plan,
                tc=tc,
                work_dir=work_dir,
                logs_root=logs_root,
                env=env,
                build_type=args.build_type,
                jobs=job.cpu_slots,
                clean=args.clean,
                use_ccache=not args.no_ccache,
                time_trace=args.time_trace,
                skip_tests=args.skip_tests,
                extra_cmake_args=args.cmake_arg,
            )

        raw_res, sched_stats = run_lpt_scheduler(plan_jobs, host, _worker)
        for t in targets:
            results[t.name] = raw_res[f"{t.name}:{var.label}"]
        scheduler_meta = {
            "max_concurrent": sched_stats.max_concurrent,
            "peak_scheduled_ram_gib": sched_stats.peak_scheduled_ram_gib,
            "peak_scheduled_cpus": sched_stats.peak_scheduled_cpus,
            "launch_order": sched_stats.launch_order,
        }
    else:
        for t in targets:
            eff_jobs = resolve_target_jobs(
                t, args.jobs, args.build_type, cpus=host.cpu_count, mem_gib=host.available_ram_gib
            )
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

    meta: dict[str, object] = {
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
        "parallel_targets": parallel_targets,
        "scheduler": scheduler_meta,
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
    run_prefix = getattr(args, "run_prefix", None) or "ab"
    report_dir = _resolve_report_dir(args, run_prefix, stamp, tc.compiler_slug, args.build_type)
    logs_root = report_dir / "logs"

    host = detect_host_resources(work_dir)
    parallel_targets = bool(getattr(args, "parallel_targets", False))
    print(f"=== refl-cpp-workbench A/B Run ({stamp}) ===")
    print(f"  Baseline  A : {var_a.spec} -> {var_a.path} ({var_a.rev})")
    print(f"  Candidate B : {var_b.spec} -> {var_b.path} ({var_b.rev})")
    print(f"  Targets     : {', '.join(t.name for t in targets)}")
    jobs_desc = str(args.jobs) if args.jobs is not None else "adaptive"
    print(
        f"  Host        : {host.cpu_count} CPUs | usable RAM {host.usable_ram_gib:.1f} GiB"
        + (
            " | mode=parallel-targets (LPT; timings non-benchmark)"
            if parallel_targets
            else " | mode=sequential"
        )
    )
    print(
        f"  Compiler    : {compiler_version(tc.cxx, env)} | {args.build_type} | "
        f"jobs={jobs_desc} | ccache={not args.no_ccache}\n"
    )

    results_a: dict[str, RunResult] = {}
    results_b: dict[str, RunResult] = {}
    scheduler_meta: dict[str, object] | None = None

    if parallel_targets and len(targets) > 1:
        # Pre-sync all target checkouts sequentially so git mirrors never contend.
        checkouts = {t.name: ensure_target_checkout(t, ROOT, work_dir, env) for t in targets}
        target_by_name = {t.name: t for t in targets}
        variant_by_label = {"A": var_a, "B": var_b}
        plan_jobs = build_parallel_plan(
            targets, ["A", "B"], host, args.build_type, requested_jobs=args.jobs
        )

        def _ab_worker(job: ScheduledJob) -> RunResult:
            t = target_by_name[job.target_name]
            var = variant_by_label[job.variant_label]
            plan = prepare_injection(
                target=t,
                base_checkout=checkouts[t.name],
                variant=var,
                tc=tc,
                work_dir=work_dir,
                build_type=args.build_type,
                jobs=job.cpu_slots,
                env=env,
                no_vcpkg=args.no_vcpkg,
                corpus_root=ROOT,
                clean=args.clean,
            )
            return run_target_variant(
                target=t,
                variant=var,
                plan=plan,
                tc=tc,
                work_dir=work_dir,
                logs_root=logs_root,
                env=env,
                build_type=args.build_type,
                jobs=job.cpu_slots,
                clean=args.clean,
                use_ccache=not args.no_ccache,
                time_trace=args.time_trace,
                skip_tests=args.skip_tests,
                extra_cmake_args=args.cmake_arg,
            )

        raw_res, sched_stats = run_lpt_scheduler(plan_jobs, host, _ab_worker)
        for t in targets:
            results_a[t.name] = raw_res[f"{t.name}:A"]
            results_b[t.name] = raw_res[f"{t.name}:B"]
        scheduler_meta = {
            "max_concurrent": sched_stats.max_concurrent,
            "peak_scheduled_ram_gib": sched_stats.peak_scheduled_ram_gib,
            "peak_scheduled_cpus": sched_stats.peak_scheduled_cpus,
            "launch_order": sched_stats.launch_order,
        }
    else:
        for t in targets:
            eff_jobs = resolve_target_jobs(
                t, args.jobs, args.build_type, cpus=host.cpu_count, mem_gib=host.available_ram_gib
            )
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

    meta: dict[str, object] = {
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
        "preset": getattr(args, "preset_name", None),
        "parallel_targets": parallel_targets,
        "scheduler": scheduler_meta,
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
        run_prefix=getattr(args, "run_prefix", None) or "interleaved",
        preset=getattr(args, "preset_name", None),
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


def _resolve_preset_candidate(args: argparse.Namespace, default_rev: str) -> tuple[str, str]:
    pos = getattr(args, "candidate_pos", None)
    flag = getattr(args, "candidate", None)
    if pos and flag and pos != flag:
        raise ValueError(
            f"Specify candidate either positionally ('{pos}') or via --candidate ('{flag}'), not both."
        )
    baseline = getattr(args, "baseline", None) or default_rev
    candidate = pos or flag or baseline
    return baseline, candidate


def cmd_preset(args: argparse.Namespace) -> int:
    preset: RunPreset = PRESETS[args.preset_name]
    corpus = load_corpus(ROOT)
    tc = detect_toolchain(
        cxx_override=args.compiler,
        generator_override=args.generator,
        use_msvc_env=True,
    )
    targets = resolve_preset_targets(
        preset,
        corpus,
        platform=tc.platform,
        extra_targets=args.extra_target or [],
        include_unsupported=args.all_platforms,
    )
    if not targets:
        print(f"No matching targets for preset '{preset.name}' on platform '{tc.platform}'.")
        return 1

    try:
        baseline, candidate = _resolve_preset_candidate(args, corpus.reflect_cpp.default_rev)
    except ValueError as ex:
        print(f"ERROR: {ex}", file=sys.stderr)
        return 2

    build_type = args.build_type or preset.default_build_type
    no_ccache = preset.default_no_ccache
    if getattr(args, "no_ccache", False):
        no_ccache = True
    if getattr(args, "ccache", False):
        no_ccache = False

    clean = preset.default_clean
    if getattr(args, "clean", False):
        clean = True
    if getattr(args, "no_clean", False):
        clean = False

    raw_variant_specs: list[str] = []
    if preset.engine == "interleaved":
        raw_variant_specs = [*(getattr(args, "variants", None) or []), *(getattr(args, "variant", None) or [])]
        if not raw_variant_specs:
            raw_variant_specs = [f"A={baseline}", f"B={candidate}"]

    if args.dry_run:
        work_dir = _work_dir(args)
        host = detect_host_resources(work_dir)
        parallel_targets = bool(getattr(args, "parallel_targets", False))
        results_root = _results_dir(args)
        out_hint = (
            Path(args.output_dir).resolve()
            if args.output_dir
            else (results_root / f"{preset.name}-<timestamp>-{tc.compiler_slug}-{build_type}")
        )
        print(f"=== Preset Plan: {preset.name} ({preset.engine}) ===")
        print(f"  Summary    : {preset.summary}")
        print(f"  Platform   : {tc.platform} | compiler={tc.compiler_slug} | build_type={build_type}")
        print(
            f"  Host       : {host.cpu_count} CPUs | RAM {host.available_ram_gib:.1f}/{host.total_ram_gib:.1f} GiB "
            f"(usable {host.usable_ram_gib:.1f} GiB)"
            + (f" | disk free {host.free_disk_gib:.1f} GiB" if host.free_disk_gib is not None else "")
        )
        print(f"  Targets    : {', '.join(t.name for t in targets)}")
        if preset.engine == "interleaved":
            repeats = args.repeats if args.repeats is not None else preset.default_repeats
            print(f"  Variants   : {', '.join(raw_variant_specs)}")
            print(f"  Mode/Reps  : mode={preset.interleaved_mode} | repeats={repeats} | warmup={args.warmup}")
            print(f"  TUs        : {', '.join(preset.tu_patterns)}")
            print(f"  Control TU : {preset.control_tu or 'none'}")
        else:
            print(f"  Baseline A : {baseline}")
            print(f"  Candidate B: {candidate}")
        print(f"  Cache/Clean: ccache={'off' if no_ccache else 'on'} | clean={clean}")
        print(f"  Jobs       : {args.jobs if args.jobs is not None else 'adaptive (RAM-aware)'}")
        if preset.engine == "ab" and parallel_targets:
            plan_jobs = build_parallel_plan(
                targets, ["A", "B"], host, build_type, requested_jobs=args.jobs
            )
            print("  Scheduling : parallel-targets (LPT 2D RAM/CPU + locks; timings non-benchmark)")
            for j in plan_jobs:
                locks_s = ",".join(sorted(j.locks))
                print(
                    f"    - {j.job_id:<26} est={j.est_duration_sec:>4.0f}s  "
                    f"jobs={j.cpu_slots:<2}  ram={j.ram_gib:>4.1f} GiB  locks=[{locks_s}]"
                )
        print(f"  Output Dir : {out_hint}")
        if args.issue:
            print(f"  Issue      : #{args.issue.lstrip('#')}")
        return 0

    if preset.engine == "ab":
        forwarded = argparse.Namespace(
            work_dir=args.work_dir,
            results_dir=args.results_dir,
            output_dir=args.output_dir,
            issue=args.issue,
            preset_name=preset.name,
            run_prefix=preset.name,
            parallel_targets=bool(getattr(args, "parallel_targets", False)),
            baseline=baseline,
            candidate=candidate,
            target=[t.name for t in targets],
            tier=None,
            max_tier=2,
            all_platforms=args.all_platforms,
            compiler=args.compiler,
            generator=args.generator,
            build_type=build_type,
            jobs=args.jobs,
            clean=clean,
            no_ccache=no_ccache,
            time_trace=args.time_trace,
            no_vcpkg=args.no_vcpkg,
            skip_tests=args.skip_tests,
            refresh=args.refresh,
            cmake_arg=args.cmake_arg or [],
        )
        return cmd_ab(forwarded)

    forwarded_int = argparse.Namespace(
        work_dir=args.work_dir,
        results_dir=args.results_dir,
        output_dir=args.output_dir,
        issue=args.issue,
        preset_name=preset.name,
        run_prefix=preset.name,
        variants=raw_variant_specs,
        variant=[],
        target=[t.name for t in targets],
        mode=preset.interleaved_mode,
        repeats=args.repeats if args.repeats is not None else preset.default_repeats,
        warmup=args.warmup,
        tu=list(preset.tu_patterns),
        control_tu=preset.control_tu,
        compiler=args.compiler,
        generator=args.generator,
        build_type=build_type,
        jobs=args.jobs,
        clean=clean,
        no_ccache=no_ccache,
        no_vcpkg=args.no_vcpkg,
        refresh=args.refresh,
        skip_build=args.skip_build,
        cmake_arg=args.cmake_arg or [],
        bench_arg=args.bench_arg or [],
    )
    return cmd_interleaved(forwarded_int)


def _resolve_manifest_path(raw: str | None) -> tuple[Path, str]:
    if raw:
        path = Path(raw)
        if not path.is_absolute() and not path.exists() and (ROOT / path).exists():
            path = ROOT / path
    else:
        path = ROOT / DEFAULT_MANIFEST_REL
    resolved = path.resolve()
    try:
        source_label = resolved.relative_to(ROOT).as_posix()
    except ValueError:
        source_label = path.as_posix()
    return path, source_label


def _resolve_queue_render_target(args: argparse.Namespace) -> str:
    pos = getattr(args, "target_pos", None)
    flag = getattr(args, "target", None)
    if pos and flag and pos != flag:
        raise ValueError(
            f"Specify render target either positionally ({pos!r}) or via --target ({flag!r}), not both."
        )
    return pos or flag or "agents"


def _resolve_queue_git_dir(args: argparse.Namespace, *, action: str) -> Path | None:
    if action not in ("validate", "check", "sync"):
        return None
    if getattr(args, "no_git", False):
        return None
    explicit = getattr(args, "git_dir", None)
    if explicit:
        return Path(explicit)
    default_mirror = _work_dir(args) / "reflect-cpp" / "mirror.git"
    if default_mirror.exists():
        return default_mirror
    print(
        f"Note: git mirror not found at {default_mirror}; skipping git cross-check "
        "(pass --git-dir PATH or --no-git).",
        file=sys.stderr,
    )
    return None


def cmd_queue(args: argparse.Namespace) -> int:
    action = getattr(args, "queue_action", None)
    if not action:
        args.queue_parser.print_help()
        return 0

    render_target: str | None = None
    if action == "render":
        try:
            render_target = _resolve_queue_render_target(args)
        except ValueError as ex:
            print(f"ERROR: {ex}", file=sys.stderr)
            return 2

    manifest_path, source_label = _resolve_manifest_path(getattr(args, "manifest", None))
    try:
        data = load_manifest(manifest_path)
    except (OSError, ValueError) as ex:
        print(f"ERROR: failed to load manifest {manifest_path}: {ex}", file=sys.stderr)
        return 1

    git_dir = _resolve_queue_git_dir(args, action=action)
    queue_dir_candidate = manifest_path.parent
    eff_target = render_target if action == "render" else getattr(args, "target", None)
    check_queue_dir = (
        queue_dir_candidate
        if (queue_dir_candidate / "pr-header.md").is_file()
        or eff_target in ("body", "descriptions")
        else None
    )
    # When auditing specific fork PRs (`queue validate --audit --pr N`), validate schema & local
    # descriptions without letting an un-folded `#209` branch tip block per-PR branch audits.
    scoped_pr_audit = (
        action == "validate"
        and (bool(getattr(args, "audit", False)) or bool(getattr(args, "check_snippets", False)))
        and bool(getattr(args, "pr", None))
    )
    errors = validate_manifest(
        data,
        git_dir=None if scoped_pr_audit else git_dir,
        queue_dir=check_queue_dir,
    )
    if errors:
        print(
            f"ERROR: manifest validation failed ({len(errors)} error(s)) for {manifest_path}:",
            file=sys.stderr,
        )
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        return 1

    if action == "validate":
        n_items = len(data["items"])
        n_merged = len(data["merged"])
        want_audit = bool(getattr(args, "audit", False))
        want_snippets = bool(getattr(args, "check_snippets", False))
        if want_audit or want_snippets:
            pr_filter = getattr(args, "pr", None) or None
            audit_findings = []
            if want_audit:
                if not git_dir:
                    print(
                        "ERROR: `--audit` requires the reflect-cpp git mirror "
                        "(pass --git-dir PATH or run `refl-wb fetch`).",
                        file=sys.stderr,
                    )
                    return 2
                audit_findings.extend(
                    audit_queue_manifest(
                        data,
                        git_dir=git_dir,
                        queue_dir=manifest_path.parent,
                        pr_numbers=pr_filter,
                        check_merge_conflicts=not bool(getattr(args, "no_merge_check", False)),
                    )
                )
            if want_snippets:
                corpus = load_corpus(ROOT)
                tc = detect_toolchain(cxx_override=getattr(args, "compiler", None), use_msvc_env=False)
                if not tc.cxx:
                    print("ERROR: `--check-snippets` requires a C++ compiler on PATH.", file=sys.stderr)
                    return 2
                env = build_subprocess_env(tc, _work_dir(args))
                is_msvc = Path(tc.cxx).name.lower() in ("cl", "cl.exe", "clang-cl", "clang-cl.exe")
                pr_set = set(pr_filter) if pr_filter else None
                for item in data["items"]:
                    fpr = item.get("fork_pr")
                    if pr_set is not None and fpr not in pr_set:
                        continue
                    desc_file = (
                        manifest_path.parent / "descriptions" / f"pr-{fpr}.md"
                        if isinstance(fpr, int)
                        else manifest_path.parent / "descriptions" / f"{item.get('commit', '')}.md"
                    )
                    if not desc_file.is_file():
                        continue
                    branch = item.get("branch")
                    spec = f"origin/{branch}" if isinstance(branch, str) and branch else str(item.get("full_sha") or "")
                    if not spec:
                        continue
                    var = resolve_reflect_cpp_variant(
                        label=f"snip-{fpr or item.get('commit', 'x')}",
                        spec=spec,
                        rc=corpus.reflect_cpp,
                        work_dir=_work_dir(args),
                        env=env,
                        refresh=False,
                    )
                    sn_findings, _ = compile_check_description_snippets(
                        desc_file.read_text(encoding="utf-8"),
                        var.path,
                        tc.cxx,
                        pr_label=f"#{fpr}" if isinstance(fpr, int) else str(item.get("commit", "?")),
                        env=env,
                        is_msvc=is_msvc,
                    )
                    audit_findings.extend(sn_findings)

            err_count = sum(1 for f in audit_findings if f.severity == "error")
            warn_count = sum(1 for f in audit_findings if f.severity != "error")
            strict_warn = bool(getattr(args, "strict_warnings", False))
            if getattr(args, "json_out", False):
                print(
                    json.dumps(
                        {
                            "errors": err_count,
                            "warnings": warn_count,
                            "findings": [f.to_dict() for f in audit_findings],
                        },
                        indent=2,
                    )
                )
            else:
                print(format_audit_findings(audit_findings))
            if err_count > 0 or (strict_warn and warn_count > 0):
                return 1
            return 0

        if git_dir:
            pr = data["pr"]
            print(
                f"OK: {source_label} is valid and matches "
                f"{pr['base']}..{pr['branch']} ({n_items} queued, {n_merged} merged)."
            )
        else:
            print(
                f"OK: {source_label} is valid "
                f"({n_items} queued, {n_merged} merged, {len(data['follow_ups'])} follow-ups, "
                f"{len(data['parked'])} parked, {len(data['verification'])} verification targets)."
            )
        return 0

    if action == "mark-merged":
        try:
            updated, summary = mark_merged(
                data,
                args.selector,
                upstream_pr=args.upstream_pr,
                merged_at=args.merged_at,
                note=args.note,
            )
            save_manifest(manifest_path, updated)
        except (OSError, ValueError) as ex:
            print(f"ERROR: {ex}", file=sys.stderr)
            return 1
        unblocked = summary["unblocked_children"]
        unblocked_txt = f"; unblocked children: {', '.join(unblocked)}" if unblocked else ""
        fu_txt = (
            f"; dropped {summary['dropped_follow_ups']} follow-up(s)"
            if summary["dropped_follow_ups"]
            else ""
        )
        print(
            f"Marked {summary.get('key', summary['commit'])} (#{summary['upstream_pr']}, {summary['merged_at']}) "
            f"as merged in {source_label}{unblocked_txt}{fu_txt}."
        )
        return 0

    if action == "render":
        assert render_target is not None
        try:
            if render_target == "body":
                rendered = render_pr_body(
                    data, manifest_path.parent, source_label=source_label
                )
            elif render_target == "descriptions":
                desc_parts = render_descriptions_comments(
                    data, manifest_path.parent, source_label=source_label
                )
                rendered = "\n\n---\n\n".join(body.rstrip("\n") for _, body in desc_parts) + "\n"
            elif render_target == "merged":
                rendered = render_merged_comment(data, source_label=source_label)
            elif render_target == "fork-pr":
                pr_num = getattr(args, "pr", None)
                if not pr_num:
                    raise ValueError("`refl-wb queue render fork-pr` requires --pr <N>.")
                ranked = assign_ranks(data["items"])
                found = [(r, it) for r, it in ranked if it.get("fork_pr") == pr_num]
                if not found:
                    raise ValueError(f"No queued item matches fork_pr #{pr_num}.")
                rank, item = found[0]
                rendered = render_fork_pr_body(
                    data, item, rank, manifest_path.parent, source_label=source_label
                )
            else:
                agent_parts = render_agent_comments(
                    data, source_label=source_label, queue_dir=manifest_path.parent
                )
                rendered = "\n\n---\n\n".join(body.rstrip("\n") for _, body in agent_parts) + "\n"
        except ValueError as ex:
            print(f"ERROR: {ex}", file=sys.stderr)
            return 1
        out_path = getattr(args, "output", None)
        if out_path:
            dest = Path(out_path)
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(rendered, encoding="utf-8")
            print(f"Wrote {dest} ({len(rendered)} chars)")
        else:
            sys.stdout.write(rendered)
        return 0

    if action == "status":
        pr_filter = getattr(args, "pr", None) or None
        cache_arg = getattr(args, "cache", "60s")
        cache_ttl = None if cache_arg in (None, "", "0", "off") else cache_arg
        try:
            report = fetch_queue_status(
                data,
                pr_numbers=pr_filter,
                cache_ttl=cache_ttl,
            )
        except (RuntimeError, ValueError) as ex:
            print(f"ERROR: {ex}", file=sys.stderr)
            return 1
        if getattr(args, "json_out", False):
            print(json.dumps(report, indent=2))
        else:
            sys.stdout.write(
                format_queue_status(
                    report,
                    problems_only=bool(getattr(args, "problems_only", False)),
                )
            )
        return 0

    if action in ("check", "sync"):
        target = getattr(args, "target", "all")
        pr_filter = getattr(args, "pr", None) or None
        try:
            if target == "fork-prs":
                return sync_fork_prs(
                    data,
                    queue_dir=manifest_path.parent,
                    check_only=(action == "check"),
                    dry_run=bool(getattr(args, "dry_run", False)),
                    pr_numbers=pr_filter,
                    source_label=source_label,
                )
            if target == "all-with-prs":
                rc1 = sync_comment(
                    data,
                    check_only=(action == "check"),
                    dry_run=bool(getattr(args, "dry_run", False)),
                    source_label=source_label,
                    target="all",
                    queue_dir=manifest_path.parent,
                    manifest_path=manifest_path,
                )
                rc2 = sync_fork_prs(
                    data,
                    queue_dir=manifest_path.parent,
                    check_only=(action == "check"),
                    dry_run=bool(getattr(args, "dry_run", False)),
                    pr_numbers=pr_filter,
                    source_label=source_label,
                )
                return 0 if (rc1 == 0 and rc2 == 0) else 1
            return sync_comment(
                data,
                check_only=(action == "check"),
                dry_run=bool(getattr(args, "dry_run", False)),
                source_label=source_label,
                target=target,
                queue_dir=manifest_path.parent,
                manifest_path=manifest_path,
            )
        except (RuntimeError, ValueError) as ex:
            print(f"ERROR: {ex}", file=sys.stderr)
            return 1

    print(f"ERROR: unknown queue action {action!r}", file=sys.stderr)
    return 2


def cmd_json_impact(args: argparse.Namespace) -> int:
    from workbench.json_impact import command

    return command(args, _work_dir(args), _results_dir(args))


def cmd_qualify(args: argparse.Namespace) -> int:
    merge_paths = getattr(args, "merge", None) or []
    if merge_paths:
        try:
            merged, md = merge_qualify_receipts([Path(p) for p in merge_paths])
        except (OSError, ValueError) as ex:
            print(f"ERROR: {ex}", file=sys.stderr)
            return 1
        out_path = getattr(args, "output", None)
        if out_path:
            dest = Path(out_path)
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(md, encoding="utf-8")
            print(f"Wrote combined matrix to {dest}")
        else:
            sys.stdout.write(md)
        return 1 if merged.get("overall") == "FAIL" else 0

    cand = getattr(args, "candidate", None) or DEFAULT_CANDIDATE_REF
    raw_stages = getattr(args, "stages", None)
    stages: list[str] | None = None
    if raw_stages:
        stages = [s.strip() for chunk in raw_stages for s in chunk.split(",") if s.strip()]
        unknown = sorted(set(stages) - set(QUALIFY_ALL_STAGES))
        if unknown:
            print(
                f"ERROR: unknown qualify stage(s): {', '.join(unknown)} "
                f"(valid: {', '.join(QUALIFY_ALL_STAGES)})",
                file=sys.stderr,
            )
            return 2

    raw_compilers = getattr(args, "compilers", None)
    explicit_compilers: list[str] | None = None
    if raw_compilers:
        explicit_compilers = [c.strip() for chunk in raw_compilers for c in chunk.split(",") if c.strip()]

    raw_formats = getattr(args, "formats", None)
    selected_formats: list[str] | None = None
    if raw_formats:
        toks = [f.strip().lower() for chunk in raw_formats for f in chunk.split(",") if f.strip()]
        if "auto" not in toks and "all" not in toks:
            selected_formats = toks

    raw_consumers = getattr(args, "consumer", None) or []
    explicit_consumers = [c.strip() for chunk in raw_consumers for c in chunk.split(",") if c.strip()] or None

    extra_prefixes = [Path(p) for p in (getattr(args, "prefix_path", None) or [])] or None
    san_opt: bool | None = None
    if getattr(args, "sanitizers", False):
        san_opt = True
    elif getattr(args, "no_sanitizers", False):
        san_opt = False

    out_dir = Path(args.output_dir) if getattr(args, "output_dir", None) else None
    desc_path = Path(args.description) if getattr(args, "description", None) else None

    rc, _, _ = run_qualify(
        corpus_root=ROOT,
        work_dir=_work_dir(args),
        results_dir=_results_dir(args),
        candidate_spec=cand,
        baseline_spec=getattr(args, "vs", None),
        profile=str(getattr(args, "profile", "fast")),
        stages=stages,
        explicit_compilers=explicit_compilers,
        include_legacy=not bool(getattr(args, "no_legacy_compilers", False)),
        selected_formats=selected_formats,
        extra_prefixes=extra_prefixes,
        explicit_consumers=explicit_consumers,
        sanitizers=san_opt,
        jobs=getattr(args, "jobs", None),
        nice_level=getattr(args, "nice", None),
        pr_number=getattr(args, "pr", None),
        description_path=desc_path,
        check_snippets=not bool(getattr(args, "no_check_snippets", False)),
        max_obj_growth_pct=float(getattr(args, "max_obj_growth_pct", 15.0)),
        refresh=bool(getattr(args, "refresh", False)),
        dry_run=bool(getattr(args, "dry_run", False)),
        output_dir=out_dir,
    )
    return rc


def cmd_bssan(args: argparse.Namespace) -> int:
    import shutil
    import subprocess

    if not _HAS_PY_BSSAN:
        bssan_bin = shutil.which("bssan")
        if bssan_bin:
            extra = list(getattr(args, "bssan_args", []) or [])
            if getattr(args, "candidate", None):
                extra = [args.candidate, *extra]
            return subprocess.run([bssan_bin, *extra], check=False).returncode
        print(
            "ERROR: standalone `bssan` binary not found on PATH (install from https://github.com/clockblocker/bssan).",
            file=sys.stderr,
        )
        return 2

    if not shutil.which(args.clang):
        print(f"ERROR: compiler '{args.clang}' not found on PATH", file=sys.stderr)
        return 2

    passes = {p.strip().lower() for p in args.passes.split(",") if p.strip()}
    unknown = passes - {"includes", "hygiene", "stats"}
    if unknown:
        print(f"ERROR: unknown pass(es): {sorted(unknown)}", file=sys.stderr)
        return 2

    args.no_missing_includes = not args.show_missing_includes
    corpus = load_corpus(ROOT)
    work_dir = _work_dir(args)
    tc = detect_toolchain(cxx_override=args.clang, use_msvc_env=False)
    env = build_subprocess_env(tc, work_dir)

    if not args.candidate and args.header_root and Path(args.header_root).exists():
        cand_spec = str(Path(args.header_root).resolve())
    else:
        cand_spec = args.candidate or DEFAULT_CANDIDATE_REF
    cand_var = resolve_reflect_cpp_variant(
        label="bssan-cand",
        spec=cand_spec,
        rc=corpus.reflect_cpp,
        work_dir=work_dir,
        env=env,
        refresh=bool(args.refresh),
    )

    cand_cfg = bssan_configure_for_repo(
        cand_var.path,
        args,
        workbench_root=ROOT,
        all_formats=args.all_formats,
        quick=args.quick,
        thorough=args.thorough,
    )

    baseline_report = None
    base_label = None
    if args.vs:
        base_var = resolve_reflect_cpp_variant(
            label="bssan-base",
            spec=args.vs,
            rc=corpus.reflect_cpp,
            work_dir=work_dir,
            env=env,
            refresh=bool(args.refresh),
        )
        base_label = f"{base_var.spec} ({base_var.rev})"
        base_cfg = bssan_configure_for_repo(
            base_var.path,
            args,
            workbench_root=ROOT,
            all_formats=args.all_formats,
            quick=args.quick,
            thorough=args.thorough,
        )
        print(f"[bssan] scanning baseline:  {base_label}  ({base_var.path})", file=sys.stderr)
        try:
            baseline_report = bssan_run_scan(base_cfg)
        except (ValueError, OSError) as ex:
            print(f"ERROR: {ex}", file=sys.stderr)
            return 2
        baseline_report["variant"] = {"spec": base_var.spec, "rev": base_var.rev, "path": str(base_var.path)}
    elif args.compare:
        baseline_report = json.loads(args.compare.read_text(encoding="utf-8"))
        base_label = str(args.compare)

    cand_label = f"{cand_var.spec} ({cand_var.rev})"
    print(f"[bssan] scanning candidate: {cand_label}  ({cand_var.path})", file=sys.stderr)
    try:
        report = bssan_run_scan(cand_cfg)
    except (ValueError, OSError) as ex:
        print(f"ERROR: {ex}", file=sys.stderr)
        return 2
    report["variant"] = {"spec": cand_var.spec, "rev": cand_var.rev, "path": str(cand_var.path)}

    diff = None
    if baseline_report is not None:
        diff = bssan_compute_diff(report, baseline_report)
        report["diff"] = diff
        report["baseline"] = baseline_report.get("variant") or {"path": base_label}

    violations = bssan_evaluate_budgets(report, diff, cand_cfg)
    report["violations"] = violations

    json_to_stdout = args.json is not None and str(args.json) == "-"
    if args.save_baseline:
        args.save_baseline.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    if json_to_stdout:
        sys.stdout.write(json.dumps(report, indent=2) + "\n")
    else:
        if args.json:
            args.json.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        elif not args.no_save:
            stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            out_dir = _results_dir(args) / f"bssan-{stamp}"
            out_dir.mkdir(parents=True, exist_ok=True)
            out_json = out_dir / "report.json"
            out_json.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
            print(f"[bssan] saved report: {out_json}")

        title = f"BSSan — {cand_label}" + (f" vs {base_label}" if base_label else "")
        c = BssanColors(enabled=(not args.no_color and sys.stdout.isatty()))
        bssan_print_report(report, diff, violations, cand_cfg, c, title=title)
    return 1 if violations else 0


def cmd_tracked_bench(args: argparse.Namespace) -> int:
    from_results = getattr(args, "from_results", None)
    want_publish = bool(getattr(args, "publish", False))
    want_sync = bool(getattr(args, "sync_queue", False))
    want_update_queue = bool(getattr(args, "update_queue", False)) or want_sync
    dry_run = bool(getattr(args, "dry_run", False))

    manifest_path: Path | None = None
    if getattr(args, "manifest", None):
        manifest_path, _ = _resolve_manifest_path(args.manifest)
    else:
        default_mp = ROOT / DEFAULT_MANIFEST_REL
        if default_mp.is_file():
            manifest_path = default_mp

    has_issue = False
    json_path: Path | None = None

    if from_results:
        try:
            payload, json_path = load_tracked_bench_results(from_results)
        except (OSError, ValueError) as ex:
            print(f"ERROR: failed to load --from-results {from_results!r}: {ex}", file=sys.stderr)
            return 1
        report_dir = json_path.parent
        print(f"=== Loaded Tracked Bench Results ({json_path}) ===")
        print(
            f"  Run ID     : {payload['provenance'].get('run_id')} | "
            f"Consumers: {', '.join(payload.get('consumers', {}).keys()) or 'none'}"
        )
    else:
        corpus = load_corpus(ROOT)
        tc = detect_toolchain(cxx_override=args.compiler, generator_override=args.generator)
        work_dir = _work_dir(args)
        env = build_subprocess_env(tc, work_dir, extra=_vcpkg_concurrency_env(args.jobs))

        if not dry_run and (not tc.git or not tc.cmake):
            print("ERROR: git and cmake are required on PATH. Run `wb.py doctor`.", file=sys.stderr)
            return 1

        pos = getattr(args, "candidate_pos", None)
        flag = getattr(args, "candidate", None)
        if pos and flag and pos != flag:
            print(
                f"ERROR: Specify candidate either positionally ({pos!r}) or via --candidate ({flag!r}), not both.",
                file=sys.stderr,
            )
            return 2
        candidate_ref = pos or flag or DEFAULT_CANDIDATE_REF
        base_ref = getattr(args, "base", None) or corpus.reflect_cpp.default_rev

        no_ccache = not bool(getattr(args, "ccache", False))
        clean_between = not bool(getattr(args, "no_clean_between_targets", False))
        skip_incompat = not bool(getattr(args, "no_skip_incompatible", False))
        raw_targets = [*(getattr(args, "targets", None) or []), *(getattr(args, "target", None) or [])]
        baseline_receipts = list(getattr(args, "baseline_receipt", None) or [])
        reuse_from_github = bool(getattr(args, "reuse_baseline_from_github", False))
        reuse_baseline = (
            bool(getattr(args, "reuse_baseline", False))
            or bool(baseline_receipts)
            or reuse_from_github
        )

        try:
            payload, report_dir, has_issue = run_tracked_bench(
                corpus=corpus,
                root=ROOT,
                work_dir=work_dir,
                tc=tc,
                env=env,
                base_ref=base_ref,
                candidate_ref=candidate_ref,
                target_names=raw_targets or None,
                build_type=args.build_type,
                requested_jobs=args.jobs,
                interleaved_runs=args.interleaved_runs,
                no_vcpkg=args.no_vcpkg,
                no_ccache=no_ccache,
                clean_between_targets=clean_between,
                cmake_args=args.cmake_arg or [],
                refresh=args.refresh,
                skip_tests=args.skip_tests,
                skip_incompatible=skip_incompat,
                keep_going=args.keep_going,
                results_dir=_results_dir(args),
                output_dir=Path(args.output_dir) if args.output_dir else None,
                manifest_path=manifest_path,
                reuse_baseline=reuse_baseline,
                baseline_receipts=baseline_receipts or None,
                reuse_baseline_from_github=reuse_from_github,
                issue_repo=args.issue_repo,
                dry_run=dry_run,
            )
        except (ValueError, RuntimeError, OSError) as ex:
            print(f"ERROR: {ex}", file=sys.stderr)
            return 1

        json_path = report_dir / "tracked-bench.json"
        if dry_run:
            if want_publish:
                print(
                    f"[dry-run] would publish per-consumer receipt issues to {args.issue_repo}"
                    + (f" and rollup comment on #{args.summary_issue}" if args.summary_issue else "")
                )
            if want_update_queue:
                print(
                    "[dry-run] would update queue/upstream-queue.json verification and queue/pr-header.md"
                    + (" + sync GitHub PR" if want_sync else "")
                )
            return 0

        print(f"\nTracked bench artifacts written to:\n  {json_path}\n  {report_dir / 'summary.md'}")

    if want_publish:
        try:
            publish_tracked_bench(
                payload,
                issue_repo=args.issue_repo,
                summary_issue=args.summary_issue,
                dry_run=dry_run,
                json_path=json_path,
            )
        except (RuntimeError, ValueError, OSError) as ex:
            print(f"ERROR during GitHub publishing: {ex}", file=sys.stderr)
            return 1

    if want_update_queue:
        git_dir = _resolve_queue_git_dir(args, action="validate")
        try:
            update_queue_from_tracked_bench(
                payload,
                root=ROOT,
                manifest_path=manifest_path,
                git_dir=git_dir,
                sync_queue=want_sync,
                dry_run=dry_run,
            )
        except (RuntimeError, ValueError, OSError) as ex:
            print(f"ERROR during queue update: {ex}", file=sys.stderr)
            return 1

    return 2 if has_issue else 0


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
        help="Related GitHub issue number/ref (e.g. 14) for report metadata and bgh/gh comment hint",
    )
    p.add_argument(
        "--parallel-targets",
        action="store_true",
        help="Pack multiple targets concurrently via LPT RAM/CPU + lock scheduler (correctness/size sweeps; timings non-benchmark)",
    )


def _add_preset_subparser(
    sub: argparse._SubParsersAction[argparse.ArgumentParser], preset: RunPreset
) -> None:
    p = sub.add_parser(
        preset.name,
        aliases=list(preset.aliases),
        description=preset.summary,
        epilog=_PRESET_EPILOGS.get(preset.name),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument(
        "candidate_pos",
        nargs="?",
        metavar="candidate",
        help="Candidate reflect-cpp git ref or local path (shorthand for --candidate)",
    )
    p.add_argument(
        "--baseline",
        help="Baseline reflect-cpp git ref or local path (default: corpus.toml default_rev)",
    )
    p.add_argument(
        "--candidate",
        help="Candidate reflect-cpp git ref or local path (alternative to positional candidate)",
    )
    p.add_argument(
        "--extra-target",
        action="append",
        default=[],
        help="Append an extra corpus target on top of this preset (repeatable)",
    )
    p.add_argument(
        "--all-platforms", action="store_true", help="Include targets not marked for this OS"
    )
    p.add_argument("--compiler", help="Override C++ compiler (e.g. clang++, g++, cl)")
    p.add_argument("--generator", help="Override CMake generator")
    p.add_argument(
        "--build-type",
        default=None,
        choices=["Debug", "RelWithDebInfo", "Release"],
        help=f"Build type (default: {preset.default_build_type})",
    )
    p.add_argument(
        "--jobs",
        type=int,
        default=None,
        help="Override adaptive per-target recommended_jobs",
    )
    cache_grp = p.add_mutually_exclusive_group()
    cache_grp.add_argument(
        "--no-ccache", action="store_true", help="Disable ccache/sccache"
    )
    cache_grp.add_argument(
        "--ccache", action="store_true", help="Force-enable ccache/sccache"
    )
    clean_grp = p.add_mutually_exclusive_group()
    clean_grp.add_argument(
        "--clean", action="store_true", help="Clean build dirs before configuring"
    )
    clean_grp.add_argument(
        "--no-clean", action="store_true", help="Keep existing build dirs"
    )
    p.add_argument(
        "--no-vcpkg",
        action="store_true",
        help="Skip vcpkg for vcpkg_overlay targets",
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
        help="Related GitHub issue number/ref (e.g. 14) for report metadata and bgh/gh comment hint",
    )
    p.add_argument(
        "--dry-run",
        action="store_true",
        help="Print resolved preset plan (targets, variants, flags, output dir) and exit",
    )
    if preset.engine == "ab":
        p.add_argument(
            "--parallel-targets",
            action="store_true",
            help="Pack multiple targets concurrently via LPT RAM/CPU + lock scheduler (correctness/size sweeps; timings non-benchmark)",
        )
        p.add_argument(
            "--time-trace", action="store_true", help="Enable Clang -ftime-trace or MSVC /Bt+"
        )
        p.add_argument(
            "--skip-tests", action="store_true", help="Skip ctest execution (compile-only run)"
        )
    else:
        p.add_argument(
            "--variants",
            nargs="+",
            default=[],
            metavar="NAME=SPEC",
            help="Explicit 2+ variants to interleave (overrides --baseline/candidate)",
        )
        p.add_argument(
            "--variant",
            action="append",
            default=[],
            metavar="NAME=SPEC",
            help="Repeatable variant spec (alternative to --variants)",
        )
        p.add_argument(
            "--repeats",
            type=int,
            default=None,
            help=f"Number of strictly interleaved cycles (default: {preset.default_repeats})",
        )
        p.add_argument(
            "--warmup",
            type=int,
            default=0,
            help="Optional unrecorded warmup cycles before timed repeats (default: 0)",
        )
        p.add_argument(
            "--skip-build",
            action="store_true",
            help="Reuse existing built artifacts & compile_commands.json",
        )
        p.add_argument(
            "--bench-arg", action="append", default=[], help="Extra arg forwarded to runtime benchmark binary"
        )
    p.set_defaults(func=cmd_preset, preset_name=preset.name)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="refl-wb",
        description=_MAIN_HELP_DESC,
        epilog=_MAIN_HELP_EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("--work-dir", help="Override .work directory location")
    p.add_argument("--results-dir", help="Override gitignored results/ output root directory")
    sub = p.add_subparsers(dest="cmd", metavar="<command>")

    try:
        from workbench.json_impact import add_parser as add_json_impact_parser
    except ImportError:
        add_json_impact_parser = None
    if add_json_impact_parser is not None:
        add_json_impact_parser(sub, cmd_json_impact)

    for preset in PRESETS.values():
        _add_preset_subparser(sub, preset)

    p_doc = sub.add_parser("doctor", description="Check host CPUs, RAM, disk, compilers, and caches")
    p_doc.add_argument("--compiler", help="Override C++ compiler (e.g. clang++, g++, cl)")
    p_doc.add_argument("--generator", help="Override CMake generator")
    p_doc.set_defaults(func=cmd_doctor)

    p_list = sub.add_parser("list", description="List configured corpus targets and presets")
    p_list.set_defaults(func=cmd_list)

    p_fetch = sub.add_parser(
        "fetch", description="Clone/sync reflect-cpp mirror and selected target repos"
    )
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

    p_run = sub.add_parser(
        "run",
        description="Run single-variant build, test, and benchmark bring-up",
        epilog="Example:\n  refl-wb run --rev main --tier 0 --build-type Release --issue 14",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p_run.add_argument(
        "--rev",
        help="reflect-cpp git ref or local path (default: corpus.toml default_rev)",
    )
    _add_common_build_flags(p_run)
    p_run.set_defaults(func=cmd_run)

    p_ab = sub.add_parser(
        "ab",
        description="Run A/B build, test, and benchmark comparison",
        epilog=(
            "Examples:\n"
            "  refl-wb ab --baseline main --candidate my-branch --target synthetic --target slang-server --no-ccache\n"
            "  refl-wb ab --baseline main --candidate my-branch --max-tier 2 --parallel-targets --issue 14"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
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
        description="Run strictly interleaved N>=3 runtime benchmarks and/or surgical single-TU compiles",
        epilog=(
            "Examples:\n"
            "  refl-wb interleaved --variants A=main B=my-branch --target synthetic --mode both \\\n"
            "    --tu synthetic:compile_stress_large.cpp --control-tu synthetic:control_noop.cpp --repeats 3 --no-ccache"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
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
        help="Related GitHub issue number/ref (e.g. 14) for report metadata and bgh/gh comment hint",
    )
    p_int.set_defaults(func=cmd_interleaved)

    p_queue = sub.add_parser(
        "queue",
        description=_QUEUE_HELP_DESC,
        epilog=_QUEUE_HELP_EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p_queue.set_defaults(func=cmd_queue, queue_parser=p_queue, queue_action=None)
    q_sub = p_queue.add_subparsers(dest="queue_action", metavar="<action>")

    def _add_manifest_arg(sp: argparse.ArgumentParser) -> None:
        sp.add_argument(
            "--manifest",
            default=None,
            help=f"Path to queue manifest JSON (default: {DEFAULT_MANIFEST_REL.as_posix()})",
        )

    def _add_git_args(sp: argparse.ArgumentParser) -> None:
        git_grp = sp.add_mutually_exclusive_group()
        git_grp.add_argument(
            "--git-dir",
            help=f"Git repo path to verify commits & parent order (default: {DEFAULT_MIRROR_REL.as_posix()} if present)",
        )
        git_grp.add_argument(
            "--no-git",
            action="store_true",
            help="Skip git branch cross-check even if the local mirror exists",
        )

    pq_val = q_sub.add_parser(
        "validate",
        description="Validate manifest schema invariants, local descriptions, and git mirror commits",
    )
    _add_manifest_arg(pq_val)
    _add_git_args(pq_val)
    pq_val.add_argument(
        "--audit",
        "--strict-pr",
        dest="audit",
        action="store_true",
        help=(
            "Run static PR diff, prod-only test gate, NOMINMAX/placement-new/CUDA/CMake checks, "
            "description-vs-diff truth checks, LOC drift, and git merge-tree conflict checks"
        ),
    )
    pq_val.add_argument(
        "--pr",
        type=int,
        action="append",
        default=[],
        help="Limit --audit / --check-snippets to specific fork PR number(s) (repeatable)",
    )
    pq_val.add_argument(
        "--no-merge-check",
        action="store_true",
        help="Skip `git merge-tree` conflict check during --audit",
    )
    pq_val.add_argument(
        "--check-snippets",
        action="store_true",
        help="Syntax-check compilable fenced C++ code snippets in queue/descriptions/pr-*.md",
    )
    pq_val.add_argument(
        "--compiler",
        help="Override C++ compiler for --check-snippets",
    )
    pq_val.add_argument(
        "--strict-warnings",
        action="store_true",
        help="Treat --audit warnings as errors (non-zero exit code)",
    )
    pq_val.add_argument(
        "--json",
        dest="json_out",
        action="store_true",
        help="Emit machine-readable JSON audit findings",
    )
    pq_val.set_defaults(func=cmd_queue)

    pq_mm = q_sub.add_parser(
        "mark-merged",
        description="Move a queued item to 'merged', unblock dependent children, and drop its follow-ups",
    )
    pq_mm.add_argument(
        "selector",
        help="Commit SHA prefix (e.g. d1f84224) or upstream PR number (e.g. 804 or #804)",
    )
    pq_mm.add_argument(
        "--upstream-pr",
        type=int,
        default=None,
        help="Upstream PR number (required if not already set on the item)",
    )
    pq_mm.add_argument(
        "--merged-at",
        default=None,
        help="Merge date in YYYY-MM-DD format (default: today UTC)",
    )
    pq_mm.add_argument(
        "--note",
        default=None,
        help="Optional note to attach to the merged entry",
    )
    _add_manifest_arg(pq_mm)
    pq_mm.set_defaults(func=cmd_queue)

    pq_render = q_sub.add_parser(
        "render",
        description="Deterministically render 'body', 'descriptions', 'agents', or 'merged' Markdown",
        epilog="Examples:\n  refl-wb queue render body\n  refl-wb queue render descriptions -o /tmp/desc.md\n  refl-wb queue render",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    pq_render.add_argument(
        "target_pos",
        nargs="?",
        choices=["body", "descriptions", "agents", "merged", "fork-pr"],
        default=None,
        metavar="target",
        help="Target to render: body | descriptions | agents | merged | fork-pr (default: agents)",
    )
    _add_manifest_arg(pq_render)
    pq_render.add_argument(
        "--target",
        choices=["body", "descriptions", "agents", "merged", "fork-pr"],
        default=None,
        help="Alias for positional target (default: agents)",
    )
    pq_render.add_argument(
        "--pr",
        type=int,
        default=None,
        help="Fork PR number when rendering target 'fork-pr'",
    )
    pq_render.add_argument(
        "-o",
        "--output",
        help="Write rendered Markdown to PATH instead of stdout",
    )
    pq_render.set_defaults(func=cmd_queue)

    pq_check = q_sub.add_parser(
        "check",
        description="Validate manifest and check parity with the live GitHub PR body & comment(s)",
    )
    _add_manifest_arg(pq_check)
    _add_git_args(pq_check)
    pq_check.add_argument(
        "--target",
        choices=["all", "body", "descriptions", "agents", "merged", "fork-prs", "all-with-prs"],
        default="all",
        help="Which PR target(s) to check (default: all)",
    )
    pq_check.add_argument(
        "--pr",
        type=int,
        action="append",
        default=[],
        help="Limit fork-prs check to specific fork PR number(s) (repeatable)",
    )
    pq_check.set_defaults(func=cmd_queue)

    pq_sync = q_sub.add_parser(
        "sync",
        description="Validate manifest and update (or create) the live GitHub PR body & comment(s) in place",
    )
    _add_manifest_arg(pq_sync)
    _add_git_args(pq_sync)
    pq_sync.add_argument(
        "--target",
        choices=["all", "body", "descriptions", "agents", "merged", "fork-prs", "all-with-prs"],
        default="all",
        help="Which PR target(s) to sync (default: all)",
    )
    pq_sync.add_argument(
        "--pr",
        type=int,
        action="append",
        default=[],
        help="Limit fork-prs sync to specific fork PR number(s) (repeatable)",
    )
    pq_sync.add_argument(
        "--dry-run",
        action="store_true",
        help="Show planned GitHub update/diff without mutating GitHub",
    )
    pq_sync.set_defaults(func=cmd_queue)

    pq_status = q_sub.add_parser(
        "status",
        description="Cross-check live GitHub status of queued fork PRs and upstream PRs via batched bgh get",
    )
    _add_manifest_arg(pq_status)
    pq_status.add_argument(
        "--pr",
        type=int,
        action="append",
        default=[],
        help="Limit status check to specific fork PR number(s) (repeatable)",
    )
    pq_status.add_argument(
        "--problems-only",
        action="store_true",
        help="Show only items with merged-upstream actions, CI failures, conflicts, threads, or base drift",
    )
    pq_status.add_argument(
        "--cache",
        default="60s",
        help="bgh read cache TTL (e.g. 60s, 5m, or off/0 for live; default: 60s)",
    )
    pq_status.add_argument(
        "--json",
        dest="json_out",
        action="store_true",
        help="Emit machine-readable JSON instead of a table",
    )
    pq_status.set_defaults(func=cmd_queue)

    p_tb = sub.add_parser(
        "tracked-bench",
        description=(
            "Run automated cold clean A/B + optional interleaved surgical-TU/runtime benchmarks "
            "with full provenance, per-consumer GitHub receipt issues, and queue/PR SSOT sync."
        ),
        epilog=(
            "Examples:\n"
            "  refl-wb tracked-bench origin/upstream-queue --dry-run\n"
            "  refl-wb tracked-bench origin/upstream-queue --targets synthetic,reflect-cpp-self,sqlgen,fanuc-libs,slang-server \\\n"
            "    --interleaved-runs 3 --publish --summary-issue 34 --update-queue --sync-queue\n"
            "  refl-wb tracked-bench --from-results results/tracked-bench-... --publish --summary-issue 34 --update-queue --dry-run"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p_tb.add_argument(
        "candidate_pos",
        nargs="?",
        metavar="candidate",
        help=f"Candidate reflect-cpp git ref or local path (default: {DEFAULT_CANDIDATE_REF})",
    )
    p_tb.add_argument(
        "--candidate",
        help="Candidate reflect-cpp git ref or local path (alias for positional candidate)",
    )
    p_tb.add_argument(
        "--base",
        "--baseline",
        dest="base",
        help="Baseline reflect-cpp git ref or local path (default: corpus.toml default_rev)",
    )
    p_tb.add_argument(
        "--targets",
        action="append",
        default=[],
        help="Comma-separated or repeatable target names (default: all Tier 0-2 targets for host platform)",
    )
    p_tb.add_argument(
        "--target",
        action="append",
        default=[],
        help="Alias for --targets (repeatable)",
    )
    p_tb.add_argument("--compiler", help="Override C++ compiler (e.g. clang++, g++, cl)")
    p_tb.add_argument("--generator", help="Override CMake generator")
    p_tb.add_argument(
        "--build-type",
        default="Release",
        choices=["Debug", "RelWithDebInfo", "Release"],
        help="CMake build type (default: Release)",
    )
    p_tb.add_argument(
        "--jobs",
        type=int,
        default=None,
        help="Parallel build/test jobs (default: RAM-aware adaptive; heavy targets capped at 3 on <=16 GiB RAM)",
    )
    p_tb.add_argument(
        "--interleaved-runs",
        type=int,
        default=3,
        help="Interleaved surgical-TU / runtime repeat count per target (default: 3; 0 to skip)",
    )
    p_tb.add_argument(
        "--no-vcpkg",
        action="store_true",
        help="Skip vcpkg for vcpkg_overlay targets (auto-enabled on macOS when vcpkg is absent)",
    )
    tb_cache = p_tb.add_mutually_exclusive_group()
    tb_cache.add_argument(
        "--no-ccache",
        action="store_true",
        default=True,
        help="Disable ccache/sccache for cold clean builds (default)",
    )
    tb_cache.add_argument(
        "--ccache",
        action="store_true",
        help="Allow ccache/sccache during builds",
    )
    tb_clean = p_tb.add_mutually_exclusive_group()
    tb_clean.add_argument(
        "--clean-between-targets",
        action="store_true",
        default=True,
        help="Delete .work/builds/<target> after recording metrics to preserve disk space (default)",
    )
    tb_clean.add_argument(
        "--no-clean-between-targets",
        action="store_true",
        help="Keep .work/builds/<target> directories on disk after each target finishes",
    )
    tb_compat = p_tb.add_mutually_exclusive_group()
    tb_compat.add_argument(
        "--skip-incompatible",
        action="store_true",
        default=True,
        help="Gracefully skip known host-incompatible targets with explicit reason (default)",
    )
    tb_compat.add_argument(
        "--no-skip-incompatible",
        action="store_true",
        help="Attempt to build even targets known to be incompatible on this host",
    )
    p_tb.add_argument(
        "--cmake-arg",
        action="append",
        default=[],
        help="Extra -D... arg forwarded to CMake (repeatable)",
    )
    p_tb.add_argument("--refresh", action="store_true", help="Fetch latest commits into reflect-cpp mirror")
    p_tb.add_argument("--skip-tests", action="store_true", help="Skip ctest execution")
    p_tb.add_argument(
        "--keep-going",
        action="store_true",
        help="Continue remaining targets if a target fails or regresses",
    )
    p_tb.add_argument(
        "--reuse-baseline",
        action="store_true",
        help="Reuse strictly matching single-side baseline A measurements from local results/tracked-bench-*/tracked-bench.json (checks both baseline & candidate sides)",
    )
    p_tb.add_argument(
        "--baseline-receipt",
        action="append",
        default=[],
        metavar="PATH",
        help="Explicit tracked-bench.json file or run directory to search for baseline reuse (repeatable; implies --reuse-baseline)",
    )
    p_tb.add_argument(
        "--reuse-baseline-from-github",
        action="store_true",
        help="Search consumer GitHub tracking issues in --issue-repo for embedded receipt snapshots if no local baseline matches (implies --reuse-baseline)",
    )
    p_tb.add_argument("--output-dir", help="Override tracked-bench output directory inside results/")
    p_tb.add_argument(
        "--from-results",
        metavar="PATH",
        help="Replay publishing and/or queue updates from an existing tracked-bench directory or tracked-bench.json",
    )
    p_tb.add_argument(
        "--publish",
        action="store_true",
        help="Publish per-consumer receipt issues/comments (and optional rollup comment) via bgh (or gh fallback)",
    )
    p_tb.add_argument(
        "--issue-repo",
        default=DEFAULT_ISSUE_REPO,
        help=f"GitHub repository for tracking issues (default: {DEFAULT_ISSUE_REPO})",
    )
    p_tb.add_argument(
        "--summary-issue",
        type=int,
        default=None,
        help="Optional parent summary issue number (e.g. 34) for posting a cross-consumer rollup comment",
    )
    p_tb.add_argument(
        "--update-queue",
        action="store_true",
        help="Update queue/upstream-queue.json verification and queue/pr-header.md platform section",
    )
    p_tb.add_argument(
        "--sync-queue",
        action="store_true",
        help="Validate and sync updated queue files to the live GitHub PR (implies --update-queue)",
    )
    p_tb.add_argument(
        "--manifest",
        default=None,
        help=f"Path to queue manifest JSON (default: {DEFAULT_MANIFEST_REL.as_posix()})",
    )
    tb_git = p_tb.add_mutually_exclusive_group()
    tb_git.add_argument(
        "--git-dir",
        help=f"Git repo path for queue manifest cross-check (default: {DEFAULT_MIRROR_REL.as_posix()} if present)",
    )
    tb_git.add_argument(
        "--no-git",
        action="store_true",
        help="Skip git mirror cross-check during queue validation",
    )
    p_tb.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview planned builds, GitHub publishing actions, or queue updates without mutating external state",
    )
    p_tb.set_defaults(func=cmd_tracked_bench)

    p_qual = sub.add_parser(
        "qualify",
        description=(
            "Cross-platform (Linux / macOS / Windows) PR & release qualification runner.\n"
            "Auto-detects host OS, installed compilers (Clang/GCC/old-Clang/MSVC/AppleClang/nvcc),\n"
            "installed format libraries, and platform-supported OSS consumers, emitting a portable\n"
            "qualify.json + qualify.md receipt (combinable across machines with --merge)."
        ),
        epilog=(
            "Examples:\n"
            "  refl-wb qualify origin/queue/my-pr --vs origin/main --pr 408 --dry-run\n"
            "  refl-wb qualify origin/queue/my-pr --vs origin/main --profile fast --jobs 1 --nice 10\n"
            "  refl-wb qualify origin/upstream-queue --profile standard\n"
            "  refl-wb qualify --merge results/qualify-linux/ results/qualify-macos/ results/qualify-win/"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p_qual.add_argument(
        "candidate",
        nargs="?",
        help=f"Candidate reflect-cpp git ref, PR, URL, or local path (default: {DEFAULT_CANDIDATE_REF})",
    )
    p_qual.add_argument(
        "--vs",
        "--baseline",
        dest="vs",
        help="Baseline git ref/path for diff audit, touched-header discovery, and per-PR .o/symbol perf check",
    )
    p_qual.add_argument(
        "--profile",
        choices=list(QUALIFY_PROFILE_STAGES.keys()),
        default="fast",
        help="Qualification depth: fast (default, ~1-3m), standard (~5-15m), full (all Tier 0-2 OS consumers)",
    )
    p_qual.add_argument(
        "--stages",
        action="append",
        default=[],
        help=f"Explicit comma-separated stages to run (choices: {', '.join(QUALIFY_ALL_STAGES)})",
    )
    p_qual.add_argument(
        "--compilers",
        action="append",
        default=[],
        help="Override auto-detected compilers (comma-separated or repeatable, e.g. clang++,g++-13)",
    )
    p_qual.add_argument(
        "--no-legacy-compilers",
        action="store_true",
        help="Skip older support-floor compilers (e.g. clang++-15 / clang++-14) during hostile-headers",
    )
    p_qual.add_argument(
        "--formats",
        action="append",
        default=[],
        help="Optional format suites to enable when installed (default: auto; e.g. json,yaml,xml,bson,capnproto)",
    )
    p_qual.add_argument(
        "--prefix-path",
        action="append",
        default=[],
        help="Extra CMake prefix path(s) to probe for GTest and optional format libraries (repeatable)",
    )
    p_qual.add_argument(
        "--consumer",
        action="append",
        default=[],
        help="Explicit corpus consumer target(s) to run in the consumers stage (repeatable/comma-separated)",
    )
    san_grp = p_qual.add_mutually_exclusive_group()
    san_grp.add_argument(
        "--sanitizers",
        action="store_true",
        help="Force-enable ASan+UBSan for queue-tests (default ON for standard/full on POSIX)",
    )
    san_grp.add_argument(
        "--no-sanitizers",
        action="store_true",
        help="Disable ASan+UBSan for queue-tests",
    )
    p_qual.add_argument("--jobs", type=int, default=None, help="Override parallel build/test jobs")
    p_qual.add_argument("--nice", type=int, default=None, help="Run build/compile subprocesses under `nice -n N` (POSIX)")
    p_qual.add_argument(
        "--pr",
        type=int,
        default=None,
        help="Fork PR number (loads queue/descriptions/pr-<N>.md for static description + snippet checks)",
    )
    p_qual.add_argument(
        "--description",
        help="Explicit path to PR description Markdown file for static description + snippet checks",
    )
    p_qual.add_argument(
        "--no-check-snippets",
        action="store_true",
        help="Skip compiling fenced C++ code snippets from PR description during static-audit",
    )
    p_qual.add_argument(
        "--max-obj-growth-pct",
        type=float,
        default=15.0,
        help="Fail perf-check if a single compiler's .o grows by more than this %% (and >4 KB; default: 15.0)",
    )
    p_qual.add_argument("--refresh", action="store_true", help="Fetch latest commits into reflect-cpp mirror")
    p_qual.add_argument("--dry-run", action="store_true", help="Print resolved OS/compiler/format/stage plan and exit")
    p_qual.add_argument("--output-dir", help="Override qualification receipt directory inside results/")
    p_qual.add_argument(
        "--merge",
        nargs="+",
        metavar="RECEIPT",
        help="Merge multiple cross-machine qualify.json files or run directories into a single OS matrix",
    )
    p_qual.add_argument(
        "-o",
        "--output",
        help="Write merged Markdown matrix (with --merge) to PATH instead of stdout",
    )
    p_qual.set_defaults(func=cmd_qualify)

    p_bs = sub.add_parser(
        "bssan",
        description=(
            "BSSan — C++ HeaderBS & compile-time pitfall sanitizer "
            "(Pass 1 include weight/banned headers/flag-matrix, Pass 2 hygiene/guards/clang-tidy/pitfalls, "
            "Pass 3 deterministic AST/template/Peak-RSS/quadratic-symbol & -ftime-trace profile).\n\n"
            "Subcommands:\n"
            "  refl-wb bssan build <dir|.ninja_log>   Whole-build .ninja_log TU breakdown & Gantt SVG (+ --vs, --svg)\n"
            "  refl-wb bssan trace <tu|json|->        Deep -ftime-trace & TU profiler (+ --vs, --ladder, --svg)\n"
            "  refl-wb bssan matrix                   Multi-ref x multi-compiler x multi-TU matrix (+ preflight, --merge)\n"
            "  refl-wb bssan diff a.json b.json ...   Multi-snapshot Pass 1/2/3 diff (+ --fail-on-regressions, --svg)\n"
            "  refl-wb bssan what-if-drop <ref> <hdr> In-memory #include removal simulator\n"
            "  refl-wb bssan guide                    Concise command map & verification rules"
        ),
        epilog=(
            "Examples:\n"
            "  refl-wb bssan\n"
            "  refl-wb bssan /path/to/reflect-cpp\n"
            "  refl-wb bssan origin/upstream-queue --vs upstream/main\n"
            "  refl-wb bssan origin/upstream-queue --flag-matrix default,-mavx2 --passes includes,hygiene --no-tidy\n"
            "  refl-wb bssan build .work/builds/stack-clang --vs .work/builds/stack-gcc --svg build-gantt.svg\n"
            "  refl-wb bssan trace benchmarks/src/compile_stress_wide.cpp --target origin/upstream-queue --vs origin/main --svg trace.svg\n"
            "  refl-wb bssan matrix --refs main=origin/main,uq=origin/upstream-queue --suite minimal,medium,wide64 --svg matrix.svg\n"
            "  refl-wb bssan diff base.json cand.json --svg diff.svg --theme both\n"
            "  refl-wb bssan what-if-drop origin/upstream-queue rfl/json.hpp --drop rfl/json/write.hpp\n"
            "  refl-wb bssan --quick"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p_bs.add_argument(
        "candidate",
        nargs="?",
        help=f"Candidate reflect-cpp ref, PR, URL, or local C++ path (default: {DEFAULT_CANDIDATE_REF})",
    )
    p_bs.add_argument(
        "--vs",
        "--baseline",
        dest="vs",
        help="Optional baseline reflect-cpp ref/path for one-command deterministic A/B diff",
    )
    p_bs.add_argument(
        "--refresh",
        action="store_true",
        help="Fetch latest remote refs before resolving git variants",
    )
    p_bs.add_argument(
        "--no-save",
        action="store_true",
        help="Do not write results/bssan-<timestamp>/report.json",
    )
    if _HAS_PY_BSSAN and add_bssan_flags is not None:
        add_bssan_flags(p_bs, include_target_pos=False)
    else:
        p_bs.add_argument(
            "bssan_args",
            nargs=argparse.REMAINDER,
            help="Arguments forwarded to standalone `bssan` binary",
        )
    p_bs.set_defaults(func=cmd_bssan)

    return p


def _configure_stdio() -> None:
    """Ensure stdout/stderr handle UTF-8 report symbols (e.g. Δ, —, ±) on Windows consoles/pipes."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if not callable(reconfigure):
            continue
        enc = (getattr(stream, "encoding", "") or "").lower()
        if enc in ("utf-8", "utf8"):
            continue
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            try:
                reconfigure(errors="replace")
            except Exception:
                pass


def _try_dispatch_bssan_subcommand(raw_argv: list[str]) -> int | None:
    """Route `refl-wb [--work-dir ...] bssan <build|trace|matrix|diff|what-if-drop|guide> ...`."""
    idx = 0
    work_dir_override: str | None = None
    n = len(raw_argv)
    while idx < n:
        tok = raw_argv[idx]
        if tok == "--work-dir" and idx + 1 < n:
            work_dir_override = raw_argv[idx + 1]
            idx += 2
        elif tok.startswith("--work-dir="):
            work_dir_override = tok.split("=", 1)[1]
            idx += 1
        elif tok == "--results-dir" and idx + 1 < n:
            idx += 2
        elif tok.startswith("--results-dir="):
            idx += 1
        else:
            break
    if idx < n and raw_argv[idx] == "bssan" and idx + 1 < n:
        subcmd = raw_argv[idx + 1]
        if not _HAS_PY_BSSAN:
            import shutil
            import subprocess

            bssan_bin = shutil.which("bssan")
            if bssan_bin:
                return subprocess.run([bssan_bin, *raw_argv[idx + 1 :]], check=False).returncode
            return None
        if subcmd in BSSAN_SUBCOMMANDS:
            wd = Path(work_dir_override).resolve() if work_dir_override else (ROOT / ".work")
            return dispatch_workbench_bssan_subcommand(
                subcmd,
                raw_argv[idx + 2 :],
                work_dir=wd,
                default_candidate_ref=DEFAULT_CANDIDATE_REF,
            )
    return None


def main(argv: list[str] | None = None) -> int:
    _configure_stdio()
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    sub_rc = _try_dispatch_bssan_subcommand(raw_argv)
    if sub_rc is not None:
        return int(sub_rc)
    parser = build_parser()
    args = parser.parse_args(raw_argv)
    if not getattr(args, "cmd", None):
        parser.print_help()
        return 0
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
