#!/usr/bin/env python3
"""
Standalone interactive HTML5 <canvas> Template Cost Square-Grid visualizer for BSSan.

Renders side-by-side locked-order Before vs After square grids:
  - Sorted descending by Before compile time (top-left = #1 biggest = 100% size & opacity).
  - After keeps the exact same (row, col) grid slots regardless of rank changes.
  - Inner unchanged square preserves the exact opaque neutral gray of Before (zero green/red bleed).
  - Emerald green outer frame highlights saved/eliminated cost; crimson red outer frame highlights growth.
  - Interactive paired hover & click-to-pin tooltips with Self / Inclusive, Area (√) / Linear, and grid size toggles.

Zero external dependencies; zero workbench coupling.
"""

from __future__ import annotations

import json
import re
from typing import Any

SCHEMA_VERSION = 1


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
    s = s.replace("<...>", "").replace("(...)", "")
    return s.strip() or (raw or "<unknown>")


def _extract_family_map(
    trace_result: dict[str, Any],
    *,
    key: str,
    ms_field: str,
    cnt_field: str,
) -> dict[str, tuple[int, float]]:
    tr = trace_result.get("time_trace") or {}
    items = tr.get(key) or []
    out: dict[str, tuple[int, float]] = {}
    for row in items:
        if not isinstance(row, dict):
            continue
        fam = str(row.get("family") or "").strip()
        if not fam:
            continue
        ms = float(row.get(ms_field) or 0.0)
        cnt = int(row.get(cnt_field) or row.get("count") or 0)
        prev_cnt, prev_ms = out.get(fam, (0, 0.0))
        out[fam] = (prev_cnt + cnt, round(prev_ms + ms, 2))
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
        rows = []
        for full, (bc, bm) in sorted(b_map.items(), key=lambda kv: (-kv[1][1], kv[0])):
            ac, am = a_map.get(full, (0, 0.0)) if has_before else (bc, bm)
            rows.append([_short_tpl_name(full), full, round(bm, 2), int(bc), round(am, 2), int(ac)])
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
    tu_esc = (
        payload["tu"]
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )
    b_esc = (
        payload["before_label"]
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )
    a_esc = (
        payload["after_label"]
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )
    n_total = max(len(payload["nonrec"]["rows"]), len(payload["self"]["rows"]), 1)

    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<title>BSSan Template Cost Grid · {tu_esc}</title>
<style>
  *, *::before, *::after {{ box-sizing: border-box; }}
  html, body {{
    margin: 0;
    padding: 0;
    font-family: var(--font-sans, -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif);
    color: var(--foreground, #e6edf3);
    -webkit-font-smoothing: antialiased;
  }}
  .wrap {{
    width: 100%;
    max-width: 728px;
    margin: 0 auto;
    user-select: none;
  }}
  .topbar {{
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    margin-bottom: 10px;
  }}
  .title-block {{
    display: flex;
    align-items: baseline;
    gap: 8px;
    flex-wrap: wrap;
  }}
  .title {{
    font-size: 13px;
    font-weight: 600;
    letter-spacing: -0.01em;
  }}
  .pill {{
    font-family: var(--font-mono, ui-monospace, SFMono-Regular, Menlo, monospace);
    font-size: 11px;
    font-weight: 600;
    padding: 2px 7px;
    border-radius: 999px;
    background: rgba(22, 163, 74, 0.16);
    color: #22c55e;
    border: 1px solid rgba(34, 197, 94, 0.35);
  }}
  .pill.bad {{
    background: rgba(220, 38, 38, 0.16);
    color: #ef4444;
    border-color: rgba(239, 68, 68, 0.35);
  }}
  .controls {{
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 6px;
  }}
  .seg {{
    display: inline-flex;
    border: 1px solid var(--border, rgba(148,163,184,0.28));
    border-radius: 6px;
    overflow: hidden;
    background: var(--secondary, rgba(148,163,184,0.08));
  }}
  .seg button {{
    appearance: none;
    border: 0;
    background: transparent;
    color: var(--muted-foreground, #94a3b8);
    font-size: 11px;
    font-weight: 500;
    padding: 4px 8px;
    cursor: pointer;
    line-height: 1.2;
  }}
  .seg button.active {{
    background: var(--foreground, #e6edf3);
    color: var(--background, #0d1117);
    font-weight: 600;
  }}
  .seg button:hover:not(.active) {{
    color: var(--foreground, #e6edf3);
  }}
  .grids {{
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 14px;
    align-items: start;
  }}
  .panel {{
    display: flex;
    flex-direction: column;
    gap: 6px;
  }}
  .panel-head {{
    display: flex;
    justify-content: space-between;
    align-items: baseline;
    font-size: 11px;
  }}
  .panel-head .lbl {{
    font-weight: 700;
    letter-spacing: 0.04em;
    text-transform: uppercase;
  }}
  .panel-head .sub {{
    font-family: var(--font-mono, ui-monospace, SFMono-Regular, Menlo, monospace);
    color: var(--muted-foreground, #94a3b8);
    font-size: 11px;
  }}
  .paper {{
    background: #fafafa;
    border: 1px solid rgba(15, 23, 42, 0.16);
    border-radius: var(--radius, 8px);
    padding: 8px;
    position: relative;
  }}
  canvas {{
    display: block;
    width: 100%;
    height: auto;
    cursor: crosshair;
  }}
  .legend {{
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    margin-top: 8px;
    font-size: 11px;
    color: var(--muted-foreground, #94a3b8);
  }}
  .leg-items {{
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 12px;
  }}
  .leg {{
    display: inline-flex;
    align-items: center;
    gap: 5px;
  }}
  .sw {{
    width: 10px;
    height: 10px;
    border-radius: 2px;
    display: inline-block;
    border: 1px solid rgba(0,0,0,0.2);
  }}
  .inspector {{
    margin-top: 10px;
    padding: 10px 12px;
    border-radius: var(--radius, 8px);
    border: 1px solid var(--border, rgba(148,163,184,0.24));
    background: var(--card, rgba(15, 23, 42, 0.45));
    min-height: 58px;
    display: flex;
    flex-direction: column;
    justify-content: center;
    gap: 3px;
  }}
  .insp-top {{
    display: flex;
    align-items: baseline;
    justify-content: space-between;
    gap: 8px;
    flex-wrap: wrap;
  }}
  .insp-name {{
    font-family: var(--font-mono, ui-monospace, SFMono-Regular, Menlo, monospace);
    font-size: 12px;
    font-weight: 600;
    color: var(--foreground, #e6edf3);
    word-break: break-all;
  }}
  .insp-delta {{
    font-family: var(--font-mono, ui-monospace, SFMono-Regular, Menlo, monospace);
    font-size: 12px;
    font-weight: 700;
    white-space: nowrap;
  }}
  .insp-meta {{
    font-family: var(--font-mono, ui-monospace, SFMono-Regular, Menlo, monospace);
    font-size: 11px;
    color: var(--muted-foreground, #94a3b8);
    display: flex;
    justify-content: space-between;
    gap: 10px;
    flex-wrap: wrap;
  }}
  .good {{ color: #22c55e; }}
  .bad {{ color: #ef4444; }}
  .flat {{ color: var(--muted-foreground, #94a3b8); }}
  .tip {{
    position: fixed;
    pointer-events: none;
    z-index: 9999;
    background: rgba(13, 17, 23, 0.96);
    color: #f0f6fc;
    border: 1px solid rgba(148, 163, 184, 0.35);
    border-radius: 6px;
    padding: 6px 9px;
    font-size: 11px;
    font-family: var(--font-mono, ui-monospace, SFMono-Regular, Menlo, monospace);
    box-shadow: 0 8px 24px rgba(0,0,0,0.45);
    max-width: 340px;
    display: none;
    line-height: 1.4;
  }}
</style>
</head>
<body>
<div class="wrap">
  <div class="topbar">
    <div class="title-block">
      <span class="title">Template Cost Grid · {tu_esc}</span>
      <span class="pill" id="overallPill"></span>
    </div>
    <div class="controls">
      <div class="seg" id="modeSeg" title="Template timing metric">
        <button data-val="self">Self</button>
        <button data-val="nonrec" class="active">Inclusive</button>
      </div>
      <div class="seg" id="scaleSeg" title="How square size scales from #1 Before">
        <button data-val="sqrt" class="active">Area (√)</button>
        <button data-val="linear">Linear</button>
      </div>
      <div class="seg" id="sizeSeg" title="Grid dimensions (locked to Before rank)">
        <button data-val="8">8×8</button>
        <button data-val="12" class="active">12×12</button>
        <button data-val="16">16×16</button>
        <button data-val="32" id="allBtn">All {n_total}</button>
      </div>
    </div>
  </div>

  <div class="grids">
    <div class="panel">
      <div class="panel-head">
        <span class="lbl">Before · {b_esc}</span>
        <span class="sub" id="beforeSub"></span>
      </div>
      <div class="paper">
        <canvas id="cvBefore" width="330" height="330"></canvas>
      </div>
    </div>
    <div class="panel">
      <div class="panel-head">
        <span class="lbl">After · {a_esc}</span>
        <span class="sub" id="afterSub"></span>
      </div>
      <div class="paper">
        <canvas id="cvAfter" width="330" height="330"></canvas>
      </div>
    </div>
  </div>

  <div class="legend">
    <div class="leg-items">
      <span class="leg"><span class="sw" style="background:#000"></span>Current cost (100% = #1 Before)</span>
      <span class="leg"><span class="sw" style="background:#16a34a"></span>Saved / eliminated</span>
      <span class="leg"><span class="sw" style="background:#dc2626"></span>Grown / regressed</span>
    </div>
    <span id="gridMeta"></span>
  </div>

  <div class="inspector" id="inspector">
    <div class="insp-top">
      <span class="insp-name" id="inspName">Hover any square to inspect (click to pin)</span>
      <span class="insp-delta flat" id="inspDelta"></span>
    </div>
    <div class="insp-meta">
      <span id="inspFull">Top-left cell = #1 biggest template in Before (100% size &amp; 100% opacity). After keeps identical grid slots.</span>
      <span id="inspCounts"></span>
    </div>
  </div>
</div>
<div class="tip" id="tip"></div>

<script>
const DATA = {payload_json};

let metric = "nonrec";
let scaleMode = "sqrt";
let gridN = 12;
let hoveredIdx = -1;
let pinnedIdx = -1;

const cvBefore = document.getElementById("cvBefore");
const cvAfter = document.getElementById("cvAfter");
const tip = document.getElementById("tip");
const inspName = document.getElementById("inspName");
const inspDelta = document.getElementById("inspDelta");
const inspFull = document.getElementById("inspFull");
const inspCounts = document.getElementById("inspCounts");
const gridMeta = document.getElementById("gridMeta");
const overallPill = document.getElementById("overallPill");
const beforeSub = document.getElementById("beforeSub");
const afterSub = document.getElementById("afterSub");
const allBtn = document.getElementById("allBtn");

function getRows() {{
  return (DATA[metric] && DATA[metric].rows) || [];
}}

function scaleFrac(val, maxVal) {{
  if (val <= 0 || maxVal <= 0) return 0;
  const r = val / maxVal;
  return scaleMode === "sqrt" ? Math.sqrt(r) : r;
}}

function scaleAlpha(val, maxVal) {{
  if (val <= 0 || maxVal <= 0) return 0;
  const r = Math.min(1, val / maxVal);
  return 0.10 + 0.90 * (scaleMode === "sqrt" ? Math.sqrt(r) : r);
}}

function grayOverPaper(alpha) {{
  const v = Math.round(250 * (1 - Math.max(0, Math.min(1, alpha))));
  return `rgb(${{v}}, ${{v}}, ${{v}})`;
}}

function drawGrid(canvas, isAfter) {{
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  const cssSize = canvas.parentElement.clientWidth - 16 || 330;
  canvas.style.width = cssSize + "px";
  canvas.style.height = cssSize + "px";
  canvas.width = Math.round(cssSize * dpr);
  canvas.height = Math.round(cssSize * dpr);
  const ctx = canvas.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

  ctx.fillStyle = "#fafafa";
  ctx.fillRect(0, 0, cssSize, cssSize);

  const rows = getRows();
  const N = gridN;
  const maxCells = N * N;
  const maxBefore = rows.length > 0 ? Math.max(rows[0][2], 1e-6) : 1;

  const gap = N <= 12 ? 2.5 : (N <= 16 ? 1.8 : 1.0);
  const cell = (cssSize - gap * (N - 1)) / N;

  ctx.strokeStyle = "rgba(15, 23, 42, 0.065)";
  ctx.lineWidth = 0.75;
  for (let i = 0; i < maxCells; i++) {{
    const r = Math.floor(i / N);
    const c = i % N;
    const x0 = c * (cell + gap);
    const y0 = r * (cell + gap);
    ctx.strokeRect(x0 + 0.375, y0 + 0.375, cell - 0.75, cell - 0.75);
  }}

  const count = Math.min(rows.length, maxCells);
  for (let i = 0; i < count; i++) {{
    const row = rows[i];
    const bMs = row[2];
    const aMs = row[4];
    const r = Math.floor(i / N);
    const c = i % N;
    const x0 = c * (cell + gap);
    const y0 = r * (cell + gap);
    const cx = x0 + cell / 2;
    const cy = y0 + cell / 2;

    const fB = Math.min(1, scaleFrac(bMs, maxBefore));
    const fA = scaleFrac(aMs, maxBefore);
    const fAClamped = Math.min(1, fA);
    const baseColor = grayOverPaper(scaleAlpha(bMs, maxBefore));

    if (!isAfter) {{
      if (fB > 0) {{
        const s = Math.max(1.2, fB * cell);
        ctx.fillStyle = baseColor;
        ctx.fillRect(cx - s / 2, cy - s / 2, s, s);
      }}
    }} else {{
      const delta = aMs - bMs;
      const rel = bMs > 0 ? Math.abs(delta) / bMs : 0;
      const isBetter = delta < -0.5 && rel >= 0.02;
      const isWorse = delta > 0.5 && rel >= 0.02;

      if (isBetter) {{
        const sOld = Math.max(1.4, fB * cell);
        const greenAlpha = Math.min(1, 0.32 + 0.68 * Math.min(1, scaleFrac(bMs - aMs, maxBefore) + 0.25 * fB));
        ctx.fillStyle = `rgba(22, 163, 74, ${{greenAlpha.toFixed(3)}})`;
        ctx.fillRect(cx - sOld / 2, cy - sOld / 2, sOld, sOld);
        if (fAClamped > 0) {{
          const sNew = Math.max(1.0, fAClamped * cell);
          ctx.fillStyle = baseColor;
          ctx.fillRect(cx - sNew / 2, cy - sNew / 2, sNew, sNew);
        }}
      }} else if (isWorse) {{
        const sNew = Math.max(1.6, fAClamped * cell);
        const redAlpha = Math.min(1, 0.42 + 0.58 * Math.min(1, scaleFrac(aMs - bMs, maxBefore) + 0.25 * fAClamped));
        ctx.fillStyle = `rgba(220, 38, 38, ${{redAlpha.toFixed(3)}})`;
        ctx.fillRect(cx - sNew / 2, cy - sNew / 2, sNew, sNew);
        if (fB > 0) {{
          const sOld = Math.max(1.0, fB * cell);
          ctx.fillStyle = baseColor;
          ctx.fillRect(cx - sOld / 2, cy - sOld / 2, sOld, sOld);
        }}
        if (fA > 1.0) {{
          ctx.strokeStyle = "#991b1b";
          ctx.lineWidth = 1.5;
          ctx.strokeRect(x0 + 0.75, y0 + 0.75, cell - 1.5, cell - 1.5);
        }}
      }} else {{
        if (fAClamped > 0) {{
          const s = Math.max(1.2, fAClamped * cell);
          ctx.fillStyle = baseColor;
          ctx.fillRect(cx - s / 2, cy - s / 2, s, s);
        }}
      }}
    }}
  }}

  const activeIdx = hoveredIdx >= 0 ? hoveredIdx : pinnedIdx;
  if (activeIdx >= 0 && activeIdx < count) {{
    const r = Math.floor(activeIdx / N);
    const c = activeIdx % N;
    const x0 = c * (cell + gap);
    const y0 = r * (cell + gap);
    ctx.strokeStyle = "#2563eb";
    ctx.lineWidth = 2;
    ctx.strokeRect(x0 - 0.5, y0 - 0.5, cell + 1, cell + 1);
  }}
}}

function fmtDelta(bMs, aMs) {{
  const d = aMs - bMs;
  if (aMs === 0 && bMs > 0) return {{ text: `ELIMINATED (-${{bMs.toFixed(1)}} ms)`, cls: "good" }};
  const pct = bMs > 0 ? (d / bMs) * 100 : 0;
  const sign = d > 0 ? "+" : "";
  const cls = (d < -0.5 && Math.abs(pct) >= 2) ? "good" : ((d > 0.5 && Math.abs(pct) >= 2) ? "bad" : "flat");
  return {{ text: `${{sign}}${{d.toFixed(1)}} ms (${{sign}}${{pct.toFixed(1)}}%)`, cls }};
}}

function updateInspector() {{
  const rows = getRows();
  const idx = hoveredIdx >= 0 ? hoveredIdx : pinnedIdx;
  if (idx < 0 || idx >= rows.length) {{
    inspName.textContent = "Hover any square to inspect (click to pin)";
    inspDelta.textContent = "";
    inspDelta.className = "insp-delta flat";
    if (rows.length > 0) {{
      inspFull.textContent = `Showing top ${{Math.min(rows.length, gridN * gridN)}} of ${{rows.length}} templates · #1 Before = ${{rows[0][2].toFixed(1)}} ms (${{rows[0][0]}})`;
    }} else {{
      inspFull.textContent = "No template instantiation events recorded in this trace.";
    }}
    inspCounts.textContent = "";
    return;
  }}
  const [shortNm, fullNm, bMs, bCnt, aMs, aCnt] = rows[idx];
  const fd = fmtDelta(bMs, aMs);
  inspName.textContent = `#${{idx + 1}}  ${{shortNm}}` + (pinnedIdx === idx ? "  [pinned]" : "");
  inspDelta.textContent = `${{bMs.toFixed(1)}} → ${{aMs.toFixed(1)}} ms  ·  ${{fd.text}}`;
  inspDelta.className = "insp-delta " + fd.cls;
  inspFull.textContent = fullNm;
  inspCounts.textContent = `calls: ${{bCnt}}× → ${{aCnt}}×`;
}}

function updateMeta() {{
  const rows = getRows();
  const allSide = Math.max(8, Math.ceil(Math.sqrt(Math.max(rows.length, 1))));
  allBtn.dataset.val = String(allSide);
  allBtn.textContent = `All ${{rows.length}}`;
  const shown = Math.min(rows.length, gridN * gridN);
  let elim = 0, shrunk = 0, grown = 0;
  for (let i = 0; i < shown; i++) {{
    const b = rows[i][2], a = rows[i][4];
    if (a === 0 && b > 0) elim++;
    else if (a - b < -0.5 && b > 0 && Math.abs(a - b) / b >= 0.02) shrunk++;
    else if (a - b > 0.5 && b > 0 && Math.abs(a - b) / b >= 0.02) grown++;
  }}
  gridMeta.textContent = `${{shown}}/${{rows.length}} shown · ${{elim}} eliminated · ${{shrunk}} shrunk · ${{grown}} grown`;
  beforeSub.textContent = `${{Math.round(DATA.before_total_ms).toLocaleString()}} ms · sorted ↓`;
  afterSub.textContent = `${{Math.round(DATA.after_total_ms).toLocaleString()}} ms · same order`;
  if (DATA.before_total_ms > 0) {{
    const pct = ((DATA.after_total_ms - DATA.before_total_ms) / DATA.before_total_ms * 100);
    const sign = pct > 0 ? "+" : "";
    overallPill.textContent = `${{sign}}${{pct.toFixed(1)}}% compile (${{(DATA.before_total_ms/1000).toFixed(1)}}s → ${{(DATA.after_total_ms/1000).toFixed(1)}}s)`;
    overallPill.className = pct > 2 ? "pill bad" : "pill";
  }}
}}

function renderAll() {{
  drawGrid(cvBefore, false);
  drawGrid(cvAfter, true);
  updateMeta();
  updateInspector();
}}

function cellAt(canvas, ev) {{
  const rect = canvas.getBoundingClientRect();
  const x = ev.clientX - rect.left;
  const y = ev.clientY - rect.top;
  const N = gridN;
  const gap = N <= 12 ? 2.5 : (N <= 16 ? 1.8 : 1.0);
  const cell = (rect.width - gap * (N - 1)) / N;
  const c = Math.floor(x / (cell + gap));
  const r = Math.floor(y / (cell + gap));
  if (c < 0 || c >= N || r < 0 || r >= N) return -1;
  const idx = r * N + c;
  return idx < getRows().length ? idx : -1;
}}

function bindCanvas(canvas) {{
  canvas.addEventListener("mousemove", (ev) => {{
    const idx = cellAt(canvas, ev);
    if (idx !== hoveredIdx) {{
      hoveredIdx = idx;
      renderAll();
    }}
    if (idx >= 0) {{
      const [shortNm, , bMs, bCnt, aMs, aCnt] = getRows()[idx];
      const fd = fmtDelta(bMs, aMs);
      const col = fd.cls === "good" ? "#4ade80" : (fd.cls === "bad" ? "#f87171" : "#94a3b8");
      tip.innerHTML = `<div style="font-weight:700;margin-bottom:2px">#${{idx+1}} ${{shortNm.replace(/</g,"&lt;")}}</div>`
        + `<div>${{bMs.toFixed(1)}} ms → ${{aMs.toFixed(1)}} ms <span style="color:${{col}};font-weight:700">${{fd.text}}</span></div>`
        + `<div style="color:#94a3b8">${{bCnt}}× → ${{aCnt}}× instantiations</div>`;
      tip.style.display = "block";
      const tx = Math.min(window.innerWidth - 350, ev.clientX + 14);
      const ty = Math.max(8, ev.clientY - 58);
      tip.style.left = Math.max(8, tx) + "px";
      tip.style.top = ty + "px";
    }} else {{
      tip.style.display = "none";
    }}
  }});
  canvas.addEventListener("mouseleave", () => {{
    hoveredIdx = -1;
    tip.style.display = "none";
    renderAll();
  }});
  canvas.addEventListener("click", (ev) => {{
    const idx = cellAt(canvas, ev);
    pinnedIdx = (idx === pinnedIdx) ? -1 : idx;
    renderAll();
  }});
}}

function bindSeg(id, cb) {{
  const el = document.getElementById(id);
  el.querySelectorAll("button").forEach(btn => {{
    btn.addEventListener("click", () => {{
      el.querySelectorAll("button").forEach(b => b.classList.remove("active"));
      btn.classList.add("active");
      cb(btn.dataset.val);
      renderAll();
    }});
  }});
}}

bindCanvas(cvBefore);
bindCanvas(cvAfter);
bindSeg("modeSeg", v => {{ metric = v; pinnedIdx = -1; }});
bindSeg("scaleSeg", v => {{ scaleMode = v; }});
bindSeg("sizeSeg", v => {{ gridN = parseInt(v, 10); pinnedIdx = -1; }});
window.addEventListener("resize", renderAll);
renderAll();
</script>
</body>
</html>
"""
