"""Workbench integration & backwards-compatibility tests for `bssan` and `refl-wb bssan`."""

from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import wb
import workbench.bssan as wb_bssan

# Also include standalone `bssan/tests/test_bssan.py` test classes when running `discover -s tests`
_STANDALONE_TEST_PATH = ROOT / "bssan" / "tests" / "test_bssan.py"
_spec = importlib.util.spec_from_file_location("_bssan_standalone_tests", _STANDALONE_TEST_PATH)
assert _spec is not None and _spec.loader is not None
_standalone_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_standalone_mod)

TestTraceIntervalStackAndBackend = _standalone_mod.TestTraceIntervalStackAndBackend
TestPass3SmellDetectors = _standalone_mod.TestPass3SmellDetectors
TestSimdDetectorsAndRootAlias = _standalone_mod.TestSimdDetectorsAndRootAlias
TestWhatIfDropAndFlagMatrix = _standalone_mod.TestWhatIfDropAndFlagMatrix
TestMultiSnapshotDiff = _standalone_mod.TestMultiSnapshotDiff
TestMatrixHelpersAndSuiteGeneration = _standalone_mod.TestMatrixHelpersAndSuiteGeneration
TestSvgVisualizations = _standalone_mod.TestSvgVisualizations
TestStandaloneCliSmoke = _standalone_mod.TestStandaloneCliSmoke
TestWave2Features = _standalone_mod.TestWave2Features
TestV1FootgunFixes = _standalone_mod.TestV1FootgunFixes
TestDepHashCache = _standalone_mod.TestDepHashCache
TestNinjaBuildAnalyzer = _standalone_mod.TestNinjaBuildAnalyzer
TestAuditCFeedbackFixes = _standalone_mod.TestAuditCFeedbackFixes


class TestWorkbenchBssanCompatibility(unittest.TestCase):
    def test_backwards_compatible_workbench_imports(self) -> None:
        for attr in (
            "parse_clang_print_stats",
            "parse_time_trace",
            "inspect_object_symbols",
            "inspect_elf_sections",
            "strip_template_args",
            "find_companion_tool",
            "scan_headerbs_patterns",
            "run_pass1",
            "run_pass2",
            "run_pass3",
            "run_scan",
            "compute_diff",
            "evaluate_budgets",
            "print_report",
            "configure_for_repo_dir",
            "is_reflect_cpp_repo",
            "default_reflect_cpp_excludes",
            "analyze_pass3_smells",
            "COMPILE_PRESETS",
            "SCHEMA_VERSION",
            "main",
        ):
            self.assertTrue(hasattr(wb_bssan, attr), f"Missing workbench.bssan.{attr}")

        stats = wb_bssan.parse_clang_print_stats(
            "*** Decl Stats:\n123 decls total.\n45 ClassTemplateSpecialization decls, 100 bytes.\n"
        )
        self.assertEqual(stats["decls_total"], 123)
        self.assertEqual(stats["class_tpl_specs"], 45)

    def test_workbench_cli_preserves_existing_bssan_invocations(self) -> None:
        parser = wb.build_parser()

        # Existing invocations parse cleanly
        a1 = parser.parse_args(["bssan"])
        self.assertEqual(a1.cmd, "bssan")
        self.assertIsNone(a1.candidate)

        a2 = parser.parse_args(["bssan", "--quick"])
        self.assertTrue(a2.quick)

        a3 = parser.parse_args(["bssan", "origin/upstream-queue", "--vs", "upstream/main"])
        self.assertEqual(a3.candidate, "origin/upstream-queue")
        self.assertEqual(a3.vs, "upstream/main")

        a4 = parser.parse_args(
            [
                "bssan",
                "origin/upstream-queue",
                "--headers",
                "rfl/json.hpp",
                "--passes",
                "includes,hygiene",
                "--no-tidy",
                "--no-save",
                "--flag-matrix",
                "default,-mavx2",
                "--preset",
                "o3",
                "--granularity",
                "50",
            ]
        )
        self.assertEqual(a4.headers, ["rfl/json.hpp"])
        self.assertEqual(a4.flag_matrix, "default,-mavx2")
        self.assertEqual(a4.preset, "o3")
        self.assertEqual(a4.trace_granularity, 50)

        a5 = parser.parse_args(["bssan", "--root", "/tmp/some-repo"])
        self.assertEqual(a5.header_root, Path("/tmp/some-repo"))

    def test_workbench_bssan_subcommand_routing(self) -> None:
        with tempfile.TemporaryDirectory(prefix="bssan-wb-route-") as td:
            a = Path(td) / "a.json"
            b = Path(td) / "b.json"
            out_json = Path(td) / "out.json"
            a.write_text(
                json.dumps({"pass1": {"headers": [{"header": "rfl/json.hpp", "pp_loc": 5000, "banned": {}, "banned_culprits": {}}]}}),
                encoding="utf-8",
            )
            b.write_text(
                json.dumps({"pass1": {"headers": [{"header": "rfl/json.hpp", "pp_loc": 4000, "banned": {}, "banned_culprits": {}}]}}),
                encoding="utf-8",
            )
            rc = wb.main(["bssan", "diff", str(a), str(b), "--json", str(out_json), "--no-color"])
            self.assertEqual(rc, 0)
            payload = json.loads(out_json.read_text(encoding="utf-8"))
            self.assertEqual(payload["schema_version"], 1)
            self.assertEqual(payload["pass1"]["headers"][0]["deltas"], [0, -1000])

            # Route `refl-wb bssan build`
            nlog = Path(td) / ".ninja_log"
            nlog.write_text("# ninja log v5\n0\t1200\t1700000001200000000\tsrc/a.cpp.o\th1\n", encoding="utf-8")
            b_json = Path(td) / "build_out.json"
            rc_b = wb.main(["bssan", "build", str(td), "--json", str(b_json), "--no-color"])
            self.assertEqual(rc_b, 0)
            b_payload = json.loads(b_json.read_text(encoding="utf-8"))
            self.assertEqual(b_payload["schema_version"], 1)
            self.assertEqual(b_payload["subcommand"], "build")
            self.assertEqual(b_payload["tu_count"], 1)

            # Route `refl-wb bssan elf-diff` via workbench.bssan dispatcher
            self.assertIn("elf-diff", wb_bssan.BSSAN_SUBCOMMANDS)
            with self.assertRaises(SystemExit) as cm:
                wb_bssan.dispatch_workbench_bssan_subcommand(
                    "elf-diff", ["--help"], work_dir=Path(td)
                )
            self.assertEqual(cm.exception.code, 0)

    def test_bssan_package_has_zero_workbench_imports(self) -> None:
        import ast

        pkg_dir = ROOT / "bssan" / "src" / "bssan"
        for py_file in sorted(pkg_dir.glob("*.py")):
            src = py_file.read_text(encoding="utf-8")
            tree = ast.parse(src, filename=str(py_file))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        top = alias.name.split(".", 1)[0]
                        self.assertNotIn(
                            top,
                            {"workbench", "wb"},
                            f"{py_file.name} imports {alias.name}",
                        )
                elif isinstance(node, ast.ImportFrom) and node.module:
                    top = node.module.split(".", 1)[0]
                    self.assertNotIn(
                        top,
                        {"workbench", "wb"},
                        f"{py_file.name} imports from {node.module}",
                    )
            self.assertNotIn(".work/", src, f"{py_file.name} hardcodes .work/")
            self.assertNotIn("reflect-cpp", src, f"{py_file.name} references reflect-cpp")


if __name__ == "__main__":
    unittest.main()
