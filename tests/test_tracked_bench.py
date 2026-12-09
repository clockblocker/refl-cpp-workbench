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
from workbench.interleaved import SurgicalTUSample
from workbench.queue_manifest import (
    load_manifest,
    render_agent_comments,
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
    encode_receipt_snapshot,
    format_history_row,
    load_tracked_bench_results,
    parse_receipt_snapshots,
    parse_target_list,
    pr_header_markers,
    publish_tracked_bench,
    render_agent_benchmark_section,
    render_consumer_issue_body,
    render_consumer_receipt_comment,
    render_pr_header_section,
    render_pr_header_visual_section,
    render_rollup_summary_comment,
    resolve_baseline_cache,
    resolve_tracked_jobs,
    run_tracked_bench,
    short_compiler_label,
    strip_receipt_snapshots,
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
            "commit_count": 63,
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
            self.assertEqual(
                prov["queue"]["active_items"],
                len(load_manifest(MANIFEST_PATH)["items"]),
            )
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
        self.assertIn("**-24.7%**", header_block)
        # Table 1: Targeted reflect-cpp-heavy TUs + libreflectcpp with noise floor & receipts
        self.assertIn(
            "**1. Targeted `reflect-cpp`-heavy TUs (`N=3` interleaved; `control_noop.cpp` noise floor ±1.10% wall, 0.00% `.o`):**",
            header_block,
        )
        self.assertIn(
            "| Consumer | Targeted TU / Lib | Wall A → B (Δ) | Peak RSS Δ | `.o` / Archive Δ | Receipt |",
            header_block,
        )
        self.assertIn(
            "| `synthetic` | `compile_stress_wide.cpp` | 9.80 → 5.50 s (**-43.9%**) | **-43.8%** | **-74.8%** (4.01 → 1.01 MiB) |",
            header_block,
        )
        self.assertIn(
            "| `slang-server` | `Config.cpp` | 8.40 → 6.30 s (**-25.0%**) | **-16.7%** | **-58.0%** (2.38 → 1.00 MiB) | [receipt](https://github.com/clockblocker/refl-cpp-workbench/issues/51#issuecomment-1002) |",
            header_block,
        )
        self.assertIn(
            "| `libreflectcpp` | *(shared across consumers)* | — | — | **-13.7%** (1.05 → 0.91 MiB) | [rollup](https://github.com/clockblocker/refl-cpp-workbench/issues/34#issuecomment-2001) |",
            header_block,
        )
        # Table 2: Pure Whole-project E2E impact with Total .o A → B (Δ) and zero surgical TUs mixed in
        self.assertIn(
            "**2. Whole-project end-to-end impact (cold clean builds, `ccache=off`):**",
            header_block,
        )
        self.assertIn(
            "| Consumer | Build A → B (Δ) | Peak RSS A → B (Δ) | Total `.o` A → B (Δ) | Key Binary Δ | Tests | Receipt |",
            header_block,
        )
        e2e_part = header_block.split("**2. Whole-project end-to-end impact", 1)[1]
        self.assertIn("350.0 → 284.0 MiB (**-18.9%**)", e2e_part)
        self.assertNotIn("Config.cpp", e2e_part)
        self.assertNotIn("compile_stress_wide.cpp", e2e_part)

        # Without surgical TUs, Table 1 is omitted and Table 2 uses the unnumbered heading
        payload_no_tus = json.loads(json.dumps(payload))
        for c in payload_no_tus["consumers"].values():
            c["interleaved"] = None
        header_no_tus = render_pr_header_section(payload_no_tus)
        self.assertNotIn("Targeted `reflect-cpp`-heavy TUs", header_no_tus)
        self.assertIn(
            "**Whole-project end-to-end impact (cold clean builds, `ccache=off`):**",
            header_no_tus,
        )

        for label, md in (
            ("init_body", init_body),
            ("receipt_synth", receipt_synth),
            ("rollup", rollup),
            ("header_block", header_block),
            ("header_no_tus", header_no_tus),
        ):
            self.assertEqual(_find_bare_hash_numbers(md), [], f"Bare #N found in {label}")

    def test_pr_header_upsert_preserves_linux_windows_highlights_idempotently(self) -> None:
        orig_header = PR_HEADER_PATH.read_text(encoding="utf-8")
        agent_bench_path = QUEUE_DIR / "agent-benchmarks.md"
        orig_bench = agent_bench_path.read_text(encoding="utf-8")
        payload = _make_sample_payload()
        visual1 = render_pr_header_visual_section(payload)
        tables1 = render_agent_benchmark_section(payload)
        start_m, end_m = pr_header_markers("macos-arm64")

        # 1. Visual block upserts cleanly into pr-header.md right after intro paragraphs
        updated_hdr1 = upsert_pr_header_block(orig_header, "macos-arm64", visual1, replace_all=True)
        self.assertIn(start_m, updated_hdr1)
        self.assertIn(end_m, updated_hdr1)
        self.assertEqual(updated_hdr1.count("<picture>"), 1)
        self.assertIn("## Highlights", updated_hdr1)
        self.assertLess(updated_hdr1.index(end_m), updated_hdr1.index("> **Draft PR"))

        # Replacing with another platform keeps only the single latest SVG in pr-header.md
        linux_start, linux_end = pr_header_markers("linux-x86_64")
        linux_visual = f"{linux_start}\n<picture>linux</picture>\n{linux_end}"
        updated_hdr2 = upsert_pr_header_block(
            updated_hdr1, "linux-x86_64", linux_visual, replace_all=True
        )
        self.assertEqual(updated_hdr2.count("<picture>"), 1)
        self.assertIn(linux_start, updated_hdr2)
        self.assertNotIn(start_m, updated_hdr2)

        # 2. Detailed tables upsert cleanly into agent-benchmarks.md preserving Linux & Windows tables
        updated1 = upsert_pr_header_block(orig_bench, "macos-arm64", tables1)
        self.assertIn(start_m, updated1)
        self.assertIn(end_m, updated1)
        self.assertNotIn("<picture>", updated1)
        self.assertIn("Linux Clang 23.1.6 & GCC 13.4.0 Release", updated1)
        self.assertIn("Windows VS 2022 MSVC 19.44", updated1)

        # Second upsert with updated text replaces in-place without duplicating markers
        tables2 = tables1.replace("69.6 s", "68.0 s")
        updated2 = upsert_pr_header_block(updated1, "macos-arm64", tables2)
        self.assertEqual(updated2.count(start_m), 1)
        self.assertEqual(updated2.count(end_m), 1)
        self.assertIn("68.0 s", updated2)
        self.assertNotIn("69.6 s", updated2)

    def test_queue_manifest_verification_update_and_full_schema_validation(self) -> None:
        orig_manifest = load_manifest(MANIFEST_PATH)
        latest_sha = orig_manifest["verification"][0]["sha"]
        payload = _make_sample_payload(cand_sha=latest_sha.ljust(40, "1"))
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

        # 1. Matching existing SHA: appends or updates macOS check in place
        target_label = "Tracked A/B (macOS arm64, AppleClang 17.0.0, Release)"
        orig_checks = orig_manifest["verification"][0]["checks"]
        had_existing = any(c.get("label") == target_label for c in orig_checks)
        updated1 = upsert_manifest_verification(orig_manifest, payload)
        grp = updated1["verification"][0]
        self.assertEqual(grp["sha"], latest_sha)
        expected_len = len(orig_checks) if had_existing else len(orig_checks) + 1
        self.assertEqual(len(grp["checks"]), expected_len)
        matched_check = next(c for c in grp["checks"] if c.get("label") == target_label)
        self.assertIn("**3/3** consumers PASS, 0 regressions", matched_check["details"])
        self.assertIn("[rollup](https://github.com/clockblocker/refl-cpp-workbench/issues/34#issuecomment-2001)", matched_check["details"])
        self.assertIn("[`sqlgen`](https://github.com/clockblocker/refl-cpp-workbench/issues/50#issuecomment-1001)", matched_check["details"])
        self.assertNotIn("` build", matched_check["details"])
        self.assertNotIn("` RSS", matched_check["details"])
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
            agent_parts = render_agent_comments(saved, queue_dir=tmp_queue)
            agent_comment = "\n\n".join(body for _, body in agent_parts)
            self.assertIn("<picture>", pr_body)
            self.assertIn("tracked-bench-macos-arm64-dark.svg?v=", pr_body)
            self.assertNotIn("| Consumer |", pr_body)
            self.assertIn("macOS arm64 verification", agent_comment)
            self.assertIn("<details>", agent_comment)
            self.assertIn("Tracked A/B (macOS arm64, AppleClang 17.0.0, Release)", agent_comment)
            self.assertEqual(_find_bare_hash_numbers(pr_body), [])
            for _, part_md in agent_parts:
                self.assertEqual(_find_bare_hash_numbers(part_md), [])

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

            # 1. Dry-run makes ZERO write calls (no POST/PATCH) via gh fallback
            with (
                mock.patch("workbench.tracked_bench._use_bgh", return_value=False),
                mock.patch("workbench.tracked_bench._run_gh", side_effect=fake_run_gh),
            ):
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
            with (
                mock.patch("workbench.tracked_bench._use_bgh", return_value=False),
                mock.patch("workbench.tracked_bench._run_gh", side_effect=fake_run_gh),
            ):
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
            with (
                mock.patch("workbench.tracked_bench._use_bgh", return_value=False),
                mock.patch("workbench.tracked_bench._run_gh", side_effect=fake_run_gh),
            ):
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
                mock.patch("workbench.tracked_bench._use_bgh", return_value=False),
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

    def test_baseline_cache_matches_both_sides_and_tiebreaks(self) -> None:
        corpus = load_corpus(ROOT)
        base_sha = "290bdb24b7d6e9a1bbd578f817079802f3f0cdc9"
        cand_sha = "3d33e7218ccaa35751be14d1d106578c7ebde399"
        host = HostResources(
            cpu_count=8,
            total_ram_gib=16.0,
            available_ram_gib=9.0,
            usable_ram_gib=7.2,
            free_disk_gib=20.0,
        )

        with tempfile.TemporaryDirectory() as tmp:
            results_dir = Path(tmp) / "results"
            # Older receipt (published URL) + newer receipt (same SHA)
            older = _make_sample_payload(
                cand_sha=cand_sha,
                base_sha=base_sha,
                run_id="20261205T050000Z-clangpp-Release",
            )
            older["provenance"]["timestamp"] = "20261205T050000Z"
            older["provenance"]["date"] = "2026-12-05"
            older["provenance"]["toolchain"]["cmake_args"] = ["-DFOO=1", "-DBAR=2"]
            older["consumers"]["synthetic"]["jobs"] = 4
            older["consumers"]["sqlgen"]["jobs"] = 4
            older["consumers"]["slang-server"]["jobs"] = 3
            older["consumers"]["synthetic"]["published"] = {
                "issue_url": "https://github.com/clockblocker/refl-cpp-workbench/issues/46",
                "comment_url": "https://github.com/clockblocker/refl-cpp-workbench/issues/46#issuecomment-100",
            }
            write_tracked_bench_artifacts(results_dir / "tracked-bench-20261205T050000Z-clangpp-Release", older)

            newer = _make_sample_payload(
                cand_sha=cand_sha,
                base_sha=base_sha,
                run_id="20261206T060000Z-clangpp-Release",
            )
            newer["provenance"]["toolchain"]["cmake_args"] = ["-DBAR=2", "-DFOO=1"]
            newer["consumers"]["synthetic"]["jobs"] = 4
            newer["consumers"]["sqlgen"]["jobs"] = 4
            newer["consumers"]["slang-server"]["jobs"] = 3
            write_tracked_bench_artifacts(results_dir / "tracked-bench-20261206T060000Z-clangpp-Release", newer)

            # Same timestamp as newer, but with published comment_url -> wins tiebreak!
            newer_pub = _make_sample_payload(
                cand_sha=cand_sha,
                base_sha=base_sha,
                run_id="20261206T060000Z-clangpp-Release-pub",
            )
            newer_pub["provenance"]["toolchain"]["cmake_args"] = ["-DFOO=1", "-DBAR=2"]
            newer_pub["consumers"]["synthetic"]["jobs"] = 4
            newer_pub["consumers"]["sqlgen"]["jobs"] = 4
            newer_pub["consumers"]["slang-server"]["jobs"] = 3
            newer_pub["consumers"]["synthetic"]["published"] = {
                "issue_url": "https://github.com/clockblocker/refl-cpp-workbench/issues/46",
                "comment_url": "https://github.com/clockblocker/refl-cpp-workbench/issues/46#issuecomment-200",
            }
            write_tracked_bench_artifacts(
                results_dir / "tracked-bench-20261206T060000Z-clangpp-Release-pub", newer_pub
            )

            targets = [corpus.targets["synthetic"], corpus.targets["sqlgen"], corpus.targets["slang-server"]]
            machine = newer["provenance"]["machine"]
            tc_info = newer["provenance"]["toolchain"]

            # 1. Request cand_sha as new base -> matches candidate side!
            hits_cand, misses_cand = resolve_baseline_cache(
                targets=targets,
                base_sha=cand_sha,
                base_ref=cand_sha,
                machine=machine,
                compiler=tc_info["compiler"],
                build_type="Release",
                requested_jobs=4,
                host=host,
                ccache_state="off",
                vcpkg_state="off (--no-vcpkg)",  # macOS normalizes off (--no-vcpkg) == off (not found)
                cmake_args=["-DBAR=2", "-DFOO=1"],  # order-insensitive normalized match
                skip_tests=False,
                results_dir=results_dir,
            )
            self.assertEqual(misses_cand, {})
            self.assertEqual(set(hits_cand.keys()), {"synthetic", "sqlgen", "slang-server"})
            self.assertEqual(hits_cand["synthetic"].side, "candidate")
            self.assertEqual(hits_cand["synthetic"].cold.variant, "A")
            # Newest + published comment_url tiebreaker wins
            self.assertEqual(
                hits_cand["synthetic"].comment_url,
                "https://github.com/clockblocker/refl-cpp-workbench/issues/46#issuecomment-200",
            )
            # Candidate-side surgical TU deltas were cleared on extraction
            self.assertIsNone(
                hits_cand["synthetic"].surgical_tus["compile_stress_wide.cpp"]["wall_delta_vs_first_pct"]
            )
            self.assertAlmostEqual(
                hits_cand["synthetic"].surgical_tus["compile_stress_wide.cpp"]["wall_sec"]["median"],
                5.500,
            )

            # 2. Request base_sha as new base -> matches baseline side!
            hits_base, misses_base = resolve_baseline_cache(
                targets=targets,
                base_sha=base_sha,
                base_ref=base_sha,
                machine=machine,
                compiler=tc_info["compiler"],
                build_type="Release",
                requested_jobs=4,
                host=host,
                ccache_state="off",
                vcpkg_state="off (not found)",
                cmake_args=["-DFOO=1", "-DBAR=2"],
                skip_tests=False,
                results_dir=results_dir,
            )
            self.assertEqual(misses_base, {})
            self.assertEqual(hits_base["synthetic"].side, "baseline")
            self.assertAlmostEqual(hits_base["synthetic"].cold.build_sec, 14.20)

    def test_baseline_cache_strict_rejection_on_mismatches(self) -> None:
        corpus = load_corpus(ROOT)
        cand_sha = "3d33e7218ccaa35751be14d1d106578c7ebde399"
        host = HostResources(
            cpu_count=8,
            total_ram_gib=16.0,
            available_ram_gib=9.0,
            usable_ram_gib=7.2,
            free_disk_gib=20.0,
        )

        with tempfile.TemporaryDirectory() as tmp:
            results_dir = Path(tmp) / "results"
            sample = _make_sample_payload(cand_sha=cand_sha)
            sample["provenance"]["toolchain"]["cmake_args"] = []
            sample["consumers"]["sqlgen"]["jobs"] = 4
            sample["consumers"]["synthetic"]["jobs"] = 4
            write_tracked_bench_artifacts(
                results_dir / "tracked-bench-20261206T060000Z-clangpp-Release", sample
            )

            sqlgen_t = corpus.targets["sqlgen"]
            machine = sample["provenance"]["machine"]
            compiler = sample["provenance"]["toolchain"]["compiler"]

            def _lookup(**overrides: Any) -> tuple[dict[str, Any], dict[str, str]]:
                kwargs: dict[str, Any] = dict(
                    targets=[sqlgen_t],
                    base_sha=cand_sha,
                    base_ref=cand_sha,
                    machine=dict(machine),
                    compiler=compiler,
                    build_type="Release",
                    requested_jobs=4,
                    host=host,
                    ccache_state="off",
                    vcpkg_state="off (not found)",
                    cmake_args=[],
                    skip_tests=False,
                    results_dir=results_dir,
                )
                kwargs.update(overrides)
                return resolve_baseline_cache(**kwargs)

            # Baseline check: exact match succeeds
            h, m = _lookup()
            self.assertIn("sqlgen", h)
            self.assertEqual(m, {})

            # 1. build_type mismatch
            h, m = _lookup(build_type="Debug")
            self.assertEqual(h, {})
            self.assertIn("build_type", m["sqlgen"])

            # 2. jobs mismatch
            h, m = _lookup(requested_jobs=2)
            self.assertEqual(h, {})
            self.assertIn("jobs", m["sqlgen"])

            # 3. compiler_version mismatch
            h, m = _lookup(compiler="Apple clang version 18.0.0")
            self.assertEqual(h, {})
            self.assertIn("compiler", m["sqlgen"])

            # 4. machine mismatch (OS version / CPU / cores / RAM)
            m_os = dict(machine, os_version="28.0.0")
            h, m = _lookup(machine=m_os)
            self.assertEqual(h, {})
            self.assertIn("machine.os_version", m["sqlgen"])

            m_ram = dict(machine, total_ram_gib=32.0)
            h, m = _lookup(machine=m_ram)
            self.assertEqual(h, {})
            self.assertIn("machine.total_ram_gib", m["sqlgen"])

            # 5. cmake_args mismatch
            h, m = _lookup(cmake_args=["-DWB_EXTRA=1"])
            self.assertEqual(h, {})
            self.assertIn("cmake_args", m["sqlgen"])

            # 6. ccache mismatch
            h, m = _lookup(ccache_state="ccache version 4.10")
            self.assertEqual(h, {})
            self.assertIn("ccache", m["sqlgen"])

            # 7. vcpkg mismatch
            h, m = _lookup(vcpkg_state="vcpkg version 2026-01-01")
            self.assertEqual(h, {})
            self.assertIn("vcpkg", m["sqlgen"])

            # 8. consumer repo_rev mismatch
            sample_bad_rev = _make_sample_payload(cand_sha=cand_sha)
            sample_bad_rev["consumers"]["sqlgen"]["jobs"] = 4
            sample_bad_rev["consumers"]["sqlgen"]["rev"] = "0000000000000000000000000000000000000000"
            rdir_rev = Path(tmp) / "results-rev"
            write_tracked_bench_artifacts(rdir_rev / "tracked-bench-rev", sample_bad_rev)
            h, m = _lookup(results_dir=rdir_rev)
            self.assertEqual(h, {})
            self.assertIn("repo_rev", m["sqlgen"])

            # 9. failed build or failed tests in cached side must never be reused
            sample_fail = _make_sample_payload(cand_sha=cand_sha)
            sample_fail["consumers"]["sqlgen"]["jobs"] = 4
            sample_fail["consumers"]["sqlgen"]["b"]["test_ok"] = False
            rdir_fail = Path(tmp) / "results-fail"
            write_tracked_bench_artifacts(rdir_fail / "tracked-bench-fail", sample_fail)
            h, m = _lookup(results_dir=rdir_fail)
            self.assertEqual(h, {})
            self.assertIn("tests did not pass", m["sqlgen"])

            sample_build_fail = _make_sample_payload(cand_sha=cand_sha)
            sample_build_fail["consumers"]["sqlgen"]["jobs"] = 4
            sample_build_fail["consumers"]["sqlgen"]["b"]["build_ok"] = False
            rdir_bfail = Path(tmp) / "results-bfail"
            write_tracked_bench_artifacts(rdir_bfail / "tracked-bench-bfail", sample_build_fail)
            h, m = _lookup(results_dir=rdir_bfail)
            self.assertEqual(h, {})
            self.assertIn("build did not pass", m["sqlgen"])

    def test_candidate_only_execution_partial_hit_and_reused_disclosure(self) -> None:
        corpus = load_corpus(ROOT)
        base_sha = "3d33e7218ccaa35751be14d1d106578c7ebde399"
        prop_sha = "abcdef0123456789abcdef0123456789abcdef01"
        old_main = "290bdb24b7d6e9a1bbd578f817079802f3f0cdc9"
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
        fixed_host = HostResources(
            cpu_count=8,
            total_ram_gib=16.0,
            available_ram_gib=9.0,
            usable_ram_gib=7.2,
            free_disk_gib=20.0,
        )

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            work_dir = tmp_path / ".work"
            results_dir = tmp_path / "results"

            # Seed prior receipt containing `synthetic` (HIT with surgical TUs + runtime)
            # and `sqlgen` (HIT without interleaved data), but NOT `fanuc-libs` (MISS -> partial hit!)
            prior = _make_sample_payload(
                cand_sha=base_sha,
                base_sha=old_main,
                run_id="20261206T052041Z-clangpp-Release",
            )
            del prior["consumers"]["slang-server"]
            prior["consumers"]["synthetic"]["jobs"] = 4
            prior["consumers"]["synthetic"]["published"] = {
                "issue_url": "https://github.com/clockblocker/refl-cpp-workbench/issues/46",
                "comment_url": "https://github.com/clockblocker/refl-cpp-workbench/issues/46#issuecomment-7452522570",
            }
            # Include all 3 synthetic surgical TUs + control TU on candidate side B
            prior["consumers"]["synthetic"]["interleaved"]["control_tu"] = {
                "tu": "control_noop.cpp",
                "variants": {
                    "A": {
                        "ok": True,
                        "wall_sec": {"n": 3, "median": 0.40, "min_val": 0.39, "max_val": 0.41, "spread_pct": 5.0, "samples": [0.39, 0.40, 0.41]},
                        "peak_rss_kb": {"median": 120000, "min": 120000, "max": 120000, "deterministic": True, "samples": [120000, 120000, 120000]},
                        "object_bytes": {"median": 3224, "min": 3224, "max": 3224, "deterministic": True, "samples": [3224, 3224, 3224]},
                    },
                    "B": {
                        "ok": True,
                        "wall_sec": {"n": 3, "median": 0.40, "min_val": 0.39, "max_val": 0.41, "spread_pct": 5.0, "samples": [0.39, 0.40, 0.41]},
                        "peak_rss_kb": {"median": 120000, "min": 120000, "max": 120000, "deterministic": True, "samples": [120000, 120000, 120000]},
                        "object_bytes": {"median": 3224, "min": 3224, "max": 3224, "deterministic": True, "samples": [3224, 3224, 3224]},
                    },
                },
            }
            prior["consumers"]["sqlgen"]["jobs"] = 4
            prior["consumers"]["sqlgen"]["interleaved"] = None
            write_tracked_bench_artifacts(
                results_dir / "tracked-bench-20261206T052041Z-clangpp-Release", prior
            )

            var_a = ResolvedVariant("A", base_sha, tmp_path / "wt-a", base_sha[:12], is_local=False)
            var_b = ResolvedVariant("B", prop_sha, tmp_path / "wt-b", prop_sha[:12], is_local=False)
            var_a.path.mkdir()
            var_b.path.mkdir()

            invoked_builds: list[tuple[str, str]] = []

            def fake_run_target_variant(target, variant, **kwargs) -> RunResult:
                invoked_builds.append((target.name, variant.label))
                bdir = work_dir / "builds" / target.name / f"{variant.label}-clangpp-Release"
                bdir.mkdir(parents=True, exist_ok=True)
                # Populate compile_commands.json so candidate-only surgical TU path runs cleanly
                cc_entries = [
                    {"directory": str(bdir), "file": str(bdir / "compile_stress_large.cpp"), "arguments": ["clang++", "-c", "compile_stress_large.cpp", "-o", "large.o"]},
                    {"directory": str(bdir), "file": str(bdir / "compile_stress_wide.cpp"), "arguments": ["clang++", "-c", "compile_stress_wide.cpp", "-o", "wide.o"]},
                    {"directory": str(bdir), "file": str(bdir / "citm_bench.cpp"), "arguments": ["clang++", "-c", "citm_bench.cpp", "-o", "citm.o"]},
                    {"directory": str(bdir), "file": str(bdir / "control_noop.cpp"), "arguments": ["clang++", "-c", "control_noop.cpp", "-o", "ctrl.o"]},
                    {"directory": str(bdir), "file": str(bdir / "serialization.cpp"), "arguments": ["clang++", "-c", "serialization.cpp", "-o", "ser.o"]},
                ]
                (bdir / "compile_commands.json").write_text(json.dumps(cc_entries), encoding="utf-8")
                if target.name == "synthetic":
                    return RunResult(
                        target="synthetic",
                        variant=variant.label,
                        rev=variant.rev,
                        effective_build_type="Release",
                        compiler_slug="clangpp",
                        configure_ok=True,
                        build_ok=True,
                        test_ok=True,
                        configure_sec=0.30,
                        build_sec=8.21,
                        build_peak_rss_kb=540 * 1024,
                        test_sec=0.25,
                        tests_passed=1,
                        tests_total=1,
                        object_count=9,
                        object_total_bytes=2 * 1024 * 1024,
                        object_max_bytes=500 * 1024,
                        binary_sizes={"wb_compile_stress_wide": 750000, "reflectcpp": 900000},
                        golden_hashes={"citm": "abc123"},
                    )
                return RunResult(
                    target=target.name,
                    variant=variant.label,
                    rev=variant.rev,
                    effective_build_type="Release",
                    compiler_slug="clangpp",
                    configure_ok=True,
                    build_ok=True,
                    test_ok=True,
                    build_sec=20.0 if variant.label == "A" else 18.0,
                    build_peak_rss_kb=400 * 1024,
                    tests_passed=30,
                    tests_total=30,
                    object_count=12,
                    object_total_bytes=4096,
                    object_max_bytes=1024,
                )

            def fake_surgical_compile(entry, *, repeat, variant_label, **kwargs) -> SurgicalTUSample:
                fname = Path(str(entry["file"])).name
                if fname == "compile_stress_wide.cpp":
                    return SurgicalTUSample(
                        repeat=repeat,
                        variant=variant_label,
                        wall_sec=4.40,  # cached A (old B) was 5.50 -> -20.0%
                        peak_rss_kb=432 * 1024,  # cached A was 540 MiB -> -20.0%
                        object_bytes=530000,  # cached A was 1,060,000 -> -50.0%
                        ok=True,
                    )
                return SurgicalTUSample(
                    repeat=repeat,
                    variant=variant_label,
                    wall_sec=0.40,
                    peak_rss_kb=120000,
                    object_bytes=3224,
                    ok=True,
                )

            def fake_rt_once(**kwargs):
                # cached A (old B) citm_read_mb_s was 2147.0 -> +10% = 2361.7
                return True, {"citm_read_mb_s": 2361.7}, {"citm": "abc123"}, ""

            def fake_resolve_variant(label, spec, *args, **kwargs):
                return var_a if label == "A" else var_b

            with (
                mock.patch("workbench.tracked_bench.detect_host_resources", return_value=fixed_host),
                mock.patch("workbench.tracked_bench._detect_machine_info", return_value=prior["provenance"]["machine"]),
                mock.patch("workbench.tracked_bench.compiler_version", return_value=prior["provenance"]["toolchain"]["compiler"]),
                mock.patch("workbench.tracked_bench._tool_version_line", side_effect=["cmake version 4.4.4", "1.13.2"]),
                mock.patch("workbench.tracked_bench.find_vcpkg_toolchain", return_value=None),
                mock.patch("workbench.tracked_bench.resolve_reflect_cpp_variant", side_effect=fake_resolve_variant),
                mock.patch("workbench.tracked_bench._resolve_full_sha", side_effect=lambda v, e: base_sha if v.label == "A" else prop_sha),
                mock.patch("workbench.tracked_bench.ensure_target_checkout", return_value=tmp_path / "src"),
                mock.patch("workbench.tracked_bench.prepare_injection", return_value=mock.Mock()),
                mock.patch("workbench.tracked_bench.run_target_variant", side_effect=fake_run_target_variant),
                mock.patch("workbench.interleaved._execute_surgical_tu_compile", side_effect=fake_surgical_compile),
                mock.patch("workbench.interleaved._run_runtime_bench_once", side_effect=fake_rt_once),
                mock.patch("workbench.interleaved.compiler_version", return_value=prior["provenance"]["toolchain"]["compiler"]),
                mock.patch("workbench.interleaved.ensure_citm_catalog", return_value=tmp_path / "citm.json"),
            ):
                payload, report_dir, has_issue = run_tracked_bench(
                    corpus=corpus,
                    root=ROOT,
                    work_dir=work_dir,
                    tc=tc,
                    env={},
                    base_ref=base_sha,
                    candidate_ref=prop_sha,
                    target_names=["synthetic,fanuc-libs"],
                    build_type="Release",
                    requested_jobs=4,
                    interleaved_runs=2,
                    no_vcpkg=False,
                    no_ccache=True,
                    clean_between_targets=True,
                    results_dir=results_dir,
                    manifest_path=MANIFEST_PATH,
                    reuse_baseline=True,
                )

            self.assertFalse(has_issue)
            # Partial hit: synthetic ONLY built B (never A); fanuc-libs missed so built both A and B!
            self.assertIn(("synthetic", "B"), invoked_builds)
            self.assertNotIn(("synthetic", "A"), invoked_builds)
            self.assertIn(("fanuc-libs", "A"), invoked_builds)
            self.assertIn(("fanuc-libs", "B"), invoked_builds)

            # Provenance recorded accurately in tracked-bench.json
            synth_c = payload["consumers"]["synthetic"]
            fanuc_c = payload["consumers"]["fanuc-libs"]
            self.assertEqual(synth_c["baseline_source"], "reused")
            self.assertEqual(synth_c["baseline_receipt"]["source"], "local")
            self.assertEqual(synth_c["baseline_receipt"]["side"], "candidate")
            self.assertEqual(synth_c["baseline_receipt"]["run_id"], "20261206T052041Z-clangpp-Release")
            self.assertEqual(
                synth_c["baseline_receipt"]["comment_url"],
                "https://github.com/clockblocker/refl-cpp-workbench/issues/46#issuecomment-7452522570",
            )
            self.assertEqual(fanuc_c["baseline_source"], "measured")
            self.assertIsNone(fanuc_c["baseline_receipt"])

            # Surgical TU deltas computed accurately against cached A (which was prior B: 5.50s / 540MiB / 1.06MB)
            wide_tu = next(
                x for x in synth_c["interleaved"]["surgical_tus"] if x["tu"] == "compile_stress_wide.cpp"
            )
            self.assertAlmostEqual(wide_tu["variants"]["B"]["wall_delta_vs_first_pct"], -20.0, places=2)
            self.assertAlmostEqual(wide_tu["variants"]["B"]["rss_delta_vs_first_pct"], -20.0, places=2)
            self.assertAlmostEqual(wide_tu["variants"]["B"]["object_delta_vs_first_pct"], -50.0, places=2)
            # Surgical TU not present in cached A (compile_stress_large.cpp) gracefully records B without failing
            large_tu = next(
                x for x in synth_c["interleaved"]["surgical_tus"] if x["tu"] == "compile_stress_large.cpp"
            )
            self.assertNotIn("A", large_tu["variants"])
            self.assertTrue(large_tu["variants"]["B"]["ok"])
            # Runtime delta computed accurately against cached A (2147.0 -> 2361.7 = +10.0%)
            rt_entry = synth_c["interleaved"]["runtime_benchmarks"]["synthetic"]["citm_read_mb_s"]
            self.assertAlmostEqual(rt_entry["B"]["delta_vs_first_pct"], 10.0, places=2)

            # Disclosure in consumer receipt, rollup summary, and PR header (and zero bare #N!)
            receipt_md = (report_dir / "receipt-synthetic.md").read_text(encoding="utf-8")
            summary_md = (report_dir / "summary.md").read_text(encoding="utf-8")
            pr_block = render_pr_header_section(payload)

            self.assertIn("reused from `20261206T052041Z-clangpp-Release`", receipt_md)
            self.assertIn("issuecomment-7452522570", receipt_md)
            self.assertIn("non-interleaved", receipt_md)
            self.assertIn("Candidate-Only vs Reused Baseline", receipt_md)
            self.assertIn("| `compile_stress_large.cpp` | n/a |", receipt_md)
            self.assertIn("Baseline Reuse", summary_md)
            self.assertIn("non-interleaved", summary_md)
            self.assertIn("Mixed Interleaved / Reused Baseline", summary_md)
            self.assertIn("Baseline `A` reused for `synthetic`", pr_block)
            self.assertIn("non-interleaved", pr_block)

            for label, md in (
                ("receipt_md", receipt_md),
                ("summary_md", summary_md),
                ("pr_block", pr_block),
            ):
                self.assertEqual(_find_bare_hash_numbers(md), [], f"Bare #N found in {label}")

    def test_snapshot_roundtrip_and_mocked_github_baseline_reuse(self) -> None:
        corpus = load_corpus(ROOT)
        cand_sha = "3d33e7218ccaa35751be14d1d106578c7ebde399"
        base_sha = "290bdb24b7d6e9a1bbd578f817079802f3f0cdc9"
        payload = _make_sample_payload(cand_sha=cand_sha, base_sha=base_sha)
        payload["provenance"]["toolchain"]["vcpkg"] = "off (--no-vcpkg)"
        payload["consumers"]["synthetic"]["jobs"] = 4
        payload["consumers"]["slang-server"]["jobs"] = 3

        # Render full receipt comment -> contains invisible snapshot comment with escaped '--'
        receipt_synth = render_consumer_receipt_comment(payload, "synthetic")
        self.assertIn("<!-- tracked-bench-snapshot-v1 ", receipt_synth)
        # Ensure '--no-vcpkg' inside snapshot did not leak raw '--' into the HTML comment payload
        snap_raw = receipt_synth.split("<!-- tracked-bench-snapshot-v1 ", 1)[1].split(" -->", 1)[0]
        self.assertNotIn("--", snap_raw)
        # Parsing round-trips cleanly and preserves vcpkg='--no-vcpkg', both sides, surgical TUs & runtime
        snaps = parse_receipt_snapshots(receipt_synth)
        self.assertEqual(len(snaps), 1)
        self.assertEqual(snaps[0]["target"], "synthetic")
        self.assertEqual(snaps[0]["toolchain"]["vcpkg"], "off (--no-vcpkg)")
        self.assertEqual(snaps[0]["sides"]["baseline"]["sha"], base_sha)
        self.assertEqual(snaps[0]["sides"]["candidate"]["sha"], cand_sha)
        self.assertIn("compile_stress_wide.cpp", snaps[0]["sides"]["candidate"]["surgical_tus"])
        self.assertIn("citm_read_mb_s", snaps[0]["sides"]["candidate"]["runtime_benchmarks"])
        # Stripping snapshot leaves clean visible Markdown without snapshot marker
        visible = strip_receipt_snapshots(receipt_synth)
        self.assertNotIn("tracked-bench-snapshot-v1", visible)
        self.assertIn("## Run Receipt", visible)

        # Mock GitHub issues & comments for `--reuse-baseline-from-github` with empty local results dir
        receipt_slang = render_consumer_receipt_comment(payload, "slang-server")
        fake_issues = [
            {
                "number": 46,
                "title": "Tracked Benchmarks: synthetic",
                "url": "https://github.com/clockblocker/refl-cpp-workbench/issues/46",
                "body": render_consumer_issue_body(payload["consumers"]["synthetic"]),
            },
            {
                "number": 50,
                "title": "Tracked Benchmarks: slang-server",
                "url": "https://github.com/clockblocker/refl-cpp-workbench/issues/50",
                "body": render_consumer_issue_body(payload["consumers"]["slang-server"]),
            },
        ]
        fake_comments = {
            46: [
                {
                    "id": 7452522570,
                    "html_url": "https://github.com/clockblocker/refl-cpp-workbench/issues/46#issuecomment-7452522570",
                    "body": receipt_synth,
                }
            ],
            50: [
                {
                    "id": 7452524817,
                    "html_url": "https://github.com/clockblocker/refl-cpp-workbench/issues/50#issuecomment-7452524817",
                    "body": receipt_slang,
                }
            ],
        }

        def fake_gh(args: list[str], *, input_json=None) -> str:
            if args[:2] == ["issue", "list"]:
                return json.dumps(fake_issues)
            if args[0] == "api" and "/comments" in args[1]:
                m = re.search(r"/issues/(\d+)/comments", args[1])
                assert m is not None
                return json.dumps(fake_comments.get(int(m.group(1)), []))
            raise AssertionError(f"Unexpected gh call: {args}")

        host = HostResources(
            cpu_count=8,
            total_ram_gib=16.0,
            available_ram_gib=9.0,
            usable_ram_gib=7.2,
            free_disk_gib=20.0,
        )
        with tempfile.TemporaryDirectory() as tmp:
            empty_results = Path(tmp) / "empty-results"
            empty_results.mkdir()
            with (
                mock.patch("workbench.tracked_bench._use_bgh", return_value=False),
                mock.patch("workbench.tracked_bench._run_gh", side_effect=fake_gh),
            ):
                hits, misses = resolve_baseline_cache(
                    targets=[corpus.targets["synthetic"], corpus.targets["slang-server"]],
                    base_sha=cand_sha,
                    base_ref=cand_sha,
                    machine=payload["provenance"]["machine"],
                    compiler=payload["provenance"]["toolchain"]["compiler"],
                    build_type="Release",
                    requested_jobs=4,
                    host=host,
                    ccache_state="off",
                    vcpkg_state="off (not found)",
                    cmake_args=[],
                    skip_tests=False,
                    results_dir=empty_results,
                    reuse_from_github=True,
                )

            self.assertEqual(misses, {})
            self.assertEqual(set(hits.keys()), {"synthetic", "slang-server"})
            self.assertEqual(hits["synthetic"].source, "github")
            self.assertEqual(hits["synthetic"].side, "candidate")
            self.assertEqual(
                hits["synthetic"].comment_url,
                "https://github.com/clockblocker/refl-cpp-workbench/issues/46#issuecomment-7452522570",
            )
            self.assertEqual(hits["slang-server"].source, "github")
            self.assertEqual(hits["slang-server"].cold.tests_passed, 561)
            # Compact GitHub snapshot omits passed_tests -> summarize_consumer_ab avoids bogus added_passing
            slang_b = RunResult(
                target="slang-server",
                variant="B",
                rev="abcdef012345",
                effective_build_type="Release",
                compiler_slug="clangpp",
                configure_ok=True,
                build_ok=True,
                test_ok=True,
                build_sec=260.0,
                build_peak_rss_kb=1800 * 1024,
                tests_passed=561,
                tests_total=561,
                passed_tests=[f"test_{i}" for i in range(561)],
            )
            ab = summarize_consumer_ab(
                corpus.targets["slang-server"],
                hits["slang-server"].cold,
                slang_b,
                jobs=3,
                baseline_source="reused",
                baseline_receipt=hits["slang-server"].receipt_meta(),
            )
            self.assertFalse(ab["has_regression"])
            self.assertEqual(ab["per_test_diff"]["added_passing"], [])


    def test_deterministic_dashboard_html_svg_and_pr_header_picture(self) -> None:
        import xml.etree.ElementTree as ET
        from workbench.tracked_bench import write_queue_dashboard_assets
        from workbench.tracked_bench_dashboard import (
            dashboard_asset_filenames,
            render_dashboard_html,
            render_dashboard_svg,
        )

        payload = _make_sample_payload()
        html1 = render_dashboard_html(payload)
        html2 = render_dashboard_html(payload)
        self.assertEqual(html1, html2)
        self.assertNotIn("Prior", html1)
        self.assertIn("compile_stress_wide.cpp", html1)
        self.assertIn("Cold Clean Builds", html1)
        self.assertIn("Single-TU Compile", html1)

        dark1 = render_dashboard_svg(payload, theme="dark")
        dark2 = render_dashboard_svg(payload, theme="dark")
        light1 = render_dashboard_svg(payload, theme="light")
        self.assertEqual(dark1, dark2)
        self.assertNotEqual(dark1, light1)
        self.assertNotIn("Prior", dark1)
        self.assertNotIn("Prior", light1)
        ET.fromstring(dark1)
        ET.fromstring(light1)

        # Graceful rendering without surgical TUs or runtime metrics
        payload_min = json.loads(json.dumps(payload))
        for c in payload_min["consumers"].values():
            c["interleaved"] = None
        ET.fromstring(render_dashboard_svg(payload_min, theme="dark"))
        ET.fromstring(render_dashboard_svg(payload_min, theme="light"))
        self.assertIn("Cold Clean Builds", render_dashboard_html(payload_min))

        # PR header embeds adaptive <picture> block with cache-busting query string and zero bare #N
        header_block = render_pr_header_section(payload)
        visual_block = render_pr_header_visual_section(payload)
        for blk in (header_block, visual_block):
            self.assertIn("<picture>", blk)
            self.assertIn("tracked-bench-macos-arm64-dark.svg?v=", blk)
            self.assertIn("tracked-bench-macos-arm64-light.svg?v=", blk)
            self.assertEqual(_find_bare_hash_numbers(blk), [])
        self.assertNotIn("| Consumer |", visual_block)

        # Artifacts and queue assets write deterministically
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            write_tracked_bench_artifacts(tdir / "run", payload)
            self.assertEqual((tdir / "run" / "dashboard.html").read_text(encoding="utf-8"), html1)
            self.assertEqual((tdir / "run" / "dashboard-dark.svg").read_text(encoding="utf-8"), dark1)
            self.assertEqual((tdir / "run" / "dashboard-light.svg").read_text(encoding="utf-8"), light1)

            assets = write_queue_dashboard_assets(tdir / "queue", payload)
            h_name, d_name, l_name = dashboard_asset_filenames("macos-arm64")
            self.assertEqual(assets["html"].name, h_name)
            self.assertEqual(assets["dark_svg"].name, d_name)
            self.assertEqual(assets["light_svg"].name, l_name)
            self.assertEqual(assets["dark_svg"].read_text(encoding="utf-8"), dark1)

    def test_swiss_grid_model_rules(self) -> None:
        from workbench.tracked_bench_dashboard import (
            extract_dashboard_model,
            render_dashboard_html,
            render_dashboard_svg,
        )

        corpus = load_corpus(ROOT)
        self.assertIn("test_operations.cpp", corpus.targets["sqlgen"].surgical_tus)

        payload = _make_sample_payload()
        # Add 2 extra synthetic TUs to verify 1-row synthetic cap prefers compile_stress_wide.cpp
        synth_tus = payload["consumers"]["synthetic"]["interleaved"]["surgical_tus"]
        base_tu = json.loads(json.dumps(synth_tus[0]))
        for extra_name, wall_b in (("compile_stress_large.cpp", 4.1), ("citm_bench.cpp", 1.5)):
            t = json.loads(json.dumps(base_tu))
            t["tu"] = extra_name
            t["variants"]["B"]["wall_sec"]["median"] = wall_b
            synth_tus.append(t)

        # Add a debug-info confounder consumer (reflect-cpp-self style: .o -95%, binaries -5%)
        rc_t = corpus.targets["reflect-cpp-self"]
        rc_a = RunResult(
            target="reflect-cpp-self",
            variant="A",
            rev="290bdb24b7d6",
            effective_build_type="Release",
            compiler_slug="clangpp",
            configure_ok=True,
            build_ok=True,
            test_ok=True,
            build_sec=160.0,
            build_peak_rss_kb=800 * 1024,
            tests_passed=608,
            tests_total=608,
            object_count=340,
            object_total_bytes=200_000_000,
            binary_sizes={
                "reflectcpp": 1_200_000,
                "reflect-cpp-json-tests": 10_000_000,
            },
        )
        rc_b = RunResult(
            target="reflect-cpp-self",
            variant="B",
            rev="3d33e7218cca",
            effective_build_type="Release",
            compiler_slug="clangpp",
            configure_ok=True,
            build_ok=True,
            test_ok=True,
            build_sec=80.0,
            build_peak_rss_kb=350 * 1024,
            tests_passed=608,
            tests_total=608,
            object_count=340,
            object_total_bytes=8_000_000,
            binary_sizes={
                "reflectcpp": 900_000,
                "reflect-cpp-json-tests": 9_500_000,
            },
        )
        payload["consumers"]["reflect-cpp-self"] = summarize_consumer_ab(rc_t, rc_a, rc_b, jobs=4)

        # Add all 4 JSON runtime metrics including json_read_us
        payload["consumers"]["synthetic"]["interleaved"]["runtime_benchmarks"] = {
            "synthetic": {
                "citm_write_mb_s": {
                    "A": {"median": 750.0, "n": 3, "min_val": 745.0, "max_val": 755.0, "spread_pct": 0.7},
                    "B": {"median": 1200.0, "n": 3, "min_val": 1190.0, "max_val": 1210.0, "spread_pct": 0.8, "delta_vs_first_pct": 60.0},
                },
                "json_write_us": {
                    "A": {"median": 2.90, "n": 3, "min_val": 2.88, "max_val": 2.92, "spread_pct": 0.7},
                    "B": {"median": 2.12, "n": 3, "min_val": 2.10, "max_val": 2.14, "spread_pct": 0.9, "delta_vs_first_pct": -26.9},
                },
                "citm_read_mb_s": {
                    "A": {"median": 2180.0, "n": 3, "min_val": 2170.0, "max_val": 2190.0, "spread_pct": 0.5},
                    "B": {"median": 2380.0, "n": 3, "min_val": 2370.0, "max_val": 2390.0, "spread_pct": 0.4, "delta_vs_first_pct": 9.2},
                },
                "json_read_us": {
                    "A": {"median": 2.01, "n": 3, "min_val": 2.00, "max_val": 2.02, "spread_pct": 0.5},
                    "B": {"median": 1.92, "n": 3, "min_val": 1.91, "max_val": 1.93, "spread_pct": 0.5, "delta_vs_first_pct": -4.5},
                },
            }
        }

        m = extract_dashboard_model(payload)
        synth_rows = [r for r in m.tu_rows if r.is_synthetic]
        self.assertEqual(len(synth_rows), 1)
        self.assertEqual(synth_rows[0].tu, "compile_stress_wide.cpp")
        self.assertFalse(m.tu_rows[0].is_synthetic)  # real consumer comes first
        self.assertEqual([r.name for r in m.runtime_rows], ["citm_write", "json_write", "citm_read", "json_read"])
        self.assertTrue(m.has_debug_confounder)
        rc_row = next(r for r in m.build_rows if r.consumer == "reflect-cpp-self")
        self.assertTrue(rc_row.debug_info_confounder)
        # Linked binary sum excludes reflectcpp
        self.assertEqual(rc_row.bin_a_bytes, 10_000_000)
        self.assertEqual(rc_row.bin_b_bytes, 9_500_000)

        html_out = render_dashboard_html(payload)
        svg_out = render_dashboard_svg(payload, theme="dark")
        for out in (html_out, svg_out):
            self.assertIn("← worse", out)
            self.assertIn("better →", out)
            self.assertNotIn("← slower", out)
            self.assertNotIn("faster →", out)
            self.assertIn("json_read", out)
            self.assertIn("reflect-cpp-self†", out)
            self.assertNotIn("compile_stress_large.cpp", out)
            self.assertNotIn("citm_bench.cpp", out)
            self.assertNotIn("µs ↓", out)
            self.assertNotIn("MB/s ↑", out)
            self.assertLess(out.index("Cold Clean Builds"), out.index("Single-TU Compile"))
            self.assertLess(out.index("Single-TU Compile"), out.index("JSON Runtime"))

    def test_swiss_grid_official_json_and_consumer_runtime_sections(self) -> None:
        from workbench.tracked_bench import _is_informational_golden_key
        from workbench.tracked_bench_dashboard import (
            extract_dashboard_model,
            render_dashboard_html,
            render_dashboard_svg,
        )

        # Informational schema golden keys include consumer-specific schema_* hashes
        self.assertTrue(_is_informational_golden_key("consumer-runtime.schema_moqx_fnv1a"))
        self.assertTrue(_is_informational_golden_key("synthetic.schema_fnv1a"))
        self.assertFalse(_is_informational_golden_key("consumer-runtime.moqx_yaml_fnv1a"))

        payload = _make_sample_payload()
        payload["consumers"]["synthetic"]["interleaved"]["runtime_benchmarks"] = {
            "synthetic": {
                "citm_write_mb_s": {
                    "A": {"median": 1052.0, "n": 3, "min_val": 1047.0, "max_val": 1052.0, "spread_pct": 0.5},
                    "B": {"median": 1063.0, "n": 3, "min_val": 1059.0, "max_val": 1074.0, "spread_pct": 1.5, "delta_vs_first_pct": 1.05},
                },
            }
        }
        payload["consumers"]["reflect-cpp-bench-json"] = {
            "status_b": "PASS (1/1)",
            "has_failure": False,
            "a": {"build_sec": 30.0, "tests_passed": 1, "object_count": 20, "golden_hashes": {}},
            "b": {"build_sec": 24.0, "tests_passed": 1, "object_count": 20, "golden_hashes": {}},
            "deltas": {"build_sec_pct": -20.0},
            "interleaved": {
                "meta": {"repeats": 3},
                "surgical_tus": [],
                "runtime_benchmarks": {
                    "reflect-cpp-bench-json": {
                        "BM_canada_reflect_cpp.real_time_ns": {
                            "A": {"median": 2_750_000.0, "n": 3, "min_val": 2_740_000.0, "max_val": 2_760_000.0, "spread_pct": 0.7},
                            "B": {"median": 2_625_000.0, "n": 3, "min_val": 2_615_000.0, "max_val": 2_635_000.0, "spread_pct": 0.8, "delta_vs_first_pct": -4.55},
                        },
                        "BM_parser_inlining_json<Record2, true>/100000.MB_s": {
                            "A": {"median": 1075.0, "n": 3, "min_val": 1070.0, "max_val": 1080.0, "spread_pct": 0.9},
                            "B": {"median": 1112.0, "n": 3, "min_val": 1108.0, "max_val": 1116.0, "spread_pct": 0.7, "delta_vs_first_pct": 3.44},
                        },
                    }
                },
            },
        }
        payload["consumers"]["consumer-runtime"] = {
            "status_b": "PASS (1/1)",
            "has_failure": False,
            "a": {"build_sec": 27.8, "tests_passed": 1, "object_count": 11, "golden_hashes": {"moqx_yaml_fnv1a": "abc", "schema_moqx_fnv1a": "111"}},
            "b": {"build_sec": 19.2, "tests_passed": 1, "object_count": 11, "golden_hashes": {"moqx_yaml_fnv1a": "abc", "schema_moqx_fnv1a": "222"}},
            "deltas": {"build_sec_pct": -30.9},
            "interleaved": {
                "meta": {"repeats": 5},
                "surgical_tus": [],
                "runtime_benchmarks": {
                    "consumer-runtime": {
                        "slang_config_schema_us": {
                            "A": {"median": 42.6, "n": 5, "min_val": 42.0, "max_val": 43.0, "spread_pct": 2.3},
                            "B": {"median": 10.3, "n": 5, "min_val": 10.2, "max_val": 10.5, "spread_pct": 2.9, "delta_vs_first_pct": -75.8},
                        },
                        "fanuc_rmi_json_write_us": {
                            "A": {"median": 1.54, "n": 5, "min_val": 1.50, "max_val": 1.58, "spread_pct": 5.2},
                            "B": {"median": 1.63, "n": 5, "min_val": 1.60, "max_val": 1.66, "spread_pct": 3.7, "delta_vs_first_pct": 5.8},
                        },
                    }
                },
            },
        }

        m = extract_dashboard_model(payload)
        self.assertEqual([r.name for r in m.runtime_rows], ["citm_write", "BM_canada", "Record2 (strict)"])
        self.assertFalse(m.runtime_rows[0].split_before)
        self.assertTrue(m.runtime_rows[1].split_before)  # dashed divider before official rows
        self.assertAlmostEqual(m.runtime_rows[1].val_a, 2.75, places=2)  # ns scaled to ms
        self.assertEqual([r.name for r in m.consumer_runtime_rows], ["slang_config_schema", "fanuc_rmi_write"])
        self.assertTrue(m.schema_checked)
        self.assertTrue(m.schema_changed)
        # Harness/benchmark targets sit below the dashed divider in Cold Clean Builds
        for bname in ("reflect-cpp-bench-json", "consumer-runtime"):
            row = next(r for r in m.build_rows if r.consumer == bname)
            self.assertTrue(row.is_synthetic)

        html_out = render_dashboard_html(payload)
        svg_out = render_dashboard_svg(payload, theme="dark")
        for out in (html_out, svg_out):
            self.assertIn("Real Consumer Runtime", out)
            self.assertIn("slang_config_schema", out)
            self.assertIn("fanuc_rmi_write", out)
            self.assertIn("BM_canada", out)
            self.assertIn("Record2 (strict)", out)
            self.assertIn("Main (N=5)", out)
            self.assertIn("Main (N=3)", out)
            self.assertLess(out.index("Single-TU Compile"), out.index("Real Consumer Runtime"))
            self.assertLess(out.index("Real Consumer Runtime"), out.index("JSON Runtime"))


if __name__ == "__main__":
    unittest.main()
