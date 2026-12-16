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
    match_compile_tus,
    pack_interval_lanes,
    parse_ninja_log,
    parse_ninja_output_display,
    run_build_cli,
)
from bssan.palette import PALETTE_CSS, PALETTE_TOKENS, THEME_SELECT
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
    _build_matrix_variant_aliases,
    _fit_mono,
    _fit_mono_chars,
    _format_trace_hotspot_delta,
    _select_collision_free_ticks,
    _shorten_cpp_symbol,
    absolute_floor,
    classify_delta,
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


_DATUM_ROLES = frozenset(
    {
        "hero",
        "tornado-row",
        "banned-row",
        "phase",
        "hotspot",
        "matrix-bar",
        "job",
        "finish",
        "tu-row",
    }
)


def _visible_texts(elem: ET.Element) -> list[str]:
    """Collect visible <text>/<tspan> strings excluding <title> tooltip text."""
    out: list[str] = []
    for node in elem.iter():
        if node.tag.endswith("text"):
            txt = "".join(node.itertext())
            if txt:
                out.append(txt)
    return out


def _title_texts(elem: ET.Element) -> list[str]:
    """Collect descendant <title> strings only."""
    return [node.text or "" for node in elem.iter() if node.tag.endswith("title")]


def _groups_by_role(root: ET.Element, role: str) -> list[ET.Element]:
    return [g for g in root.iter() if g.tag.endswith("g") and g.attrib.get("data-role") == role]


def _wcag_luminance(hex_color: str) -> float:
    s = hex_color.lstrip("#")
    r, g, b = int(s[0:2], 16) / 255.0, int(s[2:4], 16) / 255.0, int(s[4:6], 16) / 255.0

    def _lin(ch: float) -> float:
        return ch / 12.92 if ch <= 0.03928 else ((ch + 0.055) / 1.055) ** 2.4

    return 0.2126 * _lin(r) + 0.7152 * _lin(g) + 0.0722 * _lin(b)


def _wcag_contrast(hex1: str, hex2: str) -> float:
    l1 = _wcag_luminance(hex1)
    l2 = _wcag_luminance(hex2)
    hi, lo = max(l1, l2), min(l1, l2)
    return (hi + 0.05) / (lo + 0.05)


_PATH_NUM_RE = re.compile(r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?")
_CLIP_URL_RE = re.compile(r"url\(#([^)]+)\)")
_ASCII_NEG_DELTA_RE = re.compile(r"(?:\u0394\s*-[0-9]|,\s*-[0-9]+(?:\.[0-9]+)?%|\(-[0-9]+(?:\.[0-9]+)?%)")


def _assert_valid_svg(
    test: unittest.TestCase, svg_text: str, *, theme: str | None = None
) -> ET.Element:
    root = ET.fromstring(svg_text)
    test.assertTrue(root.tag.endswith("svg"))
    test.assertEqual(root.attrib.get("role"), "img")
    w = float(root.attrib["width"])
    h = float(root.attrib["height"])
    test.assertTrue(math.isfinite(w) and w > 100)
    test.assertTrue(math.isfinite(h) and h >= 120)
    vb = [float(x) for x in root.attrib["viewBox"].split()]
    test.assertEqual(len(vb), 4)
    test.assertTrue(all(math.isfinite(x) for x in vb))

    # Index positive-size <clipPath> definitions in <defs>
    defs_clips: dict[str, int] = {}
    for elem in root.iter():
        if elem.tag.endswith("defs"):
            for cp in elem:
                if cp.tag.endswith("clipPath"):
                    cid = cp.attrib.get("id") or ""
                    test.assertTrue(bool(cid), "clipPath missing id")
                    defs_clips[cid] = defs_clips.get(cid, 0) + 1
                    cp_rects = [ch for ch in cp if ch.tag.endswith("rect")]
                    test.assertTrue(bool(cp_rects), f"clipPath {cid!r} missing rect")
                    for cpr in cp_rects:
                        cw = float(cpr.attrib["width"])
                        ch_h = float(cpr.attrib["height"])
                        test.assertTrue(math.isfinite(cw) and cw > 0.0, f"clipPath {cid!r} non-positive width")
                        test.assertTrue(math.isfinite(ch_h) and ch_h > 0.0, f"clipPath {cid!r} non-positive height")

    themes_to_check = [theme] if theme in SVG_THEMES else list(SVG_THEMES.keys())
    slate_fills = {SVG_THEMES[th]["slate"].lower() for th in themes_to_check}

    # Verify finite, nonnegative, in-canvas geometry, clip refs, role fonts, and no slate text
    for elem in root.iter():
        for attr in ("x", "y", "width", "height", "x1", "y1", "x2", "y2", "cx", "cy", "r", "data-x", "data-width"):
            if attr in elem.attrib:
                val = float(elem.attrib[attr])
                test.assertTrue(
                    math.isfinite(val),
                    f"Non-finite {attr}={elem.attrib[attr]!r} on <{elem.tag}>",
                )
        if "data-width" in elem.attrib:
            test.assertGreaterEqual(float(elem.attrib["data-width"]), 0.0)
        if "data-x" in elem.attrib:
            dx = float(elem.attrib["data-x"])
            test.assertGreaterEqual(dx, -0.01)
            if "data-width" in elem.attrib:
                test.assertLessEqual(dx + float(elem.attrib["data-width"]), w + 0.05)
        if elem.tag.endswith("path") and "d" in elem.attrib:
            nums = [float(tok) for tok in _PATH_NUM_RE.findall(elem.attrib["d"])]
            test.assertTrue(bool(nums), "<path> missing coordinates")
            for nv in nums:
                test.assertTrue(math.isfinite(nv), f"Non-finite path coord {nv}")
                test.assertGreaterEqual(nv, -0.01, f"Negative path coord {nv} in {elem.attrib['d']!r}")
        if "clip-path" in elem.attrib:
            m = _CLIP_URL_RE.search(elem.attrib["clip-path"])
            test.assertIsNotNone(m, f"Malformed clip-path={elem.attrib['clip-path']!r}")
            assert m is not None
            cid = m.group(1)
            test.assertEqual(
                defs_clips.get(cid, 0),
                1,
                f"clip-path url(#{cid}) must resolve to exactly 1 clipPath in <defs>",
            )
        if "width" in elem.attrib:
            ew = float(elem.attrib["width"])
            test.assertGreaterEqual(ew, 0.0)
            if "x" in elem.attrib:
                ex = float(elem.attrib["x"])
                test.assertGreaterEqual(ex, -0.01)
                test.assertLessEqual(ex + ew, w + 0.05)
        if "height" in elem.attrib:
            eh = float(elem.attrib["height"])
            test.assertGreaterEqual(eh, 0.0)
            if "y" in elem.attrib:
                ey = float(elem.attrib["y"])
                test.assertGreaterEqual(ey, -0.01)
                test.assertLessEqual(ey + eh, h + 0.05)
        if "font-size" in elem.attrib:
            fs = float(elem.attrib["font-size"])
            test.assertGreaterEqual(fs, 10.5, f"Font size < 10.5 on <{elem.tag}>: {fs}")
        role_attr = elem.attrib.get("data-role")
        if elem.tag.endswith("text"):
            if role_attr == "card-title":
                test.assertEqual(float(elem.attrib["font-size"]), 18.0)
            elif role_attr == "panel-title":
                test.assertEqual(float(elem.attrib["font-size"]), 14.0)
            elif role_attr == "section-heading":
                test.assertEqual(float(elem.attrib["font-size"]), 12.0)
            elif role_attr == "subtitle":
                test.assertEqual(float(elem.attrib["font-size"]), 11.0)
        if elem.tag.endswith("text") or elem.tag.endswith("tspan"):
            fill_lc = (elem.attrib.get("fill") or "").lower()
            test.assertNotIn(
                fill_lc,
                slate_fills,
                f"Text element used fill-only slate token {fill_lc!r}: {''.join(elem.itertext())!r}",
            )

    # Assert legend & subtitle-metric role font sizes == 11
    for leg_g in _groups_by_role(root, "legend"):
        for tx in leg_g.iter():
            if tx.tag.endswith("text"):
                test.assertEqual(float(tx.attrib["font-size"]), 11.0)
    for sub_g in _groups_by_role(root, "subtitle-metric") + _groups_by_role(root, "subtitle"):
        for tx in sub_g.iter():
            if tx.tag.endswith("text"):
                test.assertEqual(float(tx.attrib["font-size"]), 11.0)

    # All negative numeric deltas in tooltips must use Unicode minus (not ASCII '-')
    for tt in _title_texts(root):
        test.assertIsNone(
            _ASCII_NEG_DELTA_RE.search(tt),
            f"Tooltip used ASCII minus for negative numeric delta: {tt!r}",
        )

    # No footer boilerplate in visible text
    vis_joined = "\n".join(_visible_texts(root))
    test.assertNotIn("theme=", vis_joined)
    test.assertNotIn("zero recompiles", vis_joined)

    # Every rendered datum group must carry a descendant <title>
    for g in root.iter():
        role = g.attrib.get("data-role")
        if role in _DATUM_ROLES:
            titles = _title_texts(g)
            test.assertTrue(
                bool(titles and any(t.strip() for t in titles)),
                f"Datum group data-role={role!r} missing non-empty <title>",
            )
        # Noise-state groups must never contain good/bad foreground colors
        if g.attrib.get("data-state") == "noise":
            forbidden = set()
            for th in themes_to_check:
                forbidden.add(SVG_THEMES[th]["good"].lower())
                forbidden.add(SVG_THEMES[th]["bad"].lower())
            for desc in g.iter():
                fill = (desc.attrib.get("fill") or "").lower()
                test.assertNotIn(
                    fill,
                    forbidden,
                    f"Noise-state group {role!r} used directional color {fill!r}",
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
    def test_shared_materiality_boundaries_and_xml_escaping(self) -> None:
        # 4.99% vs 5.00% relative boundary
        self.assertEqual(classify_delta(10000, 10499, "pp_loc")[0], "noise")
        self.assertEqual(classify_delta(10000, 10500, "pp_loc")[0], "bad")
        self.assertEqual(classify_delta(10000, 9501, "pp_loc")[0], "noise")
        self.assertEqual(classify_delta(10000, 9500, "pp_loc")[0], "good")

        # Every absolute floor: just below vs exactly at
        self.assertEqual(classify_delta(500.0, 549.9, "fe_ms", total_ms=None)[0], "noise")
        self.assertEqual(classify_delta(500.0, 550.0, "fe_ms", total_ms=None)[0], "bad")
        self.assertEqual(classify_delta(500.0, 599.9, "fe_ms", total_ms=20000.0)[0], "noise")
        self.assertEqual(classify_delta(500.0, 600.0, "fe_ms", total_ms=20000.0)[0], "bad")

        self.assertEqual(classify_delta(1.46, 1.37, "matrix_wall_s")[0], "noise")
        self.assertEqual(classify_delta(1.46, 1.36, "matrix_wall_s")[0], "good")

        self.assertEqual(classify_delta(1000, 1090, "build_tu_ms")[0], "noise")
        self.assertEqual(classify_delta(2000, 2100, "build_tu_ms")[0], "bad")

        self.assertEqual(classify_delta(100.0, 107.9, "rss_mb")[0], "noise")
        self.assertEqual(classify_delta(100.0, 108.0, "rss_mb")[0], "bad")

        mib = 1024 * 1024
        self.assertEqual(classify_delta(100 * mib, 100 * mib + 8 * mib - 1, "ast_alloc_bytes")[0], "noise")
        self.assertEqual(classify_delta(100 * mib, 100 * mib + 8 * mib, "ast_alloc_bytes")[0], "bad")

        for sec_k in ("obj_bytes", "sec_text", "sec_strtab", "sec_debug"):
            self.assertEqual(classify_delta(40 * 1024, 40 * 1024 + 4095, sec_k)[0], "noise")
            self.assertEqual(classify_delta(40 * 1024, 40 * 1024 + 4096, sec_k)[0], "bad")

        self.assertEqual(classify_delta(1000, 1099, "pp_loc")[0], "noise")
        self.assertEqual(classify_delta(1000, 1100, "pp_loc")[0], "bad")

        # Missing, zero-baseline, exact zero, booleans, non-finite
        self.assertEqual(classify_delta(0, 30, "pp_loc"), ("new", None))
        self.assertEqual(classify_delta(0, 0, "pp_loc"), ("same", None))
        self.assertEqual(classify_delta(None, 30, "pp_loc"), ("missing", None))
        self.assertEqual(classify_delta(30, None, "pp_loc"), ("missing", None))
        self.assertEqual(classify_delta(True, 30, "pp_loc"), ("missing", None))
        self.assertEqual(classify_delta(float("nan"), 30, "pp_loc"), ("missing", None))
        self.assertEqual(classify_delta(30, 0, "pp_loc")[0], "noise")
        self.assertEqual(classify_delta(200, 0, "pp_loc"), ("good", -100.0))

        # Escaping <, >, &, quotes, long paths, and Unicode names survive XML round-trip
        tricky = 'ns::Foo<A & B, "quoted" & \'single\'>::na\u00efve_\u03bb'
        tricky_path = 'dir/<weird>&"name"/very_long_header_component_0123456789/leaf_\u03b1.hpp'
        s0 = {
            "pass1": {
                "headers": [
                    {
                        "header": tricky_path,
                        "pp_loc": 5000,
                        "banned": {"iostream": [tricky_path, tricky_path, "<iostream>"]},
                        "banned_culprits": {"iostream": tricky_path},
                    }
                ]
            },
            "pass3": {"tus": []},
        }
        s1 = {"pass1": {"headers": [{"header": tricky_path, "pp_loc": 3000, "banned": {}, "banned_culprits": {}}]}, "pass3": {"tus": []}}
        diff = compute_multi_diff([s0, s1], ['base<"1">', "cand&'2'"])
        for th in ("dark", "light"):
            d_svg = render_diff_svg(diff, snapshots=[s0, s1], theme=th)
            d_root = _assert_valid_svg(self, d_svg, theme=th)
            self.assertIn(tricky_path, "\n".join(_title_texts(d_root)))

            t_svg = render_trace_svg(
                {
                    "label": f"{tricky} [cand]",
                    "trace": {
                        "totals_ms": {"ExecuteCompiler": 1000.0, "Frontend": 700.0, "Backend": 300.0},
                        "top_families_by_self_time": [
                            {"kind": "InstantiateClass", "family": tricky, "full_family": tricky, "count": 5, "self_ms": 200.0}
                        ],
                    },
                },
                theme=th,
            )
            t_root = _assert_valid_svg(self, t_svg, theme=th)
            self.assertIn(tricky, "\n".join(_title_texts(t_root)))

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
                    "wall_s": 1.46,
                    "rss_mb": 240.0,
                    "obj_bytes": 1024,
                    "sections": {".text": 400, ".strtab": 200, ".debug": 0},
                    "fe_ms": 900.0,
                    "be_ms": 10.0,
                },
                {
                    "tu": "minimal",
                    "variant": "uq",
                    "compiler": "clang++:-O2",
                    "ok": True,
                    "wall_s": 1.39,
                    "rss_mb": 210.0,
                    "obj_bytes": 1000,
                    "sections": {".text": 380, ".strtab": 200, ".debug": 0},
                    "fe_ms": 850.0,
                    "be_ms": 10.0,
                },
                {
                    "tu": "wide64",
                    "variant": "main",
                    "compiler": "clang++:-O2",
                    "ok": True,
                    "wall_s": 4.15,
                    "rss_mb": 420.0,
                    "obj_bytes": 509 * 1024,
                    "sections": {".text": 200 * 1024, ".strtab": 100 * 1024, ".debug": 0},
                    "fe_ms": 3000.0,
                    "be_ms": 1150.0,
                },
                {
                    "tu": "wide64",
                    "variant": "uq",
                    "compiler": "clang++:-O2",
                    "ok": True,
                    "wall_s": 3.10,
                    "rss_mb": 340.0,
                    "obj_bytes": 250 * 1024,
                    "sections": {".text": 100 * 1024, ".strtab": 50 * 1024, ".debug": 0},
                    "fe_ms": 2200.0,
                    "be_ms": 900.0,
                },
            ],
        }
        for th in ("dark", "light"):
            svg = render_matrix_svg(report, theme=th)
            root = _assert_valid_svg(self, svg, theme=th)
            self.assertIn(SVG_THEMES[th]["bg"], svg)
            vis = "\n".join(_visible_texts(root))
            self.assertIn("Compile wall time", vis)
            self.assertIn("Peak RSS", vis)
            self.assertIn("Object size (.o)", vis)
            # Single compiler omitted from group headings; no repeated baseline badges; no zero .debug swatch
            self.assertNotIn("minimal · clang++:-O2", vis)
            self.assertNotIn("baseline", vis)
            self.assertNotIn("base", vis)
            legend_texts = [t for g in _groups_by_role(root, "legend") for t in _visible_texts(g)]
            self.assertNotIn(".debug", legend_texts)

            # Global scale checks: 1.39s wall bar < 4.15s bar; 1 KiB object proportionally tiny vs 509 KiB
            wall_bars = [g for g in _groups_by_role(root, "matrix-bar") if g.attrib.get("data-metric") == "wall_s"]
            # Each wall row has track + exactly 1 measured fill rect regardless of FE/BE stats
            for wb in wall_bars:
                rects = [el for el in wb if el.tag.endswith("rect")]
                self.assertEqual(len(rects), 2, "Wall row must have track + single measured bar")
            w_by_key = {
                (g.attrib["data-group"], g.attrib["data-variant"]): float(
                    [el for el in g if el.tag.endswith("rect")][1].attrib["width"]
                )
                for g in wall_bars
            }
            self.assertLess(w_by_key[("minimal", "uq")], w_by_key[("wide64", "main")])
            self.assertAlmostEqual(
                w_by_key[("minimal", "uq")] / w_by_key[("wide64", "main")],
                1.39 / 4.15,
                places=3,
            )
            # 1.46 -> 1.39s is noise (muted)
            min_uq_wall = next(
                g for g in wall_bars if g.attrib["data-group"] == "minimal" and g.attrib["data-variant"] == "uq"
            )
            self.assertEqual(min_uq_wall.attrib["data-state"], "noise")

            obj_bars = [g for g in _groups_by_role(root, "matrix-bar") if g.attrib.get("data-metric") == "obj_bytes"]
            obj_tot_w = {}
            for ob in obj_bars:
                track_fill = SVG_THEMES[th]["track"].lower()
                seg_rects = [
                    el for el in ob.iter()
                    if el.tag.endswith("rect") and (el.attrib.get("fill") or "").lower() != track_fill
                ]
                self.assertGreater(len(seg_rects), 0)
                obj_tot_w[(ob.attrib["data-group"], ob.attrib["data-variant"])] = sum(
                    float(r.attrib["width"]) for r in seg_rects
                )
            self.assertAlmostEqual(
                obj_tot_w[("minimal", "main")] / obj_tot_w[("wide64", "main")],
                1.0 / 509.0,
                places=3,
            )

        # Empty matrix renders gracefully
        _assert_valid_svg(self, render_matrix_svg({"variants": [], "rows": []}, theme="dark"), theme="dark")

    def test_matrix_svg_three_variants_mixed_and_incomplete_guards(self) -> None:
        # Three variants: v1 -> v2 regresses hugely, v1 -> v3 improves -> hero compares v1 -> v3
        rep3 = {
            "variants": [
                {"label": "v1", "rev": "11111111"},
                {"label": "v2", "rev": "22222222"},
                {"label": "v3", "rev": "33333333"},
            ],
            "compilers": ["clang++:-O2"],
            "tus": ["tuA", "tuB"],
            "rows": [
                {"tu": "tuA", "variant": "v1", "compiler": "clang++:-O2", "ok": True, "wall_s": 4.0, "rss_mb": 200, "obj_bytes": 50000},
                {"tu": "tuA", "variant": "v2", "compiler": "clang++:-O2", "ok": True, "wall_s": 8.0, "rss_mb": 300, "obj_bytes": 90000},
                {"tu": "tuA", "variant": "v3", "compiler": "clang++:-O2", "ok": True, "wall_s": 2.0, "rss_mb": 180, "obj_bytes": 40000},
                {"tu": "tuB", "variant": "v1", "compiler": "clang++:-O2", "ok": True, "wall_s": 4.0, "rss_mb": 200, "obj_bytes": 50000},
                {"tu": "tuB", "variant": "v2", "compiler": "clang++:-O2", "ok": True, "wall_s": 8.0, "rss_mb": 300, "obj_bytes": 90000},
                {"tu": "tuB", "variant": "v3", "compiler": "clang++:-O2", "ok": True, "wall_s": 3.0, "rss_mb": 190, "obj_bytes": 45000},
            ],
        }
        r3 = _assert_valid_svg(self, render_matrix_svg(rep3, theme="dark"), theme="dark")
        hero3 = _groups_by_role(r3, "hero")[0]
        self.assertEqual(hero3.attrib["data-state"], "good")
        self.assertIn("\u221237.5%", "".join(_visible_texts(hero3)))
        self.assertIn("v1 \u2192 v3", "".join(_title_texts(hero3)))

        # One materially slower TU forces mixed amber hero despite faster aggregate
        rep_mixed = {
            "variants": [{"label": "base", "rev": "aaaa"}, {"label": "cand", "rev": "bbbb"}],
            "compilers": ["clang++:-O2"],
            "tus": ["big", "small"],
            "rows": [
                {"tu": "big", "variant": "base", "compiler": "clang++:-O2", "ok": True, "wall_s": 10.0, "rss_mb": 200, "obj_bytes": 50000},
                {"tu": "big", "variant": "cand", "compiler": "clang++:-O2", "ok": True, "wall_s": 5.0, "rss_mb": 200, "obj_bytes": 50000},
                {"tu": "small", "variant": "base", "compiler": "clang++:-O2", "ok": True, "wall_s": 1.0, "rss_mb": 200, "obj_bytes": 50000},
                {"tu": "small", "variant": "cand", "compiler": "clang++:-O2", "ok": True, "wall_s": 1.5, "rss_mb": 200, "obj_bytes": 50000},
            ],
        }
        r_mix = _assert_valid_svg(self, render_matrix_svg(rep_mixed, theme="dark"), theme="dark")
        hero_mix = _groups_by_role(r_mix, "hero")[0]
        self.assertEqual(hero_mix.attrib["data-state"], "warn")
        self.assertIn("1 slower", "".join(_visible_texts(hero_mix)))

        # Missing baseline, failed candidate, and incomplete checkpoint NEVER produce green hero
        for bad_rep in (
            # Missing baseline
            {
                "variants": [{"label": "base"}, {"label": "cand"}],
                "compilers": ["clang++:-O2"],
                "tus": ["t1"],
                "rows": [{"tu": "t1", "variant": "cand", "compiler": "clang++:-O2", "ok": True, "wall_s": 1.0}],
            },
            # Failed candidate
            {
                "variants": [{"label": "base"}, {"label": "cand"}],
                "compilers": ["clang++:-O2"],
                "tus": ["t1", "t2"],
                "rows": [
                    {"tu": "t1", "variant": "base", "compiler": "clang++:-O2", "ok": True, "wall_s": 5.0},
                    {"tu": "t1", "variant": "cand", "compiler": "clang++:-O2", "ok": True, "wall_s": 2.0},
                    {"tu": "t2", "variant": "base", "compiler": "clang++:-O2", "ok": True, "wall_s": 5.0},
                    {"tu": "t2", "variant": "cand", "compiler": "clang++:-O2", "ok": False, "status": "FAIL"},
                ],
            },
            # Incomplete checkpoint (t2 absent)
            {
                "variants": [{"label": "base"}, {"label": "cand"}],
                "compilers": ["clang++:-O2"],
                "tus": ["t1", "t2"],
                "rows": [
                    {"tu": "t1", "variant": "base", "compiler": "clang++:-O2", "ok": True, "wall_s": 5.0},
                    {"tu": "t1", "variant": "cand", "compiler": "clang++:-O2", "ok": True, "wall_s": 2.0},
                ],
            },
        ):
            rb = _assert_valid_svg(self, render_matrix_svg(bad_rep, theme="dark"), theme="dark")
            hb = _groups_by_role(rb, "hero")[0]
            self.assertNotEqual(hb.attrib["data-state"], "good")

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
                    {"kind": "InstantiateClass", "family": "std::_Nth_type<...>", "full_family": "std::_Nth_type<...>", "count": 500, "self_ms": 220.0, "pct": 11.0},
                    {"kind": "InstantiateClass", "family": "ns::Parser<...>", "full_family": "ns::Parser<...>", "count": 40, "self_ms": 140.0, "pct": 7.0},
                ],
                "top_opt_function_families": [
                    {"family": "ns::write<...>", "full_family": "ns::write<...>", "count": 20, "total_ms": 260.0, "pct": 13.0}
                ],
                "top_run_passes": [
                    {"name": "InstCombinePass", "full_name": "InstCombinePass", "count": 300, "total_ms": 120.0, "max_ms": 15.0, "pct": 6.0}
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
                    {"kind": "InstantiateClass", "family": "ns::Parser<...>", "full_family": "ns::Parser<...>", "count": 40, "self_ms": 110.0, "pct": 8.5},
                    {"kind": "InstantiateFunction", "family": "ns::AfterOnly<...>", "full_family": "ns::AfterOnly<...>", "count": 12, "self_ms": 95.0, "pct": 7.3},
                ],
                "top_opt_function_families": [
                    {"family": "ns::write<...>", "full_family": "ns::write<...>", "count": 20, "total_ms": 180.0, "pct": 13.8}
                ],
                "top_run_passes": [
                    {"name": "InstCombinePass", "full_name": "InstCombinePass", "count": 250, "total_ms": 90.0, "max_ms": 12.0, "pct": 6.9}
                ],
            },
            "smells": [],
        }
        for th in ("dark", "light"):
            svg_single = render_trace_svg(after, theme=th)
            r_s = _assert_valid_svg(self, svg_single, theme=th)
            vis_s = "\n".join(_visible_texts(r_s))
            self.assertIn("Compiler phases", vis_s)
            self.assertIn("Compiler hotspots", vis_s)
            self.assertNotIn("ClsTpl", vis_s)

            svg_vs = render_trace_svg(after, before=before, theme=th)
            r_vs = _assert_valid_svg(self, svg_vs, theme=th)
            vis_vs = "\n".join(_visible_texts(r_vs))
            self.assertIn("Resolved", vis_vs)
            self.assertIn("Before", vis_vs)
            self.assertIn("After", vis_vs)
            # Missing-side honesty: before-only std::_Nth_type MUST show "220 ms" + "Before only" (never "220→0 ms")
            self.assertNotIn("220\u21920 ms", vis_vs)
            hs_groups = _groups_by_role(r_vs, "hotspot")
            nth_g = next(g for g in hs_groups if "std::_Nth_type" in "".join(_visible_texts(g)))
            self.assertEqual(nth_g.attrib["data-state"], "missing")
            nth_vis = _visible_texts(nth_g)
            self.assertIn("220 ms", nth_vis)
            self.assertIn("Before only", nth_vis)
            self.assertIn("After unavailable in reported top events", "".join(_title_texts(nth_g)))

            # After-only family is equally honest
            ao_g = next(g for g in hs_groups if "AfterOnly" in "".join(_visible_texts(g)))
            self.assertEqual(ao_g.attrib["data-state"], "missing")
            ao_vis = _visible_texts(ao_g)
            self.assertIn("95 ms", ao_vis)
            self.assertIn("After only", ao_vis)
            self.assertIn("Before unavailable in reported top events", "".join(_title_texts(ao_g)))

            # No zero-valued "Other" phase swatch when FE + BE == ExecuteCompiler
            phase_leg = [t for g in _groups_by_role(r_vs, "legend") for t in _visible_texts(g)]
            self.assertNotIn("Other", phase_leg)

            # Distinct contiguous categories: frontend, optimizer, pass in order
            cats = [g.attrib["data-category"] for g in hs_groups]
            seen_cat_transitions = [cats[0]] + [c for a, c in zip(cats, cats[1:]) if c != a]
            self.assertEqual(seen_cat_transitions, ["frontend", "optimizer", "pass"])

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
        _assert_valid_svg(self, render_trace_svg({"label": "empty", "trace": {}}, theme="light"), theme="light")

    def test_trace_svg_honest_phases_long_prefix_and_noise_gate(self) -> None:
        # 1. ExecuteCompiler=1000, Frontend=800, Backend=400 -> measured 1000ms single slate bar, stack suppressed
        bad_split = {
            "label": "bad_split.cpp",
            "trace": {
                "totals_ms": {
                    "ExecuteCompiler": 1000.0,
                    "Frontend": 800.0,
                    "Backend": 400.0,
                    "Total InstantiateClass": 5000.0,
                }
            },
        }
        r_bad = _assert_valid_svg(self, render_trace_svg(bad_split, theme="dark"), theme="dark")
        ph_bad = _groups_by_role(r_bad, "phase")[0]
        self.assertEqual(ph_bad.attrib["data-state"], "unsplit")
        self.assertIn("1,000 ms", "".join(_visible_texts(ph_bad)))
        self.assertIn("Phase split unavailable", "\n".join(_visible_texts(r_bad)))
        # Only track + 1 single slate bar (no FE/BE stack)
        self.assertEqual(len([el for el in ph_bad if el.tag.endswith("rect")]), 2)

        # 2. Nested inclusive timers exceeding total never inflate phase bar
        nested = {
            "label": "nested.cpp",
            "trace": {
                "totals_ms": {
                    "ExecuteCompiler": 1000.0,
                    "Frontend": 600.0,
                    "Backend": 400.0,
                    "Total Source": 900.0,
                    "Total InstantiateClass": 3500.0,
                }
            },
        }
        r_n = _assert_valid_svg(self, render_trace_svg(nested, theme="dark"), theme="dark")
        ph_n = _groups_by_role(r_n, "phase")[0]
        self.assertEqual(ph_n.attrib["data-state"], "ok")
        track_fill_d = SVG_THEMES["dark"]["track"].lower()
        seg_widths = [
            float(el.attrib["width"])
            for el in ph_n.iter()
            if el.tag.endswith("rect") and (el.attrib.get("fill") or "").lower() != track_fill_d
        ]
        self.assertGreater(len(seg_widths), 0)
        self.assertAlmostEqual(sum(seg_widths), 668.0, places=2)

        # 3. Overlapping raw FE/BE spans parsed by parse_time_trace suppress stack
        with tempfile.TemporaryDirectory(prefix="bssan-overlap-") as td:
            tp = Path(td) / "overlap.json"
            tp.write_text(
                json.dumps(
                    {
                        "traceEvents": [
                            {"ph": "X", "name": "ExecuteCompiler", "ts": 0, "dur": 1000000},
                            {"ph": "X", "name": "Frontend", "ts": 0, "dur": 600000},
                            {"ph": "X", "name": "Backend", "ts": 400000, "dur": 300000},
                        ]
                    }
                ),
                encoding="utf-8",
            )
            parsed_ov = parse_time_trace(tp, top_n=8)
            self.assertTrue(parsed_ov["frontend_backend_overlap"])
            r_ov = _assert_valid_svg(self, render_trace_svg({"label": "ov.cpp", "trace": parsed_ov}, theme="dark"), theme="dark")
            self.assertEqual(_groups_by_role(r_ov, "phase")[0].attrib["data-state"], "unsplit")

        # 4. Two long families sharing a 120-char prefix stay distinct, 7->74ms filtered out at 13893ms, max 8 rows
        shared_prefix = "ns::" + ("very_long_namespace_segment_" * 5)
        self.assertGreaterEqual(len(shared_prefix), 120)
        fam_a = f"{shared_prefix}Alpha::run"
        fam_b = f"{shared_prefix}Beta::run"
        many_fe = [
            {"kind": "InstantiateClass", "family": fam_a[:120], "full_family": fam_a, "count": 10, "self_ms": 600.0},
            {"kind": "InstantiateClass", "family": fam_b[:120], "full_family": fam_b, "count": 10, "self_ms": 500.0},
        ] + [
            {"kind": "InstantiateClass", "family": f"ns::C{i}::work", "full_family": f"ns::C{i}::work", "count": 5, "self_ms": 300.0 - i * 10}
            for i in range(10)
        ]
        b_rep = {
            "label": "w.cpp [main]",
            "trace": {
                "totals_ms": {"ExecuteCompiler": 13893.0, "Frontend": 9000.0, "Backend": 4893.0},
                "top_families_by_self_time": many_fe,
                "top_opt_function_families": [
                    {"family": "ns::tiny_noise", "full_family": "ns::tiny_noise", "count": 1, "total_ms": 7.0},
                    {"family": "ns::big_opt", "full_family": "ns::big_opt", "count": 2, "total_ms": 400.0},
                ],
                "top_run_passes": [{"name": "BigPass", "full_name": "BigPass", "count": 10, "total_ms": 350.0}],
            },
        }
        a_rep = {
            "label": "w.cpp [uq]",
            "trace": {
                "totals_ms": {"ExecuteCompiler": 13893.0, "Frontend": 9000.0, "Backend": 4893.0},
                "top_families_by_self_time": many_fe,
                "top_opt_function_families": [
                    {"family": "ns::tiny_noise", "full_family": "ns::tiny_noise", "count": 1, "total_ms": 74.0},
                    {"family": "ns::big_opt", "full_family": "ns::big_opt", "count": 2, "total_ms": 320.0},
                ],
                "top_run_passes": [{"name": "BigPass", "full_name": "BigPass", "count": 10, "total_ms": 200.0}],
            },
        }
        r_many = _assert_valid_svg(self, render_trace_svg(a_rep, before=b_rep, theme="dark"), theme="dark")
        hs = _groups_by_role(r_many, "hotspot")
        self.assertLessEqual(len(hs), 8)
        row_names = [_visible_texts(g)[0] for g in hs]
        self.assertEqual(len(row_names), len(set(row_names)), "Displayed hotspot names must remain distinct")
        self.assertTrue(any("Alpha::run" in n for n in row_names))
        self.assertTrue(any("Beta::run" in n for n in row_names))
        self.assertNotIn("tiny_noise", "\n".join(_visible_texts(r_many)))

        # Direct formatting test for 7 -> 74 ms with 13,893ms total -> muted "+67 ms"
        self.assertEqual(_format_trace_hotspot_delta(7.0, 74.0, 13893.0), ("+67 ms", "noise"))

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
                        "ast_stats": {"ast_alloc_bytes": 40 * 1024 * 1024, "class_tpl_specs": 1000},
                        "object": {"obj_bytes": 100 * 1024, "sections": {".text": 50 * 1024, ".strtab": 20 * 1024}},
                        "trace": {"max_instantiation_depth": 10, "totals_ms": {"ExecuteCompiler": 750.0, "Frontend": 500.0, "Backend": 250.0}},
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
                        "ast_stats": {"ast_alloc_bytes": 30 * 1024 * 1024, "class_tpl_specs": 800},
                        "object": {"obj_bytes": 80 * 1024, "sections": {".text": 40 * 1024, ".strtab": 16 * 1024}},
                        "trace": {"max_instantiation_depth": 8, "totals_ms": {"ExecuteCompiler": 600.0, "Frontend": 400.0, "Backend": 200.0}},
                    }
                ]
            },
        }
        diff = compute_multi_diff([s0, s1], ["before", "after"])
        for th in ("dark", "light"):
            svg = render_diff_svg(diff, snapshots=[s0, s1], theme=th)
            root = _assert_valid_svg(self, svg, theme=th)
            vis = "\n".join(_visible_texts(root))
            self.assertIn("Change vs baseline", vis)
            self.assertIn("Banned Includes", vis)
            self.assertIn("Removed via lib/util.hpp", vis)
            self.assertIn("<immintrin.h>", vis)
            self.assertIn("Eliminated", vis)
            self.assertIn("Added", vis)
            self.assertNotIn("Pass 1", vis)
            self.assertNotIn("Pass 2", vis)
            self.assertNotIn("Pass 3", vis)
            self.assertNotIn("<marker", svg)

        # Clean empty diff with missing pass1 datasets shows unavailable, zero tornado bars
        clean_diff = compute_multi_diff([{"pass1": {"headers": []}}, {"pass1": {"headers": []}}], ["a", "b"])
        c_root = _assert_valid_svg(self, render_diff_svg(clean_diff, snapshots=[{}, {}], theme="dark"), theme="dark")
        self.assertEqual(len(_groups_by_role(c_root, "tornado-row")), 0)
        self.assertIn("Banned include comparison unavailable", "\n".join(_visible_texts(c_root)))

        # write_svg_outputs with theme="both" produces <stem>-dark.svg and <stem>-light.svg
        with tempfile.TemporaryDirectory(prefix="bssan-svg-out-") as td:
            out = Path(td) / "card.svg"
            written = write_svg_outputs(out, "both", lambda th: render_diff_svg(diff, snapshots=[s0, s1], theme=th))
            self.assertEqual([p.name for p in written], ["card-dark.svg", "card-light.svg"])
            for p in written:
                self.assertTrue(p.is_file())
                _assert_valid_svg(self, p.read_text(encoding="utf-8"))

    def test_diff_svg_acceptance_criteria(self) -> None:
        # 1. Fourth alphabetical TU regression appears; regression survives larger improvement elsewhere;
        #    tornado bar geometry (-50%=80px, +100%=160px, +180%=160px + overflow);
        #    duplicate headers collapse to (+2 same); total_changed_headers=137 preserved.
        diff_data = {
            "labels": ["base", "cand"],
            "pass1": {
                "total_changed_headers": 137,
                "headers": [
                    {"header": "rfl/A.hpp", "pp_loc": [10000, 5000]},   # -50% -> 80px
                    {"header": "rfl/B.hpp", "pp_loc": [10000, 5000]},   # exact duplicate
                    {"header": "rfl/C.hpp", "pp_loc": [10000, 5000]},   # exact duplicate -> (+2 same)
                    {"header": "rfl/Exact100.hpp", "pp_loc": [1000, 2000]},  # +100% -> 160px
                    {"header": "rfl/Over180.hpp", "pp_loc": [1000, 2800]},   # +180% -> 160px + triangle
                    {"header": "rfl/Noise.hpp", "pp_loc": [10000, 10050]},   # noise -> omitted
                ],
            },
            "pass3": {
                "tus": [
                    {
                        "tu": "a_first.cpp",
                        "metrics": {
                            "obj_bytes": {"values": [200 * 1024, 80 * 1024]},  # -60% improvement
                            "max_cfg_blocks": {"values": [198, 261]},           # NOT a cliff warning
                        },
                    },
                    {"tu": "b_second.cpp", "metrics": {"fe_ms": {"values": [1000.0, 1000.0]}}},
                    {"tu": "c_third.cpp", "metrics": {"fe_ms": {"values": [1000.0, 1000.0]}}},
                    {
                        "tu": "d_fourth.cpp",
                        "metrics": {
                            "fe_ms": {"values": [1000.0, 1400.0]},              # 4th TU only FE regression
                            "obj_bytes": {"values": [100 * 1024, 120 * 1024]},  # +20% beats a_first -60%
                        },
                    },
                ]
            },
        }
        root = _assert_valid_svg(self, render_diff_svg(diff_data, snapshots=None, theme="dark"), theme="dark")
        vis = "\n".join(_visible_texts(root))
        self.assertIn("137 changed headers", vis)
        self.assertIn("d_fourth.cpp", vis)
        self.assertIn("rfl/A.hpp (+2 same)", vis)
        self.assertNotIn("rfl/Noise.hpp", vis)
        self.assertEqual(len(_groups_by_role(root, "warning")), 0, "198 -> 261 must produce no warning")

        trows = _groups_by_role(root, "tornado-row")
        # obj_bytes representative MUST be the d_fourth regression (+20%), not a_first (-60%);
        # because both outcomes share d_fourth.cpp, it is hoisted once into section-context
        obj_row = next(g for g in trows if g.attrib.get("data-metric") == "obj_bytes")
        self.assertEqual(obj_row.attrib["data-state"], "bad")
        self.assertIn("d_fourth.cpp", "".join(_title_texts(obj_row)))
        sec_ctx = _groups_by_role(root, "section-context")
        self.assertEqual(len(sec_ctx), 1)
        self.assertIn("d_fourth.cpp", "".join(_visible_texts(sec_ctx[0])))

        # Exactly one zero spine for the populated tornado card
        spines = [el for el in root.iter() if el.attrib.get("data-role") == "zero-spine"]
        self.assertEqual(len(spines), 1)

        # Check exact tornado path data-width / data-x for -50%, +100%, +180%
        by_lbl = {_visible_texts(g)[0]: g for g in trows}
        p50 = next(el for el in by_lbl["rfl/A.hpp (+2 same)"] if el.tag.endswith("path"))
        self.assertAlmostEqual(float(p50.attrib["data-width"]), 80.0, places=2)
        self.assertAlmostEqual(float(p50.attrib["data-x"]), 432.0, places=2)

        p100 = next(el for el in by_lbl["rfl/Exact100.hpp"] if el.tag.endswith("path"))
        self.assertAlmostEqual(float(p100.attrib["data-width"]), 160.0, places=2)
        self.assertAlmostEqual(float(p100.attrib["data-x"]), 512.0, places=2)
        self.assertEqual(len([el for el in by_lbl["rfl/Exact100.hpp"] if el.tag.endswith("polygon")]), 0)

        g180 = by_lbl["rfl/Over180.hpp"]
        p180 = next(el for el in g180 if el.tag.endswith("path"))
        self.assertAlmostEqual(float(p180.attrib["data-width"]), 160.0, places=2)
        self.assertEqual(len([el for el in g180 if el.tag.endswith("polygon")]), 1)
        self.assertIn(">100%", "".join(_visible_texts(g180)))
        self.assertIn("+180.0%", "".join(_title_texts(g180)))

        # 2. Structural warning triggers: 490->501, 600->1201, depth=256
        for mkey, vals in (
            ("max_cfg_blocks", [490, 501]),
            ("max_cfg_blocks", [600, 1201]),
            ("max_instantiation_depth", [100, 256]),
        ):
            wd = {
                "labels": ["a", "b"],
                "pass1": {"headers": []},
                "pass3": {"tus": [{"tu": "u.cpp", "metrics": {mkey: {"values": vals}}}]},
            }
            wr = _assert_valid_svg(self, render_diff_svg(wd, theme="dark"), theme="dark")
            self.assertEqual(len(_groups_by_role(wr, "warning")), 1, f"{mkey} {vals} should warn")

        # 3. Banned includes thresholds + long culprit path retains (+N), equal 252-header populations
        long_cul = "very/deep/nested/directory/with_an_extremely_long_header_filename_0123456789abcdef.hpp"
        shared_bl = ["a_small", "b_small", "c_same", "d_mat", "e_elim", "f_add", "g_inc"]

        def _make_hdrs(counts: dict[str, int], total_n: int = 252) -> list[dict[str, Any]]:
            out_h: list[dict[str, Any]] = []
            for i in range(total_n):
                banned = {}
                culs = {}
                for bn, cnt in counts.items():
                    if i < cnt:
                        cul = long_cul if i < max(1, cnt - 17) else f"extra/c_{i}.hpp"
                        banned[bn] = [f"h_{i}.hpp", cul, f"<{bn}>"]
                        culs[bn] = cul
                out_h.append(
                    {
                        "header": f"h_{i}.hpp",
                        "ok": True,
                        "timed_out": False,
                        "pp_loc": 1000,
                        "banned": banned,
                        "banned_culprits": culs,
                    }
                )
            return out_h

        bs0 = {
            "pass1": {
                "banned_list": shared_bl,
                "headers_scanned": 252,
                "preprocess_failures": 0,
                "headers": _make_hdrs({"a_small": 252, "b_small": 32, "c_same": 29, "d_mat": 60, "e_elim": 1, "g_inc": 100}),
            }
        }
        bs1 = {
            "pass1": {
                "banned_list": shared_bl,
                "headers_scanned": 252,
                "preprocess_failures": 0,
                "headers": _make_hdrs({"a_small": 250, "b_small": 31, "c_same": 29, "d_mat": 57, "f_add": 1, "g_inc": 101}),
            }
        }
        bdiff = compute_multi_diff([bs0, bs1], ["before", "after"])
        br = _assert_valid_svg(self, render_diff_svg(bdiff, snapshots=[bs0, bs1], theme="dark"), theme="dark")
        b_rows = _groups_by_role(br, "banned-row")
        b_row_hdrs = [_visible_texts(g)[0] for g in b_rows]
        self.assertEqual(set(b_row_hdrs), {"<d_mat>", "<e_elim>", "<f_add>", "<g_inc>"})
        self.assertIn("1 unchanged \u00b7 2 small reductions", "\n".join(_visible_texts(br)))
        # Long culprit path retains complete (+17) without dangling (+…
        d_mat_row = next(g for g in b_rows if _visible_texts(g)[0] == "<d_mat>")
        d_mat_vis = "".join(_visible_texts(d_mat_row))
        self.assertIn("(+17)", d_mat_vis)
        self.assertNotIn("(+\u2026", d_mat_vis)

    def test_turn2_shared_fitting_wcag_and_palette(self) -> None:
        # 1. _fit_mono / _fit_mono_chars across budgets 0..150 for varied strings & suffixes
        samples = [
            ("rfl/parsing/very/deep/nested/ParserDuration.hpp", "", True),
            ("rfl/parsing/ParserDuration.hpp", " (+6)", True),
            ("ns::sub::CountFieldsHelper::constructible", " [Class]", True),
            ("plain_identifier_with_numbers_0123456789_abcdef", " #2", True),
            ("a/b", " (+17)", True),
            ('weird<&>"special"/path::item', "", False),
            ("short", " (very-long-suffix)", True),
        ]
        for text, suffix, middle in samples:
            for budget in range(0, 151):
                res = _fit_mono_chars(text, budget, suffix=suffix, middle=middle)
                self.assertLessEqual(
                    len(res), budget, f"Overflow for budget={budget}, text={text!r}, suffix={suffix!r}: {res!r}"
                )
                if suffix and len(suffix) <= budget:
                    self.assertTrue(
                        res.endswith(suffix),
                        f"Suffix lost for budget={budget}, text={text!r}, suffix={suffix!r}: {res!r}",
                    )
                # Also verify pixel-based _fit_mono obeys floor(px / (0.64 * fs))
                px = budget * 0.64 * 12.0 + 0.001
                res_px = _fit_mono(text, px, 12.0, suffix=suffix, middle=middle)
                self.assertLessEqual(len(res_px), budget)

        # 2. WCAG contrast >= 4.5 across complete text/surface matrix on dark & light
        text_tokens = ("fg", "muted", "baseline_text", "blue", "purple", "cyan", "good", "bad", "warn")
        surface_tokens = ("bg", "panel", "panel_alt", "track")
        badge_pairs = (("blue", "blue_bg"), ("good", "good_bg"), ("bad", "bad_bg"), ("warn", "warn_bg"))
        bar_ink_surfaces = ("blue", "purple", "amber")
        for th in ("dark", "light"):
            c = SVG_THEMES[th]
            for tk in text_tokens:
                for sk in surface_tokens:
                    ratio = _wcag_contrast(c[tk], c[sk])
                    self.assertGreaterEqual(
                        ratio, 4.5, f"{th} contrast {tk}({c[tk]})/{sk}({c[sk]}) = {ratio:.3f} < 4.5"
                    )
            for tk, bk in badge_pairs:
                ratio = _wcag_contrast(c[tk], c[bk])
                self.assertGreaterEqual(
                    ratio, 4.5, f"{th} badge contrast {tk}/{bk} = {ratio:.3f} < 4.5"
                )
            for sk in bar_ink_surfaces:
                ratio = _wcag_contrast(c["bar_ink"], c[sk])
                self.assertGreaterEqual(
                    ratio, 4.5, f"{th} bar_ink contrast on {sk} = {ratio:.3f} < 4.5"
                )

        # 3. HTML PALETTE_CSS retains all four themes & exact color declarations
        for theme_name in ("tokyo-night", "one-dark", "mocha", "latte"):
            self.assertIn(f'[data-theme="{theme_name}"]', PALETTE_CSS)
            self.assertIn(theme_name, PALETTE_TOKENS)
            for tok in ("sheet", "field", "ink", "soft", "line", "blue", "green", "amber", "red", "purple", "cyan"):
                self.assertIn(f"--{tok}: {PALETTE_TOKENS[theme_name][tok]};", PALETTE_CSS)
        self.assertIn("<select", THEME_SELECT)

    def test_turn2_diff_validity_superset_culprits_and_layout(self) -> None:
        base_ok = {
            "pass1": {
                "banned_list": ["iostream", "sstream"],
                "headers_scanned": 2,
                "preprocess_failures": 0,
                "headers": [
                    {
                        "header": "lib/a.hpp",
                        "ok": True,
                        "timed_out": False,
                        "pp_loc": 1000,
                        "banned": {"iostream": ["lib/a.hpp", "lib/io.hpp", "<iostream>"]},
                        "banned_culprits": {"iostream": "lib/io.hpp"},
                    },
                    {
                        "header": "lib/b.hpp",
                        "ok": True,
                        "timed_out": False,
                        "pp_loc": 2000,
                        "banned": {},
                        "banned_culprits": {},
                    },
                ],
            },
            "pass3": {"tus": []},
        }

        # 1. Failed candidate (ok=False, 0 LOC, {}) -> NO green LOC, NO elimination, unavailable reason
        cand_failed = {
            "pass1": {
                "banned_list": ["iostream", "sstream"],
                "headers_scanned": 2,
                "preprocess_failures": 1,
                "headers": [
                    {"header": "lib/a.hpp", "ok": False, "timed_out": False, "pp_loc": 0, "banned": {}, "banned_culprits": {}},
                    {"header": "lib/b.hpp", "ok": False, "timed_out": False, "pp_loc": 0, "banned": {}, "banned_culprits": {}},
                ],
            },
            "pass3": {"tus": []},
        }
        diff_fail = compute_multi_diff([base_ok, cand_failed], ["base", "cand"])
        # Direct call without snapshots must ALSO be protected by compute_multi_diff setting None!
        r_fail_nosnap = _assert_valid_svg(self, render_diff_svg(diff_fail, theme="dark"), theme="dark")
        self.assertEqual(len(_groups_by_role(r_fail_nosnap, "tornado-row")), 0)
        self.assertIn("No comparable preprocessed line measurements", "\n".join(_visible_texts(r_fail_nosnap)))

        r_fail = _assert_valid_svg(self, render_diff_svg(diff_fail, snapshots=[base_ok, cand_failed], theme="dark"), theme="dark")
        vis_fail = "\n".join(_visible_texts(r_fail))
        self.assertEqual(len(_groups_by_role(r_fail, "tornado-row")), 0)
        self.assertEqual(len(_groups_by_role(r_fail, "banned-row")), 0)
        self.assertIn("Banned include comparison unavailable", vis_fail)
        self.assertIn("No comparable preprocessed line measurements", vis_fail)
        self.assertIn("unavailable", vis_fail)

        # 2. Repeat with timeout, empty candidate, missing baseline path, changed banned_list, duplicate id, scan-count mismatch
        bad_candidates = [
            # Timeout
            {
                "pass1": {
                    "banned_list": ["iostream", "sstream"],
                    "headers_scanned": 2,
                    "preprocess_failures": 0,
                    "headers": [
                        {"header": "lib/a.hpp", "ok": True, "timed_out": True, "pp_loc": 0, "banned": {}, "banned_culprits": {}},
                        {"header": "lib/b.hpp", "ok": True, "timed_out": False, "pp_loc": 2000, "banned": {}, "banned_culprits": {}},
                    ],
                }
            },
            # Empty candidate
            {"pass1": {"banned_list": ["iostream", "sstream"], "headers_scanned": 0, "preprocess_failures": 0, "headers": []}},
            # Missing baseline path (1/2 covered)
            {
                "pass1": {
                    "banned_list": ["iostream", "sstream"],
                    "headers_scanned": 1,
                    "preprocess_failures": 0,
                    "headers": [{"header": "lib/b.hpp", "ok": True, "timed_out": False, "pp_loc": 2000, "banned": {}, "banned_culprits": {}}],
                }
            },
            # Changed banned_list
            {
                "pass1": {
                    "banned_list": ["sstream"],
                    "headers_scanned": 2,
                    "preprocess_failures": 0,
                    "headers": [
                        {"header": "lib/a.hpp", "ok": True, "timed_out": False, "pp_loc": 1000, "banned": {}, "banned_culprits": {}},
                        {"header": "lib/b.hpp", "ok": True, "timed_out": False, "pp_loc": 2000, "banned": {}, "banned_culprits": {}},
                    ],
                }
            },
            # Duplicate header identity
            {
                "pass1": {
                    "banned_list": ["iostream", "sstream"],
                    "headers_scanned": 2,
                    "preprocess_failures": 0,
                    "headers": [
                        {"header": "lib/a.hpp", "ok": True, "timed_out": False, "pp_loc": 1000, "banned": {}, "banned_culprits": {}},
                        {"header": "lib/a.hpp", "ok": True, "timed_out": False, "pp_loc": 1000, "banned": {}, "banned_culprits": {}},
                    ],
                }
            },
            # Conflicting headers_scanned count
            {
                "pass1": {
                    "banned_list": ["iostream", "sstream"],
                    "headers_scanned": 99,
                    "preprocess_failures": 0,
                    "headers": [
                        {"header": "lib/a.hpp", "ok": True, "timed_out": False, "pp_loc": 1000, "banned": {}, "banned_culprits": {}},
                        {"header": "lib/b.hpp", "ok": True, "timed_out": False, "pp_loc": 2000, "banned": {}, "banned_culprits": {}},
                    ],
                }
            },
        ]
        for idx_bad, bc in enumerate(bad_candidates):
            bd = compute_multi_diff([base_ok, bc], ["base", "cand"])
            rb = _assert_valid_svg(self, render_diff_svg(bd, snapshots=[base_ok, bc], theme="dark"), theme="dark")
            self.assertEqual(len(_groups_by_role(rb, "banned-row")), 0, f"case {idx_bad} must not render banned rows")
            self.assertIn("Banned include comparison unavailable", "\n".join(_visible_texts(rb)))

        # 3. Successful 1000 -> 0 (ok=True) remains legitimate -100.0%; superset preserves valid elimination!
        cand_superset = {
            "pass1": {
                "banned_list": ["sstream", "iostream"],  # different order, same set!
                "headers_scanned": 3,
                "preprocess_failures": 0,
                "headers": [
                    {"header": "lib/a.hpp", "ok": True, "timed_out": False, "pp_loc": 0, "banned": {}, "banned_culprits": {}},
                    {"header": "lib/b.hpp", "ok": True, "timed_out": False, "pp_loc": 2000, "banned": {}, "banned_culprits": {}},
                    {"header": "lib/new_c.hpp", "ok": True, "timed_out": False, "pp_loc": 500, "banned": {}, "banned_culprits": {}},
                ],
            },
            "pass3": {"tus": []},
        }
        diff_sup = compute_multi_diff([base_ok, cand_superset], ["base", "cand"])
        r_sup = _assert_valid_svg(self, render_diff_svg(diff_sup, snapshots=[base_ok, cand_superset], theme="dark"), theme="dark")
        trows_sup = _groups_by_role(r_sup, "tornado-row")
        self.assertEqual(len(trows_sup), 1)
        self.assertEqual(trows_sup[0].attrib["data-state"], "good")
        self.assertIn("\u2212100.0%", "".join(_visible_texts(trows_sup[0])))
        brows_sup = _groups_by_role(r_sup, "banned-row")
        self.assertEqual(len(brows_sup), 1)
        self.assertIn("Eliminated", "".join(_visible_texts(brows_sup[0])))
        self.assertIn("+1 added", "\n".join(_title_texts(r_sup)))

        # 4. common.hpp on 100 headers + new rare.hpp on 1 -> primary is common.hpp, rare.hpp in title;
        #    also test rfl/parsing/ParserDuration.hpp (+6) fits intact!
        def _mk_inc(n_common: int, has_rare: bool) -> dict[str, Any]:
            hdrs = []
            for i in range(101):
                bmap = {}
                cmap = {}
                if i < n_common:
                    bmap["istream"] = [f"h{i}.hpp", "common.hpp", "<istream>"]
                    cmap["istream"] = "common.hpp"
                elif has_rare and i == 100:
                    bmap["istream"] = [f"h{i}.hpp", "rare.hpp", "<istream>"]
                    cmap["istream"] = "rare.hpp"
                if i < 10:
                    cul = "rfl/parsing/ParserDuration.hpp" if i < 4 else f"rfl/other/p{i}.hpp"
                    bmap["format"] = [f"h{i}.hpp", cul, "<format>"]
                    cmap["format"] = cul
                hdrs.append({"header": f"h{i}.hpp", "ok": True, "timed_out": False, "pp_loc": 1000, "banned": bmap, "banned_culprits": cmap})
            return {"pass1": {"banned_list": ["istream", "format"], "headers_scanned": 101, "preprocess_failures": 0, "headers": hdrs}}

        inc0 = _mk_inc(100, False)
        inc1 = _mk_inc(100, True)
        # Drop <format> from 10 -> 7? Wait: make <format> 20->10 so it's a material reduction with (+6) culprits!
        for i in range(10, 20):
            inc0["pass1"]["headers"][i]["banned"]["format"] = [f"h{i}.hpp", "rfl/parsing/ParserDuration.hpp", "<format>"]
            inc0["pass1"]["headers"][i]["banned_culprits"]["format"] = "rfl/parsing/ParserDuration.hpp"
        inc_diff = compute_multi_diff([inc0, inc1], ["base", "cand"])
        r_inc = _assert_valid_svg(self, render_diff_svg(inc_diff, snapshots=[inc0, inc1], theme="dark"), theme="dark")
        b_inc = {_visible_texts(g)[0]: g for g in _groups_by_role(r_inc, "banned-row")}
        ist_vis = "".join(_visible_texts(b_inc["<istream>"]))
        ist_tt = "".join(_title_texts(b_inc["<istream>"]))
        self.assertIn("common.hpp (+1)", ist_vis)
        self.assertNotIn("Added via", ist_vis)
        self.assertIn("rare.hpp (1)", ist_tt)
        self.assertIn("common.hpp (100)", ist_tt)
        fmt_vis = "".join(_visible_texts(b_inc["<format>"]))
        self.assertIn("rfl/parsing/ParserDuration.hpp (+6)", fmt_vis)

        # 5. Summary-only Panel B -> height 68, baseline +48, zero unused legends
        sum0 = {
            "pass1": {
                "banned_list": ["sstream"],
                "headers_scanned": 5,
                "preprocess_failures": 0,
                "headers": [
                    {"header": f"h{i}.hpp", "ok": True, "pp_loc": 1000, "banned": {"sstream": [f"h{i}.hpp", "<sstream>"]}, "banned_culprits": {"sstream": f"h{i}.hpp"}}
                    for i in range(5)
                ],
            }
        }
        sum1 = {
            "pass1": {
                "banned_list": ["sstream"],
                "headers_scanned": 5,
                "preprocess_failures": 0,
                "headers": [
                    {"header": f"h{i}.hpp", "ok": True, "pp_loc": 1000, "banned": {"sstream": [f"h{i}.hpp", "<sstream>"]}, "banned_culprits": {"sstream": f"h{i}.hpp"}}
                    for i in range(5)
                ],
            }
        }
        r_sum = _assert_valid_svg(self, render_diff_svg(compute_multi_diff([sum0, sum1], ["a", "b"]), snapshots=[sum0, sum1], theme="dark"), theme="dark")
        bp = next(g for g in _groups_by_role(r_sum, "panel") if g.attrib.get("data-metric") == "banned-includes")
        bp_rect = next(el for el in bp if el.tag.endswith("rect"))
        self.assertAlmostEqual(float(bp_rect.attrib["height"]), 68.0, places=2)
        bp_y = float(bp_rect.attrib["y"])
        sum_g = _groups_by_role(bp, "banned-summary")[0]
        sum_tx = next(el for el in sum_g if el.tag.endswith("text"))
        self.assertAlmostEqual(float(sum_tx.attrib["y"]), bp_y + 48.0, places=2)
        self.assertEqual(len(_groups_by_role(bp, "legend")), 0)

        # 6. Mixed compile representatives retain distinct TUs & raw precision in tooltips for rep + others
        mixed_diff = {
            "labels": ["base", "cand"],
            "pass1": {"headers": []},
            "pass3": {
                "tus": [
                    {
                        "tu": "tu_alpha.cpp",
                        "metrics": {
                            "obj_bytes": {"values": [200000, 100000]},
                            "fe_ms": {"values": [4000.5, 2500.25]},
                        },
                    },
                    {
                        "tu": "tu_beta.cpp",
                        "metrics": {
                            "obj_bytes": {"values": [300000, 120000]},
                            "fe_ms": {"values": [2000.0, 2600.0]},
                        },
                    },
                ]
            },
        }
        r_mix = _assert_valid_svg(self, render_diff_svg(mixed_diff, theme="dark"), theme="dark")
        # Both rows won by tu_beta.cpp -> shared representative IS hoisted to section-context
        self.assertEqual(len(_groups_by_role(r_mix, "section-context")), 1)
        self.assertIn("tu_beta.cpp", "".join(_visible_texts(_groups_by_role(r_mix, "section-context")[0])))
        # Make obj_bytes won by tu_alpha (-70%) and fe_ms won by tu_beta (+30%) so reps actually differ -> NOT hoisted
        mixed_diff["pass3"]["tus"][0]["metrics"]["obj_bytes"]["values"] = [300000, 90000]
        r_mix2 = _assert_valid_svg(self, render_diff_svg(mixed_diff, theme="dark"), theme="dark")
        self.assertEqual(len(_groups_by_role(r_mix2, "section-context")), 0)
        mtrows2 = {g.attrib["data-metric"]: g for g in _groups_by_role(r_mix2, "tornado-row")}
        self.assertIn("tu_alpha.cpp", "".join(_visible_texts(mtrows2["obj_bytes"])))
        self.assertIn("tu_beta.cpp", "".join(_visible_texts(mtrows2["fe_ms"])))
        obj_tt = "".join(_title_texts(mtrows2["obj_bytes"]))
        self.assertIn("300,000 B", obj_tt)
        self.assertIn("90,000 B", obj_tt)
        self.assertIn("\u2212210,000 B", obj_tt)
        self.assertIn("120,000 B", obj_tt)  # other material TU raw bytes!
        fe_tt = "".join(_title_texts(mtrows2["fe_ms"]))
        self.assertIn("4,000.50 ms", fe_tt)
        self.assertIn("2,500.25 ms", fe_tt)
        self.assertIn("\u22121,500.25 ms", fe_tt)

    def test_turn2_trace_semantics_closure_and_diagnostics(self) -> None:
        # 1. Legacy inclusive-only fixture -> "Frontend · inclusive template time", no exclusive heading
        legacy_incl = {
            "label": "legacy.cpp",
            "trace": {
                "totals_ms": {"ExecuteCompiler": 988.0, "Frontend": 700.0, "Backend": 288.0},
                "top_templates_by_time": [
                    {"kind": "InstantiateClass", "name": "ns::OldTpl<...>", "count": 10, "total_ms": 400.0}
                ],
            },
        }
        r_leg = _assert_valid_svg(self, render_trace_svg(legacy_incl, theme="dark"), theme="dark")
        vis_leg = "\n".join(_visible_texts(r_leg))
        self.assertIn("Frontend \u00b7 inclusive template time", vis_leg)
        self.assertNotIn("Frontend \u00b7 exclusive self time", vis_leg)

        # 2. Mixed measurement types (before exclusive, after inclusive-only) never cross-pair
        tr_excl = {
            "label": "m.cpp [before]",
            "trace": {
                "totals_ms": {"ExecuteCompiler": 2000.0, "Frontend": 1500.0, "Backend": 500.0},
                "top_families_by_self_time": [
                    {"kind": "InstantiateClass", "family": "ns::Foo<...>", "full_family": "ns::Foo<...>", "count": 5, "self_ms": 300.0}
                ],
            },
        }
        tr_incl_only = {
            "label": "m.cpp [after]",
            "trace": {
                "totals_ms": {"ExecuteCompiler": 2000.0, "Frontend": 1500.0, "Backend": 500.0},
                "top_templates_by_time": [
                    {"kind": "InstantiateClass", "name": "ns::Foo<...>", "count": 5, "total_ms": 900.0}
                ],
            },
        }
        r_mix = _assert_valid_svg(self, render_trace_svg(tr_incl_only, before=tr_excl, theme="dark"), theme="dark")
        hs_mix = _groups_by_role(r_mix, "hotspot")
        self.assertEqual(len(hs_mix), 1)
        self.assertEqual(hs_mix[0].attrib["data-state"], "missing")
        self.assertIn("Before only", _visible_texts(hs_mix[0]))
        self.assertIn("inclusive template time", "".join(_title_texts(hs_mix[0])))

        # 3. ExecuteCompiler 0->1000, 0->0, 0.4ms, absent, nonfinite remain distinct
        r_0_1000 = _assert_valid_svg(
            self,
            render_trace_svg(
                {"label": "a", "trace": {"totals_ms": {"ExecuteCompiler": 1000.0, "Frontend": 600.0, "Backend": 400.0}}},
                before={"label": "b", "trace": {"totals_ms": {"ExecuteCompiler": 0.0, "Frontend": 0.0, "Backend": 0.0}}},
                theme="dark",
            ),
            theme="dark",
        )
        h_0_1000 = _groups_by_role(r_0_1000, "hero")[0]
        self.assertEqual(h_0_1000.attrib["data-state"], "new")
        self.assertNotIn("Compiler total unavailable", "".join(_visible_texts(h_0_1000)))
        self.assertIn("new", "".join(_visible_texts(h_0_1000)))

        r_0_0 = _assert_valid_svg(
            self,
            render_trace_svg(
                {"label": "a", "trace": {"totals_ms": {"ExecuteCompiler": 0.0}}},
                before={"label": "b", "trace": {"totals_ms": {"ExecuteCompiler": 0.0}}},
                theme="dark",
            ),
            theme="dark",
        )
        h_0_0 = _groups_by_role(r_0_0, "hero")[0]
        self.assertEqual(h_0_0.attrib["data-state"], "same")
        self.assertIn("same", "".join(_visible_texts(h_0_0)))
        self.assertNotIn("Compiler total unavailable", "".join(_visible_texts(r_0_0)))

        r_04 = _assert_valid_svg(
            self,
            render_trace_svg({"label": "a", "trace": {"totals_ms": {"ExecuteCompiler": 0.4}}}, theme="dark"),
            theme="dark",
        )
        self.assertIn("0.4 ms", "\n".join(_visible_texts(r_04)))

        for bad_exec in (None, float("nan"), float("inf"), -5.0, True):
            r_inv = _assert_valid_svg(
                self,
                render_trace_svg({"label": "a", "trace": {"totals_ms": {"ExecuteCompiler": bad_exec}}}, theme="dark"),
                theme="dark",
            )
            self.assertEqual(_groups_by_role(r_inv, "hero")[0].attrib["data-state"], "missing")

        # 4. 51ms before-only without before denominator suppressed when After=20,000ms; retained when neither has denominator
        tr_b51 = {
            "label": "x [before]",
            "trace": {
                "totals_ms": {},
                "top_families_by_self_time": [
                    {"kind": "InstantiateClass", "family": "ns::E51", "full_family": "ns::E51", "count": 1, "self_ms": 51.0},
                    {"kind": "InstantiateClass", "family": "ns::E49", "full_family": "ns::E49", "count": 1, "self_ms": 49.0},
                ],
            },
        }
        tr_a20k = {"label": "x [after]", "trace": {"totals_ms": {"ExecuteCompiler": 20000.0, "Frontend": 15000.0, "Backend": 5000.0}}}
        r_sup51 = _assert_valid_svg(self, render_trace_svg(tr_a20k, before=tr_b51, theme="dark"), theme="dark")
        self.assertEqual(len(_groups_by_role(r_sup51, "hotspot")), 0)
        # Empty hotspot panel -> NO hotspot legend swatches
        hs_panel = next(g for g in _groups_by_role(r_sup51, "panel") if g.attrib.get("data-metric") == "hotspots")
        self.assertEqual(len(_groups_by_role(hs_panel, "legend")), 0)

        tr_anone = {"label": "x [after]", "trace": {"totals_ms": {}}}
        r_keep51 = _assert_valid_svg(self, render_trace_svg(tr_anone, before=tr_b51, theme="dark"), theme="dark")
        hs_k51 = _groups_by_role(r_keep51, "hotspot")
        self.assertEqual(len(hs_k51), 1)
        self.assertIn("E51", "".join(_visible_texts(hs_k51[0])))
        # Single-sided hotspot legend contains ONLY Before (not After!)
        hs_panel2 = next(g for g in _groups_by_role(r_keep51, "panel") if g.attrib.get("data-metric") == "hotspots")
        hs_leg2 = [t for g in _groups_by_role(hs_panel2, "legend") for t in _visible_texts(g)]
        self.assertEqual(hs_leg2, ["Before"])

        # 5. Live closure normalization -> exact 48-char label
        live_closure = "rfl::internal::cpp20::CountFieldsHelper<...>::constructible(...)::(...)::operator(...)<...>"
        norm_closure = _shorten_cpp_symbol(live_closure, max_chars=52)
        self.assertEqual(norm_closure, "CountFieldsHelper::constructible \u2192 \u03bb::operator()")
        self.assertEqual(len(norm_closure), 48)

        # 6. Panel A height: 86 without diagnostics, 104 with 1 line; active vs resolved colors & evidence titles
        clean_b = {"label": "c [b]", "trace": {"totals_ms": {"ExecuteCompiler": 1000.0, "Frontend": 600.0, "Backend": 400.0}}, "smells": []}
        clean_a = {"label": "c [a]", "trace": {"totals_ms": {"ExecuteCompiler": 800.0, "Frontend": 500.0, "Backend": 300.0}}, "smells": []}
        r_nodiag = _assert_valid_svg(self, render_trace_svg(clean_a, before=clean_b, theme="dark"), theme="dark")
        pa_0 = next(g for g in _groups_by_role(r_nodiag, "panel") if g.attrib.get("data-metric") == "phases")
        self.assertAlmostEqual(float(next(el for el in pa_0 if el.tag.endswith("rect")).attrib["height"]), 86.0, places=2)

        diag_b = dict(
            clean_b,
            smells=[
                {
                    "id": "std-tuple-recursive-blowup",
                    "summary": "tuple blowup in before",
                    "details": {"threshold": 20, "total_count": 120, "total_self_ms": 410.5},
                }
            ],
        )
        diag_a = dict(
            clean_a,
            smells=[
                {
                    "id": "lambda-pack-explosion",
                    "summary": "closure explosion",
                    "details": {
                        "threshold": 50,
                        "total_count": 64,
                        "total_self_ms": 220.25,
                        "top_families": [{"family": live_closure, "count": 64, "self_ms": 220.25}],
                    },
                }
            ],
        )
        r_1diag = _assert_valid_svg(self, render_trace_svg(diag_a, before=diag_b, theme="dark"), theme="dark")
        pa_1 = next(g for g in _groups_by_role(r_1diag, "panel") if g.attrib.get("data-metric") == "phases")
        self.assertAlmostEqual(float(next(el for el in pa_1 if el.tag.endswith("rect")).attrib["height"]), 104.0, places=2)
        dgroups = _groups_by_role(pa_1, "diagnostic")
        self.assertEqual(len(dgroups), 2)
        warn_g = next(g for g in dgroups if g.attrib["data-state"] == "warn")
        res_g = next(g for g in dgroups if g.attrib["data-state"] == "resolved")
        self.assertEqual(next(el for el in warn_g if el.tag.endswith("text")).attrib["fill"], SVG_THEMES["dark"]["warn"])
        self.assertEqual(next(el for el in res_g if el.tag.endswith("text")).attrib["fill"], SVG_THEMES["dark"]["muted"])
        self.assertIn("64x", "".join(_title_texts(warn_g)))
        self.assertIn("220.25 ms", "".join(_title_texts(warn_g)))
        self.assertIn("120x", "".join(_title_texts(res_g)))

    def test_turn2_matrix_aliases_legends_endpoints_and_states(self) -> None:
        # 1. 2, 3, 4 (exact reported names), and 7 long colliding variant names
        v4 = [
            "origin/main-baseline",
            "feature/pass1-cleanup",
            "feature/pass2-templates",
            "origin/upstream-queue",
        ]
        v7 = [
            *v4,
            "release/candidate-branch-common-suffix-alpha",
            "release/candidate-branch-common-suffix-beta",
            "release/candidate-branch-common-suffix-gamma",
        ]
        for vlist in (v4[:2], v4[:3], v4, v7):
            aliases = _build_matrix_variant_aliases(vlist, budget=9)
            self.assertEqual(len(aliases), len(vlist))
            self.assertEqual(len(set(aliases.values())), len(vlist), f"Alias collision for {vlist}: {aliases}")
            for vn, al in aliases.items():
                self.assertLessEqual(len(al), 9, f"Alias too long: {vn} -> {al}")
                self.assertGreaterEqual(len(al), 1)

            rep_v = {
                "variants": [{"label": vn, "rev": f"aaa{i:05d}"} for i, vn in enumerate(vlist)],
                "compilers": ["clang++:-O2"],
                "tus": ["minimal", "wide64"],
                "rows": [
                    {
                        "tu": tu,
                        "variant": vn,
                        "compiler": "clang++:-O2",
                        "ok": True,
                        "wall_s": 1.5 + 0.2 * i,
                        "rss_mb": 200.0 + 10.0 * i,
                        "obj_bytes": 50000 + 4000 * i,
                        "sections": {".text": 20000, ".strtab": 10000},
                    }
                    for tu in ("minimal", "wide64")
                    for i, vn in enumerate(vlist)
                ],
            }
            for th in ("dark", "light"):
                root = _assert_valid_svg(self, render_matrix_svg(rep_v, theme=th), theme=th)
                # Consistent alias across Wall, RSS, Object row labels
                for metric in ("wall_s", "rss_mb", "obj_bytes"):
                    bars = [g for g in _groups_by_role(root, "matrix-bar") if g.attrib.get("data-metric") == metric]
                    for b in bars:
                        vn = b.attrib["data-variant"]
                        self.assertEqual(_visible_texts(b)[0], aliases[vn])

                # Check legend bounds <= 468 (RSS) and <= 946 (Wall/Object), equal lower panel heights
                panels = {g.attrib["data-metric"]: g for g in _groups_by_role(root, "panel")}
                rss_h = float(next(el for el in panels["rss_mb"] if el.tag.endswith("rect")).attrib["height"])
                obj_h = float(next(el for el in panels["obj_bytes"] if el.tag.endswith("rect")).attrib["height"])
                self.assertAlmostEqual(rss_h, obj_h, places=2)

                for mkey, x_min, x_max in (("wall_s", 34.0, 946.0), ("rss_mb", 34.0, 468.0), ("obj_bytes", 512.0, 946.0)):
                    legs = _groups_by_role(panels[mkey], "legend")
                    if legs:
                        ys = sorted({float(t.attrib["y"]) for t in legs[0].iter() if t.tag.endswith("text")})
                        if len(ys) > 1:
                            for y1, y2 in zip(ys, ys[1:]):
                                self.assertAlmostEqual(y2 - y1, 18.0, places=2)
                        for r_el in legs[0].iter():
                            if r_el.tag.endswith("rect"):
                                rx = float(r_el.attrib["x"])
                                rw = float(r_el.attrib["width"])
                                self.assertGreaterEqual(rx, x_min - 0.01)
                                self.assertLessEqual(rx + rw, x_max + 0.01)

        # 2. Declared [a, b] with unexpected c (a=2, b=4, c=1) -> red a -> b (+100.0%), never green a -> c!
        rep_undecl = {
            "variants": [{"label": "a"}, {"label": "b"}],
            "compilers": ["clang++:-O2"],
            "tus": ["tu1"],
            "rows": [
                {"tu": "tu1", "variant": "a", "compiler": "clang++:-O2", "ok": True, "wall_s": 2.0, "rss_mb": 100.0, "obj_bytes": 10000},
                {"tu": "tu1", "variant": "b", "compiler": "clang++:-O2", "ok": True, "wall_s": 4.0, "rss_mb": 100.0, "obj_bytes": 10000},
                {"tu": "tu1", "variant": "c", "compiler": "clang++:-O2", "ok": True, "wall_s": 1.0, "rss_mb": 100.0, "obj_bytes": 10000},
            ],
        }
        r_und = _assert_valid_svg(self, render_matrix_svg(rep_undecl, theme="dark"), theme="dark")
        h_und = _groups_by_role(r_und, "hero")[0]
        self.assertEqual(h_und.attrib["data-state"], "bad")
        self.assertIn("+100.0%", "".join(_visible_texts(h_und)))
        self.assertIn("1 undeclared variant omitted", "\n".join(_visible_texts(r_und)))
        self.assertNotIn("c", [g.attrib.get("data-variant") for g in _groups_by_role(r_und, "matrix-bar")])

        # 3. Missing, failed, zero, new baseline + failure pills + contradictory sections + exact 4-decimal deltas
        rep_states = {
            "variants": [{"label": "base"}, {"label": "cand"}],
            "compilers": ["clang++:-O2"],
            "tus": ["fail_base", "zero_base", "exact_prec", "contradict"],
            "rows": [
                # Failed baseline: data-baseline=true AND data-state=fail, pill with no track
                {"tu": "fail_base", "variant": "base", "compiler": "clang++:-O2", "ok": False, "status": "TIMEOUT", "error": "exceeded 60s"},
                {"tu": "fail_base", "variant": "cand", "compiler": "clang++:-O2", "ok": False, "status": "INTERNAL_COMPILER_ERROR_VERY_LONG_STATUS_0123456789"},
                # Zero baseline -> positive candidate (new)
                {"tu": "zero_base", "variant": "base", "compiler": "clang++:-O2", "ok": True, "wall_s": 0.0, "rss_mb": 0.0, "obj_bytes": 0},
                {"tu": "zero_base", "variant": "cand", "compiler": "clang++:-O2", "ok": True, "wall_s": 1.0, "rss_mb": 100.0, "obj_bytes": 8192},
                # Exact 4-decimal delta: 1.4384 -> 1.2976 => Δ −0.1408s
                {"tu": "exact_prec", "variant": "base", "compiler": "clang++:-O2", "ok": True, "wall_s": 1.4384, "rss_mb": 200.25, "obj_bytes": 652488, "sections": {".text": 300000, ".strtab": 200000}},
                {"tu": "exact_prec", "variant": "cand", "compiler": "clang++:-O2", "ok": True, "wall_s": 1.2976, "rss_mb": 180.12, "obj_bytes": 105600, "sections": {".text": 50000, ".strtab": 30000}},
                # Contradictory sections: section sum > obj_bytes -> cyan Total bar, no false .text/Other
                {"tu": "contradict", "variant": "base", "compiler": "clang++:-O2", "ok": True, "wall_s": 9.2441, "rss_mb": None, "obj_bytes": 10000, "sections": {".text": 8000, ".strtab": 5000}},
                {"tu": "contradict", "variant": "cand", "compiler": "clang++:-O2", "ok": True, "wall_s": 7.2739, "rss_mb": 150.0, "obj_bytes": 10000, "sections": {".text": 8000, ".strtab": 5000}},
            ],
        }
        r_st = _assert_valid_svg(self, render_matrix_svg(rep_states, theme="dark"), theme="dark")
        mbars = _groups_by_role(r_st, "matrix-bar")
        # Failed baseline across all 3 metrics has data-baseline="true" and data-state="fail" and exactly 1 rect (pill, no track!)
        for metric in ("wall_s", "rss_mb", "obj_bytes"):
            fb = next(g for g in mbars if g.attrib["data-group"] == "fail_base" and g.attrib["data-variant"] == "base" and g.attrib["data-metric"] == metric)
            self.assertEqual(fb.attrib["data-baseline"], "true")
            self.assertEqual(fb.attrib["data-state"], "fail")
            pill_rects = [el for el in fb.iter() if el.tag.endswith("rect")]
            self.assertEqual(len(pill_rects), 1, "Failed row must render only bad_bg pill without underlying track")
            self.assertEqual(pill_rects[0].attrib["fill"], SVG_THEMES["dark"]["bad_bg"])
            self.assertAlmostEqual(float(pill_rects[0].attrib["height"]), 20.0, places=2)

        # Exact 4-decimal delta & aggregate 10.6825 -> 8.5715 (Wait: 1.4384+9.2441=10.6825, 1.2976+7.2739=8.5715!)
        ex_w = next(g for g in mbars if g.attrib["data-group"] == "exact_prec" and g.attrib["data-variant"] == "cand" and g.attrib["data-metric"] == "wall_s")
        self.assertIn("\u0394 \u22120.1408s", "".join(_title_texts(ex_w)))
        ex_o = next(g for g in mbars if g.attrib["data-group"] == "exact_prec" and g.attrib["data-variant"] == "cand" and g.attrib["data-metric"] == "obj_bytes")
        self.assertIn("\u0394 \u2212546,888 B", "".join(_title_texts(ex_o)))

        # Contradictory section row gets solid cyan Total bar (no .text blue or Other slate) and keyed Total in legend
        con_o = next(g for g in mbars if g.attrib["data-group"] == "contradict" and g.attrib["data-variant"] == "cand" and g.attrib["data-metric"] == "obj_bytes")
        track_d = SVG_THEMES["dark"]["track"].lower()
        con_fills = {(el.attrib.get("fill") or "").lower() for el in con_o.iter() if el.tag.endswith("rect") and (el.attrib.get("fill") or "").lower() != track_d}
        self.assertEqual(con_fills, {SVG_THEMES["dark"]["cyan"].lower()})
        self.assertIn("13,000 B", "".join(_title_texts(con_o)))
        self.assertIn("10,000 B", "".join(_title_texts(con_o)))
        obj_panel = next(g for g in _groups_by_role(r_st, "panel") if g.attrib.get("data-metric") == "obj_bytes")
        obj_leg_txt = [t for g in _groups_by_role(obj_panel, "legend") for t in _visible_texts(g)]
        self.assertIn("Total", obj_leg_txt)

        # Aggregate 10.6825 -> 8.5715 (without zero_base adding 0->1: test clean 2-TU aggregate directly!)
        rep_agg = {
            "variants": [{"label": "main"}, {"label": "uq"}],
            "compilers": ["clang++:-O2"],
            "tus": ["t1", "t2"],
            "rows": [
                {"tu": "t1", "variant": "main", "compiler": "clang++:-O2", "ok": True, "wall_s": 1.4384},
                {"tu": "t1", "variant": "uq", "compiler": "clang++:-O2", "ok": True, "wall_s": 1.2976},
                {"tu": "t2", "variant": "main", "compiler": "clang++:-O2", "ok": True, "wall_s": 9.2441},
                {"tu": "t2", "variant": "uq", "compiler": "clang++:-O2", "ok": True, "wall_s": 7.2739},
            ],
        }
        r_agg = _assert_valid_svg(self, render_matrix_svg(rep_agg, theme="dark"), theme="dark")
        h_agg_tt = "".join(_title_texts(_groups_by_role(r_agg, "hero")[0]))
        self.assertIn("10.6825s \u2192 8.5715s", h_agg_tt)
        self.assertIn("\u0394 \u22122.1110s", h_agg_tt)

    def test_turn3_legend_calibrated_advances(self) -> None:
        from bssan.svg import _layout_legend, _render_legend

        # 1. Build legend: Slowest TU swatch x=870.156, text ends at 946, textLength=60.844
        b_rep = {
            "label": "build-a",
            "wall_ms": 5000,
            "total_cpu_ms": 5000,
            "total_targets": 4,
            "tu_count": 2,
            "pch_count": 1,
            "link_count": 1,
            "effective_parallelism": 1.0,
            "peak_concurrency": 1,
            "events": [
                {"output": "p.pch", "display_name": "p.pch", "kind": "pch", "rel_start_ms": 0, "rel_end_ms": 1000, "dur_ms": 1000, "lane": 0},
                {"output": "a.cpp.o", "display_name": "a.cpp", "kind": "compile", "rel_start_ms": 1000, "rel_end_ms": 2000, "dur_ms": 1000, "lane": 0},
                {"output": "slow.cpp.o", "display_name": "slow.cpp", "kind": "compile", "rel_start_ms": 2000, "rel_end_ms": 4000, "dur_ms": 2000, "lane": 0},
                {"output": "app", "display_name": "app", "kind": "link", "rel_start_ms": 4000, "rel_end_ms": 5000, "dur_ms": 1000, "lane": 0},
            ],
        }
        for th in ("dark", "light"):
            with self.subTest(card="build", theme=th):
                root = _assert_valid_svg(self, render_build_svg(b_rep, theme=th), theme=th)
                leg = _groups_by_role(root, "legend")[0]
                rects = [el for el in leg if el.tag.endswith("rect")]
                texts = [el for el in leg if el.tag.endswith("text")]
                self.assertEqual([t.text for t in texts], ["Compile", "PCH", "Link", "Slowest TU"])
                # Final entry: exact swatch x 870.156, text x 946, textLength 60.844, 5px gap
                self.assertAlmostEqual(float(rects[-1].attrib["x"]), 870.156, places=3)
                self.assertAlmostEqual(float(texts[-1].attrib["x"]), 946.0, places=3)
                self.assertEqual(texts[-1].attrib.get("text-anchor"), "end")
                self.assertAlmostEqual(float(texts[-1].attrib["textLength"]), 60.844, places=3)
                self.assertEqual(texts[-1].attrib.get("lengthAdjust"), "spacingAndGlyphs")
                gap_last = (float(texts[-1].attrib["x"]) - float(texts[-1].attrib["textLength"])) - (float(rects[-1].attrib["x"]) + 10.0)
                self.assertAlmostEqual(gap_last, 5.0, places=3)
                # Non-final entries preserve native typography (no textLength) & exact 5px swatch gap
                for r_el, t_el in zip(rects[:-1], texts[:-1]):
                    self.assertNotIn("textLength", t_el.attrib)
                    self.assertAlmostEqual(float(t_el.attrib["x"]) - (float(r_el.attrib["x"]) + 10.0), 5.0, places=3)

        # 2. Matrix 2-, 4-, and 7-variant legends: exact calibrated swatch alignment & preserved wrapping
        v7 = [
            "origin/main-baseline",
            "feature/pass1-cleanup",
            "feature/pass2-templates",
            "feature/pass3-constexpr",
            "feature/pass4-views",
            "feature/pass5-parsers",
            "origin/upstream-queue",
        ]
        for n_vars, vlist in ((2, [v7[0], v7[-1]]), (4, [v7[0], v7[1], v7[2], v7[-1]]), (7, v7)):
            rep_m = {
                "variants": [{"label": vn} for vn in vlist],
                "compilers": ["clang++:-O2"],
                "tus": ["minimal", "wide64"],
                "rows": [
                    {
                        "tu": tu,
                        "variant": vn,
                        "compiler": "clang++:-O2",
                        "ok": True,
                        "wall_s": 2.0 + 0.1 * i,
                        "rss_mb": 150.0 + 5.0 * i,
                        "obj_bytes": 40000 + 1000 * i,
                        "sections": {".text": 15000, ".strtab": 10000, ".debug": 5000},
                    }
                    for tu in ("minimal", "wide64")
                    for i, vn in enumerate(vlist)
                ],
            }
            for th in ("dark", "light"):
                with self.subTest(card="matrix", n_vars=n_vars, theme=th):
                    root = _assert_valid_svg(self, render_matrix_svg(rep_m, theme=th), theme=th)
                    panels = {g.attrib["data-metric"]: g for g in _groups_by_role(root, "panel")}
                    rss_leg = _groups_by_role(panels["rss_mb"], "legend")[0]
                    r_rects = [el for el in rss_leg if el.tag.endswith("rect")]
                    r_texts = [el for el in rss_leg if el.tag.endswith("text")]
                    # Last entry on final RSS line is upst…ueue (9 mono chars) ending at 468 -> swatch x 393.397
                    if n_vars >= 4:
                        self.assertEqual(r_texts[-1].text, "upst\u2026ueue")
                        self.assertAlmostEqual(float(r_rects[-1].attrib["x"]), 393.397, places=3)
                        self.assertAlmostEqual(float(r_texts[-1].attrib["x"]), 468.0, places=3)
                        self.assertAlmostEqual(float(r_texts[-1].attrib["textLength"]), 6.6226 * 9, places=3)
                    # Check every line's end-anchored entry has exact 5px swatch-to-text gap
                    by_y: dict[float, tuple[list[ET.Element], list[ET.Element]]] = {}
                    for r_el, t_el in zip(r_rects, r_texts):
                        yk = round(float(t_el.attrib["y"]), 1)
                        by_y.setdefault(yk, ([], []))
                        by_y[yk][0].append(r_el)
                        by_y[yk][1].append(t_el)
                    for lr, lt in by_y.values():
                        self.assertAlmostEqual(float(lt[-1].attrib["x"]), 468.0, places=3)
                        tl = float(lt[-1].attrib["textLength"])
                        gap = (468.0 - tl) - (float(lr[-1].attrib["x"]) + 10.0)
                        self.assertAlmostEqual(gap, 5.0, places=3)
                        for r_i, t_i in zip(lr[:-1], lt[:-1]):
                            self.assertNotIn("textLength", t_i.attrib)
                            self.assertAlmostEqual(float(t_i.attrib["x"]) - (float(r_i.attrib["x"]) + 10.0), 5.0, places=3)
                    if n_vars == 7:
                        self.assertEqual(sorted(by_y.keys()), [583.0, 601.0])

        # 3. Unknown sans label falls back to conservative width and still satisfies exact 5px gap
        lay = _layout_legend([("CustomMetric", "#7aa2f7")], inline_max_w=400.0, full_max_w=400.0, mono=False)
        frag = ET.fromstring(_render_legend(lay, x_right=946.0, inline_y=91.0, dedicated_y=109.0, c=SVG_THEMES["dark"]))
        r0 = next(el for el in frag if el.tag.endswith("rect"))
        t0 = next(el for el in frag if el.tag.endswith("text"))
        self.assertAlmostEqual((946.0 - float(t0.attrib["textLength"])) - (float(r0.attrib["x"]) + 10.0), 5.0, places=3)

        # 4. Trace & Diff legends also calibrate end-anchored swatches cleanly
        tr_b = {"label": "t [b]", "trace": {"totals_ms": {"ExecuteCompiler": 1000.0, "Frontend": 600.0, "Backend": 350.0}}}
        tr_a = {"label": "t [a]", "trace": {"totals_ms": {"ExecuteCompiler": 800.0, "Frontend": 500.0, "Backend": 280.0}}}
        rt = _assert_valid_svg(self, render_trace_svg(tr_a, before=tr_b, theme="dark"), theme="dark")
        p_leg = _groups_by_role(rt, "legend")[0]
        pr, pt = [el for el in p_leg if el.tag.endswith("rect")], [el for el in p_leg if el.tag.endswith("text")]
        self.assertEqual(pt[-1].text, "Other")
        self.assertAlmostEqual((946.0 - float(pt[-1].attrib["textLength"])) - (float(pr[-1].attrib["x"]) + 10.0), 5.0, places=3)

    def test_turn3_dual_context_compiler_tokens(self) -> None:
        def _mk(lbl: str, wall: int) -> dict[str, Any]:
            return {
                "label": lbl,
                "wall_ms": wall,
                "total_cpu_ms": wall,
                "effective_parallelism": 1.0,
                "peak_concurrency": 1,
                "tu_count": 1,
                "events": [
                    {"output": "u.cpp.o", "display_name": "u.cpp", "source_rel": "u.cpp", "kind": "compile", "rel_start_ms": 0, "rel_end_ms": wall, "dur_ms": wall, "lane": 0}
                ],
            }

        # 1. Exact long dual fixture preserves gcc-14.2.0 / clang-19.1.7 and -lto / -thinlto
        lgcc = "build-release-gcc-14.2.0-libstdc++-x86_64-linux-gnu-lto"
        lclang = "build-release-clang-19.1.7-libc++-x86_64-linux-gnu-thinlto"
        for th in ("dark", "light"):
            with self.subTest(case="long_versioned", theme=th):
                root = _assert_valid_svg(self, render_build_svg(_mk(lclang, 5200), before=_mk(lgcc, 9700), theme=th), theme=th)
                ctx_g = _groups_by_role(root, "context")[0]
                txts = [el.text or "" for el in ctx_g if el.tag.endswith("text")]
                self.assertEqual(len(txts), 2)
                self.assertIn("gcc-14.2.0", txts[0])
                self.assertIn("-lto", txts[0])
                self.assertIn("clang-19.1.7", txts[1])
                self.assertIn("-thinlto", txts[1])
                # Complete raw labels preserved in title
                ctitle = "".join(_title_texts(ctx_g))
                self.assertIn(lgcc, ctitle)
                self.assertIn(lclang, ctitle)

        # 2. Unversioned compilers & different prefixes (g++ vs clang-cl)
        ugcc = "ci-pipeline-production-linux-x86_64-release-g++-libstdc++-strip-symbols"
        ucl = "ci-pipeline-production-linux-x86_64-release-clang-cl-libcxx-strip-symbols"
        root_u = _assert_valid_svg(self, render_build_svg(_mk(ucl, 5000), before=_mk(ugcc, 9000), theme="dark"), theme="dark")
        ctx_u = [el.text or "" for el in _groups_by_role(root_u, "context")[0] if el.tag.endswith("text")]
        self.assertIn("g++", ctx_u[0])
        self.assertIn("clang-cl", ctx_u[1])

        # 3. Tight budget where long version cannot fit still preserves compiler family
        from bssan.svg import _fit_dual_toolchain_label
        tight = _fit_dual_toolchain_label(
            "prefix-shared-clang-19.1.7.20261215-extra-tail",
            "prefix-shared-gcc-14.2.0.20261215-extra-tail",
            10,
        )
        self.assertLessEqual(len(tight), 10)
        self.assertIn("clang", tight)

        # 4. Short primary labels stay completely unchanged
        sgcc = "rfl-ci-fix805-gcc"
        sclang = "rfl-ci-fix805-clang"
        root_s = _assert_valid_svg(self, render_build_svg(_mk(sclang, 5200), before=_mk(sgcc, 9700), theme="dark"), theme="dark")
        ctx_s = [el.text or "" for el in _groups_by_role(root_s, "context")[0] if el.tag.endswith("text")]
        self.assertEqual(ctx_s, [f"A \u00b7 {sgcc}", f"B \u00b7 {sclang}"])

    def test_turn3_diff_supplied_incomplete_snapshots(self) -> None:
        valid_snap = {
            "pass1": {
                "banned_list": ["iostream"],
                "headers_scanned": 1,
                "preprocess_failures": 0,
                "headers": [
                    {
                        "header": "x.hpp",
                        "ok": True,
                        "timed_out": False,
                        "pp_loc": 1000,
                        "banned": {"iostream": ["x.hpp", "<iostream>"]},
                        "banned_culprits": {"iostream": "x.hpp"},
                    }
                ],
            },
            "pass3": {"tus": []},
        }
        diff_with_fake_zero = {
            "labels": ["base", "cand"],
            "pass1": {
                "total_changed_headers": 1,
                "headers": [{"header": "x.hpp", "pp_loc": [1000, 0]}],
            },
            "pass3": {
                "tus": [
                    {
                        "tu": "u.cpp",
                        "metrics": {"obj_bytes": {"values": [200 * 1024, 100 * 1024]}},
                    }
                ]
            },
        }
        bad_endpoints: list[tuple[str, Any]] = [
            ("empty_dict", {}),
            ("missing_pass1", {"pass3": {"tus": []}}),
            ("non_dict_pass1", {"pass1": "bad"}),
            ("missing_headers", {"pass1": {"banned_list": ["iostream"]}}),
            ("non_list_headers", {"pass1": {"headers": {"x.hpp": 1}}}),
            ("none_endpoint", None),
            ("str_endpoint", "not-a-snapshot"),
        ]
        bad_collections: list[tuple[str, Any]] = [
            ("dict_collection", {}),
            ("empty_list", []),
            ("singleton_list", [valid_snap]),
        ]
        for name, bad_ep in bad_endpoints:
            bad_collections.append((f"base_ok_cand_{name}", [valid_snap, bad_ep]))
            bad_collections.append((f"base_{name}_cand_ok", [bad_ep, valid_snap]))

        for case_name, snaps in bad_collections:
            for th in ("dark", "light"):
                with self.subTest(case=case_name, theme=th):
                    root = _assert_valid_svg(
                        self,
                        render_diff_svg(diff_with_fake_zero, snapshots=snaps, theme=th),
                        theme=th,
                    )
                    vis = "\n".join(_visible_texts(root))
                    # No fabricated -100% LOC tornado row and no fabricated banned elimination
                    loc_rows = [g for g in _groups_by_role(root, "tornado-row") if g.attrib.get("data-metric") == "pp_loc"]
                    self.assertEqual(len(loc_rows), 0)
                    self.assertEqual(len(_groups_by_role(root, "banned-row")), 0)
                    self.assertIn("No comparable preprocessed line measurements", vis)
                    self.assertIn("Banned include comparison unavailable", vis)
                    # Panel B height is exact 68px unavailable panel
                    bp = next(g for g in _groups_by_role(root, "panel") if g.attrib.get("data-metric") == "banned-includes")
                    bp_rect = next(el for el in bp if el.tag.endswith("rect"))
                    self.assertAlmostEqual(float(bp_rect.attrib["height"]), 68.0, places=2)
                    # Independently valid Pass 3 compile outcome is retained!
                    obj_rows = [g for g in _groups_by_role(root, "tornado-row") if g.attrib.get("data-metric") == "obj_bytes"]
                    self.assertEqual(len(obj_rows), 1)
                    self.assertEqual(obj_rows[0].attrib["data-state"], "good")

        # Producer & regression-gate check: malformed baseline headers=[None] must NOT fabricate new banned regression
        from bssan.diff import evaluate_diff_regressions

        bad_base_snap = {"pass1": {"banned_list": ["iostream"], "headers": [None]}}
        cand_banned_snap = {
            "pass1": {
                "banned_list": ["iostream"],
                "headers": [{"header": "x.hpp", "pp_loc": 100, "ok": True, "banned": {"<iostream>": ["x.hpp"]}}],
            }
        }
        d_bad_base = compute_multi_diff([bad_base_snap, cand_banned_snap], ["base", "cand"])
        self.assertEqual(d_bad_base["pass1"]["banned_changes"], [])
        self.assertEqual(evaluate_diff_regressions(d_bad_base, max_regression_pct=0.0), [])
        # Legitimate clean baseline superset still catches genuine new banned header
        clean_base_snap = {
            "pass1": {
                "banned_list": ["iostream"],
                "headers": [{"header": "a.hpp", "pp_loc": 10, "ok": True, "banned": {}}],
            }
        }
        d_clean_sup = compute_multi_diff([clean_base_snap, cand_banned_snap], ["base", "cand"])
        self.assertEqual(len(d_clean_sup["pass1"]["banned_changes"]), 1)
        self.assertTrue(any("iostream" in r for r in evaluate_diff_regressions(d_clean_sup, max_regression_pct=0.0)))

    def test_turn3_diff_direct_empty_provenance(self) -> None:
        base_ok = {
            "pass1": {
                "banned_list": ["iostream"],
                "headers_scanned": 1,
                "preprocess_failures": 0,
                "headers": [
                    {
                        "header": "a.hpp",
                        "ok": True,
                        "timed_out": False,
                        "pp_loc": 1000,
                        "banned": {"iostream": ["a.hpp", "<iostream>"]},
                        "banned_culprits": {"iostream": "a.hpp"},
                    }
                ],
            }
        }
        cand_same = {
            "pass1": {
                "banned_list": ["iostream"],
                "headers_scanned": 1,
                "preprocess_failures": 0,
                "headers": [
                    {
                        "header": "a.hpp",
                        "ok": True,
                        "timed_out": False,
                        "pp_loc": 1000,
                        "banned": {"iostream": ["a.hpp", "<iostream>"]},
                        "banned_culprits": {"iostream": "a.hpp"},
                    }
                ],
            }
        }
        cand_failed = {
            "pass1": {
                "banned_list": ["iostream"],
                "headers_scanned": 1,
                "preprocess_failures": 1,
                "headers": [{"header": "a.hpp", "ok": False, "pp_loc": 0, "banned": {}}],
            }
        }
        cand_missing_p1: dict[str, Any] = {}
        cand_missing_row = {
            "pass1": {"banned_list": ["iostream"], "headers_scanned": 0, "preprocess_failures": 0, "headers": []}
        }

        # 1. Producer unchanged -> _has_comparable_loc True -> "No material preprocessed line changes"
        d_same = compute_multi_diff([base_ok, cand_same], ["b", "a"])
        self.assertTrue(d_same["pass1"]["_has_comparable_loc"])
        r_same = _assert_valid_svg(self, render_diff_svg(d_same, theme="dark"), theme="dark")
        self.assertIn("No material preprocessed line changes", "\n".join(_visible_texts(r_same)))

        # 2. Producer failed / missing pass1 / missing row -> _has_comparable_loc False -> no fabricated banned removal
        for tag, cand in (("failed", cand_failed), ("missing_p1", cand_missing_p1), ("missing_row", cand_missing_row)):
            with self.subTest(case=tag):
                d_bad = compute_multi_diff([base_ok, cand], ["b", "a"])
                self.assertFalse(d_bad["pass1"]["_has_comparable_loc"])
                self.assertEqual(d_bad["pass1"]["banned_changes"], [])
                r_bad = _assert_valid_svg(self, render_diff_svg(d_bad, theme="dark"), theme="dark")
                self.assertIn("No comparable preprocessed line measurements", "\n".join(_visible_texts(r_bad)))

        # 3. Direct legacy explicit zero (no _has_comparable_loc) -> "No material preprocessed line changes"
        r_leg0 = _assert_valid_svg(
            self,
            render_diff_svg({"labels": ["b", "a"], "pass1": {"total_changed_headers": 0, "headers": []}}, theme="dark"),
            theme="dark",
        )
        self.assertIn("No material preprocessed line changes", "\n".join(_visible_texts(r_leg0)))

        # 4. Direct absent total or nonzero incomplete total -> "No comparable preprocessed line measurements"
        for direct_p1 in ({"headers": []}, {"total_changed_headers": 5, "headers": []}):
            r_inc = _assert_valid_svg(
                self,
                render_diff_svg({"labels": ["b", "a"], "pass1": direct_p1}, theme="dark"),
                theme="dark",
            )
            self.assertIn("No comparable preprocessed line measurements", "\n".join(_visible_texts(r_inc)))

        # 5. CLI public JSON strips both _all_changed and _has_comparable_loc
        with tempfile.TemporaryDirectory(prefix="bssan-t3-diffcli-") as td:
            p0 = Path(td) / "s0.json"
            p1 = Path(td) / "s1.json"
            out_j = Path(td) / "diff.json"
            out_s = Path(td) / "diff.svg"
            p0.write_text(json.dumps(base_ok), encoding="utf-8")
            p1.write_text(json.dumps(cand_same), encoding="utf-8")
            rc = run_diff_cli([str(p0), str(p1), "--json", str(out_j), "--svg", str(out_s), "--no-color"])
            self.assertEqual(rc, 0)
            pub = json.loads(out_j.read_text(encoding="utf-8"))
            self.assertNotIn("_all_changed", pub["pass1"])
            self.assertNotIn("_has_comparable_loc", pub["pass1"])
            self.assertIn("No material preprocessed line changes", out_s.read_text(encoding="utf-8"))

    def test_turn3_diff_fitted_group_uniqueness(self) -> None:
        diff_col = {
            "labels": ["base", "cand"],
            "pass1": {
                "total_changed_headers": 6,
                "headers": [
                    {"header": "include/project/extraordinary_subsystem_alpha/internal/common_name.hpp", "pp_loc": [10000, 1000]},
                    {"header": "include/project/extraordinary_subsystem_beta/internal/common_name.hpp", "pp_loc": [10000, 2000]},
                    # Grouped rows colliding with same suffix (+1 same)
                    {"header": "include/project/extraordinary_subsystem_gamma/deep/shared_name.hpp", "pp_loc": [10000, 3000]},
                    {"header": "include/project/extraordinary_subsystem_gamma/deep/shared_twin.hpp", "pp_loc": [10000, 3000]},
                    {"header": "include/project/extraordinary_subsystem_delta/deep/shared_name.hpp", "pp_loc": [10000, 4000]},
                    {"header": "include/project/extraordinary_subsystem_delta/deep/shared_twin.hpp", "pp_loc": [10000, 4000]},
                    # Short unique label stays unchanged
                    {"header": "rfl/short.hpp", "pp_loc": [10000, 5000]},
                ],
            },
            "pass3": {"tus": []},
        }
        for th in ("dark", "light"):
            with self.subTest(theme=th):
                root = _assert_valid_svg(self, render_diff_svg(diff_col, theme=th), theme=th)
                loc_rows = [g for g in _groups_by_role(root, "tornado-row") if g.attrib.get("data-metric") == "pp_loc"]
                labels = [_visible_texts(g)[0] for g in loc_rows]
                self.assertEqual(len(labels), 5)
                self.assertEqual(len(set(labels)), 5, f"Duplicate visible header labels: {labels}")
                for lbl in labels:
                    self.assertLessEqual(len(lbl), 39, f"Label exceeds 39 chars: {lbl!r}")
                self.assertIn("rfl/short.hpp", labels)
                # Grouped suffixes preserved intact & full member lists preserved in titles
                grouped = [g for g in loc_rows if "(+1 same)" in _visible_texts(g)[0]]
                self.assertEqual(len(grouped), 2)
                all_tt = "\n".join(t for g in grouped for t in _title_texts(g))
                self.assertIn("shared_twin.hpp", all_tt)
                self.assertIn("subsystem_gamma", all_tt)
                self.assertIn("subsystem_delta", all_tt)

    def test_turn3_diff_canonical_banned_keys(self) -> None:
        from bssan.diff import canonicalize_banned_key, canonicalize_banned_observations

        # 1. Unit checks for canonicalize_banned_key
        self.assertEqual(canonicalize_banned_key("iostream"), "iostream")
        self.assertEqual(canonicalize_banned_key("  <iostream>  "), "iostream")
        self.assertEqual(canonicalize_banned_key("./sys\\types.h"), "sys/types.h")
        self.assertEqual(canonicalize_banned_key("<./sys\\types.h>"), "sys/types.h")
        self.assertEqual(canonicalize_banned_key("IOStream"), "IOStream")
        for bad in ("", "   ", "<>", "< >", "<iostream", "iostream>", "<<iostream>>", "a<b>", 123, None):
            self.assertIsNone(canonicalize_banned_key(bad), f"Expected None for {bad!r}")

        # 2. Duplicate aliases on one header deduplicate and prefer explicit culprit > chain pred > header
        cb, cc, ok = canonicalize_banned_observations(
            "h.hpp",
            {
                "iostream": ["h.hpp", "z_chain.hpp", "<iostream>"],
                "<iostream>": ["h.hpp", "a_chain.hpp", "<iostream>"],
            },
            {"<iostream>": "explicit_cul.hpp"},
        )
        self.assertTrue(ok)
        self.assertEqual(list(cb.keys()), ["iostream"])
        self.assertEqual(cc["iostream"], "explicit_cul.hpp")

        # Tie-breaking on chain predecessors is deterministic (lexicographical)
        _, cc2, ok2 = canonicalize_banned_observations(
            "h.hpp",
            {
                "iostream": ["h.hpp", "z_chain.hpp", "<iostream>"],
                "<iostream>": ["h.hpp", "a_chain.hpp", "<iostream>"],
            },
            {},
        )
        self.assertTrue(ok2)
        self.assertEqual(cc2["iostream"], "a_chain.hpp")

        # 3. Equivalent iostream / <iostream> across baseline & candidate yields zero Added/Eliminated
        s0 = {
            "pass1": {
                "banned_list": ["iostream", "./sys\\types.h"],
                "headers_scanned": 2,
                "preprocess_failures": 0,
                "headers": [
                    {
                        "header": "h1.hpp",
                        "ok": True,
                        "pp_loc": 1000,
                        "banned": {"iostream": ["h1.hpp", "c.hpp", "<iostream>"], "<iostream>": ["h1.hpp", "c.hpp", "<iostream>"]},
                        "banned_culprits": {"iostream": "c.hpp"},
                    },
                    {
                        "header": "h2.hpp",
                        "ok": True,
                        "pp_loc": 1000,
                        "banned": {"./sys\\types.h": ["h2.hpp", "s.hpp", "<sys/types.h>"]},
                        "banned_culprits": {"./sys\\types.h": "s.hpp"},
                    },
                ],
            }
        }
        s1 = {
            "pass1": {
                "banned_list": ["<iostream>", "<sys/types.h>"],
                "headers_scanned": 2,
                "preprocess_failures": 0,
                "headers": [
                    {
                        "header": "h1.hpp",
                        "ok": True,
                        "pp_loc": 1000,
                        "banned": {"<iostream>": ["h1.hpp", "c.hpp", "<iostream>"]},
                        "banned_culprits": {"<iostream>": "c.hpp"},
                    },
                    {
                        "header": "h2.hpp",
                        "ok": True,
                        "pp_loc": 1000,
                        "banned": {},
                        "banned_culprits": {},
                    },
                ],
            }
        }
        diff_c = compute_multi_diff([s0, s1], ["base", "cand"])
        # iostream unchanged -> NOT in banned_changes; sys/types.h removed
        self.assertEqual(len(diff_c["pass1"]["banned_changes"]), 1)
        self.assertIn("sys/types.h", diff_c["pass1"]["banned_changes"][0]["removed_banned"])
        for th in ("dark", "light"):
            with self.subTest(theme=th):
                root = _assert_valid_svg(self, render_diff_svg(diff_c, snapshots=[s0, s1], theme=th), theme=th)
                b_rows = _groups_by_role(root, "banned-row")
                self.assertEqual([_visible_texts(g)[0] for g in b_rows], ["<sys/types.h>"])
                vis = "\n".join(_visible_texts(root))
                self.assertNotIn("<<iostream>>", vis)
                self.assertIn("1 unchanged", vis)

        # Malformed banned key marks comparison unavailable
        s_bad = json.loads(json.dumps(s1))
        s_bad["pass1"]["headers"][0]["banned"] = {"<<iostream>>": ["h1.hpp"]}
        r_bad = _assert_valid_svg(self, render_diff_svg(compute_multi_diff([s0, s_bad], ["b", "a"]), snapshots=[s0, s_bad], theme="dark"), theme="dark")
        self.assertEqual(len(_groups_by_role(r_bad, "banned-row")), 0)
        self.assertIn("Banned include comparison unavailable", "\n".join(_visible_texts(r_bad)))

    def test_turn3_diff_spine_and_banned_titles(self) -> None:
        # 1. Both sections populated -> single <path data-role="zero-spine"> with two M..V subpaths
        d_both = {
            "labels": ["base", "cand"],
            "pass1": {
                "total_changed_headers": 1,
                "headers": [{"header": "a.hpp", "pp_loc": [1000, 500]}],
            },
            "pass3": {
                "tus": [{"tu": "t.cpp", "metrics": {"obj_bytes": {"values": [200000, 100000]}}}]
            },
        }
        r_both = _assert_valid_svg(self, render_diff_svg(d_both, theme="dark"), theme="dark")
        spines = [el for el in r_both.iter() if el.attrib.get("data-role") == "zero-spine"]
        self.assertEqual(len(spines), 1)
        self.assertTrue(spines[0].tag.endswith("path"))
        d_attr = spines[0].attrib["d"]
        self.assertEqual(d_attr.count("M 512.000 "), 2)
        self.assertEqual(spines[0].attrib.get("stroke-linecap"), "butt")

        # 2. Single section populated -> one M..V subpath; zero measured bars -> omitted
        d_one = {
            "labels": ["base", "cand"],
            "pass1": {"total_changed_headers": 1, "headers": [{"header": "a.hpp", "pp_loc": [1000, 500]}]},
            "pass3": {"tus": []},
        }
        r_one = _assert_valid_svg(self, render_diff_svg(d_one, theme="dark"), theme="dark")
        sp1 = [el for el in r_one.iter() if el.attrib.get("data-role") == "zero-spine"]
        self.assertEqual(len(sp1), 1)
        self.assertEqual(sp1[0].attrib["d"].count("M 512.000 "), 1)

        d_empty = {"labels": ["base", "cand"], "pass1": {"total_changed_headers": 0, "headers": []}, "pass3": {"tus": []}}
        r_empty = _assert_valid_svg(self, render_diff_svg(d_empty, theme="dark"), theme="dark")
        self.assertEqual(len([el for el in r_empty.iter() if el.attrib.get("data-role") == "zero-spine"]), 0)

        # 3. Comma counts, elimination, >100% increased, reduced, added titles
        def _mk_snap(counts: dict[str, int], total: int) -> dict[str, Any]:
            hdrs = []
            for i in range(total):
                bm, cm = {}, {}
                for bn, cnt in counts.items():
                    if i < cnt:
                        bm[bn] = [f"h{i}.hpp", "cul.hpp", f"<{bn}>"]
                        cm[bn] = "cul.hpp"
                hdrs.append({"header": f"h{i}.hpp", "ok": True, "pp_loc": 1000, "banned": bm, "banned_culprits": cm})
            return {"pass1": {"banned_list": ["elim", "inc", "red", "added"], "headers_scanned": total, "preprocess_failures": 0, "headers": hdrs}}

        sb0 = _mk_snap({"elim": 68, "inc": 10, "red": 1050}, 1050)
        sb1 = _mk_snap({"inc": 28, "red": 400, "added": 5}, 1050)
        r_b = _assert_valid_svg(
            self,
            render_diff_svg(compute_multi_diff([sb0, sb1], ["b", "a"]), snapshots=[sb0, sb1], theme="dark"),
            theme="dark",
        )
        by_b = {_visible_texts(g)[0]: g for g in _groups_by_role(r_b, "banned-row")}
        # Comma count visibly rendered for 1,050 -> 400
        self.assertIn("1,050 \u2192 400", _visible_texts(by_b["<red>"]))
        # Elimination title has exact fragment: 68 -> 0 · Δ −68 · −100.0% · Eliminated
        elim_tt = "".join(_title_texts(by_b["<elim>"]))
        self.assertIn("68 \u2192 0 \u00b7 \u0394 \u221268 \u00b7 \u2212100.0% \u00b7 Eliminated", elim_tt)
        # >100% increase title includes uncapped +180.0% once and Increased
        inc_tt = "".join(_title_texts(by_b["<inc>"]))
        self.assertIn("10 \u2192 28 \u00b7 \u0394 +18 \u00b7 +180.0% \u00b7 Increased", inc_tt)
        self.assertEqual(inc_tt.count("+180.0%"), 1)
        # Added-from-zero retains Added without invented percentage
        add_tt = "".join(_title_texts(by_b["<added>"]))
        self.assertIn("0 \u2192 5 \u00b7 \u0394 +5 \u00b7 Added", add_tt)
        self.assertNotIn("%", add_tt)

    def test_turn3_trace_invalid_raw_durations(self) -> None:
        valid_before = {
            "label": "tu.cpp [before]",
            "trace": {"totals_ms": {"ExecuteCompiler": 1000.0, "Frontend": 700.0, "Backend": 300.0}},
        }
        invalid_durs: list[tuple[str, Any]] = [
            ("neg", -1),
            ("false", False),
            ("true", True),
            ("nan", float("nan")),
            ("pos_inf", float("inf")),
            ("neg_inf", float("-inf")),
            ("string", "1000"),
            ("null", None),
        ]
        with tempfile.TemporaryDirectory(prefix="bssan-t3-trace-") as td:
            for tag, bad_dur in invalid_durs:
                with self.subTest(bad_dur=tag):
                    tp = Path(td) / f"bad_{tag}.json"
                    payload = {
                        "traceEvents": [
                            {"ph": "X", "name": "ExecuteCompiler", "ts": 0, "dur": bad_dur},
                            {"ph": "X", "name": "Frontend", "ts": 0, "dur": 400000},
                            {"ph": "X", "name": "Backend", "ts": 400000, "dur": 200000},
                        ]
                    }
                    # json.dumps allows NaN/Infinity in Python (json.loads parses them too)
                    tp.write_text(json.dumps(payload), encoding="utf-8")
                    parsed = parse_time_trace(tp, top_n=8, display_roots=[])
                    self.assertNotIn("ExecuteCompiler", parsed["totals_ms"])
                    root = _assert_valid_svg(
                        self,
                        render_trace_svg({"label": "tu.cpp [after]", "trace": parsed}, before=valid_before, theme="dark"),
                        theme="dark",
                    )
                    hero = _groups_by_role(root, "hero")[0]
                    self.assertEqual(hero.attrib["data-state"], "missing")
                    self.assertIn("Compiler total unavailable", "".join(_visible_texts(hero)))
                    self.assertNotIn("\u2212100.0%", "".join(_visible_texts(hero)))

            # Genuine zero creates ExecuteCompiler=0.0
            tp0 = Path(td) / "zero.json"
            tp0.write_text(json.dumps({"traceEvents": [{"ph": "X", "name": "ExecuteCompiler", "ts": 0, "dur": 0}]}), encoding="utf-8")
            p0 = parse_time_trace(tp0, top_n=8, display_roots=[])
            self.assertIn("ExecuteCompiler", p0["totals_ms"])
            self.assertEqual(p0["totals_ms"]["ExecuteCompiler"], 0.0)

            # Positive sub-0.005ms (4 us = 0.004 ms) retained as positive (not rounded to 0.0)
            tp_us = Path(td) / "micro.json"
            tp_us.write_text(json.dumps({"traceEvents": [{"ph": "X", "name": "ExecuteCompiler", "ts": 0, "dur": 4}]}), encoding="utf-8")
            p_us = parse_time_trace(tp_us, top_n=8, display_roots=[])
            self.assertGreater(p_us["totals_ms"]["ExecuteCompiler"], 0.0)
            self.assertAlmostEqual(p_us["totals_ms"]["ExecuteCompiler"], 0.004, places=6)

            # Mixed valid + invalid events aggregate ONLY valid durations
            tp_mix = Path(td) / "mix.json"
            tp_mix.write_text(
                json.dumps(
                    {
                        "traceEvents": [
                            {"ph": "X", "name": "ExecuteCompiler", "ts": 0, "dur": 250000},
                            {"ph": "X", "name": "ExecuteCompiler", "ts": 0, "dur": -50000},
                            {"ph": "X", "name": "ExecuteCompiler", "ts": 0, "dur": True},
                            {"ph": "X", "name": "ExecuteCompiler", "ts": 0, "dur": "bad"},
                        ]
                    }
                ),
                encoding="utf-8",
            )
            p_mix = parse_time_trace(tp_mix, top_n=8, display_roots=[])
            self.assertEqual(p_mix["totals_ms"]["ExecuteCompiler"], 250.0)

    def test_turn3_trace_decimal_residuals(self) -> None:
        # 1. Both live residuals exact (no binary float debris!)
        b_live = {"label": "tu [b]", "trace": {"totals_ms": {"ExecuteCompiler": 22400.63, "Frontend": 17911.06, "Backend": 4414.23}}}
        a_live = {"label": "tu [a]", "trace": {"totals_ms": {"ExecuteCompiler": 14081.11, "Frontend": 11386.68, "Backend": 2655.28}}}
        for th in ("dark", "light"):
            with self.subTest(case="live_residuals", theme=th):
                root = _assert_valid_svg(self, render_trace_svg(a_live, before=b_live, theme=th), theme=th)
                titles = "\n".join(_title_texts(root))
                self.assertIn("Before Other: 75.34 ms (0.3% of ExecuteCompiler)", titles)
                self.assertIn("After Other: 39.15 ms (0.3% of ExecuteCompiler)", titles)
                self.assertNotIn("75.340000", titles)
                self.assertNotIn("39.150000", titles)

        # 2. Exact decimal equality (0.1 + 0.2 == 0.3) -> no Other segment, NOT contradictory
        tr_eq = {"label": "eq", "trace": {"totals_ms": {"ExecuteCompiler": 0.3, "Frontend": 0.1, "Backend": 0.2}}}
        r_eq = _assert_valid_svg(self, render_trace_svg(tr_eq, theme="dark"), theme="dark")
        p_eq = _groups_by_role(r_eq, "phase")[0]
        self.assertEqual(p_eq.attrib["data-state"], "ok")
        self.assertNotIn("Other:", "\n".join(_title_texts(p_eq)))

        # 3. Genuine contradictory split (FE + BE > ExecuteCompiler) -> unsplit state
        tr_bad = {"label": "bad", "trace": {"totals_ms": {"ExecuteCompiler": 300.0, "Frontend": 200.01, "Backend": 100.0}}}
        r_bad = _assert_valid_svg(self, render_trace_svg(tr_bad, theme="dark"), theme="dark")
        self.assertEqual(_groups_by_role(r_bad, "phase")[0].attrib["data-state"], "unsplit")

    def test_turn3_trace_hotspot_widths(self) -> None:
        tr_b = {
            "label": "big [before]",
            "trace": {
                "totals_ms": {"ExecuteCompiler": 2500000.0, "Frontend": 2000000.0, "Backend": 500000.0},
                "top_families_by_self_time": [
                    {"kind": "InstantiateClass", "family": "ns::Pair100k", "full_family": "ns::Pair100k", "count": 10, "self_ms": 100000.0},
                    {"kind": "InstantiateClass", "family": "ns::Pair1M", "full_family": "ns::Pair1M", "count": 20, "self_ms": 1000000.0},
                    {"kind": "InstantiateClass", "family": "ns::OneSidedHuge", "full_family": "ns::OneSidedHuge", "count": 5, "self_ms": 150000000000.0},
                ],
            },
        }
        tr_a = {
            "label": "big [after]",
            "trace": {
                "totals_ms": {"ExecuteCompiler": 3000000.0, "Frontend": 2500000.0, "Backend": 500000.0},
                "top_families_by_self_time": [
                    {"kind": "InstantiateClass", "family": "ns::Pair100k", "full_family": "ns::Pair100k", "count": 12, "self_ms": 200000.0},
                    {"kind": "InstantiateClass", "family": "ns::Pair1M", "full_family": "ns::Pair1M", "count": 25, "self_ms": 2000000.0},
                ],
            },
        }
        for th in ("dark", "light"):
            with self.subTest(theme=th):
                root = _assert_valid_svg(self, render_trace_svg(tr_a, before=tr_b, theme=th), theme=th)
                rows = {_visible_texts(g)[0]: g for g in _groups_by_role(root, "hotspot")}
                self.assertIn("100 \u2192 200s", _visible_texts(rows["ns::Pair100k"]))
                self.assertIn("1,000 \u2192 2,000s", _visible_texts(rows["ns::Pair1M"]))
                self.assertIn("Before only", _visible_texts(rows["ns::OneSidedHuge"]))
                for g in rows.values():
                    val_txt = _visible_texts(g)[1]
                    self.assertLessEqual(len(val_txt), 17, f"Hotspot measurement exceeds 17 chars: {val_txt!r}")
                # Exact milliseconds preserved in titles
                self.assertIn("100,000.00 ms", "".join(_title_texts(rows["ns::Pair100k"])))
                self.assertIn("200,000.00 ms", "".join(_title_texts(rows["ns::Pair100k"])))
                self.assertIn("1,000,000.00 ms", "".join(_title_texts(rows["ns::Pair1M"])))
                self.assertIn("2,000,000.00 ms", "".join(_title_texts(rows["ns::Pair1M"])))

        # Extreme signed delta & category maximum stay bounded (never intersect measurement at x=848 or heading)
        tr_ext_b = {
            "label": "ext [before]",
            "trace": {
                "totals_ms": {"ExecuteCompiler": 200000000.0, "Frontend": 200000000.0, "Backend": 0.0},
                "top_families_by_self_time": [
                    {"kind": "InstantiateClass", "family": "ns::Jump10M", "full_family": "ns::Jump10M", "count": 1, "self_ms": 1.0},
                    {"kind": "InstantiateClass", "family": "ns::Jump100M", "full_family": "ns::Jump100M", "count": 1, "self_ms": 1.0},
                ],
            },
        }
        tr_ext_a = {
            "label": "ext [after]",
            "trace": {
                "totals_ms": {"ExecuteCompiler": 200000000.0, "Frontend": 200000000.0, "Backend": 0.0},
                "top_families_by_self_time": [
                    {"kind": "InstantiateClass", "family": "ns::Jump10M", "full_family": "ns::Jump10M", "count": 1, "self_ms": 10000001.0},
                    {"kind": "InstantiateClass", "family": "ns::Jump100M", "full_family": "ns::Jump100M", "count": 1, "self_ms": 100000001.0},
                ],
            },
        }
        root_ext = _assert_valid_svg(self, render_trace_svg(tr_ext_a, before=tr_ext_b, theme="dark"), theme="dark")
        rows_ext = {_visible_texts(g)[0]: g for g in _groups_by_role(root_ext, "hotspot")}
        for nm, g in rows_ext.items():
            vis_g = _visible_texts(g)
            self.assertLessEqual(len(vis_g[1]), 17, f"{nm} val exceeds 17 chars: {vis_g[1]!r}")
            self.assertLessEqual(len(vis_g[2]), 11, f"{nm} delta exceeds 11 chars: {vis_g[2]!r}")
        self.assertEqual(_visible_texts(rows_ext["ns::Jump10M"])[2], "+10,000s")
        self.assertEqual(_visible_texts(rows_ext["ns::Jump100M"])[2], "+100,000s")
        self.assertIn("10,000,001.00 ms", "".join(_title_texts(rows_ext["ns::Jump10M"])))

        # Extreme percentage delta and scientific category max stay bounded too
        tr_pct_b = {
            "label": "pct [before]",
            "trace": {
                "totals_ms": {"ExecuteCompiler": 1e12, "Frontend": 1e12, "Backend": 0.0},
                "top_families_by_self_time": [
                    {"kind": "InstantiateClass", "family": "ns::PctHuge", "full_family": "ns::PctHuge", "count": 1, "self_ms": 20.0},
                ],
            },
        }
        tr_pct_a = {
            "label": "pct [after]",
            "trace": {
                "totals_ms": {"ExecuteCompiler": 1e12, "Frontend": 1e12, "Backend": 0.0},
                "top_families_by_self_time": [
                    {"kind": "InstantiateClass", "family": "ns::PctHuge", "full_family": "ns::PctHuge", "count": 1, "self_ms": 1e12},
                ],
            },
        }
        root_pct = _assert_valid_svg(self, render_trace_svg(tr_pct_a, before=tr_pct_b, theme="dark"), theme="dark")
        row_pct = _groups_by_role(root_pct, "hotspot")[0]
        self.assertLessEqual(len(_visible_texts(row_pct)[1]), 17)
        self.assertLessEqual(len(_visible_texts(row_pct)[2]), 11)
        max_lbls = [t for t in _visible_texts(root_pct) if t.startswith("max ")]
        self.assertTrue(max_lbls and all(len(m) <= 18 for m in max_lbls), f"Unbounded max label: {max_lbls}")

    def test_turn3_trace_header_and_single_geometry(self) -> None:
        # 1. Comparison hero uses middot; diagnostic baselines at y+92 (single & multi-line); comparison track 252px
        b_c = {
            "label": "tu.cpp [b]",
            "trace": {
                "totals_ms": {"ExecuteCompiler": 22400.63, "Frontend": 17911.06, "Backend": 4414.23},
                "top_families_by_self_time": [{"kind": "InstantiateClass", "family": "ns::A", "full_family": "ns::A", "count": 5, "self_ms": 500.0}],
            },
            "smells": [
                {"id": "std-tuple-recursive-blowup", "summary": "s1"},
                {"id": "dual-path-instantiation", "summary": "s2"},
            ],
        }
        a_c = {
            "label": "tu.cpp [a]",
            "trace": {
                "totals_ms": {"ExecuteCompiler": 14081.11, "Frontend": 11386.68, "Backend": 2655.28},
                "top_families_by_self_time": [{"kind": "InstantiateClass", "family": "ns::A", "full_family": "ns::A", "count": 3, "self_ms": 300.0}],
            },
            "smells": [
                {"id": "lambda-pack-explosion", "summary": "s3"},
                {"id": "backend-dominated-codegen", "summary": "s4"},
                {"id": "max-cfg-cliff", "summary": "s5"},
            ],
        }
        rc = _assert_valid_svg(self, render_trace_svg(a_c, before=b_c, theme="dark"), theme="dark")
        self.assertEqual("".join(_visible_texts(_groups_by_role(rc, "hero")[0])), "22.40s \u2192 14.08s \u00b7 \u221237.1%")
        diag_ys = sorted({float(t.attrib["y"]) for g in _groups_by_role(rc, "diagnostic") for t in g if t.tag.endswith("text")})
        self.assertEqual(diag_ys[0], 160.0)
        if len(diag_ys) > 1:
            self.assertAlmostEqual(diag_ys[1] - diag_ys[0], 18.0, places=2)
        # Comparison hotspot track remains 252px ending at 704
        hs_c = _groups_by_role(rc, "hotspot")[0]
        trk_c = next(el for el in hs_c if el.tag.endswith("rect") and el.attrib.get("fill") == SVG_THEMES["dark"]["track"])
        self.assertAlmostEqual(float(trk_c.attrib["width"]), 252.0, places=2)

        # 2. Single-trace mode: 396px track (452..848), max cue at 848, diagnostic baseline y+64=132
        s_tr = {
            "label": "legacy.cpp",
            "trace": {
                "totals_ms": {"ExecuteCompiler": 988.0, "Frontend": 642.0, "Backend": 346.0},
                "top_templates_by_time": [
                    {"kind": "InstantiateClass", "name": "ns::Big", "count": 10, "total_ms": 355.0},
                    {"kind": "InstantiateClass", "name": "ns::Small", "count": 5, "total_ms": 209.32},
                ],
            },
            "smells": [{"id": "lambda-pack-explosion", "summary": "s"}],
        }
        rs = _assert_valid_svg(self, render_trace_svg(s_tr, theme="dark"), theme="dark")
        d_s = [float(t.attrib["y"]) for g in _groups_by_role(rs, "diagnostic") for t in g if t.tag.endswith("text")]
        self.assertEqual(d_s, [132.0])
        hs_s = _groups_by_role(rs, "hotspot")
        trk_s = next(el for el in hs_s[0] if el.tag.endswith("rect") and el.attrib.get("fill") == SVG_THEMES["dark"]["track"])
        self.assertAlmostEqual(float(trk_s.attrib["width"]), 396.0, places=2)
        bar0 = next(el for el in hs_s[0] if el.tag.endswith("rect") and el.attrib.get("fill") == SVG_THEMES["dark"]["blue"])
        bar1 = next(el for el in hs_s[1] if el.tag.endswith("rect") and el.attrib.get("fill") == SVG_THEMES["dark"]["blue"])
        self.assertAlmostEqual(float(bar0.attrib["width"]), 396.0, places=4)
        self.assertAlmostEqual(float(bar1.attrib["width"]), 396.0 * 209.32 / 355.0, places=4)
        hs_panel = next(g for g in _groups_by_role(rs, "panel") if g.attrib.get("data-metric") == "hotspots")
        max_cue = next(el for el in hs_panel if el.tag.endswith("text") and (el.text or "").startswith("max "))
        self.assertAlmostEqual(float(max_cue.attrib["x"]), 848.0, places=2)

    def test_turn3_matrix_duplicate_observation_order(self) -> None:
        r_b1 = {"tu": "t1", "variant": "base", "compiler": "clang++:-O2", "ok": True, "wall_s": 1.0, "rss_mb": 100.0, "obj_bytes": 10000}
        r_b10 = {"tu": "t1", "variant": "base", "compiler": "clang++:-O2", "ok": True, "wall_s": 10.0, "rss_mb": 400.0, "obj_bytes": 90000}
        r_c4 = {"tu": "t1", "variant": "cand", "compiler": "clang++:-O2", "ok": True, "wall_s": 4.0, "rss_mb": 200.0, "obj_bytes": 30000}

        rep_ab = {"variants": [{"label": "base"}, {"label": "cand"}], "compilers": ["clang++:-O2"], "tus": ["t1"], "rows": [r_b1, r_b10, r_c4]}
        rep_ba = {"variants": [{"label": "base"}, {"label": "cand"}], "compilers": ["clang++:-O2"], "tus": ["t1"], "rows": [r_b10, r_b1, r_c4]}

        for th in ("dark", "light"):
            with self.subTest(case="order_independence", theme=th):
                svg_ab = render_matrix_svg(rep_ab, theme=th)
                svg_ba = render_matrix_svg(rep_ba, theme=th)
                self.assertEqual(svg_ab, svg_ba)
                root = _assert_valid_svg(self, svg_ab, theme=th)
                vis = "\n".join(_visible_texts(root))
                self.assertIn("No matched measurements", vis)
                self.assertIn("max 4.00s", vis)
                self.assertNotIn("\u221260.0%", vis)
                self.assertNotIn("+300.0%", vis)
                for metric in ("wall_s", "rss_mb", "obj_bytes"):
                    bars = [g for g in _groups_by_role(root, "matrix-bar") if g.attrib["data-metric"] == metric]
                    b_bar = next(g for g in bars if g.attrib["data-variant"] == "base")
                    c_bar = next(g for g in bars if g.attrib["data-variant"] == "cand")
                    self.assertEqual(b_bar.attrib["data-state"], "ambiguous")
                    self.assertEqual(b_bar.attrib["data-baseline"], "true")
                    self.assertIn("DUPLICATE", _visible_texts(b_bar))
                    b_rects = [el for el in b_bar if el.tag.endswith("rect")]
                    self.assertEqual(len(b_rects), 1)
                    self.assertEqual(b_rects[0].attrib["fill"], SVG_THEMES[th]["warn_bg"])
                    self.assertAlmostEqual(float(b_rects[0].attrib["height"]), 20.0, places=2)
                    self.assertIn("Ambiguous observations \u00b7 measurement excluded", "".join(_title_texts(b_bar)))
                    self.assertEqual(c_bar.attrib["data-state"], "missing")
                    self.assertIn("Baseline base ambiguous \u00b7 2 observations", "".join(_title_texts(c_bar)))

        # Identical duplicates and failed duplicates are still ambiguous; duplicate intermediate does NOT break first/last hero
        rep_mid = {
            "variants": [{"label": "base"}, {"label": "mid"}, {"label": "cand"}],
            "compilers": ["clang++:-O2"],
            "tus": ["t1"],
            "rows": [
                {"tu": "t1", "variant": "base", "compiler": "clang++:-O2", "ok": True, "wall_s": 10.0, "rss_mb": 200.0, "obj_bytes": 50000},
                {"tu": "t1", "variant": "mid", "compiler": "clang++:-O2", "ok": True, "wall_s": 5.0, "rss_mb": 150.0, "obj_bytes": 40000},
                {"tu": "t1", "variant": "mid", "compiler": "clang++:-O2", "ok": True, "wall_s": 5.0, "rss_mb": 150.0, "obj_bytes": 40000},
                {"tu": "t1", "variant": "cand", "compiler": "clang++:-O2", "ok": True, "wall_s": 6.0, "rss_mb": 180.0, "obj_bytes": 45000},
            ],
        }
        r_mid = _assert_valid_svg(self, render_matrix_svg(rep_mid, theme="dark"), theme="dark")
        self.assertEqual(_groups_by_role(r_mid, "hero")[0].attrib["data-state"], "good")
        self.assertIn("\u221240.0%", "".join(_visible_texts(_groups_by_role(r_mid, "hero")[0])))
        mid_bars = [g for g in _groups_by_role(r_mid, "matrix-bar") if g.attrib["data-variant"] == "mid"]
        self.assertEqual(len(mid_bars), 3)
        self.assertTrue(all(g.attrib["data-state"] == "ambiguous" for g in mid_bars))

    def test_turn3_matrix_reserved_subtitle(self) -> None:
        v7 = [
            {"label": "origin/main-baseline", "rev": "1111aaaa"},
            {"label": "feature/pass1-cleanup", "rev": "2222bbbb"},
            {"label": "feature/pass2-templates", "rev": "3333cccc"},
            {"label": "feature/pass3-constexpr", "rev": "4444dddd"},
            {"label": "feature/pass4-views", "rev": "5555eeee"},
            {"label": "feature/pass5-parsers", "rev": "6666ffff"},
            {"label": "origin/upstream-queue", "rev": "77770000"},
        ]
        rows = [
            {"tu": tu, "variant": v["label"], "compiler": "clang++:-O2", "ok": True, "wall_s": 2.0, "rss_mb": 100.0, "obj_bytes": 10000}
            for tu in ("minimal", "wide64")
            for v in v7
        ]
        rows.append({"tu": "minimal", "variant": "unexpected/eighth", "compiler": "clang++:-O2", "ok": True, "wall_s": 0.5, "rss_mb": 50.0, "obj_bytes": 5000})
        rep = {"variants": v7, "compilers": ["clang++:-O2"], "tus": ["minimal", "wide64"], "rows": rows}

        for th in ("dark", "light"):
            with self.subTest(case="7var_undeclared", theme=th):
                root = _assert_valid_svg(self, render_matrix_svg(rep, theme=th), theme=th)
                sub_g = _groups_by_role(root, "subtitle")[0]
                sub_vis = "".join(_visible_texts(sub_g))
                sub_tt = "".join(_title_texts(sub_g))
                self.assertLessEqual(len(sub_vis), 133)
                self.assertIn("clang++:-O2", sub_vis)
                self.assertIn("2 translation units", sub_vis)
                self.assertIn("1 undeclared variant omitted", sub_vis)
                self.assertIn("5 intermediates", sub_vis)
                # Full original variants, revisions & omitted names in title
                for v in v7:
                    self.assertIn(v["label"], sub_tt)
                    self.assertIn(v["rev"], sub_tt)
                self.assertIn("unexpected/eighth", sub_tt)

        # Exceptionally long compiler descriptor compacts only after variant prefix hits endpoint summary
        long_comp = "/opt/toolchains/llvm-19.1.7-custom-enterprise-monorepo-sysroot/bin/clang++-19:-O3 -march=native -flto=thin"
        rep_lc = {
            "variants": v7,
            "compilers": [long_comp],
            "tus": ["minimal", "wide64"],
            "rows": [dict(r, compiler=long_comp) for r in rows],
        }
        r_lc = _assert_valid_svg(self, render_matrix_svg(rep_lc, theme="dark"), theme="dark")
        sub_lc = _groups_by_role(r_lc, "subtitle")[0]
        sub_lc_vis = "".join(_visible_texts(sub_lc))
        self.assertLessEqual(len(sub_lc_vis), 133)
        self.assertIn("\u2026baseline \u2192 upst\u2026ueue", sub_lc_vis)
        self.assertIn("2 translation units", sub_lc_vis)
        self.assertIn("1 undeclared variant omitted", sub_lc_vis)
        self.assertIn(long_comp, "".join(_title_texts(sub_lc)))

    def test_turn3_matrix_intermediate_contrast(self) -> None:
        v7 = [f"v{i}" for i in range(7)]
        v8 = [f"v{i}" for i in range(8)]
        for vlist, expect_unique in ((v7, 7), (v8, 7)):
            rep = {
                "variants": [{"label": vn} for vn in vlist],
                "compilers": ["clang++:-O2"],
                "tus": ["tu1"],
                "rows": [
                    {
                        "tu": "tu1",
                        "variant": vn,
                        "compiler": "clang++:-O2",
                        "ok": True,
                        "wall_s": 1.0 + 0.1 * i,
                        "rss_mb": 100.0 + 5.0 * i,
                        "obj_bytes": 20000,
                        "sections": {".text": 8000, ".strtab": 4000, ".debug": 3000},
                    }
                    for i, vn in enumerate(vlist)
                ],
            }
            for th in ("dark", "light"):
                with self.subTest(n=len(vlist), theme=th):
                    root = _assert_valid_svg(self, render_matrix_svg(rep, theme=th), theme=th)
                    panels = {g.attrib["data-metric"]: g for g in _groups_by_role(root, "panel")}
                    wall_fills = [el.attrib["fill"].lower() for el in _groups_by_role(panels["wall_s"], "legend")[0] if el.tag.endswith("rect")]
                    rss_fills = [el.attrib["fill"].lower() for el in _groups_by_role(panels["rss_mb"], "legend")[0] if el.tag.endswith("rect")]
                    self.assertEqual(wall_fills, rss_fills)
                    self.assertEqual(len(set(wall_fills)), expect_unique)
                    if len(vlist) == 8:
                        # 6th intermediate uses neutral slate, NOT cyan cycling
                        self.assertEqual(wall_fills[6], SVG_THEMES[th]["slate"].lower())
                    # Verify WCAG contrast of new intermediate hues against track and ordinary surfaces
                    c = SVG_THEMES[th]
                    for new_hex in (wall_fills[4], wall_fills[5]):
                        for surf in ("bg", "panel", "panel_alt", "track"):
                            self.assertGreaterEqual(_wcag_contrast(new_hex, c[surf]), 4.5)
                    # Object composition semantics remain unchanged
                    obj_fills = {el.attrib["fill"].lower() for el in _groups_by_role(panels["obj_bytes"], "legend")[0] if el.tag.endswith("rect")}
                    self.assertEqual(obj_fills, {c["blue"].lower(), c["purple"].lower(), c["amber"].lower(), c["slate"].lower()})

    def test_turn3_matrix_tooltip_cleanup(self) -> None:
        long_tu = "very/deeply/nested/enterprise/module/extremely_long_translation_unit_name_exceeding_panel_width.cpp"
        rep = {
            "variants": [{"label": "main"}, {"label": "uq"}],
            "compilers": ["clang++:-O2"],
            "tus": [long_tu],
            "rows": [
                {
                    "tu": long_tu,
                    "variant": "main",
                    "compiler": "clang++:-O2",
                    "ok": True,
                    "wall_s": 2.0,
                    "rss_mb": 150.0,
                    "obj_bytes": 1096,
                    "sections": {".text": 3, ".strtab": 152, ".debug": 0},
                },
                {
                    "tu": long_tu,
                    "variant": "uq",
                    "compiler": "clang++:-O2",
                    "ok": True,
                    "wall_s": 1.5,
                    "rss_mb": 140.0,
                    "obj_bytes": 400000,
                    "sections": {".text": 50000, ".strtab": 35884, ".debug": 0},
                },
            ],
        }
        for th in ("dark", "light"):
            with self.subTest(theme=th):
                root = _assert_valid_svg(self, render_matrix_svg(rep, theme=th), theme=th)
                all_tt = "\n".join(_title_texts(root))
                self.assertIn("Other: 941 B", all_tt)
                self.assertNotIn("Other: 941 B (941 B)", all_tt)
                self.assertIn("Other: 314,116 B (307 KiB)", all_tt)
                # Truncated group headings wrapped in titled groups recovering full identity
                hdr_groups = _groups_by_role(root, "section-heading-group")
                self.assertGreaterEqual(len(hdr_groups), 2)
                for hg in hdr_groups:
                    self.assertIn(long_tu, "".join(_title_texts(hg)))
                    sec_t = [el for el in hg if el.tag.endswith("text") and el.attrib.get("data-role") == "section-heading"]
                    self.assertEqual(len(sec_t), 1)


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
                r_s = _assert_valid_svg(self, svg_single, theme=th)
                vis_s = "\n".join(_visible_texts(r_s))
                self.assertIn("Parallel jobs", vis_s)
                self.assertIn("Slowest translation units", vis_s)
                self.assertIn("Work", vis_s)
                self.assertNotIn("CPU", vis_s)
                self.assertNotIn("Long-pole", vis_s)

                svg_vs = render_build_svg(rep_a, before=rep_b, comparison=cmp_res, theme=th)
                r_vs = _assert_valid_svg(self, svg_vs, theme=th)
                vis_vs = "\n".join(_visible_texts(r_vs))
                self.assertIn("Before", vis_vs)
                self.assertIn("After", vis_vs)
                self.assertIn("Wall", vis_vs)
                self.assertIn("Work", vis_vs)
                self.assertNotIn("CPU", vis_vs)
                # Dashed finish marker labeled; no directory panel in comparison mode
                ref_fin = [g for g in _groups_by_role(r_vs, "finish") if g.attrib.get("data-series") == "reference"]
                self.assertEqual(len(ref_fin), 1)
                self.assertIn("After 7.0s", "".join(_visible_texts(ref_fin[0])))
                self.assertNotIn("Work by directory", vis_vs)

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
            _assert_valid_svg(self, (root / "gantt-dark.svg").read_text(encoding="utf-8"), theme="dark")
            _assert_valid_svg(self, (root / "gantt-light.svg").read_text(encoding="utf-8"), theme="light")

            # Verify >24 lanes caps cleanly with omission note
            many_lines = ["# ninja log v5"]
            for i in range(28):
                many_lines.append(f"0\t1000\t1700000301000000000\tsrc/f{i}.cpp.o\th{i}")
            many_log = root / "many.ninja_log"
            many_log.write_text("\n".join(many_lines) + "\n", encoding="utf-8")
            rep_many = analyze_ninja_log(many_log)
            self.assertEqual(rep_many["peak_concurrency"], 28)
            svg_many = render_build_svg(rep_many, theme="dark")
            _assert_valid_svg(self, svg_many, theme="dark")
            self.assertIn("+4 additional worker lane(s) omitted", svg_many)

    def test_build_svg_acceptance_criteria(self) -> None:
        # 1. Adjacent subpixel events satisfy x + w <= next_x within 0.001px,
        #    no inline ordinary-job filenames, slowest TU inline >= 9.5px and fits its bar
        rapid_events = []
        t = 0
        for i in range(40):
            rapid_events.append(
                {
                    "output": f"src/tiny_{i}.cpp.o",
                    "display_name": f"src/tiny_{i}.cpp",
                    "source_rel": f"src/tiny_{i}.cpp",
                    "target": "app",
                    "directory": "src",
                    "kind": "compile",
                    "rel_start_ms": t,
                    "rel_end_ms": t + 10,
                    "dur_ms": 10,
                    "lane": 0,
                }
            )
            t += 10
        rapid_events.append(
            {
                "output": "src/slow.cpp.o",
                "display_name": "src/slow.cpp",
                "source_rel": "src/slow.cpp",
                "target": "app",
                "directory": "src",
                "kind": "compile",
                "rel_start_ms": 0,
                "rel_end_ms": 10000,
                "dur_ms": 10000,
                "lane": 1,
            }
        )
        rep_sub = {
            "label": "rapid",
            "wall_ms": 10200,  # close to nice tick 10s!
            "total_cpu_ms": 10400,
            "effective_parallelism": 1.02,
            "peak_concurrency": 2,
            "idle_tail_ms": 0,
            "tu_count": 41,
            "top_tus": [{"display_name": "src/slow.cpp", "source_rel": "src/slow.cpp", "dur_ms": 10000, "pct_total_cpu": 96.2, "kind": "compile"}],
            "by_directory": [{"directory": "src", "count": 41, "cpu_ms": 10400, "pct_cpu": 100.0}],
            "events": rapid_events,
        }
        r_sub = _assert_valid_svg(self, render_build_svg(rep_sub, theme="dark"), theme="dark")
        lane0_bars = []
        for g in _groups_by_role(r_sub, "job"):
            rect = next(el for el in g if el.tag.endswith("rect"))
            x, w = float(rect.attrib["x"]), float(rect.attrib["width"])
            texts = [el for el in g if el.tag.endswith("text")]
            if g.attrib.get("data-series") != "slowest-tu":
                self.assertEqual(len(texts), 0, "Ordinary job bars must have no inline filename text")
            else:
                for tx in texts:
                    self.assertGreaterEqual(float(tx.attrib["font-size"]), 10.5)
                    self.assertGreaterEqual(w, len(tx.text or "") * 6.72 + 10.0)
            if g.attrib.get("data-lane") == "1":
                lane0_bars.append((x, x + w))
        lane0_bars.sort()
        for (_, e1), (s2, _) in zip(lane0_bars, lane0_bars[1:]):
            self.assertLessEqual(e1, s2 + 0.001)

        # 2. Terminal ticks have >= 12px separation even when max_wall_s is close to a nice tick (10.2s vs 10s)
        ticks = _select_collision_free_ticks(10.2, 68.0, 874.0, min_gap_px=12.0)
        bboxes = []
        for _, tx, lbl, anchor in ticks:
            tw = len(lbl) * 7.04
            if anchor == "start":
                bboxes.append((tx, tx + tw))
            elif anchor == "end":
                bboxes.append((tx - tw, tx))
            else:
                bboxes.append((tx - tw / 2.0, tx + tw / 2.0))
        for (_, r1), (l2, _) in zip(bboxes, bboxes[1:]):
            self.assertGreaterEqual(l2 - r1, 12.0 - 1e-6)

        # 3. Material regression outside original top 20 appears; 1.00->1.09s muted; 2.00->2.10s qualifies;
        #    actual before/after bar fills match legend (slate / blue) for improvements, regressions & neutral
        ev_b = []
        ev_a = []
        for i in range(26):
            # First 22 are big & fast-improving (5000 -> 4000ms); #23 is 1.00->1.09s (noise);
            # #24 is 2.00->2.10s (qualifies); #25 is small regression outside top 20 (500 -> 900ms)!
            if i < 22:
                bd, ad = 5000 + i * 20, 4000 + i * 20
            elif i == 22:
                bd, ad = 1000, 1090
            elif i == 23:
                bd, ad = 2000, 2100
            elif i == 24:
                bd, ad = 500, 900
            else:
                bd, ad = 3000, 3000
            ev_b.append(
                {
                    "output": f"t_{i:02d}.cpp.o",
                    "display_name": f"app: src/t_{i:02d}.cpp",
                    "source_rel": f"src/t_{i:02d}.cpp",
                    "target": "app",
                    "directory": "src",
                    "kind": "compile",
                    "rel_start_ms": i * 100,
                    "rel_end_ms": i * 100 + bd,
                    "dur_ms": bd,
                    "lane": i % 4,
                }
            )
            ev_a.append(
                {
                    "output": f"t_{i:02d}.cpp.o",
                    "display_name": f"app: src/t_{i:02d}.cpp",
                    "source_rel": f"src/t_{i:02d}.cpp",
                    "target": "app",
                    "directory": "src",
                    "kind": "compile",
                    "rel_start_ms": i * 100,
                    "rel_end_ms": i * 100 + ad,
                    "dur_ms": ad,
                    "lane": i % 4,
                }
            )
        rep_b26 = {
            "label": "build-v1",
            "wall_ms": 30000,
            "total_cpu_ms": sum(e["dur_ms"] for e in ev_b),
            "effective_parallelism": 3.5,
            "peak_concurrency": 4,
            "idle_tail_ms": 0,
            "tu_count": 26,
            "events": ev_b,
        }
        rep_a26 = {
            "label": "build-v2",
            "wall_ms": 25000,
            "total_cpu_ms": sum(e["dur_ms"] for e in ev_a),
            "effective_parallelism": 3.5,
            "peak_concurrency": 4,
            "idle_tail_ms": 0,
            "tu_count": 26,
            "events": ev_a,
        }
        trunc_cmp = compare_build_reports(rep_b26, rep_a26, top_n=10)
        r_26 = _assert_valid_svg(
            self,
            render_build_svg(rep_a26, before=rep_b26, comparison=trunc_cmp, theme="dark"),
            theme="dark",
        )
        tu_rows = _groups_by_role(r_26, "tu-row")
        tu_vis = [" ".join(_visible_texts(g)) for g in tu_rows]
        self.assertTrue(any("t_24.cpp" in s for s in tu_vis), "Regression outside top 20 must appear")
        self.assertTrue(any("t_23.cpp" in s for s in tu_vis), "2.00 -> 2.10s must qualify as regression")
        self.assertFalse(any("t_22.cpp" in s for s in tu_vis), "1.00 -> 1.09s noise should not take a regression slot")
        # Every TU bar pair uses legend slate/blue fills regardless of improvement/regression state
        track_fill_d = SVG_THEMES["dark"]["track"].lower()
        for g in tu_rows:
            bar_rects = [
                el for el in g.iter()
                if el.tag.endswith("rect") and (el.attrib.get("fill") or "").lower() != track_fill_d
            ]
            self.assertGreater(len(bar_rects), 0)
            fills = {el.attrib["fill"] for el in bar_rects}
            self.assertTrue(fills.issubset({SVG_THEMES["dark"]["slate"], SVG_THEMES["dark"]["blue"]}))

        # 4. Hero guards: Wall improves while Work worsens; peak workers differ; GCC/Clang labels differ
        def _mini_build(lbl: str, wall: int, work: int, peak: int) -> dict[str, Any]:
            return {
                "label": lbl,
                "wall_ms": wall,
                "total_cpu_ms": work,
                "effective_parallelism": round(work / max(wall, 1), 2),
                "peak_concurrency": peak,
                "idle_tail_ms": 0,
                "tu_count": 1,
                "events": [
                    {
                        "output": "a.cpp.o",
                        "display_name": "a.cpp",
                        "source_rel": "a.cpp",
                        "target": "t",
                        "directory": ".",
                        "kind": "compile",
                        "rel_start_ms": 0,
                        "rel_end_ms": wall,
                        "dur_ms": wall,
                        "lane": 0,
                    }
                ],
            }

        # Wall improves while Work worsens -> amber warn
        r_mixed = _assert_valid_svg(
            self,
            render_build_svg(_mini_build("after", 6000, 15000, 4), before=_mini_build("before", 10000, 10000, 4)),
            theme="dark",
        )
        self.assertEqual(_groups_by_role(r_mixed, "hero")[0].attrib["data-state"], "warn")

        # Peak workers differ (4 -> 8) -> amber warn with Workers 4 -> 8
        r_wk = _assert_valid_svg(
            self,
            render_build_svg(_mini_build("after", 6000, 10000, 8), before=_mini_build("before", 10000, 10000, 4)),
            theme="dark",
        )
        h_wk = _groups_by_role(r_wk, "hero")[0]
        self.assertEqual(h_wk.attrib["data-state"], "warn")
        self.assertIn("Workers 4 \u2192 8", "".join(_visible_texts(h_wk)))

        # Different toolchains (gcc vs clang) -> neutral blue (not green)
        r_tc = _assert_valid_svg(
            self,
            render_build_svg(_mini_build("ci-clang", 6000, 6000, 4), before=_mini_build("ci-gcc", 10000, 10000, 4)),
            theme="dark",
        )
        self.assertEqual(_groups_by_role(r_tc, "hero")[0].attrib["data-state"], "neutral")

        # Different toolchains with Work regression -> amber warn
        r_tc_w = _assert_valid_svg(
            self,
            render_build_svg(_mini_build("ci-clang", 6000, 14000, 4), before=_mini_build("ci-gcc", 10000, 10000, 4)),
            theme="dark",
        )
        self.assertEqual(_groups_by_role(r_tc_w, "hero")[0].attrib["data-state"], "warn")

    def test_turn2_build_matching_validation_short_durations_and_finishing(self) -> None:
        # 1. Adversarial one-to-one matching: a: shared.cpp (1s) vs a: shared.cpp (1s) + b: shared.cpp (9s)
        ev_b = [
            {
                "output": "CMakeFiles/a.dir/shared.cpp.o",
                "display_name": "a: shared.cpp",
                "source_rel": "shared.cpp",
                "target": "a",
                "directory": ".",
                "kind": "compile",
                "rel_start_ms": 0,
                "rel_end_ms": 1000,
                "dur_ms": 1000,
                "lane": 0,
            }
        ]
        ev_a_fwd = [
            {
                "output": "CMakeFiles/a.dir/shared.cpp.o",
                "display_name": "a: shared.cpp",
                "source_rel": "shared.cpp",
                "target": "a",
                "directory": ".",
                "kind": "compile",
                "rel_start_ms": 0,
                "rel_end_ms": 1000,
                "dur_ms": 1000,
                "lane": 0,
            },
            {
                "output": "CMakeFiles/b.dir/shared.cpp.o",
                "display_name": "b: shared.cpp",
                "source_rel": "shared.cpp",
                "target": "b",
                "directory": ".",
                "kind": "compile",
                "rel_start_ms": 0,
                "rel_end_ms": 9000,
                "dur_ms": 9000,
                "lane": 1,
            },
        ]
        for cand_evs in (ev_a_fwd, list(reversed(ev_a_fwd))):
            rb = {"label": "before", "wall_ms": 1000, "total_cpu_ms": 1000, "effective_parallelism": 1.0, "peak_concurrency": 1, "idle_tail_ms": 0, "tu_count": 1, "events": ev_b}
            ra = {"label": "after", "wall_ms": 9000, "total_cpu_ms": 10000, "effective_parallelism": 1.11, "peak_concurrency": 2, "idle_tail_ms": 0, "tu_count": 2, "events": cand_evs}
            mres = match_compile_tus(rb, ra)
            self.assertEqual(len(mres["matched"]), 1)
            self.assertEqual(len(mres["unmatched_after"]), 1)
            self.assertEqual(mres["matched"][0]["target"], "a")
            self.assertEqual(mres["unmatched_after"][0]["target"], "b")

            r_adv = _assert_valid_svg(self, render_build_svg(ra, before=rb, theme="dark"), theme="dark")
            vis_adv = "\n".join(_visible_texts(r_adv))
            self.assertIn("1 matched TU", vis_adv)
            self.assertNotIn("1 matched TUs", vis_adv)
            tu_rows = _groups_by_role(r_adv, "tu-row")
            tu_vis = "\n".join(t for g in tu_rows for t in _visible_texts(g))
            self.assertNotIn("+800", tu_vis)
            by_name = {_visible_texts(g)[0]: g for g in tu_rows}
            self.assertIn("a: shared.cpp", by_name)
            self.assertIn("b: shared.cpp", by_name)
            self.assertEqual(by_name["a: shared.cpp"].attrib["data-state"], "same")
            self.assertEqual(by_name["b: shared.cpp"].attrib["data-state"], "missing")
            self.assertIn("Before unavailable \u00b7 \u2014 \u2192 9,000 ms", "".join(_title_texts(by_name["b: shared.cpp"])))
            # Candidate slowest row carries amber marker dot at cx=36
            b_circles = [el for el in by_name["b: shared.cpp"] if el.tag.endswith("circle")]
            self.assertEqual(len(b_circles), 1)
            self.assertAlmostEqual(float(b_circles[0].attrib["cx"]), 36.0, places=2)
            self.assertIn("Slowest TU in After", "".join(_title_texts(by_name["b: shared.cpp"])))

        # 2. Duplicate long sources across different targets stay distinct after 38-char fitting
        dup_evs_b = [
            {"output": "CMakeFiles/target_alpha.dir/very/deep/nested/subdir/extremely_long_shared_unit_name.cpp.o", "display_name": "target_alpha: very/deep/nested/subdir/extremely_long_shared_unit_name.cpp", "source_rel": "very/deep/nested/subdir/extremely_long_shared_unit_name.cpp", "target": "target_alpha", "directory": "very/deep/nested/subdir", "kind": "compile", "rel_start_ms": 0, "rel_end_ms": 2000, "dur_ms": 2000, "lane": 0},
            {"output": "CMakeFiles/target_beta.dir/very/deep/nested/subdir/extremely_long_shared_unit_name.cpp.o", "display_name": "target_beta: very/deep/nested/subdir/extremely_long_shared_unit_name.cpp", "source_rel": "very/deep/nested/subdir/extremely_long_shared_unit_name.cpp", "target": "target_beta", "directory": "very/deep/nested/subdir", "kind": "compile", "rel_start_ms": 0, "rel_end_ms": 3000, "dur_ms": 3000, "lane": 1},
        ]
        r_dup = _assert_valid_svg(
            self,
            render_build_svg(
                {"label": "a", "wall_ms": 3000, "total_cpu_ms": 5000, "effective_parallelism": 1.67, "peak_concurrency": 2, "tu_count": 2, "events": dup_evs_b},
                before={"label": "b", "wall_ms": 3000, "total_cpu_ms": 5000, "effective_parallelism": 1.67, "peak_concurrency": 2, "tu_count": 2, "events": dup_evs_b},
                theme="dark",
            ),
            theme="dark",
        )
        dup_names = [_visible_texts(g)[0] for g in _groups_by_role(r_dup, "tu-row")]
        self.assertEqual(len(dup_names), 2)
        self.assertEqual(len(set(dup_names)), 2)
        self.assertTrue(any("target_alpha:" in n for n in dup_names))
        self.assertTrue(any("target_beta:" in n for n in dup_names))

        # 3. Comparison-only rows with missing endpoints (both directions) do not throw & emit exact titles
        cmp_miss_after = {
            "matched_tu_count": 0,
            "matched_tus": [{"display_name": "only_before.cpp", "before_ms": 500, "after_ms": None}],
        }
        r_ma = _assert_valid_svg(
            self,
            render_build_svg(
                {"label": "a", "wall_ms": 1000, "total_cpu_ms": 1000, "peak_concurrency": 1, "tu_count": 0},
                before={"label": "b", "wall_ms": 1000, "total_cpu_ms": 1000, "peak_concurrency": 1, "tu_count": 1},
                comparison=cmp_miss_after,
                theme="dark",
            ),
            theme="dark",
        )
        self.assertIn("After unavailable \u00b7 500 ms \u2192 \u2014", "\n".join(_title_texts(_groups_by_role(r_ma, "tu-row")[0])))

        cmp_miss_before = {
            "matched_tu_count": 0,
            "matched_tus": [{"display_name": "only_after.cpp", "before_ms": None, "after_ms": 9000}],
        }
        r_mb = _assert_valid_svg(
            self,
            render_build_svg(
                {"label": "a", "wall_ms": 9000, "total_cpu_ms": 9000, "peak_concurrency": 1, "tu_count": 1},
                before={"label": "b", "wall_ms": 1000, "total_cpu_ms": 1000, "peak_concurrency": 1, "tu_count": 0},
                comparison=cmp_miss_before,
                theme="dark",
            ),
            theme="dark",
        )
        self.assertIn("Before unavailable \u00b7 \u2014 \u2192 9,000 ms", "\n".join(_title_texts(_groups_by_role(r_mb, "tu-row")[0])))

        # 4. Parameterized nonfinite / negative / boolean / missing inputs never throw or fabricate finishes/zeros
        for bad_val in (float("nan"), float("inf"), float("-inf"), -5, True, False, None):
            bad_rep = {
                "label": "weird",
                "wall_ms": bad_val,
                "total_cpu_ms": bad_val,
                "effective_parallelism": bad_val,
                "peak_concurrency": bad_val,
                "idle_tail_ms": bad_val,
                "tu_count": bad_val,
                "events": [
                    {
                        "output": "a.cpp.o",
                        "display_name": "a.cpp",
                        "kind": "compile",
                        "rel_start_ms": bad_val,
                        "rel_end_ms": bad_val,
                        "dur_ms": bad_val,
                        "lane": bad_val,
                    }
                ],
            }
            r_bad_s = _assert_valid_svg(self, render_build_svg(bad_rep, theme="dark"), theme="dark")
            self.assertEqual(len(_groups_by_role(r_bad_s, "finish")), 0)
            self.assertIn("Wall measurement unavailable", "\n".join(_visible_texts(r_bad_s)))
            r_bad_vs = _assert_valid_svg(self, render_build_svg(bad_rep, before=bad_rep, theme="dark"), theme="dark")
            self.assertEqual(len(_groups_by_role(r_bad_vs, "finish")), 0)

        # 5. Archive/link-only inputs (single & comparison) render timeline jobs and ZERO TU rows even with stale fallback lists
        link_only = {
            "label": "link-only",
            "wall_ms": 2000,
            "total_cpu_ms": 2000,
            "effective_parallelism": 1.0,
            "peak_concurrency": 1,
            "idle_tail_ms": 0,
            "tu_count": 0,
            "top_tus": [{"display_name": "stale_fake.cpp", "dur_ms": 1500, "kind": "compile"}],
            "events": [
                {"output": "libapp.a", "display_name": "libapp.a", "source_rel": "libapp.a", "target": "app", "directory": ".", "kind": "link", "rel_start_ms": 0, "rel_end_ms": 2000, "dur_ms": 2000, "lane": 0}
            ],
        }
        stale_cmp = {"matched_tu_count": 1, "matched_tus": [{"display_name": "stale_fake.cpp", "before_ms": 1500, "after_ms": 1000}]}
        for r_lo in (
            _assert_valid_svg(self, render_build_svg(link_only, theme="dark"), theme="dark"),
            _assert_valid_svg(self, render_build_svg(link_only, before=link_only, comparison=stale_cmp, theme="dark"), theme="dark"),
        ):
            self.assertGreater(len(_groups_by_role(r_lo, "job")), 0)
            self.assertEqual(len(_groups_by_role(r_lo, "tu-row")), 0)
            vis_lo = "\n".join(_visible_texts(r_lo))
            self.assertIn("No compilation jobs recorded", vis_lo)
            self.assertNotIn("stale_fake.cpp", vis_lo)

        # 6. Short 30ms -> 20ms build: nonzero subtitle pair, terminal tick 30 ms, reference After 20 ms; 30ms -> 100ms keeps both units
        b30 = {
            "label": "b30",
            "wall_ms": 30,
            "total_cpu_ms": 30,
            "effective_parallelism": 1.0,
            "peak_concurrency": 1,
            "idle_tail_ms": 0,
            "tu_count": 1,
            "events": [{"output": "u.cpp.o", "display_name": "u.cpp", "source_rel": "u.cpp", "kind": "compile", "rel_start_ms": 0, "rel_end_ms": 30, "dur_ms": 30, "lane": 0}],
        }
        a20 = {
            "label": "a20",
            "wall_ms": 20,
            "total_cpu_ms": 20,
            "effective_parallelism": 1.0,
            "peak_concurrency": 1,
            "idle_tail_ms": 0,
            "tu_count": 1,
            "events": [{"output": "u.cpp.o", "display_name": "u.cpp", "source_rel": "u.cpp", "kind": "compile", "rel_start_ms": 0, "rel_end_ms": 20, "dur_ms": 20, "lane": 0}],
        }
        r_30_20 = _assert_valid_svg(self, render_build_svg(a20, before=b30, theme="dark"), theme="dark")
        vis_30_20 = "\n".join(_visible_texts(r_30_20))
        self.assertIn("30 \u2192 20 ms", vis_30_20)
        self.assertIn("30 ms", vis_30_20)
        self.assertIn("After 20 ms", vis_30_20)
        self.assertNotIn("0.0s", vis_30_20)

        a100 = dict(a20, wall_ms=100, total_cpu_ms=100)
        r_30_100 = _assert_valid_svg(self, render_build_svg(a100, before=b30, theme="dark"), theme="dark")
        self.assertIn("30 ms \u2192 0.1s", "\n".join(_visible_texts(r_30_100)))

        # 7. Long GCC/Clang dual-toolchain context preserves both "A ·" and "B ·" as separate <text>s;
        #    reference group has coincident halo underlay (3.6) + fg dashed line (1.4) with contrast > 3:1 against all event fills;
        #    no redundant origin/finish gridlines and no amber idle-tail wash!
        long_gcc = {
            "label": "enterprise-monorepo-ci-pipeline-linux-x86_64-release-gcc13",
            "wall_ms": 10000,
            "total_cpu_ms": 20000,
            "effective_parallelism": 2.0,
            "peak_concurrency": 2,
            "idle_tail_ms": 5000,  # would have triggered old amber idle-tail wash
            "tu_count": 1,
            "events": [
                {"output": "slow_unit.cpp.o", "display_name": "app: slow_unit.cpp", "source_rel": "slow_unit.cpp", "target": "app", "kind": "compile", "rel_start_ms": 0, "rel_end_ms": 10000, "dur_ms": 10000, "lane": 0}
            ],
        }
        long_clang = {
            "label": "enterprise-monorepo-ci-pipeline-linux-x86_64-release-clang18",
            "wall_ms": 5500,
            "total_cpu_ms": 11000,
            "effective_parallelism": 2.0,
            "peak_concurrency": 2,
            "idle_tail_ms": 2500,
            "tu_count": 1,
            "events": [
                {"output": "slow_unit.cpp.o", "display_name": "app: slow_unit.cpp", "source_rel": "slow_unit.cpp", "target": "app", "kind": "compile", "rel_start_ms": 0, "rel_end_ms": 5500, "dur_ms": 5500, "lane": 0}
            ],
        }
        for th in ("dark", "light"):
            r_tc = _assert_valid_svg(self, render_build_svg(long_clang, before=long_gcc, theme=th), theme=th)
            ctx_g = _groups_by_role(r_tc, "context")[0]
            ctx_txts = [el.text or "" for el in ctx_g if el.tag.endswith("text")]
            self.assertEqual(len(ctx_txts), 2)
            self.assertTrue(ctx_txts[0].startswith("A \u00b7 "))
            self.assertTrue(ctx_txts[1].startswith("B \u00b7 "))

            # Reference group: 2 coincident dashed lines (widths 3.6 & 1.4, same dasharray/dashoffset/linecap)
            ref_g = next(g for g in _groups_by_role(r_tc, "finish") if g.attrib.get("data-series") == "reference")
            dashed = [el for el in ref_g if el.tag.endswith("line") and "stroke-dasharray" in el.attrib]
            self.assertEqual(len(dashed), 2)
            self.assertEqual(dashed[0].attrib["x1"], dashed[1].attrib["x1"])
            self.assertEqual(dashed[0].attrib["y1"], dashed[1].attrib["y1"])
            self.assertEqual(dashed[0].attrib["y2"], dashed[1].attrib["y2"])
            self.assertEqual(dashed[0].attrib["stroke-dasharray"], dashed[1].attrib["stroke-dasharray"])
            self.assertEqual(dashed[0].attrib["stroke-dashoffset"], dashed[1].attrib["stroke-dashoffset"])
            self.assertEqual(dashed[0].attrib["stroke-linecap"], dashed[1].attrib["stroke-linecap"])
            self.assertEqual({dashed[0].attrib["stroke-width"], dashed[1].attrib["stroke-width"]}, {"3.6", "1.4"})

            # Underlay contrast > 3:1 against every event fill color
            halo_col = SVG_THEMES[th]["finish_halo"]
            for ek in ("blue", "purple", "cyan", "slate", "amber"):
                self.assertGreater(_wcag_contrast(halo_col, SVG_THEMES[th][ek]), 3.0, f"{th} halo vs {ek}")

            # No amber idle-tail wash rectangle (fill-opacity="0.08")
            for el in r_tc.iter():
                if el.tag.endswith("rect"):
                    self.assertNotEqual(el.attrib.get("fill-opacity"), "0.08")

            # No redundant gridline at chart origin (68.0) or terminal edge (942.0) or finish x
            gantt_p = next(g for g in _groups_by_role(r_tc, "panel") if g.attrib.get("data-metric") == "build-gantt")
            gridlines = [
                float(el.attrib["x1"])
                for el in gantt_p
                if el.tag.endswith("line") and el.attrib.get("stroke-dasharray") == "2,3"
            ]
            ref_x_val = float(dashed[0].attrib["x1"])
            for gx in gridlines:
                self.assertGreater(abs(gx - 68.0), 0.5)
                self.assertGreater(abs(gx - 942.0), 0.5)
                self.assertGreater(abs(gx - ref_x_val), 0.5)

    def test_turn3_build_work_denominator(self) -> None:
        # 1. Missing Work + unpositioned 500ms TU, no completeness evidence -> 0.50s · — Work
        r1 = {
            "label": "missing-work",
            "wall_ms": 500,
            "events": [{"output": "foo.cpp.o", "display_name": "foo.cpp", "source_rel": "foo.cpp", "kind": "compile", "dur_ms": 500}],
        }
        svg1 = _assert_valid_svg(self, render_build_svg(r1, theme="dark"), theme="dark")
        v1 = "\n".join(_visible_texts(svg1))
        self.assertIn("0.50s \u00b7 \u2014 Work", v1)
        self.assertNotIn("50000.0%", v1)

        # 2. Positioned 500ms + unpositioned 250ms, no total_targets -> both — Work
        ev2 = [
            {"output": "a.cpp.o", "display_name": "a.cpp", "source_rel": "a.cpp", "kind": "compile", "rel_start_ms": 0, "rel_end_ms": 500, "dur_ms": 500, "lane": 0},
            {"output": "b.cpp.o", "display_name": "b.cpp", "source_rel": "b.cpp", "kind": "compile", "dur_ms": 250},
        ]
        r2_inc = {"label": "no-count", "wall_ms": 500, "tu_count": 2, "events": ev2}
        v2_inc = "\n".join(_visible_texts(_assert_valid_svg(self, render_build_svg(r2_inc, theme="dark"), theme="dark")))
        self.assertIn("0.50s \u00b7 \u2014 Work", v2_inc)
        self.assertIn("0.25s \u00b7 \u2014 Work", v2_inc)

        # 3. Same events WITH verified total_targets=2 -> derived 750ms, 66.7% and 33.3%
        r2_ok = {"label": "complete", "wall_ms": 500, "total_targets": 2, "tu_count": 2, "events": ev2}
        v2_ok = "\n".join(_visible_texts(_assert_valid_svg(self, render_build_svg(r2_ok, theme="dark"), theme="dark")))
        self.assertIn("Work 0.8s", v2_ok)
        self.assertIn("0.50s \u00b7 66.7% Work", v2_ok)
        self.assertIn("0.25s \u00b7 33.3% Work", v2_ok)

        # 4. Inconsistent kind count blocks Work derivation
        r2_badcnt = {"label": "badcnt", "wall_ms": 500, "total_targets": 2, "tu_count": 1, "events": ev2}
        v2_bc = "\n".join(_visible_texts(_assert_valid_svg(self, render_build_svg(r2_badcnt, theme="dark"), theme="dark")))
        self.assertIn("0.50s \u00b7 \u2014 Work", v2_bc)

        # 5. Explicit 1,000ms Work + 500ms TU -> 50.0% Work; Zero Work -> no Work percentage
        r_exp = {"label": "exp", "wall_ms": 500, "total_cpu_ms": 1000, "events": [ev2[0]]}
        self.assertIn("0.50s \u00b7 50.0% Work", "\n".join(_visible_texts(_assert_valid_svg(self, render_build_svg(r_exp, theme="dark"), theme="dark"))))

        r_zero_w = {"label": "zw", "wall_ms": 0, "total_cpu_ms": 0, "events": [{"output": "z.cpp.o", "display_name": "z.cpp", "source_rel": "z.cpp", "kind": "compile", "dur_ms": 0}]}
        v_zw = "\n".join(_visible_texts(_assert_valid_svg(self, render_build_svg(r_zero_w, theme="dark"), theme="dark")))
        self.assertNotIn("% Work", v_zw)

        # 6. Contradictory Work (Work=300 < TU=500) suppresses percentages, never clamps to 100%
        r_contra = {"label": "contra", "wall_ms": 500, "total_cpu_ms": 300, "events": [ev2[0]]}
        v_con = "\n".join(_visible_texts(_assert_valid_svg(self, render_build_svg(r_contra, theme="dark"), theme="dark")))
        self.assertIn("0.50s \u00b7 \u2014 Work", v_con)
        self.assertNotIn("100.0% Work", v_con)

        # 7. Stale fallback top_tus & by_directory percentages ignored without trustworthy Work
        r_stale = {
            "label": "stale",
            "wall_ms": 500,
            "top_tus": [{"display_name": "a.cpp", "dur_ms": 500, "pct_total_cpu": 99.9}],
            "by_directory": [
                {"directory": "src", "cpu_ms": 300, "pct_cpu": 60.0, "count": 1},
                {"directory": "tests", "cpu_ms": 200, "pct_cpu": 40.0, "count": 1},
            ],
        }
        v_st = "\n".join(_visible_texts(_assert_valid_svg(self, render_build_svg(r_stale, theme="dark"), theme="dark")))
        self.assertNotIn("99.9%", v_st)
        self.assertNotIn("60%", v_st)
        self.assertIn("0.50s \u00b7 \u2014 Work", v_st)

        # 8. Contradictory Work in comparison hero (100ms or 0ms < 500ms sole valid job) suppresses Work verdict
        b_ok_1 = {
            "label": "before",
            "wall_ms": 1000,
            "total_cpu_ms": 1000,
            "total_targets": 1,
            "tu_count": 1,
            "peak_concurrency": 1,
            "events": [{"output": "a.cpp.o", "display_name": "a.cpp", "source_rel": "a.cpp", "kind": "compile", "rel_start_ms": 0, "rel_end_ms": 1000, "dur_ms": 1000, "lane": 0}],
        }
        for bad_work in (100, 0):
            a_bad_w = {
                "label": "after",
                "wall_ms": 500,
                "total_cpu_ms": bad_work,
                "total_targets": 1,
                "tu_count": 1,
                "peak_concurrency": 1,
                "events": [{"output": "a.cpp.o", "display_name": "a.cpp", "source_rel": "a.cpp", "kind": "compile", "rel_start_ms": 0, "rel_end_ms": 500, "dur_ms": 500, "lane": 0}],
            }
            for th in ("dark", "light"):
                with self.subTest(bad_work=bad_work, theme=th):
                    rc_h = _assert_valid_svg(self, render_build_svg(a_bad_w, before=b_ok_1, theme=th), theme=th)
                    hero_g = _groups_by_role(rc_h, "hero")[0]
                    self.assertNotEqual(hero_g.attrib.get("data-state"), "good")
                    h_vis = " ".join(_visible_texts(hero_g))
                    self.assertIn("Wall \u221250.0%", h_vis)
                    self.assertIn("Work \u2014", h_vis)
                    self.assertNotIn("\u221290.0%", h_vis)
                    self.assertNotIn("\u2212100.0%", h_vis)
                    # Singular grammar on 1 TU / 1 worker
                    full_v = "\n".join(_visible_texts(rc_h))
                    self.assertIn("1 \u2192 1 TU", full_v)
                    self.assertIn("Peak 1 \u2192 1 worker", full_v)
                    self.assertNotIn("1 \u2192 1 TUs", full_v)
                    self.assertNotIn("1 peak workers", full_v)

        # 9. Empty verified event collection does not crash on int.is_integer()
        for th in ("dark", "light"):
            with self.subTest(case="empty_verified_events", theme=th):
                r_emp = _assert_valid_svg(
                    self,
                    render_build_svg({"events": [], "total_targets": 0}, theme=th),
                    theme=th,
                )
                self.assertIn("No compilation jobs recorded", "\n".join(_visible_texts(r_emp)))

    def test_turn3_build_short_axis_precision(self) -> None:
        # 1. Exact 200ms axis ticks & positions
        t200 = _select_collision_free_ticks(0.200, 68.0, 874.0)
        self.assertEqual([t[2] for t in t200], ["0 ms", "50 ms", "100 ms", "150 ms", "200 ms"])
        for (_, tx, _, _), exp_x in zip(t200, (68.0, 286.5, 505.0, 723.5, 942.0)):
            self.assertAlmostEqual(tx, exp_x, places=3)

        # 2. Exact 30ms axis ticks
        t30 = _select_collision_free_ticks(0.030, 68.0, 874.0)
        self.assertEqual([t[2] for t in t30], ["0 ms", "5 ms", "10 ms", "15 ms", "20 ms", "25 ms", "30 ms"])

        # 3. All subsecond probes: unique ticks, single ms unit, >= 12px separation
        for ms in (0.4, 0.5, 0.9, 1.0, 30.0, 50.0, 100.0, 200.0, 999.0):
            with self.subTest(ms=ms):
                tks = _select_collision_free_ticks(ms / 1000.0, 68.0, 874.0)
                lbls = [t[2] for t in tks]
                self.assertEqual(len(lbls), len(set(lbls)), f"Duplicate ticks for {ms}ms: {lbls}")
                self.assertTrue(all(l.endswith(" ms") for l in lbls), f"Mixed units for {ms}ms: {lbls}")
                self.assertEqual(lbls[0], "0 ms")
                self.assertGreaterEqual(len(lbls), 2)

        # 4. Exact 0.5ms boundary formats as <1 ms (never 0 ms); 7.0s retains seconds axis
        from bssan.svg import _fmt_build_s, _fmt_wall_s
        for sub_ms in (0.0004, 0.0005, 0.0009):
            self.assertEqual(_fmt_wall_s(sub_ms), "<1 ms")
            self.assertEqual(_fmt_build_s(sub_ms), "<1 ms")
        self.assertEqual(_fmt_wall_s(0.001), "1 ms")
        self.assertEqual(_fmt_build_s(0.001), "1 ms")

        t7 = _select_collision_free_ticks(7.0, 68.0, 874.0)
        self.assertEqual([t[2] for t in t7], ["0s", "1s", "2s", "3s", "4s", "5s", "6s", "7s"])

    def test_turn3_build_reference_inline_clearance(self) -> None:
        def _mk(lbl: str, wall: int, fname: str) -> dict[str, Any]:
            return {
                "label": lbl,
                "wall_ms": wall,
                "total_cpu_ms": wall,
                "effective_parallelism": 1.0,
                "peak_concurrency": 1,
                "tu_count": 1,
                "events": [
                    {
                        "output": f"{fname}.o",
                        "display_name": fname,
                        "source_rel": fname,
                        "kind": "compile",
                        "rel_start_ms": 0,
                        "rel_end_ms": wall,
                        "dur_ms": wall,
                        "lane": 0,
                    }
                ],
            }

        # 1. Crossing in longer Band A (1000ms vs 100ms, ref_x=155.4) -> moves to callout, no inline text
        for th in ("dark", "light"):
            with self.subTest(longer="A", theme=th):
                r_a = _assert_valid_svg(
                    self,
                    render_build_svg(_mk("after", 100, "a.cpp"), before=_mk("before", 1000, "really_long_compile_name.cpp"), theme=th),
                    theme=th,
                )
                slow_jobs_a = [g for g in _groups_by_role(r_a, "job") if g.attrib.get("data-band") == "before" and g.attrib.get("data-series") == "slowest-tu"]
                self.assertEqual([t for g in slow_jobs_a for t in _visible_texts(g)], [])
                callouts_a = [g for g in _groups_by_role(r_a, "slowest-callout") if g.attrib.get("data-band") == "before"]
                self.assertEqual(len(callouts_a), 1)
                self.assertIn("really_long_compile_name.cpp", "".join(_visible_texts(callouts_a[0])))
                # Crossing dashed core uses c["fg"] over c["finish_halo"]; gap tick & label keep ref_col
                ref_g = next(g for g in _groups_by_role(r_a, "finish") if g.attrib.get("data-series") == "reference")
                dashed = [el for el in ref_g if el.tag.endswith("line") and "stroke-dasharray" in el.attrib]
                self.assertAlmostEqual(float(dashed[0].attrib["x1"]), 155.4, places=3)
                by_w = {el.attrib["stroke-width"]: el.attrib["stroke"] for el in dashed}
                self.assertEqual(by_w["3.6"], SVG_THEMES[th]["finish_halo"])
                self.assertEqual(by_w["1.4"], SVG_THEMES[th]["fg"])
                ref_txt = next(el for el in ref_g if el.tag.endswith("text"))
                self.assertEqual(ref_txt.attrib["fill"], SVG_THEMES[th]["blue"])

        # 2. Crossing in longer Band B (100ms vs 1000ms) -> Band B moves to callout
        r_b = _assert_valid_svg(
            self,
            render_build_svg(_mk("after", 1000, "really_long_compile_name.cpp"), before=_mk("before", 100, "a.cpp"), theme="dark"),
            theme="dark",
        )
        slow_jobs_b = [g for g in _groups_by_role(r_b, "job") if g.attrib.get("data-band") == "after" and g.attrib.get("data-series") == "slowest-tu"]
        self.assertEqual([t for g in slow_jobs_b for t in _visible_texts(g)], [])
        callouts_b = [g for g in _groups_by_role(r_b, "slowest-callout") if g.attrib.get("data-band") == "after"]
        self.assertEqual(len(callouts_b), 1)

        # 3. Clear inline control (short a.cpp ends at ~106.6 < 150.4) -> stays inline, no duplicate callout
        r_clr = _assert_valid_svg(
            self,
            render_build_svg(_mk("after", 100, "b.cpp"), before=_mk("before", 1000, "a.cpp"), theme="dark"),
            theme="dark",
        )
        slow_jobs_clr = [g for g in _groups_by_role(r_clr, "job") if g.attrib.get("data-band") == "before" and g.attrib.get("data-series") == "slowest-tu"]
        self.assertEqual([t for g in slow_jobs_clr for t in _visible_texts(g)], ["a.cpp"])
        self.assertEqual([g for g in _groups_by_role(r_clr, "slowest-callout") if g.attrib.get("data-band") == "before"], [])

    def test_turn3_build_comparison_only_identity(self) -> None:
        # 1. Compatible max_tu records (1000ms before, 500ms after, slash/./ differences) merge into 1 matched TU
        b_mt = {
            "label": "b",
            "wall_ms": 1000,
            "total_cpu_ms": 1000,
            "peak_concurrency": 1,
            "tu_count": 1,
            "max_tu": {"display_name": "app: ./src\\foo.cpp", "dur_ms": 1000, "kind": "compile"},
        }
        a_mt = {
            "label": "a",
            "wall_ms": 500,
            "total_cpu_ms": 500,
            "peak_concurrency": 1,
            "tu_count": 1,
            "max_tu": {"display_name": "app: src/foo.cpp", "dur_ms": 500, "kind": "compile"},
        }
        for th in ("dark", "light"):
            with self.subTest(case="max_tu_merge", theme=th):
                root = _assert_valid_svg(self, render_build_svg(a_mt, before=b_mt, comparison=None, theme=th), theme=th)
                rows = _groups_by_role(root, "tu-row")
                self.assertEqual(len(rows), 1)
                rvis = " ".join(_visible_texts(rows[0]))
                rtt = "".join(_title_texts(rows[0]))
                self.assertIn("1.00 \u2192 0.50s", rvis)
                self.assertIn("\u221250.0%", rvis)
                self.assertIn("1,000 ms \u2192 500 ms", rtt)
                self.assertEqual(rows[0].attrib.get("data-slowest"), "true")

        # 2. Complementary partial observations + repeated presentation lists coalesce cleanly
        cmp_rep = {
            "matched_tu_count": 0,
            "matched_tus": [{"display_name": "app: src/foo.cpp", "before_ms": 1000, "after_ms": None}],
            "top_speedups": [{"display_name": "app: src/foo.cpp", "before_ms": 1000, "after_ms": None}],
            "top_regressions": [],
        }
        r_comp = _assert_valid_svg(self, render_build_svg(a_mt, before={"label": "b", "wall_ms": 1000, "total_cpu_ms": 1000}, comparison=cmp_rep, theme="dark"), theme="dark")
        rows_c = _groups_by_role(r_comp, "tu-row")
        self.assertEqual(len(rows_c), 1)
        self.assertIn("1.00 \u2192 0.50s", " ".join(_visible_texts(rows_c[0])))

        # 3. Conflicting explicit targets remain two separate one-sided observations
        b_conf = {"label": "b", "wall_ms": 1000, "total_cpu_ms": 1000, "tu_count": 1, "max_tu": {"target": "libA", "source_rel": "shared.cpp", "dur_ms": 1000}}
        a_conf = {"label": "a", "wall_ms": 500, "total_cpu_ms": 500, "tu_count": 1, "max_tu": {"target": "libB", "source_rel": "shared.cpp", "dur_ms": 500}}
        r_conf = _assert_valid_svg(self, render_build_svg(a_conf, before=b_conf, theme="dark"), theme="dark")
        rows_cf = _groups_by_role(r_conf, "tu-row")
        self.assertEqual(len(rows_cf), 2)
        self.assertTrue(all(g.attrib["data-state"] == "missing" for g in rows_cf))

        # 4. Comparison-only conflicting explicit targets reconcile matched_tu_count to 0 (never "1 matched TU")
        cmp_conflict = {
            "matched_tu_count": 1,
            "top_regressions": [
                {"before_target": "A", "after_target": "B", "source_rel": "a.cpp", "before_ms": 1000, "after_ms": 500}
            ],
        }
        r_mc = _assert_valid_svg(
            self,
            render_build_svg(
                {"label": "a", "wall_ms": 500, "total_cpu_ms": 500, "tu_count": 1},
                before={"label": "b", "wall_ms": 1000, "total_cpu_ms": 1000, "tu_count": 1},
                comparison=cmp_conflict,
                theme="dark",
            ),
            theme="dark",
        )
        vis_mc = "\n".join(_visible_texts(r_mc))
        self.assertIn("0 matched TUs", vis_mc)
        self.assertNotIn("1 matched TU", vis_mc)

        # 5. Valid max_tu-only single report populates Panel B (positive & zero-duration)
        r_mt_pos = _assert_valid_svg(
            self,
            render_build_svg(
                {"wall_ms": 500, "total_cpu_ms": 500, "tu_count": 1, "max_tu": {"source_rel": "src/a.cpp", "dur_ms": 500}},
                theme="dark",
            ),
            theme="dark",
        )
        rows_mtp = _groups_by_role(r_mt_pos, "tu-row")
        self.assertEqual(len(rows_mtp), 1)
        self.assertIn("a.cpp", " ".join(_visible_texts(rows_mtp[0])))
        self.assertIn("0.50s \u00b7 100.0% Work", " ".join(_visible_texts(rows_mtp[0])))
        self.assertNotIn("No valid compilation durations", "\n".join(_visible_texts(r_mt_pos)))
        self.assertIn("1 TU", "\n".join(_visible_texts(r_mt_pos)))

        r_mt_zero = _assert_valid_svg(
            self,
            render_build_svg(
                {"wall_ms": 0, "total_cpu_ms": 0, "tu_count": 1, "max_tu": {"source_rel": "src/z.cpp", "dur_ms": 0}},
                theme="dark",
            ),
            theme="dark",
        )
        rows_mtz = _groups_by_role(r_mt_zero, "tu-row")
        self.assertEqual(len(rows_mtz), 1)
        self.assertIn("0 ms \u00b7 \u2014 Work", " ".join(_visible_texts(rows_mtz[0])))
        self.assertEqual([el for el in rows_mtz[0] if el.tag.endswith("circle")], [])

    def test_turn3_build_zero_and_contradictory_intervals(self) -> None:
        # 1. Raw Ninja log: reversed interval skipped, equal timestamps preserved as 0ms
        with tempfile.TemporaryDirectory(prefix="bssan-t3-ninja-") as td:
            log_p = Path(td) / ".ninja_log"
            log_p.write_text(
                "# ninja log v5\n"
                "500\t100\t1000000\treversed.cpp.o\th1\n"
                "200\t200\t1000001\tzero.cpp.o\th2\n",
                encoding="utf-8",
            )
            parsed = parse_ninja_log(log_p)
            self.assertEqual([e["output"] for e in parsed["entries"]], ["zero.cpp.o"])
            self.assertEqual(parsed["entries"][0]["dur_ms"], 0)
            rep_z = analyze_ninja_log(log_p)
            for th in ("dark", "light"):
                with self.subTest(case="zero_duration_single", theme=th):
                    rz = _assert_valid_svg(self, render_build_svg(rep_z, theme=th), theme=th)
                    tu_rows = _groups_by_role(rz, "tu-row")
                    self.assertEqual(len(tu_rows), 1)
                    self.assertIn("0 ms", " ".join(_visible_texts(tu_rows[0])))
                    self.assertIn("0 ms", "".join(_title_texts(tu_rows[0])))
                    # Zero measured fill (only track rect), no slowest circle, no callout, no timeline swatch
                    bar_rects = [el for el in tu_rows[0] if el.tag.endswith("rect") and el.attrib.get("fill") != SVG_THEMES[th]["track"]]
                    self.assertEqual(len(bar_rects), 0)
                    self.assertEqual([el for el in tu_rows[0] if el.tag.endswith("circle")], [])
                    self.assertEqual(_groups_by_role(rz, "slowest-callout"), [])
                    self.assertEqual(_groups_by_role(rz, "legend"), [])

        # 2. Contradictory triples rejected -> "No valid compilation durations" (distinct from absent)
        bad_events = [
            {"output": "e1.cpp.o", "display_name": "e1.cpp", "kind": "compile", "rel_start_ms": 0, "rel_end_ms": 0, "dur_ms": 1, "lane": 0},
            {"output": "e2.cpp.o", "display_name": "e2.cpp", "kind": "compile", "rel_start_ms": 0, "rel_end_ms": 10, "dur_ms": 0, "lane": 0},
            {"output": "e3.cpp.o", "display_name": "e3.cpp", "kind": "compile", "rel_start_ms": 0, "rel_end_ms": 10, "dur_ms": 11, "lane": 0},
            {"output": "e4.cpp.o", "display_name": "e4.cpp", "kind": "compile", "rel_start_ms": 10, "rel_end_ms": 5, "dur_ms": 5, "lane": 0},
        ]
        rep_contra = {"label": "contra", "wall_ms": 100, "total_targets": 4, "tu_count": 4, "events": bad_events}
        for svg_s in (
            render_build_svg(rep_contra, theme="dark"),
            render_build_svg(rep_contra, before=rep_contra, theme="dark"),
        ):
            rc = _assert_valid_svg(self, svg_s, theme="dark")
            self.assertEqual(len(_groups_by_role(rc, "job")), 0)
            self.assertEqual(len(_groups_by_role(rc, "tu-row")), 0)
            vis_c = "\n".join(_visible_texts(rc))
            self.assertIn("No valid compilation durations", vis_c)
            self.assertNotIn("No compilation jobs recorded", vis_c)
            self.assertIn("Work \u2014", vis_c)

        # 3. Valid fractional tolerance (0.3 - 0.1 ~= 0.2) accepted cleanly
        rep_frac = {
            "label": "frac",
            "wall_ms": 1.0,
            "total_targets": 1,
            "tu_count": 1,
            "events": [
                {"output": "f.cpp.o", "display_name": "f.cpp", "source_rel": "f.cpp", "kind": "compile", "rel_start_ms": 0.1, "rel_end_ms": 0.3, "dur_ms": 0.2, "lane": 0}
            ],
        }
        rf = _assert_valid_svg(self, render_build_svg(rep_frac, theme="dark"), theme="dark")
        self.assertEqual(len(_groups_by_role(rf, "job")), 1)
        self.assertEqual(len(_groups_by_role(rf, "tu-row")), 1)


class TestAuditCFeedbackFixes(unittest.TestCase):
    def test_graph_before_json_ingests_scan_headers_and_fails_on_empty_json(self) -> None:
        import contextlib
        import io

        with tempfile.TemporaryDirectory(prefix="bssan-ac-graph-") as td:
            root = Path(td)
            d1 = root / "before" / "include"
            d2 = root / "after" / "include"
            d1.mkdir(parents=True)
            d2.mkdir(parents=True)
            (d1 / "leaf.hpp").write_text("#pragma once\n#include <sstream>\ninline int lf() { return 1; }\n", encoding="utf-8")
            (d1 / "api.hpp").write_text('#pragma once\n#include "leaf.hpp"\ninline int api() { return lf(); }\n', encoding="utf-8")
            (d2 / "leaf.hpp").write_text("#pragma once\ninline int lf() { return 1; }\n", encoding="utf-8")
            (d2 / "api.hpp").write_text('#pragma once\n#include "leaf.hpp"\ninline int api() { return lf(); }\n', encoding="utf-8")

            j1 = root / "b.json"
            j2 = root / "a.json"
            self.assertEqual(
                bssan_main(["scan", str(root / "before"), "--passes", "includes", "--no-cache", "--json", str(j1)]),
                0,
            )
            self.assertEqual(
                bssan_main(["scan", str(root / "after"), "--passes", "includes", "--no-cache", "--json", str(j2)]),
                0,
            )

            out_html = root / "graph.html"
            out_json = root / "graph.json"
            out_buf = io.StringIO()
            with contextlib.redirect_stdout(out_buf):
                rc = bssan_main(
                    [
                        "graph",
                        "--before-json",
                        str(j1),
                        "--after-json",
                        str(j2),
                        "-o",
                        str(out_html),
                        "--json-out",
                        str(out_json),
                    ]
                )
            self.assertEqual(rc, 0)
            payload = json.loads(out_json.read_text(encoding="utf-8"))
            self.assertEqual(payload["summary"]["before_headers"], 2)
            self.assertEqual(payload["summary"]["after_headers"], 2)
            self.assertGreater(payload["summary"]["before_edges"], 0)
            self.assertGreater(payload["summary"]["severed_poison_edges"], 0)

            # Empty / malformed JSON fails fast with exit 2 (never silently writes 0 headers with exit 0)
            bad_j = root / "empty.json"
            bad_j.write_text('{"pass1": {}}\n', encoding="utf-8")
            err_buf = io.StringIO()
            with contextlib.redirect_stderr(err_buf):
                rc_bad = bssan_main(["graph", "--before-json", str(bad_j), "-o", str(root / "bad.html")])
            self.assertEqual(rc_bad, 2)
            self.assertIn("yielded 0 headers", err_buf.getvalue())

    def test_pass1_dominator_respects_target_reachability_and_sibling_reinclusion(self) -> None:
        with tempfile.TemporaryDirectory(prefix="bssan-ac-dom-") as td:
            inc = Path(td) / "include"
            inc.mkdir()
            # 1. Partial --headers scan: traits.hpp includes tiny_prim.hpp (no <map>/<sstream>)
            #    AND unscanned heavy_other.hpp (<map>, <sstream>).
            (inc / "tiny_prim.hpp").write_text("#pragma once\n#include <cstdint>\ninline uint32_t tp() { return 1; }\n", encoding="utf-8")
            (inc / "heavy_other.hpp").write_text("#pragma once\n#include <map>\n#include <sstream>\ninline int ho() { return 2; }\n", encoding="utf-8")
            (inc / "traits.hpp").write_text(
                '#pragma once\n#include "tiny_prim.hpp"\n#include "heavy_other.hpp"\ninline int tr() { return (int)tp() + ho(); }\n',
                encoding="utf-8",
            )
            ns_sub = make_default_namespace(
                header_root=inc,
                includes=[str(inc)],
                strict_banned=True,
                jobs=2,
            )
            p1_sub = run_pass1(
                [inc / "traits.hpp", inc / "tiny_prim.hpp"],
                ns_sub,
                ["-std=c++20", f"-I{inc}"],
                [inc],
                [inc],
            )
            tiny_row = next(h for h in p1_sub["headers"] if h["header"] == "tiny_prim.hpp")
            for edge in p1_sub["top_cut_edges"]:
                if edge["from_header"] == "traits.hpp" and edge["to_header"] == "tiny_prim.hpp":
                    self.assertNotIn("map", edge["freed_banned"])
                    self.assertNotIn("sstream", edge["freed_banned"])
                    self.assertLessEqual(edge["freed_includes"], tiny_row["unique_includes"] + 1)
                    self.assertEqual(edge.get("partial_scan_siblings"), 1)

            # 2. Sibling re-inclusion: tt.hpp includes <memory> BEFORE sibling box.hpp,
            #    and box.hpp also includes <memory>. Cutting tt.hpp -> <memory> frees 0!
            (inc / "box.hpp").write_text("#pragma once\n#include <memory>\ninline int bx() { return 1; }\n", encoding="utf-8")
            (inc / "tt.hpp").write_text('#pragma once\n#include <memory>\n#include "box.hpp"\ninline int ttf() { return bx(); }\n', encoding="utf-8")
            p1_sib = run_pass1(
                [inc / "tt.hpp", inc / "box.hpp"],
                make_default_namespace(header_root=inc, includes=[str(inc)], jobs=2),
                ["-std=c++20", f"-I{inc}"],
                [inc],
                [inc],
            )
            tt_mem = [
                e for e in p1_sib["top_cut_edges"]
                if e["from_header"] == "tt.hpp" and e["to_header"] == "<memory>"
            ]
            self.assertEqual(tt_mem, [], f"Expected sibling box.hpp to cancel tt.hpp -> <memory>, got {tt_mem}")

    def test_banned_chain_includes_first_intermediate_system_header(self) -> None:
        from bssan.diff import canonicalize_banned_observations

        with tempfile.TemporaryDirectory(prefix="bssan-ac-chain-") as td:
            inc = Path(td) / "include"
            inc.mkdir()
            (inc / "uses_mem.hpp").write_text("#pragma once\n#include <memory>\ninline int um() { return 1; }\n", encoding="utf-8")
            p1 = run_pass1(
                [inc / "uses_mem.hpp"],
                make_default_namespace(header_root=inc, includes=[str(inc)], jobs=1),
                ["-std=c++20", f"-I{inc}"],
                [inc],
                [inc],
            )
            row = p1["headers"][0]
            # On libstdc++ <memory> pulls <ostream>; if present, chain must include <memory> before <ostream>
            if "ostream" in row["banned"]:
                chain = row["banned"]["ostream"]
                self.assertEqual(chain[0], "uses_mem.hpp")
                self.assertEqual(chain[-1], "<ostream>")
                self.assertIn("<memory>", chain)
                self.assertEqual(row["banned_culprits"]["ostream"], "uses_mem.hpp")
            # And diff.canonicalize_banned_observations resolves project culprit skipping intermediate <...>
            cb, cc, ok = canonicalize_banned_observations(
                "top.hpp",
                {"ostream": ["top.hpp", "rfl/TypeTraits.hpp", "<memory>", "<ostream>"]},
                None,
            )
            self.assertTrue(ok)
            self.assertEqual(cc["ostream"], "rfl/TypeTraits.hpp")
            self.assertEqual(cb["ostream"], ["top.hpp", "rfl/TypeTraits.hpp", "<memory>", "<ostream>"])

    def test_cross_worktree_cache_hits_when_unrelated_headers_added(self) -> None:
        with tempfile.TemporaryDirectory(prefix="bssan-ac-cache-") as td:
            root = Path(td)
            cdir = root / "cache"
            inc_a = root / "core_335" / "include"
            inc_b = root / "stack3_353" / "include"
            for inc in (inc_a, inc_b):
                (inc / "rfl" / "internal").mkdir(parents=True)
                (inc / "rfl" / "internal" / "numconv.hpp").write_text(
                    "#pragma once\n#include <cstdint>\ninline int nc(int x) { return x + 1; }\n",
                    encoding="utf-8",
                )
            # stack3_353 adds brand-new unrelated headers elsewhere in include/
            (inc_b / "rfl" / "json" / "internal").mkdir(parents=True)
            for idx in range(5):
                (inc_b / "rfl" / "json" / "internal" / f"NewHeader{idx}.hpp").write_text(
                    f"#pragma once\ninline int nh{idx}() {{ return {idx}; }}\n",
                    encoding="utf-8",
                )

            rep_a = run_scan(
                make_default_namespace(
                    header_root=inc_a,
                    headers=["rfl/internal/numconv.hpp"],
                    includes=[str(inc_a)],
                    passes="includes,hygiene",
                    no_tidy=True,
                    cache_dir=cdir,
                    jobs=1,
                )
            )
            self.assertEqual(rep_a["pass1"]["cache_hits"], 0)
            self.assertEqual(rep_a["pass2"]["cache_hits"], 0)

            rep_b = run_scan(
                make_default_namespace(
                    header_root=inc_b,
                    headers=["rfl/internal/numconv.hpp"],
                    includes=[str(inc_b)],
                    passes="includes,hygiene",
                    no_tidy=True,
                    cache_dir=cdir,
                    jobs=1,
                )
            )
            self.assertEqual(rep_b["pass1"]["cache_hits"], 1)
            self.assertEqual(rep_b["pass1"]["cache_misses"], 0)
            self.assertEqual(rep_b["pass2"]["cache_hits"], 1)
            self.assertEqual(rep_b["pass2"]["cache_misses"], 0)

            # Verify -I shadowing still invalidates when an earlier -I dir adds a shadowing header
            ov = root / "override"
            ov.mkdir()
            (inc_a / "sub.hpp").write_text("#pragma once\ninline int sv() { return 1; }\n", encoding="utf-8")
            (inc_a / "uses_sub.hpp").write_text("#pragma once\n#include <sub.hpp>\ninline int us() { return sv(); }\n", encoding="utf-8")
            ns_sh = make_default_namespace(
                header_root=inc_a,
                headers=["uses_sub.hpp"],
                includes=[str(ov), str(inc_a)],
                passes="includes",
                cache_dir=cdir,
                jobs=1,
            )
            sh1 = run_scan(ns_sh)
            self.assertEqual(sh1["pass1"]["cache_hits"], 0)
            sh2 = run_scan(ns_sh)
            self.assertEqual(sh2["pass1"]["cache_hits"], 1)
            (ov / "sub.hpp").write_text("#pragma once\n#include <sstream>\ninline int sv() { return 2; }\n", encoding="utf-8")
            sh3 = run_scan(ns_sh)
            self.assertEqual(sh3["pass1"]["cache_hits"], 0)
            self.assertIn("sstream", sh3["pass1"]["headers"][0]["banned"])

    def test_trace_ladder_rejects_svg_and_opt_normalization_and_vs_diffs(self) -> None:
        import contextlib
        import io
        from bssan.trace import (
            analyze_pass3_smells,
            format_trace_ladder_report,
            format_trace_report,
            normalize_opt_argv,
        )

        # 1. --opt -O3 and --opt O3 normalization
        self.assertEqual(normalize_opt_argv(["foo.cpp", "--opt", "-O3"]), ["foo.cpp", "--opt=-O3"])
        self.assertEqual(normalize_opt_argv(["foo.cpp", "--opt", "O3"]), ["foo.cpp", "--opt=-O3"])
        self.assertEqual(normalize_opt_argv(["foo.cpp", "--opt=O2"]), ["foo.cpp", "--opt=-O2"])

        # 2. --ladder --svg fails fast with exit 2 (never silently ignores --svg)
        with tempfile.TemporaryDirectory(prefix="bssan-ac-lad-") as td:
            tu = Path(td) / "t.cpp"
            tu.write_text("int main() { return 0; }\n", encoding="utf-8")
            err_buf = io.StringIO()
            with contextlib.redirect_stderr(err_buf):
                rc = bssan_main(["trace", str(tu), "--ladder", "--svg", str(Path(td) / "out.svg")])
            self.assertEqual(rc, 2)
            self.assertIn("--svg is not supported with --ladder", err_buf.getvalue())

        # 3. Ladder table clarifies Inst* overlap & -ftime-trace overhead
        lad = {
            "label": "tu.cpp",
            "rungs": [
                {
                    "rung": "-O2",
                    "ok": True,
                    "wall_s": 1.0,
                    "delta_wall_pct": 0.0,
                    "rss_mb": 200.0,
                    "obj_bytes": 4096,
                    "debug_bytes": 0,
                    "parse_ms": 100.0,
                    "inst_ms": 600.0,
                    "fe_ms": 550.0,
                    "be_ms": 300.0,
                }
            ],
        }
        for md in (False, True):
            txt = format_trace_ladder_report(lad, markdown=md)
            self.assertIn("Inst", txt)
            self.assertIn("overlapping when nested", txt)
            self.assertIn("-ftime-trace overhead", txt)

        # 4. --vs output prints Before/After AST & ELF deltas + Template/OptFn/ELF diffs + Sema CFG note
        before_res = {
            "ok": True,
            "label": "tu.cpp [before]",
            "timing": {"wall_s": 4.0, "rss_mb": 400.0},
            "ast_stats": {
                "ast_alloc_bytes": 200_000_000,
                "class_tpl_specs": 1000,
                "template_spec_types": 2000,
                "subst_tpl_parm_types": 5000,
                "decls_total": 10000,
                "stmts_total": 20000,
                "max_cfg_blocks": 200,
            },
            "object": {
                "obj_bytes": 100_000,
                "defined_symbols": 100,
                "total_mangled_name_bytes": 20_000,
                "max_mangled_name_len": 500,
                "sections": {".text": 40_000, ".strtab": 20_000},
                "top_code_symbol_families": [
                    {"family": "demo::write_str_into_p<...>", "full_family": "demo::write_str_into_p<...>", "count": 1, "total_code_bytes": 720}
                ],
            },
            "trace": {
                "totals_ms": {"ExecuteCompiler": 3000.0, "Frontend": 2000.0, "Backend": 1000.0},
                "phase_breakdown": [],
                "top_families_by_self_time": [
                    {"kind": "InstantiateFunction", "family": "demo::old_slow<...>", "full_family": "demo::old_slow<...>", "count": 10, "self_ms": 300.0, "pct": 10.0}
                ],
                "top_opt_function_families": [
                    {"family": "demo::opt_fn<...>", "count": 2, "total_ms": 100.0, "pct": 3.3}
                ],
            },
            "smells": [],
        }
        after_res = {
            "ok": True,
            "label": "tu.cpp [after]",
            "timing": {"wall_s": 3.0, "rss_mb": 320.0},
            "ast_stats": {
                "ast_alloc_bytes": 150_000_000,
                "class_tpl_specs": 800,
                "template_spec_types": 1600,
                "subst_tpl_parm_types": 4000,
                "decls_total": 9000,
                "stmts_total": 18000,
                "max_cfg_blocks": 1029,
            },
            "object": {
                "obj_bytes": 140_000,
                "defined_symbols": 150,
                "total_mangled_name_bytes": 25_000,
                "max_mangled_name_len": 600,
                "sections": {".text": 75_000, ".strtab": 25_000},
                "top_code_symbol_families": [
                    {"family": "demo::write_str_into_p<...>", "full_family": "demo::write_str_into_p<...>", "count": 48, "total_code_bytes": 34560}
                ],
            },
            "trace": {
                "totals_ms": {"ExecuteCompiler": 2500.0, "Frontend": 1500.0, "Backend": 1000.0},
                "phase_breakdown": [],
                "top_families_by_self_time": [
                    {"kind": "InstantiateFunction", "family": "demo::old_slow<...>", "full_family": "demo::old_slow<...>", "count": 2, "self_ms": 40.0, "pct": 1.6}
                ],
                "top_opt_function_families": [
                    {"family": "demo::opt_fn<...>", "count": 10, "total_ms": 250.0, "pct": 10.0}
                ],
            },
            "smells": analyze_pass3_smells(
                trace={"totals_ms": {"ExecuteCompiler": 2500.0, "Frontend": 1500.0, "Backend": 1000.0}},
                ast_stats={"max_cfg_blocks": 1029},
            ),
        }
        term_vs = format_trace_report(after_res, before=before_res, markdown=False)
        self.assertIn("(-25.0%)", term_vs)  # AST mem delta
        self.assertIn("(+40.0%)", term_vs)  # .o delta
        self.assertIn("Biggest Frontend Template Wins", term_vs)
        self.assertIn("Biggest Backend OptFunction Regressions", term_vs)
        self.assertIn("Biggest ELF Symbol Family Code Regressions", term_vs)
        self.assertIn("demo::write_str_into_p<...>", term_vs)
        self.assertIn("consteval/if-constexpr", term_vs)
        md_vs = format_trace_report(after_res, before=before_res, markdown=True)
        self.assertIn("Biggest ELF Symbol Family Code Regressions", md_vs)

    def test_elf_diff_cli_catches_duplicated_weak_symbol_bloat(self) -> None:
        import contextlib
        import io
        import shutil
        import subprocess

        with tempfile.TemporaryDirectory(prefix="bssan-ac-elf-") as td:
            root = Path(td)
            src_b = root / "before.cpp"
            src_a = root / "after.cpp"
            src_b.write_text(
                "__attribute__((noinline)) int sink_val(int x) { volatile int y = x * 3; return y + 1; }\n"
                "int entry(int x) { return sink_val(x); }\n",
                encoding="utf-8",
            )
            src_a.write_text(
                "template <int I>\n"
                "__attribute__((noinline)) int write_str_into_p(int x) {\n"
                "  volatile int a = x + I; volatile int b = a * (I + 3); volatile int c = b ^ (I * 7);\n"
                "  return a + b + c;\n"
                "}\n"
                "int entry(int x) {\n"
                "  return write_str_into_p<0>(x) + write_str_into_p<1>(x) + write_str_into_p<2>(x)\n"
                "       + write_str_into_p<3>(x) + write_str_into_p<4>(x) + write_str_into_p<5>(x)\n"
                "       + write_str_into_p<6>(x) + write_str_into_p<7>(x);\n"
                "}\n",
                encoding="utf-8",
            )
            obj_b = root / "before.o"
            obj_a = root / "after.o"
            for comp in ("clang++", "g++"):
                if not shutil.which(comp):
                    continue
                with self.subTest(compiler=comp):
                    subprocess.run([comp, "-std=c++20", "-O2", "-c", str(src_b), "-o", str(obj_b)], check=True)
                    subprocess.run([comp, "-std=c++20", "-O2", "-c", str(src_a), "-o", str(obj_a)], check=True)
                    j_out = root / f"elf_{comp}.json"
                    out_buf = io.StringIO()
                    with contextlib.redirect_stdout(out_buf):
                        rc = bssan_main(["elf-diff", str(obj_b), str(obj_a), "--json", str(j_out)])
                    self.assertEqual(rc, 0)
                    rep = json.loads(j_out.read_text(encoding="utf-8"))
                    self.assertEqual(rep["schema_version"], 1)
                    self.assertGreater(rep["delta"]["obj_bytes"], 0)
                    grown_fams = {r["family"]: r for r in rep["grown_families"]}
                    matched = [r for fam, r in grown_fams.items() if "write_str_into_p" in fam]
                    self.assertTrue(matched, f"Expected write_str_into_p family in {list(grown_fams)}")
                    self.assertEqual(matched[0]["before_count"], 0)
                    self.assertEqual(matched[0]["after_count"], 8)
                    self.assertGreater(matched[0]["delta_code_bytes"], 0)
                    self.assertIn("write_str_into_p", out_buf.getvalue())

    def test_diff_pass2_multiset_exact_accounting_and_line_shift_stability(self) -> None:
        from bssan.diff import build_diff_parser, compute_multi_diff

        base = {
            "pass2": {
                "total_findings": 3,
                "findings": [
                    {"file": "a.hpp", "line": 10, "check": "bssan:always-inline-large-fn", "message": "always_inline on large (26-line function)"},
                    {"file": "a.hpp", "line": 20, "check": "bssan:signed-char-ctype", "message": "signed char passed to isdigit"},
                    {"file": "a.hpp", "line": 30, "check": "bssan:signed-char-ctype", "message": "signed char passed to isdigit"},
                ],
            }
        }
        cand = {
            "pass2": {
                "total_findings": 4,
                "findings": [
                    # Shifted line + volatile line count 26 -> 30: NOT a new+fixed pair!
                    {"file": "a.hpp", "line": 14, "check": "bssan:always-inline-large-fn", "message": "always_inline on large (30-line function)"},
                    # Same duplicate finding now appears 3 times instead of 2 -> exactly +1 new, -0 fixed!
                    {"file": "a.hpp", "line": 24, "check": "bssan:signed-char-ctype", "message": "signed char passed to isdigit"},
                    {"file": "a.hpp", "line": 34, "check": "bssan:signed-char-ctype", "message": "signed char passed to isdigit"},
                    {"file": "a.hpp", "line": 44, "check": "bssan:signed-char-ctype", "message": "signed char passed to isdigit"},
                ],
            }
        }
        d = compute_multi_diff([base, cand], ["base", "cand"])
        p2 = d["pass2"]
        cmp_p2 = p2["comparisons"][-1]
        self.assertEqual(cmp_p2["new_count"], 1)
        self.assertEqual(cmp_p2["fixed_count"], 0)
        self.assertEqual(len(p2["new_findings"]), 1)
        self.assertEqual(len(p2["fixed_findings"]), 0)
        self.assertEqual(p2["totals"][0] + cmp_p2["new_count"] - cmp_p2["fixed_count"], p2["totals"][1])

        # diff --headers accepts space-separated, comma-separated, and repeatable forms
        ap = build_diff_parser()
        ns = ap.parse_args(["b.json", "c.json", "--headers", "a.hpp", "b.hpp", "--headers", "c.hpp,d.hpp"])
        self.assertEqual(ns.headers, ["a.hpp", "b.hpp", "c.hpp,d.hpp"])

    def test_scan_cli_headers_prefix_strip_cxx_alias_and_matrix_progress(self) -> None:
        import contextlib
        import io
        from bssan.cli import build_scan_parser
        from bssan.core import collect_headers
        from bssan.matrix import run_matrix

        with tempfile.TemporaryDirectory(prefix="bssan-ac-cli-") as td:
            repo = Path(td) / "repo"
            inc = repo / "include"
            (inc / "rfl").mkdir(parents=True)
            (inc / "rfl" / "a.hpp").write_text("#pragma once\ninline int fa() { return 1; }\n", encoding="utf-8")
            (inc / "rfl" / "b.hpp").write_text("#pragma once\ninline int fb() { return 2; }\n", encoding="utf-8")

            # Auto-strips repo-relative include/ prefix and splits comma-separated args
            got = collect_headers(inc, ["include/rfl/a.hpp,rfl/b.hpp"], [])
            self.assertEqual([p.name for p in got], ["a.hpp", "b.hpp"])

            # --cxx and --compiler aliases + space-separated & repeatable --headers
            ap = build_scan_parser()
            ns = ap.parse_args(
                [str(repo), "--cxx", "g++", "--headers", "rfl/a.hpp", "--headers", "rfl/b.hpp"]
            )
            self.assertEqual(ns.clang, "g++")
            self.assertEqual(ns.headers, ["rfl/a.hpp", "rfl/b.hpp"])

            # Matrix stderr progress streaming + quiet suppression
            err_on = io.StringIO()
            with contextlib.redirect_stderr(err_on):
                run_matrix(
                    ref_specs=[("v1", str(repo))],
                    compiler_specs=[("clang++:-O2", "clang++", ["-O2"])],
                    suites=["minimal"],
                    custom_tus=[],
                    suite_kind="generic",
                    suite_header="rfl/a.hpp",
                    collect_stats=False,
                    preflight=False,
                    progress=True,
                )
            self.assertIn("[bssan matrix 1/1]", err_on.getvalue())
            self.assertIn("minimal", err_on.getvalue())

            err_off = io.StringIO()
            with contextlib.redirect_stderr(err_off):
                run_matrix(
                    ref_specs=[("v1", str(repo))],
                    compiler_specs=[("clang++:-O2", "clang++", ["-O2"])],
                    suites=["minimal"],
                    custom_tus=[],
                    suite_kind="generic",
                    suite_header="rfl/a.hpp",
                    collect_stats=False,
                    preflight=False,
                    progress=False,
                )
            self.assertEqual(err_off.getvalue(), "")

    def test_round7_followups_has_include_probes_llvm_nm_version_and_partial_footnote(self) -> None:
        import contextlib
        import io
        import shutil
        import subprocess
        from bssan.core import print_report
        from bssan.trace import Colors, find_companion_tool

        with tempfile.TemporaryDirectory(prefix="bssan-r7-fu-") as td:
            root = Path(td)
            cdir = root / "cache"
            inc_a = root / "wt_a" / "include"
            inc_b = root / "wt_b" / "include"
            inc_a.mkdir(parents=True)
            inc_b.mkdir(parents=True)

            # 1. Literal __has_include(<expected>) + __has_include("opt_hook.hpp") survives unrelated
            #    headers added in wt_b (100% cache hit), while adding opt_hook.hpp invalidates cleanly,
            #    and macro-computed __has_include(HDR_MACRO) conservatively falls back to include_tree_hash.
            lit_src = (
                "#pragma once\n"
                "#if __has_include(<expected>)\n#endif\n"
                '#if __has_include("opt_hook.hpp")\n#include "opt_hook.hpp"\n#endif\n'
                "inline int lit_fn() { return 1; }\n"
            )
            mac_src = (
                "#pragma once\n"
                '#define MY_OPT "opt_hook.hpp"\n'
                "#if __has_include(MY_OPT)\n#endif\n"
                "inline int mac_fn() { return 2; }\n"
            )
            for inc in (inc_a, inc_b):
                (inc / "lit.hpp").write_text(lit_src, encoding="utf-8")
                (inc / "mac.hpp").write_text(mac_src, encoding="utf-8")
            # wt_b adds unrelated headers elsewhere
            (inc_b / "extra").mkdir()
            for idx in range(4):
                (inc_b / "extra" / f"unrel_{idx}.hpp").write_text("#pragma once\n", encoding="utf-8")

            r_a = run_scan(
                make_default_namespace(
                    header_root=inc_a,
                    headers=["lit.hpp", "mac.hpp"],
                    includes=[str(inc_a)],
                    passes="includes",
                    cache_dir=cdir,
                    jobs=1,
                )
            )
            self.assertEqual(r_a["pass1"]["cache_hits"], 0)
            r_b = run_scan(
                make_default_namespace(
                    header_root=inc_b,
                    headers=["lit.hpp", "mac.hpp"],
                    includes=[str(inc_b)],
                    passes="includes",
                    cache_dir=cdir,
                    jobs=1,
                )
            )
            # lit.hpp HITS across worktrees despite 4 unrelated files; mac.hpp conservatively MISSES
            self.assertEqual(r_b["pass1"]["cache_hits"], 1)
            self.assertEqual(r_b["pass1"]["cache_misses"], 1)

            # Adding opt_hook.hpp in wt_b MUST invalidate lit.hpp's literal probe!
            (inc_b / "opt_hook.hpp").write_text("#pragma once\n#include <sstream>\n", encoding="utf-8")
            r_b2 = run_scan(
                make_default_namespace(
                    header_root=inc_b,
                    headers=["lit.hpp"],
                    includes=[str(inc_b)],
                    passes="includes",
                    cache_dir=cdir,
                    jobs=1,
                )
            )
            self.assertEqual(r_b2["pass1"]["cache_hits"], 0)
            self.assertIn("sstream", r_b2["pass1"]["headers"][0]["banned"])

            # 2. find_companion_tool prefers llvm-nm even under --cxx g++ when llvm-nm is on PATH
            if shutil.which("llvm-nm") and shutil.which("g++"):
                picked = find_companion_tool("g++", ("llvm-nm", "nm"))
                self.assertIsNotNone(picked)
                self.assertIn("llvm-nm", Path(str(picked)).name)
                # Verify GCC C++20 generic lambda .o demangles cleanly with --cxx g++
                src_b = root / "g_before.cpp"
                src_a = root / "g_after.cpp"
                src_b.write_text("int g_entry(int x) { return x + 1; }\n", encoding="utf-8")
                src_a.write_text(
                    "template <class F> __attribute__((noinline)) int run_lam(F f, int x) { return f(x); }\n"
                    "int g_entry(int x) {\n"
                    "  auto lam = []<int N>(auto v) __attribute__((noinline)) { volatile int t = v + N; return t * 3; };\n"
                    "  return lam.template operator()<1>(x) + lam.template operator()<2>(x);\n"
                    "}\n",
                    encoding="utf-8",
                )
                ob, oa = root / "gb.o", root / "ga.o"
                subprocess.run(["g++", "-std=c++20", "-O2", "-c", str(src_b), "-o", str(ob)], check=True)
                subprocess.run(["g++", "-std=c++20", "-O2", "-c", str(src_a), "-o", str(oa)], check=True)
                ej = root / "g_elf.json"
                self.assertEqual(
                    bssan_main(["elf-diff", str(ob), str(oa), "--cxx", "g++", "--json", str(ej)]),
                    0,
                )
                erep = json.loads(ej.read_text(encoding="utf-8"))
                self.assertFalse(
                    any(r["family"].startswith("_ZZ") for r in erep["grown_families"]),
                    f"Expected demangled GCC C++20 lambda families, got {erep['grown_families']}",
                )

            # 3. <version> + __cpp_lib_* suppression against clang-tidy (incl. no-angle-bracket message)
            if shutil.which("clang-tidy"):
                (inc_a / "ver_hdr.hpp").write_text(
                    "#ifndef VER_HDR_HPP_\n"
                    "#define VER_HDR_HPP_\n"
                    "#include <version>\n"
                    "#if defined(__cpp_lib_expected)\n"
                    "inline constexpr int has_exp = 1;\n"
                    "#else\n"
                    "inline constexpr int has_exp = 0;\n"
                    "#endif\n"
                    "#endif\n",
                    encoding="utf-8",
                )
                rv = run_scan(
                    make_default_namespace(
                        header_root=inc_a,
                        headers=["ver_hdr.hpp"],
                        includes=[str(inc_a)],
                        passes="hygiene",
                        no_tidy=False,
                        no_cache=True,
                        jobs=1,
                    )
                )
                ver_unused = [
                    f for f in rv["pass2"]["findings"]
                    if f["check"] == "include-cleaner:unused" and "version" in f["message"]
                ]
                self.assertEqual(ver_unused, [], f"Expected <version> unused warning suppressed, got {ver_unused}")

            # 4. Partial-scan dominator table displays ~ prefix and footnote
            fake_rep = {
                "pass1": {
                    "headers_scanned": 3,
                    "max_pp_loc": 30000,
                    "median_pp_loc": 25000,
                    "headers_with_banned": 0,
                    "preprocess_failures": 0,
                    "cache_hits": 0,
                    "cache_misses": 3,
                    "headers": [],
                    "culprits": [],
                    "top_fan_in": [],
                    "top_cut_edges": [
                        {
                            "from_header": "TypeTraits.hpp",
                            "to_header": "<memory>",
                            "freed_includes": 96,
                            "est_freed_pp_loc": 24061,
                            "consumer_fan_in": 1,
                            "leverage_score": 24061,
                            "freed_banned": [],
                            "partial_scan_siblings": 36,
                        }
                    ],
                }
            }
            out_buf = io.StringIO()
            with contextlib.redirect_stdout(out_buf):
                print_report(fake_rep, None, [], make_default_namespace(), Colors(False))
            out_txt = out_buf.getvalue()
            self.assertIn("~24,061", out_txt)
            self.assertIn("upper-bound estimate from a partial --headers scan (up to 36 unscanned sibling", out_txt)

    def test_clang23_source_async_be_header_parse_profiling(self) -> None:
        """Clang 23 emits Source header spans as async ph='b'/'e' pairs (child flushed before parent)."""
        import shutil

        from bssan.trace import Colors, compile_and_trace_tu, format_trace_report, parse_time_trace

        # 1. Synthetic Clang 23 async b/e trace (identical id=0, child emitted before parent)
        with tempfile.TemporaryDirectory(prefix="bssan-src-be-") as td:
            root = Path(td)
            tf_be = root / "clang23.json"
            tf_be.write_text(
                json.dumps(
                    {
                        "traceEvents": [
                            {"pid": 1, "tid": 1, "ts": 1000, "dur": 10000, "ph": "X", "name": "Frontend"},
                            {"pid": 1, "tid": 1, "ts": 1000, "dur": 10000, "ph": "X", "name": "ExecuteCompiler"},
                            {"pid": 1, "tid": 1, "ts": 2000, "cat": "Source", "ph": "b", "id": 0, "name": "Source", "args": {"detail": "/proj/include/b.hpp"}},
                            {"pid": 1, "tid": 1, "ts": 4000, "cat": "Source", "ph": "e", "id": 0, "name": "Source"},
                            {"pid": 1, "tid": 1, "ts": 1500, "cat": "Source", "ph": "b", "id": 0, "name": "Source", "args": {"detail": "/proj/include/a.hpp"}},
                            {"pid": 1, "tid": 1, "ts": 6500, "cat": "Source", "ph": "e", "id": 0, "name": "Source"},
                            {"pid": 1, "tid": 1, "ts": 7000, "cat": "Source", "ph": "b", "id": 0, "name": "Source", "args": {"detail": "/proj/include/c.hpp"}},
                            {"pid": 1, "tid": 1, "ts": 8000, "cat": "Source", "ph": "e", "id": 0, "name": "Source"},
                            {"pid": 1, "tid": 1, "ts": 0, "dur": 6000, "ph": "X", "name": "Total Source", "args": {"count": 3}},
                        ]
                    }
                ),
                encoding="utf-8",
            )
            parsed = parse_time_trace(tf_be)
            top_inc = parsed["top_parsed_headers"]
            top_self = parsed["top_parsed_headers_by_self_time"]
            self.assertEqual(len(top_inc), 3)
            self.assertEqual(top_inc[0]["file"], "/proj/include/a.hpp")
            self.assertAlmostEqual(top_inc[0]["total_ms"], 5.0, places=2)
            self.assertAlmostEqual(top_inc[0]["self_ms"], 3.0, places=2)
            self.assertEqual(top_inc[1]["file"], "/proj/include/b.hpp")
            self.assertAlmostEqual(top_inc[1]["total_ms"], 2.0, places=2)
            self.assertAlmostEqual(top_inc[1]["self_ms"], 2.0, places=2)
            self.assertEqual(top_inc[2]["file"], "/proj/include/c.hpp")
            self.assertAlmostEqual(top_inc[2]["total_ms"], 1.0, places=2)
            self.assertEqual([r["file"] for r in top_self], [
                "/proj/include/a.hpp",
                "/proj/include/b.hpp",
                "/proj/include/c.hpp",
            ])

            # Legacy ph="X" Source events continue to work too
            tf_x = root / "legacy.json"
            tf_x.write_text(
                json.dumps(
                    {
                        "traceEvents": [
                            {"pid": 1, "tid": 1, "ts": 1000, "dur": 4000, "ph": "X", "name": "Source", "args": {"detail": "/proj/outer.hpp"}},
                            {"pid": 1, "tid": 1, "ts": 2000, "dur": 1500, "ph": "X", "name": "Source", "args": {"detail": "/proj/inner.hpp"}},
                        ]
                    }
                ),
                encoding="utf-8",
            )
            parsed_x = parse_time_trace(tf_x)
            self.assertEqual(parsed_x["top_parsed_headers"][0]["file"], "/proj/outer.hpp")
            self.assertAlmostEqual(parsed_x["top_parsed_headers"][0]["total_ms"], 4.0, places=2)
            self.assertAlmostEqual(parsed_x["top_parsed_headers"][0]["self_ms"], 2.5, places=2)

            # Verify terminal and markdown report rendering show both inclusive & self tables
            rep = {
                "schema_version": 1,
                "ok": True,
                "label": "clang23.json",
                "mode": "trace-json",
                "trace": parsed,
                "smells": [],
                "wall_ms": 10.0,
            }
            txt = format_trace_report(rep, markdown=False, colors=Colors(False))
            self.assertIn("Parsed Headers (Source, inclusive):", txt)
            self.assertIn("Parsed Headers (SELF / exclusive parse time):", txt)
            self.assertIn("/proj/include/a.hpp", txt)
            md = format_trace_report(rep, markdown=True, colors=Colors(False))
            self.assertIn("### Top Parsed Headers (Source)", md)
            self.assertIn("### Top Parsed Headers (SELF / Exclusive Parse Time)", md)

            # 2. Live host Clang test verifying real -ftime-trace populates top_parsed_headers
            if shutil.which("clang++"):
                inc = root / "inc"
                inc.mkdir()
                (inc / "leaf.hpp").write_text("#pragma once\n#include <vector>\nstruct Leaf { std::vector<int> v; };\n", encoding="utf-8")
                (inc / "mid.hpp").write_text('#pragma once\n#include "leaf.hpp"\nstruct Mid { Leaf l; };\n', encoding="utf-8")
                tu = root / "main.cpp"
                tu.write_text('#include "mid.hpp"\nint use_mid(const Mid& m) { return static_cast<int>(m.l.v.size()); }\n', encoding="utf-8")
                live_rep = compile_and_trace_tu(
                    tu,
                    clang="clang++",
                    std="c++20",
                    include_dirs=[inc],
                    granularity=1,
                )
                self.assertTrue(live_rep["ok"], live_rep.get("error"))
                self.assertTrue(
                    live_rep["trace"]["top_parsed_headers"],
                    "Expected non-empty top_parsed_headers on live host Clang",
                )
                self.assertTrue(
                    live_rep["trace"]["top_parsed_headers_by_self_time"],
                    "Expected non-empty top_parsed_headers_by_self_time on live host Clang",
                )

    def test_gcc_pass2_hygiene_strips_clang_only_flags(self) -> None:
        """Pass 2 self-containment & guard checks succeed under g++ without Clang-only -Wheader-hygiene."""
        import shutil

        if not shutil.which("g++"):
            self.skipTest("g++ not installed")

        with tempfile.TemporaryDirectory(prefix="bssan-gcc-p2-") as td:
            inc = Path(td) / "include"
            inc.mkdir()
            (inc / "ok.hpp").write_text(
                "#ifndef DEMO_OK_HPP_\n#define DEMO_OK_HPP_\n"
                "struct DemoOk { int value = 7; };\n"
                "#endif\n",
                encoding="utf-8",
            )
            (inc / "unguarded.hpp").write_text(
                "struct UnguardedDup { int x; };\n",
                encoding="utf-8",
            )
            rep = run_scan(
                make_default_namespace(
                    header_root=inc,
                    includes=[str(inc)],
                    clang="g++",
                    passes="includes,hygiene",
                    no_tidy=True,
                    no_cache=True,
                    jobs=1,
                )
            )
            p2_by = {h["header"]: h for h in rep["pass2"]["headers"]}
            self.assertTrue(p2_by["ok.hpp"]["self_contained"], p2_by["ok.hpp"].get("compile_error"))
            self.assertTrue(p2_by["ok.hpp"]["guard_ok"])
            self.assertEqual(p2_by["ok.hpp"]["compile_error"], "")
            self.assertTrue(p2_by["unguarded.hpp"]["self_contained"])
            self.assertFalse(p2_by["unguarded.hpp"]["guard_ok"])

            # what-if-drop under g++ also succeeds without Clang-only flag warnings
            w_res = run_what_if_drop(
                inc / "ok.hpp",
                ["nonexistent.hpp"],
                clang="g++",
                header_root=inc,
                include_dirs=[inc],
            )
            self.assertTrue(w_res["before_ok"], w_res.get("before_error"))
            self.assertTrue(w_res["after_ok"], w_res.get("after_error"))

    def test_build_vs_surfaces_removed_and_added_tus(self) -> None:
        """`bssan build --vs` exposes removed_tus/added_tus and surfaces [removed]/[added] rows."""
        from bssan.build import analyze_ninja_log, compare_build_reports, format_build_report
        from bssan.trace import Colors

        with tempfile.TemporaryDirectory(prefix="bssan-build-rem-") as td:
            root = Path(td)
            b_dir = root / "before"
            a_dir = root / "after"
            b_dir.mkdir()
            a_dir.mkdir()

            (b_dir / ".ninja_log").write_text(
                "# ninja log v5\n"
                "0\t1500\t1000\tCMakeFiles/lib.dir/src/kept.cpp.o\th2\n"
                "0\t2580\t1000\tCMakeFiles/lib.dir/src/yyjson.c.o\th1\n",
                encoding="utf-8",
            )
            (a_dir / ".ninja_log").write_text(
                "# ninja log v5\n"
                "0\t900\t2000\tCMakeFiles/lib.dir/src/new_parser.cpp.o\th3\n"
                "0\t1200\t2000\tCMakeFiles/lib.dir/src/kept.cpp.o\th2b\n",
                encoding="utf-8",
            )

            rep_b = analyze_ninja_log(b_dir, label="before")
            rep_a = analyze_ninja_log(a_dir, label="after")
            cmp_res = compare_build_reports(rep_b, rep_a, top_n=10)

            self.assertEqual(cmp_res["removed_tu_count"], 1)
            self.assertEqual(cmp_res["added_tu_count"], 1)
            self.assertEqual(len(cmp_res["removed_tus"]), 1)
            self.assertEqual(cmp_res["removed_tus"][0]["status"], "removed")
            self.assertIn("yyjson.c", cmp_res["removed_tus"][0]["display_name"])
            self.assertEqual(cmp_res["removed_tus"][0]["before_ms"], 2580)
            self.assertIsNone(cmp_res["removed_tus"][0]["after_ms"])
            self.assertEqual(cmp_res["removed_tus"][0]["delta_ms"], -2580)

            self.assertEqual(len(cmp_res["added_tus"]), 1)
            self.assertEqual(cmp_res["added_tus"][0]["status"], "added")
            self.assertIn("new_parser.cpp", cmp_res["added_tus"][0]["display_name"])
            self.assertIsNone(cmp_res["added_tus"][0]["before_ms"])
            self.assertEqual(cmp_res["added_tus"][0]["after_ms"], 900)
            self.assertEqual(cmp_res["added_tus"][0]["delta_ms"], 900)

            # Matched lists stay clean & backwards-compatible
            self.assertEqual(len(cmp_res["top_speedups"]), 1)
            self.assertIn("kept.cpp", cmp_res["top_speedups"][0]["display_name"])
            self.assertEqual(cmp_res["top_regressions"], [])

            term = format_build_report(rep_a, before=rep_b, comparison=cmp_res, markdown=False, colors=Colors(False))
            self.assertIn("1 removed, 1 added", term)
            self.assertIn("[removed]", term)
            self.assertIn("yyjson.c", term)
            self.assertIn("[added]", term)
            self.assertIn("new_parser.cpp", term)
            # Removed 2.58s TU ranks ahead of matched -0.30s speedup
            self.assertLess(term.index("yyjson.c"), term.index("kept.cpp"))

            md = format_build_report(rep_a, before=rep_b, comparison=cmp_res, markdown=True, colors=Colors(False))
            self.assertIn("1 removed, 1 added", md)
            self.assertIn("`[removed]`", md)
            self.assertIn("`[added]`", md)
            self.assertIn("yyjson.c", md)
            self.assertIn("new_parser.cpp", md)

    def test_what_if_drop_transitive_project_and_system_shadow(self) -> None:
        """`what-if-drop --transitive`/`--shadow` drops transitive project (incl. relative) & system headers."""
        import contextlib
        import io
        import shutil

        from bssan.core import format_what_if_drop_report

        if not shutil.which("clang++"):
            self.skipTest("clang++ not installed")

        with tempfile.TemporaryDirectory(prefix="bssan-whatif-trans-") as td:
            repo = Path(td)
            inc = repo / "include"
            (inc / "lib" / "sub").mkdir(parents=True)

            heavy_orig = (
                "#pragma once\n"
                "#include <regex>\n"
                + "".join(f"inline int heavy_fn_{i}() {{ return {i}; }}\n" for i in range(40))
            )
            heavy_path = inc / "lib" / "heavy.hpp"
            heavy_path.write_text(heavy_orig, encoding="utf-8")
            # Three distinct include styles reaching heavy.hpp: sibling quote, root-relative, parent ../
            (inc / "lib" / "a.hpp").write_text('#pragma once\n#include "heavy.hpp"\ninline int fa() { return 1; }\n', encoding="utf-8")
            (inc / "lib" / "b.hpp").write_text('#pragma once\n#include "lib/heavy.hpp"\ninline int fb() { return 2; }\n', encoding="utf-8")
            (inc / "lib" / "sub" / "c.hpp").write_text('#pragma once\n#include "../heavy.hpp"\ninline int fc() { return 3; }\n', encoding="utf-8")
            (inc / "lib" / "chrono_user.hpp").write_text("#pragma once\n#include <chrono>\ninline int fch() { return 4; }\n", encoding="utf-8")
            (inc / "umbrella.hpp").write_text(
                '#pragma once\n'
                '#include "lib/a.hpp"\n'
                '#include "lib/b.hpp"\n'
                '#include "lib/sub/c.hpp"\n'
                '#include "lib/chrono_user.hpp"\n',
                encoding="utf-8",
            )

            # 1. Default (non-transitive): 0 direct matches, hints --transitive
            res_direct = run_what_if_drop(
                inc / "umbrella.hpp",
                ["heavy.hpp"],
                header_root=inc,
                include_dirs=[inc],
                transitive=False,
            )
            self.assertFalse(res_direct["transitive"])
            self.assertEqual(res_direct["dropped_includes"], [])
            self.assertEqual(res_direct["pp_loc"]["delta"], 0)
            self.assertIn("lib/heavy.hpp", res_direct["transitive_hint_matches"])
            rep_direct = format_what_if_drop_report(res_direct)
            self.assertIn("--transitive", rep_direct)

            # 2. CLI --transitive on project header: drops across sibling, root-relative & ../ edges
            buf_proj = io.StringIO()
            with contextlib.redirect_stdout(buf_proj):
                rc = bssan_main(
                    [
                        "what-if-drop",
                        str(repo),
                        "umbrella.hpp",
                        "--drop",
                        "heavy.hpp",
                        "--transitive",
                        "--json",
                        "-",
                    ]
                )
            self.assertEqual(rc, 0)
            res_proj = json.loads(buf_proj.getvalue())
            self.assertTrue(res_proj["transitive"])
            self.assertTrue(res_proj["before_ok"])
            self.assertTrue(res_proj["after_ok"])
            self.assertIn("lib/heavy.hpp", res_proj["shadowed_headers"])
            self.assertIn("lib/heavy.hpp", res_proj["eliminated_project_includes"])
            self.assertIn("regex", res_proj["default_banned"]["eliminated"])
            self.assertEqual(res_proj["project_includes"]["delta"], -1)
            self.assertLess(res_proj["pp_loc"]["delta"], -1000)
            # Disk untouched
            self.assertEqual(heavy_path.read_text(encoding="utf-8"), heavy_orig)

            # 3. CLI --shadow alias on system header <chrono>
            buf_sys = io.StringIO()
            with contextlib.redirect_stdout(buf_sys):
                rc2 = bssan_main(
                    [
                        "what-if-drop",
                        str(repo),
                        "umbrella.hpp",
                        "--drop",
                        "<chrono>",
                        "--shadow",
                        "--json",
                        "-",
                    ]
                )
            self.assertEqual(rc2, 0)
            res_sys = json.loads(buf_sys.getvalue())
            self.assertTrue(res_sys["transitive"])
            self.assertTrue(res_sys["before_ok"])
            self.assertTrue(res_sys["after_ok"])
            self.assertIn("<chrono>", res_sys["shadowed_headers"])
            self.assertIn("chrono", res_sys["strict_banned"]["eliminated"])
            self.assertLess(res_sys["system_includes"]["delta"], 0)
            self.assertLess(res_sys["pp_loc"]["delta"], -500)


if __name__ == "__main__":
    unittest.main()
