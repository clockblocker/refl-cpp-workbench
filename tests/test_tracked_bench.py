from __future__ import annotations

import contextlib
import io
import json
import re
import shutil
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import wb
from workbench.build import RunResult
from workbench.config import load_corpus
from workbench.env import HostResources, Toolchain
from workbench.git_ops import ResolvedVariant
from workbench.queue_manifest import (
    load_manifest,
    render_agent_comment,
    render_pr_body,
    validate_manifest,
)
from workbench.tracked_bench import (
    AUTO_GENERATED_RECEIPT_HEADER,
    HISTORY_END_MARKER,
    HISTORY_START_MARKER,
    build_repro_command,
    collect_provenance,
    consumer_issue_marker,
    format_history_row,
    load_tracked_bench_results,
    parse_target_list,
    pr_header_markers,
    publish_tracked_bench,
    render_consumer_issue_body,
    render_consumer_receipt_comment,
    render_pr_header_section,
    render_rollup_summary_comment,
    resolve_tracked_jobs,
    run_tracked_bench,
    short_compiler_label,
    summarize_consumer_ab,
    update_queue_from_tracked_bench,
    upsert_consumer_history_row,
    upsert_manifest_verification,
    upsert_pr_header_block,
    write_tracked_bench_artifacts,
)

QUEUE_DIR = ROOT / "queue"
MANIFEST_PATH = QUEUE_DIR / "upstream-queue.json"
PR_HEADER_PATH = QUEUE_DIR / "pr-header.md"

_LINK_RE = re.compile(r"\[(?:`[^`]*`|[^\[\]\\]|\\.)+\](?:\([^)]*\)|\[[^\]]*\])")
_INLINE_CODE_RE = re.compile(r"`[^`]*`")
_BARE_HASH_RE = re.compile(r"(?<![A-Za-z0-9_/#])#(\d+)\b")


def _find_bare_hash_numbers(markdown: str) -> list[str]:
    hits: list[str] = []
    in_fence = False
    for lineno, line in enumerate(markdown.splitlines(), start=1):
        if re.match(r"^\s*```", line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        cleaned = _LINK_RE.sub("", line)
        cleaned = _INLINE_CODE_RE.sub("", cleaned)
        for m in _BARE_HASH_RE.finditer(cleaned):
            hits.append(f"L{lineno}: {m.group(0)} in {line.strip()!r}")
    return hits


def _make_sample_payload(
    *,
    cand_sha: str = "3d33e7218cca1111111111111111111111111111",
    base_sha: str = "290bdb24b7d6e9a1bbd578f817079802f3f0cdc9",
    run_id: str = "20261206T060000Z-clangpp-Release",
) -> dict[str, Any]:
    corpus = load_corpus(ROOT)
    sqlgen_t = corpus.targets["sqlgen"]
    slang_t = corpus.targets["slang-server"]
    synth_t = corpus.targets["synthetic"]

    sqlgen_a = RunResult(
        target="sqlgen",
        variant="A",
        rev=base_sha[:12],
        effective_build_type="Release",
        compiler_slug="clangpp",
        configure_ok=True,
        build_ok=True,
        test_ok=True,
        configure_sec=0.80,
        build_sec=92.40,
        build_peak_rss_kb=640 * 1024,
        test_sec=0.50,
        tests_passed=96,
        tests_total=96,
        object_count=98,
        object_total_bytes=350 * 1024 * 1024,
        object_max_bytes=6 * 1024 * 1024,
        binary_sizes={"sqlgen": 260000, "sqlgen-sqlite-tests": 7200000},
    )
    sqlgen_b = RunResult(
        target="sqlgen",
        variant="B",
        rev=cand_sha[:12],
        effective_build_type="Release",
        compiler_slug="clangpp",
        configure_ok=True,
        build_ok=True,
        test_ok=True,
        configure_sec=0.75,
        build_sec=69.60,
        build_peak_rss_kb=520 * 1024,
        test_sec=0.45,
        tests_passed=96,
        tests_total=96,
        object_count=98,
        object_total_bytes=284 * 1024 * 1024,
        object_max_bytes=5 * 1024 * 1024,
        binary_sizes={"sqlgen": 252080, "sqlgen-sqlite-tests": 6172016},
    )

    slang_a = RunResult(
        target="slang-server",
        variant="A",
        rev=base_sha[:12],
        effective_build_type="Release",
        compiler_slug="clangpp",
        configure_ok=True,
        build_ok=True,
        test_ok=True,
        configure_sec=15.0,
        build_sec=300.0,
        build_peak_rss_kb=2100 * 1024,
        test_sec=7.0,
        tests_passed=561,
        tests_total=561,
        object_count=371,
        object_total_bytes=45 * 1024 * 1024,
        object_max_bytes=3 * 1024 * 1024,
        binary_sizes={"slang-server": 13800000, "reflectcpp": 1100000},
    )
    slang_b = RunResult(
        target="slang-server",
        variant="B",
        rev=cand_sha[:12],
        effective_build_type="Release",
        compiler_slug="clangpp",
        configure_ok=True,
        build_ok=True,
        test_ok=True,
        configure_sec=15.2,
        build_sec=283.2,
        build_peak_rss_kb=1869 * 1024,
        test_sec=6.9,
        tests_passed=561,
        tests_total=561,
        object_count=371,
        object_total_bytes=43 * 1024 * 1024,
        object_max_bytes=2670000,
        binary_sizes={"slang-server": 13107728, "reflectcpp": 949088},
    )

    slang_interleaved = {
        "meta": {"repeats": 3},
        "noise_floor": None,
        "surgical_tus": [
            {
                "target": "slang-server",
                "tu": "Config.cpp",
                "variants": {
                    "A": {
                        "ok": True,
                        "wall_sec": {"median": 8.400, "min_val": 8.30, "max_val": 8.50, "spread_pct": 2.38},
                        "peak_rss_kb": {"median": 900 * 1024, "deterministic": True},
                        "object_bytes": {"median": 2500000, "deterministic": True},
                    },
                    "B": {
                        "ok": True,
                        "wall_sec": {"median": 6.300, "min_val": 6.25, "max_val": 6.35, "spread_pct": 1.59},
                        "peak_rss_kb": {"median": 750 * 1024, "deterministic": True},
                        "object_bytes": {"median": 1050000, "deterministic": True},
                        "wall_delta_vs_first_pct": -25.0,
                        "rss_delta_vs_first_pct": -16.67,
                        "object_delta_vs_first_pct": -58.0,
                    },
                },
            }
        ],
        "runtime_benchmarks": {},
        "golden_hashes": {},
        "golden_mismatches": [],
    }

    synth_a = RunResult(
        target="synthetic",
        variant="A",
        rev=base_sha[:12],
        effective_build_type="Release",
        compiler_slug="clangpp",
        configure_ok=True,
        build_ok=True,
        test_ok=True,
        configure_sec=0.32,
        build_sec=14.20,
        build_peak_rss_kb=980 * 1024,
        test_sec=0.25,
        tests_passed=1,
        tests_total=1,
        object_count=9,
        object_total_bytes=6 * 1024 * 1024,
        object_max_bytes=4 * 1024 * 1024,
        binary_sizes={"wb_compile_stress_wide": 3900000, "reflectcpp": 1100000},
        golden_hashes={"citm": "abc123"},
    )
    synth_b = RunResult(
        target="synthetic",
        variant="B",
        rev=cand_sha[:12],
        effective_build_type="Release",
        compiler_slug="clangpp",
        configure_ok=True,
        build_ok=True,
        test_ok=True,
        configure_sec=0.31,
        build_sec=10.26,
        build_peak_rss_kb=672 * 1024,
        test_sec=0.26,
        tests_passed=1,
        tests_total=1,
        object_count=9,
        object_total_bytes=3 * 1024 * 1024,
        object_max_bytes=900 * 1024,
        binary_sizes={"wb_compile_stress_wide": 990280, "reflectcpp": 949088},
        golden_hashes={"citm": "abc123"},
    )
    synth_interleaved = {
        "meta": {"repeats": 3},
        "noise_floor": {
            "tu": "control_noop.cpp",
            "max_variant_spread_pct": 1.1,
            "max_cross_variant_drift_pct": 0.6,
            "noise_floor_pct": 1.1,
            "rss_deterministic_all": True,
            "object_deterministic_all": True,
        },
        "surgical_tus": [
            {
                "target": "synthetic",
                "tu": "compile_stress_wide.cpp",
                "variants": {
                    "A": {
                        "ok": True,
                        "wall_sec": {"median": 9.800, "min_val": 9.75, "max_val": 9.85, "spread_pct": 1.02},
                        "peak_rss_kb": {"median": 960 * 1024, "deterministic": True},
                        "object_bytes": {"median": 4200000, "deterministic": True},
                    },
                    "B": {
                        "ok": True,
                        "wall_sec": {"median": 5.500, "min_val": 5.48, "max_val": 5.55, "spread_pct": 1.27},
                        "peak_rss_kb": {"median": 540 * 1024, "deterministic": True},
                        "object_bytes": {"median": 1060000, "deterministic": True},
                        "wall_delta_vs_first_pct": -43.88,
                        "rss_delta_vs_first_pct": -43.75,
                        "object_delta_vs_first_pct": -74.76,
                    },
                },
            }
        ],
        "runtime_benchmarks": {
            "synthetic": {
                "citm_read_mb_s": {
                    "A": {"median": 2050.0, "min_val": 2040.0, "max_val": 2060.0, "spread_pct": 0.98},
                    "B": {
                        "median": 2147.0,
                        "min_val": 2140.0,
                        "max_val": 2155.0,
                        "spread_pct": 0.70,
                        "delta_vs_first_pct": 4.73,
                    },
                }
            }
        },
        "golden_hashes": {"synthetic.citm": {"A": "abc123", "B": "abc123"}},
        "golden_mismatches": [],
    }

    provenance = {
        "run_id": run_id,
        "date": "2026-12-06",
        "timestamp": "20261206T060000Z",
        "timestamp_iso": "2026-12-06T06:00:00Z",
        "base_ref": "origin/main",
        "base_sha": base_sha,
        "base_short_sha": base_sha[:12],
        "candidate_ref": "origin/upstream-queue",
        "candidate_sha": cand_sha,
        "candidate_short_sha": cand_sha[:12],
        "queue": {
            "manifest_path": "queue/upstream-queue.json",
            "pr_repo": "clockblocker/reflect-cpp",
            "pr_number": 209,
            "branch": "origin/upstream-queue",
            "base": "origin/main",
            "active_items": 61,
            "merged_items": 1,
            "commit_count": 62,
        },
        "machine": {
            "platform": "macos",
            "platform_id": "macos-arm64",
            "platform_label": "macOS arm64",
            "os_name": "macOS",
            "os_version": "27.2.1",
            "os_build": "26B131",
            "arch": "arm64",
            "cpu_brand": "Apple M1",
            "logical_cores": 8,
            "total_ram_gib": 16.0,
            "available_ram_gib": 9.0,
            "usable_ram_gib": 7.2,
            "free_disk_gib": 18.8,
            "summary": "Apple M1 (8 cores, 16 GiB RAM), macOS 27.2.1 (26B131) arm64",
        },
        "toolchain": {
            "compiler": "Apple clang version 17.0.0 (clang-1700.0.13.5)",
            "compiler_short": "AppleClang 17.0.0",
            "compiler_slug": "clangpp",
            "cxx": "/usr/bin/clang++",
            "cmake": "cmake version 4.4.4",
            "ninja": "1.13.2",
            "generator": "Ninja",
            "ccache": "off",
            "vcpkg": "off (not found)",
            "build_type": "Release",
            "jobs": "adaptive",
            "workbench_sha": "b0d057801234",
        },
    }

    return {
        "schema_version": 1,
        "kind": "tracked-bench",
        "provenance": provenance,
        "repro_command": build_repro_command(
            provenance,
            ["synthetic", "sqlgen", "slang-server"],
            interleaved_runs=3,
            no_vcpkg=True,
            no_ccache=True,
            clean_between_targets=True,
        ),
        "targets_requested": ["synthetic", "sqlgen", "slang-server", "moqx"],
        "consumers": {
            "synthetic": summarize_consumer_ab(synth_t, synth_a, synth_b, jobs=2, interleaved=synth_interleaved),
            "sqlgen": summarize_consumer_ab(sqlgen_t, sqlgen_a, sqlgen_b, jobs=3),
            "slang-server": summarize_consumer_ab(slang_t, slang_a, slang_b, jobs=2, interleaved=slang_interleaved),
        },
        "skipped": {
            "moqx": {
                "target": "moqx",
                "reason": "moqx prebuilt moxygen tarball is Linux-only (unavailable on macOS arm64)",
            }
        },
        "published": {},
        "has_failure": False,
        "has_regression": False,
    }


class TestTrackedBench(unittest.TestCase):
    def test_provenance_capture_and_helpers(self) -> None:
        self.assertEqual(
            parse_target_list(["synthetic, sqlgen", "slang-server", "sqlgen,fanuc-libs"]),
            ["synthetic", "sqlgen", "slang-server", "fanuc-libs"],
        )
        self.assertEqual(
            short_compiler_label("Apple clang version 17.0.0 (clang-1700.0.13.5)", "clangpp"),
            "AppleClang 17.0.0",
        )
        self.assertEqual(
            short_compiler_label("Ubuntu clang version 23.1.6", "clangpp"),
            "Clang 23.1.6",
        )
        self.assertEqual(
            short_compiler_label("g++ (Ubuntu 13.4.0-1) 13.4.0", "gpp"),
            "GCC 13.4.0",
        )

        # Heavy target cap on <=16 GiB RAM host even when user requests --jobs 6
        corpus = load_corpus(ROOT)
        host_16g = HostResources(
            cpu_count=8,
            total_ram_gib=16.0,
            available_ram_gib=12.0,
            usable_ram_gib=9.6,
            free_disk_gib=19.0,
        )
        self.assertEqual(resolve_tracked_jobs(corpus.targets["slang-server"], 6, "Release", host_16g), 3)
        self.assertEqual(resolve_tracked_jobs(corpus.targets["sqlgen"], 6, "Release", host_16g), 6)

        # Full collect_provenance with mocked tool versions & fixed UTC clock
        tc = Toolchain(
            platform="macos",
            git="git",
            cmake="cmake",
            ctest="ctest",
            ninja="ninja",
            ccache=None,
            sccache=None,
            cxx="/usr/bin/clang++",
            cc="/usr/bin/clang",
            generator="Ninja",
        )
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            var_a = ResolvedVariant("A", "origin/main", tmp_path / "a", "290bdb24b7d6", is_local=True)
            var_b = ResolvedVariant("B", "origin/upstream-queue", tmp_path / "b", "3d33e7218cca", is_local=True)
            fixed_dt = datetime(2026, 12, 6, 6, 30, 0, tzinfo=timezone.utc)
            with (
                mock.patch("workbench.tracked_bench.compiler_version", return_value="Apple clang version 17.0.0"),
                mock.patch("workbench.tracked_bench._tool_version_line", side_effect=["cmake version 4.4.4", "1.13.2"]),
                mock.patch("workbench.tracked_bench.find_vcpkg_toolchain", return_value=None),
            ):
                prov = collect_provenance(
                    root=ROOT,
                    work_dir=tmp_path / "work",
                    tc=tc,
                    host=host_16g,
                    env={},
                    var_a=var_a,
                    var_b=var_b,
                    build_type="Release",
                    requested_jobs=None,
                    no_ccache=True,
                    no_vcpkg=True,
                    manifest_path=MANIFEST_PATH,
                    now_utc=fixed_dt,
                )
            self.assertEqual(prov["date"], "2026-12-06")
            self.assertEqual(prov["timestamp"], "20261206T063000Z")
            self.assertEqual(prov["base_short_sha"], "290bdb24b7d6")
            self.assertEqual(prov["candidate_short_sha"], "3d33e7218cca")
            self.assertEqual(prov["toolchain"]["compiler_short"], "AppleClang 17.0.0")
            self.assertEqual(prov["toolchain"]["ccache"], "off")
            self.assertEqual(prov["toolchain"]["vcpkg"], "off (--no-vcpkg)")
            self.assertEqual(prov["queue"]["pr_number"], 209)
            self.assertEqual(prov["queue"]["active_items"], 61)
            self.assertIn("GiB RAM", prov["machine"]["summary"])

    def test_markdown_receipts_and_history_upsert(self) -> None:
        payload = _make_sample_payload()
        payload["consumers"]["sqlgen"]["published"] = {
            "repo": "clockblocker/refl-cpp-workbench",
            "issue_number": 50,
            "issue_url": "https://github.com/clockblocker/refl-cpp-workbench/issues/50",
            "comment_url": "https://github.com/clockblocker/refl-cpp-workbench/issues/50#issuecomment-1001",
        }
        payload["consumers"]["slang-server"]["published"] = {
            "repo": "clockblocker/refl-cpp-workbench",
            "issue_number": 51,
            "issue_url": "https://github.com/clockblocker/refl-cpp-workbench/issues/51",
            "comment_url": "https://github.com/clockblocker/refl-cpp-workbench/issues/51#issuecomment-1002",
        }
        payload["published"]["summary_issue"] = {
            "repo": "clockblocker/refl-cpp-workbench",
            "issue_number": 34,
            "issue_url": "https://github.com/clockblocker/refl-cpp-workbench/issues/34",
            "comment_url": "https://github.com/clockblocker/refl-cpp-workbench/issues/34#issuecomment-2001",
        }

        # Consumer issue body + idempotent history upsert
        init_body = render_consumer_issue_body(payload["consumers"]["sqlgen"])
        self.assertEqual(init_body.splitlines()[0], AUTO_GENERATED_RECEIPT_HEADER)
        self.assertNotIn("AI-authored", init_body)
        self.assertIn(consumer_issue_marker("sqlgen"), init_body)
        self.assertIn(HISTORY_START_MARKER, init_body)
        self.assertIn(HISTORY_END_MARKER, init_body)

        row1 = format_history_row(
            payload,
            "sqlgen",
            "https://github.com/clockblocker/refl-cpp-workbench/issues/50#issuecomment-1001",
        )
        body_1 = upsert_consumer_history_row(
            init_body,
            run_id=payload["provenance"]["run_id"],
            row_markdown=row1,
            consumer=payload["consumers"]["sqlgen"],
        )
        self.assertEqual(body_1.count("<!-- run:20261206T060000Z-clangpp-Release -->"), 1)

        # Upserting same run_id replaces in place (no duplicate row)
        body_1_again = upsert_consumer_history_row(
            body_1,
            run_id=payload["provenance"]["run_id"],
            row_markdown=row1,
            consumer=payload["consumers"]["sqlgen"],
        )
        self.assertEqual(body_1_again, body_1)

        # Upserting a newer run_id prepends above the previous row
        row2 = row1.replace("20261206T060000Z-clangpp-Release", "20261207T060000Z-clangpp-Release").replace("2026-12-06", "2026-12-07")
        body_2 = upsert_consumer_history_row(
            body_1,
            run_id="20261207T060000Z-clangpp-Release",
            row_markdown=row2,
            consumer=payload["consumers"]["sqlgen"],
        )
        self.assertLess(body_2.index("2026-12-07"), body_2.index("2026-12-06"))

        # Consumer receipt comment & rollup summary & PR header block have zero bare #N
        receipt_synth = render_consumer_receipt_comment(payload, "synthetic")
        self.assertEqual(receipt_synth.splitlines()[0], AUTO_GENERATED_RECEIPT_HEADER)
        self.assertNotIn("AI-authored", receipt_synth)
        self.assertIn("compile_stress_wide.cpp", receipt_synth)
        self.assertIn("control_noop.cpp", receipt_synth)
        self.assertIn("citm_read_mb_s", receipt_synth)
        self.assertIn("refl-wb tracked-bench", receipt_synth)

        rollup = render_rollup_summary_comment(payload)
        self.assertEqual(rollup.splitlines()[0], AUTO_GENERATED_RECEIPT_HEADER)
        self.assertNotIn("AI-authored", rollup)
        self.assertIn("issuecomment-1001", rollup)
        self.assertIn("issuecomment-1002", rollup)
        self.assertIn("Skipped Host-Incompatible Targets", rollup)
        self.assertIn("moqx", rollup)

        header_block = render_pr_header_section(payload)
        self.assertNotIn("AI-authored", header_block)
        self.assertIn("Apple M1 (8 cores, 16 GiB RAM), macOS 27.2.1 (26B131) arm64", header_block)
        self.assertIn("issuecomment-1001", header_block)
        self.assertIn("issuecomment-2001", header_block)

        for label, md in (
            ("init_body", init_body),
            ("receipt_synth", receipt_synth),
            ("rollup", rollup),
            ("header_block", header_block),
        ):
            self.assertEqual(_find_bare_hash_numbers(md), [], f"Bare #N found in {label}")

    def test_pr_header_upsert_preserves_linux_windows_highlights_idempotently(self) -> None:
        orig = PR_HEADER_PATH.read_text(encoding="utf-8")
        payload = _make_sample_payload()
        block1 = render_pr_header_section(payload)

        updated1 = upsert_pr_header_block(orig, "macos-arm64", block1)
        start_m, end_m = pr_header_markers("macos-arm64")
        self.assertIn(start_m, updated1)
        self.assertIn(end_m, updated1)
        # Existing Linux & Windows highlights preserved intact
        self.assertIn("Linux Clang 23.1.6 & GCC 13.4.0 Release", updated1)
        self.assertIn("Windows VS 2022 MSVC 19.44", updated1)
        self.assertIn("### New features & ergonomics", updated1)
        self.assertLess(updated1.index(end_m), updated1.index("### New features & ergonomics"))

        # Second upsert with updated text replaces in-place without duplicating markers
        block2 = block1.replace("69.6 s", "68.0 s")
        updated2 = upsert_pr_header_block(updated1, "macos-arm64", block2)
        self.assertEqual(updated2.count(start_m), 1)
        self.assertEqual(updated2.count(end_m), 1)
        self.assertIn("68.0 s", updated2)
        self.assertNotIn("69.6 s", updated2)

    def test_queue_manifest_verification_update_and_full_schema_validation(self) -> None:
        orig_manifest = load_manifest(MANIFEST_PATH)
        payload = _make_sample_payload(cand_sha="3d33e7218cca1111111111111111111111111111")
        payload["consumers"]["sqlgen"]["published"] = {
            "issue_number": 50,
            "issue_url": "https://github.com/clockblocker/refl-cpp-workbench/issues/50",
            "comment_url": "https://github.com/clockblocker/refl-cpp-workbench/issues/50#issuecomment-1001",
        }
        payload["published"]["summary_issue"] = {
            "issue_number": 34,
            "issue_url": "https://github.com/clockblocker/refl-cpp-workbench/issues/34",
            "comment_url": "https://github.com/clockblocker/refl-cpp-workbench/issues/34#issuecomment-2001",
        }

        # 1. Matching existing SHA (3d33e721): appends or updates macOS check in place
        target_label = "Tracked A/B (macOS arm64, AppleClang 17.0.0, Release)"
        orig_checks = orig_manifest["verification"][0]["checks"]
        had_existing = any(c.get("label") == target_label for c in orig_checks)
        updated1 = upsert_manifest_verification(orig_manifest, payload)
        grp = updated1["verification"][0]
        self.assertEqual(grp["sha"], "3d33e721")
        expected_len = len(orig_checks) if had_existing else len(orig_checks) + 1
        self.assertEqual(len(grp["checks"]), expected_len)
        matched_check = next(c for c in grp["checks"] if c.get("label") == target_label)
        self.assertIn("issuecomment-1001", matched_check["details"])
        self.assertEqual(validate_manifest(updated1, queue_dir=QUEUE_DIR), [])

        # Re-applying updates the same macOS check in place (idempotent)
        updated2 = upsert_manifest_verification(updated1, payload)
        self.assertEqual(len(updated2["verification"][0]["checks"]), len(grp["checks"]))

        # 2. Brand new SHA prepends a new verification entry and still passes validation
        payload_new = _make_sample_payload(cand_sha="deadbeef1234567890abcdef1234567890abcdef")
        updated_new = upsert_manifest_verification(orig_manifest, payload_new)
        self.assertEqual(len(updated_new["verification"]), len(orig_manifest["verification"]) + 1)
        self.assertEqual(updated_new["verification"][0]["sha"], "deadbeef")
        self.assertEqual(validate_manifest(updated_new, queue_dir=QUEUE_DIR), [])

        # 3. Full update_queue_from_tracked_bench into a temp copy of queue/
        with tempfile.TemporaryDirectory() as tmp:
            tmp_root = Path(tmp)
            tmp_queue = tmp_root / "queue"
            shutil.copytree(QUEUE_DIR, tmp_queue)
            tmp_manifest = tmp_queue / "upstream-queue.json"
            tmp_header = tmp_queue / "pr-header.md"
            orig_header_text = tmp_header.read_text(encoding="utf-8")
            orig_manifest_text = tmp_manifest.read_text(encoding="utf-8")

            # Dry-run writes nothing
            dry_res = update_queue_from_tracked_bench(
                payload,
                root=tmp_root,
                manifest_path=tmp_manifest,
                git_dir=None,
                sync_queue=False,
                dry_run=True,
            )
            self.assertTrue(dry_res["dry_run"])
            self.assertEqual(tmp_header.read_text(encoding="utf-8"), orig_header_text)
            self.assertEqual(tmp_manifest.read_text(encoding="utf-8"), orig_manifest_text)

            # Real write updates both files and renders valid PR body & For Agents comment with 0 bare #N
            res = update_queue_from_tracked_bench(
                payload,
                root=tmp_root,
                manifest_path=tmp_manifest,
                git_dir=None,
                sync_queue=False,
                dry_run=False,
            )
            self.assertFalse(res["dry_run"])
            saved = load_manifest(tmp_manifest)
            self.assertEqual(validate_manifest(saved, queue_dir=tmp_queue), [])
            pr_body = render_pr_body(saved, tmp_queue)
            agent_comment = render_agent_comment(saved)
            self.assertIn("macOS arm64 verification", pr_body)
            self.assertIn("Tracked A/B (macOS arm64, AppleClang 17.0.0, Release)", agent_comment)
            self.assertEqual(_find_bare_hash_numbers(pr_body), [])
            self.assertEqual(_find_bare_hash_numbers(agent_comment), [])

    def test_mocked_gh_publish_create_reuse_idempotent_and_dry_run(self) -> None:
        payload = _make_sample_payload()
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp) / "run"
            json_path = write_tracked_bench_artifacts(run_dir, payload)

            # Seed one pre-existing consumer issue (slang-server); sqlgen & synthetic will be created
            issues_db: dict[int, dict[str, Any]] = {
                46: {
                    "number": 46,
                    "title": "Tracked Benchmarks: slang-server (real consumer receipts)",
                    "url": "https://github.com/clockblocker/refl-cpp-workbench/issues/46",
                    "body": render_consumer_issue_body(payload["consumers"]["slang-server"]),
                }
            }
            comments_db: dict[int, list[dict[str, Any]]] = {46: [], 34: []}
            next_issue = [47]
            next_comment = [900]
            gh_calls: list[list[str]] = []

            def fake_run_gh(args: list[str], *, input_json: dict[str, Any] | None = None) -> str:
                gh_calls.append(list(args))
                if args[:2] == ["issue", "list"]:
                    return json.dumps(list(issues_db.values()))
                if args[0] == "api":
                    if args[1:3] == ["-X", "POST"] and args[3].endswith("/issues"):
                        assert input_json is not None
                        num = next_issue[0]
                        next_issue[0] += 1
                        url = f"https://github.com/clockblocker/refl-cpp-workbench/issues/{num}"
                        issues_db[num] = {
                            "number": num,
                            "title": input_json["title"],
                            "url": url,
                            "html_url": url,
                            "body": input_json["body"],
                        }
                        comments_db[num] = []
                        return json.dumps(issues_db[num])
                    if args[1:3] == ["-X", "PATCH"] and "/issues/comments/" in args[3]:
                        assert input_json is not None
                        cid = int(args[3].rsplit("/", 1)[-1])
                        for num, clist in comments_db.items():
                            for c in clist:
                                if c["id"] == cid:
                                    c["body"] = input_json["body"]
                                    return json.dumps(c)
                        raise AssertionError(f"comment {cid} not found")
                    if args[1:3] == ["-X", "PATCH"] and "/issues/" in args[3]:
                        assert input_json is not None
                        num = int(args[3].rsplit("/", 1)[-1])
                        issues_db[num]["body"] = input_json["body"]
                        return json.dumps(issues_db[num])
                    if args[1:3] == ["-X", "POST"] and "/comments" in args[3]:
                        assert input_json is not None
                        m = re.search(r"/issues/(\d+)/comments", args[3])
                        assert m is not None
                        num = int(m.group(1))
                        cid = next_comment[0]
                        next_comment[0] += 1
                        c_url = f"https://github.com/clockblocker/refl-cpp-workbench/issues/{num}#issuecomment-{cid}"
                        rec = {"id": cid, "html_url": c_url, "body": input_json["body"]}
                        comments_db.setdefault(num, []).append(rec)
                        return json.dumps(rec)
                    if "/comments" in args[1]:
                        m = re.search(r"/issues/(\d+)/comments", args[1])
                        assert m is not None
                        num = int(m.group(1))
                        return json.dumps(comments_db.get(num, []))
                raise AssertionError(f"Unexpected gh call: {args}")

            # 1. Dry-run makes ZERO write calls (no POST/PATCH)
            with mock.patch("workbench.tracked_bench._run_gh", side_effect=fake_run_gh):
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    dry_out = publish_tracked_bench(
                        payload,
                        summary_issue=34,
                        dry_run=True,
                        json_path=json_path,
                    )
            self.assertTrue(dry_out["dry_run"])
            write_calls = [c for c in gh_calls if "-X" in c]
            self.assertEqual(write_calls, [])
            self.assertEqual(len(issues_db), 1)  # Nothing created

            # 2. Real publish: reuses #46 (slang-server), creates #47 (synthetic) & #48 (sqlgen), posts comments + rollup #34
            gh_calls.clear()
            with mock.patch("workbench.tracked_bench._run_gh", side_effect=fake_run_gh):
                pub_out = publish_tracked_bench(
                    payload,
                    summary_issue=34,
                    dry_run=False,
                    json_path=json_path,
                )
            self.assertFalse(pub_out["dry_run"])
            self.assertEqual(payload["consumers"]["slang-server"]["published"]["issue_number"], 46)
            self.assertEqual(payload["consumers"]["synthetic"]["published"]["issue_number"], 47)
            self.assertEqual(payload["consumers"]["sqlgen"]["published"]["issue_number"], 48)
            self.assertEqual(payload["published"]["summary_issue"]["issue_number"], 34)
            # History table updated in every consumer issue body
            for num in (46, 47, 48):
                self.assertIn("#issuecomment-", issues_db[num]["body"])
            # Summary rollup comment links all 3 per-consumer comments
            self.assertEqual(len(comments_db[34]), 1)
            for t in ("synthetic", "sqlgen", "slang-server"):
                self.assertIn(
                    payload["consumers"][t]["published"]["comment_url"],
                    comments_db[34][0]["body"],
                )

            # Persisted back into tracked-bench.json
            reloaded, _ = load_tracked_bench_results(run_dir)
            self.assertEqual(
                reloaded["consumers"]["slang-server"]["published"]["issue_number"], 46
            )
            self.assertEqual(reloaded["published"]["summary_issue"]["issue_number"], 34)

            # 3. Replaying publish is 100% idempotent (updates comments in place, creates 0 new issues/comments)
            with mock.patch("workbench.tracked_bench._run_gh", side_effect=fake_run_gh):
                publish_tracked_bench(
                    reloaded,
                    summary_issue=34,
                    dry_run=False,
                    json_path=json_path,
                )
            self.assertEqual(len(issues_db), 3)
            self.assertEqual(len(comments_db[46]), 1)
            self.assertEqual(len(comments_db[47]), 1)
            self.assertEqual(len(comments_db[48]), 1)
            self.assertEqual(len(comments_db[34]), 1)

    def test_cli_from_results_replay_and_dry_run(self) -> None:
        payload = _make_sample_payload()
        with tempfile.TemporaryDirectory() as tmp:
            tmp_root = Path(tmp)
            run_dir = tmp_root / "tracked-bench-sample"
            write_tracked_bench_artifacts(run_dir, payload)
            tmp_queue = tmp_root / "queue"
            shutil.copytree(QUEUE_DIR, tmp_queue)
            tmp_manifest = tmp_queue / "upstream-queue.json"

            buf = io.StringIO()
            with (
                mock.patch("workbench.tracked_bench._run_gh", return_value="[]"),
                contextlib.redirect_stdout(buf),
            ):
                rc = wb.main(
                    [
                        "tracked-bench",
                        "--from-results",
                        str(run_dir),
                        "--publish",
                        "--summary-issue",
                        "34",
                        "--update-queue",
                        "--manifest",
                        str(tmp_manifest),
                        "--no-git",
                        "--dry-run",
                    ]
                )
            out = buf.getvalue()
            self.assertEqual(rc, 0, out)
            self.assertIn("Loaded Tracked Bench Results", out)
            self.assertIn("[dry-run] sqlgen: create issue", out)
            self.assertIn("[dry-run] summary issue clockblocker/refl-cpp-workbench#34", out)
            self.assertIn("[dry-run] queue update validated OK", out)

    def test_run_tracked_bench_cleans_builds_and_skips_incompatible_targets(self) -> None:
        corpus = load_corpus(ROOT)
        tc = Toolchain(
            platform="macos",
            git="git",
            cmake="cmake",
            ctest="ctest",
            ninja="ninja",
            ccache=None,
            sccache=None,
            cxx="/usr/bin/clang++",
            cc="/usr/bin/clang",
            generator="Ninja",
        )
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            work_dir = tmp_path / ".work"
            results_dir = tmp_path / "results"
            var_a = ResolvedVariant("A", "origin/main", tmp_path / "a", "290bdb24b7d6", is_local=True)
            var_b = ResolvedVariant("B", "origin/upstream-queue", tmp_path / "b", "3d33e7218cca", is_local=True)
            var_a.path.mkdir()
            var_b.path.mkdir()

            def fake_run_target_variant(target, variant, **kwargs) -> RunResult:
                bdir = work_dir / "builds" / target.name / f"{variant.label}-clangpp-Release"
                bdir.mkdir(parents=True, exist_ok=True)
                (bdir / "dummy.o").write_bytes(b"x" * 4096)
                return RunResult(
                    target=target.name,
                    variant=variant.label,
                    rev=variant.rev,
                    effective_build_type="Release",
                    compiler_slug="clangpp",
                    configure_ok=True,
                    build_ok=True,
                    test_ok=True,
                    build_sec=10.0 if variant.label == "A" else 8.0,
                    build_peak_rss_kb=500 * 1024 if variant.label == "A" else 420 * 1024,
                    tests_passed=10,
                    tests_total=10,
                    object_count=4,
                    object_total_bytes=4096,
                    object_max_bytes=2048,
                )

            with (
                mock.patch("workbench.tracked_bench.resolve_reflect_cpp_variant", side_effect=[var_a, var_b]),
                mock.patch("workbench.tracked_bench.ensure_target_checkout", return_value=tmp_path / "src"),
                mock.patch("workbench.tracked_bench.prepare_injection", return_value=mock.Mock()),
                mock.patch("workbench.tracked_bench.run_target_variant", side_effect=fake_run_target_variant),
                mock.patch("workbench.tracked_bench.compiler_version", return_value="Apple clang version 17.0.0"),
                mock.patch("workbench.tracked_bench._tool_version_line", side_effect=["cmake version 4.4.4", "1.13.2"]),
            ):
                payload, report_dir, has_issue = run_tracked_bench(
                    corpus=corpus,
                    root=ROOT,
                    work_dir=work_dir,
                    tc=tc,
                    env={},
                    base_ref="origin/main",
                    candidate_ref="origin/upstream-queue",
                    target_names=["fanuc-libs,moqx"],
                    build_type="Release",
                    interleaved_runs=0,
                    no_vcpkg=True,
                    no_ccache=True,
                    clean_between_targets=True,
                    results_dir=results_dir,
                    manifest_path=MANIFEST_PATH,
                )

            self.assertFalse(has_issue)
            self.assertIn("fanuc-libs", payload["consumers"])
            self.assertIn("moqx", payload["skipped"])
            self.assertNotIn("moqx", payload["consumers"])
            # Build dir cleaned after recording fanuc-libs metrics
            self.assertFalse((work_dir / "builds" / "fanuc-libs").exists())
            # Checkpoint files created
            self.assertTrue((report_dir / "tracked-bench.json").is_file())
            self.assertTrue((report_dir / "summary.md").is_file())
            self.assertTrue((report_dir / "receipt-fanuc-libs.md").is_file())
            for md_name in ("summary.md", "receipt-fanuc-libs.md"):
                text = (report_dir / md_name).read_text(encoding="utf-8")
                self.assertEqual(text.splitlines()[0], AUTO_GENERATED_RECEIPT_HEADER)
                self.assertNotIn("AI-authored", text)

    def test_informational_schema_golden_diff_does_not_flag_regression(self) -> None:
        corpus = load_corpus(ROOT)
        synth = corpus.targets["synthetic"]
        ra = RunResult(
            target="synthetic",
            variant="A",
            rev="290bdb24b7d6",
            effective_build_type="Release",
            compiler_slug="clangpp",
            configure_ok=True,
            build_ok=True,
            test_ok=True,
            build_sec=13.0,
            build_peak_rss_kb=1000 * 1024,
            tests_passed=1,
            tests_total=1,
            golden_hashes={
                "small_roundtrip_fnv1a": "aaaa",
                "fixture_json_fnv1a": "bbbb",
                "citm_catalog_fnv1a": "cccc",
                "schema_fnv1a": "8a575a9e746ef957",
            },
        )
        rb_schema_only = RunResult(
            target="synthetic",
            variant="B",
            rev="3d33e7218cca",
            effective_build_type="Release",
            compiler_slug="clangpp",
            configure_ok=True,
            build_ok=True,
            test_ok=True,
            build_sec=10.5,
            build_peak_rss_kb=660 * 1024,
            tests_passed=1,
            tests_total=1,
            golden_hashes={
                "small_roundtrip_fnv1a": "aaaa",
                "fixture_json_fnv1a": "bbbb",
                "citm_catalog_fnv1a": "cccc",
                "schema_fnv1a": "987b890951ed96dd",
            },
        )
        summary = summarize_consumer_ab(synth, ra, rb_schema_only, jobs=4)
        self.assertFalse(summary["has_regression"])
        self.assertFalse(summary["has_failure"])
        self.assertEqual(summary["golden_mismatches"], [])
        self.assertEqual(len(summary["golden_notes"]), 1)
        self.assertIn("schema_fnv1a", summary["golden_notes"][0])

        # Wire-format mismatch must still be treated as a hard regression
        rb_wire_bad = RunResult(
            target="synthetic",
            variant="B",
            rev="3d33e7218cca",
            effective_build_type="Release",
            compiler_slug="clangpp",
            configure_ok=True,
            build_ok=True,
            test_ok=True,
            build_sec=10.5,
            build_peak_rss_kb=660 * 1024,
            tests_passed=1,
            tests_total=1,
            golden_hashes={
                "small_roundtrip_fnv1a": "aaaa",
                "fixture_json_fnv1a": "DIFF",
                "citm_catalog_fnv1a": "cccc",
                "schema_fnv1a": "987b890951ed96dd",
            },
        )
        summary_bad = summarize_consumer_ab(synth, ra, rb_wire_bad, jobs=4)
        self.assertTrue(summary_bad["has_regression"])
        self.assertTrue(summary_bad["has_failure"])
        self.assertEqual(len(summary_bad["golden_mismatches"]), 1)
        self.assertIn("fixture_json_fnv1a", summary_bad["golden_mismatches"][0])

        # Receipt renders wire-format OK + informational schema note + clean non-redundant SHA
        payload = _make_sample_payload()
        payload["provenance"]["base_ref"] = payload["provenance"]["base_sha"]
        payload["consumers"]["synthetic"]["has_regression"] = False
        payload["consumers"]["synthetic"]["golden_mismatches"] = []
        payload["consumers"]["synthetic"]["golden_notes"] = summary["golden_notes"]
        payload["consumers"]["synthetic"]["interleaved"]["golden_hashes"] = {
            "synthetic.small_roundtrip_fnv1a": {"A": "aaaa", "B": "aaaa"},
            "synthetic.fixture_json_fnv1a": {"A": "bbbb", "B": "bbbb"},
            "synthetic.citm_catalog_fnv1a": {"A": "cccc", "B": "cccc"},
            "synthetic.schema_fnv1a": {"A": "8a575a9e746ef957", "B": "987b890951ed96dd"},
        }
        payload["consumers"]["synthetic"]["interleaved"]["golden_mismatches"] = [
            "`synthetic.schema_fnv1a` mismatch across variants: A=`8a575a9e746ef957`, B=`987b890951ed96dd`"
        ]
        receipt = render_consumer_receipt_comment(payload, "synthetic")
        self.assertIn("| Status | PASS (1/1) | PASS (1/1) | OK |", receipt)
        self.assertIn("Wire-format golden hashes: all `3` key(s) matched identically", receipt)
        self.assertIn("Schema golden notes (informational", receipt)
        self.assertNotIn("**Golden hash mismatches:**", receipt)
        self.assertIn("(`N=3`, control TU `control_noop.cpp`", receipt)
        self.assertIn(
            "- **Baseline (`A`)**: `290bdb24b7d6` (full `290bdb24b7d6e9a1bbd578f817079802f3f0cdc9`)",
            receipt,
        )


if __name__ == "__main__":
    unittest.main()
