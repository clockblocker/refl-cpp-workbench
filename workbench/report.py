from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path
from typing import Any

from .build import RunResult

REPORT_SCHEMA_VERSION = 1
GITHUB_COMMENT_MAX_CHARS = 65536


def write_issue_comment(report_dir: Path, markdown: str) -> Path:
    """Write a GitHub-issue-ready Markdown comment (<= 65,536 chars) to issue-comment.md."""
    report_dir.mkdir(parents=True, exist_ok=True)
    issue_md = report_dir / "issue-comment.md"
    if len(markdown) <= GITHUB_COMMENT_MAX_CHARS:
        issue_md.write_text(markdown, encoding="utf-8")
        return issue_md

    footer = (
        "\n\n---\n"
        f"> _Truncated to fit GitHub's {GITHUB_COMMENT_MAX_CHARS:,}-character issue comment limit. "
        "See local `report.md`, `report.json`, and `logs/` in the gitignored `results/` directory for full output._\n"
    )
    budget = GITHUB_COMMENT_MAX_CHARS - len(footer)
    cut = markdown[:budget]
    last_nl = cut.rfind("\n")
    if last_nl > 0:
        cut = cut[:last_nl]
    issue_md.write_text(cut + footer, encoding="utf-8")
    return issue_md


def format_issue_post_hint(
    issue_md: Path, issue: str | None = None, *, cli: str | None = None
) -> str:
    """Return a ready-to-run `bgh` (or `gh`) `issue comment` command for attaching results."""
    from .gh_cli import preferred_gh_cli

    if cli is None:
        detected = preferred_gh_cli()
        tool = detected[0] if detected is not None else "bgh"
    else:
        tool = cli
    ref = issue.lstrip("#").strip() if issue else "<ISSUE_NUMBER>"
    path_str = str(issue_md)
    if " " in path_str:
        path_str = f'"{path_str}"'
    return f"{tool} issue comment {ref} --body-file {path_str}"


def _pct(a: float, b: float) -> str:
    if a == 0:
        return "n/a"
    diff = ((b - a) / a) * 100.0
    sign = "+" if diff >= 0 else ""
    return f"{sign}{diff:.1f}%"


def _fmt_mib_from_kb(kb: int) -> str:
    if kb <= 0:
        return "n/a"
    return f"{kb / 1024.0:.1f}"


def _fmt_bytes(n: int) -> str:
    if n <= 0:
        return "0"
    if n >= 1024 * 1024:
        return f"{n / (1024.0 * 1024.0):.2f} MiB"
    if n >= 1024:
        return f"{n / 1024.0:.1f} KiB"
    return f"{n} B"


def _status_badge(r: RunResult) -> str:
    if not r.configure_ok:
        return "CFG_FAIL"
    if not r.build_ok:
        return "BUILD_FAIL"
    if r.test_ok is False:
        return f"TEST_FAIL ({r.tests_passed}/{r.tests_total})"
    if r.test_ok is True:
        return f"PASS ({r.tests_passed}/{r.tests_total})"
    return "BUILT"


def _compute_per_test_diff(ra: RunResult, rb: RunResult) -> dict[str, list[str]]:
    a_pass = set(ra.passed_tests)
    a_fail = set(ra.failed_tests)
    b_pass = set(rb.passed_tests)
    b_fail = set(rb.failed_tests)
    newly_failing = sorted(b_fail - a_fail)
    newly_passing = sorted(a_fail & b_pass)
    vanished_passing = sorted(a_pass - b_pass - b_fail)
    added_passing = sorted(b_pass - a_pass - a_fail)
    return {
        "newly_failing": newly_failing,
        "newly_passing": newly_passing,
        "vanished_passing": vanished_passing,
        "added_passing": added_passing,
    }


def write_single_report(
    report_dir: Path,
    meta: dict[str, str],
    results: dict[str, RunResult],
) -> tuple[Path, Path, bool]:
    """Write report.json and report.md for a single-variant run; return (md, json, has_failure)."""
    report_dir.mkdir(parents=True, exist_ok=True)
    has_failure = False
    lines = [
        "# reflect-cpp Workbench Run Report",
        "",
        f"- **Platform**: `{meta.get('platform')}`",
        f"- **Compiler**: `{meta.get('compiler')}`",
        f"- **Build Type**: `{meta.get('build_type')}` | **ccache**: `{meta.get('ccache')}`",
        f"- **Variant**: `{meta.get('variant_spec')}` (`{meta.get('variant_rev')}`)",
        "",
    ]
    if meta.get("parallel_targets"):
        lines.extend([
            "> **Note:** Executed with `--parallel-targets` (LPT RAM/CPU scheduler). "
            "Test pass/fail, FNV-1a hashes, and `.o`/binary sizes are authoritative; "
            "wall-clock timings are **non-benchmark** due to concurrent load.",
            "",
        ])
    lines.extend([
        "## Summary",
        "",
        "| Target | Build Type | Status | Cfg (s) | Build (s) | Peak RSS (MiB) | Total `.o` | Max `.o` | Test (s) |",
        "| :--- | :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ])

    bench_rows: list[str] = []
    size_rows: list[str] = []
    tt_sections: list[str] = []
    failure_notes: list[str] = []

    for name, r in results.items():
        if not r.configure_ok or not r.build_ok or r.test_ok is False:
            has_failure = True
        lines.append(
            f"| `{name}` | `{r.effective_build_type}` | {_status_badge(r)} | "
            f"{r.configure_sec:.2f} | {r.build_sec:.2f} | {_fmt_mib_from_kb(r.build_peak_rss_kb)} | "
            f"{_fmt_bytes(r.object_total_bytes)} ({r.object_count}) | "
            f"{_fmt_bytes(r.object_max_bytes)} | {r.test_sec:.2f} |"
        )
        for k in sorted(r.bench_metrics):
            bench_rows.append(f"| `{name}.{k}` | {r.bench_metrics[k]:.3f} |")
        for k in sorted(r.binary_sizes):
            size_rows.append(f"| `{name}:{k}` | {r.binary_sizes[k]:,} |")
        if r.time_trace:
            totals = r.time_trace.get("totals_ms", {})
            tt_lines = [f"### `{name}` (`{r.time_trace.get('files_count', 0)}` traces)", ""]
            for k, v in totals.items():
                tt_lines.append(f"- **{k}**: `{v:.1f} ms`")
            top_tpl = r.time_trace.get("top_templates", [])[:5]
            if top_tpl:
                tt_lines.extend(["", "| Template | Kind | Count | Total (ms) |", "| :--- | :--- | ---: | ---: |"])
                for entry in top_tpl:
                    tt_lines.append(
                        f"| `{entry['name']}` | {entry['kind']} | {entry['count']} | {entry['total_ms']:.1f} |"
                    )
            tt_sections.extend(tt_lines + [""])
        if r.error_summary:
            failure_notes.append(f"### `{name}`\n\n```\n{r.error_summary}\n```\n")

    if bench_rows:
        lines.extend(["", "## Runtime Benchmarks", "", "| Metric | Value |", "| :--- | ---: |", *bench_rows])
    if size_rows:
        lines.extend(["", "## Artifact Sizes (bytes)", "", "| Artifact | Size |", "| :--- | ---: |", *size_rows])
    if tt_sections:
        lines.extend(["", "## Clang `-ftime-trace` Summary", "", *tt_sections])
    if failure_notes:
        lines.extend(["", "## Failure Diagnostics", "", *failure_notes])

    md_text = "\n".join(lines) + "\n"
    md_path = report_dir / "report.md"
    json_path = report_dir / "report.json"
    md_path.write_text(md_text, encoding="utf-8")
    write_issue_comment(report_dir, md_text)
    json_payload = {
        "schema_version": REPORT_SCHEMA_VERSION,
        "kind": "run",
        "issue": meta.get("issue"),
        "meta": meta,
        "has_failure": has_failure,
        "results": {k: asdict(v) for k, v in results.items()},
    }
    json_path.write_text(json.dumps(json_payload, indent=2) + "\n", encoding="utf-8")
    return md_path, json_path, has_failure


def write_ab_report(
    report_dir: Path,
    meta: dict[str, str],
    results_a: dict[str, RunResult],
    results_b: dict[str, RunResult],
) -> tuple[Path, Path, bool]:
    """Write report.json and report.md; return (md_path, json_path, has_regression)."""
    report_dir.mkdir(parents=True, exist_ok=True)
    has_regression = False

    targets = list(results_a.keys())
    lines = [
        "# reflect-cpp A/B Workbench Report",
        "",
        f"- **Platform**: `{meta.get('platform')}`",
        f"- **Compiler**: `{meta.get('compiler')}`",
        f"- **Build Type**: `{meta.get('build_type')}` | **ccache**: `{meta.get('ccache')}`",
        f"- **Baseline (A)**: `{meta.get('baseline_spec')}` (`{meta.get('baseline_rev')}`)",
        f"- **Candidate (B)**: `{meta.get('candidate_spec')}` (`{meta.get('candidate_rev')}`)",
        "",
    ]
    if meta.get("parallel_targets"):
        lines.extend([
            "> **Note:** Executed with `--parallel-targets` (LPT RAM/CPU scheduler). "
            "Test pass/fail, FNV-1a hashes, and `.o`/binary sizes are authoritative; "
            "wall-clock timings are **non-benchmark** due to concurrent load.",
            "",
        ])
    lines.extend([
        "## Summary",
        "",
        "| Target | Build Type | A Status | B Status | Build A (s) | Build B (s) | Build Δ | Peak RSS A (MiB) | Peak RSS B (MiB) | RSS Δ | Test A (s) | Test B (s) |",
        "| :--- | :--- | :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ])

    golden_diffs: list[str] = []
    bench_rows: list[str] = []
    obj_rows: list[str] = []
    size_rows: list[str] = []
    test_diff_lines: list[str] = []
    tt_rows: list[str] = []
    tt_top_notes: list[str] = []
    failure_notes: list[str] = []
    per_test_diffs: dict[str, dict[str, list[str]]] = {}

    for name in targets:
        ra = results_a[name]
        rb = results_b[name]

        # Regression check: A passed something that B broke
        if ra.configure_ok and not rb.configure_ok:
            has_regression = True
        if ra.build_ok and not rb.build_ok:
            has_regression = True
        if ra.test_ok is True and rb.test_ok is False:
            has_regression = True

        # Per-test JUnit diffing
        tdiff = _compute_per_test_diff(ra, rb)
        per_test_diffs[name] = tdiff
        if tdiff["newly_failing"]:
            has_regression = True
            test_diff_lines.append(
                f"- **`{name}` NEWLY FAILING ({len(tdiff['newly_failing'])})**: "
                + ", ".join(f"`{t}`" for t in tdiff["newly_failing"][:20])
            )
        if tdiff["vanished_passing"]:
            has_regression = True
            test_diff_lines.append(
                f"- **`{name}` VANISHED PASSING ({len(tdiff['vanished_passing'])})**: "
                + ", ".join(f"`{t}`" for t in tdiff["vanished_passing"][:20])
            )
        if ra.test_ok is not None and rb.test_ok is not None and rb.tests_total < ra.tests_total:
            has_regression = True
            test_diff_lines.append(
                f"- **`{name}` TEST COUNT DROP**: A={ra.tests_total} -> B={rb.tests_total}"
            )
        if tdiff["newly_passing"]:
            test_diff_lines.append(
                f"- **`{name}` newly passing ({len(tdiff['newly_passing'])})**: "
                + ", ".join(f"`{t}`" for t in tdiff["newly_passing"][:20])
            )
        if tdiff["added_passing"]:
            test_diff_lines.append(
                f"- **`{name}` new tests passing ({len(tdiff['added_passing'])})**: "
                + ", ".join(f"`{t}`" for t in tdiff["added_passing"][:10])
            )

        rss_delta = _pct(float(ra.build_peak_rss_kb), float(rb.build_peak_rss_kb))
        lines.append(
            f"| `{name}` | `{ra.effective_build_type or meta.get('build_type')}` | "
            f"{_status_badge(ra)} | {_status_badge(rb)} | "
            f"{ra.build_sec:.2f} | {rb.build_sec:.2f} | {_pct(ra.build_sec, rb.build_sec)} | "
            f"{_fmt_mib_from_kb(ra.build_peak_rss_kb)} | {_fmt_mib_from_kb(rb.build_peak_rss_kb)} | {rss_delta} | "
            f"{ra.test_sec:.2f} | {rb.test_sec:.2f} |"
        )

        # Object (.o) sizes
        if ra.object_count > 0 or rb.object_count > 0:
            obj_rows.append(
                f"| `{name}` | {ra.object_count} / {rb.object_count} | "
                f"{_fmt_bytes(ra.object_total_bytes)} | {_fmt_bytes(rb.object_total_bytes)} | "
                f"{_pct(float(ra.object_total_bytes), float(rb.object_total_bytes))} | "
                f"{_fmt_bytes(ra.object_max_bytes)} | {_fmt_bytes(rb.object_max_bytes)} | "
                f"{_pct(float(ra.object_max_bytes), float(rb.object_max_bytes))} |"
            )

        # Golden hash equivalence check
        for k in sorted(set(ra.golden_hashes) | set(rb.golden_hashes)):
            va = ra.golden_hashes.get(k)
            vb = rb.golden_hashes.get(k)
            if va != vb:
                has_regression = True
                golden_diffs.append(f"- `{name}.{k}`: A=`{va}` vs B=`{vb}`")

        # Benchmark metrics
        for k in sorted(set(ra.bench_metrics) & set(rb.bench_metrics)):
            va = ra.bench_metrics[k]
            vb = rb.bench_metrics[k]
            bench_rows.append(f"| `{name}.{k}` | {va:.3f} | {vb:.3f} | {_pct(va, vb)} |")

        # Binary sizes
        for k in sorted(set(ra.binary_sizes) & set(rb.binary_sizes)):
            sa = ra.binary_sizes[k]
            sb = rb.binary_sizes[k]
            size_rows.append(
                f"| `{name}:{k}` | {sa:,} | {sb:,} | {_pct(float(sa), float(sb))} |"
            )

        # Clang -ftime-trace summary
        tta: dict[str, Any] = ra.time_trace or {}
        ttb: dict[str, Any] = rb.time_trace or {}
        if tta or ttb:
            ta_tot = tta.get("totals_ms", {})
            tb_tot = ttb.get("totals_ms", {})
            for metric in sorted(set(ta_tot) | set(tb_tot)):
                va = float(ta_tot.get(metric, 0.0))
                vb = float(tb_tot.get(metric, 0.0))
                tt_rows.append(
                    f"| `{name}` | `{metric}` | {va:.1f} | {vb:.1f} | {_pct(va, vb)} |"
                )
            for label, tt in (("A", tta), ("B", ttb)):
                top_tpl = tt.get("top_templates", [])[:5]
                if top_tpl:
                    tt_top_notes.append(f"### `{name}` ({label}) Top Template Instantiations")
                    tt_top_notes.append("")
                    tt_top_notes.append("| Template | Kind | Count | Total (ms) |")
                    tt_top_notes.append("| :--- | :--- | ---: | ---: |")
                    for entry in top_tpl:
                        tt_top_notes.append(
                            f"| `{entry['name']}` | {entry['kind']} | {entry['count']} | {entry['total_ms']:.1f} |"
                        )
                    tt_top_notes.append("")

        for label, r in (("A", ra), ("B", rb)):
            if r.error_summary:
                failure_notes.append(f"### `{name}` ({label})\n\n```\n{r.error_summary}\n```\n")

    if test_diff_lines:
        lines.extend(["", "## Per-Test CTest Diff", "", *test_diff_lines])

    if golden_diffs:
        lines.extend(["", "## Golden Output Mismatches (REGRESSION)", "", *golden_diffs])

    if obj_rows:
        lines.extend([
            "",
            "## Object (`.o`) Size Summary",
            "",
            "| Target | `.o` Count (A/B) | Total `.o` A | Total `.o` B | Total Δ | Max `.o` A | Max `.o` B | Max Δ |",
            "| :--- | :---: | ---: | ---: | ---: | ---: | ---: | ---: |",
            *obj_rows,
        ])

    if bench_rows:
        lines.extend([
            "",
            "## Runtime Benchmark Comparison",
            "",
            "| Metric | A | B | Delta |",
            "| :--- | ---: | ---: | ---: |",
            *bench_rows,
        ])

    if size_rows:
        lines.extend([
            "",
            "## Artifact Size Comparison (bytes)",
            "",
            "| Artifact | A | B | Delta |",
            "| :--- | ---: | ---: | ---: |",
            *size_rows,
        ])

    if tt_rows:
        lines.extend([
            "",
            "## Clang `-ftime-trace` Summary (ms)",
            "",
            "| Target | Phase | A (ms) | B (ms) | Delta |",
            "| :--- | :--- | ---: | ---: | ---: |",
            *tt_rows,
        ])
        if tt_top_notes:
            lines.extend(["", *tt_top_notes])

    if failure_notes:
        lines.extend(["", "## Failure Diagnostics", "", *failure_notes])

    md_text = "\n".join(lines) + "\n"
    md_path = report_dir / "report.md"
    json_path = report_dir / "report.json"

    md_path.write_text(md_text, encoding="utf-8")
    write_issue_comment(report_dir, md_text)
    json_payload = {
        "schema_version": REPORT_SCHEMA_VERSION,
        "kind": "ab",
        "issue": meta.get("issue"),
        "meta": meta,
        "has_regression": has_regression,
        "per_test_diff": per_test_diffs,
        "A": {k: asdict(v) for k, v in results_a.items()},
        "B": {k: asdict(v) for k, v in results_b.items()},
    }
    json_path.write_text(json.dumps(json_payload, indent=2) + "\n", encoding="utf-8")
    return md_path, json_path, has_regression
