from __future__ import annotations

import contextlib
import io
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import wb
from workbench.config import load_corpus
from workbench.env import host_platform
from workbench.interleaved import (
    filter_tu_patterns_for_target,
    resolve_control_tu_for_target,
)
from workbench.presets import PRESETS, resolve_preset_targets


class TestPresetsAndTargetScopedTUs(unittest.TestCase):
    def test_preset_targets_resolve_cleanly_on_linux(self) -> None:
        corpus = load_corpus(ROOT)
        quick_names = [t.name for t in resolve_preset_targets(PRESETS["quick"], corpus, "linux")]
        self.assertEqual(quick_names, ["synthetic", "reflect-cpp-self"])

        bench_names = [t.name for t in resolve_preset_targets(PRESETS["bench"], corpus, "linux")]
        self.assertEqual(bench_names, ["synthetic", "reflect-cpp-bench-json"])

        full_names = [t.name for t in resolve_preset_targets(PRESETS["full"], corpus, "linux")]
        for expected in (
            "synthetic",
            "reflect-cpp-self",
            "reflect-cpp-bench-json",
            "consumer-runtime",
            "sqlgen",
            "slang-server",
            "fanuc-libs",
            "moqx",
            "wolf",
        ):
            self.assertIn(expected, full_names)

        # Extra target appends without duplicating existing targets
        quick_plus = [
            t.name
            for t in resolve_preset_targets(
                PRESETS["quick"], corpus, "linux", extra_targets=["synthetic", "fanuc-libs"]
            )
        ]
        self.assertEqual(quick_plus, ["synthetic", "reflect-cpp-self", "fanuc-libs"])

    def test_preset_targets_resolve_cleanly_on_windows(self) -> None:
        corpus = load_corpus(ROOT)
        quick_names = [t.name for t in resolve_preset_targets(PRESETS["quick"], corpus, "windows")]
        self.assertEqual(quick_names, ["synthetic", "reflect-cpp-self"])

        bench_names = [t.name for t in resolve_preset_targets(PRESETS["bench"], corpus, "windows")]
        self.assertEqual(bench_names, ["synthetic", "reflect-cpp-bench-json"])

        full_names = [t.name for t in resolve_preset_targets(PRESETS["full"], corpus, "windows")]
        self.assertEqual(
            full_names,
            [
                "synthetic",
                "reflect-cpp-self",
                "reflect-cpp-bench-json",
                "consumer-runtime",
                "sqlgen",
                "slang-server",
            ],
        )
        for linux_only in ("fanuc-libs", "moqx", "wolf"):
            self.assertNotIn(linux_only, full_names)

    def test_target_scoped_tu_and_control_filtering(self) -> None:
        known = {"synthetic", "reflect-cpp-bench-json"}
        pats = [
            "synthetic:compile_stress_large.cpp",
            "synthetic:compile_stress_wide.cpp",
            "shared_tu.cpp",
        ]
        self.assertEqual(
            filter_tu_patterns_for_target(pats, "synthetic", known),
            ["compile_stress_large.cpp", "compile_stress_wide.cpp", "shared_tu.cpp"],
        )
        self.assertEqual(
            filter_tu_patterns_for_target(pats, "reflect-cpp-bench-json", known),
            ["shared_tu.cpp"],
        )
        self.assertEqual(
            resolve_control_tu_for_target("synthetic:control_noop.cpp", "synthetic", known),
            "control_noop.cpp",
        )
        self.assertIsNone(
            resolve_control_tu_for_target(
                "synthetic:control_noop.cpp", "reflect-cpp-bench-json", known
            )
        )
        self.assertEqual(
            resolve_control_tu_for_target("control_noop.cpp", "reflect-cpp-bench-json", known),
            "control_noop.cpp",
        )

    def test_preset_cli_dry_run_and_alias(self) -> None:
        for argv, expected_snippets in (
            (
                ["quick", "my-branch", "--issue", "14", "--dry-run"],
                [
                    "Preset Plan: quick (ab)",
                    "Targets    : synthetic, reflect-cpp-self",
                    "Candidate B: my-branch",
                    "ccache=on | clean=False",
                    "Issue      : #14",
                ],
            ),
            (
                ["bench", "my-branch", "--repeats", "5", "--dry-run"],
                [
                    "Preset Plan: bench (interleaved)",
                    "Targets    : synthetic, reflect-cpp-bench-json",
                    "repeats=5",
                    "Control TU : synthetic:control_noop.cpp",
                    "ccache=off | clean=False",
                ],
            ),
            (
                ["bench", "--variants", "A=main", "B=w1", "C=w2", "--dry-run"],
                [
                    "Preset Plan: bench (interleaved)",
                    "Variants   : A=main, B=w1, C=w2",
                ],
            ),
            (
                ["battle", "my-branch", "--build-type", "Debug", "--dry-run"],
                [
                    "Preset Plan: full (ab)",
                    "build_type=Debug",
                    "ccache=off | clean=True",
                    "slang-server",
                    *(["wolf"] if host_platform() == "linux" else []),
                ],
            ),
        ):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = wb.main(argv)
            out = buf.getvalue()
            self.assertEqual(rc, 0, f"argv={argv} failed:\n{out}")
            for snippet in expected_snippets:
                self.assertIn(snippet, out, f"missing {snippet!r} in:\n{out}")

    def test_conflicting_positional_and_flag_candidate_rejected(self) -> None:
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            rc = wb.main(["quick", "branch-a", "--candidate", "branch-b", "--dry-run"])
        self.assertEqual(rc, 2)
        self.assertIn("not both", err.getvalue())

    def test_bare_invocation_prints_grouped_help_and_pyproject_entry_point(self) -> None:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = wb.main([])
        self.assertEqual(rc, 0)
        out = buf.getvalue()
        self.assertIn("Presets (start here):", out)
        self.assertIn("refl-wb bench", out)

        pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
        self.assertIn('refl-wb = "wb:main"', pyproject)


if __name__ == "__main__":
    unittest.main()
