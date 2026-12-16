"""Cross-stage evidence must conserve measured totals and keep gaps explicit."""

from __future__ import annotations

import sys
import unittest
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from bssan.attribution import attribute_families
from bssan.trace import format_trace_report

PARENT = "rfl::Writers<...>::write_struct_flat_str<...>"
WRITER = f"void {PARENT}(...)"
LAMBDAS = [
    f"{ret} {WRITER}::'{name}'<...>(...)::operator(...)<...>(...) const"
    for ret, name in [("bool", "lambda"), ("bool", "lambda0"), ("auto", "lambda0")]
]


def snapshot(before):
    opt = [(WRITER, 1, 3.03)] if before else [(WRITER, 2, 24.21)]
    elf = [(WRITER, 1, 1259)] if before else [(WRITER, 1, 10331)]
    if before:
        opt.extend(zip(LAMBDAS, (13, 31, 1), (24.86, 8.99, 5.70)))
        elf.extend(zip(LAMBDAS, (13, 31, 1), (8471, 1963, 2802)))
    return {
        "ok": True,
        "trace": {
            "top_families_by_self_time": [
                {"family": PARENT, "kind": "InstantiateFunction", "count": 1,
                 "self_ms": 2.67 if before else 0.72, "pct": 0.1}],
            "top_opt_function_families": [
                {"family": "void rfl::...", "full_family": name, "count": count,
                 "total_ms": value, "pct": 0.1} for name, count, value in opt],
        },
        "object": {"top_code_symbol_families": [
            {"family": "void rfl::...", "full_family": name, "count": count,
             "total_code_bytes": value} for name, count, value in elf]},
    }


class TestAttributionMetrics(unittest.TestCase):
    def test_writer_and_three_related_lambdas(self):
        before, after = snapshot(True), snapshot(False)
        rows = attribute_families(after, before)
        writer, = [r for r in rows if r["family"] == PARENT]
        self.assertEqual(writer["self"]["delta"], -1.95)
        self.assertEqual(writer["optimizer"]["family"], WRITER)
        self.assertEqual(writer["optimizer"]["delta"], 21.18)
        self.assertEqual(writer["optimizer"]["after_avg"], 12.105)
        self.assertEqual(writer["optimizer"]["avg_delta"], 9.075)
        self.assertEqual(writer["elf"]["delta"], 9072)
        self.assertEqual(writer["elf"]["avg_delta"], 9072)
        related = [r for r in rows if r["related_to"] == PARENT]
        self.assertCountEqual([r["family"] for r in related], LAMBDAS)
        for stage in ("optimizer", "elf"):
            self.assertTrue(all(r[stage]["delta"] is None for r in related))
        for side, source in [("before", before), ("after", after)]:
            for stage, records, field in (
                ("elf", source["object"]["top_code_symbol_families"], "total_code_bytes"),
                ("optimizer", source["trace"]["top_opt_function_families"], "total_ms"),
            ):
                evidence = Counter((m["family"], m[side + "_cnt"], m[side]) for r in rows
                                   if (m := r[stage]) and m[side] is not None)
                self.assertEqual(evidence, Counter((r["full_family"], r["count"], r[field])
                                                   for r in records))
        for markdown in (False, True):
            report = format_trace_report(after, before=before, markdown=markdown, top_n=3)
            section = report.split("Family attribution", 1)[1].split("Top ", 1)[0]
            self.assertIn("+9,072 B", section)
            self.assertIn("12.105", section)
            for size in ("8,471", "1,963", "2,802"):
                self.assertIn(size, section)

    def test_legacy_trace_missing_elf_and_counts(self):
        before = snapshot(True)
        after = {"time_trace": {"top_families_by_self_time": [
            {"kind": "InstantiateFunction", "family": PARENT, "self_ms": 3.0, "count": 2},
            {"kind": "InstantiateFunction", "family": PARENT, "self_ms": 4.0},
            {"kind": "InstantiateFunction", "family": "zero", "self_ms": 0.0, "count": 0},
        ]}}
        rows = attribute_families(after, before)
        writer, = [r for r in rows if r["family"] == PARENT]
        self.assertEqual(writer["self"]["after"], 7)
        self.assertIsNone(writer["self"]["after_cnt"])
        self.assertIsNone(writer["self"]["after_avg"])
        self.assertIsNone(writer["elf"]["after"])
        self.assertIsNone(writer["elf"]["delta"])
        zero, = [r for r in rows if r["family"] == "zero"]
        self.assertEqual(zero["self"]["after_cnt"], 0)
        self.assertIsNone(zero["self"]["after_avg"])
        self.assertEqual(attribute_families({}, {}), [])

    def test_truncated_display_labels_stay_independent(self):
        source = {"object": {"top_code_symbol_families": [
            {"family": "rfl::Writers...", "count": 2, "total_code_bytes": 100},
            {"family": "rfl::Writers...", "count": 3, "total_code_bytes": 200},
        ]}}
        rows = attribute_families(source, source)
        self.assertEqual(len(rows), 4)
        self.assertTrue(all(r["match"] == "unmatched" for r in rows))
        self.assertTrue(all(r["elf"]["delta"] is None for r in rows))

    def test_collision_on_one_side_blocks_normalized_join_in_both_builds(self):
        before, after = snapshot(False), snapshot(False)
        before["trace"]["top_opt_function_families"].append({
            "full_family": f"int {PARENT}(...)", "count": 1, "total_ms": 6})
        rows = attribute_families(after, before)
        writer, = [r for r in rows if r["family"] == PARENT]
        self.assertEqual(writer["match"], "ambiguous")
        self.assertIsNone(writer["optimizer"])
        pair, = [r for r in rows if r["family"] == WRITER]
        self.assertIsNone(pair["self"])
        self.assertEqual(pair["elf"]["after"], 10331)
        self.assertEqual(pair["optimizer"]["after"], 24.21)
