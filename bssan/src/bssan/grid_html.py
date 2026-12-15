#!/usr/bin/env python3
"""
Standalone interactive HTML5 <canvas> Template Cost Square-Grid visualizer for BSSan.

Compare, Before and After share a single layout and scale. Tinted cells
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


def _extract_family_map(
    trace_result: dict[str, Any],
    *,
    key: str,
    ms_field: str,
    cnt_field: str,
) -> dict[tuple[str, str], tuple[int, float]]:
    tr = trace_result.get("time_trace") or {}
    items = tr.get(key) or []
    out: dict[tuple[str, str], tuple[int, float]] = {}
    for row in items:
        if not isinstance(row, dict):
            continue
        fam = str(row.get("full_family") or row.get("family") or "").strip()
        if not fam:
            continue
        ms = float(row.get(ms_field) or 0.0)
        cnt = int(row.get(cnt_field) or row.get("count") or 0)
        family_key = (str(row.get("kind") or ""), fam)
        prev_cnt, prev_ms = out.get(family_key, (0, 0.0))
        out[family_key] = (prev_cnt + cnt, round(prev_ms + ms, 2))
    return out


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

    def _mode_data(key: str, ms_field: str, cnt_field: str) -> dict[str, Any]:
        b_map = _extract_family_map(base, key=key, ms_field=ms_field, cnt_field=cnt_field)
        a_map = _extract_family_map(
            after_result, key=key, ms_field=ms_field, cnt_field=cnt_field
        )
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

    def _total_ms(res: dict[str, Any]) -> float:
        tr = res.get("time_trace") or {}
        totals = tr.get("totals_ms") or {}
        val = float(totals.get("ExecuteCompiler") or 0.0)
        if val <= 0.0:
            val = float(res.get("wall_s") or 0.0) * 1000.0
        return round(val, 1)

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
        "self": _mode_data("top_families_by_self_time", "self_ms", "count"),
        "nonrec": _mode_data("top_families_by_inclusive_time", "inclusive_ms", "total_count"),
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
  <div class="plots">
    <figure id="totals" class="paired" aria-label="Sum of visible template times">
      <figcaption id="net"></figcaption>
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
    <div class="matrix">
      <canvas id="grid" tabindex="0" aria-label="Template cost grid" aria-describedby="hint"></canvas>
      <i hidden></i>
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
  <div class="controls">
    <div class="seg" role="group" aria-label="Time" data-key="mode">
      <button data-val="self" title="Time spent in the template itself">Self</button>
      <button data-val="inclusive" title="Include nested instantiations">Inclusive</button>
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
    <button id="options" title="View options and trace details" aria-label="View options and trace details" aria-controls="settings" aria-expanded="false">
      <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 7h3m6 0h9M3 17h9m6 0h3"/><circle cx="9" cy="7" r="3"/><circle cx="15" cy="17" r="3"/></svg>
    </button>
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
        <button data-val="change" title="Rank by absolute change in ms for families measured in both traces">Change</button>
      </div>
    </div>
    <div class="summary">
      <div class="refs">
        <svg aria-hidden="true" viewBox="0 0 16 16"><circle cx="4" cy="12" r="2"/><circle cx="12" cy="4" r="2"/><path d="M4 10V1m8 5c0 4-8 1-8 5"/></svg>
        <span class="paired" title="{before}">{before}</span><b class="paired">→</b>
        <span title="{after}">{after}</span>
      </div>
      <div class="total" title="Translation unit compile time">
        <span class="paired">{payload["before_total_ms"]:,.1f} <b>→</b></span>
        {payload["after_total_ms"]:,.1f} ms <span id="overall"></span>
      </div>
    </div>
    <footer>
      <h1 title="{tu}">{tu}</h1>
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
      <div>Each square is one template family. Area or side length tracks time.</div>
      <div class="paired">In Compare, the center shows shared cost and the frame shows the difference.
        A tinted cell means only one trace reported the family.</div>
      <div class="paired">Bars sum the visible families. Inclusive times can overlap.
        Click a section to highlight its families, or a square to see its share of each bar.</div>
      <div>Click to pin and copy CLI command · Arrows to move · / to find · + and − to resize · F for all · Esc to clear</div>
    </aside>
  </section>
</main>
<div id="tip" hidden>
  <strong id="tipName"></strong>
  <div id="tipTimes"></div>
  <div id="tipCounts"></div>
</div>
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
  --before-only: color-mix(in srgb, var(--green) 12%, var(--field));
  --after-only: color-mix(in srgb, var(--red) 12%, var(--field));
  --mono: var(--font-mono, "JetBrains Mono", "SFMono-Regular", Consolas, "Liberation Mono", monospace);
  --sans: var(--font-sans, -apple-system, BlinkMacSystemFont, "Segoe UI", Arial, sans-serif);
}
* { box-sizing: border-box; }
[hidden], .single .paired, main:not([data-display="compare"]) .diff { display: none !important; }
body { margin: 0; background: var(--sheet); color: var(--ink); font: 13px/1.5 var(--sans); }
main {
  --side: clamp(360px, 100vh - 154px, 680px);
  --gap: clamp(8px, 1.6vw, 18px);
  width: min(100% - 32px, 680px);
  margin: 18px auto;
}
.comparison { width: min(100% - 32px, max(620px, var(--side) * 1.25 + var(--gap))); }
footer, .search, .summary, .refs, .controls, .views, .seg, .legend, .legend span, .detail {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}
h1, .refs span { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
h1 { margin: 0 auto 0 0; font: 13px var(--mono); color: var(--soft); }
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
.summary { font: 12px/1.5 var(--mono); padding: 10px 0; }
.refs { color: var(--purple); }
.total { color: var(--amber); white-space: nowrap; }
b { color: var(--soft); font-weight: normal; }
#overall { margin-left: 6px; }
.good { color: var(--green); }
.bad { color: var(--red); }
.flat { color: var(--soft); }
#options { color: var(--soft); width: 32px; height: 32px; display: grid; place-items: center; flex: none; }
#options svg { width: 20px; height: 20px; }
#settings { margin-top: 12px; }
.seg { gap: 1px; color: var(--soft); font-size: 12px; }
.seg button { padding: 5px 10px; white-space: nowrap; }
.seg button[aria-pressed=true] { color: var(--blue); }
.controls .seg { padding: 3px; border: 1px solid var(--line); background: var(--field); border-radius: 6px; }
.controls button { border-radius: 4px; }
.controls button[aria-pressed=true], #options[aria-expanded=true] { background: var(--tint); color: var(--ink); }
.views { border-block: 1px solid var(--line); }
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
.matrix { position: relative; min-width: 0; }
#totals {
  position: relative;
  margin: 0;
  min-width: 0;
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
  flex-direction: column-reverse;
  background: color-mix(in srgb, var(--line) 32%, var(--field));
}
.stack button { position: relative; background: var(--blue); }
.stack button + button { box-shadow: 0 -1px var(--field); }
.stack button:focus-visible, .stack .active { z-index: 1; outline: 2px solid var(--amber); }
.stack .dim::before, .stack .pinned-slice::before, .stack .contributor::after {
  content: "";
  position: absolute;
  pointer-events: none;
}
.stack .dim::before { inset: 0; background: var(--field); opacity: .78; }
.stack .pinned-slice::before {
  inset: 0;
  background: linear-gradient(to top, var(--field) var(--start), transparent var(--start) var(--end), var(--field) var(--end));
  opacity: .47;
}
.stack .contributor::after {
  inset-inline: 0;
  bottom: min(var(--offset), max(0px, 100% - 1px));
  height: max(1px, var(--share));
  /* The border consumes the fill of a subpixel slice, leaving one line. */
  box-shadow: inset 0 0 0 1px var(--amber);
  z-index: 1;
}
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
.matrix i { position: absolute; pointer-events: none; outline: 2px solid var(--amber); outline-offset: -2px; }
canvas { display: block; width: 100%; aspect-ratio: 1; cursor: crosshair; }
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
  .refs { max-width: 100%; }
}
@media (max-width: 600px) {
  footer { flex-wrap: wrap; gap: 6px; }
  h1 { flex-basis: 100%; }
  .search { flex: 1; }
  #matches { left: 0; width: calc(100vw - 26px); }
  .controls { flex-wrap: wrap; justify-content: center; gap: 6px; }
  .controls button { padding-inline: 8px; }
  .controls [data-key=size] { order: 1; }
  .controls .seg { padding: 2px; }
  #options { order: 2; }
  .views { flex-wrap: wrap; gap: 2px; }
  .views button { padding-inline: 5px; }
  .views svg { display: none; }
  .legend { gap: 6px 10px; font-size: 11px; white-space: nowrap; }
}
@media (max-width: 460px) {
  .legend { max-width: 285px; margin: auto; }
}
"""


_GRID_JS = """\
const $ = id => document.getElementById(id);
const canvas = $("grid");
let metric = "nonrec";
if (!DATA.nonrec.rows.length && DATA.self.rows.length) metric = "self";
let scaleMode = "area";
let size = 12;
let gridN = 12;
let hoveredIdx = -1;
let pinnedIdx = -1;
let hoveredSegment = null;
let pinnedSegment = null;
let drawnSegment = null;
let drawnHover = null;

let rows = DATA[metric].rows;
let display = DATA.has_before ? "compare" : "after";
let rank = "cost";

function visibleCount() {
  return Math.min(gridN * gridN, rows.length);
}

function scaleFrac(val, maxVal) {
  const ratio = Math.min(1, val / maxVal);
  return scaleMode === "area" ? Math.sqrt(ratio) : ratio;
}

function drawGrid() {
  drawnSegment = pinnedSegment;
  drawnHover = hoveredSegment;
  const contributors = segments[drawnSegment]?.parts;
  canvas.hidden = !rows.length;
  if (canvas.hidden) return;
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

  // Keep the same units across orderings and views, even if the peak is offscreen.
  const maxCost = rows.reduce((peak, row) => Math.max(peak, row[2] ?? 0, row[4] ?? 0), 1e-6);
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
  const tint = drawnSegment === "decrease" ? beforeOnly
    : drawnSegment === "increase" ? afterOnly : color("tint");
  for (let i = 0; i < visibleCount(); i++) {
    const col = i % gridN, row = Math.floor(i / gridN);
    const x = (col + 0.5) * pitch, y = (row + 0.5) * pitch;
    const [, , b, , a] = rows[i];
    const matched = contributors?.has(i);
    const opacity = contributors && !matched ? .16 : 1;
    ctx.globalAlpha = opacity;
    const oneSided = display === "compare" && (a === null || b === null);
    if (matched || oneSided) {
      const left = edge(col) + (col ? rule : 0), top = edge(row) + (row ? rule : 0);
      ctx.fillStyle = tint;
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
    if (display !== "compare") {
      const value = display === "before" ? b : a;
      square(value, blue(value));
    } else if (oneSided) {
      square(a ?? b, a === null ? saved : growth);
    } else {
      const shared = Math.min(b, a);
      if (a !== b) square(Math.max(b, a), a < b ? saved : growth);
      square(shared, blue(shared));
    }
  }
  // Keep the preview inside each matching cell so neighbors don't inherit its border.
  if (hoveredSegment && hoveredSegment !== pinnedSegment) {
    ctx.globalAlpha = pitch < 24 ? .4 : .6;
    ctx.strokeStyle = hoveredSegment === "shared" ? cost
      : hoveredSegment === "decrease" || hoveredSegment === "before-only" ? saved : growth;
    ctx.lineWidth = rule;
    const inset = 1.5 * rule;
    ctx.beginPath();
    for (const i of segments[hoveredSegment].parts.keys()) {
      const col = i % gridN, row = Math.floor(i / gridN);
      ctx.rect(edge(col) + inset, edge(row) + inset,
               edge(col + 1) - edge(col) - 2 * rule, edge(row + 1) - edge(row) - 2 * rule);
    }
    ctx.stroke();
  }
}

function time(ms) {
  return ms === null ? "—" : ms.toLocaleString("en-US", {minimumFractionDigits: 1, maximumFractionDigits: 2});
}
function percent(b, a) {
  return (a > b ? "+" : "") + ((a / b - 1) * 100).toFixed(1) + "%";
}

const segmentLabels = {
  shared: "Shared", decrease: "Decrease", increase: "Increase",
  "before-only": "Before only", "after-only": "After only"
};
let segments = {};

// Allocate each family's slice in grid order, in hundredths of a millisecond.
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

function sumTimes(visible) {
  function summary(field, change, only) {
    const shared = segments.shared.amount;
    const changed = segments[change].amount;
    const unmatched = segments[only].amount;
    return {
      total_ms: visible.some(row => row[field] !== null) ? (shared + changed + unmatched) / 100 : null,
      shared_ms: shared / 100, changed_ms: changed / 100, only_ms: unmatched / 100
    };
  }
  const b = summary(2, "decrease", "before-only"), a = summary(4, "increase", "after-only");
  const diff = a.total_ms === null || b.total_ms === null ? null : +(a.total_ms - b.total_ms).toFixed(2);
  return {before: b, after: a, delta_ms: diff};
}

function compactTime(ms) {
  if (ms === null) return "—";
  const value = Math.abs(ms);
  const seconds = value >= 1000;
  const n = +(seconds ? value / 1000 : value).toPrecision(3);
  return (ms < 0 ? "−" : "") + n + (seconds ? "s" : "ms");
}

let totals;
function drawTotals(visible) {
  totals = sumTimes(visible);
  const {before, after, delta_ms: diff} = totals;
  const peak = Math.max(before.total_ms, after.total_ms);
  const net = $("net");
  net.textContent = (diff > 0 ? "+" : "") + compactTime(diff);
  net.className = !diff ? "flat" : diff > 0 ? "bad" : "good";
  if (diff !== null && before.total_ms > 0) {
    const pct = document.createElement("small");
    pct.textContent = percent(before.total_ms, after.total_ms);
    net.append(pct);
  }
  for (const [id, side, label] of [["beforeBar", before, "Before"], ["afterBar", after, "After"]]) {
    const column = $(id);
    const stack = column.querySelector(".stack");
    stack.replaceChildren();
    column.setAttribute("aria-label", label + " · " + time(side.total_ms) + " ms");
    column.querySelector("strong").textContent = compactTime(side.total_ms);
    const change = side === before ? "decrease" : "increase";
    const only = side === before ? "before-only" : "after-only";
    for (const [key, section] of [["shared", "shared"], ["changed", change], ["only", only]]) {
      const ms = side[key + "_ms"];
      if (!ms) continue;
      const part = document.createElement("button");
      part.className = key;
      part.dataset.segment = section;
      part.style.height = 100 * ms / peak + "%";
      part.setAttribute("aria-label", label + " · " + segmentLabels[section] + " · " + time(ms) + " ms");
      part.onclick = () => {
        pinnedSegment = pinnedSegment === section ? null : section;
        pinnedIdx = -1;
        hoveredSegment = null;
        tip.hidden = true;
        inspect();
        if (pinnedSegment) copySelection();
      };
      stack.append(part);
    }
  }
}

function details(i, prefix) {
  const [name, id, b, bc, a, ac] = rows[i];
  let times = time(b) + " ms";
  let counts = bc + " instantiations";
  let cls = "";
  if (DATA.has_before) {
    times = time(b) + " → " + time(a) + " ms";
    counts = (bc ?? "—") + " → " + (ac ?? "—") + " instantiations";
    if (a === null || b === null) {
      times += a === null ? " · Before only" : " · After only";
    } else {
      const diff = +(a - b).toFixed(2);
      times += " · " + (diff > 0 ? "+" : "") + time(diff) + " ms";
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

function linkBars(idx, active) {
  const bars = $("bars");
  bars.classList.toggle("linked", pinnedIdx >= 0 || !!pinnedSegment);
  for (const part of bars.querySelectorAll("button")) {
    const key = part.dataset.segment;
    const group = segments[key];
    const slice = group.parts.get(idx);
    const pinnedSlice = group.parts.get(pinnedIdx);
    part.setAttribute("aria-pressed", pinnedSegment === key);
    part.classList.toggle("active", active === key);
    part.classList.toggle("dim", pinnedSegment ? pinnedSegment !== key : pinnedIdx >= 0 && !pinnedSlice);
    part.classList.toggle("pinned-slice", !!pinnedSlice);
    if (pinnedSlice) {
      part.style.setProperty("--start", 100 * pinnedSlice.offset / group.amount + "%");
      part.style.setProperty("--end", 100 * (pinnedSlice.offset + pinnedSlice.amount) / group.amount + "%");
    }
    part.classList.toggle("contributor", !!slice);
    if (slice) {
      part.style.setProperty("--offset", 100 * slice.offset / group.amount + "%");
      part.style.setProperty("--share", 100 * slice.amount / group.amount + "%");
    }
  }
}

function segmentDetails(key, prefix) {
  const {amount, parts} = segments[key];
  $(prefix + "Name").textContent = segmentLabels[key];
  $(prefix + "Counts").textContent = parts.size + (parts.size === 1 ? " family" : " families");
  const value = prefix === "tip" ? $("tipTimes") : $("inspDelta");
  const good = key === "decrease" || key === "before-only";
  value.className = key === "shared" ? "" : good ? "good" : "bad";
  value.textContent = time(amount / 100) + " ms";
  if (prefix === "insp") $("inspFull").textContent = "";
}

function inspect() {
  const active = hoveredSegment ?? pinnedSegment;
  const idx = hoveredSegment ? -1 : hoveredIdx >= 0 ? hoveredIdx : pinnedIdx;
  if (pinnedSegment !== drawnSegment || hoveredSegment !== drawnHover) drawGrid();
  if (DATA.has_before) linkBars(idx, active);
  const cursor = canvas.nextElementSibling;
  cursor.hidden = idx < 0;
  if (idx >= 0) {
    cursor.style.width = cursor.style.height = 100 / gridN + "%";
    cursor.style.left = (idx % gridN) * 100 / gridN + "%";
    cursor.style.top = Math.floor(idx / gridN) * 100 / gridN + "%";
  }
  if (hoveredIdx >= 0) details(hoveredIdx, "tip");
  const hasPin = pinnedIdx >= 0 || pinnedSegment !== null;
  document.querySelector(".legend").hidden = !rows.length || hasPin;
  $("inspector").hidden = !hasPin && rows.length > 0;
  if (pinnedSegment) segmentDetails(pinnedSegment, "insp");
  if (pinnedIdx >= 0) details(pinnedIdx, "insp");
  if (!rows.length) {
    $("inspName").textContent = "No template events for this metric";
    $("inspDelta").textContent = $("inspFull").textContent = $("inspCounts").textContent = "";
  }
}

function render() {
  tip.hidden = true;
  hoveredIdx = -1;
  gridN = size === "all" ? Math.max(1, Math.ceil(Math.sqrt(rows.length))) : size;
  $("allBtn").title = "All " + rows.length + " templates";
  const visible = rows.slice(0, visibleCount());
  document.querySelector(".plots").hidden = !visible.length;
  if (DATA.has_before) {
    segments = partition(visible);
    if (!segments[pinnedSegment]?.amount) pinnedSegment = null;
    hoveredSegment = null;
    drawTotals(visible);
  }
  $("beforeOnly").hidden = !visible.some(row => row[4] === null);
  $("afterOnly").hidden = !visible.some(row => row[2] === null);
  $("costLabel").textContent = display === "compare" ? "Shared" : !DATA.has_before ? "Cost" : display === "before" ? "Before" : "After";
  document.querySelector("main").dataset.display = display;
  drawGrid();
  inspect();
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
$("totals").onpointermove = ev => {
  if (ev.pointerType === "touch") return;
  if (!tip.hidden && tipTarget === ev.target) return showTip(ev);
  tipTarget = ev.target;
  const segment = ev.target.closest("[data-segment]")?.dataset.segment ?? null;
  if (segment !== hoveredSegment) {
    hoveredSegment = segment;
    inspect();
  }
  const column = ev.target.closest(".column");
  if (column) {
    const before = column.id === "beforeBar";
    const side = before ? totals.before : totals.after;
    const label = before ? "Before" : "After";
    if (segment) {
      segmentDetails(segment, "tip");
      // Segment amounts are in hundredths of a millisecond.
      const share = segments[segment].amount / side.total_ms;
      $("tipTimes").textContent += " · " + share.toFixed(1) + "% of " + label;
    } else {
      $("tipName").textContent = label;
      $("tipTimes").className = "";
      $("tipTimes").textContent = time(side.total_ms) + " ms";
      $("tipCounts").textContent = metric === "self" ? "Self time" : "Inclusive time";
    }
  } else if (ev.target.closest("#net")) {
    $("tipName").textContent = "After − Before";
    $("tipTimes").className = $("net").className;
    $("tipTimes").textContent = time(totals.delta_ms) + " ms";
    $("tipCounts").textContent = visibleCount() + " visible families · " +
      (metric === "self" ? "Self" : "Inclusive (nested times overlap)");
  } else {
    tip.hidden = true;
    return;
  }
  showTip(ev);
};
$("totals").onpointerleave = () => {
  tipTarget = null;
  hoveredSegment = null;
  tip.hidden = true;
  inspect();
};
canvas.addEventListener("pointermove", ev => {
  if (ev.pointerType === "touch") return;
  const idx = cellAt(canvas, ev);
  if (idx !== hoveredIdx) {
    hoveredIdx = idx;
    inspect();
  }
  if (idx < 0) tip.hidden = true;
  else showTip(ev);
});
function showTip(ev) {
  tip.hidden = false;
  const x = Math.min(innerWidth - tip.offsetWidth - 8, ev.clientX + 14);
  const y = ev.clientY + 16 + tip.offsetHeight > innerHeight
    ? ev.clientY - tip.offsetHeight - 16 : ev.clientY + 16;
  tip.style.left = Math.max(8, x) + "px";
  tip.style.top = Math.max(8, y) + "px";
}
canvas.addEventListener("pointerleave", () => {
  hoveredIdx = -1;
  tip.hidden = true;
  inspect();
});
canvas.addEventListener("click", ev => {
  const idx = cellAt(canvas, ev);
  hoveredIdx = -1;
  tip.hidden = true;
  pinnedSegment = null;
  pinnedIdx = idx === pinnedIdx ? -1 : idx;
  inspect();
  if (pinnedIdx >= 0) copySelection();
});
canvas.addEventListener("keydown", ev => {
  const steps = {ArrowLeft: -1, ArrowRight: 1, ArrowUp: -gridN, ArrowDown: gridN};
  if (!(ev.key in steps) || !visibleCount()) return;
  ev.preventDefault();
  tip.hidden = true;
  hoveredIdx = -1;
  pinnedSegment = null;
  pinnedIdx = pinnedIdx < 0 ? 0 : Math.max(0, Math.min(visibleCount() - 1, pinnedIdx + steps[ev.key]));
  inspect();
});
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
    button.onclick = () => {
      apply({select: id});
      showOptions(false);
      canvas.focus();
      copySelection();
    };
    results.append(button);
  }
  if (!results.childElementCount) results.textContent = "No matching templates";
};
search.onkeydown = ev => {
  if (results.hidden) return;
  if (ev.key === "Enter") results.querySelector("button")?.click();
  if (ev.key === "ArrowDown") results.querySelector("button")?.focus();
};
document.addEventListener("pointerdown", ev => {
  if (!ev.target.closest(".search")) closeSearch();
});
document.addEventListener("keydown", ev => {
  if (ev.key === "Escape") {
    if (!$("settings").hidden) {
      showOptions(false);
      $("options").focus();
      return;
    }
    pinnedIdx = hoveredIdx = -1;
    pinnedSegment = hoveredSegment = null;
    tip.hidden = true;
    inspect();
    return;
  }
  if (ev.ctrlKey || ev.metaKey || ev.altKey || ev.target.closest("input,select")) return;
  if (ev.key === "/") {
    ev.preventDefault();
    showOptions(true);
    search.focus();
  }
  if (ev.key.toLowerCase() === "f") apply({fit: true});
  if (["+", "=", "-"].includes(ev.key)) {
    const next = sizes.indexOf(size) + (ev.key === "-" ? 1 : -1);
    if (sizes[next]) apply({size: sizes[next]});
  }
});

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
      action = {theme: saved.theme, mode, size, scale, select: selected, search: saved.search,
                display: saved.display, rank: saved.rank, segment: saved.segment};
    }
  }
  for (const key of Object.keys(action)) {
    if (!["mode", "size", "scale", "display", "rank", "select", "segment", "search", "theme", "fit"].includes(key))
      throw Error("Unknown action field: " + key);
  }
  const {mode = metric === "self" ? "self" : "inclusive", scale = scaleMode,
         theme = $("theme").value, fit = false, size: requested = fit ? "all" : size} = action;
  if (!["inclusive", "self"].includes(mode)) throw Error("Unknown mode");
  if (!["area", "linear"].includes(scale)) throw Error("Unknown scale");
  if (!themes.includes(theme)) throw Error("Unknown theme");
  if (!sizes.includes(requested) || typeof fit !== "boolean") throw Error("Invalid grid size or fit");
  if (action.search !== undefined && typeof action.search !== "string") throw Error("Expected search text");

  const nextMetric = mode === "self" ? "self" : "nonrec";
  const {display: nextDisplay = display, rank: nextRank = rank} = action;
  const displays = DATA.has_before ? ["compare", "before", "after"] : ["after"];
  if (!displays.includes(nextDisplay)) throw Error("Unavailable display");
  if (nextRank !== "cost" && !(nextRank === "change" && DATA.has_before)) throw Error("Unavailable rank");

  let nextRows = DATA[nextMetric].rows;
  if (nextRank === "change") {
    const delta = ([, , b, , a]) => a === null || b === null ? -1 : Math.abs(a - b);
    nextRows = [...nextRows].sort((a, b) => delta(b) - delta(a));
  }
  if (action.segment != null && (!DATA.has_before ||
      typeof action.segment !== "string" || !Object.hasOwn(segmentLabels, action.segment)))
    throw Error("Unknown bar section");
  if (action.segment != null && action.select != null) throw Error("Select a template or a bar section");
  const {select = action.segment != null ? null : rows[pinnedIdx]?.[1] ?? null} = action;
  const {segment = action.select !== undefined ? null : pinnedSegment} = action;
  let idx = select === null ? -1 : nextRows.findIndex(row => row[1] === select);
  if (action.select != null && idx < 0) throw Error("Unknown template: " + select);
  let nextSize = requested;
  if (requested !== "all" && idx >= requested * requested) {
    if (action.select != null || action.size === undefined) nextSize = "all";
    else idx = -1;
  }

  if (action.segment != null) {
    const visible = nextSize === "all" ? nextRows : nextRows.slice(0, nextSize * nextSize);
    if (!partition(visible)[segment].amount) throw Error("Empty bar section: " + segment);
  }

  closeSearch();
  hoveredIdx = -1;
  pinnedIdx = idx;
  pinnedSegment = segment;
  metric = nextMetric;
  size = nextSize;
  scaleMode = scale;
  display = nextDisplay;
  rank = nextRank;
  rows = nextRows;
  $("theme").value = document.documentElement.dataset.theme = theme;
  const values = {mode, scale, size, display, rank};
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
if (DATA.has_before && DATA.before_total_ms > 0) {
  const b = DATA.before_total_ms, a = DATA.after_total_ms;
  $("overall").textContent = percent(b, a);
  $("overall").className = a === b ? "flat" : a < b ? "good" : "bad";
}

function templateAt([name, id, b, bc, a, ac], i) {
  return {
    ...(pinnedSegment && {contribution_ms: (segments[pinnedSegment].parts.get(i)?.amount ?? 0) / 100}),
    id, name, rank: i + 1, before: b === null ? null : {ms: b, count: bc},
    ...(DATA.has_before && {
      after: a === null ? null : {ms: a, count: ac},
      delta_ms: b === null || a === null ? null : +(a - b).toFixed(2)
    })
  };
}
function observe() {
  return {
    version: 1, view: "grid", display, rank, mode: metric === "self" ? "self" : "inclusive", size, scale: scaleMode,
    theme: $("theme").value, shown: visibleCount(), total: rows.length,
    ...(DATA.has_before && {totals, segment: pinnedSegment}),
    ...(pinnedSegment && {contributors: segments[pinnedSegment].parts.size}),
    selected: rows[pinnedIdx]?.[1] ?? null,
    ...(pinnedIdx >= 0 && {template: templateAt(rows[pinnedIdx], pinnedIdx)})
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
      before_total_ms: DATA.before_total_ms,
      ...(DATA.has_before && {after: DATA.after_label, after_total_ms: DATA.after_total_ms})
    },
    templates: rows.slice(0, visibleCount()).map(templateAt)
  };
}
window.bssanView = window.bssanGrid = Object.freeze({version: 1, observe, step, exportView});
window.addEventListener("resize", render);
apply({});
"""
