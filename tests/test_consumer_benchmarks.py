"""Orchestration and fixture checks. No application builds or launches."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from benchmarks.consumers import run
from benchmarks.consumers.qbt import run_inproc_bench as codec


class RegressionTests(unittest.TestCase):
    def test_no_launch_without_network_isolation(self):
        # The default workbench tests require no requests install or netns privileges.
        with patch.dict(sys.modules, {"requests": object()}):
            from benchmarks.consumers.qbt import qbt_harness as harness
        instance = harness.QbtInstance("never-executed")
        with patch.object(harness, "ensure_loopback_netns", side_effect=RuntimeError("blocked")), \
                patch.object(harness.subprocess, "Popen") as launch:
            with self.assertRaisesRegex(RuntimeError, "blocked"):
                with instance:
                    self.fail("launched a server without isolation")
            launch.assert_not_called()
        self.assertFalse(instance.profile_dir.exists())

    def test_header_identity_tracks_changes(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            include = root / "include/rfl"
            include.mkdir(parents=True)
            file = include / "json.hpp"
            file.write_text("before")
            original = run.headers_digest(root)
            file.write_text("after")
            self.assertNotEqual(run.headers_digest(root), original)

    def test_inventory(self):
        rows = [f"{name} abcd 1 4 200" for name in run.CASES]
        _, ns = run.read_sample("\n".join(rows), 20)
        self.assertEqual(set(ns.values()), {10})
        for invalid in (rows[:-1], rows + rows[:1], rows + ["extra abcd 1 1 1"]):
            with self.assertRaises(ValueError):
                run.read_sample("\n".join(invalid), 20)

    def test_fixture_widths_and_unique_names(self):
        schema = (run.HERE / "qbt/bench_prefs_schema.inc").read_text().splitlines()
        for prefix, width in [("PREF_R_", 240), ("PREF_P_", 241)]:
            keys = [line.split("(")[1].split(",")[0].rstrip(")") for line in schema
                    if line.startswith(prefix)]
            self.assertEqual(len(keys), width)
            self.assertEqual(len(set(keys)), width)

    def test_order_is_mirrored(self):
        slots = codec.make_balanced_schedule(["a", "b"], 2)
        self.assertEqual([x[2] for x in slots], list("abbabaab"))

    def test_wire_semantics(self):
        self.assertFalse(codec.deep_semantic_diff({"n": 1}, {"n": 1.0})[0])
        for a, b in [(0, False), (2**60, 2**60 + 1), ({"key": None}, {}),
                     ([1, 2], [2, 1]), (None, "null")]:
            self.assertTrue(codec.deep_semantic_diff(a, b)[0])

    def test_parity_checks_both_inventory_and_digest(self):
        def dump(args, **kwargs):
            path = Path(args[-1])
            path.mkdir()
            (path / "change.digest.json").write_text(json.dumps({
                "matched_count": 8, "digest_hex": path.name}))
            if extra and path.name == "port":
                (path / "extra.json").write_text("{}")

        with patch.object(codec.subprocess, "run", side_effect=dump):
            extra = False
            result = codec.verify_semantic_equality(["orig", "port"], Path("."), "1")
            self.assertFalse(result["all_passed"])
            extra = True
            with self.assertRaises(ValueError):
                codec.verify_semantic_equality(["orig", "port"], Path("."), "1")

    def test_compile_keeps_qt_mocks_out_of_production(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            cli = ["run.py", "compile", "--base", work, "--obs", work, "--qt", work,
                   "--qbt", work, "--out", str(root / "results")]
            with patch.object(run.sys, "argv", cli), patch.object(run, "prefixes",
                    return_value={"base": root}), patch.object(run, "measure") as measure:
                run.main()
            portable, obs, qbt = [call.args[0] for call in measure.call_args_list]
            mocks = str(root / "tests/plugin_smoke/mocks")
            self.assertIn(mocks, obs)
            self.assertNotIn(mocks, qbt)
            self.assertIn(str(root / "include/QtCore"), qbt)
            self.assertNotIn(str(root / "include/QtCore"), portable)


if __name__ == "__main__":
    unittest.main()
