from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path

from .build import RunResult


def _pct(a: float, b: float) -> str:
    if a == 0:
        return "n/a"
    diff = ((b - a) / a) * 100.0
    sign = "+" if diff >= 0 else ""
    return f"{sign}{diff:.1f}%"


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
        "## Summary",
        "",
        "| Target | A Status | B Status | Build A (s) | Build B (s) | Build Delta | Test A (s) | Test B (s) |",
        "| :--- | :--- | :--- | ---: | ---: | ---: | ---: | ---: |",
    ]

    golden_diffs: list[str] = []
    bench_rows: list[str] = []
    size_rows: list[str] = []
    failure_notes: list[str] = []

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

        lines.append(
            f"| `{name}` | {_status_badge(ra)} | {_status_badge(rb)} | "
            f"{ra.build_sec:.2f} | {rb.build_sec:.2f} | {_pct(ra.build_sec, rb.build_sec)} | "
            f"{ra.test_sec:.2f} | {rb.test_sec:.2f} |"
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

        for label, r in (("A", ra), ("B", rb)):
            if r.error_summary:
                failure_notes.append(f"### `{name}` ({label})\n\n```\n{r.error_summary}\n```\n")

    if golden_diffs:
        lines.extend(["", "## Golden Output Mismatches (REGRESSION)", "", *golden_diffs])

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

    if failure_notes:
        lines.extend(["", "## Failure Diagnostics", "", *failure_notes])

    md_path = report_dir / "report.md"
    json_path = report_dir / "report.json"

    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    json_payload = {
        "meta": meta,
        "has_regression": has_regression,
        "A": {k: asdict(v) for k, v in results_a.items()},
        "B": {k: asdict(v) for k, v in results_b.items()},
    }
    json_path.write_text(json.dumps(json_payload, indent=2) + "\n", encoding="utf-8")
    return md_path, json_path, has_regression
