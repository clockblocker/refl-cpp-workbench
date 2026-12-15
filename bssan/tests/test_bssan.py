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
        # Mixed reps: NOT hoisted
        self.assertEqual(len(_groups_by_role(r_mix, "section-context")), 0)
        mtrows = {g.attrib["data-metric"]: g for g in _groups_by_role(r_mix, "tornado-row")}
        self.assertIn("tu_beta.cpp", "".join(_visible_texts(mtrows["fe_ms"])))
        self.assertIn("tu_beta.cpp", "".join(_visible_texts(mtrows["obj_bytes"])))
        # Wait: let's make obj_bytes won by tu_alpha (-60%) and fe_ms won by tu_beta (+30%) so reps actually differ!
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
            self.assertNotIn("+800", vis_adv)
            tu_rows = _groups_by_role(r_adv, "tu-row")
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


if __name__ == "__main__":
    unittest.main()
