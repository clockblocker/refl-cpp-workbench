"""CLI regressions for cross-stage family attribution."""

from __future__ import annotations

import contextlib
import io
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from bssan.cli import main
from bssan.trace import find_companion_tool

WRITER = "rfl::Writers<S>::write_struct_flat_str<int>"
FAMILY = "rfl::Writers<...>::write_struct_flat_str<...>"
SYMBOL = f"void {WRITER}(S&)"
LAMBDA = f"bool {SYMBOL}::'lambda'<int>(int)::operator()<int>(int) const"


class TestAttributionCLI(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def trace(self, name, entries):
        events = [{"name": "ExecuteCompiler", "ph": "X", "ts": 0, "dur": 40_000_000}]
        for i, (kind, detail, us, *start) in enumerate(entries):
            events.append({"name": kind, "ph": "X", "ts": start[0] if start else i * 50000,
                           "dur": us, "args": {"detail": detail}})
        path = self.root / name
        path.write_text(json.dumps({"traceEvents": events}), encoding="utf-8")
        return str(path)

    def cli(self, *args, success=True):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = main(["trace", *args])
        self.assertEqual(rc == 0, success, err.getvalue())
        return out.getvalue()

    def rows(self, *args):
        payload = json.loads(self.cli(*args, "--json", "-"))
        self.assertTrue(payload["ok"])
        if "--vs" in args:
            self.assertIn("family_diffs", payload)
        rows = payload["family_attribution"]
        for row in rows:
            self.assertIn(row["match"], ("exact", "normalized", "ambiguous", "unmatched"))
            for stage in ("self", "inclusive", "optimizer", "elf"):
                metric = row[stage]
                if metric is None:
                    continue
                self.assertEqual(metric["unit"], "bytes" if stage == "elf" else "ms")
                self.assertTrue(metric["family"])
                if "--vs" not in args:
                    self.assertIsNone(metric["before"])
                for side in ("before", "after"):
                    if metric[side] is None:
                        for key in (side + "_cnt", side + "_avg", "delta", "avg_delta"):
                            self.assertIsNone(metric[key])
        return rows

    def test_single_raw_trace_separates_nested_events_and_namespaces(self):
        path = self.trace("single.json", [
            ("InstantiateFunction", WRITER, 10000, 1000),
            ("InstantiateFunction", "ns::helper", 4000, 2000),
            ("InstantiateFunction", WRITER, 4000),
            ("OptFunction", SYMBOL, 12000),
            ("OptFunction", SYMBOL, 6000),
            ("OptFunction", "ns::helper", 4000),
            ("InstantiateFunction", "alpha::shared<int>", 3500),
            ("OptFunction", "void beta::shared<int>(int)", 3000),
        ])
        rows = self.rows(path)
        self.assertTrue(all(r["elf"] is None for r in rows))
        by_name = {r["family"]: r for r in rows}
        writer = by_name[FAMILY]
        self.assertEqual(writer["match"], "normalized")
        self.assertEqual(writer["kind"], "InstantiateFunction")
        self.assertEqual(writer["self"]["after"], 10)
        self.assertEqual(writer["inclusive"]["after"], 14)
        self.assertEqual(writer["self"]["after_avg"], 5)
        self.assertEqual(writer["optimizer"]["after_avg"], 9)
        self.assertEqual(by_name["ns::helper"]["match"], "exact")
        self.assertIsNone(by_name["alpha::shared<...>"]["optimizer"])
        self.assertIsNone(by_name["void beta::shared<...>(...)"]["self"])

    def test_comparison_keeps_related_lambdas_separate_and_distinguishes_zero(self):
        before = self.trace("before.json", [
            ("InstantiateFunction", WRITER, 3000),
            ("InstantiateFunction", "ns::measured<int>", 8000),
            ("OptFunction", SYMBOL, 3000),
            ("OptFunction", LAMBDA, 15000),
            ("OptFunction", LAMBDA.replace("lambda", "lambda0"), 9000),
        ])
        after = self.trace("after.json", [
            ("InstantiateFunction", WRITER, 6000),
            ("InstantiateFunction", WRITER, 6000),
            ("InstantiateFunction", "ns::measured<int>", 0),
            ("OptFunction", SYMBOL, 24000),
            ("OptFunction", SYMBOL, 12000),
        ])
        rows = self.rows(after, "--vs", before)
        writer, = [r for r in rows if r["family"] == FAMILY]
        for mode, delta, avg in (("self", 9, 3), ("optimizer", 33, 15)):
            metric = writer[mode]
            self.assertEqual((metric["before_cnt"], metric["after_cnt"]), (1, 2))
            self.assertEqual((metric["delta"], metric["avg_delta"]), (delta, avg))
        measured, = [r for r in rows if "measured" in r["family"]]
        self.assertEqual(measured["self"]["delta"], -8)
        lambdas = [r["optimizer"] for r in rows if r["related_to"] == FAMILY]
        self.assertCountEqual([m["before"] for m in lambdas], [15, 9])
        self.assertTrue(all(m["after"] is None for m in lambdas))
        for flag in ("--no-color", "--markdown"):
            text = self.cli(after, "--vs", before, flag)
            self.assertIn("Family attribution", text)
            self.assertIn("write_struct_flat_str", text)
            self.assertIn("Biggest Backend OptFunction Regressions", text)

    def test_complete_evidence_before_ranking(self):
        # The writer falls outside the old frontend and demangling limits.
        bulk = [(kind, f"ns::bulk{i}", 20000)
                for kind in ("InstantiateFunction", "OptFunction") for i in range(260)]
        def sample(name, cost):
            return self.trace(name, bulk + [
                ("InstantiateFunction", WRITER, cost), ("OptFunction", SYMBOL, cost)])
        before, after = sample("a.json", 1000), sample("b.json", 9000)
        for args in [(after,), (after, "--vs", before)]:
            rows = self.rows(*args, "--top", "1")
            self.assertEqual(rows, self.rows(*args, "--top", "15"))
            writer, = [r for r in rows if r["family"] == FAMILY]
            self.assertEqual(writer["optimizer"]["after"], 9)
            self.assertEqual(writer["self"]["delta"], 8 if "--vs" in args else None)
            text = self.cli(*args, "--top", "3", "--markdown")
            self.assertIn("Family attribution", text)
            self.assertLess(text.count("ns::bulk"), 30)

    def test_ambiguous_overloads_stay_separate(self):
        path = self.trace("ambiguous.json", [
            ("InstantiateFunction", "ns::f<int>", 12000),
            ("OptFunction", "int ns::f<int>(int)", 15000),
            ("OptFunction", "double ns::f<int>(double)", 14000),
        ])
        rows = self.rows(path)
        self.assertEqual(len(rows), 3)
        self.assertTrue(all(r["match"] == "ambiguous" for r in rows))
        for flag in ("--no-color", "--markdown"):
            self.assertIn("ambiguous", self.cli(path, flag).lower())

    @unittest.skipUnless(sys.platform.startswith("linux") and shutil.which("clang++")
                         and find_companion_tool("clang++", ("llvm-nm", "nm"))
                         and find_companion_tool("clang++", ("llvm-cxxfilt", "c++filt")),
                         "needs Clang, a demangler and nm on ELF")
    def test_real_tu_distinguishes_instances_optimizer_events_and_symbols(self):
        tu = self.root / "driver.cpp"
        tu.write_text('#include "widget.hpp"\nint entry(int x) { return demo::run(x); }\n')
        before, after = self.root / "before", self.root / "after"
        for folder, expr in [(before, "compute<4>(x)"), (after, "compute<4>(x) + compute<8>(x)")]:
            folder.mkdir()
            (folder / "widget.hpp").write_text(
                "namespace demo { template <int N> __attribute__((noinline)) "
                "int compute(int x) { return x * N; } "
                f"int run(int x) {{ return {expr}; }} }}\n")
        args = (str(tu), "--target", str(after), "--granularity", "0")
        for extra in [(), ("--vs", str(before))]:
            rows = self.rows(*args, *extra)
            row, = [r for r in rows if r["family"] == "demo::compute<...>"]
            self.assertEqual(row["match"], "normalized")
            self.assertEqual(row["self"]["after_cnt"], 2)
            self.assertGreater(row["optimizer"]["after_cnt"], 0)
            self.assertEqual(row["elf"]["after_cnt"], 2)
            self.assertGreater(row["elf"]["after"], 0)
            if extra:
                self.assertEqual(row["elf"]["before_cnt"], 1)
                self.assertGreater(row["elf"]["delta"], 0)

    def test_failed_trace_omits_attribution(self):
        bad = self.root / "bad.json"
        bad.write_text('{"trace": {}}')
        payload = json.loads(self.cli(str(bad), "--json", "-", success=False))
        self.assertFalse(payload["ok"])
        self.assertNotIn("family_attribution", payload)
