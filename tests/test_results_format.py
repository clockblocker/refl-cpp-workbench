from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import wb
from workbench.build import RunResult
from workbench.interleaved import write_interleaved_report
from workbench.report import (
    GITHUB_COMMENT_MAX_CHARS,
    REPORT_SCHEMA_VERSION,
    format_issue_post_hint,
    write_ab_report,
    write_issue_comment,
    write_single_report,
)


class TestResultsDirectoryAndFormat(unittest.TestCase):
    def test_gitignore_ignores_results_directory(self) -> None:
        gitignore = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
        self.assertIn("results/", gitignore)

    def test_results_dir_defaults_and_overrides(self) -> None:
        parser = wb.build_parser()
        args_default = parser.parse_args(["ab", "--baseline", "main"])
        self.assertEqual(wb._results_dir(args_default), ROOT / "results")
        self.assertEqual(
            wb._resolve_report_dir(args_default, "ab", "20261129T000000Z", "clang23", "Release"),
            ROOT / "results" / "ab-20261129T000000Z-clang23-Release",
        )

        with tempfile.TemporaryDirectory() as tmp:
            custom_root = Path(tmp) / "custom_results"
            args_custom = parser.parse_args(
                ["--results-dir", str(custom_root), "run", "--rev", "main", "--issue", "42"]
            )
            self.assertEqual(wb._results_dir(args_custom), custom_root.resolve())
            self.assertEqual(args_custom.issue, "42")
            self.assertEqual(
                wb._resolve_report_dir(args_custom, "run", "20261129T000000Z", "gcc13", "Debug"),
                custom_root.resolve() / "run-20261129T000000Z-gcc13-Debug",
            )

            explicit_out = Path(tmp) / "explicit"
            args_out = parser.parse_args(["ab", "--output-dir", str(explicit_out)])
            self.assertEqual(
                wb._resolve_report_dir(args_out, "ab", "20261129T000000Z", "clang23", "Release"),
                explicit_out.resolve(),
            )

    def test_single_ab_and_interleaved_emit_uniform_contract(self) -> None:
        sample = RunResult(
            target="synthetic",
            variant="A",
            rev="290bdb24",
            effective_build_type="Release",
            compiler_slug="clang23",
            configure_ok=True,
            build_ok=True,
            test_ok=True,
            tests_passed=5,
            tests_total=5,
            configure_sec=1.0,
            build_sec=2.5,
            test_sec=0.3,
        )
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)

            # 1. Single run
            run_dir = tmp_path / "run"
            md, js, fail = write_single_report(
                run_dir,
                {
                    "timestamp": "20261129T000000Z",
                    "platform": "linux",
                    "compiler": "clang++ 23.1.6",
                    "build_type": "Release",
                    "ccache": "off",
                    "variant_spec": "main",
                    "variant_rev": "290bdb24",
                    "issue": "14",
                },
                {"synthetic": sample},
            )
            self.assertFalse(fail)
            self.assertEqual(md.name, "report.md")
            self.assertEqual(js.name, "report.json")
            self.assertTrue((run_dir / "issue-comment.md").is_file())
            run_json = json.loads(js.read_text(encoding="utf-8"))
            self.assertEqual(run_json["schema_version"], REPORT_SCHEMA_VERSION)
            self.assertEqual(run_json["kind"], "run")
            self.assertEqual(run_json["issue"], "14")

            # 2. A/B run
            ab_dir = tmp_path / "ab"
            md, js, reg = write_ab_report(
                ab_dir,
                {
                    "timestamp": "20261129T000000Z",
                    "platform": "linux",
                    "compiler": "clang++ 23.1.6",
                    "build_type": "Release",
                    "ccache": "off",
                    "baseline_spec": "main",
                    "baseline_rev": "290bdb24",
                    "candidate_spec": "wave1/stack-tip",
                    "candidate_rev": "25a3ad1a",
                    "issue": "17",
                },
                {"synthetic": sample},
                {"synthetic": sample},
            )
            self.assertFalse(reg)
            self.assertEqual(md.name, "report.md")
            self.assertEqual(js.name, "report.json")
            self.assertTrue((ab_dir / "issue-comment.md").is_file())
            ab_json = json.loads(js.read_text(encoding="utf-8"))
            self.assertEqual(ab_json["schema_version"], REPORT_SCHEMA_VERSION)
            self.assertEqual(ab_json["kind"], "ab")
            self.assertEqual(ab_json["issue"], "17")

            # 3. Interleaved run
            int_dir = tmp_path / "interleaved"
            md, js = write_interleaved_report(
                int_dir,
                {
                    "meta": {
                        "timestamp": "20261129T000000Z",
                        "platform": "linux",
                        "compiler": "clang++ 23.1.6",
                        "build_type": "Release",
                        "mode": "runtime",
                        "repeats": 3,
                        "warmup": 0,
                        "targets": ["synthetic"],
                        "issue": "7",
                    },
                    "variants": [
                        {"label": "A", "spec": "main", "rev": "290bdb24"},
                        {"label": "B", "spec": "wave1/stack-tip", "rev": "25a3ad1a"},
                    ],
                    "schedule": [],
                    "surgical_tus": [],
                    "runtime_benchmarks": {},
                    "golden_hashes": {},
                    "golden_mismatches": [],
                    "errors": [],
                    "has_failure": False,
                },
            )
            self.assertEqual(md.name, "report.md")
            self.assertEqual(js.name, "report.json")
            self.assertTrue((int_dir / "issue-comment.md").is_file())
            int_json = json.loads(js.read_text(encoding="utf-8"))
            self.assertEqual(int_json["schema_version"], REPORT_SCHEMA_VERSION)
            self.assertEqual(int_json["kind"], "interleaved")
            self.assertEqual(int_json["issue"], "7")

    def test_issue_comment_truncation_and_hint(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            huge = ("| col1 | col2 |\n" * 5000)
            self.assertGreater(len(huge), GITHUB_COMMENT_MAX_CHARS)
            issue_md = write_issue_comment(out, huge)
            text = issue_md.read_text(encoding="utf-8")
            self.assertLessEqual(len(text), GITHUB_COMMENT_MAX_CHARS)
            self.assertIn("Truncated to fit GitHub", text)

            self.assertEqual(
                format_issue_post_hint(issue_md, "#14"),
                f"gh issue comment 14 --body-file {issue_md}",
            )
            self.assertEqual(
                format_issue_post_hint(issue_md, None),
                f"gh issue comment <ISSUE_NUMBER> --body-file {issue_md}",
            )


if __name__ == "__main__":
    unittest.main()
