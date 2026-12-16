#!/usr/bin/env python3
"""
Standalone interactive HTML5 <canvas> Template Cost Square-Grid visualizer for BSSan.

Combined and split grids share the same family order and scale. Tinted cells
distinguish one-sided observations from changes between two measured costs.

Zero external dependencies; zero workbench coupling.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from html import escape
from pathlib import Path
from typing import Any

from .families import family_values, has_symbol_sizes, trace_data
from .palette import PALETTE_CSS, THEME_SELECT
from .report_html import REPLAY_CSS, REPLAY_JS, replay_notice

SCHEMA_VERSION = 2  # A missing observation now has null time and count.


def _short_tpl_name(raw: str) -> str:
    s = re.sub(
        r"^(?:const\s+)?(?:unsigned\s+)?(?:void|bool|int|long|char|auto|std::size_t|size_t)\s*\**\s*",
        "",
        raw or "",
    )
    for pref in (
        "rfl::parsing::",
        "rfl::internal::cpp20::",
        "rfl::internal::",
        "rfl::json::internal::",
        "rfl::json::",
    ):
        s = s.replace(pref, "")
    s = s.replace("(...)::(...)::operator(...)", "::[lambda]").replace(
        "::(...)::operator(...)", "::[lambda]"
    )
    s = s.replace("<...>", "").replace("::(...)::", "::").replace("(...)", "")
    return s.strip() or (raw or "<unknown>")


def build_template_grid_payload(
    after_result: dict[str, Any],
    before_result: dict[str, Any] | None = None,
    *,
    before_label: str | None = None,
    after_label: str | None = None,
    tu_label: str | None = None,
) -> dict[str, Any]:
    """Build compact locked-order Before→After template grid payload from BSSan trace results."""
    base = before_result if before_result is not None else after_result
    has_before = before_result is not None

    def _mode_data(mode: str) -> dict[str, Any]:
        b_map = family_values(base, mode)
        a_map = family_values(after_result, mode) if has_before else b_map
        families = b_map.keys() | a_map.keys()
        names = Counter(full for _, full in families)
        rows = []
        for kind, full in families:
            bc, bm = b_map.get((kind, full), (None, None))
            ac, am = a_map.get((kind, full), (None, None))
            identifier = full if names[full] == 1 else f"{kind} {full}"
            rows.append([_short_tpl_name(full), identifier, bm, bc, am, ac])
        rows.sort(key=lambda row: (-max(row[2] or 0, row[4] or 0), row[1]))
        return {"rows": rows}

    def _total_ms(res: dict[str, Any]) -> float | None:
        total = (trace_data(res).get("totals_ms") or {}).get("ExecuteCompiler")
        if total is not None:
            return float(total)
        wall = (res.get("timing") or {}).get("wall_s", res.get("wall_s"))
        return round(float(wall) * 1000, 2) if wall is not None else None

    b_lbl = before_label or str(base.get("variant_label") or base.get("label") or "Before")
    a_lbl = after_label or str(
        after_result.get("variant_label") or after_result.get("label") or "After"
    )
    tu = tu_label or str(after_result.get("tu") or after_result.get("label") or "TU")

    return {
        "schema_version": SCHEMA_VERSION,
        "has_before": has_before,
        "tu": tu,
        "before_label": b_lbl,
        "after_label": a_lbl,
        "before_total_ms": _total_ms(base),
        "after_total_ms": _total_ms(after_result),
        "before_total_bytes": (base.get("object") or {}).get("obj_bytes"),
        "after_total_bytes": (after_result.get("object") or {}).get("obj_bytes"),
        "self": _mode_data("self"),
        "nonrec": _mode_data("inclusive"),
        "optimizer": _mode_data("optimizer"),
        "elf": _mode_data("elf") if has_symbol_sizes(base, after_result) else {"rows": []},
    }


def render_template_grid_html(
    after_result: dict[str, Any],
    before_result: dict[str, Any] | None = None,
    *,
    before_label: str | None = None,
    after_label: str | None = None,
    tu_label: str | None = None,
    report_path: Path | None = None,
) -> str:
    """Render a self-contained interactive HTML5 <canvas> Before/After Template Cost Square Grid."""
    payload = build_template_grid_payload(
        after_result,
        before_result,
        before_label=before_label,
        after_label=after_label,
        tu_label=tu_label,
    )
    payload_json = json.dumps(payload, separators=(",", ":")).replace("</", "<\\/")
    tu = escape(payload["tu"])
    before = escape(payload["before_label"])
    after = escape(payload["after_label"])
    second_pane = """
      <div class="pane" id="afterPane" hidden>
        <canvas id="gridAfter" tabindex="-1" aria-describedby="hint"></canvas>
        <i hidden></i>
      </div>""" if payload["has_before"] else ""
    return f"""<!doctype html>
<html lang="en" data-theme="tokyo-night">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<title>BSSan Template Cost Grid · {tu}</title>
<style>{PALETTE_CSS}{_GRID_CSS}{REPLAY_CSS}</style>
</head>
<body>
<main class="{'comparison' if payload['has_before'] else 'single'}">
  <h1 class="sr">Template cost grid · {tu}</h1>
  <header class="summary">
    <div class="refs">
      <svg aria-hidden="true" viewBox="0 0 16 16"><circle cx="4" cy="12" r="2"/><circle cx="12" cy="4" r="2"/><path d="M4 10V1m8 5c0 4-8 1-8 5"/></svg>
      <span class="paired" title="{before}">{before}</span><b class="paired">→</b>
      <span title="{after}">{after}</span>
    </div>
    <div class="total" id="headerTotal" aria-live="polite">
      <span id="selectionCount" hidden></span>
      <span class="paired"><span id="headerBefore"></span> <b>→</b></span>
      <span id="headerAfter"></span> <span id="overall"></span>
    </div>
  </header>
  <div class="plots">
    <figure id="totals" class="paired zone" aria-label="Sum of visible family costs">
      <figcaption id="net"></figcaption>
      <button class="enter" aria-controls="bars" aria-label="Enter stacked bars">Bars ↵</button>
      <div id="bars">
        <div class="column" id="beforeBar">
          <div class="stack"></div>
          <span>Before</span><strong></strong>
        </div>
        <div class="column" id="afterBar">
          <div class="stack"></div>
          <span>After</span><strong></strong>
        </div>
      </div>
    </figure>
    <div class="matrix zone">
      <button class="enter" aria-controls="grid" aria-label="Enter template grid">Grid ↵</button>
      <div class="pane">
        <canvas id="grid" tabindex="-1" aria-label="Template cost grid" aria-describedby="hint"></canvas>
        <i hidden></i>
      </div>{second_pane}
      <span class="sr" id="cellStatus" role="status"></span>
    </div>
  </div>
  <div class="legend">
    <span><i></i><span id="costLabel">Cost</span></span>
    <span class="diff"><i class="saved"></i>Decrease</span>
    <span class="diff"><i class="growth"></i>Increase</span>
    <span class="diff" id="beforeOnly" title="No measurement in After"><i></i>Before only</span>
    <span class="diff" id="afterOnly" title="No measurement in Before"><i></i>After only</span>
  </div>
  <section id="inspector" aria-live="polite" hidden>
    <div class="detail">
      <strong id="inspName"></strong>
      <span id="inspDelta"></span>
    </div>
    <div class="detail secondary">
      <span id="inspFull"></span>
      <span id="inspCounts"></span>
    </div>
  </section>
  <div class="zone" id="preferences" role="group" aria-label="Grid settings">
    <button class="enter" aria-controls="controls settings" aria-label="Enter settings">Settings ↵</button>
    <div id="controls" class="controls">
      <div class="seg" role="group" aria-label="Metric" data-key="mode">
        <button data-val="self" title="Time spent in the template itself">Self</button>
        <button data-val="inclusive" title="Include nested instantiations">Inclusive</button>
        <button data-val="optimizer" title="LLVM OptFunction time by symbol family" hidden>LLVM</button>
        <button data-val="elf" title="Defined symbol sizes by family in bytes" hidden>ELF</button>
      </div>
      <div class="seg" role="group" aria-label="Scale" data-key="scale">
        <button data-val="area" title="Area proportional to time">Area</button>
        <button data-val="linear" title="Side length proportional to time">Linear</button>
      </div>
      <div class="seg" role="group" aria-label="Grid" data-key="size">
        <button data-val="8">8×8</button>
        <button data-val="12">12×12</button>
        <button data-val="16">16×16</button>
        <button data-val="all" id="allBtn">All</button>
      </div>
      <div class="layout-controls">
        <div class="seg" id="layout" role="group" aria-label="Grid layout" data-key="layout" hidden>
          <button data-val="combined" title="Combined grid" aria-label="Combined grid">
            <svg viewBox="0 0 24 20" aria-hidden="true"><rect x="4" y="2" width="16" height="16" rx="1.5"/></svg>
          </button>
          <button data-val="split" title="Before and After side by side" aria-label="Before and After side by side">
            <svg viewBox="0 0 24 20" aria-hidden="true"><rect x="1" y="5.5" width="9" height="9" rx="1"/><rect x="14" y="5.5" width="9" height="9" rx="1"/></svg>
          </button>
        </div>
        <button id="options" title="View options and trace details" aria-label="View options and trace details" aria-controls="settings" aria-expanded="false">
          <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 7h3m6 0h9M3 17h9m6 0h3"/><circle cx="9" cy="7" r="3"/><circle cx="15" cy="17" r="3"/></svg>
        </button>
      </div>
    </div>
    <section id="settings" hidden>
      <div class="views paired">
        <div class="seg" role="group" aria-label="Display" data-key="display">
          <button data-val="compare">Compare</button>
          <button data-val="before">Before</button>
          <button data-val="after">After</button>
        </div>
        <div class="seg" role="group" aria-label="Rank by" data-key="rank">
          <svg viewBox="0 0 16 16" aria-hidden="true"><path d="M1 3h14M1 8h9M1 13h4"/></svg>
          <button data-val="cost" title="Rank by larger cost across both traces">Cost</button>
          <button data-val="change" title="Rank by absolute change for families measured on both sides">Change</button>
        </div>
      </div>
      <footer>
        <span class="filename" title="{tu}">{tu}</span>
        <div class="search">
          <svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="10" cy="10" r="7"/><path d="m15 15 6 6"/></svg>
          <input id="search" type="search" aria-label="Find template" placeholder="Find template" autocomplete="off" spellcheck="false" aria-controls="matches">
          <kbd>/</kbd>
          <div id="matches" hidden></div>
        </div>
        {THEME_SELECT}
        <button id="help" aria-label="How to read the grid" title="How to read the grid" aria-expanded="false" aria-controls="hint">?</button>
      </footer>
      <aside id="hint" hidden>
        <div>Each square is one family. Area or side length tracks its cost.</div>
        <div class="paired">In Compare, the center shows shared cost and the frame shows the difference.
          A tinted cell means only one trace reported the family.</div>
        <div class="paired">Bars sum the visible families. Inclusive times can overlap.
          Click a section to highlight its families, or a square to see its share of each bar.</div>
        <div>Tab between sections · Enter to explore · Esc to leave or clear</div>
        <div>Arrows or H J K L to move · Shift + arrows to select a block · Click or Enter to pin · Shift to toggle a pin</div>
        <div>/ to find · + and − to resize · F for all · ⌘C or Ctrl+C to copy the CLI command</div>
      </aside>
    </section>
  </div>
  <div id="tip" hidden>
    <strong id="tipName"></strong>
    <div id="tipTimes"></div>
    <div id="tipCounts"></div>
  </div>
</main>
{replay_notice(report_path)}
<script>
{REPLAY_JS}
const DATA = {payload_json};
{_GRID_JS}
</script>
</body>
</html>
"""


_GRID_CSS = """\
:root {
  --hover: color-mix(in srgb, var(--cyan) 55%, #00cce8);
  --before-only: color-mix(in srgb, var(--green) 12%, var(--field));
  --after-only: color-mix(in srgb, var(--red) 12%, var(--field));
  --mono: var(--font-mono, "JetBrains Mono", "SFMono-Regular", Consolas, "Liberation Mono", monospace);
  --sans: var(--font-sans, -apple-system, BlinkMacSystemFont, "Segoe UI", Arial, sans-serif);
}
* { box-sizing: border-box; }
[hidden], .single .paired, main:not([data-display="compare"]) .diff { display: none !important; }
body { margin: 0; background: var(--sheet); color: var(--ink); font: 13px/1.5 var(--sans); }
main {
  --side: clamp(360px, 100vh - 184px, 680px);
  --gap: clamp(8px, 1.6vw, 18px);
  width: min(100% - 32px, 680px);
  margin: 18px auto;
}
.comparison { width: min(100% - 32px, max(620px, var(--side) * 1.25 + var(--gap))); }
footer, .search, .summary, .refs, .controls, .layout-controls, .views, .seg, .legend, .legend span, .detail {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}
.filename, .refs span { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.filename { margin: 0 auto 0 0; font: 13px var(--mono); color: var(--soft); }
svg { width: 16px; height: 16px; flex: none; fill: none; stroke: currentColor; stroke-width: 1.5; stroke-linecap: round; }
button, input, select {
  border: 0;
  background: transparent;
  color: inherit;
  font: inherit;
  min-width: 0;
  padding: 0;
}
button, select { cursor: pointer; }
button:hover, select:hover { color: var(--ink); background: var(--tint); }
:focus-visible { outline: 1px solid var(--blue); outline-offset: 1px; }
select, .search {
  background: var(--field);
  height: 30px;
  padding: 0 6px;
  font-size: 12px;
  border: 1px solid var(--line);
  border-radius: 4px;
}
.search { position: relative; width: 190px; padding: 0 8px; color: var(--soft); }
.search:focus-within { border-color: var(--blue); }
input[type=search] { outline: none; color: var(--ink); width: 100%; }
input::placeholder { color: var(--soft); }
kbd { border: 1px solid var(--line); padding: 0 4px; font: 11px/1.4 var(--mono); }
#matches, #tip {
  position: absolute;
  z-index: 1;
  background: var(--field);
  border: 1px solid var(--line);
  box-shadow: 0 5px 16px #0003;
}
#matches { right: 0; bottom: 33px; width: min(460px, 65vw); max-height: 46vh; overflow: auto; padding: 4px; }
#matches button { display: block; text-align: left; padding: 5px 8px; width: 100%; font: 12px/1.5 var(--mono); overflow-wrap: anywhere; }
#help { flex: none; width: 28px; height: 28px; color: var(--soft); }
#hint { padding: 10px 12px; margin-top: 10px; background: var(--field); color: var(--soft); font-size: 12px; }
.summary, .controls, .views { justify-content: space-between; }
.summary { font: 12px/1.5 var(--mono); margin-bottom: 12px; row-gap: 4px; }
.refs { color: var(--purple); }
.total { color: var(--amber); white-space: nowrap; }
#selectionCount { color: var(--soft); margin-right: 4px; }
#overall:empty { display: none; }
b { color: var(--soft); font-weight: normal; }
#overall { margin-left: 6px; }
.good { color: var(--green); }
.bad { color: var(--red); }
.flat { color: var(--soft); }
#options { color: var(--soft); width: 32px; height: 32px; display: grid; place-items: center; flex: none; }
#options svg { width: 20px; height: 20px; }
#layout button { display: grid; place-items: center; padding-inline: 7px; }
#layout svg { width: 22px; height: 18px; }
#settings { margin-top: 12px; }
.seg { gap: 1px; color: var(--soft); font-size: 12px; }
.seg button { padding: 5px 10px; white-space: nowrap; }
.seg button[aria-pressed=true] { color: var(--blue); }
.controls { flex-wrap: wrap; }
.controls .seg { padding: 3px; border: 1px solid var(--line); background: var(--field); border-radius: 6px; }
.controls button { border-radius: 4px; }
.controls button[aria-pressed=true], #options[aria-expanded=true] { background: var(--tint); color: var(--ink); }
.views { border-block: 1px solid var(--line); margin-bottom: 12px; }
.views button { padding-block: 6px; border-bottom: 2px solid transparent; }
.views svg { width: 14px; margin-right: 4px; }
.views button[aria-pressed=true] { border-color: var(--blue); }
.plots { width: min(100%, var(--side)); margin: auto; }
.comparison .plots {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 4fr);
  gap: var(--gap);
  width: min(100%, var(--side) * 1.25 + var(--gap));
}
main[data-layout="split"] {
  width: min(100% - 32px, max(416px, var(--side)) * 2.25 + 2 * var(--gap));
  --bar: calc((100% - 2 * var(--gap)) / 9);
}
[data-layout="split"] .plots {
  width: 100%;
  grid-template-columns: var(--bar) repeat(2, minmax(0, 1fr));
}
[data-layout="split"] .matrix {
  grid-column: 2 / -1;
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: var(--gap);
}
[data-layout="split"] .summary {
  display: grid;
  grid-template-columns: var(--bar) calc(4 * var(--bar)) minmax(0, 1fr) auto;
  gap: var(--gap);
}
[data-layout="split"] .refs { display: contents; }
[data-layout="split"] .refs svg { justify-self: end; }
[data-layout="split"] .refs b, [data-layout="split"] [data-key="display"] { display: none; }
[data-layout="split"] .refs span::before { margin-right: 10px; color: var(--soft); }
[data-layout="split"] .refs span.paired:not([title="Before"])::before { content: "Before"; }
[data-layout="split"] .refs span:last-child:not([title="After"])::before { content: "After"; }
[data-layout="split"] .views { justify-content: flex-end; }
.zone, .pane { position: relative; min-width: 0; }
.enter, .sr {
  position: absolute;
  width: 1px;
  height: 1px;
  margin: 0;
  overflow: hidden;
  clip-path: inset(50%);
}
.enter:focus-visible {
  z-index: 3;
  inset: 50% auto auto 50%;
  transform: translate(-50%, -50%);
  clip-path: none;
  width: max-content;
  height: auto;
  padding: 3px 7px;
  font: 12px var(--mono);
  color: var(--ink);
  background: var(--field);
  outline: 2px solid var(--blue);
  border-radius: 4px;
}
#totals {
  margin: 0;
  container-type: inline-size;
  font: 12px/1.4 var(--mono);
  text-align: center;
  background: var(--field);
}
#net { position: absolute; inset: 0 0 auto; padding-top: 7%; font-size: clamp(11px, 12cqw, 20px); }
#net small { display: block; font-size: .78em; }
#bars { position: absolute; inset: 17% 5% 2%; display: flex; gap: 6%; }
.column {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  align-items: center;
  color: var(--soft);
  font: clamp(10px, 9cqw, 13px)/1.5 var(--sans);
}
.column strong { font: clamp(9px, 8cqw, 13px)/1.4 var(--mono); color: var(--ink); }
.stack {
  flex: 1;
  width: 76%;
  margin-bottom: 12%;
  display: flex;
  flex-direction: column;
  justify-content: flex-end;
  background: color-mix(in srgb, var(--line) 32%, var(--field));
}
.stack button { position: relative; background: var(--blue); }
.stack button + button { box-shadow: 0 -1px var(--field); }
.stack button[aria-pressed=true] { z-index: 1; outline: 1px solid var(--amber); }
.stack button:focus-visible, .stack .active { z-index: 1; outline: 1px solid var(--hover); }
.stack .dim::before, .stack .pinned-slice::before, .stack .preview::after, .stack .slice {
  content: "";
  position: absolute;
  pointer-events: none;
  inset-inline: 0;
}
.stack .dim::before, .stack .pinned-slice::before { inset: 0; background: var(--field); opacity: .78; }
.stack .pinned-slice::before { opacity: .47; }
.stack .slice { background: inherit; pointer-events: auto; }
.stack .slice, .stack .preview::after {
  bottom: min(var(--offset), max(0px, 100% - 1px));
  height: max(1px, var(--share));
  box-shadow: inset 0 0 0 1px var(--amber);
  z-index: 1;
}
.stack .preview::after { box-shadow: inset 0 0 0 1px var(--hover); z-index: 2; }
#beforeBar .changed { background: var(--green); }
#afterBar .changed { background: var(--red); }
#beforeBar .only { background: color-mix(in srgb, var(--green) 48%, var(--field)); }
#afterBar .only { background: color-mix(in srgb, var(--red) 48%, var(--field)); }
[data-display="before"] #bars:not(.linked) #afterBar,
[data-display="after"] #bars:not(.linked) #beforeBar { opacity: .45; }
@container (max-width: 100px) {
  #bars { inset-inline: 1%; gap: 0; }
  .column strong { display: none; }
  .column span { font-size: 0; }
  .column span::first-letter { font-size: 10px; }
}
.matrix i { position: absolute; pointer-events: none; outline: 1px solid var(--hover); outline-offset: -1px; }
.pane canvas { display: block; width: 100%; aspect-ratio: 1; cursor: crosshair; outline: none; }
.legend { flex-wrap: wrap; justify-content: center; gap: 5px 16px; color: var(--soft); padding: 14px 0; font-size: 12px; }
.legend span { gap: 6px; }
.legend i { width: 10px; height: 10px; background: var(--blue); }
.legend .saved { border: 2px solid var(--green); }
.legend .growth { border: 2px solid var(--red); }
#beforeOnly i { background: var(--green); outline: 3px solid var(--before-only); }
#afterOnly i { background: var(--red); outline: 3px solid var(--after-only); }
#inspector { margin: 6px 0; padding: 10px 12px; background: var(--field); font: 12px/1.5 var(--mono); }
.detail { justify-content: space-between; flex-wrap: wrap; gap: 4px 14px; }
.secondary, #tipCounts { color: var(--soft); }
.secondary { margin-top: 4px; }
#inspName, #tipName { color: var(--cyan); font-weight: 500; overflow-wrap: anywhere; }
#inspFull { overflow-wrap: anywhere; }
#tip { position: fixed; pointer-events: none; padding: 8px 12px; max-width: min(390px, 100vw - 16px); font: 12px/1.5 var(--mono); }
#tipName { display: block; max-height: 4.5em; overflow: hidden; }
#tipTimes { margin: 3px 0; }
@media (max-width: 700px) {
  main, .comparison { width: calc(100% - 24px); }
  .seg button { padding-inline: 7px; }
  .summary { flex-wrap: wrap; }
  .total { white-space: normal; }
  .total span { white-space: nowrap; }
  .refs { max-width: 100%; }
}
@media (max-width: 600px) {
  footer { flex-wrap: wrap; gap: 6px; }
  .filename { flex-basis: 100%; }
  .search { flex: 1; }
  #matches { left: 0; width: calc(100vw - 26px); }
  .controls { flex-wrap: wrap; justify-content: center; gap: 6px; }
  .controls button { padding-inline: 8px; }
  .controls [data-key=size] { order: 1; }
  .controls .seg { padding: 2px; }
  .layout-controls { order: 2; }
  .views { flex-wrap: wrap; gap: 2px; }
  .views button { padding-inline: 5px; }
  .views svg { display: none; }
  .legend { gap: 6px 10px; font-size: 11px; white-space: nowrap; }
}
@media (max-width: 460px) {
  .summary { font-size: 11px; }
  .legend { max-width: 285px; margin: auto; }
}
"""


_GRID_JS = """\
const $ = id => document.getElementById(id);
const canvas = $("grid");
const panes = [...document.querySelectorAll(".matrix canvas")];
let metric = "nonrec";
const metricNames = {self: "Self time", nonrec: "Inclusive time", optimizer: "LLVM optimization time", elf: "ELF symbol size"};
for (const key of ["optimizer", "elf"]) {
  document.querySelector(`button[data-val="${key}"]`).hidden = !DATA[key].rows.length;
}
if (!DATA.nonrec.rows.length) metric = ["self", "optimizer", "elf"].find(key => DATA[key].rows.length) ?? "nonrec";
const modeName = () => metric === "nonrec" ? "inclusive" : metric;
const unit = () => metric === "elf" ? "bytes" : "ms";
const suffix = () => metric === "elf" ? " B" : " ms";
const fieldName = key => key + "_" + unit();
let scaleMode = "area";
let size = 12;
let gridN = 12;
let hoveredIdx = -1;
let selectionRange = null;
let pinnedCells = [];
let pinnedSegments = [];
let selectedFamilies = new Set();
let contributorCount = 0;
let selectionTotals = null;
let hoveredSegment = null;
let drawnHover = null;

let rows = DATA[metric].rows;
let display = DATA.has_before ? "compare" : "after";
let rank = "cost";
// Remember the chosen layout while a narrow viewport forces a single grid.
let layout = "combined";
let split = false;

function updateLayout() {
  // Two 416px grids, a quarter-width bar chart, two gaps and page margins.
  const available = DATA.has_before && rows.length > 0 && document.documentElement.clientWidth >= 1004;
  split = available && layout === "split";
  if (!available && $("layout").contains(document.activeElement)) $("options").focus();
  if (!split && document.activeElement === $("gridAfter")) canvas.focus();
  $("layout").hidden = !available;
  if (DATA.has_before) $("afterPane").hidden = !split;
  const main = document.querySelector("main");
  main.dataset.layout = split ? "split" : "combined";
  main.dataset.display = split ? "compare" : display;
  $("costLabel").textContent = main.dataset.display === "compare" ? "Shared"
    : !DATA.has_before ? "Cost" : display === "before" ? "Before" : "After";
  const label = metricNames[metric] + " by family";
  canvas.setAttribute("aria-label", split ? "Before · " + label : label);
  if (split) $("gridAfter").setAttribute("aria-label", "After · " + label);
}

function visibleCount() {
  return Math.min(gridN * gridN, rows.length);
}

function scaleFrac(val, maxVal) {
  const ratio = Math.min(1, val / maxVal);
  return scaleMode === "area" ? Math.sqrt(ratio) : ratio;
}

function gridHover() {
  return hoveredSegment ?? (pinnedCells.includes(hoveredIdx) ? hoveredIdx : null);
}

function drawGrid() {
  drawnHover = gridHover();
  if (!rows.length) return;
  // Keep the same units across orderings and views, even if the peak is offscreen.
  const maxCost = rows.reduce((peak, row) => Math.max(peak, row[2] ?? 0, row[4] ?? 0), 1e-6);
  drawPane(canvas, split ? "before" : display, maxCost);
  if (split) drawPane($("gridAfter"), "after", maxCost);
}

function drawPane(canvas, side, maxCost) {
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  const width = canvas.getBoundingClientRect().width;
  canvas.width = canvas.height = Math.round(width * dpr);
  const ctx = canvas.getContext("2d");
  ctx.scale(dpr, dpr);

  const css = getComputedStyle(canvas);
  const color = key => css.getPropertyValue("--" + key).trim();
  const tile = color("field"), cost = color("blue");
  const saved = color("green"), growth = color("red");
  // Blend to an opaque color so the change frame never tints the center.
  function grayOverPaper(alpha) {
    return `color-mix(in srgb, ${cost} ${100 * alpha}%, ${tile})`;
  }

  const pitch = canvas.width / dpr / gridN;
  const cell = pitch - Math.min(5, pitch * 0.18);
  // Snap fills and rules to the same device pixels. A second inset on the
  // bottom and right would leave a dark bevel around each highlighted tile.
  const edge = i => Math.round(i * canvas.width / gridN) / dpr;
  const rule = Math.max(1, Math.round(dpr)) / dpr;
  ctx.fillStyle = tile;
  ctx.fillRect(0, 0, edge(gridN), edge(gridN));
  ctx.fillStyle = color("line");
  ctx.globalAlpha = 0.66;
  for (let j = 1; j < gridN; j++) {
    ctx.fillRect(edge(j), 0, rule, edge(gridN));
    ctx.fillRect(0, edge(j), edge(gridN), rule);
  }
  ctx.globalAlpha = 1;
  const beforeOnly = color("before-only"), afterOnly = color("after-only");
  const tint = color("tint");
  for (let i = 0; i < visibleCount(); i++) {
    const col = i % gridN, row = Math.floor(i / gridN);
    const x = (col + 0.5) * pitch, y = (row + 0.5) * pitch;
    const [, , b, , a] = rows[i];
    const matched = pinnedSegments.find(key => segments[key].parts.has(i));
    const opacity = pinnedSegments.length && !selectedFamilies.has(i) ? .16 : 1;
    ctx.globalAlpha = opacity;
    const value = side === "before" ? b : side === "after" ? a : Math.max(b, a);
    if (value === null) continue;
    const compare = split || side === "compare";
    const oneSided = compare && (a === null || b === null);
    if (matched || oneSided) {
      const left = edge(col) + (col ? rule : 0), top = edge(row) + (row ? rule : 0);
      ctx.fillStyle = matched === "decrease" ? beforeOnly : matched === "increase" ? afterOnly : tint;
      if (oneSided) {
        // Follow the square's scale, keeping recorded zeroes and pinned groups visible.
        const fraction = scaleFrac(a ?? b, maxCost);
        const floor = matched ? .12 : .04;
        ctx.globalAlpha = opacity * (floor + (.32 - floor) * fraction);
        ctx.fillStyle = a === null ? saved : growth;
      }
      ctx.fillRect(left, top, edge(col + 1) - left, edge(row + 1) - top);
      ctx.globalAlpha = opacity;
    }
    function square(value, fill) {
      if (!value) return;
      const side = Math.max(1.5, scaleFrac(value, maxCost) * cell);
      ctx.fillStyle = fill;
      ctx.fillRect(x - side / 2, y - side / 2, side, side);
    }
    const blue = value => grayOverPaper(0.55 + 0.45 * scaleFrac(value, maxCost));
    if (!compare) {
      square(value, blue(value));
    } else if (oneSided) {
      square(a ?? b, a === null ? saved : growth);
    } else {
      const shared = Math.min(b, a);
      if (value > shared) square(value, a < b ? saved : growth);
      square(shared, blue(shared));
    }
  }
  // Adjacent cells share a single stroke on the device-pixel grid.
  function outline(indices, stroke, opacity) {
    const line = i => Math.min(edge(gridN) - rule / 2, edge(i) + rule / 2);
    ctx.globalAlpha = opacity;
    ctx.strokeStyle = stroke;
    ctx.lineWidth = rule;
    ctx.beginPath();
    for (const i of indices) {
      const col = i % gridN, row = Math.floor(i / gridN);
      ctx.rect(line(col), line(row), line(col + 1) - line(col), line(row + 1) - line(row));
    }
    ctx.stroke();
  }
  if (pinnedCells.length) outline(pinnedCells, color("amber"), 1);
  if (hoveredSegment) outline(segments[hoveredSegment].parts.keys(), color("hover"), pitch < 24 ? .4 : .6);
  // Reuse the pinned stroke's exact device pixels, including shared edges.
  else if (drawnHover !== null) outline([hoveredIdx], color("hover"), 1);
}

function quantity(value) {
  if (value === null) return "—";
  if (metric === "elf") return value.toLocaleString("en-US");
  return value.toLocaleString("en-US", {minimumFractionDigits: 1, maximumFractionDigits: 2});
}
function measure(value) {
  return value === null ? "—" : quantity(value) + suffix();
}
function percent(b, a) {
  return (a > b ? "+" : "") + ((a / b - 1) * 100).toFixed(1) + "%";
}

const segmentLabels = {
  shared: "Shared", decrease: "Decrease", increase: "Increase",
  "before-only": "Before only", "after-only": "After only"
};
let segments = {};

// Allocate each family's slice in grid order, in hundredths of the current unit.
// Both bars use the same shared slices, including their offsets.
function partition(visible) {
  const groups = {};
  for (const key of Object.keys(segmentLabels)) groups[key] = {amount: 0, parts: new Map()};
  function add(key, i, amount) {
    if (!amount) return;
    const group = groups[key];
    group.parts.set(i, {offset: group.amount, amount});
    group.amount += amount;
  }
  visible.forEach(([, , b, , a], i) => {
    if (a === null) add("before-only", i, Math.round(b * 100));
    else if (b === null) add("after-only", i, Math.round(a * 100));
    else {
      const before = Math.round(b * 100), after = Math.round(a * 100);
      add("shared", i, Math.min(before, after));
      add(before > after ? "decrease" : "increase", i, Math.abs(after - before));
    }
  });
  return groups;
}

function sumCosts(visible) {
  function summary(field, change, only) {
    const shared = segments.shared.amount;
    const changed = segments[change].amount;
    const unmatched = segments[only].amount;
    return {
      total: visible.some(row => row[field] !== null) ? (shared + changed + unmatched) / 100 : null,
      shared: shared / 100, changed: changed / 100, only: unmatched / 100
    };
  }
  const b = summary(2, "decrease", "before-only"), a = summary(4, "increase", "after-only");
  const diff = a.total === null || b.total === null ? null : +(a.total - b.total).toFixed(2);
  return {before: b, after: a, delta: diff};
}

function compactCost(ms) {
  if (ms === null) return "—";
  const value = Math.abs(ms);
  if (metric === "elf") {
    const power = value >= 1048576 ? 2 : value >= 1024 ? 1 : 0;
    return +(ms / 1024 ** power).toPrecision(3) + ["B", "KiB", "MiB"][power];
  }
  const seconds = value >= 1000;
  const n = +(seconds ? value / 1000 : value).toPrecision(3);
  return (ms < 0 ? "−" : "") + n + (seconds ? "s" : "ms");
}

let totals;
function drawTotals(visible) {
  totals = sumCosts(visible);
  const {before, after, delta: diff} = totals;
  const peak = Math.max(before.total, after.total);
  const net = $("net");
  net.textContent = (diff > 0 ? "+" : "") + compactCost(diff);
  net.className = !diff ? "flat" : diff > 0 ? "bad" : "good";
  if (diff !== null && before.total > 0) {
    const pct = document.createElement("small");
    pct.textContent = percent(before.total, after.total);
    net.append(pct);
  }
  for (const [id, side, label] of [["beforeBar", before, "Before"], ["afterBar", after, "After"]]) {
    const column = $(id);
    const stack = column.querySelector(".stack");
    stack.replaceChildren();
    column.setAttribute("aria-label", label + " · " + measure(side.total));
    column.querySelector("strong").textContent = compactCost(side.total);
    const change = side === before ? "decrease" : "increase";
    const only = side === before ? "before-only" : "after-only";
    for (const [key, section] of [["only", only], ["changed", change], ["shared", "shared"]]) {
      const ms = side[key];
      if (!ms) continue;
      const part = document.createElement("button");
      part.className = key;
      part.dataset.segment = section;
      part.style.height = 100 * ms / peak + "%";
      part.setAttribute("aria-label", label + " · " + segmentLabels[section] + " · " + measure(ms));
      part.onclick = ev => pin(section, ev.shiftKey);
      stack.append(part);
    }
  }
}

function details(i, prefix) {
  const [name, id, b, bc, a, ac] = rows[i];
  let times = measure(b);
  const event = metric === "elf" ? " symbols" : metric === "optimizer" ? " optimizations" : " instantiations";
  let counts = bc + event;
  let cls = "";
  if (DATA.has_before) {
    times = quantity(b) + " → " + measure(a);
    counts = (bc ?? "—") + " → " + (ac ?? "—") + event;
    if (a === null || b === null) {
      times += a === null ? " · Before only" : " · After only";
    } else {
      const diff = +(a - b).toFixed(2);
      times += " · " + (diff > 0 ? "+" : "") + measure(diff);
      if (b > 0) times += " (" + percent(b, a) + ")";
      cls = diff === 0 ? "flat" : diff > 0 ? "bad" : "good";
    }
  }
  $(prefix + "Name").textContent = "#" + (i + 1) + "  " + name;
  $(prefix + "Counts").textContent = counts;
  const value = prefix === "tip" ? $("tipTimes") : $("inspDelta");
  value.className = cls;
  value.textContent = times;
  if (prefix === "insp") $("inspFull").textContent = id;
}

function positionSlice(element, slice, amount) {
  element.style.setProperty("--offset", 100 * slice.offset / amount + "%");
  element.style.setProperty("--share", 100 * slice.amount / amount + "%");
}

function pinBars() {
  const bars = $("bars");
  bars.classList.toggle("linked", selectedFamilies.size > 0);
  for (const part of bars.querySelectorAll("button")) {
    const key = part.dataset.segment, group = segments[key];
    const active = pinnedSegments.includes(key);
    part.setAttribute("aria-pressed", active);
    part.replaceChildren();
    for (const i of pinnedCells) {
      const slice = group.parts.get(i);
      if (!slice) continue;
      const marker = document.createElement("i");
      marker.className = "slice";
      marker.dataset.cell = i;
      positionSlice(marker, slice, group.amount);
      part.append(marker);
    }
    part.classList.toggle("dim", !active && selectedFamilies.size > 0 && !part.childElementCount);
    part.classList.toggle("pinned-slice", !active && part.childElementCount > 0);
  }
}

function segmentDetails(key, prefix) {
  const {amount, parts} = segments[key];
  $(prefix + "Name").textContent = segmentLabels[key];
  $(prefix + "Counts").textContent = parts.size + (parts.size === 1 ? " family" : " families");
  const value = prefix === "tip" ? $("tipTimes") : $("inspDelta");
  const good = key === "decrease" || key === "before-only";
  value.className = key === "shared" ? "" : good ? "good" : "bad";
  value.textContent = measure(amount / 100);
  if (prefix === "insp") $("inspFull").textContent = "";
}

function inspect() {
  if (gridHover() !== drawnHover) drawGrid();
  for (const part of $("bars").querySelectorAll("button")) {
    const key = part.dataset.segment, group = segments[key];
    const slice = group.parts.get(hoveredIdx);
    part.classList.toggle("active", hoveredSegment === key);
    part.classList.toggle("preview", !!slice);
    if (slice) positionSlice(part, slice, group.amount);
  }
  // Both panes share one keyboard cursor.
  const focusFirst = !selectedFamilies.size && visibleCount() && panes.some(c => c.matches(":focus-visible"));
  const idx = hoveredIdx >= 0 ? hoveredIdx : focusFirst ? 0 : -1;
  for (const pane of panes) {
    const cursor = pane.nextElementSibling;
    cursor.hidden = idx < 0 || pinnedCells.includes(idx);
    if (cursor.hidden) continue;
    cursor.style.width = cursor.style.height = 100 / gridN + "%";
    cursor.style.left = (idx % gridN) * 100 / gridN + "%";
    cursor.style.top = Math.floor(idx / gridN) * 100 / gridN + "%";
  }
  if (hoveredIdx >= 0) details(hoveredIdx, "tip");
}

function updateHeader() {
  const count = selectedFamilies.size;
  function sum(field) {
    let ticks = null;
    for (const i of selectedFamilies) {
      const ms = rows[i][field];
      if (ms !== null) ticks = (ticks ?? 0) + Math.round(ms * 100);
    }
    return ticks === null ? null : ticks / 100;
  }
  const b = count && DATA.has_before ? sum(2) : DATA[fieldName("before_total")];
  const a = count ? sum(DATA.has_before ? 4 : 2) : DATA[fieldName("after_total")];
  const diff = DATA.has_before && a !== null && b !== null ? +(a - b).toFixed(2) : null;
  selectionTotals = count ? {count, [fieldName("before")]: DATA.has_before ? b : null,
    [fieldName("after")]: a, [fieldName("delta")]: diff} : null;
  $("headerTotal").title = count ? metricNames[metric] + " for selected families"
    : metric === "elf" ? "Object file size" : "Translation unit compile time";
  $("selectionCount").hidden = !count;
  $("selectionCount").textContent = count + " selected";
  $("headerBefore").textContent = quantity(b) + (a === null && b !== null ? suffix() : "");
  $("headerAfter").textContent = measure(a);
  $("overall").textContent = diff !== null && b > 0 ? percent(b, a) : "";
  $("overall").className = !diff ? "flat" : diff < 0 ? "good" : "bad";
}

function updateSelection() {
  tip.hidden = true;
  hoveredIdx = -1;
  hoveredSegment = null;
  // A family can contribute to multiple sections and also be pinned directly.
  selectedFamilies = new Set();
  for (const key of pinnedSegments) {
    for (const i of segments[key].parts.keys()) selectedFamilies.add(i);
  }
  contributorCount = selectedFamilies.size;
  for (const i of pinnedCells) selectedFamilies.add(i);
  updateHeader();
  if (DATA.has_before) pinBars();
  drawGrid();
  inspect();
  const pins = pinnedCells.length + pinnedSegments.length;
  document.querySelector(".legend").hidden = !rows.length || pins > 0;
  $("inspector").hidden = !pins && rows.length > 0;
  if (pins > 1) {
    const labels = pinnedSegments.map(key => segmentLabels[key]);
    labels.push(...pinnedCells.slice(0, 6).map(i => "#" + (i + 1)));
    if (pinnedCells.length > 6) labels.push("+" + (pinnedCells.length - 6));
    $("inspName").textContent = labels.join(" · ");
    const diff = selectionTotals[fieldName("delta")];
    $("inspDelta").className = !diff ? "flat" : diff < 0 ? "good" : "bad";
    $("inspDelta").textContent = diff === null ? "" : (diff > 0 ? "+" : "") + measure(diff);
    $("inspFull").textContent = metricNames[metric];
    $("inspCounts").textContent = selectedFamilies.size + (selectedFamilies.size === 1 ? " family" : " families");
  } else if (pinnedSegments.length) segmentDetails(pinnedSegments[0], "insp");
  else if (pinnedCells.length) details(pinnedCells[0], "insp");
  else if (!rows.length) {
    $("inspName").textContent = "No template events for this metric";
    $("inspDelta").textContent = $("inspFull").textContent = $("inspCounts").textContent = "";
  }
}

function toggle(items, item) {
  return items.includes(item) ? items.filter(value => value !== item) : [...items, item];
}

function pin(item, extend) {
  selectionRange = null;
  if (!extend || item === null) {
    const only = pinnedCells.length + pinnedSegments.length === 1;
    if (only && (pinnedCells[0] === item || pinnedSegments[0] === item)) item = null;
    pinnedCells = [];
    pinnedSegments = [];
  }
  if (typeof item === "number") pinnedCells = toggle(pinnedCells, item);
  if (typeof item === "string") pinnedSegments = toggle(pinnedSegments, item);
  updateSelection();
}

function render() {
  selectionRange = null;
  const focusedPart = document.activeElement.closest("#bars button");
  const column = focusedPart?.parentElement;
  gridN = size === "all" ? Math.max(1, Math.ceil(Math.sqrt(rows.length))) : size;
  $("allBtn").title = "All " + rows.length + " families";
  const symbols = metric === "elf" || metric === "optimizer";
  search.placeholder = symbols ? "Find symbol" : "Find template";
  search.setAttribute("aria-label", search.placeholder);
  updateLayout();
  const visible = rows.slice(0, visibleCount());
  document.querySelector(".plots").hidden = !visible.length;
  if (DATA.has_before) {
    segments = partition(visible);
    pinnedSegments = pinnedSegments.filter(key => segments[key].amount);
    drawTotals(visible);
    setTabStops($("totals"));
  }
  $("beforeOnly").hidden = !visible.some(row => row[4] === null);
  $("afterOnly").hidden = !visible.some(row => row[2] === null);
  updateSelection();
  if (focusedPart) {
    const replacement = column.querySelector(`[data-segment="${focusedPart.dataset.segment}"]`) ?? $("bars").querySelector("button");
    if (replacement) enterZone(replacement);
    else document.querySelector(".matrix .enter").focus();
  }
}

function cellAt(canvas, ev) {
  const rect = canvas.getBoundingClientRect();
  const col = Math.floor((ev.clientX - rect.left) * gridN / rect.width);
  const row = Math.floor((ev.clientY - rect.top) * gridN / rect.height);
  const idx = row * gridN + col;
  return col >= 0 && col < gridN && idx >= 0 && idx < visibleCount() ? idx : -1;
}

const tip = $("tip");
let tipTarget = null;
function previewBar(ev) {
  if (ev.pointerType === "touch") return;
  if (!tip.hidden && tipTarget === ev.target) return showTip(ev);
  tipTarget = ev.target;
  const idx = Number(ev.target.dataset.cell ?? -1);
  const segment = idx >= 0 ? null : ev.target.closest("[data-segment]")?.dataset.segment ?? null;
  if (idx !== hoveredIdx || segment !== hoveredSegment) {
    hoveredIdx = idx;
    hoveredSegment = segment;
    inspect();
  }
  if (idx >= 0) return showTip(ev);
  const column = ev.target.closest(".column");
  if (column) {
    const before = column.id === "beforeBar";
    const side = before ? totals.before : totals.after;
    const label = before ? "Before" : "After";
    if (segment) {
      segmentDetails(segment, "tip");
      // Segment amounts are in hundredths of the current unit.
      const share = segments[segment].amount / side.total;
      $("tipTimes").textContent += " · " + share.toFixed(1) + "% of " + label;
    } else {
      $("tipName").textContent = label;
      $("tipTimes").className = "";
      $("tipTimes").textContent = measure(side.total);
      $("tipCounts").textContent = metricNames[metric];
    }
  } else if (ev.target.closest("#net")) {
    $("tipName").textContent = "After − Before";
    $("tipTimes").className = $("net").className;
    $("tipTimes").textContent = measure(totals.delta);
    $("tipCounts").textContent = visibleCount() + " visible families · " +
      (metric === "nonrec" ? "Inclusive (nested times overlap)" : metricNames[metric]);
  } else {
    tip.hidden = true;
    return;
  }
  showTip(ev);
}
$("totals").onpointermove = previewBar;
$("bars").addEventListener("focusin", ev => {
  if (!ev.target.matches(":focus-visible")) return;
  const box = ev.target.getBoundingClientRect();
  previewBar({target: ev.target, clientX: box.right, clientY: box.top + box.height / 2});
});
function clearBarPreview() {
  tipTarget = null;
  hoveredIdx = -1;
  hoveredSegment = null;
  tip.hidden = true;
  inspect();
}
$("totals").onpointerleave = clearBarPreview;
$("bars").addEventListener("focusout", clearBarPreview);
function hoverCell(ev) {
  if (ev.pointerType === "touch") return;
  const idx = cellAt(ev.currentTarget, ev);
  if (idx !== hoveredIdx) {
    selectionRange = null;
    hoveredIdx = idx;
    inspect();
  }
  if (idx < 0) tip.hidden = true;
  else showTip(ev);
}
function showTip(ev) {
  tip.hidden = false;
  const x = Math.min(innerWidth - tip.offsetWidth - 8, ev.clientX + 14);
  const y = ev.clientY + 16 + tip.offsetHeight > innerHeight
    ? ev.clientY - tip.offsetHeight - 16 : ev.clientY + 16;
  tip.style.left = Math.max(8, x) + "px";
  tip.style.top = Math.max(8, y) + "px";
}
function clearCellPreview() {
  selectionRange = null;
  hoveredIdx = -1;
  tip.hidden = true;
  inspect();
}
for (const pane of panes) {
  pane.addEventListener("focus", inspect);
  pane.addEventListener("pointermove", hoverCell);
  pane.addEventListener("pointerleave", clearCellPreview);
  pane.addEventListener("blur", clearCellPreview);
  pane.addEventListener("keydown", navigateGrid);
  pane.addEventListener("click", ev => {
    const idx = cellAt(pane, ev);
    pin(idx < 0 ? null : idx, ev.shiftKey);
  });
}
// Keep movement keys local to the charts and settings buttons.
function direction(ev) {
  if (ev.ctrlKey || ev.metaKey || ev.altKey || ev.isComposing || ev.defaultPrevented) return;
  return {ArrowLeft: "left", ArrowRight: "right", ArrowUp: "up", ArrowDown: "down",
          h: "left", l: "right", k: "up", j: "down"}[ev.key.length === 1 ? ev.key.toLowerCase() : ev.key];
}

function previewCell(i) {
  tipTarget = null;
  hoveredSegment = null;
  hoveredIdx = i;
  inspect();
  $("cellStatus").textContent = $("tipName").textContent + " · " + $("tipTimes").textContent;
  const pane = panes.includes(document.activeElement) ? document.activeElement : canvas;
  const rect = pane.getBoundingClientRect(), pitch = rect.width / gridN;
  showTip({clientX: rect.left + (i % gridN + .5) * pitch,
           clientY: rect.top + (Math.floor(i / gridN) + .5) * pitch});
}

function selectBlock(from, to) {
  // Rebuild from the original pins so reversing direction shrinks only this block.
  selectionRange ??= {anchor: from, pins: pinnedCells};
  const {anchor, pins} = selectionRange;
  const left = Math.min(anchor % gridN, to % gridN);
  const right = Math.max(anchor % gridN, to % gridN);
  const top = Math.floor(Math.min(anchor, to) / gridN);
  const bottom = Math.floor(Math.max(anchor, to) / gridN);
  const cells = new Set(pins);
  for (let row = top; row <= bottom; row++) {
    for (let col = left; col <= right; col++) {
      const i = row * gridN + col;
      if (i < visibleCount()) cells.add(i);
    }
  }
  cells.delete(to);
  pinnedCells = [...cells, to];
  updateSelection();
}

function navigateGrid(ev) {
  if (!visibleCount() || ev.ctrlKey || ev.metaKey || ev.altKey || ev.isComposing) return;
  const current = hoveredIdx >= 0 ? hoveredIdx : pinnedCells.at(-1) ?? 0;
  if (ev.key === "Enter") {
    ev.preventDefault();
    if (ev.repeat) return;
    pin(current, ev.shiftKey);
    if (!pinnedCells.includes(current)) previewCell(current);
    return;
  }
  const sequential = ev.key === "Tab" && entered === canvas.closest(".zone");
  const dir = direction(ev);
  if (!sequential && !dir) return;
  const step = sequential ? (ev.shiftKey ? -1 : 1)
    : {left: -1, right: 1, up: -gridN, down: gridN}[dir];
  const next = current + step;
  if (next < 0 || next >= visibleCount()) return;
  if (!sequential && ((dir === "left" && current % gridN === 0) ||
                      (dir === "right" && next % gridN === 0))) return;
  ev.preventDefault();
  if (!sequential && ev.shiftKey) {
    selectBlock(current, next);
  } else {
    selectionRange = null;
    previewCell(next);
  }
}

// Keep a single native entry button per section. Inside, ordinary controls use
// browser Tab order, including Tab out of the first and last controls.
let entered = null;
function setTabStops(zone) {
  const active = entered === zone;
  const entry = zone.querySelector(".enter");
  const controls = zone.querySelectorAll("button:not(.enter), input, select");
  entry.disabled = zone === $("totals") && !controls.length;
  entry.tabIndex = active ? -1 : 0;
  for (const control of controls) {
    if (active) control.removeAttribute("tabindex");
    else control.tabIndex = -1;
  }
}
function enterZone(control) {
  // Let focusout restore the previous section before changing the active one.
  control.focus();
  entered = control.closest(".zone");
  setTabStops(entered);
  if (control === canvas) previewCell(pinnedCells.at(-1) ?? 0);
}
function moveButton(ev) {
  const dir = direction(ev);
  if (!dir || ev.shiftKey || !ev.target.matches("button:not(.enter)") || ev.target.closest("#matches")) return;
  // Buttons wrap at narrow widths, and the two stacks can have different heights.
  const vertical = dir === "up" || dir === "down";
  const [start, end] = vertical ? ["top", "bottom"] : ["left", "right"];
  const [low, high] = vertical ? ["left", "right"] : ["top", "bottom"];
  const origin = ev.target.getBoundingClientRect();
  let next, best = Infinity;
  for (const button of ev.currentTarget.querySelectorAll("button:not(.enter)")) {
    if (!button.getClientRects().length || button.closest("#matches")) continue;
    if (vertical && ev.currentTarget === $("totals") && button.parentElement !== ev.target.parentElement) continue;
    const box = button.getBoundingClientRect();
    const gap = dir === "up" || dir === "left" ? origin[start] - box[end] : box[start] - origin[end];
    if (gap < 0) continue;
    const offset = Math.abs(box[low] + box[high] - origin[low] - origin[high]) / 2;
    const score = gap + offset * 2;
    if (score < best) {
      next = button;
      best = score;
    }
  }
  if (!next) return;
  ev.preventDefault();
  next.focus();
}
for (const zone of document.querySelectorAll(".zone")) {
  const entry = zone.querySelector(".enter");
  setTabStops(zone);
  entry.onclick = () => enterZone(zone.querySelector("canvas, button:not(.enter)"));
  zone.addEventListener("keydown", moveButton);
  zone.addEventListener("focusout", ev => {
    if (entered !== zone || (ev.relatedTarget !== entry && zone.contains(ev.relatedTarget))) return;
    entered = null;
    setTabStops(zone);
  });
}
const search = $("search"), results = $("matches");
const groups = document.querySelectorAll("[data-key]");
const themes = [...$("theme").options].map(option => option.value);
const sizes = [8, 12, 16, "all"];

function findTemplates(query) {
  const q = query.trim().toLowerCase();
  const matches = [];
  for (const [i, [name, id]] of rows.entries()) {
    if (name.toLowerCase().includes(q) || id.toLowerCase().includes(q)) matches.push({i, id});
    if (matches.length === 12) break;
  }
  return matches;
}

function showOptions(open) {
  $("settings").hidden = !open;
  $("options").setAttribute("aria-expanded", open);
  if (open) $("settings").scrollIntoView({block: "nearest"});
  else {
    closeSearch();
    showHelp(false);
  }
}
$("options").onclick = () => showOptions($("settings").hidden);
function closeSearch() {
  results.hidden = true;
  search.value = "";
}

search.oninput = () => {
  results.replaceChildren();
  results.hidden = !search.value.trim();
  if (results.hidden) return;
  for (const {i, id} of findTemplates(search.value)) {
    const button = document.createElement("button");
    button.textContent = `#${i + 1}  ${id}`;
    button.onclick = ev => {
      if (ev.shiftKey) apply({select: toggle(pinnedIds(), id), segment: pinnedSegments});
      else apply({select: id});
      showOptions(false);
      canvas.focus();
    };
    results.append(button);
  }
  if (!results.childElementCount) results.textContent = "No matching templates";
};
search.onkeydown = ev => {
  if (results.hidden || ev.isComposing) return;
  if (ev.key === "Enter") results.querySelector("button")?.click();
  if (ev.key === "ArrowDown") results.querySelector("button")?.focus();
};
document.addEventListener("pointerdown", ev => {
  if (!ev.target.closest(".search")) closeSearch();
});
document.addEventListener("click", ev => {
  if (!selectedFamilies.size || !window.getSelection().isCollapsed) return;
  // A click can rebuild its own bar or search result before it bubbles here.
  const interactive = "button, input, select, option, a, [title], .matrix canvas, #net, .column, .search";
  if (!ev.composedPath().some(node => node instanceof Element && node.matches(interactive))) pin(null, false);
});
document.addEventListener("keydown", ev => {
  if (ev.defaultPrevented || ev.isComposing) return;
  if (ev.key === "Escape") {
    if (!$("settings").hidden && (!entered || entered === $("preferences"))) {
      showOptions(false);
      $("options").focus();
      return;
    }
    if (entered) {
      entered.querySelector(".enter").focus();
      return;
    }
    pin(null, false);
    return;
  }
  if (ev.ctrlKey || ev.metaKey || ev.altKey || ev.target.closest("input,select")) return;
  if (ev.key === "/") {
    ev.preventDefault();
    showOptions(true);
    enterZone(search);
  }
  if (ev.key.toLowerCase() === "f") apply({fit: true});
  if (["+", "=", "-"].includes(ev.key)) {
    const next = sizes.indexOf(size) + (ev.key === "-" ? 1 : -1);
    if (sizes[next]) apply({size: sizes[next]});
  }
});

function pinnedIds() {
  return pinnedCells.map(i => rows[i][1]);
}

function selectionList(value) {
  if (value == null) return [];
  const items = Array.isArray(value) ? value : [value];
  if (!items.every(item => typeof item === "string")) throw Error("Expected selection IDs");
  return [...new Set(items)];
}

// UI controls and automation use the same validated state transition.
function apply(action) {
  if (!action || typeof action !== "object" || Array.isArray(action)) throw Error("Expected an action object");
  if ("restore" in action) {
    const saved = action.restore;
    if (Object.keys(action).length !== 1 || saved?.version !== 1 ||
        !["grid", "graph"].includes(saved.view) || typeof saved.theme !== "string")
      throw Error("Expected a standalone BSSan v1 restore action");
    action = {theme: saved.theme};
    if (saved.view === "grid") {
      const {mode, scale, size, selected} = saved;
      if ([mode, scale, size, selected].includes(undefined)) throw Error("Incomplete grid state");
      action = {theme: saved.theme, mode, size, scale, select: saved.selectedIds ?? selected,
                search: saved.search, display: saved.display, layout: saved.layout ?? "combined", rank: saved.rank,
                segment: saved.selectedSegments ?? saved.segment};
    }
  }
  for (const key of Object.keys(action)) {
    if (!["mode", "size", "scale", "display", "layout", "rank", "select", "segment", "search", "theme", "fit"].includes(key))
      throw Error("Unknown action field: " + key);
  }
  const {mode = modeName(), scale = scaleMode,
         theme = $("theme").value, fit = false, size: requested = fit ? "all" : size} = action;
  if (!["inclusive", "self", "optimizer", "elf"].includes(mode)) throw Error("Unknown mode");
  if (["optimizer", "elf"].includes(mode) && !DATA[mode].rows.length)
    throw Error("No measurements for mode: " + mode);
  if (!["area", "linear"].includes(scale)) throw Error("Unknown scale");
  if (!themes.includes(theme)) throw Error("Unknown theme");
  if (!sizes.includes(requested) || typeof fit !== "boolean") throw Error("Invalid grid size or fit");
  if (action.search !== undefined && typeof action.search !== "string") throw Error("Expected search text");

  const nextMetric = mode === "inclusive" ? "nonrec" : mode;
  const {display: nextDisplay = display, layout: nextLayout = layout, rank: nextRank = rank} = action;
  const displays = DATA.has_before ? ["compare", "before", "after"] : ["after"];
  if (nextLayout !== "combined" && !(nextLayout === "split" && DATA.has_before)) throw Error("Unavailable layout");
  if (!displays.includes(nextDisplay)) throw Error("Unavailable display");
  if (nextRank !== "cost" && !(nextRank === "change" && DATA.has_before)) throw Error("Unavailable rank");

  let nextRows = DATA[nextMetric].rows;
  if (nextRank === "change") {
    const delta = ([, , b, , a]) => a === null || b === null ? -1 : Math.abs(a - b);
    nextRows = [...nextRows].sort((a, b) => delta(b) - delta(a));
  }
  const ids = action.select !== undefined ? selectionList(action.select)
    : action.segment != null ? [] : pinnedIds();
  const nextSegments = action.segment !== undefined ? selectionList(action.segment)
    : action.select !== undefined ? [] : pinnedSegments;
  const byId = ids.length ? new Map(nextRows.map((row, i) => [row[1], i])) : null;
  const nextCells = [];
  let nextSize = requested;
  for (const id of ids) {
    const idx = byId.get(id);
    if (idx === undefined) {
      if (action.select != null) throw Error("Unknown template: " + id);
      continue;
    }
    if (requested !== "all" && idx >= requested * requested) {
      if (action.select == null && action.size !== undefined) continue;
      nextSize = "all";
    }
    nextCells.push(idx);
  }

  if (action.segment != null && nextSegments.length) {
    const visible = nextSize === "all" ? nextRows : nextRows.slice(0, nextSize * nextSize);
    const groups = partition(visible);
    for (const key of nextSegments) {
      if (!DATA.has_before || !Object.hasOwn(segmentLabels, key)) throw Error("Unknown bar section");
      if (!groups[key].amount) throw Error("Empty bar section: " + key);
    }
  }

  closeSearch();
  pinnedCells = nextCells;
  pinnedSegments = nextSegments;
  metric = nextMetric;
  size = nextSize;
  scaleMode = scale;
  display = nextDisplay;
  layout = nextLayout;
  rank = nextRank;
  rows = nextRows;
  $("theme").value = document.documentElement.dataset.theme = theme;
  const values = {mode, scale, size, display, layout, rank};
  for (const group of groups) {
    for (const button of group.querySelectorAll("button"))
      button.setAttribute("aria-pressed", String(values[group.dataset.key]) === button.dataset.val);
  }
  render();
  return action;
}

for (const group of groups) {
  for (const button of group.querySelectorAll("button")) {
    const {val} = button.dataset;
    const key = group.dataset.key;
    button.onclick = () => apply({[key]: key === "size" && val !== "all" ? Number(val) : val});
  }
}
$("theme").onchange = ev => apply({theme: ev.target.value});
function showHelp(open) {
  $("hint").hidden = !open;
  $("help").setAttribute("aria-expanded", open);
  if (open) $("hint").scrollIntoView({block: "nearest"});
}
$("help").onclick = () => showHelp($("hint").hidden);
function templateAt([name, id, b, bc, a, ac], i) {
  const measurement = (value, count) => value === null ? null : {[unit()]: value, count};
  return {
    ...(pinnedSegments.length && {[fieldName("contribution")]: pinnedSegments.reduce(
      (sum, key) => sum + (segments[key].parts.get(i)?.amount ?? 0), 0) / 100}),
    ...(selectionTotals && {selected: selectedFamilies.has(i)}),
    id, name, rank: i + 1, before: measurement(b, bc),
    ...(DATA.has_before && {
      after: measurement(a, ac),
      [fieldName("delta")]: b === null || a === null ? null : +(a - b).toFixed(2)
    })
  };
}
function exportTotals() {
  const side = values => Object.fromEntries(Object.entries(values).map(([k, v]) => [fieldName(k), v]));
  return {before: side(totals.before), after: side(totals.after), [fieldName("delta")]: totals.delta};
}
function observe() {
  const last = pinnedCells.at(-1);
  return {
    version: 1, view: "grid", layout: split ? "split" : "combined", display, rank, mode: modeName(), unit: unit(), size, scale: scaleMode,
    theme: $("theme").value, shown: visibleCount(), total: rows.length,
    ...(DATA.has_before && {totals: exportTotals(), segment: pinnedSegments.at(-1) ?? null}),
    ...(pinnedSegments.length && {contributors: contributorCount}),
    ...(selectionTotals && {selection: {...selectionTotals}}),
    selected: rows[last]?.[1] ?? null,
    ...(pinnedCells.length > 1 && {selectedIds: pinnedIds()}),
    ...(pinnedSegments.length > 1 && {selectedSegments: [...pinnedSegments]}),
    ...(pinnedCells.length && {template: templateAt(rows[last], last)})
  };
}
async function step(action = {}) {
  action = apply(action);
  await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
  const state = observe();
  if (action.search !== undefined) {
    state.search = action.search;
    state.matches = findTemplates(action.search).map(match => match.id);
  }
  return state;
}
function exportView() {
  return {
    schema_version: 1, state: observe(),
    source: {
      tu: DATA.tu, before: DATA.has_before ? DATA.before_label : DATA.after_label,
      [fieldName("before_total")]: DATA[fieldName("before_total")],
      ...(DATA.has_before && {after: DATA.after_label, [fieldName("after_total")]: DATA[fieldName("after_total")]})
    },
    templates: rows.slice(0, visibleCount()).map(templateAt)
  };
}
window.bssanView = window.bssanGrid = Object.freeze({version: 1, observe, step, exportView});
window.addEventListener("resize", () => {
  updateLayout();
  drawGrid();
});
apply({});
"""
