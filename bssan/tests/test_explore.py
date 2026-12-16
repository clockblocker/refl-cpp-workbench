"""Integration with the packaged report runner and the shared v1 view API."""

from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))

from bssan.graph_html import build_graph_payload, graph_from_pass1_report, render_header_graph_html
from bssan.grid_html import build_template_grid_payload, render_template_grid_html


class TestExplore(unittest.TestCase):
    def explore(self, report, actions, *flags):
        run = subprocess.run(
            [sys.executable, "-m", "bssan.cli", "explore", report, report.parent, *flags],
            env={**os.environ, "PYTHONPATH": str(SRC)},
            input="".join(json.dumps(a) + "\n" for a in actions),
            text=True, capture_output=True, timeout=30,
        )
        self.assertEqual(run.returncode, 0, run.stderr)
        return [json.loads(line) for line in run.stdout.splitlines()]

    def test_grid_defaults_and_escaping(self) -> None:
        doc = render_template_grid_html({}, tu_label='a"><x>', after_label="<src>")
        self.assertIn('data-theme="tokyo-night"', doc)
        self.assertIn("a&quot;&gt;&lt;x&gt;", doc)
        self.assertIn("&lt;src&gt;", doc)
        self.assertEqual(doc.count("<canvas "), 1)
        self.assertNotIn("script src=", doc)
        self.assertTrue((SRC / "bssan" / "explore.mjs").is_file())

    def test_colorblind_options_in_both_reports(self) -> None:
        graph = build_graph_payload(graph_from_pass1_report({"results": [{"header": "demo.hpp"}]}))
        for doc in (render_template_grid_html({}), render_header_graph_html(graph)):
            self.assertIn('<optgroup label="Colorblind friendly">', doc)
            for theme in ("tokyo-night-cvd", "latte-cvd", "high-contrast"):
                self.assertIn(f'[data-theme="{theme}"]', doc)
                self.assertRegex(doc, f'<option value="{theme}"[^>]*>◐ ')

    def test_comparison_keeps_both_tails_and_measured_zero(self) -> None:
        def trace(*items):
            return {"trace": {"top_families_by_inclusive_time": [
                {"family": "truncated...", "full_family": name, "kind": kind,
                 "inclusive_ms": ms, "total_count": 1}
                for name, kind, ms in items
            ]}}

        before = trace(("first", "class", 10), ("same", "class", 4), ("same", "function", 2))
        after = trace(("new", "function", 20), ("same", "class", 0), ("same", "function", 8))
        result = build_template_grid_payload(after, before)
        self.assertEqual(result["schema_version"], 2)
        self.assertEqual([row[1:] for row in result["nonrec"]["rows"]], [
            ["new", None, None, 20, 1],
            ["first", 10, 1, None, None],
            ["function same", 2, 1, 8, 1],
            ["class same", 4, 1, 0, 1],
        ])

    @unittest.skipUnless(
        shutil.which("node") and os.environ.get("BSSAN_CHROME"),
        "set BSSAN_CHROME and install Node to run the browser capture test",
    )
    def test_split_grid_keeps_scale_selection_and_replay(self) -> None:
        def trace(**times):
            return {"trace": {"top_families_by_self_time": [
                {"family": name, "self_ms": ms} for name, ms in times.items()
            ]}}

        html = render_template_grid_html(trace(up=16, gone=0), trace(up=1, old=4))
        probe = """<script>
        const api = window.bssanView, writes = [];
        Object.defineProperty(navigator, 'clipboard', {value: {writeText: s => writes.push(s)}});
        window.bssanView = {...api, async step(action) {
          await api.step(action);
          const controls = document.getElementById('layout');
          const [left, right] = document.querySelectorAll('.matrix canvas');
          if (controls.hidden) return {narrow: !right.clientWidth, ...api.observe()};
          const initial = api.observe().layout;
          controls.querySelector('[data-val=split]').click();
          const box = right.getBoundingClientRect();
          const pixel = (c, x) => [...c.getContext('2d').getImageData(
            c.width * x / 8, c.height / 16, 1, 1).data];
          const empty = pixel(left, 5.5);
          const sizes = [left.clientWidth, right.clientWidth, document.getElementById('totals').clientWidth];
          const samples = [pixel(left, .2), pixel(right, .2), pixel(left, 1.5), pixel(right, 1.5)];
          const cell = {bubbles: true, clientX: box.left + box.width/16, clientY: box.top + box.height/16};
          right.dispatchEvent(new PointerEvent('pointermove', cell));
          const cursors = document.querySelectorAll('.pane i:not([hidden])').length;
          right.dispatchEvent(new MouseEvent('click', cell));
          const linked = document.querySelectorAll('#bars .slice').length;
          document.body.dispatchEvent(new KeyboardEvent('keydown', {key:'c', metaKey:true, bubbles:true}));
          const saved = api.observe();
          controls.querySelector('[data-val=combined]').click();
          const combined = api.observe();
          const restored = await api.step({restore: saved});
          return {initial, sizes, empty, samples, cursors, linked, writes, saved, combined, restored};
        }};
        </script>"""
        with tempfile.TemporaryDirectory() as tmp:
            report = Path(tmp) / "grid.html"
            report.write_text(html.replace("</body>", probe + "</body>"), encoding="utf-8")
            result, = self.explore(report, [{"size": 8, "capture": False}], "--viewport", "1280x900")
            state = result["state"]
            self.assertEqual(state["initial"], "combined")
            left, right, bar = state["sizes"]
            self.assertEqual(left, right)
            self.assertAlmostEqual(left / 4, bar, delta=1)
            small, large, old, absent = state["samples"]
            self.assertEqual(small, state["empty"])
            self.assertNotEqual(large, state["empty"])
            self.assertNotEqual(old, state["empty"])
            self.assertEqual(absent, state["empty"])
            self.assertEqual(state["cursors"], 2)
            self.assertGreaterEqual(state["linked"], 2)
            self.assertEqual(state["combined"]["selected"], "up")
            self.assertEqual(state["combined"]["layout"], "combined")
            self.assertEqual(state["saved"]["layout"], "split")
            self.assertEqual(state["restored"], state["saved"])
            command, = state["writes"]
            replay = json.loads(shlex.split(command)[4])
            self.assertEqual(replay["layout"], "split")
            narrow, = self.explore(report, [{"restore": replay, "capture": False}], "--viewport", "728x762")
            self.assertTrue(narrow["state"]["narrow"])
            self.assertEqual(narrow["state"]["layout"], "combined")
            self.assertEqual(narrow["state"]["selected"], "up")

    @unittest.skipUnless(
        shutil.which("node") and os.environ.get("BSSAN_CHROME"),
        "set BSSAN_CHROME and install Node to run the browser capture test",
    )
    def test_one_sided_tints_follow_square_scale_and_fill_to_the_grid_rule(self) -> None:
        def trace(prefix):
            return {"trace": {"top_families_by_self_time": [
                {"family": prefix + str(ms), "self_ms": ms} for ms in (100, 25, 0)
            ]}}

        # Sample the corners away from the cost squares. Each pair is After-only, Before-only.
        html = render_template_grid_html(trace("A"), trace("B"))
        probe = """<script>
        const api = window.bssanView;
        window.bssanView = {...api, async step(action) {
          await api.step(action);
          const c = document.getElementById('grid'), ctx = c.getContext('2d');
          const pitch = c.width / 8;
          const pixel = (x,y) => [...ctx.getImageData(x,y,1,1).data];
          return Array.from({length: 7}, (_, i) => [
            pixel(i*pitch+2, 1), pixel((i+1)*pitch-1, pitch-1)
          ]);
        }};
        </script>"""
        with tempfile.TemporaryDirectory() as tmp:
            report = Path(tmp) / "grid.html"
            report.write_text(html.replace("</body>", probe + "</body>"), encoding="utf-8")
            actions = []
            for theme in ("tokyo-night", "tokyo-night-cvd", "latte-cvd", "high-contrast"):
                actions.extend([
                    {"size": 8, "theme": theme, "scale": "area", "segment": None, "capture": False},
                    {"scale": "linear", "capture": False},
                    {"segment": "before-only", "capture": False},
                ])
            results = [r["state"] for r in self.explore(report, actions)]
            for i in range(0, len(actions), 3):
                area, linear, pinned = results[i:i + 3]
                for first, last in area + linear + pinned:
                    self.assertEqual(first, last)
                background = area[6][0]

                def tint(corners):
                    return sum(abs(x - y) for x, y in zip(corners[0], background))

                for side in (0, 1):
                    self.assertGreater(tint(area[side]), tint(area[side + 2]))
                    self.assertGreater(tint(area[side + 2]), tint(linear[side + 2]))
                    self.assertGreater(tint(linear[side + 2]), tint(linear[side + 4]))
                    self.assertGreater(tint(linear[side + 4]), 0)

    @unittest.skipUnless(
        shutil.which("node") and os.environ.get("BSSAN_CHROME"),
        "set BSSAN_CHROME and install Node to run the browser capture test",
    )
    def test_symbol_selection_switches_units_and_restores(self) -> None:
        def result(ms, size):
            return {
                "trace": {"top_opt_function_families": [
                    {"family": "work", "total_ms": ms, "count": 2},
                ]},
                "object": {"obj_bytes": 2048, "top_code_symbol_families": [
                    {"family": "work", "total_code_bytes": size, "count": 1},
                    {"family": "other", "total_code_bytes": 10, "count": 1},
                ]},
            }

        with tempfile.TemporaryDirectory() as tmp:
            grid = Path(tmp) / "grid.html"
            grid.write_text(render_template_grid_html(result(4, 600), result(6, 100)), encoding="utf-8")
            optimizer, elf, section = self.explore(grid, [
                {"mode": "optimizer", "select": "work", "capture": False},
                {"mode": "elf", "export": True},
                {"segment": "increase", "capture": False, "export": True},
            ])
            self.assertEqual(optimizer["state"]["selection"]["delta_ms"], -2)
            self.assertEqual(elf["state"]["selection"], {
                "count": 1, "before_bytes": 100, "after_bytes": 600, "delta_bytes": 500,
            })
            self.assertEqual(elf["state"]["totals"]["after"]["total_bytes"], 610)
            self.assertEqual(elf["state"]["template"]["after"], {"bytes": 600, "count": 1})
            saved = json.loads(Path(section["json"]).read_text(encoding="utf-8"))
            self.assertEqual(saved["templates"][0]["contribution_bytes"], 500)
            self.assertNotIn("_ms", json.dumps(saved))
            replay, = self.explore(grid, [], "--restore", elf["json"])
            self.assertEqual(replay["state"], elf["state"])

    @unittest.skipUnless(
        shutil.which("node") and os.environ.get("BSSAN_CHROME"),
        "set BSSAN_CHROME and install Node to run the browser capture test",
    )
    def test_grid_totals_follow_visible_families_in_either_direction(self) -> None:
        def trace(items):
            return {"trace": {
                "top_families_by_self_time": [
                    {"family": name, "self_ms": ms} for name, ms in items
                ],
                "top_families_by_inclusive_time": [
                    {"family": name, "inclusive_ms": 2 * ms} for name, ms in items
                ],
            }}

        stable = [(f"unchanged{i}", 1) for i in range(61)]
        before = trace(stable + [("down", 10), ("up", 2), ("gone", 3)])
        after = trace(stable + [("down", 5), ("up", 8), ("new", 20)])
        with tempfile.TemporaryDirectory() as tmp:
            report = Path(tmp) / "grid.html"
            for left, right, sign in [(before, after, 1), (after, before, -1)]:
                report.write_text(render_template_grid_html(right, left), encoding="utf-8")
                small, full, inclusive, sorted_view = self.explore(report, [
                    {"mode": "self", "size": 8, "capture": False},
                    {"size": "all", "scale": "linear", "capture": False},
                    {"mode": "inclusive", "capture": False},
                    {"rank": "change", "size": 8, "export": True, "capture": False},
                ])
                side = "before" if sign == 1 else "after"
                self.assertEqual(small["state"]["totals"][side]["total_ms"], 75)
                self.assertEqual(full["state"]["totals"][side], {
                    "total_ms": 76, "shared_ms": 68, "changed_ms": 5, "only_ms": 3,
                })
                self.assertEqual(full["state"]["totals"]["delta_ms"], sign * 18)
                self.assertEqual(inclusive["state"]["totals"]["delta_ms"], sign * 36)
                view = json.loads(Path(sorted_view["json"]).read_text(encoding="utf-8"))
                for key in ("before", "after"):
                    expected = sum(t[key]["ms"] for t in view["templates"] if t[key])
                    self.assertEqual(view["state"]["totals"][key]["total_ms"], expected)

    @unittest.skipUnless(
        shutil.which("node") and os.environ.get("BSSAN_CHROME"),
        "set BSSAN_CHROME and install Node to run the browser capture test",
    )
    def test_bar_selection_links_families_and_replays(self) -> None:
        def trace(**times):
            return {"trace": {"top_families_by_self_time": [
                {"family": name, "self_ms": ms} for name, ms in times.items()
            ]}}

        before = trace(same=3, down=12, up=1, gone=8)
        after = trace(same=3, down=2, up=6, new=9)
        with tempfile.TemporaryDirectory() as tmp:
            grid = Path(tmp) / "grid.html"
            grid.write_text(render_template_grid_html(after, before), encoding="utf-8")
            section, error, current, cell, shared, mixed, sorted_view, missing, clear = self.explore(grid, [
                {"mode": "self", "segment": "decrease", "export": True},
                {"segment": "unknown", "theme": "latte"},
                {"capture": False},
                {"select": "down", "capture": False},
                {"segment": "shared", "export": True, "capture": False},
                {"segment": ["shared", "decrease"], "select": ["down", "new"], "export": True},
                {"rank": "change", "capture": False},
                {"select": "gone", "capture": False},
                {"select": None, "capture": False},
            ])
            self.assertEqual(section["state"]["contributors"], 1)
            self.assertIn("error", error)
            self.assertEqual(current["state"], section["state"])
            self.assertIsNone(cell["state"]["segment"])
            self.assertEqual(cell["state"]["selected"], "down")
            self.assertIsNone(shared["state"]["selected"])
            self.assertEqual(shared["state"]["contributors"], 3)
            self.assertEqual(mixed["state"]["contributors"], 3)
            self.assertEqual(mixed["state"]["selection"], {
                "count": 4, "before_ms": 16, "after_ms": 20, "delta_ms": 4,
            })
            self.assertEqual(sorted_view["state"]["selection"], mixed["state"]["selection"])
            self.assertIsNone(missing["state"]["selection"]["after_ms"])
            self.assertNotIn("selection", clear["state"])
            restored_mixed, = self.explore(grid, [], "--restore", mixed["json"])
            self.assertEqual(restored_mixed["state"], mixed["state"])
            for result, expected in [(section, {"down": 10}), (shared, {"same": 3, "down": 2, "up": 1})]:
                view = json.loads(Path(result["json"]).read_text(encoding="utf-8"))
                self.assertEqual({t["id"]: t["contribution_ms"] for t in view["templates"]
                                  if t["contribution_ms"]}, expected)
            screenshot = Path(section["webp"]).read_bytes()
            restored, = self.explore(grid, [], "--restore", section["json"])
            self.assertEqual(restored["state"], section["state"])
            self.assertEqual(Path(restored["webp"]).read_bytes(), screenshot)

    @unittest.skipUnless(
        shutil.which("node") and os.environ.get("BSSAN_CHROME"),
        "set BSSAN_CHROME and install Node to run the browser capture test",
    )
    def test_grid_section_navigation_and_shift_range(self) -> None:
        trace = {"trace": {"top_families_by_self_time": [
            {"family": str(i), "self_ms": 16 - i} for i in range(16)
        ]}}
        html = render_template_grid_html(trace, trace)
        probe = """<script>
        const api = window.bssanView;
        window.bssanView = {...api, async step(action) {
          await api.step(action);
          const press = (key, shiftKey = false) => document.activeElement.dispatchEvent(
            new KeyboardEvent('keydown', {key, shiftKey, bubbles: true, cancelable: true}));
          const stops = () => [...document.querySelectorAll('main button, main input, main select, canvas')]
            .filter(b => b.tabIndex >= 0 && !b.disabled && b.getClientRects().length)
            .map(b => b.getAttribute('aria-controls'));
          const entry = document.querySelector('.matrix .enter');
          const initial = stops();
          entry.focus();
          entry.click();
          const atStart = press('Tab', true);
          press('Tab');
          press('Tab');
          press('Tab', true);
          press('j');
          press('k');
          press('h');
          press('l');
          const preview = api.observe().selected;
          press('ArrowRight', true);
          press('ArrowDown', true);
          const block = api.observe().selectedIds;
          press('H', true);
          const shrunk = api.observe().selectedIds;
          press('Escape');
          return {initial, atStart, preview, block, shrunk, final: stops(),
                  returned: document.activeElement === entry, kept: api.observe().selectedIds};
        }};
        </script>"""
        with tempfile.TemporaryDirectory() as tmp:
            report = Path(tmp) / "grid.html"
            report.write_text(html.replace("</body>", probe + "</body>"), encoding="utf-8")
            result, = self.explore(report, [{"size": 8, "capture": False}])
            state = result["state"]
            self.assertEqual(state["initial"], ["bars", "grid", "controls settings"])
            self.assertTrue(state["atStart"])  # Shift+Tab can leave the first cell.
            self.assertIsNone(state["preview"])
            self.assertEqual(state["block"], ["1", "2", "9", "10"])
            self.assertEqual(state["shrunk"], ["1", "9"])
            self.assertEqual(state["kept"], state["shrunk"])
            self.assertTrue(state["returned"])
            self.assertEqual(state["final"], state["initial"])

    @unittest.skipUnless(
        shutil.which("node") and os.environ.get("BSSAN_CHROME"),
        "set BSSAN_CHROME and install Node to run the browser capture test",
    )
    def test_grid_keyboard_pins_slice_hover_and_click_away(self) -> None:
        def trace(**times):
            return {"trace": {"top_families_by_self_time": [
                {"family": name, "self_ms": ms} for name, ms in times.items()
            ]}}

        html = render_template_grid_html(trace(down=2, up=6), trace(down=12, up=1))
        probe = """<script>
        const api = window.bssanView, writes = [];
        Object.defineProperty(navigator, 'clipboard', {value: {writeText: s => writes.push(s)}});
        window.bssanView = {...api, async step(action) {
          await api.step(action);
          const c = document.getElementById('grid');
          const key = async (key, shiftKey = false) => c.dispatchEvent(
            new KeyboardEvent('keydown', {key, shiftKey, bubbles: true}));
          const border = () => [...c.getContext('2d').getImageData(c.width/16, 0, 1, 1).data];
          c.focus();
          await key('Enter');
          await key('ArrowRight');
          const navigating = api.observe().selected;
          await key('Enter', true);
          const pinned = border();
          const box = document.querySelector('#beforeBar .changed .slice').getBoundingClientRect();
          const x = box.x + box.width/2, y = box.y + box.height/2;
          document.elementFromPoint(x, y).dispatchEvent(new PointerEvent('pointermove', {
            bubbles: true, clientX: x, clientY: y, pointerType: 'mouse'
          }));
          const over = border(), label = document.getElementById('tipName').textContent;
          document.getElementById('totals').dispatchEvent(new PointerEvent('pointerleave'));
          const restored = border();
          document.getElementById('options').click();
          const pins = api.observe().selectedIds;
          document.body.click();
          return {navigating, pins, pinned, over, label, restored,
                  cleared: !api.observe().selection, copies: writes.length};
        }};
        </script>"""
        with tempfile.TemporaryDirectory() as tmp:
            report = Path(tmp) / "grid.html"
            report.write_text(html.replace("</body>", probe + "</body>"), encoding="utf-8")
            result, = self.explore(report, [{"size": 8, "capture": False}])
            state = result["state"]
            self.assertEqual(state["navigating"], "down")
            self.assertEqual(state["pins"], ["down", "up"])
            self.assertEqual(state["copies"], 0)
            self.assertIn("down", state["label"])
            self.assertNotEqual(state["pinned"], state["over"])
            self.assertEqual(state["pinned"], state["restored"])
            self.assertTrue(state["cleared"])

    @unittest.skipUnless(
        shutil.which("node") and os.environ.get("BSSAN_CHROME"),
        "set BSSAN_CHROME and install Node to run the browser capture test",
    )
    def test_copy_shortcut_only_copies_a_standalone_replay_command(self) -> None:
        family = "demo::T<'x', $value>"
        grid = render_template_grid_html({"trace": {"top_families_by_self_time": [
            {"family": "first", "self_ms": 5},
            {"family": family, "self_ms": 3},
        ]}})
        graph = render_header_graph_html(build_graph_payload(graph_from_pass1_report({
            "banned_list": ["iostream"],
            "results": [{"header": "demo.hpp", "ok": True,
                         "banned": {"iostream": ["demo.hpp", "<iostream>"]}}],
        })))
        # Exercise the report's actual click handlers without touching the system clipboard.
        probe = """<script>
        const writes = [];
        Object.defineProperty(navigator, 'clipboard', {value: {writeText: s => writes.push(s)}});
        const api = window.bssanView;
        window.bssanView = {...api, async step() {
          const grid = document.getElementById('grid');
          if (grid) {
            const rect = grid.getBoundingClientRect();
            grid.dispatchEvent(new MouseEvent('click', {clientX: rect.left + 5, clientY: rect.top + 5}));
            await Promise.resolve();
            grid.dispatchEvent(new MouseEvent('click', {
              clientX: rect.left + rect.width / 12 + 5, clientY: rect.top + 5, shiftKey: true
            }));
          } else document.querySelector('#scope button').click();
          await Promise.resolve();
          const shortcut = (target, key) => target.dispatchEvent(
            new KeyboardEvent('keydown', {key: 'c', [key]: true, cancelable: true, bubbles: true}));
          const search = document.getElementById('search');
          const input = shortcut(search, 'ctrlKey');
          const text = window.getSelection();
          text.selectAllChildren(document.querySelector('button:not(:empty)'));
          const native = shortcut(document.body, 'metaKey');
          text.removeAllRanges();
          const before = writes.length;
          const handled = !shortcut(document.body, grid ? 'metaKey' : 'ctrlKey');
          return {writes, before, input, native, handled, clicked: api.observe()};
        }};
        </script>"""
        with tempfile.TemporaryDirectory() as tmp:
            for name, html, selected in [('grid', grid, family), ('graph', graph, '<iostream>')]:
                report = Path(tmp) / f"report's {name}.html"
                report.write_text(html.replace("</body>", probe + "</body>"), encoding="utf-8")
                result, = self.explore(report, [{"capture": False}], "--viewport", "728x762")
                if name == "grid":
                    self.assertEqual(result["state"]["clicked"]["selectedIds"], ["first", family])
                    self.assertEqual(result["state"]["clicked"]["selection"]["after_ms"], 8)
                state = result["state"]
                self.assertEqual(state["before"], 0)
                self.assertTrue(state["input"] and state["native"] and state["handled"])
                command, = state["writes"]
                args = shlex.split(command)
                self.assertEqual(args[:3], ["bssan", "explore", str(report)])
                self.assertEqual(args[-2:], ["--viewport", "728x762"])
                report.write_text(html, encoding="utf-8")
                run = subprocess.run(
                    [sys.executable, "-m", "bssan.cli", *args[1:]], input="{}\n",
                    env={**os.environ, "PYTHONPATH": str(SRC), "TMPDIR": tmp},
                    text=True, capture_output=True, timeout=30,
                )
                self.assertEqual(run.returncode, 0, run.stderr)
                replay = json.loads(run.stdout)
                self.assertEqual(replay["state"]["selected"], selected)
                self.assertEqual(replay["state"], result["state"]["clicked"])
                self.assertTrue(Path(replay["webp"]).is_file())
                self.assertTrue(Path(replay["json"]).is_file())

    @unittest.skipUnless(
        shutil.which("node") and os.environ.get("BSSAN_CHROME"),
        "set BSSAN_CHROME and install Node to run the browser capture test",
    )
    def test_grid_session_and_graph_handoff(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            grid, graph = root / "grid.html", root / "graph.html"
            saved = root / "session.json"
            families = [
                {"family": f"demo::T{i}<...>", "count": 1, "self_ms": 100 - i}
                for i in range(80)
            ]
            before = {"trace": {"top_families_by_self_time": families}}
            grid.write_text(render_template_grid_html({}, before), encoding="utf-8")
            payload = build_graph_payload(graph_from_pass1_report({"results": [{"header": "demo.hpp"}]}))
            graph.write_text(render_header_graph_html(payload), encoding="utf-8")

            family = families[-1]["family"]
            search, selected, error, current = self.explore(
                grid,
                [
                    {"size": 8, "search": "T79", "capture": False},
                    {"select": family, "theme": "mocha", "scale": "linear",
                     "display": "before", "rank": "change", "export": True},
                    {"mode": "inclusive", "select": "missing"},
                    {"capture": False},
                ],
                "--save-state", saved,
            )
            self.assertEqual(search["state"]["matches"], [family])
            self.assertNotIn("webp", search)
            self.assertIn("Unknown template", error["error"])
            state = json.loads(saved.read_text(encoding="utf-8"))
            self.assertEqual(state, current["state"])
            self.assertEqual(state["template"]["rank"], 80)
            self.assertIsNone(state["template"]["delta_ms"])
            self.assertEqual(state["display"], "before")
            self.assertEqual(state["rank"], "change")
            self.assertEqual(state["size"], "all")
            self.assertEqual(state["view"], "grid")
            snapshot = json.loads(Path(selected["json"]).read_text(encoding="utf-8"))
            self.assertEqual(snapshot["state"], state)
            self.assertEqual(snapshot["templates"][-1], state["template"])
            restored, = self.explore(grid, [], "--restore", saved)
            self.assertEqual(restored["state"], state)
            self.assertEqual(Path(restored["webp"]).read_bytes(), Path(selected["webp"]).read_bytes())

            graph_step, = self.explore(graph, [], "--restore", selected["json"])
            self.assertEqual(graph_step["state"]["view"], "graph")
            self.assertEqual(graph_step["state"]["theme"], "mocha")
            grid_step, = self.explore(grid, [{"restore": graph_step["state"], "capture": False}])
            self.assertEqual(grid_step["state"]["theme"], "mocha")
            self.assertIsNone(grid_step["state"]["selected"])
