"""Standalone unit tests for `bssan` (zero imports from external harnesses)."""

from __future__ import annotations

import json
import math
import re
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest import mock

# Allow running directly from `bssan/` without editable install
_SRC = Path(__file__).resolve().parent.parent / "src"
if _SRC.is_dir() and str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

import bssan
from bssan.build import (
    analyze_ninja_log,
    classify_ninja_target,
    compare_build_reports,
    format_build_report,
    pack_interval_lanes,
    parse_ninja_log,
    parse_ninja_output_display,
    run_build_cli,
)
from bssan.cache import (
    DepHashCache,
    canonicalize_flags,
    compute_include_tree_hash,
)
from bssan.cli import BSSAN_GUIDE_TEXT, build_scan_parser, main as bssan_main
from bssan.core import (
    DEFAULT_BANNED_HEADERS,
    PRUNED_WALK_DIRS,
    SIMD_INTRINSIC_HEADERS,
    aggregate_cdb_header_flags,
    collect_headers,
    compute_cut_edge_ranking,
    extract_banned_match,
    extract_flags_from_cdb_entry,
    is_system_path,
    load_compile_commands,
    lookup_tu_compile_flags,
    make_default_namespace,
    parse_flag_matrix,
    print_report,
    resolve_header_root,
    run_pass1,
    run_pass2,
    run_pass3_tu,
    run_scan,
    run_what_if_drop,
    scan_headerbs_patterns,
    strip_matching_includes,
)
from bssan.diff import (
    compute_multi_diff,
    derive_labels,
    evaluate_diff_regressions,
    format_multi_diff_report,
    run_diff_cli,
)
from bssan.matrix import (
    SUITE_NAMES,
    format_matrix_report,
    generate_suite_tu,
    merge_matrix_reports,
    parse_compiler_specs,
    parse_ref_specs,
    parse_suite_selection,
    parse_tu_specs,
    run_matrix,
)
from bssan.svg import (
    SVG_THEMES,
    _shorten_cpp_symbol,
    render_build_svg,
    render_diff_svg,
    render_matrix_svg,
    render_trace_svg,
    write_svg_outputs,
)
from bssan.trace import (
    COMPILE_PRESETS,
    Colors,
    analyze_pass3_smells,
    analyze_trace_json,
    demangle_symbols,
    extract_parse_inst_be_ms,
    format_trace_ladder_report,
    format_trace_report,
    parse_time_output,
    parse_time_trace,
    resolve_preset_flags,
    run_subprocess_guarded,
    run_trace_ladder,
    strip_template_args,
)


def _assert_valid_svg(test: unittest.TestCase, svg_text: str) -> ET.Element:
    root = ET.fromstring(svg_text)
    test.assertTrue(root.tag.endswith("svg"))
    w = float(root.attrib["width"])
    h = float(root.attrib["height"])
    test.assertTrue(math.isfinite(w) and w > 100)
    test.assertTrue(math.isfinite(h) and h >= 120)
    vb = [float(x) for x in root.attrib["viewBox"].split()]
    test.assertEqual(len(vb), 4)
    test.assertTrue(all(math.isfinite(x) for x in vb))
    # Verify every numeric geometry attribute is finite (no NaN / Inf)
    for elem in root.iter():
        for attr in ("x", "y", "width", "height", "x1", "y1", "x2", "y2", "cx", "cy", "r"):
            if attr in elem.attrib:
                val = float(elem.attrib[attr])
                test.assertTrue(
                    math.isfinite(val),
                    f"Non-finite {attr}={elem.attrib[attr]!r} on <{elem.tag}>",
                )
    return root


class TestTraceIntervalStackAndBackend(unittest.TestCase):
    def test_interval_stack_self_and_nonrecursive_inclusive_math(self) -> None:
        # Outer A [0..1000us] -> B [100..600us] -> recursive B [200..400us], plus sibling C [700..900us]
        # Exact self times:
        #   inner B: 200us
        #   outer B: (500 - 200) = 300us -> total B self = 500us (count 2)
        #   C (EvaluateAsConstantExpr): 200us (count 1)
        #   A: (1000 - 500 - 200) = 300us (count 1)
        # Sum of self = 300 + 500 + 200 = 1000us (no double counting!)
        # Non-recursive inclusive:
        #   A: 1000us (outer 1), B: 500us (outer 1, NOT 500+200=700!), C: 200us (outer 1)
        trace_payload = {
            "traceEvents": [
                {"ph": "X", "name": "ExecuteCompiler", "ts": 0, "dur": 2000000},
                {"ph": "X", "name": "Frontend", "ts": 0, "dur": 1200000},
                {"ph": "X", "name": "Backend", "ts": 1200000, "dur": 800000},
                {"ph": "X", "name": "Total Source", "ts": 0, "dur": 300000},
                {"ph": "X", "name": "Total InstantiateClass", "ts": 0, "dur": 700000},
                {"ph": "X", "name": "Total EvaluateAsConstantExpr", "ts": 0, "dur": 200000},
                {"ph": "X", "name": "OptModule", "ts": 1200000, "dur": 500000},
                {"ph": "X", "name": "CodeGenPasses", "ts": 1700000, "dur": 300000},
                {
                    "ph": "X",
                    "name": "InstantiateClass",
                    "ts": 0,
                    "dur": 1000000,
                    "args": {"detail": "ns::Outer<int>"},
                },
                {
                    "ph": "X",
                    "name": "InstantiateClass",
                    "ts": 100000,
                    "dur": 500000,
                    "args": {"detail": "ns::Rec<1>"},
                },
                {
                    "ph": "X",
                    "name": "InstantiateClass",
                    "ts": 200000,
                    "dur": 200000,
                    "args": {"detail": "ns::Rec<0>"},
                },
                {
                    "ph": "X",
                    "name": "EvaluateAsConstantExpr",
                    "ts": 700000,
                    "dur": 200000,
                    "args": {"detail": "ns::eval_fn<int>"},
                },
                {
                    "ph": "X",
                    "name": "OptFunction",
                    "ts": 1250000,
                    "dur": 400000,
                    "args": {"detail": "_ZN2ns3fooIiEEvT_"},
                },
                {
                    "ph": "X",
                    "name": "OptFunction",
                    "ts": 1650000,
                    "dur": 100000,
                    "args": {"detail": "_ZN2ns3fooIdEEvT_"},
                },
                {
                    "ph": "X",
                    "name": "RunPass",
                    "ts": 1300000,
                    "dur": 250000,
                    "args": {"detail": "InstCombinePass"},
                },
                {
                    "ph": "X",
                    "name": "RunPass",
                    "ts": 1560000,
                    "dur": 50000,
                    "args": {"detail": "InstCombinePass"},
                },
                {
                    "ph": "X",
                    "name": "CodeGen Function",
                    "ts": 1050000,
                    "dur": 150000,
                    "args": {"detail": "ns::emit_body<int>()"},
                },
                {
                    "ph": "X",
                    "name": "Source",
                    "ts": 10,
                    "dur": 300000,
                    "args": {"detail": "include/foo.hpp"},
                },
            ]
        }

        with tempfile.TemporaryDirectory(prefix="bssan-test-") as td:
            tp = Path(td) / "t.json"
            tp.write_text(json.dumps(trace_payload), encoding="utf-8")
            parsed = parse_time_trace(tp, top_n=10, display_roots=[])

        # Backwards-compatible keys preserved
        self.assertEqual(parsed["totals_ms"]["ExecuteCompiler"], 2000.0)
        self.assertEqual(parsed["totals_ms"]["Total EvaluateAsConstantExpr"], 200.0)
        self.assertEqual(parsed["totals_ms"]["OptModule"], 500.0)
        self.assertEqual(parsed["totals_ms"]["CodeGenPasses"], 300.0)
        self.assertEqual(parsed["max_instantiation_depth"], 3)
        self.assertEqual(parsed["trace_instantiation_events"], 3)

        # Exclusive self-time check
        self_map = {
            (r["kind"], r["family"]): (r["count"], r["self_ms"])
            for r in parsed["top_families_by_self_time"]
        }
        self.assertEqual(self_map[("InstantiateClass", "ns::Rec<...>")], (2, 500.0))
        self.assertEqual(self_map[("InstantiateClass", "ns::Outer<...>")], (1, 300.0))
        self.assertEqual(
            self_map[("EvaluateAsConstantExpr", "ns::eval_fn<...>")], (1, 200.0)
        )

        # Non-recursive inclusive time check (Rec<1> + nested Rec<0> = 500ms, NOT 700ms)
        incl_map = {
            (r["kind"], r["family"]): (r["outer_count"], r["total_count"], r["inclusive_ms"])
            for r in parsed["top_families_by_inclusive_time"]
        }
        self.assertEqual(incl_map[("InstantiateClass", "ns::Outer<...>")], (1, 1, 1000.0))
        self.assertEqual(incl_map[("InstantiateClass", "ns::Rec<...>")], (1, 2, 500.0))
        self.assertEqual(
            incl_map[("EvaluateAsConstantExpr", "ns::eval_fn<...>")], (1, 1, 200.0)
        )

        # Backend OptFunction (demangled + grouped family) & RunPass & CodeGen Function
        self.assertEqual(len(parsed["top_opt_functions"]), 2)
        self.assertEqual(parsed["top_opt_functions"][0]["total_ms"], 400.0)
        # Both _ZN2ns3fooIiEEvT_ and _ZN2ns3fooIdEEvT_ demangle to void ns::foo<...>(...)
        self.assertGreaterEqual(len(parsed["top_opt_function_families"]), 1)
        top_opt_fam = parsed["top_opt_function_families"][0]
        if "ns::foo" in top_opt_fam["family"]:
            self.assertEqual(top_opt_fam["count"], 2)
            self.assertEqual(top_opt_fam["total_ms"], 500.0)

        self.assertEqual(parsed["top_run_passes"][0]["name"], "InstCombinePass")
        self.assertEqual(parsed["top_run_passes"][0]["count"], 2)
        self.assertEqual(parsed["top_run_passes"][0]["total_ms"], 300.0)
        self.assertEqual(parsed["top_run_passes"][0]["max_ms"], 250.0)
        self.assertEqual(parsed["top_codegen_functions"][0]["total_ms"], 150.0)
        self.assertEqual(parsed["top_parsed_headers"][0]["file"], "include/foo.hpp")

    def test_demangle_graceful_fallback_when_tool_absent(self) -> None:
        with mock.patch("bssan.trace.find_companion_tool", return_value=None):
            res = demangle_symbols(["_ZN2ns3fooIiEEvT_", "_Z3barv"])
        self.assertEqual(
            res, {"_ZN2ns3fooIiEEvT_": "_ZN2ns3fooIiEEvT_", "_Z3barv": "_Z3barv"}
        )

    def test_parse_time_output_gnu_and_bsd(self) -> None:
        gnu_txt = """\
\tCommand being timed: "clang++ -O2 -c a.cpp"
\tUser time (seconds): 1.45
\tSystem time (seconds): 0.22
\tElapsed (wall clock) time (h:mm:ss or m:ss): 0:01.73
\tMaximum resident set size (kbytes): 524288
"""
        g = parse_time_output(gnu_txt, kind="gnu")
        self.assertEqual(g["rss_mb"], 512.0)
        self.assertEqual(g["user_s"], 1.45)
        self.assertEqual(g["sys_s"], 0.22)
        self.assertEqual(g["wall_s"], 1.73)

        bsd_txt = """\
        2.15 real         1.90 user         0.20 sys
 268435456  maximum resident set size
"""
        b = parse_time_output(bsd_txt, kind="bsd")
        self.assertEqual(b["rss_mb"], 256.0)
        self.assertEqual(b["wall_s"], 2.15)
        self.assertEqual(b["user_s"], 1.90)
        self.assertEqual(b["sys_s"], 0.20)

    def test_compile_presets(self) -> None:
        self.assertEqual(resolve_preset_flags("default", "-O2"), ["-O2"])
        self.assertEqual(resolve_preset_flags("o3"), ["-O3", "-DNDEBUG"])
        self.assertIn("-mavx2", resolve_preset_flags("avx2"))
        asan = resolve_preset_flags("asan-ubsan")
        self.assertIn("-fsanitize=address,undefined", asan)
        self.assertIn("-g", asan)
        glt = resolve_preset_flags("glt-asan-ubsan")
        self.assertIn("-gline-tables-only", glt)
        self.assertIn("-fno-sanitize-recover=all", glt)
        with self.assertRaises(ValueError):
            resolve_preset_flags("nonexistent")


class TestPass3SmellDetectors(unittest.TestCase):
    def test_all_three_smell_detectors_trigger_and_stay_quiet_when_clean(self) -> None:
        trace_dirty = {
            "totals_ms": {"ExecuteCompiler": 1000.0, "Frontend": 300.0, "Backend": 700.0},
            "top_families_by_self_time": [
                {
                    "kind": "InstantiateClass",
                    "family": "rfl::json::DirectJsonReader<...>",
                    "count": 12,
                    "self_ms": 40.0,
                    "pct": 4.0,
                },
                {
                    "kind": "InstantiateFunction",
                    "family": "rfl::json::read_yyjson_fallback<...>",
                    "count": 18,
                    "self_ms": 65.0,
                    "pct": 6.5,
                },
                {
                    "kind": "InstantiateClass",
                    "family": "std::_Nth_type<...>",
                    "count": 450,
                    "self_ms": 80.0,
                    "pct": 8.0,
                },
            ],
            "top_opt_function_families": [
                {"family": "rfl::json::write<...>", "count": 40, "total_ms": 310.0, "pct": 31.0}
            ],
            "top_run_passes": [
                {"name": "SROAPass", "count": 500, "total_ms": 140.0, "max_ms": 20.0, "pct": 14.0}
            ],
        }
        obj_dirty = {"obj_bytes": 12 * 1024 * 1024, "sections": {".debug": 9 * 1024 * 1024}}

        smells = analyze_pass3_smells(trace=trace_dirty, obj=obj_dirty)
        ids = {s["id"] for s in smells}
        self.assertEqual(
            ids,
            {
                "dual-path-instantiation",
                "std-tuple-recursive-blowup",
                "backend-dominated-codegen",
            },
        )
        by_id = {s["id"]: s for s in smells}
        self.assertEqual(by_id["dual-path-instantiation"]["details"]["fallback_count"], 18)
        self.assertEqual(by_id["std-tuple-recursive-blowup"]["details"]["count"], 450)
        self.assertIn("SROAPass", by_id["backend-dominated-codegen"]["summary"])

        # Clean trace triggers zero smells
        trace_clean = {
            "totals_ms": {"ExecuteCompiler": 500.0, "Frontend": 350.0, "Backend": 150.0},
            "top_families_by_self_time": [
                {
                    "kind": "InstantiateClass",
                    "family": "rfl::json::DirectJsonReader<...>",
                    "count": 10,
                    "self_ms": 30.0,
                    "pct": 6.0,
                },
                {
                    "kind": "InstantiateClass",
                    "family": "std::_Nth_type<...>",
                    "count": 4,
                    "self_ms": 0.5,
                    "pct": 0.1,
                },
            ],
        }
        self.assertEqual(analyze_pass3_smells(trace=trace_clean, obj={"obj_bytes": 64000}), [])


class TestSimdDetectorsAndRootAlias(unittest.TestCase):
    def test_simd_headers_in_default_banned_and_pass2_static_check(self) -> None:
        for hdr in ("immintrin.h", "x86intrin.h", "emmintrin.h", "xmmintrin.h", "avxintrin.h", "arm_neon.h", "arm_sve.h"):
            self.assertIn(hdr, DEFAULT_BANNED_HEADERS)
            self.assertIn(hdr, SIMD_INTRINSIC_HEADERS)
            self.assertEqual(
                extract_banned_match(f"/opt/llvm/lib/clang/23/include/{hdr}", set(DEFAULT_BANNED_HEADERS)),
                hdr,
            )
            self.assertTrue(is_system_path(f"/custom/llvm/lib/clang/23/include/{hdr}", ["/repo/include"]))

        with tempfile.TemporaryDirectory(prefix="bssan-simd-") as td:
            h = Path(td) / "fast_vec.hpp"
            h.write_text(
                "#ifndef FAST_VEC_HPP\n#define FAST_VEC_HPP\n"
                "#include <immintrin.h>\n"
                "#include <arm_neon.h>\n"
                "inline int f() { return 1; }\n#endif\n",
                encoding="utf-8",
            )
            findings, _, _, _ = scan_headerbs_patterns(h, "fast_vec.hpp")
        simd_findings = [f for f in findings if f["check"] == "bssan:simd-intrinsics-in-header"]
        self.assertEqual(len(simd_findings), 2)
        self.assertEqual(simd_findings[0]["file"], "fast_vec.hpp")

    def test_root_alias_auto_detects_include_subdir(self) -> None:
        with tempfile.TemporaryDirectory(prefix="bssan-root-") as td:
            repo = Path(td) / "myrepo"
            inc = repo / "include"
            inc.mkdir(parents=True)
            (inc / "api.hpp").write_text("#pragma once\nint x();\n", encoding="utf-8")

            ap = build_scan_parser()
            args = ap.parse_args(["--root", str(repo), "--granularity", "50", "--preset", "o3"])
            self.assertEqual(args.header_root, repo)
            self.assertEqual(args.trace_granularity, 50)
            self.assertEqual(args.preset, "o3")
            self.assertEqual(resolve_header_root(args.header_root), inc.resolve())

            # Direct header dir without include/ stays itself
            self.assertEqual(resolve_header_root(inc), inc.resolve())


class TestWhatIfDropAndFlagMatrix(unittest.TestCase):
    def test_strip_matching_includes_resolves_relative_and_preserves_disk(self) -> None:
        with tempfile.TemporaryDirectory(prefix="bssan-wid-") as td:
            inc = Path(td) / "include"
            (inc / "mylib" / "sub").mkdir(parents=True)
            heavy = inc / "mylib" / "sub" / "heavy.hpp"
            heavy.write_text("#pragma once\n#include <sstream>\n#include <map>\ninline int h() { return 1; }\n", encoding="utf-8")
            light = inc / "mylib" / "sub" / "light.hpp"
            light.write_text("#pragma once\ninline int l() { return 2; }\n", encoding="utf-8")
            top = inc / "mylib" / "api.hpp"
            orig_text = (
                "#pragma once\n"
                '// #include "sub/heavy.hpp"\n'
                '#include "sub/heavy.hpp"\n'
                '#include "sub/light.hpp"\n'
            )
            top.write_text(orig_text, encoding="utf-8")

            stripped, dropped = strip_matching_includes(
                orig_text, ["mylib/sub/heavy.hpp"], header_path=top, header_root=inc
            )
            self.assertEqual(len(dropped), 1)
            self.assertEqual(dropped[0]["line"], 3)
            self.assertEqual(dropped[0]["resolved"], "mylib/sub/heavy.hpp")
            self.assertIn("[bssan what-if-drop]", stripped)

            # Live preprocess via clang++ if available
            res = run_what_if_drop(
                top, ["mylib/sub/heavy.hpp"], header_root=inc, include_dirs=[inc]
            )
            self.assertEqual(res["schema_version"], bssan.SCHEMA_VERSION)
            self.assertEqual(res["subcommand"], "what-if-drop")
            self.assertTrue(res["before_ok"])
            self.assertTrue(res["after_ok"])
            self.assertLess(res["pp_loc"]["after"], res["pp_loc"]["before"])
            self.assertIn("sstream", res["default_banned"]["eliminated"])
            self.assertIn("map", res["strict_banned"]["eliminated"])
            # Original file on disk untouched
            self.assertEqual(top.read_text(encoding="utf-8"), orig_text)

    def test_parse_flag_matrix(self) -> None:
        parsed = parse_flag_matrix("default,-mavx2,O3=-O3 -DNDEBUG")
        self.assertEqual(
            parsed,
            [
                ("default", []),
                ("-mavx2", ["-mavx2"]),
                ("O3", ["-O3", "-DNDEBUG"]),
            ],
        )


class TestMultiSnapshotDiff(unittest.TestCase):
    def _make_snap(
        self,
        pp_loc: int,
        banned: dict[str, list[str]],
        findings: list[dict],
        ast_bytes: int,
        cls_tpl: int,
        obj_bytes: int,
        rss_mb: float,
        fe_ms: float,
        be_ms: float,
    ) -> dict:
        return {
            "schema_version": 1,
            "pass1": {
                "headers": [
                    {
                        "header": "lib/json.hpp",
                        "pp_loc": pp_loc,
                        "banned": banned,
                        "banned_culprits": {k: v[-2] for k, v in banned.items() if len(v) >= 2},
                    },
                    {
                        "header": "lib/tiny.hpp",
                        "pp_loc": 500,
                        "banned": {},
                        "banned_culprits": {},
                    },
                ]
            },
            "pass2": {
                "total_findings": len(findings),
                "findings": findings,
            },
            "pass3": {
                "tus": [
                    {
                        "tu": "stress.cpp",
                        "ok": True,
                        "timing": {"rss_mb": rss_mb, "wall_s": (fe_ms + be_ms) / 1000.0},
                        "ast_stats": {
                            "ast_alloc_bytes": ast_bytes,
                            "class_tpl_specs": cls_tpl,
                            "template_spec_types": cls_tpl * 2,
                            "subst_tpl_parm_types": cls_tpl * 3,
                            "decls_total": 10000,
                            "stmts_total": 20000,
                            "max_cfg_blocks": 80,
                        },
                        "object": {
                            "obj_bytes": obj_bytes,
                            "sections": {".text": obj_bytes // 2, ".strtab": obj_bytes // 4},
                            "total_mangled_name_bytes": obj_bytes // 5,
                            "max_mangled_name_len": 320,
                        },
                        "trace": {
                            "max_instantiation_depth": 12,
                            "totals_ms": {"Frontend": fe_ms, "Backend": be_ms},
                        },
                    }
                ]
            },
        }

    def test_three_way_diff_and_filters(self) -> None:
        s0 = self._make_snap(
            20000,
            {"sstream": ["lib/json.hpp", "lib/fmt.hpp", "<sstream>"]},
            [
                {"file": "lib/fmt.hpp", "line": 10, "check": "bssan:stringstream-in-header", "message": "uses sstream"},
                {"header": "lib/old.hpp", "line": 5, "check": "clang:-Wshadow", "message": "shadowed"},
            ],
            40 * 1024 * 1024,
            2000,
            200 * 1024,
            400.0,
            600.0,
            400.0,
        )
        s1 = self._make_snap(
            14000,
            {},
            [
                {"file": "lib/old.hpp", "line": 7, "check": "clang:-Wshadow", "message": "shadowed"},
            ],
            30 * 1024 * 1024,
            1500,
            150 * 1024,
            320.0,
            450.0,
            300.0,
        )
        s2 = self._make_snap(
            16000,
            {"regex": ["lib/json.hpp", "lib/re.hpp", "<regex>"]},
            [
                {"file": "lib/old.hpp", "line": 7, "check": "clang:-Wshadow", "message": "shadowed"},
                {"file": "lib/re.hpp", "line": 2, "check": "bssan:simd-intrinsics-in-header", "message": "simd"},
            ],
            32 * 1024 * 1024,
            1600,
            160 * 1024,
            340.0,
            480.0,
            320.0,
        )

        diff = compute_multi_diff([s0, s1, s2], ["base", "mid", "cand"])
        self.assertEqual(diff["schema_version"], bssan.SCHEMA_VERSION)
        self.assertEqual(diff["subcommand"], "diff")
        self.assertEqual(len(diff["pass1"]["headers"]), 1)
        h0 = diff["pass1"]["headers"][0]
        self.assertEqual(h0["pp_loc"], [20000, 14000, 16000])
        self.assertEqual(h0["deltas"], [0, -6000, -4000])
        # Removed sstream in mid, newly introduced regex in cand with culprit chain
        self.assertIn("sstream", h0["removed_banned"][1])
        self.assertEqual(h0["new_banned"][2]["regex"], ["lib/json.hpp", "lib/re.hpp", "<regex>"])

        # Pass 2 normalized both "header" and "file" keys and matched line-shifted finding
        self.assertEqual(diff["pass2"]["comparisons"][0]["new_count"], 0)
        self.assertEqual(diff["pass2"]["comparisons"][0]["fixed_count"], 1)
        self.assertEqual(diff["pass2"]["comparisons"][1]["new_count"], 1)
        self.assertEqual(diff["pass2"]["comparisons"][1]["fixed_count"], 1)

        # Pass 3 includes all 16 tracked metrics
        p3m = diff["pass3"]["tus"][0]["metrics"]
        for expected_key in (
            "ast_alloc_bytes",
            "class_tpl_specs",
            "template_spec_types",
            "subst_tpl_parm_types",
            "decls_total",
            "stmts_total",
            "max_cfg_blocks",
            "max_instantiation_depth",
            "obj_bytes",
            "sec_text",
            "sec_strtab",
            "total_mangled_name_bytes",
            "max_mangled_name_len",
            "rss_mb",
            "fe_ms",
            "be_ms",
        ):
            self.assertIn(expected_key, p3m)

        # Filter tests
        filtered = compute_multi_diff(
            [s0, s2], ["base", "cand"], headers_filter=["*tiny*"], finding_filter=["simd"]
        )
        self.assertEqual([r["header"] for r in filtered["pass1"]["headers"]], ["lib/tiny.hpp"])
        self.assertEqual(len(filtered["pass2"]["new_findings"]), 1)
        self.assertEqual(len(filtered["pass2"]["fixed_findings"]), 0)

        # Markdown formatting
        md = format_multi_diff_report(diff, markdown=True)
        self.assertIn("## BSSan Multi-Snapshot Diff", md)
        self.assertIn("lib/json.hpp", md)
        self.assertIn("lib/re.hpp -> <regex>", md)

        # Label disambiguation
        self.assertEqual(
            derive_labels([Path("/tmp/a/report.json"), Path("/tmp/b/report.json")]),
            ["a/report", "b/report"],
        )


class TestMatrixHelpersAndSuiteGeneration(unittest.TestCase):
    def test_suite_generators_all_backends(self) -> None:
        for sname in SUITE_NAMES:
            for backend in ("generic", "rfl", "glaze"):
                code = generate_suite_tu(sname, backend=backend)
                self.assertTrue(len(code) > 20)
        # Generic suite with custom header
        g = generate_suite_tu("minimal", backend="generic", suite_header="mylib/api.hpp")
        self.assertIn("#include <mylib/api.hpp>", g)
        # Wide64 has 64 fields, wide128 has 128 fields
        self.assertEqual(len(re.findall(r"\bf_\d{3}\b", generate_suite_tu("wide64", backend="rfl"))), 64)
        self.assertEqual(len(re.findall(r"\bf_\d{3}\b", generate_suite_tu("wide128", backend="glaze"))), 128)
        # Medium has 16 realistic structs
        med = generate_suite_tu("medium", backend="rfl")
        self.assertEqual(len(re.findall(r"^struct\s+\w+\s*\{", med, re.M)), 16)

    def test_matrix_spec_parsers_and_formatting(self) -> None:
        self.assertEqual(
            parse_ref_specs(["main=origin/main,uq=origin/upstream-queue", "/tmp/local"]),
            [("main", "origin/main"), ("uq", "origin/upstream-queue"), ("local", "/tmp/local")],
        )
        self.assertEqual(
            parse_compiler_specs("clang++:-O2 -g,g++:-O3"),
            [("clang++:-O2 -g", "clang++", ["-O2", "-g"]), ("g++:-O3", "g++", ["-O3"])],
        )
        self.assertEqual(parse_suite_selection("all"), list(SUITE_NAMES))
        self.assertEqual(parse_suite_selection("none"), [])
        self.assertEqual(parse_tu_specs(["custom=/tmp/a.cpp"]), [("custom", Path("/tmp/a.cpp").resolve())])

        sample = {
            "schema_version": 1,
            "tool": "bssan",
            "subcommand": "matrix",
            "variants": [
                {"label": "main", "spec": "origin/main", "rev": "aaa11111", "backend": "rfl"},
                {"label": "cand", "spec": "origin/uq", "rev": "bbb22222", "backend": "rfl"},
            ],
            "compilers": ["clang++:-O2"],
            "tus": ["minimal"],
            "rows": [
                {
                    "tu": "minimal",
                    "variant": "main",
                    "compiler": "clang++:-O2",
                    "ok": True,
                    "wall_s": 1.0,
                    "rss_mb": 200.0,
                    "obj_bytes": 50000,
                    "sections": {".text": 20000, ".strtab": 10000},
                    "text_bytes": 20000,
                    "strtab_bytes": 10000,
                    "ast_alloc_bytes": 20 * 1024 * 1024,
                    "class_tpl_specs": 1000,
                    "template_spec_types": 2000,
                    "subst_tpl_parm_types": 3000,
                    "max_cfg_blocks": 40,
                    "max_instantiation_depth": 10,
                    "fe_ms": 700.0,
                    "be_ms": 300.0,
                    "delta_wall_pct": 0.0,
                    "delta_rss_pct": 0.0,
                    "delta_obj_pct": 0.0,
                },
                {
                    "tu": "minimal",
                    "variant": "cand",
                    "compiler": "clang++:-O2",
                    "ok": True,
                    "wall_s": 0.75,
                    "rss_mb": 160.0,
                    "obj_bytes": 40000,
                    "sections": {".text": 15000, ".strtab": 8000},
                    "text_bytes": 15000,
                    "strtab_bytes": 8000,
                    "ast_alloc_bytes": 15 * 1024 * 1024,
                    "class_tpl_specs": 750,
                    "template_spec_types": 1500,
                    "subst_tpl_parm_types": 2100,
                    "max_cfg_blocks": 30,
                    "max_instantiation_depth": 8,
                    "fe_ms": 500.0,
                    "be_ms": 250.0,
                    "delta_wall_pct": -25.0,
                    "delta_rss_pct": -20.0,
                    "delta_obj_pct": -20.0,
                },
            ],
        }
        md = format_matrix_report(sample, markdown=True)
        self.assertIn("-25.0%", md)
        self.assertIn("`clang++:-O2`", md)


class TestSvgVisualizations(unittest.TestCase):
    def test_matrix_svg_dark_light_and_empty(self) -> None:
        report = {
            "variants": [
                {"label": "main", "spec": "origin/main", "rev": "aaa991b5"},
                {"label": "uq", "spec": "origin/upstream-queue", "rev": "6eee181c"},
            ],
            "compilers": ["clang++:-O2"],
            "tus": ["minimal", "wide64"],
            "rows": [
                {
                    "tu": "minimal",
                    "variant": "main",
                    "compiler": "clang++:-O2",
                    "ok": True,
                    "wall_s": 1.2,
                    "rss_mb": 240.0,
                    "obj_bytes": 64000,
                    "sections": {".text": 20000, ".strtab": 12000, ".debug": 8000},
                    "fe_ms": 900.0,
                    "be_ms": 300.0,
                    "delta_wall_pct": 0.0,
                    "delta_rss_pct": 0.0,
                    "delta_obj_pct": 0.0,
                },
                {
                    "tu": "minimal",
                    "variant": "uq",
                    "compiler": "clang++:-O2",
                    "ok": True,
                    "wall_s": 0.9,
                    "rss_mb": 210.0,
                    "obj_bytes": 52000,
                    "sections": {".text": 18000, ".strtab": 9000, ".debug": 6000},
                    "fe_ms": 680.0,
                    "be_ms": 220.0,
                    "delta_wall_pct": -25.0,
                    "delta_rss_pct": -12.5,
                    "delta_obj_pct": -18.8,
                },
            ],
        }
        for th in ("dark", "light"):
            svg = render_matrix_svg(report, theme=th)
            _assert_valid_svg(self, svg)
            self.assertIn(SVG_THEMES[th]["bg"], svg)
            self.assertIn("Frontend", svg)

        # Empty matrix renders gracefully
        _assert_valid_svg(self, render_matrix_svg({"variants": [], "rows": []}, theme="dark"))

    def test_trace_svg_single_before_after_and_empty(self) -> None:
        before = {
            "label": "wide.cpp [main]",
            "timing": {"wall_s": 2.0, "rss_mb": 420.0},
            "ast_stats": {"ast_alloc_bytes": 50 * 1024 * 1024, "class_tpl_specs": 2500},
            "object": {"obj_bytes": 300 * 1024},
            "trace": {
                "totals_ms": {
                    "ExecuteCompiler": 2000.0,
                    "Frontend": 1200.0,
                    "Backend": 800.0,
                    "Total Source": 300.0,
                    "Total InstantiateClass": 500.0,
                    "Total InstantiateFunction": 250.0,
                    "Total EvaluateAsConstantExpr": 80.0,
                    "Total CodeGen Function": 70.0,
                    "OptModule": 500.0,
                    "CodeGenPasses": 300.0,
                },
                "top_families_by_self_time": [
                    {"kind": "InstantiateClass", "family": "std::_Nth_type<...>", "count": 500, "self_ms": 220.0, "pct": 11.0},
                    {"kind": "InstantiateClass", "family": "ns::Parser<...>", "count": 40, "self_ms": 140.0, "pct": 7.0},
                ],
                "top_opt_function_families": [
                    {"family": "ns::write<...>", "count": 20, "total_ms": 260.0, "pct": 13.0}
                ],
                "top_run_passes": [
                    {"name": "InstCombinePass", "count": 300, "total_ms": 120.0, "max_ms": 15.0, "pct": 6.0}
                ],
            },
            "smells": [{"id": "std-tuple-recursive-blowup", "summary": "tuple blowup"}],
        }
        after = {
            "label": "wide.cpp [uq]",
            "timing": {"wall_s": 1.3, "rss_mb": 310.0},
            "ast_stats": {"ast_alloc_bytes": 34 * 1024 * 1024, "class_tpl_specs": 1600},
            "object": {"obj_bytes": 210 * 1024},
            "trace": {
                "totals_ms": {
                    "ExecuteCompiler": 1300.0,
                    "Frontend": 750.0,
                    "Backend": 550.0,
                    "Total Source": 250.0,
                    "Total InstantiateClass": 260.0,
                    "Total InstantiateFunction": 140.0,
                    "Total EvaluateAsRValue": 40.0,
                    "Total CodeGen Function": 60.0,
                    "OptModule": 350.0,
                    "CodeGenPasses": 200.0,
                },
                "top_families_by_self_time": [
                    {"kind": "InstantiateClass", "family": "ns::Parser<...>", "count": 40, "self_ms": 110.0, "pct": 8.5},
                ],
                "top_opt_function_families": [
                    {"family": "ns::write<...>", "count": 20, "total_ms": 180.0, "pct": 13.8}
                ],
                "top_run_passes": [
                    {"name": "InstCombinePass", "count": 250, "total_ms": 90.0, "max_ms": 12.0, "pct": 6.9}
                ],
            },
            "smells": [],
        }
        for th in ("dark", "light"):
            svg_single = render_trace_svg(after, theme=th)
            _assert_valid_svg(self, svg_single)
            self.assertIn("Slowest C++ Templates (Frontend)", svg_single)
            self.assertIn("Slowest Optimizer Sinks (LLVM Backend)", svg_single)
            svg_vs = render_trace_svg(after, before=before, theme=th)
            _assert_valid_svg(self, svg_vs)
            self.assertIn("FIXED: std::_Nth_type", svg_vs)
            self.assertIn("Before", svg_vs)
            self.assertIn("After", svg_vs)
            # Eliminated std::_Nth_type row MUST remain visible in union Before->After chart!
            self.assertIn("std::_Nth_type", svg_vs)
            self.assertIn("220\u21920 ms", svg_vs)
            # Phase legend has clean names only (no inline X->Yms clutter)
            self.assertNotIn("Source 300\u2192250ms", svg_vs)
            self.assertNotIn("[Opt] ", svg_vs)

        # Smart C++ symbol shortener keeps Class::method intact
        self.assertEqual(
            _shorten_cpp_symbol("void acme::parsing::WidgetParser<...>::build_object(...)"),
            "WidgetParser::build_object",
        )
        self.assertEqual(
            _shorten_cpp_symbol("unsigned long acme::internal::FastWriter<...>::write_val(...) const"),
            "FastWriter::write_val",
        )
        self.assertEqual(_shorten_cpp_symbol("InstCombinePass"), "InstCombinePass")

        # Empty trace
        _assert_valid_svg(self, render_trace_svg({"label": "empty", "trace": {}}, theme="light"))

    def test_diff_svg_tornado_dag_and_theme_both(self) -> None:
        s0 = {
            "pass1": {
                "headers": [
                    {
                        "header": "lib/a.hpp",
                        "pp_loc": 12000,
                        "banned": {"sstream": ["lib/a.hpp", "lib/util.hpp", "<sstream>"]},
                        "banned_culprits": {"sstream": "lib/util.hpp"},
                    },
                    {
                        "header": "lib/b.hpp",
                        "pp_loc": 10000,
                        "banned": {"iostream": ["lib/b.hpp", "lib/log.hpp", "<iostream>"]},
                        "banned_culprits": {"iostream": "lib/log.hpp"},
                    },
                ]
            },
            "pass2": {"total_findings": 1, "findings": []},
            "pass3": {
                "tus": [
                    {
                        "tu": "t.cpp",
                        "ok": True,
                        "timing": {"rss_mb": 300.0},
                        "ast_stats": {"ast_alloc_bytes": 30 * 1024 * 1024, "class_tpl_specs": 1000},
                        "object": {"obj_bytes": 100 * 1024, "sections": {".text": 50 * 1024, ".strtab": 20 * 1024}},
                        "trace": {"max_instantiation_depth": 10, "totals_ms": {"Frontend": 500.0, "Backend": 250.0}},
                    }
                ]
            },
        }
        s1 = {
            "pass1": {
                "headers": [
                    {
                        "header": "lib/a.hpp",
                        "pp_loc": 8000,
                        "banned": {},
                        "banned_culprits": {},
                    },
                    {
                        "header": "lib/b.hpp",
                        "pp_loc": 11500,
                        "banned": {
                            "iostream": ["lib/b.hpp", "lib/log.hpp", "<iostream>"],
                            "immintrin.h": ["lib/b.hpp", "lib/simd.hpp", "<immintrin.h>"],
                        },
                        "banned_culprits": {"iostream": "lib/log.hpp", "immintrin.h": "lib/simd.hpp"},
                    },
                ]
            },
            "pass2": {"total_findings": 0, "findings": []},
            "pass3": {
                "tus": [
                    {
                        "tu": "t.cpp",
                        "ok": True,
                        "timing": {"rss_mb": 250.0},
                        "ast_stats": {"ast_alloc_bytes": 24 * 1024 * 1024, "class_tpl_specs": 800},
                        "object": {"obj_bytes": 80 * 1024, "sections": {".text": 40 * 1024, ".strtab": 16 * 1024}},
                        "trace": {"max_instantiation_depth": 8, "totals_ms": {"Frontend": 400.0, "Backend": 200.0}},
                    }
                ]
            },
        }
        diff = compute_multi_diff([s0, s1], ["before", "after"])
        for th in ("dark", "light"):
            svg = render_diff_svg(diff, snapshots=[s0, s1], theme=th)
            _assert_valid_svg(self, svg)
            self.assertIn("Delta Tornado", svg)
            self.assertIn("Heavy Stdlib / SIMD Poison", svg)
            self.assertIn("lib/util.hpp", svg)
            self.assertIn("&lt;immintrin.h&gt;", svg)
            self.assertIn("ELIMINATED", svg)
            self.assertNotIn("more header(s)", svg)
            self.assertNotIn("<marker", svg)

        # Clean empty diff
        clean_diff = compute_multi_diff([{"pass1": {"headers": []}}, {"pass1": {"headers": []}}], ["a", "b"])
        _assert_valid_svg(self, render_diff_svg(clean_diff, snapshots=[{}, {}], theme="dark"))

        # write_svg_outputs with theme="both" produces <stem>-dark.svg and <stem>-light.svg
        with tempfile.TemporaryDirectory(prefix="bssan-svg-out-") as td:
            out = Path(td) / "card.svg"
            written = write_svg_outputs(out, "both", lambda th: render_diff_svg(diff, snapshots=[s0, s1], theme=th))
            self.assertEqual([p.name for p in written], ["card-dark.svg", "card-light.svg"])
            for p in written:
                self.assertTrue(p.is_file())
                _assert_valid_svg(self, p.read_text(encoding="utf-8"))


class TestStandaloneCliSmoke(unittest.TestCase):
    def test_bssan_trace_json_cli_and_diff_cli(self) -> None:
        with tempfile.TemporaryDirectory(prefix="bssan-cli-") as td:
            tpath = Path(td) / "sample.json"
            tpath.write_text(
                json.dumps(
                    {
                        "traceEvents": [
                            {"ph": "X", "name": "ExecuteCompiler", "ts": 0, "dur": 500000},
                            {"ph": "X", "name": "Frontend", "ts": 0, "dur": 300000},
                            {"ph": "X", "name": "Backend", "ts": 300000, "dur": 200000},
                            {
                                "ph": "X",
                                "name": "InstantiateClass",
                                "ts": 1000,
                                "dur": 100000,
                                "args": {"detail": "demo::Foo<int>"},
                            },
                        ]
                    }
                ),
                encoding="utf-8",
            )
            out_json = Path(td) / "trace_out.json"
            out_svg = Path(td) / "trace_out.svg"
            rc = bssan_main(["trace", str(tpath), "--json", str(out_json), "--svg", str(out_svg), "--no-color"])
            self.assertEqual(rc, 0)
            data = json.loads(out_json.read_text(encoding="utf-8"))
            self.assertEqual(data["schema_version"], 1)
            self.assertEqual(data["subcommand"], "trace")
            _assert_valid_svg(self, out_svg.read_text(encoding="utf-8"))

            # Diff CLI with 2 snapshots + --theme both
            a = Path(td) / "a.json"
            b = Path(td) / "b.json"
            a.write_text(json.dumps({"pass1": {"headers": [{"header": "x.hpp", "pp_loc": 1000, "banned": {}, "banned_culprits": {}}]}}), encoding="utf-8")
            b.write_text(json.dumps({"pass1": {"headers": [{"header": "x.hpp", "pp_loc": 800, "banned": {}, "banned_culprits": {}}]}}), encoding="utf-8")
            d_svg = Path(td) / "diff.svg"
            d_json = Path(td) / "diff.json"
            rc2 = run_diff_cli([str(a), str(b), "--json", str(d_json), "--svg", str(d_svg), "--theme", "both", "--no-color"])
            self.assertEqual(rc2, 0)
            self.assertEqual(json.loads(d_json.read_text(encoding="utf-8"))["schema_version"], 1)
            self.assertTrue((Path(td) / "diff-dark.svg").is_file())
            self.assertTrue((Path(td) / "diff-light.svg").is_file())


class TestWave2Features(unittest.TestCase):
    def test_new_smells_max_cfg_cliff_and_lambda_pack_explosion(self) -> None:
        # 1. max-cfg-cliff (> 500 blocks) + lambda-pack-explosion (> 50x closure ::operator())
        events = [
            {"ph": "X", "name": "ExecuteCompiler", "ts": 0, "dur": 400000},
            {"ph": "X", "name": "Frontend", "ts": 0, "dur": 300000},
            {"ph": "X", "name": "Backend", "ts": 300000, "dur": 100000},
        ]
        for i in range(64):
            events.append(
                {
                    "ph": "X",
                    "name": "InstantiateFunction",
                    "ts": 1000 + i * 200,
                    "dur": 150,
                    "args": {
                        "detail": f"ns::for_each()::(lambda at a.cpp:10)::operator()<{i}>"
                    },
                }
            )
        with tempfile.TemporaryDirectory(prefix="bssan-w2-smells-") as td:
            tp = Path(td) / "t.json"
            tp.write_text(json.dumps({"traceEvents": events}), encoding="utf-8")
            tr = parse_time_trace(tp, top_n=8, display_roots=[])

        smells = analyze_pass3_smells(
            trace=tr, obj={"obj_bytes": 10000}, ast_stats={"max_cfg_blocks": 612}
        )
        by_id = {s["id"]: s for s in smells}
        self.assertIn("max-cfg-cliff", by_id)
        self.assertEqual(by_id["max-cfg-cliff"]["details"]["max_cfg_blocks"], 612)
        self.assertIn("lambda-pack-explosion", by_id)
        self.assertEqual(by_id["lambda-pack-explosion"]["details"]["total_count"], 64)

        # Quiet when <= 500 CFG and <= 50 lambda instantiations
        self.assertEqual(
            analyze_pass3_smells(
                trace={
                    "totals_ms": {"ExecuteCompiler": 100.0, "Frontend": 70.0, "Backend": 30.0},
                    "top_families_by_count": [
                        {"kind": "InstantiateFunction", "family": "ns::(...)::operator(...)<...>", "count": 50, "self_ms": 5.0}
                    ],
                },
                ast_stats={"max_cfg_blocks": 500},
            ),
            [],
        )

    def test_process_group_timeout_watchdog(self) -> None:
        # Subshell spawns a background sleeper; process-group kill must terminate cleanly without hanging
        out = run_subprocess_guarded(
            ["sh", "-c", "sleep 30 & wait"],
            timeout_s=0.25,
        )
        self.assertTrue(out.timed_out)
        self.assertEqual(out.returncode, -1)
        self.assertIn("TimeoutError", out.stderr)

        # timeout_s=0 disables timeout
        ok = run_subprocess_guarded(["sh", "-c", "echo ok"], timeout_s=0)
        self.assertFalse(ok.timed_out)
        self.assertEqual(ok.returncode, 0)
        self.assertEqual(ok.stdout.strip(), "ok")

    def test_matrix_preflight_checkpoint_and_merge_only(self) -> None:
        with tempfile.TemporaryDirectory(prefix="bssan-w2-mat-") as td:
            root = Path(td)
            good1 = root / "v1"
            (good1 / "include").mkdir(parents=True)
            (good1 / "include" / "lib.hpp").write_text("#pragma once\ninline int v() { return 1; }\n", encoding="utf-8")

            good2 = root / "v2"
            (good2 / "include").mkdir(parents=True)
            (good2 / "include" / "lib.hpp").write_text("#pragma once\ninline int v() { return 2; }\n", encoding="utf-8")

            broken = root / "broken"
            (broken / "include").mkdir(parents=True)
            (broken / "include" / "lib.hpp").write_text("#pragma once\nTHIS IS INVALID C++ @@@;\n", encoding="utf-8")

            # 1. Fail-fast preflight catches broken variant immediately before full matrix
            pf_rep = run_matrix(
                ref_specs=[("v1", str(good1)), ("broken", str(broken))],
                compiler_specs=[("clang++:-O2", "clang++", ["-O2"])],
                suites=["minimal"],
                custom_tus=[],
                suite_kind="generic",
                suite_header="lib.hpp",
                collect_stats=False,
                preflight=True,
            )
            self.assertTrue(pf_rep["preflight_failed"])
            self.assertEqual(pf_rep["rows"], [])
            pf_map = {p["variant"]: p["ok"] for p in pf_rep["preflight"]}
            self.assertTrue(pf_map["v1"])
            self.assertFalse(pf_map["broken"])

            # 2. Checkpoint + --only + --merge workflow
            ckpt = root / "matrix.json"
            rep1 = run_matrix(
                ref_specs=[("v1", str(good1))],
                compiler_specs=[("clang++:-O2", "clang++", ["-O2"])],
                suites=["minimal"],
                custom_tus=[],
                suite_kind="generic",
                suite_header="lib.hpp",
                collect_stats=False,
                checkpoint_path=ckpt,
            )
            self.assertTrue(ckpt.is_file())
            self.assertEqual(len(rep1["rows"]), 1)

            # Re-run ONLY v2 and merge into existing matrix.json
            rep_merged = run_matrix(
                ref_specs=[("v1", str(good1)), ("v2", str(good2))],
                compiler_specs=[("clang++:-O2", "clang++", ["-O2"])],
                suites=["minimal"],
                custom_tus=[],
                suite_kind="generic",
                suite_header="lib.hpp",
                collect_stats=False,
                only_variants={"v2"},
                existing_report=json.loads(ckpt.read_text(encoding="utf-8")),
                checkpoint_path=ckpt,
            )
            self.assertEqual([v["label"] for v in rep_merged["variants"]], ["v1", "v2"])
            self.assertEqual(len(rep_merged["rows"]), 2)
            by_v = {r["variant"]: r for r in rep_merged["rows"]}
            self.assertTrue(by_v["v1"]["ok"])
            self.assertTrue(by_v["v2"]["ok"])
            self.assertEqual(by_v["v1"]["delta_wall_pct"], 0.0)
            self.assertIsNotNone(by_v["v2"]["delta_wall_pct"])

            # Pure unit test for merge_matrix_reports
            m = merge_matrix_reports(
                {
                    "variants": [{"label": "a", "spec": "a", "rev": "1"}],
                    "compilers": ["clang++:-O2"],
                    "tus": ["minimal"],
                    "rows": [{"compiler": "clang++:-O2", "tu": "minimal", "variant": "a", "ok": True, "wall_s": 2.0, "rss_mb": 100.0, "obj_bytes": 1000}],
                },
                {
                    "variants": [{"label": "b", "spec": "b", "rev": "2"}],
                    "compilers": ["clang++:-O2"],
                    "tus": ["minimal"],
                    "rows": [{"compiler": "clang++:-O2", "tu": "minimal", "variant": "b", "ok": True, "wall_s": 1.0, "rss_mb": 80.0, "obj_bytes": 500}],
                },
            )
            self.assertEqual(m["rows"][1]["delta_wall_pct"], -50.0)
            self.assertEqual(m["rows"][1]["delta_rss_pct"], -20.0)
            self.assertEqual(m["rows"][1]["delta_obj_pct"], -50.0)

    def test_trace_ladder_and_stdin_and_guide_and_scan_json_stdout(self) -> None:
        with tempfile.TemporaryDirectory(prefix="bssan-w2-trace-") as td:
            tu = Path(td) / "tiny.cpp"
            tu.write_text("int add(int a, int b) { return a + b; }\n", encoding="utf-8")

            # 1. trace --ladder runs all 4 rungs
            ladder = run_trace_ladder(tu, granularity=100)
            self.assertEqual(ladder["schema_version"], 1)
            self.assertEqual(ladder["mode"], "ladder")
            self.assertEqual(len(ladder["rungs"]), 4)
            self.assertTrue(ladder["ok"])
            self.assertEqual(
                [r["rung"] for r in ladder["rungs"]],
                ["O2", "O2+san (no -g)", "O2+gline+san", "O2+g+san"],
            )
            md = format_trace_ladder_report(ladder, markdown=True)
            self.assertIn("O2+gline+san", md)
            self.assertIn(".debug", md)

            # 2. bssan trace - (stdin TU)
            import contextlib
            import io

            buf = io.StringIO()
            fake_stdin = io.StringIO("int mul(int x) { return x * 3; }\n")
            with mock.patch.object(sys, "stdin", fake_stdin), contextlib.redirect_stdout(buf):
                rc = bssan_main(["trace", "-", "--json", "-"])
            self.assertEqual(rc, 0)
            tr_data = json.loads(buf.getvalue())
            self.assertTrue(tr_data["ok"])
            self.assertEqual(tr_data["label"], "<stdin>")
            p_ms, i_ms, b_ms = extract_parse_inst_be_ms(tr_data["trace"])
            self.assertIsNotNone(b_ms)
            txt = format_trace_report(tr_data)
            self.assertIn("Parse / Inst / BE", txt)

            # 3. bssan scan --json - (stdout JSON)
            inc = Path(td) / "inc"
            inc.mkdir()
            long_name = "very_long_subdirectory_name_exceeding_forty_four_chars_header.hpp"
            (inc / long_name).write_text("#pragma once\ninline int ok() { return 0; }\n", encoding="utf-8")
            buf2 = io.StringIO()
            with contextlib.redirect_stdout(buf2):
                rc2 = bssan_main([str(inc), "--passes", "includes", "--no-tidy", "--json", "-"])
            self.assertEqual(rc2, 0)
            scan_data = json.loads(buf2.getvalue())
            self.assertEqual(scan_data["schema_version"], 1)
            self.assertEqual(scan_data["pass1"]["headers"][0]["header"], long_name)

            # Verify print_report does NOT truncate long header names at 44 chars
            buf_rep = io.StringIO()
            ns = make_default_namespace(no_color=True)
            with contextlib.redirect_stdout(buf_rep):
                print_report(scan_data, None, [], ns, Colors(False))
            self.assertIn(long_name, buf_rep.getvalue())

            # 4. bssan guide
            buf_g = io.StringIO()
            with contextlib.redirect_stdout(buf_g):
                rc_g = bssan_main(["guide"])
            self.assertEqual(rc_g, 0)
            self.assertEqual(buf_g.getvalue(), BSSAN_GUIDE_TEXT)
            self.assertIn("what-if-drop", buf_g.getvalue())

    def test_diff_fail_on_regressions_and_max_cfg_cliff_alert(self) -> None:
        base = {
            "pass1": {"headers": [{"header": "a.hpp", "pp_loc": 1000, "banned": {}, "banned_culprits": {}}]},
            "pass2": {"total_findings": 0, "findings": []},
            "pass3": {
                "tus": [
                    {
                        "tu": "u.cpp",
                        "ok": True,
                        "ast_stats": {"ast_alloc_bytes": 10_000_000, "class_tpl_specs": 100, "max_cfg_blocks": 100},
                        "object": {"obj_bytes": 10_000, "sections": {}},
                        "trace": {"max_instantiation_depth": 5, "totals_ms": {"Frontend": 100.0, "Backend": 50.0}},
                    }
                ]
            },
        }
        regressed = {
            "pass1": {
                "headers": [
                    {
                        "header": "a.hpp",
                        "pp_loc": 1200,
                        "banned": {"sstream": ["a.hpp", "<sstream>"]},
                        "banned_culprits": {"sstream": "a.hpp"},
                    }
                ]
            },
            "pass2": {
                "total_findings": 1,
                "findings": [{"file": "a.hpp", "line": 3, "check": "bssan:stringstream-in-header", "message": "bad"}],
            },
            "pass3": {
                "tus": [
                    {
                        "tu": "u.cpp",
                        "ok": True,
                        "ast_stats": {"ast_alloc_bytes": 12_000_000, "class_tpl_specs": 130, "max_cfg_blocks": 250},
                        "object": {"obj_bytes": 15_000, "sections": {}},
                        "trace": {"max_instantiation_depth": 5, "totals_ms": {"Frontend": 100.0, "Backend": 50.0}},
                    }
                ]
            },
        }
        diff = compute_multi_diff([base, regressed], ["base", "cand"])
        self.assertEqual(len(diff["pass3"]["alerts"]), 1)
        self.assertEqual(diff["pass3"]["alerts"][0]["id"], "max-cfg-cliff")
        regs = evaluate_diff_regressions(diff, max_regression_pct=5.0)
        self.assertTrue(any("Pass 1" in r and "pp_loc" in r for r in regs))
        self.assertTrue(any("newly pulls banned" in r for r in regs))
        self.assertTrue(any("Pass 2" in r for r in regs))
        self.assertTrue(any("MaxCFG cliff" in r for r in regs))

        with tempfile.TemporaryDirectory(prefix="bssan-w2-diffgate-") as td:
            p0 = Path(td) / "base.json"
            p1 = Path(td) / "cand.json"
            p0.write_text(json.dumps(base), encoding="utf-8")
            p1.write_text(json.dumps(regressed), encoding="utf-8")
            rc_fail = run_diff_cli([str(p0), str(p1), "--fail-on-regressions", "--no-color"])
            self.assertEqual(rc_fail, 1)
            rc_ok = run_diff_cli([str(p0), str(p0), "--fail-on-regressions", "--no-color"])
            self.assertEqual(rc_ok, 0)

    def test_compile_commands_ingestion(self) -> None:
        with tempfile.TemporaryDirectory(prefix="bssan-w2-cdb-") as td:
            root = Path(td)
            inc = root / "custom_inc"
            sys_inc = root / "sys_inc"
            build = root / "build"
            inc.mkdir()
            sys_inc.mkdir()
            build.mkdir()
            (inc / "cfg.hpp").write_text("#pragma once\n#ifndef FROM_CDB\n#error missing define\n#endif\ninline int cfg_val() { return FROM_CDB; }\n", encoding="utf-8")
            tu = root / "app.cpp"
            tu.write_text('#include "cfg.hpp"\nint run_app() { return cfg_val(); }\n', encoding="utf-8")

            cdb_entries = [
                {
                    "directory": str(build),
                    "file": str(tu),
                    "command": f"ccache clang++ -std=c++20 -I../custom_inc -isystem ../sys_inc -DFROM_CDB=42 -O2 -c {tu} -o app.o",
                }
            ]
            (build / "compile_commands.json").write_text(json.dumps(cdb_entries), encoding="utf-8")

            cdb = load_compile_commands(build)
            ent = lookup_tu_compile_flags(cdb, tu)
            self.assertIsNotNone(ent)
            assert ent is not None
            self.assertEqual(ent["std"], "c++20")
            self.assertIn(inc.resolve(), ent["include_dirs"])
            self.assertIn(sys_inc.resolve(), ent["isystem_dirs"])
            self.assertIn("FROM_CDB=42", ent["defines"])

            agg = aggregate_cdb_header_flags(cdb)
            self.assertIn(inc.resolve(), agg["include_dirs"])
            self.assertIn("FROM_CDB=42", agg["defines"])

            # End-to-end live scan using -p build/ without passing -I or -D manually!
            import contextlib
            import io

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = bssan_main(
                    [
                        "--header-root",
                        str(inc),
                        "-p",
                        str(build),
                        "--tu",
                        str(tu),
                        "--passes",
                        "includes,stats",
                        "--no-tidy",
                        "--json",
                        "-",
                    ]
                )
            self.assertEqual(rc, 0)
            rep = json.loads(buf.getvalue())
            self.assertEqual(rep["pass1"]["preprocess_failures"], 0)
            self.assertEqual(rep["pass3"]["compile_failures"], 0)

    def test_pass1_zero_extra_compile_cut_edge_dominator_ranking(self) -> None:
        # Graph:
        #   pub1.hpp, pub2.hpp, pub3.hpp -> mid.hpp -> heavy_nonbanned.hpp (includes <algorithm>, <vector>)
        #   pub1.hpp also -> shared.hpp; mid.hpp also -> shared.hpp (shared.hpp is NOT exclusively dominated!)
        with tempfile.TemporaryDirectory(prefix="bssan-w2-dag-") as td:
            inc = Path(td) / "include"
            inc.mkdir()
            (inc / "shared.hpp").write_text("#pragma once\ninline int sh() { return 1; }\n", encoding="utf-8")
            (inc / "heavy.hpp").write_text("#pragma once\n#include <algorithm>\n#include <vector>\ninline int hv() { return 2; }\n", encoding="utf-8")
            (inc / "mid.hpp").write_text('#pragma once\n#include "heavy.hpp"\n#include "shared.hpp"\ninline int md() { return hv() + sh(); }\n', encoding="utf-8")
            for idx in range(1, 4):
                (inc / f"pub{idx}.hpp").write_text(f'#pragma once\n#include "mid.hpp"\n#include "shared.hpp"\ninline int p{idx}() {{ return md(); }}\n', encoding="utf-8")

            headers = sorted(inc.glob("*.hpp"))
            ns = make_default_namespace(header_root=inc, includes=[str(inc)], jobs=2)
            p1 = run_pass1(headers, ns, ["-std=c++20", f"-I{inc}"], [inc], [inc])
            cut_edges = p1.get("top_cut_edges") or []
            self.assertGreater(len(cut_edges), 0)
            # mid.hpp -> heavy.hpp has fan-in=4 (mid + pub1..3) and frees heavy.hpp + <algorithm>/<vector>
            top_pair = (cut_edges[0]["from_header"], cut_edges[0]["to_header"])
            self.assertIn(top_pair, {("mid.hpp", "heavy.hpp"), ("heavy.hpp", "<algorithm>"), ("heavy.hpp", "<vector>")})
            mid_heavy = [e for e in cut_edges if e["from_header"] == "mid.hpp" and e["to_header"] == "heavy.hpp"]
            self.assertEqual(len(mid_heavy), 1)
            self.assertEqual(mid_heavy[0]["consumer_fan_in"], 4)
            self.assertGreater(mid_heavy[0]["freed_includes"], 5)
            self.assertGreater(mid_heavy[0]["est_freed_pp_loc"], 1000)


class TestV1FootgunFixes(unittest.TestCase):
    def test_matrix_generic_without_suite_header_fails_fast_exit_2(self) -> None:
        import contextlib
        import io

        with tempfile.TemporaryDirectory(prefix="bssan-fg-mat-") as td:
            repo = Path(td) / "repo"
            (repo / "include").mkdir(parents=True)
            (repo / "include" / "api.hpp").write_text("#pragma once\nint ok();\n", encoding="utf-8")

            err_buf = io.StringIO()
            with contextlib.redirect_stderr(err_buf):
                rc = bssan_main(["matrix", "--refs", f"a={repo}", "--suite", "minimal"])
            self.assertEqual(rc, 2)
            err_txt = err_buf.getvalue()
            self.assertIn("--suite-header", err_txt)
            self.assertIn("--suite none", err_txt)
            self.assertIn("--suite-kind rfl", err_txt)

            with self.assertRaises(ValueError):
                run_matrix(
                    ref_specs=[("a", str(repo))],
                    compiler_specs=[("clang++:-O2", "clang++", ["-O2"])],
                    suites=["minimal"],
                    custom_tus=[],
                    suite_kind="generic",
                    suite_header=None,
                )

    def test_zero_matched_headers_exits_2_and_never_passes(self) -> None:
        import contextlib
        import io

        with tempfile.TemporaryDirectory(prefix="bssan-fg-zero-") as td:
            inc = Path(td) / "include"
            inc.mkdir()
            (inc / "real.hpp").write_text("#pragma once\nint x();\n", encoding="utf-8")

            out_buf = io.StringIO()
            err_buf = io.StringIO()
            with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
                rc = bssan_main([str(td), "--headers", "nonexistent_hdr.hpp", "--no-color"])
            self.assertEqual(rc, 2)
            self.assertNotIn("VERDICT: PASS", out_buf.getvalue())
            self.assertIn("matched 0 files", err_buf.getvalue())

    def test_quick_without_positional_target_auto_discovers_cwd_and_caps_pass3(self) -> None:
        import contextlib
        import io
        import os

        with tempfile.TemporaryDirectory(prefix="bssan-fg-quick-") as td:
            root = Path(td)
            inc = root / "include"
            tp = inc / "mylib" / "thirdparty"
            tp.mkdir(parents=True)
            (tp / "dep.h").write_text("#pragma once\n#define DEP_OK 1\n", encoding="utf-8")
            (inc / "a.hpp").write_text('#pragma once\n#include <dep.h>\ninline int fa() { return DEP_OK; }\n', encoding="utf-8")
            (inc / "b.hpp").write_text('#pragma once\n#include <dep.h>\ninline int fb() { return DEP_OK + 1; }\n', encoding="utf-8")

            old_cwd = os.getcwd()
            try:
                os.chdir(root)
                out_buf = io.StringIO()
                with contextlib.redirect_stdout(out_buf):
                    rc = bssan_main(
                        [
                            "--headers",
                            "include/a.hpp",
                            "include/b.hpp",
                            "--quick",
                            "--no-cache",
                            "--json",
                            "-",
                        ]
                    )
            finally:
                os.chdir(old_cwd)

            self.assertEqual(rc, 0)
            rep = json.loads(out_buf.getvalue())
            self.assertEqual(rep["pass1"]["preprocess_failures"], 0)
            self.assertFalse(rep["pass2"]["clang_tidy_used"])
            # --quick caps auto synthetic Pass 3 TUs to 1 (instead of 2)
            self.assertEqual(rep["pass3"]["tus_compiled"], 1)

    def test_pass1_terminal_output_prints_preprocess_error_lines(self) -> None:
        import contextlib
        import io

        report = {
            "pass1": {
                "headers_scanned": 1,
                "cache_hits": 0,
                "cache_misses": 1,
                "preprocess_failures": 1,
                "headers_with_banned": 0,
                "max_pp_loc": 0,
                "median_pp_loc": 0,
                "culprits": [],
                "top_fan_in": [],
                "top_cut_edges": [],
                "headers": [
                    {
                        "header": "broken.hpp",
                        "abs_path": "/tmp/broken.hpp",
                        "ok": False,
                        "timed_out": False,
                        "error": "fatal error: 'missing_dep.hpp' file not found\n#include <missing_dep.hpp>\nline3 ignored",
                        "raw_loc": 3,
                        "pp_loc": 0,
                        "pp_tokens": 0,
                        "pp_bytes": 0,
                        "bloat_ratio": 0.0,
                        "unique_includes": 0,
                        "project_includes": 0,
                        "system_includes": 0,
                        "max_depth": 0,
                        "banned": {},
                        "banned_culprits": {},
                        "project_include_list": [],
                        "direct_project_includes": [],
                        "direct_system_includes": [],
                    }
                ],
            }
        }
        buf = io.StringIO()
        ns = make_default_namespace(no_color=True)
        with contextlib.redirect_stdout(buf):
            print_report(report, None, ["Pass 1 failure"], ns, Colors(False))
        txt = buf.getvalue()
        self.assertIn("PREPROCESS ERROR", txt)
        self.assertIn("missing_dep.hpp", txt)
        self.assertIn("#include <missing_dep.hpp>", txt)
        self.assertNotIn("line3 ignored", txt)

    def test_collect_headers_prunes_build_and_vcs_directories(self) -> None:
        with tempfile.TemporaryDirectory(prefix="bssan-fg-prune-") as td:
            root = Path(td)
            (root / "real_sub").mkdir()
            good = root / "real_sub" / "good.hpp"
            good.write_text("#pragma once\n", encoding="utf-8")
            for skip_dir in sorted(PRUNED_WALK_DIRS):
                d = root / skip_dir / "nested"
                d.mkdir(parents=True)
                (d / "ignored.hpp").write_text("#pragma once\n", encoding="utf-8")

            found = collect_headers(root, [], [])
            self.assertEqual(found, [good.resolve()])

    def test_trace_stdin_and_scratch_tu_cdb_fallback_and_explicit_std_and_pass3_flags(self) -> None:
        import contextlib
        import io

        with tempfile.TemporaryDirectory(prefix="bssan-fg-cdb-") as td:
            root = Path(td)
            inc = root / "inc"
            extra_inc = root / "extra_inc"
            build = root / "build"
            inc.mkdir()
            extra_inc.mkdir()
            build.mkdir()

            (inc / "cdb_hdr.hpp").write_text(
                "#pragma once\n#ifndef CDB_FLAG\n#error missing CDB_FLAG\n#endif\n"
                "inline int from_cdb() { return CDB_FLAG; }\n",
                encoding="utf-8",
            )
            (extra_inc / "user_extra.hpp").write_text(
                "#pragma once\n#ifndef USER_EXTRA_DEF\n#error missing USER_EXTRA_DEF\n#endif\n"
                "inline int from_user() { return USER_EXTRA_DEF; }\n",
                encoding="utf-8",
            )
            known_tu = root / "known.cpp"
            known_tu.write_text(
                '#include "cdb_hdr.hpp"\n#include "user_extra.hpp"\n'
                "int f() { return from_cdb() + from_user(); }\n",
                encoding="utf-8",
            )
            scratch_tu = root / "scratch_unlisted.cpp"
            scratch_tu.write_text(
                '#include "cdb_hdr.hpp"\nint g() { return from_cdb(); }\n',
                encoding="utf-8",
            )
            cdb_entries = [
                {
                    "directory": str(build),
                    "file": str(known_tu),
                    "command": f"clang++ -std=c++23 -I{inc} -DCDB_FLAG=7 -c {known_tu} -o known.o",
                }
            ]
            (build / "compile_commands.json").write_text(json.dumps(cdb_entries), encoding="utf-8")

            # 1. `bssan trace - -p <cdb>` (stdin fallback)
            out1, err1 = io.StringIO(), io.StringIO()
            stdin_src = io.StringIO('#include "cdb_hdr.hpp"\nint h() { return from_cdb(); }\n')
            with mock.patch.object(sys, "stdin", stdin_src), contextlib.redirect_stdout(out1), contextlib.redirect_stderr(err1):
                rc1 = bssan_main(["trace", "-", "-p", str(build), "--json", "-"])
            self.assertEqual(rc1, 0, err1.getvalue())
            self.assertTrue(json.loads(out1.getvalue())["ok"])
            self.assertIn("aggregated compile_commands.json flags", err1.getvalue())

            # 2. Scratch TU not in compile_commands.json falls back cleanly
            out2, err2 = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out2), contextlib.redirect_stderr(err2):
                rc2 = bssan_main(["trace", str(scratch_tu), "-p", str(build), "--json", "-"])
            self.assertEqual(rc2, 0, err2.getvalue())
            self.assertTrue(json.loads(out2.getvalue())["ok"])
            self.assertIn("aggregated compile_commands.json flags", err2.getvalue())

            # 3. Explicit `--std c++20` is NOT clobbered by CDB's `-std=c++23`
            #    while omitting `--std` adopts CDB's `c++23`!
            std_check_hdr = inc / "std_check.hpp"
            std_check_hdr.write_text(
                "#pragma once\ninline long cpp_ver() { return __cplusplus; }\n",
                encoding="utf-8",
            )
            out_explicit = io.StringIO()
            with contextlib.redirect_stdout(out_explicit):
                rc3 = bssan_main(
                    [
                        "--header-root",
                        str(inc),
                        "-p",
                        str(build),
                        "--std",
                        "c++20",
                        "--passes",
                        "includes",
                        "--no-cache",
                        "--json",
                        "-",
                    ]
                )
            self.assertEqual(rc3, 0)
            self.assertEqual(json.loads(out_explicit.getvalue())["std"], "c++20")

            out_auto = io.StringIO()
            with contextlib.redirect_stdout(out_auto):
                rc4 = bssan_main(
                    [
                        "--header-root",
                        str(inc),
                        "-p",
                        str(build),
                        "--passes",
                        "includes",
                        "--no-cache",
                        "--json",
                        "-",
                    ]
                )
            self.assertEqual(rc4, 0)
            self.assertEqual(json.loads(out_auto.getvalue())["std"], "c++23")

            # 4. Pass 3 preserves user's explicit -I and -D alongside matched CDB entry
            cdb = load_compile_commands(build)
            ns = make_default_namespace(
                includes=[str(extra_inc)],
                defines=["USER_EXTRA_DEF=10"],
                std="c++20",
                no_cache=True,
            )
            p3 = run_pass3_tu(
                "known.cpp",
                known_tu,
                None,
                ns,
                ["-std=c++20", f"-I{extra_inc}", "-DUSER_EXTRA_DEF=10"],
                [root],
                cdb=cdb,
            )
            self.assertTrue(p3["ok"], p3.get("error"))


class TestDepHashCache(unittest.TestCase):
    def test_pass1_cross_dir_hit_rehydration_and_cut_edges(self) -> None:
        with tempfile.TemporaryDirectory(prefix="bssan-cache-p1-") as td:
            root = Path(td)
            cdir = root / "cache"
            dir_a = root / "wt_a" / "include"
            dir_b = root / "wt_b" / "include"
            for inc in (dir_a, dir_b):
                inc.mkdir(parents=True)
                (inc / "leaf.hpp").write_text("#pragma once\n#include <vector>\ninline int lf() { return 1; }\n", encoding="utf-8")
                (inc / "top.hpp").write_text('#pragma once\n#include "leaf.hpp"\ninline int tp() { return lf(); }\n', encoding="utf-8")

            ns_a = make_default_namespace(
                header_root=dir_a,
                includes=[str(dir_a)],
                passes="includes",
                cache_dir=cdir,
                jobs=2,
            )
            rep_a = run_scan(ns_a)
            self.assertEqual(rep_a["pass1"]["cache_hits"], 0)
            self.assertEqual(rep_a["pass1"]["cache_misses"], 2)

            # Second scan in a DIFFERENT directory with identical headers -> 100% cache hit!
            ns_b = make_default_namespace(
                header_root=dir_b,
                includes=[str(dir_b)],
                passes="includes",
                cache_dir=cdir,
                jobs=2,
            )
            rep_b = run_scan(ns_b)
            self.assertEqual(rep_b["pass1"]["cache_hits"], 2)
            self.assertEqual(rep_b["pass1"]["cache_misses"], 0)
            # Rehydrated abs_path points to dir_b (NOT stale dir_a!)
            for h in rep_b["pass1"]["headers"]:
                self.assertTrue(
                    h["abs_path"].startswith(str(dir_b.resolve())),
                    f"Expected dir_b abs_path, got {h['abs_path']}",
                )
            # Cut-edge dominator ranking identical on hit vs cold miss!
            self.assertEqual(rep_a["pass1"]["top_cut_edges"], rep_b["pass1"]["top_cut_edges"])

            # --no-cache bypasses cache
            ns_nc = make_default_namespace(
                header_root=dir_b,
                includes=[str(dir_b)],
                passes="includes",
                cache_dir=cdir,
                no_cache=True,
                jobs=2,
            )
            rep_nc = run_scan(ns_nc)
            self.assertEqual(rep_nc["pass1"]["cache_hits"], 0)
            self.assertEqual(rep_nc["pass1"]["cache_misses"], 2)

    def test_pass2_self_sufficient_h_deps_invalidation_include_tree_and_4slot_lru(self) -> None:
        with tempfile.TemporaryDirectory(prefix="bssan-cache-p2-") as td:
            root = Path(td)
            cdir = root / "cache"
            inc = root / "include"
            inc.mkdir()

            dep = inc / "dep.hpp"
            top = inc / "top.hpp"
            dep.write_text("#pragma once\ninline int dep_v() { return 1; }\n", encoding="utf-8")
            top.write_text(
                '#pragma once\n#include "dep.hpp"\n'
                '#if __has_include("opt_hook.hpp")\n#include "opt_hook.hpp"\n#endif\n'
                "inline int top_v() { return dep_v(); }\n",
                encoding="utf-8",
            )

            # 1. Pass 2 ONLY (--passes hygiene --no-tidy) captures its own -H deps
            ns = make_default_namespace(
                header_root=inc,
                headers=["top.hpp"],
                includes=[str(inc)],
                passes="hygiene",
                no_tidy=True,
                cache_dir=cdir,
                jobs=1,
            )
            r1 = run_scan(ns)
            self.assertEqual(r1["pass2"]["cache_hits"], 0)
            self.assertEqual(r1["pass2"]["cache_misses"], 1)

            r2 = run_scan(ns)
            self.assertEqual(r2["pass2"]["cache_hits"], 1)
            self.assertEqual(r2["pass2"]["cache_misses"], 0)

            # 2. Direct header edit -> miss
            top.write_text(
                '#pragma once\n#include "dep.hpp"\n'
                '#if __has_include("opt_hook.hpp")\n#include "opt_hook.hpp"\n#endif\n'
                "inline int top_v() { return dep_v() + 0; }\n",
                encoding="utf-8",
            )
            r3 = run_scan(ns)
            self.assertEqual(r3["pass2"]["cache_hits"], 0)

            # 3. Transitive dep edit -> miss (Stage 2 dep hash catches it!)
            dep.write_text("#pragma once\ninline int dep_v() { return 2; }\n", encoding="utf-8")
            r4 = run_scan(ns)
            self.assertEqual(r4["pass2"]["cache_hits"], 0)

            # 4. 4-slot LRU ping-pong across 4 variants of dep.hpp without thrash
            dep_variants = [
                "#pragma once\ninline int dep_v() { return 10; }\n",
                "#pragma once\ninline int dep_v() { return 20; }\n",
                "#pragma once\ninline int dep_v() { return 30; }\n",
                "#pragma once\ninline int dep_v() { return 40; }\n",
            ]
            # Cold populate all 4 slots
            for src in dep_variants:
                dep.write_text(src, encoding="utf-8")
                run_scan(ns)
            # Revisit all 4 slots -> every single one MUST be a cache hit!
            for src in dep_variants:
                dep.write_text(src, encoding="utf-8")
                rv = run_scan(ns)
                self.assertEqual(rv["pass2"]["cache_hits"], 1, "Expected 4-slot LRU hit")

            # 5. Flag change -> miss
            ns_flag = make_default_namespace(
                header_root=inc,
                headers=["top.hpp"],
                includes=[str(inc)],
                defines=["EXTRA_FLAG=1"],
                passes="hygiene",
                no_tidy=True,
                cache_dir=cdir,
                jobs=1,
            )
            rf = run_scan(ns_flag)
            self.assertEqual(rf["pass2"]["cache_hits"], 0)

            # 6. New header added to -I dir (`include_tree_hash` invalidation for __has_include)
            (inc / "opt_hook.hpp").write_text("#pragma once\n#include <sstream>\n", encoding="utf-8")
            ns_p1 = make_default_namespace(
                header_root=inc,
                headers=["top.hpp"],
                includes=[str(inc)],
                passes="includes",
                cache_dir=cdir,
                jobs=1,
            )
            # Warm Pass 1 with opt_hook.hpp present, then add another file to -I dir
            p1_a = run_scan(ns_p1)
            self.assertIn("sstream", p1_a["pass1"]["headers"][0]["banned"])
            (inc / "opt_hook.hpp").unlink()
            p1_b = run_scan(ns_p1)
            self.assertEqual(p1_b["pass1"]["cache_hits"], 0)
            self.assertNotIn("sstream", p1_b["pass1"]["headers"][0]["banned"])
            # Adding opt_hook.hpp back invalidates include_tree_hash again
            (inc / "opt_hook.hpp").write_text("#pragma once\n#include <sstream>\n", encoding="utf-8")
            p1_c = run_scan(ns_p1)
            self.assertIn("sstream", p1_c["pass1"]["headers"][0]["banned"])

            # 7. Failures are NEVER cached (Pass 1 & Pass 2)
            bad = inc / "bad.hpp"
            bad.write_text("#pragma once\n#error intentional_failure\n", encoding="utf-8")
            ns_bad = make_default_namespace(
                header_root=inc,
                headers=["bad.hpp"],
                includes=[str(inc)],
                passes="includes,hygiene",
                no_tidy=True,
                cache_dir=cdir,
                jobs=1,
            )
            rb1 = run_scan(ns_bad)
            rb2 = run_scan(ns_bad)
            self.assertEqual(rb1["pass1"]["preprocess_failures"], 1)
            self.assertEqual(rb2["pass1"]["cache_hits"], 0)
            self.assertEqual(rb2["pass2"]["cache_hits"], 0)


class TestNinjaBuildAnalyzer(unittest.TestCase):
    def test_ninja_log_v5_v6_epochs_dedup_lane_packing_and_metrics(self) -> None:
        with tempfile.TemporaryDirectory(prefix="bssan-build-") as td:
            root = Path(td)
            bdir = root / "build_after"
            bdir.mkdir()
            # Multi-run v5 log:
            #   Run 1 (earlier epoch ~1700000100): old.cpp.o
            #   Run 2 (latest epoch ~1700000500): 4 concurrent compiles, 1 PCH, 1 link (with duplicate .cmake output sharing cmd_hash)
            log_v5 = "\n".join(
                [
                    "# ninja log v5",
                    "0\t5000\t1700000105000000000\tCMakeFiles/app.dir/src/old.cpp.o\toldhash",
                    "0\t1000\t1700000501000000000\ttests/json/CMakeFiles/app-tests.dir/cmake_pch.hxx.gch\tpch1",
                    "1000\t3000\t1700000503000000000\ttests/json/CMakeFiles/app-tests.dir/a.cpp.o\th1",
                    "1000\t4000\t1700000504000000000\ttests/json/CMakeFiles/app-tests.dir/b.cpp.o\th2",
                    "1000\t5000\t1700000505000000000\ttests/json/CMakeFiles/app-tests.dir/c.cpp.o\th3",
                    "1000\t9000\t1700000509000000000\ttests/json/CMakeFiles/app-tests.dir/straggler.cpp.o\th4",
                    "9000\t10000\t1700000510000000000\ttests/json/app-tests\tlink1",
                    "9000\t10000\t1700000510000000000\ttests/json/app-tests_tests.cmake\tlink1",
                ]
            )
            (bdir / ".ninja_log").write_text(log_v5 + "\n", encoding="utf-8")

            rep = analyze_ninja_log(bdir)
            self.assertEqual(rep["schema_version"], 1)
            self.assertEqual(rep["subcommand"], "build")
            self.assertEqual(rep["ninja_log_version"], 5)
            self.assertEqual(rep["runs_detected"], 2)
            # Only latest run selected: 4 compile + 1 pch + 1 deduplicated link = 6 targets
            self.assertEqual(rep["tu_count"], 4)
            self.assertEqual(rep["pch_count"], 1)
            self.assertEqual(rep["link_count"], 1)
            self.assertEqual(rep["total_targets"], 6)
            self.assertEqual(rep["wall_ms"], 10000)
            # CPU: 1000 + 2000 + 3000 + 4000 + 8000 + 1000 = 19000ms
            self.assertEqual(rep["total_cpu_ms"], 19000)
            self.assertEqual(rep["compile_cpu_ms"], 17000)
            self.assertEqual(rep["effective_parallelism"], 1.9)
            self.assertEqual(rep["peak_concurrency"], 4)
            # Concurrency was 4 on [1000..3000], 3 on [3000..4000], then <=2 from 4000..10000 => idle_tail = 6000ms
            self.assertEqual(rep["idle_tail_ms"], 6000)
            self.assertEqual(rep["max_tu"]["display_name"], "app-tests: tests/json/straggler.cpp")

            # Verify zero lane overlaps and exact lane count == peak_concurrency
            by_lane: dict[int, list[tuple[int, int]]] = {}
            for ev in rep["events"]:
                by_lane.setdefault(ev["lane"], []).append((ev["rel_start_ms"], ev["rel_end_ms"]))
            self.assertEqual(len(by_lane), 4)
            for intervals in by_lane.values():
                intervals.sort()
                for (_, e1), (s2, _) in zip(intervals, intervals[1:]):
                    self.assertLessEqual(e1, s2)

            # --all-runs includes Run 1 as well
            rep_all = analyze_ninja_log(bdir, all_runs=True)
            self.assertEqual(rep_all["tu_count"], 5)

            # Ninja log v6 with non-epoch dummy mtimes (monotonic reset segmentation)
            log_v6 = root / "v6.ninja_log"
            log_v6.write_text(
                "# ninja log v6\n"
                "0\t500\t0\tsrc/old.cpp.o\ta1\n"
                "500\t1200\t0\tsrc/old2.cpp.o\ta2\n"
                "0\t400\t0\tsrc/new.cpp.o\tb1\n"
                "100\t600\t0\tsrc/new2.cpp.o\tb2\n",
                encoding="utf-8",
            )
            rep_v6 = analyze_ninja_log(log_v6)
            self.assertEqual(rep_v6["ninja_log_version"], 6)
            self.assertEqual(rep_v6["runs_detected"], 2)
            self.assertEqual(rep_v6["tu_count"], 2)
            self.assertEqual(rep_v6["wall_ms"], 600)

    def test_build_vs_diff_and_gantt_svg_dark_light(self) -> None:
        with tempfile.TemporaryDirectory(prefix="bssan-build-vs-") as td:
            root = Path(td)
            b_before = root / "before"
            b_after = root / "after"
            b_before.mkdir()
            b_after.mkdir()

            (b_before / ".ninja_log").write_text(
                "# ninja log v5\n"
                "0\t4000\t1700000104000000000\tCMakeFiles/core.dir/src/a.cpp.o\th1\n"
                "0\t8000\t1700000108000000000\tCMakeFiles/core.dir/src/b.cpp.o\th2\n"
                "0\t12000\t1700000112000000000\tCMakeFiles/core.dir/src/heavy.cpp.o\th3\n"
                "12000\t13000\t1700000113000000000\tlibcore.a\tl1\n",
                encoding="utf-8",
            )
            (b_after / ".ninja_log").write_text(
                "# ninja log v5\n"
                "0\t3000\t1700000203000000000\tCMakeFiles/core.dir/src/a.cpp.o\th1\n"
                "0\t5000\t1700000205000000000\tCMakeFiles/core.dir/src/b.cpp.o\th2\n"
                "0\t6000\t1700000206000000000\tCMakeFiles/core.dir/src/heavy.cpp.o\th3\n"
                "6000\t7000\t1700000207000000000\tlibcore.a\tl1\n",
                encoding="utf-8",
            )

            rep_b = analyze_ninja_log(b_before)
            rep_a = analyze_ninja_log(b_after)
            cmp_res = compare_build_reports(rep_b, rep_a)
            self.assertEqual(cmp_res["wall_ms"]["before"], 13000)
            self.assertEqual(cmp_res["wall_ms"]["after"], 7000)
            self.assertLess(cmp_res["wall_ms"]["pct"], -40.0)
            self.assertEqual(cmp_res["matched_tu_count"], 3)
            self.assertEqual(cmp_res["top_speedups"][0]["display_name"], "core: src/heavy.cpp")

            for th in ("dark", "light"):
                svg_single = render_build_svg(rep_a, theme=th)
                _assert_valid_svg(self, svg_single)
                self.assertIn("Parallel Worker Swimlane Gantt", svg_single)
                self.assertIn("Top Slowest Compilation Units", svg_single)

                svg_vs = render_build_svg(rep_a, before=rep_b, comparison=cmp_res, theme=th)
                _assert_valid_svg(self, svg_vs)
                self.assertIn("BEFORE", svg_vs)
                self.assertIn("AFTER", svg_vs)
                self.assertIn("wall", svg_vs)
                self.assertIn("CPU", svg_vs)

            # CLI end-to-end with --vs, --json, --svg --theme both
            out_json = root / "build.json"
            out_svg = root / "gantt.svg"
            rc = run_build_cli(
                [
                    str(b_after),
                    "--vs",
                    str(b_before),
                    "--json",
                    str(out_json),
                    "--svg",
                    str(out_svg),
                    "--theme",
                    "both",
                    "--no-color",
                ]
            )
            self.assertEqual(rc, 0)
            payload = json.loads(out_json.read_text(encoding="utf-8"))
            self.assertEqual(payload["schema_version"], 1)
            self.assertEqual(payload["subcommand"], "build")
            self.assertTrue((root / "gantt-dark.svg").is_file())
            self.assertTrue((root / "gantt-light.svg").is_file())
            _assert_valid_svg(self, (root / "gantt-dark.svg").read_text(encoding="utf-8"))
            _assert_valid_svg(self, (root / "gantt-light.svg").read_text(encoding="utf-8"))

            # Verify >24 lanes caps cleanly with omission note
            many_lines = ["# ninja log v5"]
            for i in range(28):
                many_lines.append(f"0\t1000\t1700000301000000000\tsrc/f{i}.cpp.o\th{i}")
            many_log = root / "many.ninja_log"
            many_log.write_text("\n".join(many_lines) + "\n", encoding="utf-8")
            rep_many = analyze_ninja_log(many_log)
            self.assertEqual(rep_many["peak_concurrency"], 28)
            svg_many = render_build_svg(rep_many, theme="dark")
            _assert_valid_svg(self, svg_many)
            self.assertIn("+4 additional worker lane(s) omitted", svg_many)


if __name__ == "__main__":
    unittest.main()
