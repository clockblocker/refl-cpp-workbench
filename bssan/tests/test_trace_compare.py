"""CLI regressions for the trace, grid and JSON comparison pipeline."""

from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))

from bssan.cli import main
from bssan.core import inspect_object_symbols
from bssan.trace import SubprocessOutcome, compare_trace_families


class TestTraceCompare(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def trace(self, name, families, optimizer=()):
        events = [{"name": "ExecuteCompiler", "ts": 0, "dur": 40000000, "ph": "X"}]
        for kind, entries in [("InstantiateClass", families), ("OptFunction", optimizer)]:
            for i, (family, us) in enumerate(entries):
                events.append({"name": kind, "ph": "X", "ts": i * 30000, "dur": us,
                               "args": {"detail": family}})
        path = self.root / name
        path.write_text(json.dumps({"traceEvents": events}), encoding="utf-8")
        return str(path)

    def compare(self, before, after, *args):
        path = self.root / "result.json"
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(main(["trace", after, "--vs", before, "--json", str(path), *args]), 0)
        return out.getvalue(), json.loads(path.read_text(encoding="utf-8"))

    def test_comparison_is_independent_of_top_and_grid(self):
        # Changing rank 61 to 60 must not erase the old cost or create a 100% win.
        fixed = [(f"fixed{i}", 20000) for i in range(59)] + [("unchanged", 10000)]
        before = self.trace("before.json", fixed + [("crossing", 9900)])
        after = self.trace("after.json", fixed + [("crossing", 10100)])
        grid = self.root / "comparison.html"
        text, plain = self.compare(before, after)
        md, reported = self.compare(before, after, "--top", "1", "--markdown", "--grid-html", str(grid))
        for output in (text, md):
            self.assertNotIn("Biggest Frontend Template", output)
        self.assertEqual(plain["family_diffs"], reported["family_diffs"])
        change, = plain["family_diffs"]["self"]
        self.assertEqual((change["family"], change["before"], change["after"], change["delta"]),
                         ("crossing", 9.9, 10.1, 0.2))
        data = grid.read_text(encoding="utf-8").split("const DATA = ", 1)[1]
        payload, _ = json.JSONDecoder().raw_decode(data)
        self.assertEqual(payload["before_total_ms"], 40000)
        self.assertEqual(len(payload["nonrec"]["rows"]), 61)
        self.assertEqual(payload["self"]["rows"][-2][2:], [9.9, 1, 10.1, 1])

    def test_match_before_ranking_even_beyond_grid_and_optimizer_limits(self):
        frontend = [(f"fixed{i}", 20000) for i in range(1025)]
        opt = [(f"hot{i}", 20000) for i in range(251)]
        long_id = "long" * 50
        before = self.trace("b.json", frontend + [("slow", 1000)], opt + [
            (long_id + "A", 5000), (long_id + "B", 6000)])
        after = self.trace("a.json", frontend + [("slow", 16000)], opt + [
            (long_id + "A", 9000), (long_id + "B", 1000)])
        text, result = self.compare(before, after, "--top", "1")
        self.assertIn("+15.0 ms", text)
        self.assertIn("Biggest Backend OptFunction Wins", text)
        self.assertEqual([(r["family"], r["delta"]) for r in result["family_diffs"]["optimizer"]],
                         [(long_id + "B", -5), (long_id + "A", 4)])

    def test_only_observed_is_distinct_from_zero(self):
        before = self.trace("b.json", [("missing", 7000), ("measured", 8000)])
        after = self.trace("a.json", [("new", 3000), ("measured", 0)])
        for args in ([], ["--markdown"]):
            text, result = self.compare(before, after, *args)
            self.assertIn("Observed on one side only", text)
            rows = {r["family"]: r for r in result["family_diffs"]["self"]}
            self.assertIsNone(rows["missing"]["after"])
            self.assertIsNone(rows["missing"]["delta"])
            self.assertIsNone(rows["new"]["pct"])
            self.assertEqual(rows["measured"]["pct"], -100)

    def test_microsecond_events_survive_family_aggregation(self):
        before = self.trace("b.json", [("brief", 1)], [("opt", 1)])
        after = self.trace("a.json", [("brief", 3)], [("opt", 3)])
        _, payload = self.compare(before, after)
        for mode in ("self", "inclusive", "optimizer"):
            diff, = payload["family_diffs"][mode]
            self.assertEqual((diff["before"], diff["after"], diff["delta"]),
                             (0.001, 0.003, 0.002))

    def test_missing_object_is_not_a_symbol_removal(self):
        def obj(count):
            return {"object": {"top_code_symbol_families": [
                {"family": "writer", "total_code_bytes": 720 * count, "count": count}
            ]}}
        self.assertNotIn("elf", compare_trace_families(obj(48), {"trace": {}}))
        row, = compare_trace_families(obj(48), obj(1))["elf"]
        self.assertEqual((row["before_cnt"], row["after_cnt"], row["delta"], row["unit"]),
                         (48, 1, -33840, "bytes"))

    def test_incomplete_nm_output_cannot_move_bytes_to_another_family(self):
        obj = self.root / "sample.o"
        obj.touch()
        raw = "00 10 T _Z1fv\n00 20 T _Z1gv\n"
        for listing in ("00 20 T g()\n", "00 20 T g()\n00 10 T f()\n"):
            outputs = [SubprocessOutcome(0, text, "") for text in (raw, listing)]
            with mock.patch("bssan.core.inspect_elf_sections", return_value={}), \
                 mock.patch("bssan.core.find_companion_tool", return_value="nm"), \
                 mock.patch("bssan.core.run_subprocess_guarded", side_effect=outputs):
                result = inspect_object_symbols(obj, "clang++", all_families=True)
            self.assertNotIn("top_code_symbol_families", result)

    def test_incomplete_family_records_do_not_invent_counts_or_match_prefixes(self):
        def result(value):
            return {"trace": {"top_opt_function_families": [
                {"family": "ns::shortened...", "total_ms": value},
                {"family": "ns::writer<...>", "total_ms": value},
            ]}}

        change, = compare_trace_families(result(1), result(3))["optimizer"]
        self.assertEqual(change["family"], "ns::writer<...>")
        self.assertEqual(change["delta"], 2)
        self.assertIsNone(change["before_cnt"])
        self.assertIsNone(change["after_cnt"])

    def test_wrong_schema_fails_instead_of_writing_an_empty_grid(self):
        path = self.root / "report.json"
        path.write_text('{"trace": {}}', encoding="utf-8")
        html = self.root / "grid.html"
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            self.assertNotEqual(main(["trace", str(path), "--grid-html", str(html)]), 0)
        self.assertIn("traceEvents", output.getvalue())
        self.assertFalse(html.exists())
        valid = self.trace("good.json", [("work", 12000)])
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(io.StringIO()):
            self.assertNotEqual(main(["trace", valid, "--vs", str(path),
                                      "--grid-html", str(html), "--json", "-"]), 0)
        failed = json.loads(output.getvalue())
        self.assertFalse(failed["ok"])
        self.assertNotIn("family_diffs", failed)
        self.assertFalse(html.exists())

    @unittest.skipUnless(os.name == "posix" and os.environ.get("BSSAN_CHROME") and shutil.which("node"),
                         "requires POSIX symlinks, Node and Chromium")
    def test_explore_discovers_playwright_without_override(self):
        # Exercise discovery and the real browser pipeline without an npm dependency.
        chrome = self.root / "chromium_headless_shell-123/chrome-linux/headless_shell"
        chrome.parent.mkdir(parents=True)
        chrome.symlink_to(shutil.which(os.environ["BSSAN_CHROME"]))
        source = self.trace("trace.json", [("first", 10000)], [("optimize", 3000)])
        grid = self.root / "grid.html"
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(main(["trace", source, "--grid-html", str(grid)]), 0)
        (self.root / "node").symlink_to(shutil.which("node"))
        run = subprocess.run(
            [sys.executable, "-m", "bssan.cli", "explore", grid, self.root],
            env={**os.environ, "PYTHONPATH": str(SRC), "BSSAN_CHROME": "",
                 "PLAYWRIGHT_BROWSERS_PATH": str(self.root), "PATH": str(self.root)},
            input='{"mode":"optimizer","select":"optimize"}\n', text=True,
            capture_output=True, timeout=30,
        )
        self.assertEqual(run.returncode, 0, run.stderr)
        frame = json.loads(run.stdout)
        self.assertTrue(Path(frame["webp"]).is_file())
        state = frame["state"]
        self.assertEqual(state["template"]["before"]["ms"], 3)
