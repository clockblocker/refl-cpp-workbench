#!/usr/bin/env python3
"""Standalone unit & integration tests for `bssan.graph_html`."""

from __future__ import annotations

import ast
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

_BSSAN_SRC = Path(__file__).resolve().parent.parent / "src"
if str(_BSSAN_SRC) not in sys.path:
    sys.path.insert(0, str(_BSSAN_SRC))

import bssan.graph_html as gh  # noqa: E402


class TestGraphHtmlHygiene(unittest.TestCase):
    def test_schema_version_and_zero_workbench_imports(self) -> None:
        self.assertEqual(gh.SCHEMA_VERSION, 1)
        src_path = Path(gh.__file__).resolve()
        tree = ast.parse(src_path.read_text(encoding="utf-8"))
        forbidden = {"workbench", "wb"}
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top = alias.name.split(".")[0]
                    self.assertNotIn(top, forbidden)
            elif isinstance(node, ast.ImportFrom) and node.module:
                top = node.module.split(".")[0]
                self.assertNotIn(top, forbidden)


class TestClassificationAndParsing(unittest.TestCase):
    def test_node_kind_and_group(self) -> None:
        banned = set(gh.DEFAULT_BANNED_HEADERS)
        self.assertEqual(gh.classify_node_kind("rfl.hpp", banned), "public")
        self.assertEqual(gh.classify_node_kind("rfl/json.hpp", banned), "public")
        self.assertEqual(gh.classify_node_kind("rfl/json/read.hpp", banned), "public")
        self.assertEqual(gh.classify_node_kind("rfl/parsing/Parser.hpp", banned), "internal")
        self.assertEqual(gh.classify_node_kind("rfl/internal/foo/bar.hpp", banned), "internal")
        self.assertEqual(gh.classify_node_kind("<vector>", banned), "stdlib")
        self.assertEqual(gh.classify_node_kind("<iostream>", banned), "banned")
        self.assertEqual(gh.classify_node_kind("<immintrin.h>", banned), "banned")

        self.assertEqual(gh.classify_node_group("rfl.hpp"), "rfl")
        self.assertEqual(gh.classify_node_group("rfl/Error.hpp"), "rfl")
        self.assertEqual(gh.classify_node_group("rfl/json/read.hpp"), "rfl/json")
        self.assertEqual(gh.classify_node_group("rfl/parsing/Parser.hpp"), "rfl/parsing")
        self.assertEqual(gh.classify_node_group("rfl/internal/a/b.hpp"), "rfl/internal")
        self.assertEqual(gh.classify_node_group("<sstream>"), "stdlib")

    def test_parse_clang_h_edges_multihop_and_bits_suppression(self) -> None:
        root = Path("/tmp/fake-repo/include")
        stderr = "\n".join(
            [
                ". /tmp/fake-repo/include/rfl/json.hpp",
                ".. /tmp/fake-repo/include/rfl/json/read.hpp",
                "... /tmp/fake-repo/include/rfl/internal/Error.hpp",
                ".... /usr/include/c++/13/string",
                "..... /usr/include/c++/13/bits/stl_algobase.h",
                ".... /usr/include/c++/13/sstream",
                "..... /usr/include/c++/13/bits/ios_base.h",
                "...... /usr/include/c++/13/ostream",
                "..... /usr/include/c++/13/istream",
            ]
        )
        edges, projs, syss = gh.parse_clang_h_edges(
            stderr,
            display_roots=[root],
            user_root_strs=[str(root)],
            banned_set=set(gh.DEFAULT_BANNED_HEADERS),
        )
        self.assertIn(("rfl/json.hpp", "rfl/json/read.hpp"), edges)
        self.assertIn(("rfl/json/read.hpp", "rfl/internal/Error.hpp"), edges)
        self.assertIn(("rfl/internal/Error.hpp", "<string>"), edges)
        self.assertIn(("rfl/internal/Error.hpp", "<sstream>"), edges)
        # Banned sinks pulled transitively through bits/* link cleanly to <sstream>
        self.assertIn(("<sstream>", "<ostream>"), edges)
        self.assertIn(("<sstream>", "<istream>"), edges)
        # No bits/*.h noise nodes leaked!
        for n in syss:
            self.assertNotIn("stl_algobase", n)
            self.assertNotIn("ios_base", n)
        self.assertEqual(projs, {"rfl/json.hpp", "rfl/json/read.hpp", "rfl/internal/Error.hpp"})


class TestPass1IngestionAndDiff(unittest.TestCase):
    def _sample_before_after(self) -> tuple[dict, dict]:
        before_report = {
            "label": "before-ref",
            "pass1": {
                "banned_list": ["iostream", "sstream", "regex"],
                "results": [
                    {
                        "header": "rfl.hpp",
                        "ok": True,
                        "pp_loc": 50000,
                        "raw_loc": 80,
                        "direct_project_includes": ["rfl/Result.hpp", "rfl/json.hpp"],
                        "direct_system_includes": ["<string>"],
                        "banned": {"sstream": ["rfl.hpp", "rfl/Result.hpp", "rfl/internal/Error.hpp", "<sstream>"]},
                    },
                    {
                        "header": "rfl/json.hpp",
                        "ok": True,
                        "pp_loc": 42000,
                        "raw_loc": 40,
                        "direct_project_includes": ["rfl/Result.hpp", "rfl/parsing/Parser.hpp"],
                        "direct_system_includes": ["<vector>"],
                        "banned": {"iostream": ["rfl/json.hpp", "rfl/parsing/Parser.hpp", "<iostream>"]},
                    },
                    {
                        "header": "rfl/Result.hpp",
                        "ok": True,
                        "pp_loc": 35000,
                        "raw_loc": 120,
                        "direct_project_includes": ["rfl/internal/Error.hpp"],
                        "direct_system_includes": [],
                        "banned": {},
                    },
                    {
                        "header": "rfl/internal/Error.hpp",
                        "ok": True,
                        "pp_loc": 31000,
                        "raw_loc": 60,
                        "direct_project_includes": [],
                        "direct_system_includes": ["<sstream>"],
                        "banned": {"sstream": ["rfl/internal/Error.hpp", "<sstream>"]},
                    },
                    {
                        "header": "rfl/parsing/Parser.hpp",
                        "ok": True,
                        "pp_loc": 40000,
                        "raw_loc": 200,
                        "direct_project_includes": [],
                        "direct_system_includes": ["<iostream>"],
                        "banned": {"iostream": ["rfl/parsing/Parser.hpp", "<iostream>"]},
                    },
                ],
            },
        }
        after_report = {
            "label": "after-ref",
            "pass1": {
                "banned_list": ["iostream", "sstream", "regex"],
                "results": [
                    {
                        "header": "rfl.hpp",
                        "ok": True,
                        "pp_loc": 24000,
                        "raw_loc": 80,
                        "direct_project_includes": ["rfl/Result.hpp", "rfl/json.hpp"],
                        "direct_system_includes": ["<string>"],
                        "banned": {},
                    },
                    {
                        "header": "rfl/json.hpp",
                        "ok": True,
                        "pp_loc": 38000,
                        "raw_loc": 40,
                        "direct_project_includes": ["rfl/Result.hpp", "rfl/parsing/Parser.hpp"],
                        "direct_system_includes": ["<vector>"],
                        "banned": {"iostream": ["rfl/json.hpp", "rfl/parsing/Parser.hpp", "<iostream>"]},
                    },
                    {
                        "header": "rfl/Result.hpp",
                        "ok": True,
                        "pp_loc": 9000,
                        "raw_loc": 120,
                        "direct_project_includes": ["rfl/internal/Error.hpp"],
                        "direct_system_includes": [],
                        "banned": {},
                    },
                    {
                        "header": "rfl/internal/Error.hpp",
                        "ok": True,
                        "pp_loc": 4500,
                        "raw_loc": 55,
                        "direct_project_includes": [],
                        "direct_system_includes": ["<string>"],
                        "banned": {},
                    },
                    {
                        "header": "rfl/parsing/Parser.hpp",
                        "ok": True,
                        "pp_loc": 39000,
                        "raw_loc": 200,
                        "direct_project_includes": [],
                        "direct_system_includes": ["<iostream>"],
                        "banned": {"iostream": ["rfl/parsing/Parser.hpp", "<iostream>"]},
                    },
                    {
                        "header": "rfl/internal/NewRegex.hpp",
                        "ok": True,
                        "pp_loc": 29000,
                        "raw_loc": 30,
                        "direct_project_includes": [],
                        "direct_system_includes": ["<regex>"],
                        "banned": {"regex": ["rfl/internal/NewRegex.hpp", "<regex>"]},
                    },
                ],
            },
        }
        return (
            gh.graph_from_pass1_report(before_report),
            gh.graph_from_pass1_report(after_report),
        )

    def test_diff_statuses_blast_and_cut_edges(self) -> None:
        bg, ag = self._sample_before_after()
        # Check single-graph metrics first
        self.assertEqual(bg["nodes"]["rfl.hpp"]["depth"], 0)
        self.assertEqual(bg["nodes"]["rfl/Result.hpp"]["depth"], 1)
        self.assertEqual(bg["nodes"]["rfl/internal/Error.hpp"]["depth"], 2)
        self.assertEqual(bg["nodes"]["<sstream>"]["blast_radius"], 4)
        self.assertEqual(bg["nodes"]["rfl/internal/Error.hpp"]["blast_radius"], 3)

        payload = gh.build_graph_payload(bg, ag, before_label="main", after_label="queue")
        self.assertEqual(payload["schema_version"], 1)
        self.assertEqual(payload["mode"], "diff")

        nodes = {n["id"]: n for n in payload["nodes"]}
        edges = {(e["src"], e["dst"]): e for e in payload["edges"]}

        # Error.hpp and Result.hpp cured!
        self.assertEqual(nodes["rfl/internal/Error.hpp"]["status"], "eliminated")
        self.assertEqual(nodes["rfl/internal/Error.hpp"]["before_pp"], 31000)
        self.assertEqual(nodes["rfl/internal/Error.hpp"]["after_pp"], 4500)
        self.assertEqual(nodes["rfl/Result.hpp"]["status"], "eliminated")
        self.assertEqual(nodes["<sstream>"]["status"], "eliminated")
        self.assertEqual(nodes["<sstream>"]["before_blast"], 4)
        self.assertEqual(nodes["<sstream>"]["after_blast"], 0)

        # Severed cut edge tagged cleanly
        cut_edge = edges[("rfl/internal/Error.hpp", "<sstream>")]
        self.assertEqual(cut_edge["status"], "eliminated")
        self.assertTrue(cut_edge["cut"])
        self.assertEqual(cut_edge["presence"], 1)

        # Parser.hpp still poisoned
        self.assertEqual(nodes["rfl/parsing/Parser.hpp"]["status"], "remaining")
        self.assertEqual(nodes["<iostream>"]["status"], "remaining")

        # NewRegex.hpp newly added poison
        self.assertEqual(nodes["rfl/internal/NewRegex.hpp"]["status"], "added")
        self.assertEqual(nodes["<regex>"]["status"], "added")

        # Clean stdlib header stays clean
        self.assertEqual(nodes["<string>"]["status"], "clean")

        # Partial win: rfl/json.hpp shed <sstream> while remaining poisoned by <iostream>
        self.assertEqual(nodes["rfl/json.hpp"]["status"], "remaining")
        self.assertIn("<sstream>", nodes["rfl/json.hpp"]["before_sinks"])
        self.assertNotIn("<sstream>", nodes["rfl/json.hpp"]["after_sinks"])
        self.assertIn("<iostream>", nodes["rfl/json.hpp"]["after_sinks"])
        # shed_sink_headers counts all headers that shed >=1 sink (Error, Result, json, rfl = 4)
        self.assertEqual(payload["summary"]["shed_sink_headers"], 4)
        self.assertEqual(payload["summary"]["eliminated_headers"], 2)  # Error, Result (rfl.hpp still includes json.hpp -> iostream)

    def _check_model(self, payload: dict, checks: str) -> None:
        script = gh._GRAPH_MODEL_JS + r"""
const assert = require('node:assert/strict');
const model = graphModel(JSON.parse(require('node:fs').readFileSync(0, 'utf8')));
const get = id => model.nodes.find(n => n.id === id);
const ids = nodes => [...nodes].map(n => n.id);
"""
        result = subprocess.run(
            ["node", "-e", script + checks],
            input=json.dumps(gh.encode_compact_wire_payload(payload)),
            text=True, capture_output=True, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    @unittest.skipUnless(shutil.which("node"), "node not installed")
    def test_exclusive_bridge_reach_and_cut_rankings(self) -> None:
        # A is shared. B and C form a cycle and both depend on B's include.
        # Only D itself needs its direct edge. E and F lose the sink if F → A goes.
        before = gh.graph_from_pass1_report({"results": [
            {"header": "A", "direct_project_includes": ["B", "D"]},
            {"header": "B", "direct_project_includes": ["C"], "direct_system_includes": ["sstream"]},
            {"header": "C", "direct_project_includes": ["B"]},
            {"header": "D", "direct_system_includes": ["sstream"]},
            {"header": "E", "direct_project_includes": ["F"]},
            {"header": "F", "direct_project_includes": ["A"]},
        ]})
        after = gh.graph_from_pass1_report({"results": [{"header": h} for h in "ABCDEF"]})
        self._check_model(gh.build_graph_payload(before, after), r"""
const [b,d] = model.leads(get('<sstream>'),3);
assert.deepEqual(ids([b.from,d.from]), ['B','D']);
assert.deepEqual(model.impact.get(b).reach.slice(1,3), [5,0]);
assert.deepEqual(model.impact.get(d).reach.slice(1,3), [4,0]);
assert.equal(model.impact.get(b).exclusive[1], 2);
assert.equal(model.impact.get(d).exclusive[1], 1);
const cuts = model.view(3, 'cuts').changes;
const impact = (id, dst) => cuts.find(c => c.id === id && c.include === dst).exclusive;
assert.equal(impact('B','<sstream>'), 2);
assert.equal(impact('A','B'), 0);
assert.equal(impact('F','A'), 2);
assert.equal(model.view(3,'wins').changes.length, 6);
""")

    @unittest.skipUnless(shutil.which("node"), "node not installed")
    def test_sink_paths_never_stitch_snapshots_together(self) -> None:
        # A -> B exists only before, B -> <sstream> only after. The
        # union also contains a cycle and a real, eliminated iostream path.
        def snapshot(after: bool) -> dict:
            return gh.graph_from_pass1_report({
                "results": [
                    {"header": "A.hpp", "direct_project_includes": [] if after else ["B.hpp"]},
                    {"header": "B.hpp", "direct_project_includes": ["C.hpp"],
                     "direct_system_includes": ["sstream"] if after else ["iostream"]},
                    {"header": "C.hpp", "direct_project_includes": ["B.hpp"]},
                ]
            })

        payload = gh.build_graph_payload(snapshot(False), snapshot(True))
        self._check_model(payload, r"""
assert.equal(model.start.id, '<iostream>');
const diff = model.view(3, 'sink', get('<sstream>'));
assert.deepEqual(ids(diff.visible), ['<sstream>', 'B.hpp', 'C.hpp']);
assert.equal(diff.links.length, 3);
assert.deepEqual(ids(diff.bridges), ['B.hpp']);
assert.deepEqual(model.chain(diff, get('A.hpp'), 2), []);
assert.deepEqual(model.chain(diff, get('C.hpp'), 1), []);
assert.deepEqual(ids(model.chain(diff, get('C.hpp'), 2)), ['C.hpp', 'B.hpp', '<sstream>']);
assert.equal(model.view(2, 'sink', model.start).visible.size, 0);
assert.equal(model.view(1, 'sink', model.start).visible.size, 4);
assert.equal(model.view(3, 'all').links.length, model.edges.length);
assert.deepEqual(ids(model.examples(model.view(3, 'sink', model.start), 3)[0]),
                 ['A.hpp', 'B.hpp', '<iostream>']);
""")

    @unittest.skipUnless(
        shutil.which("node") and os.environ.get("BSSAN_CHROME"),
        "set BSSAN_CHROME and install Node to run the browser capture test",
    )
    def test_graph_agent_webp_loop(self) -> None:
        payload = gh.build_graph_payload(*self._sample_before_after())
        runner = _BSSAN_SRC.parent / "tools" / "graph-agent.mjs"
        actions = [
            {"sink": "<sstream>", "select": "rfl/internal/Error.hpp", "export": True},
            {"mode": "after", "select": "missing.hpp"},
            {"search": "Error.hpp", "capture": False, "export": True},
            {"mode": "after"},
            {"mode": "diff", "scope": "all", "zoom": 2, "pan": [10, 5]},
            {"fit": True},
            {"select": "rfl.hpp", "zoom": 0.5, "theme": "mocha", "export": True},
            {"fit": True, "pan": [100, 100]},
            {"select": "rfl/internal/Error.hpp", "fit": True, "pan": [100, 100]},
            {"restore": {"version": 1, "view": "graph"}, "capture": False},
            {"capture": False},
        ]
        with tempfile.TemporaryDirectory() as tmp:
            report = Path(tmp) / "graph.html"
            report.write_text(gh.render_header_graph_html(payload), encoding="utf-8")
            run = subprocess.run(
                ["node", str(runner), str(report), tmp],
                input="".join(json.dumps(a) + "\n" for a in actions),
                text=True, capture_output=True, timeout=30, check=False,
            )
            self.assertEqual(run.returncode, 0, run.stderr)
            rows = [json.loads(line) for line in run.stdout.splitlines()]
            self.assertEqual(len(rows), len(actions))
            view = json.loads(Path(rows[0]["json"]).read_text(encoding="utf-8"))
            self.assertEqual(view["state"], rows[0]["state"])
            self.assertEqual(len(view["nodes"]), view["state"]["nodes"])
            self.assertEqual(len(view["edges"]), view["state"]["edges"])
            self.assertIn(
                {"src": "rfl/internal/Error.hpp", "dst": "<sstream>", "presence": "before"},
                view["edges"],
            )
            self.assertNotIn("json", rows[1])
            self.assertEqual(json.loads(Path(rows[2]["json"]).read_text())["state"], rows[2]["state"])
            self.assertEqual(rows[0]["state"]["paths"][0]["ids"][-2:], ["rfl/internal/Error.hpp", "<sstream>"])
            self.assertIn("Unknown header", rows[1]["error"])
            self.assertEqual(rows[2]["state"]["mode"], "diff")
            self.assertEqual(rows[2]["state"]["matches"], ["rfl/internal/Error.hpp"])
            self.assertEqual(rows[3]["state"]["nodes"], 0)
            self.assertEqual(rows[4]["state"]["edges"], len(payload["edges"]))
            self.assertEqual(rows[4]["state"]["camera"]["k"], 2)
            self.assertEqual(rows[5]["state"]["camera"], {"x": 0, "y": 0, "k": 1})
            self.assertEqual(rows[6]["state"]["camera"]["k"], 0.5)
            self.assertEqual(rows[7]["state"]["camera"], {"x": 100, "y": 100, "k": 1})
            self.assertEqual(rows[8]["state"]["camera"], rows[7]["state"]["camera"])
            self.assertIn("error", rows[9])
            self.assertEqual(rows[8]["state"], rows[10]["state"])
            replay = subprocess.run(
                ["node", str(runner), str(report), tmp, "--restore", rows[6]["json"]],
                input="", text=True, capture_output=True, timeout=30, check=False,
            )
            self.assertEqual(replay.returncode, 0, replay.stderr)
            restored = json.loads(replay.stdout)
            self.assertEqual(restored["state"], rows[6]["state"])
            self.assertEqual(Path(restored["webp"]).read_bytes(), Path(rows[6]["webp"]).read_bytes())
            for i, row in enumerate(rows):
                if i in (1, 2, 9, 10):
                    self.assertNotIn("webp", row)
                else:
                    frame = Path(row["webp"]).read_bytes()
                    self.assertEqual(frame[:4], b"RIFF")
                    self.assertEqual(frame[8:12], b"WEBP")

    def test_single_snapshot_and_html_rendering(self) -> None:
        bg, ag = self._sample_before_after()
        payload = gh.build_graph_payload(bg, ag)
        title = "Test </script> <!-- Escape"
        html_doc = gh.render_header_graph_html(payload, title=title)

        # Zero external script/css URLs
        self.assertNotRegex(html_doc, r'<script[^>]+src=')
        self.assertNotRegex(html_doc, r'<link[^>]+href=["\']https?:')
        # Safe escaping of </script>
        self.assertIn("<\\/script>", html_doc)
        # T3 html_render hygiene: no height: 100vh in CSS
        style_m = re.search(r"<style>(.*?)</style>", html_doc, re.S)
        self.assertIsNotNone(style_m)
        assert style_m is not None
        self.assertIn("margin: 0;", style_m.group(1))
        self.assertNotIn("100vh", style_m.group(1))

        # Check compact wire payload structure
        data_m = re.search(
            r'<script id="bssan-graph-data" type="application/json">(.*?)</script>',
            html_doc,
            re.S,
        )
        self.assertIsNotNone(data_m)
        assert data_m is not None
        wire = json.loads(data_m.group(1).replace("<\\/", "</"))
        self.assertEqual(wire["v"], 1)
        self.assertEqual(wire["t"], title)
        self.assertTrue(all(isinstance(e[0], int) and isinstance(e[1], int) for e in wire["e"]))

        # Verify zero JS syntax errors via `node --check` when available
        node = shutil.which("node")
        if node:
            js_blocks = re.findall(r"<script>(.*?)</script>", html_doc, re.S)
            self.assertEqual(len(js_blocks), 1)
            with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as tf:
                tf.write(js_blocks[0])
                tf_path = Path(tf.name)
            try:
                proc = subprocess.run(
                    [node, "--check", str(tf_path)],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    check=False,
                )
                self.assertEqual(proc.returncode, 0, msg=f"JS syntax error: {proc.stderr}")
            finally:
                tf_path.unlink(missing_ok=True)

        # Single-snapshot mode also renders cleanly
        single_payload = gh.build_graph_payload(bg, None)
        self.assertEqual(single_payload["mode"], "single")
        single_html = gh.render_header_graph_html(single_payload)
        self.assertIn('"m":"single"', single_html)


@unittest.skipUnless(shutil.which("clang++"), "clang++ not installed")
class TestClangRealExtraction(unittest.TestCase):
    def test_extract_include_graph_and_git_ref_end_to_end(self) -> None:
        with tempfile.TemporaryDirectory(prefix="bssan-graph-test-") as tmp:
            repo = Path(tmp) / "repo"
            inc = repo / "include" / "demo"
            (inc / "internal").mkdir(parents=True)

            # Commit 1 (Before): demo.hpp -> demo/api.hpp -> demo/internal/fmt.hpp -> <sstream>
            (repo / "include" / "demo.hpp").write_text(
                '#pragma once\n#include "demo/api.hpp"\n', encoding="utf-8"
            )
            (inc / "api.hpp").write_text(
                '#pragma once\n#include "demo/internal/fmt.hpp"\n#include <string>\n',
                encoding="utf-8",
            )
            (inc / "internal" / "fmt.hpp").write_text(
                "#pragma once\n#include <sstream>\ninline int f() { return 1; }\n",
                encoding="utf-8",
            )

            subprocess.run(["git", "init", "-q", str(repo)], check=True)
            subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@example.com"], check=True)
            subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test"], check=True)
            subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
            subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "before"], check=True)
            subprocess.run(["git", "-C", str(repo), "tag", "v-before"], check=True)

            # Commit 2 (After): remove <sstream> from internal/fmt.hpp
            (inc / "internal" / "fmt.hpp").write_text(
                "#pragma once\n#include <string_view>\ninline int f() { return 1; }\n",
                encoding="utf-8",
            )
            subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
            subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "after"], check=True)
            subprocess.run(["git", "-C", str(repo), "tag", "v-after"], check=True)

            bg = gh.extract_include_graph_from_git_ref(repo, "v-before", jobs=2)
            ag = gh.extract_include_graph_from_git_ref(repo, "v-after", jobs=2)

            self.assertEqual(bg["stats"]["preprocess_failures"], 0)
            self.assertEqual(ag["stats"]["preprocess_failures"], 0)
            self.assertIn(("demo.hpp", "demo/api.hpp"), bg["edges"])
            self.assertIn(("demo/api.hpp", "demo/internal/fmt.hpp"), bg["edges"])
            self.assertIn(("demo/internal/fmt.hpp", "<sstream>"), bg["edges"])
            self.assertNotIn(("demo/internal/fmt.hpp", "<sstream>"), ag["edges"])

            payload = gh.build_graph_payload(bg, ag, before_label="v-before", after_label="v-after")
            nodes = {n["id"]: n for n in payload["nodes"]}
            self.assertEqual(nodes["demo.hpp"]["status"], "eliminated")
            self.assertEqual(nodes["demo/api.hpp"]["status"], "eliminated")
            self.assertEqual(nodes["demo/internal/fmt.hpp"]["status"], "eliminated")
            self.assertEqual(nodes["<sstream>"]["status"], "eliminated")
            self.assertGreater(nodes["demo/internal/fmt.hpp"]["before_pp"], nodes["demo/internal/fmt.hpp"]["after_pp"])

            # Also verify CLI entrypoint end-to-end
            out_html = Path(tmp) / "out.html"
            out_json = Path(tmp) / "out.json"
            rc = gh.main(
                [
                    "--repo",
                    str(repo),
                    "--before-ref",
                    "v-before",
                    "--after-ref",
                    "v-after",
                    "--jobs",
                    "2",
                    "--json-out",
                    str(out_json),
                    "-o",
                    str(out_html),
                ]
            )
            self.assertEqual(rc, 0)
            self.assertTrue(out_html.is_file())
            self.assertTrue(out_json.is_file())
            loaded = json.loads(out_json.read_text(encoding="utf-8"))
            self.assertEqual(loaded["schema_version"], 1)
            self.assertGreaterEqual(loaded["summary"]["eliminated_sinks"], 1)
            elim_sink_ids = {
                n["id"]
                for n in loaded["nodes"]
                if n["kind"] == "banned" and n["status"] == "eliminated"
            }
            self.assertIn("<sstream>", elim_sink_ids)

    def test_template_grid_html_and_cli_wiring(self) -> None:
        from bssan import grid_html as gr
        from bssan.cli import BSSAN_SUBCOMMANDS

        self.assertIn("graph", BSSAN_SUBCOMMANDS)
        before_res = {
            "tu": "demo.cpp",
            "variant_label": "origin/main",
            "time_trace": {
                "totals_ms": {"ExecuteCompiler": 2000.0},
                "top_families_by_self_time": [
                    {"kind": "InstantiateFunction", "family": "rfl::internal::big<...>", "count": 100, "self_ms": 500.0},
                    {"kind": "InstantiateClass", "family": "rfl::parsing::stay<...>", "count": 50, "self_ms": 200.0},
                ],
                "top_families_by_inclusive_time": [
                    {"kind": "InstantiateFunction", "family": "rfl::internal::big<...>", "outer_count": 10, "total_count": 100, "inclusive_ms": 900.0},
                    {"kind": "InstantiateClass", "family": "rfl::parsing::stay<...>", "outer_count": 5, "total_count": 50, "inclusive_ms": 300.0},
                ],
            },
        }
        after_res = {
            "tu": "demo.cpp",
            "variant_label": "origin/upstream-queue",
            "time_trace": {
                "totals_ms": {"ExecuteCompiler": 1100.0},
                "top_families_by_self_time": [
                    {"kind": "InstantiateClass", "family": "rfl::parsing::stay<...>", "count": 60, "self_ms": 260.0},
                ],
                "top_families_by_inclusive_time": [
                    {"kind": "InstantiateClass", "family": "rfl::parsing::stay<...>", "outer_count": 6, "total_count": 60, "inclusive_ms": 390.0},
                ],
            },
        }
        html_doc = gr.render_template_grid_html(after_res, before_res)
        self.assertIn('let metric = "nonrec";', html_doc)
        self.assertIn("function grayOverPaper(alpha)", html_doc)
        self.assertIn("rfl::internal::big", html_doc)
        if shutil.which("node"):
            m = re.search(r"<script>(.*)</script>", html_doc, re.S)
            self.assertIsNotNone(m)
            assert m is not None
            with tempfile.TemporaryDirectory() as td:
                js_p = Path(td) / "grid.js"
                js_p.write_text(m.group(1), encoding="utf-8")
                chk = subprocess.run(["node", "--check", str(js_p)], capture_output=True, text=True)
                self.assertEqual(chk.returncode, 0, chk.stderr)


if __name__ == "__main__":
    unittest.main()
