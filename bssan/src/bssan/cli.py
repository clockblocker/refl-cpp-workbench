#!/usr/bin/env python3
"""
Standalone `bssan` CLI entry point (`bssan = "bssan.cli:main"`).

Subcommands:
  (default / scan)  3-pass HeaderBS & compile-time pitfall scan (includes, hygiene, stats)
  build             Whole-build .ninja_log TU breakdown & Gantt swimlane SVG (+ --vs, --svg)
  trace             Deep -ftime-trace & single-TU profiler (+ stdin '-', --vs, --ladder, --svg)
  matrix            Multi-variant x multi-compiler x multi-TU matrix (+ preflight, --merge/--only, --svg)
  diff              Multi-snapshot diff across 2..N saved JSONs (+ --fail-on-regressions, --svg)
  what-if-drop      In-memory #include removal simulator (exact before/after PP LOC & banned deltas)
  explore           Inspect grid or graph reports with JSONL actions, WebP screenshots and exports
  guide             Concise command map & qualitative compile-time verification rules
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from .build import run_build_cli
from .core import (
    add_bssan_flags,
    compute_diff,
    configure_for_repo_dir,
    evaluate_budgets,
    print_report,
    resolve_header_root,
    run_elf_diff_cli,
    run_scan,
    run_whatif_cli,
)
from .diff import run_diff_cli
from .graph_html import run_graph_cli
from .matrix import run_matrix_cli
from .trace import Colors, detect_include_dirs_for_repo, normalize_opt_argv, run_trace_cli

BSSAN_SUBCOMMANDS: tuple[str, ...] = (
    "build",
    "trace",
    "matrix",
    "diff",
    "elf-diff",
    "what-if-drop",
    "graph",
    "explore",
    "guide",
)

BSSAN_GUIDE_TEXT = """\
BSSan — C++ Compile-Time Audit Command Map

Commands:
  bssan build <dir|.ninja_log>          Zero-recompile whole-build .ninja_log TU breakdown,
                                        parallelism/idle-tail stats & Gantt swimlane SVG (--vs, --svg)
  bssan [scan] <dir> [-p build/]        3-pass scan: Pass 1 include weight + cut-edge dominators
                                        + --flag-matrix, Pass 2 hygiene/guards/HeaderBS (Pass 1/2
                                        dep-hash cached by default; --no-cache to bypass), Pass 3
                                        AST/ELF/Peak-RSS/Parse-Inst-BE & smells (--json - for stdout)
  bssan trace <tu|trace.json|->         Deep interval-stack SELF/inclusive template & LLVM backend
                                        OptFunction/RunPass profile + cross-stage family_attribution
                                        (--vs, --ladder, -p, --svg, --grid-html)
  bssan trace after.json --vs before.json --json -
                                        Read family_attribution (cross-stage) and family_diffs for costs,
                                        counts, per-event cost and units. A null value or delta means a
                                        stage or side did not record that family (not zero).
  bssan matrix --refs a=ref,b=ref       Single-threaded (-j1) wall/RSS/.o/AST comparison with
                                        -fsyntax-only preflight, per-row checkpointing, --merge/--only
                                        (pass --suite-header <hdr>, --tu <f> --suite none, or --suite-kind rfl)
  bssan diff a.json b.json [c.json...]  Multi-snapshot Pass 1/2/3 comparison + culprit scorecard,
                                        --fail-on-regressions / --max-regression-pct, and --svg
  bssan elf-diff before.o after.o       Compare two ELF .o files (Clang or GCC) for section, symbol,
                                        and duplicated template-family code-size bloat
  bssan what-if-drop <dir> <hdr> --drop Simulate removing #include lines in-memory (no disk edits;
                                        add --transitive/--shadow for transitive project/system drops)
  bssan graph --before-dir ... -o out.html Interactive header graph. Add --json-out graph.json for data.
                                        Agent API: await window.bssanGraph.step({scope:'all'})
  bssan explore out.html frames         Grid or graph JSONL actions, WebP screenshots and JSON exports
  bssan explore out.html --replay JSON  Replay a clicked selection once, saving WebP and JSON
                                        (--viewport, --save-state, --restore)
  bssan guide                           Print this quick-reference map

Qualitative Verification Rules:
  - Start with `bssan build <build_dir>` to spot long-pole TUs and idle tails before profiling a single TU.
  - Always separate Parse (Total Source), Inst (InstantiateClass+Function), and Backend (Opt/CodeGen)
    before optimizing; cutting headers does not fix backend-dominated codegen and vice versa.
  - MaxCFG counts Sema AST blocks. Check OptFunction and emitted symbols for actual backend impact.
  - Prefer deterministic counters (PP LOC, AST bytes, ClsTpl, .o/.text/.strtab) for A/B
    decisions; treat wall-clock timings as noisy unless measured single-threaded (-j1).
  - Use `what-if-drop` and Pass 1 cut-edge dominators before refactoring headers to confirm a
    single edge actually dominates transitive bloat rather than being re-included via a sibling.
  - Use `trace --ladder` to isolate sanitizer vs full DWARF (`-g` vs `-gline-tables-only`) cost.
  - Gate CI/PR diffs with `bssan diff base.json cand.json --fail-on-regressions`.
"""

_MAIN_DESC = """\
BSSan — C++ HeaderBS & Compile-Time Pitfall Sanitizer

Default mode (or `bssan scan`):
  Pass 1 (includes) : Include weight, cut-edge dominators, banned stdlib/SIMD & --flag-matrix (cached; --no-cache)
  Pass 2 (hygiene)  : Self-containment, guards, clang-tidy (-p CDB) & HeaderBS pitfall scanner (cached; --no-cache)
  Pass 3 (stats)    : AST/template stats, -ftime-trace, Peak RSS, ELF/mangled bloat & smells (never cached)

Subcommands:
  build <dir|.ninja_log>    Whole-build .ninja_log TU breakdown & Gantt swimlane SVG (+ --vs, --svg)
  trace <tu|json|->         Deep -ftime-trace & single-TU profiler (+ --vs, --ladder, --svg)
  matrix                    Multi-variant x multi-compiler x multi-TU matrix (+ preflight, --merge)
  diff a.json b.json [...]  Multi-snapshot Pass 1/2/3 diff (+ --fail-on-regressions, --svg)
  elf-diff a.o b.o          Compare two ELF .o files (Clang or GCC) for symbol & family bloat
  what-if-drop <dir> <hdr>  In-memory #include drop simulator (PP LOC & banned header impact)
  graph                     Interactive 60fps HTML5 <canvas> multi-hop header-poison graph explorer
  explore REPORT OUTPUT_DIR Inspect a template grid or header graph, capture WebP and save state
  guide                     Concise command map & qualitative verification rules"""

_MAIN_EPILOG = """\
Examples:
  bssan build build/ --vs build-before/ --svg build-gantt.svg --theme both
  bssan /path/to/cpp-repo -p build/ --flag-matrix default,-mavx2
  bssan --root /path/to/cpp-repo --passes includes,hygiene --no-tidy --no-cache --json -
  bssan trace path/to/tu.cpp -p build/ --ladder
  bssan trace - -I include < snippet.cpp
  bssan matrix --refs base=main,cand=HEAD --suite minimal,medium --suite-header mylib/api.hpp --json mat.json --svg matrix.svg
  bssan diff base.json cand.json --fail-on-regressions --svg diff.svg --theme both
  bssan elf-diff before.o after.o --top 15
  bssan what-if-drop /path/to/repo api/header.hpp --drop heavy.hpp

Run `bssan <subcommand> --help` for full options on any subcommand."""


def build_scan_parser(prog: str = "bssan") -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog=prog,
        description=_MAIN_DESC,
        epilog=_MAIN_EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    add_bssan_flags(ap, include_target_pos=True)
    return ap


def run_scan_cli(argv: list[str], *, prog: str = "bssan") -> int:
    ap = build_scan_parser(prog=prog)
    args = ap.parse_args(normalize_opt_argv(argv))
    args.no_missing_includes = not args.show_missing_includes

    if not shutil.which(args.clang):
        print(f"error: compiler '{args.clang}' not found on PATH", file=sys.stderr)
        return 2

    passes = {p.strip().lower() for p in args.passes.split(",") if p.strip()}
    unknown = passes - {"includes", "hygiene", "stats"}
    if unknown:
        print(f"error: unknown pass(es): {sorted(unknown)}", file=sys.stderr)
        return 2

    target_dir = Path(args.target).resolve() if args.target else None
    if target_dir is None and args.header_root is not None:
        raw_root = Path(args.header_root).resolve()
        if not raw_root.exists():
            print(f"error: header root does not exist: {raw_root}", file=sys.stderr)
            return 2
        args = configure_for_repo_dir(
            raw_root,
            args,
            quick=args.quick,
            thorough=args.thorough,
        )
    else:
        if (
            target_dir is None
            and not args.header_root
            and not args.headers
            and not args.tu
        ):
            target_dir = Path.cwd().resolve()

        if target_dir is not None:
            if not target_dir.exists():
                print(
                    f"error: target path does not exist: {target_dir}", file=sys.stderr
                )
                return 2
            args = configure_for_repo_dir(
                target_dir,
                args,
                quick=args.quick,
                thorough=args.thorough,
            )
        elif args.header_root is not None:
            args.header_root = resolve_header_root(args.header_root)
        else:
            # Scoped --headers / --tu scan without positional target or --header-root
            if not args.includes:
                args.includes = [
                    str(d) for d in detect_include_dirs_for_repo(Path.cwd().resolve())
                ]

    if args.quick:
        args.no_tidy = True
    elif args.thorough:
        args.tidy_limit = 0

    try:
        report = run_scan(args)
    except (ValueError, OSError) as ex:
        print(f"error: {ex}", file=sys.stderr)
        return 2

    diff = None
    if args.compare:
        base_data = json.loads(args.compare.read_text(encoding="utf-8"))
        diff = compute_diff(report, base_data)
        report["diff"] = diff

    violations = evaluate_budgets(report, diff, args)
    report["violations"] = violations

    if args.save_baseline:
        args.save_baseline.parent.mkdir(parents=True, exist_ok=True)
        args.save_baseline.write_text(
            json.dumps(report, indent=2) + "\n", encoding="utf-8"
        )

    json_to_stdout = args.json is not None and str(args.json) == "-"
    if json_to_stdout:
        sys.stdout.write(json.dumps(report, indent=2) + "\n")
    else:
        if args.json:
            args.json.parent.mkdir(parents=True, exist_ok=True)
            args.json.write_text(
                json.dumps(report, indent=2) + "\n", encoding="utf-8"
            )
        c = Colors(enabled=(not args.no_color and sys.stdout.isatty()))
        print_report(report, diff, violations, args, c)
    return 1 if violations else 0


def _find_chromium() -> str | None:
    """Prefer a configured executable, then system and locally installed browsers."""
    if os.environ.get("BSSAN_CHROME"):
        return os.environ["BSSAN_CHROME"]
    for name in ("chromium", "chromium-browser", "google-chrome", "google-chrome-stable",
                 "chrome", "chrome-headless-shell", "msedge"):
        found = shutil.which(name)
        if found:
            return found

    home = Path.home()
    cache = Path(os.environ.get("XDG_CACHE_HOME") or home / ".cache")
    candidates = []
    if sys.platform == "darwin":
        cache = home / "Library/Caches"
        for app in ("Google Chrome", "Chromium", "Microsoft Edge"):
            candidates.append(Path("/Applications") / f"{app}.app/Contents/MacOS" / app)
    elif sys.platform == "win32":
        cache = Path(os.environ.get("LOCALAPPDATA") or home / "AppData/Local")
        for key in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
            if os.environ.get(key):
                root = Path(os.environ[key])
                candidates.extend([root / "Google/Chrome/Application/chrome.exe",
                                   root / "Microsoft/Edge/Application/msedge.exe"])

    playwright = Path(os.environ.get("PLAYWRIGHT_BROWSERS_PATH") or cache / "ms-playwright")
    for pattern in ("chromium_headless_shell-*/chrome-*/chrome-headless-shell",
                    "chromium_headless_shell-*/chrome-*/chrome-headless-shell.exe",
                    "chromium_headless_shell-*/chrome-*/headless_shell",
                    "chromium_headless_shell-*/chrome-*/headless_shell.exe",
                    "chromium-*/chrome-*/chrome", "chromium-*/chrome-*/chrome.exe",
                    "chromium-*/chrome-*/*.app/Contents/MacOS/Google Chrome for Testing"):
        candidates.extend(sorted(playwright.glob(pattern), reverse=True))
    shells = home / ".t3/tools/chrome-headless-shell"
    candidates.extend(sorted(shells.glob("*/*/chrome-headless-shell"), reverse=True))
    return next((str(p) for p in candidates if p.is_absolute() and p.is_file() and os.access(p, os.X_OK)), None)


def run_explore_cli(argv: list[str], *, prog: str = "bssan explore") -> int:
    ap = argparse.ArgumentParser(
        prog=prog,
        description="Read JSON actions from stdin, one per line, and emit the resulting "
        "state and WebP path. Requires Node.js 18+ and Chromium (BSSAN_CHROME).",
        epilog='Send {} to capture the current view, or {"export":true} to also save JSON.',
    )
    ap.add_argument("report", type=Path, help="Trusted local grid or graph HTML report")
    ap.add_argument("output_dir", type=Path, nargs="?",
                    help="Parent directory for each run's files (optional for --replay)")
    ap.add_argument("--viewport", default="1280x900", help="Screenshot size, e.g. 728x762")
    start = ap.add_mutually_exclusive_group()
    start.add_argument("--restore", type=Path, help="Load and capture a saved state or export first")
    start.add_argument("--replay", metavar="JSON", help="Restore a clicked selection, save WebP and "
                       "JSON, then exit. Defaults to a fresh temporary directory.")
    ap.add_argument("--save-state", type=Path, help="Write the latest successful state to FILE")
    args = ap.parse_args(argv)
    if args.output_dir is None and args.replay is None:
        ap.error("output_dir is required unless using --replay")
    if not args.report.is_file():
        ap.error(f"report not found: {args.report}")
    node = shutil.which("node")
    if not node:
        ap.error("install Node.js 18+ to use explore")
    cmd = [node, str(Path(__file__).with_name("explore.mjs")), str(args.report),
           str(args.output_dir or tempfile.gettempdir()), "--viewport", args.viewport]
    if args.replay is not None:
        cmd.extend(["--replay", args.replay])
    if args.restore:
        cmd.extend(["--restore", str(args.restore)])
    if args.save_state:
        if args.save_state.resolve() == args.report.resolve():
            ap.error("--save-state cannot overwrite the HTML report")
        cmd.extend(["--save-state", str(args.save_state)])
    chrome = _find_chromium()
    if not chrome:
        ap.error("install Chromium or set BSSAN_CHROME to the browser executable")
    return subprocess.run(cmd, env={**os.environ, "BSSAN_CHROME": chrome}).returncode


def run_guide_cli() -> int:
    sys.stdout.write(BSSAN_GUIDE_TEXT)
    return 0


def main(argv: list[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    if raw_argv:
        head = raw_argv[0]
        if head == "scan":
            return run_scan_cli(raw_argv[1:], prog="bssan scan")
        if head == "build":
            return run_build_cli(raw_argv[1:], prog="bssan build")
        if head == "trace":
            return run_trace_cli(raw_argv[1:], prog="bssan trace")
        if head == "matrix":
            return run_matrix_cli(raw_argv[1:], prog="bssan matrix")
        if head == "diff":
            return run_diff_cli(raw_argv[1:], prog="bssan diff")
        if head == "elf-diff":
            return run_elf_diff_cli(raw_argv[1:], prog="bssan elf-diff")
        if head == "what-if-drop":
            return run_whatif_cli(raw_argv[1:], prog="bssan what-if-drop")
        if head == "graph":
            return run_graph_cli(raw_argv[1:], prog="bssan graph")
        if head == "explore":
            return run_explore_cli(raw_argv[1:])
        if head == "guide":
            return run_guide_cli()
    return run_scan_cli(raw_argv, prog="bssan")


if __name__ == "__main__":
    raise SystemExit(main())
