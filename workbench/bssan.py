#!/usr/bin/env python3
"""
Thin workbench adapter & backwards-compatibility shim for standalone `bssan`.

All core BSSan functionality lives in the spin-out-ready `bssan/` package
(`bssan/src/bssan/`). This module:
  1. Re-exports the public `bssan` API for backwards-compatible `workbench.bssan.*` imports.
  2. Supplies reflect-cpp-specific defaults (external format excludes, stress TUs,
     `.work/reflect-cpp/mirror.git`, `.work/repos/glaze/include`) for `refl-wb bssan`.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import Any

# Ensure standalone `bssan/src` is importable even before `pip install -e bssan`.
_BSSAN_SRC = Path(__file__).resolve().parent.parent / "bssan" / "src"
if _BSSAN_SRC.is_dir() and str(_BSSAN_SRC) not in sys.path:
    sys.path.insert(0, str(_BSSAN_SRC))

from bssan import (  # noqa: E402
    COMPILE_PRESETS,
    DEFAULT_BANNED_HEADERS,
    DEFAULT_TIDY_CHECKS,
    HEADER_EXTS,
    INTERVAL_STACK_EVENTS,
    POST_CPP20_STD_HEADERS,
    SCHEMA_VERSION,
    SIMD_INTRINSIC_HEADERS,
    STRICT_EXTRA_BANNED,
    SUITE_NAMES,
    SVG_THEMES,
    TRACKED_TRACE_PHASES,
    Colors,
    DepHashCache,
    add_bssan_flags as _core_add_bssan_flags,
    analyze_ninja_log,
    analyze_pass3_smells,
    analyze_trace_json,
    build_build_parser,
    build_common_flags,
    build_diff_parser,
    build_matrix_parser,
    build_trace_parser,
    collect_headers,
    compare_build_reports,
    compile_and_trace_tu,
    compute_diff,
    compute_multi_diff,
    configure_for_repo_dir as _core_configure_for_repo_dir,
    demangle_symbols,
    derive_labels,
    detect_include_dirs_for_repo,
    evaluate_budgets,
    export_git_ref_readonly,
    extract_banned_match,
    extract_include_guard,
    find_companion_tool,
    find_git_repo_from_cwd,
    find_time_tool,
    fmt_int,
    fmt_kb,
    fmt_mb,
    fmt_ms,
    format_build_report,
    format_matrix_report,
    format_multi_diff_report,
    format_trace_report,
    format_what_if_drop_report,
    generate_suite_tu,
    inspect_elf_sections,
    inspect_object_symbols,
    is_system_path,
    load_snapshot,
    make_default_namespace,
    parse_clang_print_stats,
    parse_compiler_specs,
    parse_flag_matrix,
    parse_ninja_log,
    parse_ref_specs,
    parse_suite_selection,
    parse_time_output,
    parse_time_trace,
    parse_tu_specs,
    print_report,
    rel_display,
    render_build_svg,
    render_diff_svg,
    render_header_graph_html,
    render_matrix_svg,
    render_template_grid_html,
    render_trace_svg,
    resolve_git_commit,
    resolve_header_root,
    resolve_preset_flags,
    resolve_ref_or_path_readonly,
    run_build_cli,
    run_diff_cli,
    run_graph_cli,
    run_matrix,
    run_matrix_cli,
    run_pass1,
    run_pass1_flag_matrix,
    run_pass1_header,
    run_pass2,
    run_pass2_header,
    run_pass3,
    run_pass3_tu,
    run_scan,
    run_timed_subprocess,
    run_trace_cli,
    run_what_if_drop,
    scan_headerbs_patterns,
    select_tidy_subset,
    shorten,
    strip_comments_preserve_lines,
    strip_matching_includes,
    strip_template_args,
    write_svg_outputs,
)
from bssan.cli import BSSAN_GUIDE_TEXT, BSSAN_SUBCOMMANDS, main, run_explore_cli, run_guide_cli  # noqa: E402
from bssan.core import run_elf_diff_cli, run_whatif_cli  # noqa: E402

# Reflect-cpp-specific optional external-dependency format subdirs/shims excluded by default
REFLECT_CPP_EXTERNAL_FORMATS: tuple[str, ...] = (
    "avro",
    "boost_serialization",
    "bson",
    "capnproto",
    "cbor",
    "cereal",
    "csv",
    "flexbuf",
    "msgpack",
    "parquet",
    "toml",
    "ubjson",
    "xml",
    "yaml",
    "yas",
)


def is_reflect_cpp_repo(repo_dir: Path) -> bool:
    return (repo_dir / "include" / "rfl.hpp").is_file()


def default_reflect_cpp_excludes(
    std: str | None, all_formats: bool = False
) -> list[str]:
    excludes = ["rfl/thirdparty/*"]
    if (std or "c++20").lower() not in ("c++26", "c++2c", "gnu++26", "gnu++2c"):
        excludes.append("rfl/internal/cpp26/*")
    if not all_formats:
        excludes.append("rfl/parsing/tabular/*")
        for fmt in REFLECT_CPP_EXTERNAL_FORMATS:
            excludes.append(f"rfl/{fmt}/*")
            excludes.append(f"rfl/{fmt}.hpp")
    return excludes


def add_bssan_flags(
    ap: argparse.ArgumentParser, include_target_pos: bool = True
) -> None:
    _core_add_bssan_flags(ap, include_target_pos=include_target_pos)
    ap.add_argument(
        "--all-formats",
        action="store_true",
        help="For reflect-cpp: include external-dependency format headers (avro/yaml/xml/...)",
    )


def configure_for_repo_dir(
    repo_dir: Path,
    args: argparse.Namespace,
    workbench_root: Path | None = None,
    all_formats: bool = False,
    quick: bool = False,
    thorough: bool = False,
) -> argparse.Namespace:
    """Configure header_root, -I, reflect-cpp excludes, and canonical stress TUs."""
    cfg = _core_configure_for_repo_dir(
        repo_dir, args, quick=quick, thorough=thorough
    )
    resolved = repo_dir.resolve()

    if is_reflect_cpp_repo(resolved):
        inc = resolved / "include"
        if str(inc) not in cfg.includes:
            cfg.includes = [str(inc), *cfg.includes]
        tp = inc / "rfl" / "thirdparty"
        if tp.is_dir() and str(tp) not in cfg.includes:
            cfg.includes = [*cfg.includes, str(tp)]
        if not cfg.headers:
            cfg.exclude = [
                *default_reflect_cpp_excludes(cfg.std, all_formats=all_formats),
                *cfg.exclude,
            ]
        if not cfg.tu and workbench_root is not None:
            src_dir = workbench_root / "benchmarks" / "src"
            cand_tus = ["compile_stress_small.cpp"]
            if not quick:
                cand_tus.append("compile_stress_wide.cpp")
            if thorough:
                cand_tus.append("compile_stress_large.cpp")
            cfg.tu = [
                str(src_dir / name)
                for name in cand_tus
                if (src_dir / name).is_file()
            ]
    return cfg


def _tu_needs_reflect_cpp(tu_path: Path, user_includes: list[Path]) -> bool:
    for inc in user_includes:
        if (inc / "rfl.hpp").is_file() or (inc / "rfl" / "json.hpp").is_file():
            return False
    try:
        head = tu_path.read_text(encoding="utf-8", errors="replace")[:4096]
    except OSError:
        return False
    return bool(
        re.search(r'#\s*include\s*[<"](?:rfl(?:/|\.hpp)|bench_common\.hpp)', head)
    )


def dispatch_workbench_bssan_subcommand(
    subcmd: str,
    argv: list[str],
    *,
    work_dir: Path,
    default_candidate_ref: str = "origin/upstream-queue",
) -> int:
    """Thin reflect-cpp workbench adapter for `refl-wb bssan <subcommand>`."""
    mirror_cand = work_dir / "reflect-cpp" / "mirror.git"
    default_repo = mirror_cand if mirror_cand.exists() else None
    glaze_cand = work_dir / "repos" / "glaze" / "include"
    default_glaze = glaze_cand if glaze_cand.is_dir() else None

    if subcmd == "build":
        return run_build_cli(argv, prog="refl-wb bssan build")
    if subcmd == "trace":
        return run_trace_cli(
            argv,
            prog="refl-wb bssan trace",
            default_repo=default_repo,
            default_target=default_candidate_ref if default_repo else None,
            auto_target_predicate=_tu_needs_reflect_cpp,
        )
    if subcmd == "matrix":
        return run_matrix_cli(
            argv,
            prog="refl-wb bssan matrix",
            default_repo=default_repo,
            default_glaze_include=default_glaze,
            default_suite_kind="rfl",
        )
    if subcmd == "diff":
        return run_diff_cli(argv, prog="refl-wb bssan diff")
    if subcmd == "elf-diff":
        return run_elf_diff_cli(argv, prog="refl-wb bssan elf-diff")
    if subcmd == "what-if-drop":
        return run_whatif_cli(
            argv,
            prog="refl-wb bssan what-if-drop",
            default_repo=default_repo,
        )
    if subcmd == "graph":
        return run_graph_cli(
            argv,
            prog="refl-wb bssan graph",
            default_repo=default_repo,
            default_excludes=default_reflect_cpp_excludes("c++20"),
            default_extra_include_subdirs=["include/rfl/thirdparty"],
        )
    if subcmd == "explore":
        return run_explore_cli(argv, prog="refl-wb bssan explore")
    if subcmd == "guide":
        return run_guide_cli()
    raise ValueError(f"Unknown bssan subcommand: {subcmd!r}")


__all__ = [
    "BSSAN_SUBCOMMANDS",
    "COMPILE_PRESETS",
    "DEFAULT_BANNED_HEADERS",
    "DEFAULT_TIDY_CHECKS",
    "HEADER_EXTS",
    "INTERVAL_STACK_EVENTS",
    "POST_CPP20_STD_HEADERS",
    "REFLECT_CPP_EXTERNAL_FORMATS",
    "SCHEMA_VERSION",
    "SIMD_INTRINSIC_HEADERS",
    "STRICT_EXTRA_BANNED",
    "SUITE_NAMES",
    "SVG_THEMES",
    "TRACKED_TRACE_PHASES",
    "Colors",
    "DepHashCache",
    "add_bssan_flags",
    "analyze_ninja_log",
    "analyze_pass3_smells",
    "analyze_trace_json",
    "build_build_parser",
    "build_common_flags",
    "build_diff_parser",
    "build_matrix_parser",
    "build_trace_parser",
    "collect_headers",
    "compare_build_reports",
    "compile_and_trace_tu",
    "compute_diff",
    "compute_multi_diff",
    "configure_for_repo_dir",
    "default_reflect_cpp_excludes",
    "demangle_symbols",
    "derive_labels",
    "detect_include_dirs_for_repo",
    "dispatch_workbench_bssan_subcommand",
    "evaluate_budgets",
    "export_git_ref_readonly",
    "extract_banned_match",
    "extract_include_guard",
    "find_companion_tool",
    "find_git_repo_from_cwd",
    "find_time_tool",
    "fmt_int",
    "fmt_kb",
    "fmt_mb",
    "fmt_ms",
    "format_build_report",
    "format_matrix_report",
    "format_multi_diff_report",
    "format_trace_report",
    "format_what_if_drop_report",
    "generate_suite_tu",
    "inspect_elf_sections",
    "inspect_object_symbols",
    "is_reflect_cpp_repo",
    "is_system_path",
    "load_snapshot",
    "main",
    "make_default_namespace",
    "parse_clang_print_stats",
    "parse_compiler_specs",
    "parse_flag_matrix",
    "parse_ninja_log",
    "parse_ref_specs",
    "parse_suite_selection",
    "parse_time_output",
    "parse_time_trace",
    "parse_tu_specs",
    "print_report",
    "rel_display",
    "render_build_svg",
    "render_diff_svg",
    "render_matrix_svg",
    "render_trace_svg",
    "resolve_git_commit",
    "resolve_header_root",
    "resolve_preset_flags",
    "resolve_ref_or_path_readonly",
    "run_build_cli",
    "run_diff_cli",
    "run_matrix",
    "run_matrix_cli",
    "run_pass1",
    "run_pass1_flag_matrix",
    "run_pass1_header",
    "run_pass2",
    "run_pass2_header",
    "run_pass3",
    "run_pass3_tu",
    "run_scan",
    "run_timed_subprocess",
    "run_trace_cli",
    "run_what_if_drop",
    "scan_headerbs_patterns",
    "select_tidy_subset",
    "shorten",
    "strip_comments_preserve_lines",
    "strip_matching_includes",
    "strip_template_args",
    "write_svg_outputs",
]

if __name__ == "__main__":
    raise SystemExit(main())
