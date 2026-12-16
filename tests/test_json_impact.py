from __future__ import annotations

import json
import math
from pathlib import Path
import re
import subprocess
import tempfile
import unittest
from xml.etree import ElementTree as ET

from wb import build_parser
from workbench.json_impact_matrix import check_matrix, labels, render_matrices, suite_table
from workbench.json_impact_report import ADOPTERS, OFFICIAL, downstream_svg, library_svg, render, summarize


def run_receipt(reversed_order=False):
    variants = ["tip", "main"] if reversed_order else ["main", "tip"]
    cases = []
    workloads = [(f"{key}_{direction}", "official") for key in OFFICIAL for direction in ("read", "write")]
    for consumer, count in (("slang", 8), ("fanuc", 3), ("wolf", 5), ("moqx", 3), ("other", 9)):
        workloads.extend((f"{consumer}_{i}", consumer) for i in range(count))
    for index, (name, consumer) in enumerate(workloads):
        speed = 4.0 if index % 2 else 1.0
        timing = {
            "main": {"speedup_vs_v0": 1.0, "speedup_vs_v1": 1 / speed},
            "tip": {"speedup_vs_v0": speed, "speedup_vs_v1": 1.0},
        }
        if reversed_order:
            for sample in timing.values():
                sample["speedup_vs_v0"], sample["speedup_vs_v1"] = sample["speedup_vs_v1"], sample["speedup_vs_v0"]
        cases.append({"name": name, "consumer": consumer, "golden_match": True,
                      "variants": {v: dict(timing[v], golden="test", ok=True, iqr_ratio_v0_pct=1.5, iqr_ratio_v1_pct=2.5) for v in variants}})
    build = {}
    for key in variants:
        seconds = 12 if key == "main" else 15
        build[key] = {"lib": {"git_head": key * 10, "cached": False, "ninja_s": seconds},
                      "suite": {"tus": {c: {"compile_s": seconds} for c in (*ADOPTERS, "official")}}}
    return {"build": build, "variants": variants, "host": {}, "suite": "main", "write_mode": "alloc",
            "rounds": 30, "cases": cases, "golden_parity": True, "all_ok": True}


class TestJsonImpact(unittest.TestCase):
    def setUp(self):
        self.meta = {"refs": {"main": "main" * 10, "tip": "tip" * 10}, "repeats": 2, "rounds": 30}
        self.runs = [run_receipt(), run_receipt(True)]

    def test_parser(self):
        args = build_parser().parse_args(["json-impact", "run", "candidate", "--require-native"])
        self.assertEqual((args.vs, args.tip, args.rounds, args.repeats), ("origin/main", "candidate", 30, 3))
        self.assertTrue(args.require_native)
        three = build_parser().parse_args(["json-impact", "run", "candidate", "--two-engines", "fallback"])
        self.assertEqual(three.two_engines, "fallback")

    def test_reversed_order_and_geometric_mean(self):
        data = summarize(self.meta, self.runs)
        self.assertEqual(data["case_speedup"]["citm_write"], 4)
        self.assertAlmostEqual(data["speedup"]["official"], 2)
        self.assertEqual(data["paired_iqr_pct"]["citm_write"], 2.0)
        self.assertEqual(data["compile_s"]["slang"], {"main": 12, "tip": 15})
        self.assertEqual(sum(len(data["groups"][group]) for group in ADOPTERS), 19)

    def test_bad_receipts_cannot_be_rendered(self):
        for path, value in [
            (["golden_parity"], False), (["cases", 4, "variants", "tip", "golden"], "changed"),
            (["cases", 1, "name"], "citm_read"), (["cases", 0, "variants", "tip", "speedup_vs_v0"], math.nan),
            (["build", "main", "lib", "cached"], True), (["build", "main", "lib", "git_head"], "different"),
            (["build", "tip", "suite", "tus", "slang", "compile_s"], 0),
        ]:
            with self.subTest(path=path):
                bad = run_receipt()
                elem = bad
                for field in path[:-1]:
                    elem = elem[field]
                elem[path[-1]] = value
                with self.assertRaises(ValueError):
                    summarize(self.meta, [bad, self.runs[1]])

    def test_theme_pairs_preserve_slowdowns_and_labels(self):
        data = summarize(self.meta, self.runs)
        for renderer in (downstream_svg, library_svg):
            light, dark = [ET.fromstring(renderer(data, theme)) for theme in (False, True)]
            self.assertEqual(list(light.itertext()), list(dark.itertext()))
            self.assertIn("+25.0%", list(light.itertext()))
            self.assertIn("2.00×", list(light.itertext()))
            self.assertNotEqual(ET.tostring(light), ET.tostring(dark))

    def test_overviews_match_grid_default_and_matrix_themes(self):
        from bssan import SVG_THEMES, render_template_grid_html
        from bssan.palette import PALETTE_TOKENS

        grid = render_template_grid_html({})
        grid_colors = PALETTE_TOKENS[re.search(r'<html [^>]*data-theme="([^"]+)"', grid).group(1)]
        grid_roles = ("sheet", "ink", "soft", "line", "purple", "green", "red")
        svg_roles = ("panel", "fg", "muted", "line", "purple", "good", "bad")
        default = SVG_THEMES[grid_colors["color-scheme"]]
        for role, token in zip(svg_roles, grid_roles):
            self.assertEqual(default[role], grid_colors[token])
        data = summarize(self.meta, self.runs)
        for renderer in (downstream_svg, library_svg):
            for mode in ("light", "dark"):
                svg = ET.fromstring(renderer(data, mode == "dark"))
                fills = {node.get("fill") for node in svg.iter() if node.get("fill")}
                palette = SVG_THEMES[mode]
                self.assertEqual(svg.find("{*}rect").get("fill"), palette["panel"])
                self.assertEqual(fills, {palette[k] for k in svg_roles})

    def test_overviews_keep_measurements_visible_and_method_in_description(self):
        data = summarize(self.meta, self.runs)
        for renderer, targets, rates in ((downstream_svg, 4, 4), (library_svg, 2, 13)):
            svg = ET.fromstring(renderer(data, False))
            description = svg.findtext("{*}desc")
            for sha in self.meta["refs"].values():
                self.assertIn(sha[:8], description)
            self.assertIn("30 paired rounds", description)
            labels = [node.text for node in svg.findall("{*}text")]
            self.assertNotIn("paired rounds", " ".join(labels))
            self.assertEqual(labels.count("12.00"), targets)
            self.assertEqual(labels.count("15.00 s"), targets)
            self.assertEqual(labels.count("+25.0%"), targets)
            self.assertEqual(sum(text.endswith("×") for text in labels), rates)

    def test_render_from_saved_runs_and_refuse_stale_graph(self):
        from bssan.graph_html import build_graph_payload

        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)

            def save(name, value):
                (out / f"{name}.json").write_text(json.dumps(value))

            refs = self.meta["refs"]
            save("manifest", dict(self.meta, baseline_label="main", native=True))
            save("run-1", self.runs[0])
            save("run-2", self.runs[1])
            for name in ("main", "tip"):
                save("trace-" + name, {"git_sha": refs[name], "ok": True, "trace": {}})
            graph = build_graph_payload({"git_sha": refs["main"]}, {"git_sha": refs["tip"]},
                                        after_label="origin/upstream-queue")
            save("graph", graph)
            render(out)
            site = out / "site"
            self.assertEqual(len(list(site.glob("*.svg"))), 4)
            self.assertIn("bssanGrid", (site / "grid.html").read_text())
            self.assertIn("bssanGraph", (site / "graph.html").read_text())
            self.assertEqual(json.loads((site / "measurements.json").read_text())["runs"], self.runs)
            for name in ("grid.html", "graph.html"):
                self.assertIn(f"without yyjson {refs['tip'][:8]}", (site / name).read_text())
            save("manifest", dict(self.meta, baseline_label="main", native=True,
                                  before_label="origin/main", after_label="#356 without yyjson"))
            render(out)
            for name in ("grid.html", "graph.html"):
                html = (site / name).read_text()
                self.assertIn(f"origin/main {refs['main'][:8]}", html)
                self.assertIn(f"#356 without yyjson {refs['tip'][:8]}", html)
                self.assertNotIn("origin/upstream-queue", html)
            render(out, after_label="candidate")
            for name in ("grid.html", "graph.html"):
                self.assertIn(f"candidate {refs['tip'][:8]}", (site / name).read_text())
            for svg in site.glob("*.svg"):
                self.assertIn("main → candidate", svg.read_text())
            saved = json.loads((site / "measurements.json").read_text())
            self.assertEqual(saved["metadata"], json.loads((out / "manifest.json").read_text()))
            save("graph", dict(graph, after_sha="stale"))
            with self.assertRaisesRegex(ValueError, "graph"):
                render(out)

    def test_require_native_stops_before_benchmark_setup(self):
        from workbench.json_impact import verify_native

        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)

            def git(*args):
                subprocess.run(["git", "-C", repo, "-c", "user.name=Test", "-c", "user.email=test@example.com",
                                *args], check=True, capture_output=True)

            git("init", "-q")
            git("commit", "--allow-empty", "-m", "baseline")
            (repo / "src").mkdir()
            (repo / "src/legacy.cpp").write_text('#include "yyjson.h"')
            git("add", "src")
            git("commit", "-m", "uses yyjson")
            verify_native(repo, "HEAD^")
            with self.assertRaisesRegex(ValueError, "yyjson removal"):
                verify_native(repo, "HEAD")


class TestThreeRevisions(unittest.TestCase):
    def setUp(self):
        self.meta = {"refs": {"main": "main" * 10, "dual": "dual" * 10, "tip": "tip" * 10},
                     "baseline_label": "main", "native": True, "repeats": 3, "rounds": 30}
        self.runs = []
        speeds = {"main": 1, "dual": 2, "tip": 3}
        for i in range(3):
            run = run_receipt()
            run["variants"] = list(speeds)[i:] + list(speeds)[:i]
            for name in speeds:
                run["build"][name] = {
                    "lib": {"git_head": self.meta["refs"][name], "cached": False, "ninja_s": 1},
                    "suite": {"tus": {k: {"compile_s": 1 + i, "obj_bytes": 2**20}
                                      for k in (*ADOPTERS, "official", "other1", "other2", "other3")}},
                }
                for case in run["cases"]:
                    row = {"golden": "test", "ok": True}
                    for j, baseline in enumerate(run["variants"]):
                        row[f"speedup_vs_v{j}"] = speeds[name] / speeds[baseline]
                        row[f"iqr_ratio_v{j}_pct"] = 1.0
                    case["variants"][name] = row
            self.runs.append(run)

    def test_rotate_baseline_and_keep_overviews_two_way(self):
        summary = summarize(self.meta, self.runs)
        self.assertAlmostEqual(summary["speedup"]["slang"], 3)
        self.assertNotIn("dual", downstream_svg(summary, False))
        table = suite_table(self.meta, self.runs)
        self.assertIn("| Two engines | 2.00× | 16.0 s | 8.0 MiB |", table)
        self.assertIn("| Without yyjson | 3.00× | 16.0 s | 8.0 MiB |", table)
        self.runs[1]["cases"][0]["variants"]["dual"]["golden"] = "different"
        with self.assertRaisesRegex(ValueError, "Unverified"):
            summarize(self.meta, self.runs)

    def matrix(self, tus, clang):
        variants = [{"label": label, "spec": self.meta["refs"][key], "rev": self.meta["refs"][key][:8]}
                    for key, label in labels(self.meta).items()]
        compilers = [clang, "g++:-O2"]
        rows = [{"variant": v["label"], "tu": tu, "compiler": cc, "ok": True, "wall_s": 1 + i,
                 "rss_mb": 100 + i, "obj_bytes": 10000 + i}
                for tu in tus for cc in compilers for i, v in enumerate(variants)]
        return {"variants": variants, "compilers": compilers, "tus": tus, "rows": rows, "preflight_failed": False}

    def test_matrix_requires_every_cell_and_the_same_commits(self):
        data = self.matrix(["medium", "wide64", "wide128"], "clang++:-O2")
        with self.assertRaisesRegex(ValueError, "Missing"):
            check_matrix(self.meta, "wide", dict(data, rows=data["rows"][:-1]))
        data["variants"][1]["spec"] = "stale"
        with self.assertRaisesRegex(ValueError, "commits"):
            check_matrix(self.meta, "wide", data)

    def test_offline_matrix_render(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            (out / "site").mkdir()
            data = self.matrix(["medium", "wide64", "wide128"], "clang++:-O2")
            (out / "compile_matrix_wide.json").write_text(json.dumps(data))
            data = self.matrix(["Discord", "Big mixed", "Generic"], "clang++:-O3")
            (out / "compile_matrix_inrepo.json").write_text(json.dumps(data))
            render_matrices(out, self.meta, self.runs)
            files = list((out / "site").glob("*.svg"))
            self.assertEqual(len(files), 4)
            for svg in files:
                text = list(ET.parse(svg).getroot().itertext())
                for label in ("main", "2 engines", "No yyjson", "+100.0%", "+200.0%"):
                    self.assertIn(label, text)
