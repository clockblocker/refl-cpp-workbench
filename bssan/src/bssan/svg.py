#!/usr/bin/env python3
"""
Zero-dependency SVG visualization engine for BSSan (`matrix`, `trace`, `diff`, `build`).

GitHub-native dark/light palettes, Swiss-grid typography, and deterministic
finite geometry for publication-grade compile-time comparison cards.
"""

from __future__ import annotations

import html
import math
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Callable

_MINUS = "\u2212"
_ARROW = "\u2192"
_SANS = "-apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif"
_MONO = "ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace"

SVG_THEMES: dict[str, dict[str, str]] = {
    "dark": {
        "bg": "#0d1117",
        "panel": "#161b22",
        "panel_alt": "#1c2128",
        "border": "#30363d",
        "line": "#21262d",
        "fg": "#e6edf3",
        "muted": "#8b949e",
        "good": "#3fb950",
        "good_bg": "#12261e",
        "warn": "#d29922",
        "warn_bg": "#2b2111",
        "bad": "#f85149",
        "bad_bg": "#2f1619",
        "blue": "#58a6ff",
        "blue_bg": "#122238",
        "purple": "#bc8cff",
        "cyan": "#39c5cf",
        "teal": "#56d364",
        "orange": "#f0883e",
        "amber": "#e3b341",
        "pink": "#f778ba",
        "slate": "#6e7681",
        "track": "#21262d",
    },
    "light": {
        "bg": "#ffffff",
        "panel": "#f6f8fa",
        "panel_alt": "#eef1f4",
        "border": "#d0d7de",
        "line": "#d8dee4",
        "fg": "#1f2328",
        "muted": "#59636e",
        "good": "#1a7f37",
        "good_bg": "#dafbe1",
        "warn": "#9a6700",
        "warn_bg": "#fff8c5",
        "bad": "#cf222e",
        "bad_bg": "#ffebe9",
        "blue": "#0969da",
        "blue_bg": "#ddf4ff",
        "purple": "#8250df",
        "cyan": "#0b7285",
        "teal": "#2da44e",
        "orange": "#bc4c00",
        "amber": "#bf8700",
        "pink": "#bf3989",
        "slate": "#8c959f",
        "track": "#eaeef2",
    },
}


def write_svg_outputs(
    out_path: Path,
    theme: str,
    render_fn: Callable[[str], str],
) -> list[Path]:
    """Write SVG for theme='dark'|'light'|'both' (<stem>-dark.svg + <stem>-light.svg)."""
    th = (theme or "dark").strip().lower()
    if th not in ("dark", "light", "both"):
        raise ValueError(f"Unsupported theme {theme!r}; expected dark, light, or both")

    out_path.parent.mkdir(parents=True, exist_ok=True)
    if th != "both":
        svg = render_fn(th)
        out_path.write_text(svg, encoding="utf-8")
        return [out_path]

    suffix = out_path.suffix or ".svg"
    stem = out_path.stem
    for tail in ("-dark", "-light"):
        if stem.endswith(tail):
            stem = stem[: -len(tail)]
            break
    dark_p = out_path.parent / f"{stem}-dark{suffix}"
    light_p = out_path.parent / f"{stem}-light{suffix}"
    dark_p.write_text(render_fn("dark"), encoding="utf-8")
    light_p.write_text(render_fn("light"), encoding="utf-8")
    return [dark_p, light_p]


def _esc(s: Any) -> str:
    return html.escape(str(s), quote=True)


def _trunc(s: str, max_chars: int) -> str:
    if len(s) <= max_chars:
        return s
    if max_chars <= 3:
        return s[:max_chars]
    return s[: max_chars - 1] + "\u2026"


def _fmt_pct(val: float | None, decimals: int = 1) -> str:
    if val is None or not math.isfinite(val):
        return "n/a"
    if abs(val) < (0.05 if decimals == 1 else 0.5):
        return f"0.{'0' * decimals}%" if decimals > 0 else "0%"
    if val < 0:
        return f"{_MINUS}{abs(val):.{decimals}f}%"
    return f"+{val:.{decimals}f}%"


def _fmt_bytes(b: int | float | None) -> str:
    if b is None:
        return "-"
    val = float(b)
    if val >= 1024 * 1024:
        return f"{val / (1024 * 1024):.1f} MB"
    if val >= 1024:
        return f"{val / 1024:.1f} KB"
    return f"{int(val)} B"


def _fmt_num_compact(val: float | int | None, unit: str = "") -> str:
    if val is None:
        return "-"
    v = float(val)
    if unit == "bytes":
        return _fmt_bytes(v)
    if unit == "mb":
        return f"{v:.1f} MB"
    if unit == "ms":
        return f"{v:,.0f} ms" if abs(v) >= 100 else f"{v:.1f} ms"
    if unit == "s":
        return f"{v:.2f}s"
    if abs(v) >= 1_000_000:
        return f"{v / 1_000_000:.2f}M"
    if abs(v) >= 10_000:
        return f"{v / 1_000:.1f}K"
    if float(v).is_integer():
        return f"{int(v):,}"
    return f"{v:.1f}"


def _delta_colors(
    pct: float | None, c: dict[str, str], *, threshold: float = 2.0
) -> tuple[str, str]:
    """Return (fg, bg) for lower-is-better compile-time metrics."""
    if pct is None or not math.isfinite(pct):
        return (c["muted"], c["panel_alt"])
    if pct <= -threshold:
        return (c["good"], c["good_bg"])
    if pct >= threshold:
        return (c["bad"], c["bad_bg"])
    return (c["muted"], c["panel_alt"])


def _pill(
    x: float,
    y: float,
    text: str,
    fg: str,
    bg: str,
    border: str | None = None,
    *,
    width: float | None = None,
    height: float = 20.0,
    font_size: float = 10.5,
    mono: bool = True,
    align_right: bool = False,
) -> tuple[str, float]:
    est_w = width if width is not None else max(46.0, len(text) * (font_size * 0.62) + 14.0)
    rx = x - est_w if align_right else x
    stroke_attr = f' stroke="{border}" stroke-width="1"' if border else ""
    font = _MONO if mono else _SANS
    ty = y + height / 2.0 + font_size * 0.35
    tx = rx + est_w / 2.0
    svg = (
        f'  <rect x="{rx:.1f}" y="{y:.1f}" width="{est_w:.1f}" height="{height:.1f}" '
        f'rx="{height / 2.0:.1f}" fill="{bg}"{stroke_attr}/>\n'
        f'  <text x="{tx:.1f}" y="{ty:.1f}" text-anchor="middle" fill="{fg}" '
        f'font-family="{font}" font-size="{font_size}" font-weight="600">{_esc(text)}</text>'
    )
    return svg, est_w


def _svg_shell(
    width: int,
    height: float,
    title: str,
    c: dict[str, str],
    body_parts: list[str],
    defs: list[str] | None = None,
) -> str:
    h_int = max(120, int(math.ceil(height)))
    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{h_int}" '
        f'viewBox="0 0 {width} {h_int}" role="img" aria-label="{_esc(title)}">',
        f"  <title>{_esc(title)}</title>",
    ]
    if defs:
        out.append("  <defs>")
        out.extend(defs)
        out.append("  </defs>")
    out.append(
        f'  <rect x="0" y="0" width="{width}" height="{h_int}" rx="10" fill="{c["bg"]}"/>'
    )
    out.extend(body_parts)
    out.append("</svg>")
    out.append("")
    return "\n".join(out)


def _draw_legend(
    items: list[tuple[str, str]], x_right: float, y: float, c: dict[str, str]
) -> str:
    """Right-aligned horizontal swatch legend."""
    parts: list[str] = []
    cursor = x_right
    for label, color in reversed(items):
        txt_w = len(label) * 6.0 + 4.0
        cursor -= txt_w
        parts.append(
            f'  <text x="{cursor:.1f}" y="{y:.1f}" fill="{c["muted"]}" '
            f'font-family="{_SANS}" font-size="10">{_esc(label)}</text>'
        )
        cursor -= 13.0
        parts.append(
            f'  <rect x="{cursor:.1f}" y="{y - 8.0:.1f}" width="9" height="9" rx="2" fill="{color}"/>'
        )
        cursor -= 12.0
    return "\n".join(reversed(parts))


# =============================================================================
# 1. MATRIX SVG: Before / After Compile-Time, Peak RSS & .o Size Comparison Card
# =============================================================================


def render_matrix_svg(matrix_report: dict[str, Any], *, theme: str = "dark") -> str:
    """Render 3-panel grouped comparison card for `bssan matrix --svg`."""
    if theme not in SVG_THEMES:
        raise ValueError(f"Unsupported SVG theme {theme!r}")
    c = SVG_THEMES[theme]

    width = 980
    pad = 20
    inner_w = width - 2 * pad
    parts: list[str] = []

    variants: list[dict[str, Any]] = list(matrix_report.get("variants") or [])
    rows: list[dict[str, Any]] = list(matrix_report.get("rows") or [])
    compilers: list[str] = list(matrix_report.get("compilers") or [])
    tus: list[str] = list(matrix_report.get("tus") or [])

    var_names = [str(v.get("label") or v.get("spec") or f"v{i}") for i, v in enumerate(variants)]
    if not var_names and rows:
        var_names = list(dict.fromkeys(str(r.get("variant", "")) for r in rows))

    base_var = var_names[0] if var_names else "baseline"
    cand_var = var_names[-1] if len(var_names) > 1 else base_var

    # Group rows by (tu, compiler) preserving order
    groups: list[tuple[str, str, list[dict[str, Any]]]] = []
    by_grp: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    grp_order: list[tuple[str, str]] = []
    for r in rows:
        gk = (str(r.get("tu") or "tu"), str(r.get("compiler") or "compiler"))
        if gk not in by_grp:
            grp_order.append(gk)
        by_grp[gk].append(r)
    for gk in grp_order:
        groups.append((gk[0], gk[1], by_grp[gk]))

    # Header
    y = 22.0
    title = "BSSan Compile Matrix — Before / After Comparison"
    if len(var_names) >= 2:
        rev_str = f" {_ARROW} ".join(var_names)
    else:
        rev_str = var_names[0] if var_names else "empty"

    parts.append(
        f'  <text x="{pad}" y="{y + 15}" fill="{c["fg"]}" font-family="{_SANS}" '
        f'font-size="16" font-weight="700">BSSan Compile Matrix'
        f'<tspan dx="10" fill="{c["muted"]}" font-family="{_MONO}" font-size="12" font-weight="500">'
        f'{_esc(_trunc(rev_str, 54))}</tspan></text>'
    )
    sub_bits = []
    if variants:
        v_desc = ", ".join(
            f"{v.get('label', '?')}={v.get('rev', 'local')[:8]}" for v in variants[:4]
        )
        sub_bits.append(v_desc)
    if compilers:
        sub_bits.append("compilers: " + ", ".join(compilers[:3]))
    if tus:
        sub_bits.append("TUs: " + ", ".join(tus[:5]))
    subtitle = "  ·  ".join(sub_bits) or "Single-TU compile wall, Peak RSS & ELF object size"
    parts.append(
        f'  <text x="{pad}" y="{y + 34}" fill="{c["muted"]}" font-family="{_SANS}" '
        f'font-size="11">{_esc(_trunc(subtitle, 108))}</text>'
    )

    # Top-right hero delta badge (from heaviest group comparing first vs second/last non-glaze variant)
    hero_row: dict[str, Any] | None = None
    if len(var_names) >= 2 and groups:
        # Pick the group with largest baseline wall_s
        best_wall = -1.0
        for _, _, grows in groups:
            g_by_v = {str(r.get("variant")): r for r in grows if r.get("ok")}
            br = g_by_v.get(base_var)
            cr = g_by_v.get(var_names[1])
            if br and cr and (br.get("wall_s") or 0) > best_wall:
                best_wall = float(br.get("wall_s") or 0)
                hero_row = cr
    if hero_row is not None:
        dp_w = hero_row.get("delta_wall_pct")
        fg, bg = _delta_colors(dp_w, c)
        pill_s, _ = _pill(
            width - pad,
            y + 2,
            f"Wall {_fmt_pct(dp_w)} ({hero_row.get('tu')})",
            fg,
            bg,
            border=fg,
            height=24.0,
            font_size=11.0,
            align_right=True,
        )
        parts.append(pill_s)

    y += 48.0
    parts.append(
        f'  <line x1="{pad}" y1="{y:.1f}" x2="{width - pad}" y2="{y:.1f}" stroke="{c["line"]}" stroke-width="1"/>'
    )
    y += 16.0

    if not groups:
        parts.append(
            f'  <rect x="{pad}" y="{y:.1f}" width="{inner_w}" height="80" rx="8" '
            f'fill="{c["panel"]}" stroke="{c["border"]}" stroke-width="1"/>'
        )
        parts.append(
            f'  <text x="{width / 2:.1f}" y="{y + 44:.1f}" text-anchor="middle" fill="{c["muted"]}" '
            f'font-family="{_SANS}" font-size="13">No matrix benchmark rows available.</text>'
        )
        return _svg_shell(width, y + 104, title, c, parts)

    # Panel 1 (full width): Compile Wall Time (s) stacked FE vs BE
    row_h = 26.0
    grp_hdr_h = 20.0
    p1_inner_h = 34.0 + sum(grp_hdr_h + len(g[2]) * row_h + 6.0 for g in groups) + 8.0
    parts.append(
        f'  <rect x="{pad}" y="{y:.1f}" width="{inner_w}" height="{p1_inner_h:.1f}" rx="8" '
        f'fill="{c["panel"]}" stroke="{c["border"]}" stroke-width="1"/>'
    )
    parts.append(
        f'  <text x="{pad + 14}" y="{y + 22:.1f}" fill="{c["fg"]}" font-family="{_SANS}" '
        f'font-size="12.5" font-weight="600">Compile Wall Time (s) — Frontend vs Backend</text>'
    )
    parts.append(
        _draw_legend(
            [
                ("Frontend", c["blue"]),
                ("Backend", c["orange"]),
                ("Wall (no trace)", c["cyan"]),
            ],
            pad + inner_w - 14,
            y + 21.0,
            c,
        )
    )

    cy = y + 36.0
    lbl_x = pad + 14.0
    bar_x = pad + 148.0
    bar_w = 480.0
    val_rx = bar_x + bar_w + 186.0
    badge_rx = pad + inner_w - 14.0

    for tu_name, comp_name, grows in groups:
        parts.append(
            f'  <text x="{lbl_x:.1f}" y="{cy + 13:.1f}" fill="{c["muted"]}" '
            f'font-family="{_MONO}" font-size="10.5" font-weight="600">'
            f'{_esc(_trunc(f"{tu_name}  [{comp_name}]", 72))}</text>'
        )
        cy += grp_hdr_h
        max_wall = max((float(r.get("wall_s") or 0.0) for r in grows if r.get("ok")), default=0.0)
        if max_wall <= 0.0:
            max_wall = 1.0

        for idx, r in enumerate(grows):
            vname = str(r.get("variant") or f"v{idx}")
            ok = bool(r.get("ok"))
            parts.append(
                f'  <text x="{lbl_x + 8:.1f}" y="{cy + 16:.1f}" fill="{c["fg"]}" '
                f'font-family="{_MONO}" font-size="11">{_esc(_trunc(vname, 16))}</text>'
            )
            parts.append(
                f'  <rect x="{bar_x:.1f}" y="{cy + 5:.1f}" width="{bar_w:.1f}" height="15" '
                f'rx="3" fill="{c["track"]}"/>'
            )
            if ok and r.get("wall_s") is not None:
                ws = float(r["wall_s"])
                tot_bw = max(3.0, (ws / max_wall) * bar_w)
                fe_ms = r.get("fe_ms")
                be_ms = r.get("be_ms")
                if (
                    isinstance(fe_ms, (int, float))
                    and isinstance(be_ms, (int, float))
                    and (fe_ms + be_ms) > 0
                ):
                    fe_frac = float(fe_ms) / (float(fe_ms) + float(be_ms))
                    fe_bw = max(1.0, tot_bw * fe_frac)
                    be_bw = max(0.0, tot_bw - fe_bw)
                    parts.append(
                        f'  <rect x="{bar_x:.1f}" y="{cy + 5:.1f}" width="{fe_bw:.1f}" height="15" '
                        f'rx="3" fill="{c["blue"]}"/>'
                    )
                    if be_bw >= 1.0:
                        parts.append(
                            f'  <rect x="{bar_x + fe_bw:.1f}" y="{cy + 5:.1f}" width="{be_bw:.1f}" '
                            f'height="15" rx="2" fill="{c["orange"]}"/>'
                        )
                    val_txt = f"{ws:.2f}s (FE {fe_ms / 1000:.2f} · BE {be_ms / 1000:.2f})"
                else:
                    parts.append(
                        f'  <rect x="{bar_x:.1f}" y="{cy + 5:.1f}" width="{tot_bw:.1f}" height="15" '
                        f'rx="3" fill="{c["cyan"]}"/>'
                    )
                    val_txt = f"{ws:.2f}s"

                parts.append(
                    f'  <text x="{val_rx:.1f}" y="{cy + 16:.1f}" text-anchor="end" fill="{c["fg"]}" '
                    f'font-family="{_MONO}" font-size="10.5">{_esc(val_txt)}</text>'
                )
                if idx == 0 or vname == base_var:
                    ps, _ = _pill(
                        badge_rx, cy + 3, "baseline", c["muted"], c["panel_alt"],
                        width=70.0, height=18.0, font_size=9.5, align_right=True,
                    )
                else:
                    dp = r.get("delta_wall_pct")
                    fg, bg = _delta_colors(dp, c)
                    ps, _ = _pill(
                        badge_rx, cy + 3, _fmt_pct(dp), fg, bg,
                        width=70.0, height=18.0, font_size=10.0, align_right=True,
                    )
                parts.append(ps)
            else:
                parts.append(
                    f'  <text x="{bar_x + 8:.1f}" y="{cy + 16:.1f}" fill="{c["bad"]}" '
                    f'font-family="{_MONO}" font-size="10.5">{_esc(r.get("status") or "FAIL")}</text>'
                )
            cy += row_h
        cy += 6.0

    y += p1_inner_h + 14.0

    # Panels 2 & 3 (side-by-side): Peak RSS (MB) and Stacked .o Size (KB)
    gap = 16.0
    half_w = (inner_w - gap) / 2.0  # 462px
    p23_h = 44.0 + sum(grp_hdr_h + len(g[2]) * row_h + 6.0 for g in groups) + 8.0

    # Left panel: Peak Compiler RSS (MB)
    lx = float(pad)
    parts.append(
        f'  <rect x="{lx:.1f}" y="{y:.1f}" width="{half_w:.1f}" height="{p23_h:.1f}" rx="8" '
        f'fill="{c["panel"]}" stroke="{c["border"]}" stroke-width="1"/>'
    )
    parts.append(
        f'  <text x="{lx + 14:.1f}" y="{y + 22:.1f}" fill="{c["fg"]}" font-family="{_SANS}" '
        f'font-size="12.5" font-weight="600">Peak Compiler RSS (MB)</text>'
    )
    cy = y + 42.0
    p2_bar_x = lx + 106.0
    p2_bar_w = 192.0
    p2_val_rx = p2_bar_x + p2_bar_w + 78.0
    p2_bdg_rx = lx + half_w - 12.0

    for tu_name, comp_name, grows in groups:
        parts.append(
            f'  <text x="{lx + 14:.1f}" y="{cy + 13:.1f}" fill="{c["muted"]}" '
            f'font-family="{_MONO}" font-size="10" font-weight="600">'
            f'{_esc(_trunc(f"{tu_name} [{comp_name}]", 48))}</text>'
        )
        cy += grp_hdr_h
        max_rss = max((float(r.get("rss_mb") or 0.0) for r in grows if r.get("ok")), default=0.0)
        if max_rss <= 0.0:
            max_rss = 1.0
        for idx, r in enumerate(grows):
            vname = str(r.get("variant") or f"v{idx}")
            parts.append(
                f'  <text x="{lx + 20:.1f}" y="{cy + 16:.1f}" fill="{c["fg"]}" '
                f'font-family="{_MONO}" font-size="10.5">{_esc(_trunc(vname, 11))}</text>'
            )
            parts.append(
                f'  <rect x="{p2_bar_x:.1f}" y="{cy + 5:.1f}" width="{p2_bar_w:.1f}" height="15" '
                f'rx="3" fill="{c["track"]}"/>'
            )
            rss = r.get("rss_mb")
            if r.get("ok") and rss is not None:
                bw = max(3.0, (float(rss) / max_rss) * p2_bar_w)
                bar_col = c["purple"] if idx == 0 else c["cyan"]
                parts.append(
                    f'  <rect x="{p2_bar_x:.1f}" y="{cy + 5:.1f}" width="{bw:.1f}" height="15" '
                    f'rx="3" fill="{bar_col}"/>'
                )
                parts.append(
                    f'  <text x="{p2_val_rx:.1f}" y="{cy + 16:.1f}" text-anchor="end" fill="{c["fg"]}" '
                    f'font-family="{_MONO}" font-size="10.5">{float(rss):.0f} MB</text>'
                )
                if idx == 0 or vname == base_var:
                    ps, _ = _pill(
                        p2_bdg_rx, cy + 3, "base", c["muted"], c["panel_alt"],
                        width=58.0, height=18.0, font_size=9.5, align_right=True,
                    )
                else:
                    dp = r.get("delta_rss_pct")
                    fg, bg = _delta_colors(dp, c)
                    ps, _ = _pill(
                        p2_bdg_rx, cy + 3, _fmt_pct(dp), fg, bg,
                        width=58.0, height=18.0, font_size=9.5, align_right=True,
                    )
                parts.append(ps)
            else:
                parts.append(
                    f'  <text x="{p2_val_rx:.1f}" y="{cy + 16:.1f}" text-anchor="end" fill="{c["muted"]}" '
                    f'font-family="{_MONO}" font-size="10">n/a</text>'
                )
            cy += row_h
        cy += 6.0

    # Right panel: Object Size .o (KB) stacked by ELF section
    rx = lx + half_w + gap
    parts.append(
        f'  <rect x="{rx:.1f}" y="{y:.1f}" width="{half_w:.1f}" height="{p23_h:.1f}" rx="8" '
        f'fill="{c["panel"]}" stroke="{c["border"]}" stroke-width="1"/>'
    )
    parts.append(
        f'  <text x="{rx + 14:.1f}" y="{y + 22:.1f}" fill="{c["fg"]}" font-family="{_SANS}" '
        f'font-size="12.5" font-weight="600">Object Size (.o) — ELF Sections</text>'
    )
    parts.append(
        _draw_legend(
            [
                (".text", c["blue"]),
                (".strtab", c["purple"]),
                (".debug", c["orange"]),
                ("other", c["slate"]),
            ],
            rx + half_w - 12,
            y + 37.0,
            c,
        )
    )
    cy = y + 42.0
    p3_bar_x = rx + 106.0
    p3_bar_w = 192.0
    p3_val_rx = p3_bar_x + p3_bar_w + 78.0
    p3_bdg_rx = rx + half_w - 12.0

    for tu_name, comp_name, grows in groups:
        parts.append(
            f'  <text x="{rx + 14:.1f}" y="{cy + 13:.1f}" fill="{c["muted"]}" '
            f'font-family="{_MONO}" font-size="10" font-weight="600">'
            f'{_esc(_trunc(f"{tu_name} [{comp_name}]", 48))}</text>'
        )
        cy += grp_hdr_h
        max_obj = max((float(r.get("obj_bytes") or 0.0) for r in grows if r.get("ok")), default=0.0)
        if max_obj <= 0.0:
            max_obj = 1.0
        for idx, r in enumerate(grows):
            vname = str(r.get("variant") or f"v{idx}")
            parts.append(
                f'  <text x="{rx + 20:.1f}" y="{cy + 16:.1f}" fill="{c["fg"]}" '
                f'font-family="{_MONO}" font-size="10.5">{_esc(_trunc(vname, 11))}</text>'
            )
            parts.append(
                f'  <rect x="{p3_bar_x:.1f}" y="{cy + 5:.1f}" width="{p3_bar_w:.1f}" height="15" '
                f'rx="3" fill="{c["track"]}"/>'
            )
            ob = r.get("obj_bytes")
            if r.get("ok") and ob is not None and ob > 0:
                ob_f = float(ob)
                tot_bw = max(3.0, (ob_f / max_obj) * p3_bar_w)
                secs = r.get("sections") or {}
                txt_b = float(secs.get(".text") or 0.0)
                str_b = float(secs.get(".strtab") or 0.0)
                dbg_b = float(secs.get(".debug") or 0.0)
                other_b = max(0.0, ob_f - txt_b - str_b - dbg_b)
                seg_sum = txt_b + str_b + dbg_b + other_b
                if seg_sum <= 0:
                    seg_sum = ob_f
                    other_b = ob_f
                sx = p3_bar_x
                for seg_val, seg_col in (
                    (txt_b, c["blue"]),
                    (str_b, c["purple"]),
                    (dbg_b, c["orange"]),
                    (other_b, c["slate"]),
                ):
                    if seg_val <= 0:
                        continue
                    sw = (seg_val / seg_sum) * tot_bw
                    if sw >= 0.8:
                        parts.append(
                            f'  <rect x="{sx:.1f}" y="{cy + 5:.1f}" width="{sw:.1f}" height="15" '
                            f'rx="2" fill="{seg_col}"/>'
                        )
                        sx += sw
                parts.append(
                    f'  <text x="{p3_val_rx:.1f}" y="{cy + 16:.1f}" text-anchor="end" fill="{c["fg"]}" '
                    f'font-family="{_MONO}" font-size="10.5">{_esc(_fmt_bytes(ob))}</text>'
                )
                if idx == 0 or vname == base_var:
                    ps, _ = _pill(
                        p3_bdg_rx, cy + 3, "base", c["muted"], c["panel_alt"],
                        width=58.0, height=18.0, font_size=9.5, align_right=True,
                    )
                else:
                    dp = r.get("delta_obj_pct")
                    fg, bg = _delta_colors(dp, c)
                    ps, _ = _pill(
                        p3_bdg_rx, cy + 3, _fmt_pct(dp), fg, bg,
                        width=58.0, height=18.0, font_size=9.5, align_right=True,
                    )
                parts.append(ps)
            else:
                parts.append(
                    f'  <text x="{p3_val_rx:.1f}" y="{cy + 16:.1f}" text-anchor="end" fill="{c["muted"]}" '
                    f'font-family="{_MONO}" font-size="10">n/a</text>'
                )
            cy += row_h
        cy += 6.0

    y += p23_h + 14.0
    parts.append(
        f'  <line x1="{pad}" y1="{y:.1f}" x2="{width - pad}" y2="{y:.1f}" stroke="{c["line"]}" stroke-width="1"/>'
    )
    y += 18.0
    parts.append(
        f'  <text x="{pad}" y="{y:.1f}" fill="{c["muted"]}" font-family="{_SANS}" font-size="10">'
        f'BSSan matrix · single-threaded (-j1) wall &amp; Peak RSS · % delta vs baseline ({_esc(base_var)})</text>'
    )
    parts.append(
        f'  <text x="{width - pad}" y="{y:.1f}" text-anchor="end" fill="{c["muted"]}" '
        f'font-family="{_MONO}" font-size="10">theme={theme}</text>'
    )
    return _svg_shell(width, y + 16.0, title, c, parts)


# =============================================================================
# 2. TRACE SVG: Phase-Split & Top-10 Sinks Card (Single or Before / After)
# =============================================================================


def _compute_phase_slices(trace: dict[str, Any]) -> tuple[float, float, list[tuple[str, float, float]]]:
    """
    Return (total_ms, fe_share_ms, [(phase_label, raw_ms, visual_ms), ...])
    covering Source, InstantiateClass, InstantiateFunction, EvaluateAs*,
    CodeGen, DebugType, OptModule, CodeGenPasses, Other.
    """
    totals = trace.get("totals_ms") or {}
    exec_ms = float(totals.get("ExecuteCompiler") or 0.0)
    fe_ms = float(totals.get("Frontend") or 0.0)
    be_ms = float(totals.get("Backend") or 0.0)

    src_ms = float(totals.get("Total Source") or 0.0)
    ic_ms = float(totals.get("Total InstantiateClass") or 0.0)
    if_ms = float(totals.get("Total InstantiateFunction") or 0.0)
    ev_ms = (
        float(totals.get("Total EvaluateAsConstantExpr") or 0.0)
        + float(totals.get("Total EvaluateAsRValue") or 0.0)
        + float(totals.get("Total EvaluateAsBooleanCondition") or 0.0)
    )
    cg_ms = float(totals.get("Total CodeGen Function") or 0.0)
    dbg_ms = float(totals.get("Total DebugType") or 0.0)
    opt_ms = float(
        totals.get("OptModule")
        if totals.get("OptModule") is not None
        else (totals.get("Total OptModule") or 0.0)
    )
    cgp_ms = float(totals.get("CodeGenPasses") or 0.0)

    fe_raw = [
        ("Source", src_ms),
        ("InstantiateClass", ic_ms),
        ("InstantiateFunction", if_ms),
        ("EvaluateAs*", ev_ms),
        ("CodeGen", cg_ms),
        ("DebugType", dbg_ms),
    ]
    be_raw = [
        ("OptModule", opt_ms),
        ("CodeGenPasses", cgp_ms),
    ]
    fe_sub_sum = sum(v for _, v in fe_raw)
    be_sub_sum = sum(v for _, v in be_raw)

    if exec_ms <= 0.0:
        exec_ms = max(fe_ms + be_ms, fe_sub_sum + be_sub_sum)
    if fe_ms <= 0.0 and fe_sub_sum > 0:
        fe_ms = fe_sub_sum
    if be_ms <= 0.0 and be_sub_sum > 0:
        be_ms = be_sub_sum
    if exec_ms < fe_ms + be_ms:
        exec_ms = fe_ms + be_ms

    slices: list[tuple[str, float, float]] = []
    fe_scale = (fe_ms / fe_sub_sum) if (fe_sub_sum > fe_ms and fe_ms > 0) else 1.0
    for nm, raw in fe_raw:
        slices.append((nm, round(raw, 1), raw * fe_scale))

    fe_other = max(0.0, fe_ms - fe_sub_sum * fe_scale)

    be_scale = (be_ms / be_sub_sum) if (be_sub_sum > be_ms and be_ms > 0) else 1.0
    for nm, raw in be_raw:
        slices.append((nm, round(raw, 1), raw * be_scale))

    be_other = max(0.0, be_ms - be_sub_sum * be_scale)
    top_other = max(0.0, exec_ms - fe_ms - be_ms)
    other_ms = fe_other + be_other + top_other
    slices.append(("Other", round(other_ms, 1), other_ms))

    return (exec_ms, fe_ms, slices)


_DROP_NS_SEGMENTS = frozenset({"__1", "__cxx11", "detail", "internal", "impl", "__details"})


def _split_top_level(text: str, sep: str) -> list[str]:
    """Split `text` by `sep` ignoring occurrences nested inside `<...>` or `(...)`."""
    parts: list[str] = []
    buf: list[str] = []
    angle = 0
    paren = 0
    i = 0
    n = len(text)
    sl = len(sep)
    while i < n:
        ch = text[i]
        if ch == "<":
            angle += 1
            buf.append(ch)
            i += 1
        elif ch == ">":
            if angle > 0:
                angle -= 1
            buf.append(ch)
            i += 1
        elif ch == "(":
            paren += 1
            buf.append(ch)
            i += 1
        elif ch == ")":
            if paren > 0:
                paren -= 1
            buf.append(ch)
            i += 1
        elif angle == 0 and paren == 0 and text[i : i + sl] == sep:
            parts.append("".join(buf))
            buf = []
            i += sl
        else:
            buf.append(ch)
            i += 1
    parts.append("".join(buf))
    return parts


def _shorten_cpp_symbol(raw: str, max_chars: int = 38) -> str:
    """
    Intelligently shorten a C++ symbol/family label so class + method names are
    never chopped off (strips leading return types, collapses `<...>`/`(...)`,
    and trims verbose outer namespace prefixes generically).
    """
    s = raw.strip()
    if not s:
        return ""

    # Strip trailing argument list and cv/ref/noexcept qualifiers
    s = re.sub(r"\(\.\.\.\)\s*(?:const|volatile|noexcept|&|&&|\s)*$", "", s).strip()
    s = re.sub(r"\(\)\s*(?:const|volatile|noexcept|&|&&|\s)*$", "", s).strip()

    # Strip leading return type (tokens before the main qualified identifier)
    if " " in s:
        tokens = [t for t in _split_top_level(s, " ") if t]
        # Keep `operator ...` intact if the final segment is an operator
        if len(tokens) >= 2 and tokens[-2].endswith("operator"):
            s = f"{tokens[-2]} {tokens[-1]}"
        else:
            qual = [t for t in tokens if "::" in t]
            if qual:
                s = qual[-1]
            else:
                # Strip standard C++ qualifier/type prefixes (void, bool, unsigned, const, etc.)
                s = tokens[-1]
        s = s.lstrip("*&")

    # Collapse template placeholder noise `<...>` so Class<...>::method reads cleanly
    s = s.replace("<...>", "")
    s = re.sub(r"::{2,}", "::", s).strip(":")

    # Trim verbose outer namespaces while preserving Class::method identity
    if "::" in s:
        segs = [seg for seg in _split_top_level(s, "::") if seg]
        if len(segs) > 2:
            pruned = [seg for seg in segs[:-2] if seg not in _DROP_NS_SEGMENTS] + segs[-2:]
            segs = pruned
        if len(segs) > 2:
            # Keep last 2 segments (Class::method), or 3 if ending in operator()
            keep = 3 if segs[-1].startswith("operator") else 2
            s = "::".join(segs[-keep:])
        else:
            s = "::".join(segs)

    return _trunc(s, max_chars)


def render_trace_svg(
    after: dict[str, Any],
    *,
    before: dict[str, Any] | None = None,
    theme: str = "dark",
) -> str:
    """Render Phase-Split & Top-10 Sinks SVG card (supports single or --vs before/after)."""
    if theme not in SVG_THEMES:
        raise ValueError(f"Unsupported SVG theme {theme!r}")
    c = SVG_THEMES[theme]

    width = 980
    pad = 20
    inner_w = width - 2 * pad
    parts: list[str] = []

    tr = after.get("trace") or {}
    ast = after.get("ast_stats") or {}
    obj = after.get("object") or {}
    timing = after.get("timing") or {}
    smells = list(after.get("smells") or [])

    b_tr = (before or {}).get("trace") or {}
    b_smells = list((before or {}).get("smells") or []) if before else []

    a_exec, a_fe, a_slices = _compute_phase_slices(tr)
    b_exec, b_fe, b_slices = _compute_phase_slices(b_tr) if before else (0.0, 0.0, [])

    label = str(after.get("label") or after.get("input") or "trace")
    title = f"BSSan -ftime-trace — {label}"

    phase_colors = {
        "Source": c["cyan"],
        "InstantiateClass": c["blue"],
        "InstantiateFunction": c["purple"],
        "EvaluateAs*": c["teal"],
        "CodeGen": c["amber"],
        "DebugType": c["pink"],
        "OptModule": c["orange"],
        "CodeGenPasses": c["bad"],
        "Other": c["slate"],
    }

    # Header
    y = 20.0
    mode_tag = "Before vs After" if before else "Single-TU Profile"
    parts.append(
        f'  <text x="{pad}" y="{y + 16}" fill="{c["fg"]}" font-family="{_SANS}" '
        f'font-size="16" font-weight="700">BSSan -ftime-trace'
        f'<tspan dx="10" fill="{c["muted"]}" font-family="{_SANS}" font-size="12" font-weight="500">'
        f'{mode_tag}</tspan></text>'
    )
    sub_bits = [_trunc(label, 56)]
    if timing.get("rss_mb") is not None:
        sub_bits.append(f"RSS {timing['rss_mb']:.0f} MB")
    if ast.get("ast_alloc_bytes") is not None:
        sub_bits.append(f"AST {ast['ast_alloc_bytes'] / (1024 * 1024):.1f} MB")
    if ast.get("class_tpl_specs") is not None:
        sub_bits.append(f"ClsTpl {ast['class_tpl_specs']:,}")
    if obj.get("obj_bytes") is not None:
        sub_bits.append(f".o {_fmt_bytes(obj['obj_bytes'])}")
    parts.append(
        f'  <text x="{pad}" y="{y + 35}" fill="{c["muted"]}" font-family="{_MONO}" '
        f'font-size="10.5">{_esc("  ·  ".join(sub_bits))}</text>'
    )

    # Top-right hero time badge
    if before and b_exec > 0:
        dp = ((a_exec - b_exec) / b_exec) * 100.0
        fg, bg = _delta_colors(dp, c)
        hero_txt = f"{b_exec:,.0f} {_ARROW} {a_exec:,.0f} ms ({_fmt_pct(dp)})"
        ps, _ = _pill(
            width - pad, y + 3, hero_txt, fg, bg, border=fg, height=24.0, font_size=11.0, align_right=True
        )
        parts.append(ps)
    elif a_exec > 0:
        ps, _ = _pill(
            width - pad,
            y + 3,
            f"ExecuteCompiler {a_exec:,.1f} ms",
            c["blue"],
            c["blue_bg"],
            border=c["blue"],
            height=24.0,
            font_size=11.0,
            align_right=True,
        )
        parts.append(ps)

    y += 46.0

    # Smell pill strip
    smell_by_id = {s["id"]: s for s in smells}
    b_smell_by_id = {s["id"]: s for s in b_smells}
    pill_x = float(pad)
    short_smell_names = {
        "dual-path-instantiation": "dual-path",
        "std-tuple-recursive-blowup": "std::_Nth_type / tuple",
        "backend-dominated-codegen": "backend-dominated",
        "max-cfg-cliff": "MaxCFG cliff (>500)",
        "lambda-pack-explosion": "lambda pack (>50x)",
    }
    pill_specs: list[tuple[str, str, str]] = []
    if before:
        all_ids = list(dict.fromkeys([*b_smell_by_id.keys(), *smell_by_id.keys()]))
        for sid in all_ids:
            sname = short_smell_names.get(sid, sid)
            if sid in b_smell_by_id and sid not in smell_by_id:
                pill_specs.append((f"\u2713 FIXED: {sname}", c["good"], c["good_bg"]))
            elif sid not in b_smell_by_id and sid in smell_by_id:
                pill_specs.append((f"+ NEW: {sname}", c["bad"], c["bad_bg"]))
            else:
                pill_specs.append((f"! {sname}", c["warn"], c["warn_bg"]))
    else:
        for sid in smell_by_id:
            sname = short_smell_names.get(sid, sid)
            pill_specs.append((f"! {sname}", c["bad"], c["bad_bg"]))

    if not pill_specs:
        pill_specs.append(("\u2713 No Pass 3 smells detected", c["good"], c["good_bg"]))

    for ptxt, pfg, pbg in pill_specs[:4]:
        ps, pw = _pill(
            pill_x, y, ptxt, pfg, pbg, border=pfg, height=20.0, font_size=10.0, mono=True
        )
        parts.append(ps)
        pill_x += pw + 8.0

    y += 30.0

    # Top Strip: Stacked Phase Breakdown Panel (clean single-row legend without ms numbers)
    has_before = before is not None and b_exec > 0
    b_slice_map = {nm: raw for nm, raw, _ in b_slices}
    active_phase_names = [
        nm for nm, raw, _ in a_slices if raw > 0 or b_slice_map.get(nm, 0.0) > 0
    ]
    phase_panel_h = 112.0 if has_before else 84.0
    parts.append(
        f'  <rect x="{pad}" y="{y:.1f}" width="{inner_w}" height="{phase_panel_h:.1f}" rx="8" '
        f'fill="{c["panel"]}" stroke="{c["border"]}" stroke-width="1"/>'
    )
    parts.append(
        f'  <text x="{pad + 14}" y="{y + 20:.1f}" fill="{c["fg"]}" font-family="{_SANS}" '
        f'font-size="12.5" font-weight="600">Phase Breakdown (Frontend + Backend)</text>'
    )

    bar_x = pad + 88.0
    bar_w = inner_w - 220.0
    max_exec = max(a_exec, b_exec, 1.0)

    def _draw_phase_bar(row_y: float, tag: str, tot: float, fe: float, slices: list[tuple[str, float, float]]) -> None:
        parts.append(
            f'  <text x="{pad + 14}" y="{row_y + 15:.1f}" fill="{c["fg"]}" '
            f'font-family="{_MONO}" font-size="11" font-weight="600">{_esc(tag)}</text>'
        )
        parts.append(
            f'  <rect x="{bar_x:.1f}" y="{row_y + 2:.1f}" width="{bar_w:.1f}" height="18" '
            f'rx="4" fill="{c["track"]}"/>'
        )
        scaled_w = max(4.0, (tot / max_exec) * bar_w) if tot > 0 else 0.0
        vis_sum = sum(v for _, _, v in slices)
        if vis_sum > 0 and scaled_w > 0:
            sx = bar_x
            for nm, _, vis in slices:
                if vis <= 0:
                    continue
                sw = (vis / vis_sum) * scaled_w
                if sw >= 0.8:
                    parts.append(
                        f'  <rect x="{sx:.1f}" y="{row_y + 2:.1f}" width="{sw:.1f}" height="18" '
                        f'rx="2" fill="{phase_colors.get(nm, c["slate"])}"/>'
                    )
                    sx += sw
            if 0 < fe < tot:
                fe_x = bar_x + (fe / tot) * scaled_w
                parts.append(
                    f'  <line x1="{fe_x:.1f}" y1="{row_y:.1f}" x2="{fe_x:.1f}" y2="{row_y + 22:.1f}" '
                    f'stroke="{c["fg"]}" stroke-width="1.5" stroke-opacity="0.7"/>'
                )
        fe_pct = (fe / tot * 100.0) if tot > 0 else 0.0
        parts.append(
            f'  <text x="{pad + inner_w - 14:.1f}" y="{row_y + 15:.1f}" text-anchor="end" '
            f'fill="{c["fg"]}" font-family="{_MONO}" font-size="10.5">'
            f'{tot:,.0f} ms (FE {fe_pct:.0f}%)</text>'
        )

    if has_before:
        _draw_phase_bar(y + 30.0, "Before", b_exec, b_fe, b_slices)
        _draw_phase_bar(y + 58.0, "After", a_exec, a_fe, a_slices)
        leg_y = y + 96.0
    else:
        _draw_phase_bar(y + 30.0, "Total", a_exec, a_fe, a_slices)
        leg_y = y + 68.0

    # Clean single-row phase name legend (no inline X->Yms clutter)
    lx = pad + 14.0
    for nm in active_phase_names:
        item_w = len(nm) * 5.8 + 26.0
        if lx + item_w > pad + inner_w - 10:
            break
        parts.append(
            f'  <rect x="{lx:.1f}" y="{leg_y - 8:.1f}" width="9" height="9" rx="2" '
            f'fill="{phase_colors.get(nm, c["slate"])}"/>'
        )
        parts.append(
            f'  <text x="{lx + 13:.1f}" y="{leg_y:.1f}" fill="{c["muted"]}" '
            f'font-family="{_SANS}" font-size="10">{_esc(nm)}</text>'
        )
        lx += item_w

    y += phase_panel_h + 14.0

    # Bottom Dual Panels (side-by-side)
    gap = 16.0
    half_w = (inner_w - gap) / 2.0  # 462px

    # Prepare Left Panel rows: Slowest C++ Templates (Frontend) — union of Before + After sorted by max(before, after)
    a_self_rows = list(tr.get("top_families_by_self_time") or [])
    b_self_rows = list(b_tr.get("top_families_by_self_time") or [])
    fe_items: list[tuple[str, float, float | None]] = []

    if a_self_rows or b_self_rows:
        a_self_map: dict[tuple[str, str], float] = {}
        for r in a_self_rows:
            k = (str(r.get("kind", "")), str(r.get("family") or ""))
            a_self_map[k] = max(a_self_map.get(k, 0.0), float(r.get("self_ms") or 0.0))
        b_self_map: dict[tuple[str, str], float] = {}
        for r in b_self_rows:
            k = (str(r.get("kind", "")), str(r.get("family") or ""))
            b_self_map[k] = max(b_self_map.get(k, 0.0), float(r.get("self_ms") or 0.0))

        if has_before:
            all_fe_keys = sorted(
                set(a_self_map.keys()) | set(b_self_map.keys()),
                key=lambda k: (-max(a_self_map.get(k, 0.0), b_self_map.get(k, 0.0)), k[1]),
            )
            for k in all_fe_keys[:10]:
                fe_items.append((k[1], a_self_map.get(k, 0.0), b_self_map.get(k, 0.0)))
        else:
            for r in a_self_rows[:10]:
                fe_items.append((str(r.get("family") or ""), float(r.get("self_ms") or 0.0), None))
    else:
        for r in (tr.get("top_templates_by_time") or [])[:10]:
            fe_items.append((str(r.get("name") or ""), float(r.get("total_ms") or 0.0), None))

    # Prepare Right Panel rows: Slowest Optimizer Sinks (LLVM Backend) — union of Before + After sorted by max(before, after)
    a_opt_list = list(tr.get("top_opt_function_families") or [])
    if not a_opt_list:
        a_opt_list = [
            {"family": r.get("demangled") or r.get("symbol", ""), "total_ms": r.get("total_ms", 0.0)}
            for r in (tr.get("top_opt_functions") or [])
        ]
    b_opt_list = list(b_tr.get("top_opt_function_families") or [])
    if not b_opt_list:
        b_opt_list = [
            {"family": r.get("demangled") or r.get("symbol", ""), "total_ms": r.get("total_ms", 0.0)}
            for r in (b_tr.get("top_opt_functions") or [])
        ]

    a_opt_map: dict[str, float] = {}
    for r in a_opt_list:
        nm = str(r.get("family") or "")
        if nm:
            a_opt_map[nm] = max(a_opt_map.get(nm, 0.0), float(r.get("total_ms") or 0.0))
    b_opt_map: dict[str, float] = {}
    for r in b_opt_list:
        nm = str(r.get("family") or "")
        if nm:
            b_opt_map[nm] = max(b_opt_map.get(nm, 0.0), float(r.get("total_ms") or 0.0))

    a_pass_map: dict[str, float] = {
        str(r.get("name") or ""): float(r.get("total_ms") or 0.0)
        for r in (tr.get("top_run_passes") or [])
        if r.get("name")
    }
    b_pass_map: dict[str, float] = {
        str(r.get("name") or ""): float(r.get("total_ms") or 0.0)
        for r in (b_tr.get("top_run_passes") or [])
        if r.get("name")
    }

    be_opt_rows: list[tuple[str, str, float, float | None]] = []
    be_pass_rows: list[tuple[str, str, float, float | None]] = []
    if has_before:
        for nm in sorted(
            set(a_opt_map) | set(b_opt_map),
            key=lambda k: (-max(a_opt_map.get(k, 0.0), b_opt_map.get(k, 0.0)), k),
        ):
            be_opt_rows.append(("opt", nm, a_opt_map.get(nm, 0.0), b_opt_map.get(nm, 0.0)))
        for nm in sorted(
            set(a_pass_map) | set(b_pass_map),
            key=lambda k: (-max(a_pass_map.get(k, 0.0), b_pass_map.get(k, 0.0)), k),
        ):
            be_pass_rows.append(("pass", nm, a_pass_map.get(nm, 0.0), b_pass_map.get(nm, 0.0)))
    else:
        for nm, val in sorted(a_opt_map.items(), key=lambda kv: (-kv[1], kv[0])):
            be_opt_rows.append(("opt", nm, val, None))
        for nm, val in sorted(a_pass_map.items(), key=lambda kv: (-kv[1], kv[0])):
            be_pass_rows.append(("pass", nm, val, None))

    opt_cap = 6 if be_pass_rows else 10
    pass_cap = 10 - min(len(be_opt_rows), opt_cap)
    be_items = sorted(
        [*be_opt_rows[:opt_cap], *be_pass_rows[:pass_cap]],
        key=lambda row: (-max(row[2], row[3] or 0.0), row[1]),
    )

    sink_row_h = 30.0
    max_rows = max(len(fe_items), len(be_items), 1)
    dual_h = 44.0 + max_rows * sink_row_h + 12.0

    def _fmt_vs_ms(a_val: float, b_val: float | None) -> tuple[str, str]:
        if b_val is None:
            return (f"{a_val:.1f} ms", c["muted"])
        if b_val > 0 and a_val <= 0.05:
            return (f"{b_val:.0f}{_ARROW}0 ms ({_MINUS}100%)", c["good"])
        if b_val <= 0.05 and a_val > 0:
            return (f"0{_ARROW}{a_val:.0f} ms (new)", c["bad"])
        if b_val > 0:
            dp = ((a_val - b_val) / b_val) * 100.0
            vfg, _ = _delta_colors(dp, c)
            return (f"{b_val:.0f}{_ARROW}{a_val:.0f} ms ({_fmt_pct(dp, 0)})", vfg)
        return (f"{a_val:.1f} ms", c["muted"])

    # Left panel container: Slowest C++ Templates (Frontend)
    lx = float(pad)
    parts.append(
        f'  <rect x="{lx:.1f}" y="{y:.1f}" width="{half_w:.1f}" height="{dual_h:.1f}" rx="8" '
        f'fill="{c["panel"]}" stroke="{c["border"]}" stroke-width="1"/>'
    )
    parts.append(
        f'  <text x="{lx + 14:.1f}" y="{y + 22:.1f}" fill="{c["fg"]}" font-family="{_SANS}" '
        f'font-size="12.5" font-weight="600">Slowest C++ Templates (Frontend)</text>'
    )
    if has_before:
        parts.append(
            _draw_legend([("Before", c["slate"]), ("After", c["blue"])], lx + half_w - 12, y + 21.0, c)
        )

    if fe_items:
        fe_max = max(max(a, b or 0.0) for _, a, b in fe_items)
        if fe_max <= 0:
            fe_max = 1.0
        ry = y + 36.0
        sbar_x = lx + 14.0
        sbar_w = half_w - 28.0
        for fam, a_val, b_val in fe_items:
            short_nm = _shorten_cpp_symbol(fam, max_chars=34)
            parts.append(
                f'  <text x="{sbar_x:.1f}" y="{ry + 11:.1f}" fill="{c["fg"]}" '
                f'font-family="{_MONO}" font-size="10">{_esc(short_nm)}</text>'
            )
            val_label, vfg = _fmt_vs_ms(a_val, b_val)
            parts.append(
                f'  <text x="{lx + half_w - 12:.1f}" y="{ry + 11:.1f}" text-anchor="end" '
                f'fill="{vfg}" font-family="{_MONO}" font-size="9.5" font-weight="600">{_esc(val_label)}</text>'
            )
            parts.append(
                f'  <rect x="{sbar_x:.1f}" y="{ry + 15:.1f}" width="{sbar_w:.1f}" height="8" rx="2" fill="{c["track"]}"/>'
            )
            if has_before and b_val is not None:
                if b_val > 0:
                    bw_b = max(2.0, (b_val / fe_max) * sbar_w)
                    parts.append(
                        f'  <rect x="{sbar_x:.1f}" y="{ry + 15:.1f}" width="{bw_b:.1f}" height="4" rx="1.5" fill="{c["slate"]}"/>'
                    )
                if a_val > 0:
                    bw_a = max(2.0, (a_val / fe_max) * sbar_w)
                    parts.append(
                        f'  <rect x="{sbar_x:.1f}" y="{ry + 19:.1f}" width="{bw_a:.1f}" height="4" rx="1.5" fill="{c["blue"]}"/>'
                    )
            else:
                bw_a = max(2.0, (a_val / fe_max) * sbar_w)
                parts.append(
                    f'  <rect x="{sbar_x:.1f}" y="{ry + 15:.1f}" width="{bw_a:.1f}" height="8" rx="2" fill="{c["blue"]}"/>'
                )
            ry += sink_row_h
    else:
        parts.append(
            f'  <text x="{lx + half_w / 2:.1f}" y="{y + 64:.1f}" text-anchor="middle" '
            f'fill="{c["muted"]}" font-family="{_SANS}" font-size="11">No frontend template events captured.</text>'
        )

    # Right panel container: Slowest Optimizer Sinks (LLVM Backend)
    rx = lx + half_w + gap
    parts.append(
        f'  <rect x="{rx:.1f}" y="{y:.1f}" width="{half_w:.1f}" height="{dual_h:.1f}" rx="8" '
        f'fill="{c["panel"]}" stroke="{c["border"]}" stroke-width="1"/>'
    )
    parts.append(
        f'  <text x="{rx + 14:.1f}" y="{y + 22:.1f}" fill="{c["fg"]}" font-family="{_SANS}" '
        f'font-size="12.5" font-weight="600">Slowest Optimizer Sinks (LLVM Backend)</text>'
    )
    parts.append(
        _draw_legend([("Function", c["orange"]), ("LLVM Pass", c["purple"])], rx + half_w - 12, y + 21.0, c)
    )

    if be_items:
        be_max = max(max(a, b or 0.0) for _, _, a, b in be_items)
        if be_max <= 0:
            be_max = 1.0
        ry = y + 36.0
        sbar_x = rx + 14.0
        sbar_w = half_w - 28.0
        for kind, nm, a_val, b_val in be_items:
            col = c["orange"] if kind == "opt" else c["purple"]
            disp_nm = _shorten_cpp_symbol(nm, max_chars=32) if kind == "opt" else _trunc(nm, 32)
            parts.append(
                f'  <circle cx="{sbar_x + 4:.1f}" cy="{ry + 7.5:.1f}" r="3.5" fill="{col}"/>'
            )
            parts.append(
                f'  <text x="{sbar_x + 12:.1f}" y="{ry + 11:.1f}" fill="{c["fg"]}" '
                f'font-family="{_MONO}" font-size="10">{_esc(disp_nm)}</text>'
            )
            val_label, vfg = _fmt_vs_ms(a_val, b_val)
            parts.append(
                f'  <text x="{rx + half_w - 12:.1f}" y="{ry + 11:.1f}" text-anchor="end" '
                f'fill="{vfg}" font-family="{_MONO}" font-size="9.5" font-weight="600">{_esc(val_label)}</text>'
            )
            parts.append(
                f'  <rect x="{sbar_x:.1f}" y="{ry + 15:.1f}" width="{sbar_w:.1f}" height="8" rx="2" fill="{c["track"]}"/>'
            )
            if has_before and b_val is not None:
                if b_val > 0:
                    bw_b = max(2.0, (b_val / be_max) * sbar_w)
                    parts.append(
                        f'  <rect x="{sbar_x:.1f}" y="{ry + 15:.1f}" width="{bw_b:.1f}" height="4" rx="1.5" fill="{c["slate"]}"/>'
                    )
                if a_val > 0:
                    bw_a = max(2.0, (a_val / be_max) * sbar_w)
                    parts.append(
                        f'  <rect x="{sbar_x:.1f}" y="{ry + 19:.1f}" width="{bw_a:.1f}" height="4" rx="1.5" fill="{col}"/>'
                    )
            else:
                bw_a = max(2.0, (a_val / be_max) * sbar_w)
                parts.append(
                    f'  <rect x="{sbar_x:.1f}" y="{ry + 15:.1f}" width="{bw_a:.1f}" height="8" rx="2" fill="{col}"/>'
                )
            ry += sink_row_h
    else:
        parts.append(
            f'  <text x="{rx + half_w / 2:.1f}" y="{y + 64:.1f}" text-anchor="middle" '
            f'fill="{c["muted"]}" font-family="{_SANS}" font-size="11">No LLVM backend OptFunction/RunPass events.</text>'
        )

    y += dual_h + 14.0
    parts.append(
        f'  <line x1="{pad}" y1="{y:.1f}" x2="{width - pad}" y2="{y:.1f}" stroke="{c["line"]}" stroke-width="1"/>'
    )
    y += 18.0
    parts.append(
        f'  <text x="{pad}" y="{y:.1f}" fill="{c["muted"]}" font-family="{_SANS}" font-size="10">'
        f'BSSan trace · interval-stack exclusive SELF time &amp; batch-demangled LLVM backend sinks</text>'
    )
    parts.append(
        f'  <text x="{width - pad}" y="{y:.1f}" text-anchor="end" fill="{c["muted"]}" '
        f'font-family="{_MONO}" font-size="10">theme={theme}</text>'
    )
    return _svg_shell(width, y + 16.0, title, c, parts)


# =============================================================================
# 3. DIFF SVG: Before / After Delta Tornado + Banned-Header Scorecard
# =============================================================================


def _short_culprit_name(path_str: str) -> str:
    """Keep short paths intact (`lib/util.hpp`), trim long prefixes to filename."""
    s = path_str.replace("\\", "/")
    if len(s) <= 26:
        return s
    return s.rsplit("/", 1)[-1]


def _extract_banned_scorecard(
    before_snap: dict[str, Any] | None,
    after_snap: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    """
    Build exact per-banned-header Before -> After blast-radius & culprit scorecard.
    Sorted by: eliminated wins first, then biggest reduction, then increased/added,
    then highest remaining blast radius.
    """

    def _collect(snap: dict[str, Any] | None) -> tuple[
        dict[str, set[str]],  # banned -> set of infected headers
        dict[str, Counter[str]],  # banned -> Counter(culprit_file -> infected_count)
    ]:
        b_hdrs: dict[str, set[str]] = defaultdict(set)
        b_culs: dict[str, Counter[str]] = defaultdict(Counter)
        if not snap:
            return b_hdrs, b_culs
        p1 = snap.get("pass1") or {}
        for h in p1.get("headers") or []:
            hname = str(h.get("header") or "")
            banned_dict = h.get("banned") or {}
            culprits_dict = h.get("banned_culprits") or {}
            for bname, chain in banned_dict.items():
                bn = str(bname)
                b_hdrs[bn].add(hname)
                culprit = culprits_dict.get(bname)
                if not culprit and isinstance(chain, list) and len(chain) >= 2:
                    culprit = str(chain[-2])
                if not culprit:
                    culprit = hname
                b_culs[bn][str(culprit)] += 1
        return b_hdrs, b_culs

    b_hdrs, b_culs = _collect(before_snap)
    a_hdrs, a_culs = _collect(after_snap)
    has_before = before_snap is not None

    rows: list[dict[str, Any]] = []
    for bn in sorted(set(b_hdrs) | set(a_hdrs)):
        b_cnt = len(b_hdrs.get(bn, set()))
        a_cnt = len(a_hdrs.get(bn, set()))
        bc = b_culs.get(bn, Counter())
        ac = a_culs.get(bn, Counter())

        fixed_culs = [c for c, _ in bc.most_common() if c not in ac]
        rem_culs = [c for c, _ in ac.most_common() if c in bc or not has_before]
        added_culs = [c for c, _ in ac.most_common() if has_before and c not in bc]

        if not has_before:
            status = "unchanged"
            pct: float | None = None
            sort_group = 3
            sort_mag = -a_cnt
        elif b_cnt > 0 and a_cnt == 0:
            status = "eliminated"
            pct = -100.0
            sort_group = 0
            sort_mag = -b_cnt
        elif b_cnt > 0 and a_cnt < b_cnt:
            status = "reduced"
            pct = round(((a_cnt - b_cnt) / b_cnt) * 100.0, 1)
            sort_group = 1
            sort_mag = -(b_cnt - a_cnt)
        elif a_cnt > b_cnt:
            status = "increased"
            pct = round(((a_cnt - b_cnt) / b_cnt) * 100.0, 1) if b_cnt > 0 else None
            sort_group = 2
            sort_mag = -(a_cnt - b_cnt)
        else:
            status = "unchanged"
            pct = 0.0
            sort_group = 3
            sort_mag = -a_cnt

        rows.append(
            {
                "banned": bn,
                "label": f"<{bn}>",
                "before_cnt": b_cnt,
                "after_cnt": a_cnt,
                "status": status,
                "pct": pct,
                "fixed_culprits": fixed_culs,
                "remaining_culprits": rem_culs,
                "added_culprits": added_culs,
                "_sort_key": (sort_group, sort_mag, -max(b_cnt, a_cnt), bn),
            }
        )

    rows.sort(key=lambda r: r["_sort_key"])
    return rows


def render_diff_svg(
    diff_data: dict[str, Any],
    *,
    snapshots: list[dict[str, Any]] | None = None,
    theme: str = "dark",
) -> str:
    """Render 2-panel Before/After Delta Tornado + Heavy Stdlib/SIMD Poison Scorecard."""
    if theme not in SVG_THEMES:
        raise ValueError(f"Unsupported SVG theme {theme!r}")
    c = SVG_THEMES[theme]

    width = 980
    pad = 20
    inner_w = width - 2 * pad
    parts: list[str] = []

    labels: list[str] = list(diff_data.get("labels") or ["before", "after"])
    base_lbl = labels[0] if labels else "before"
    cand_lbl = labels[-1] if len(labels) >= 2 else base_lbl
    title = f"BSSan Diff — {base_lbl} {_ARROW} {cand_lbl}"

    # Collect Tornado items from Pass 1 and Pass 3
    p1_rows: list[tuple[str, str, float, str]] = []
    for row in (diff_data.get("pass1", {}).get("headers") or [])[:10]:
        vals = row.get("pp_loc") or []
        if len(vals) >= 2 and vals[0] is not None and vals[-1] is not None:
            bv, cv = int(vals[0]), int(vals[-1])
            if bv == cv:
                continue
            pct = ((cv - bv) / bv * 100.0) if bv else 0.0
            p1_rows.append(
                (
                    str(row.get("header") or ""),
                    "PP LOC",
                    pct,
                    f"{_fmt_num_compact(bv)} {_ARROW} {_fmt_num_compact(cv)} ({_fmt_pct(pct)})",
                )
            )

    p3_metric_meta = [
        ("ast_alloc_bytes", "AST mem", "bytes"),
        ("class_tpl_specs", "ClsTpl", ""),
        ("template_spec_types", "TplTyp", ""),
        ("subst_tpl_parm_types", "Subst", ""),
        ("stmts_total", "Stmts", ""),
        ("max_cfg_blocks", "MaxCFG", ""),
        ("max_instantiation_depth", "MaxDepth", ""),
        ("obj_bytes", ".o size", "bytes"),
        ("sec_text", ".text", "bytes"),
        ("sec_strtab", ".strtab", "bytes"),
        ("total_mangled_name_bytes", "mangled", "bytes"),
        ("rss_mb", "Peak RSS", "mb"),
        ("fe_ms", "FE ms", "ms"),
        ("be_ms", "BE ms", "ms"),
    ]
    p3_rows: list[tuple[str, str, float, str]] = []
    p3_tus = diff_data.get("pass3", {}).get("tus") or []
    multi_tu = len(p3_tus) > 1
    for tu_entry in p3_tus[:3]:
        tu_short = Path(str(tu_entry.get("tu") or "tu")).name
        metrics = tu_entry.get("metrics") or {}
        for mkey, mlabel, munit in p3_metric_meta:
            md = metrics.get(mkey)
            if not md:
                continue
            vals = md.get("values") or []
            if len(vals) < 2 or vals[0] is None or vals[-1] is None:
                continue
            bv, cv = float(vals[0]), float(vals[-1])
            pct = ((cv - bv) / bv * 100.0) if bv else 0.0
            lbl = f"{tu_short} · {mlabel}" if multi_tu else mlabel
            p3_rows.append(
                (
                    lbl,
                    tu_short,
                    pct,
                    f"{_fmt_num_compact(bv, munit)} {_ARROW} {_fmt_num_compact(cv, munit)} ({_fmt_pct(pct)})",
                )
            )
    # Surface the largest Pass 3 wins & regressions across ALL TUs
    nonzero_p3 = sorted((r for r in p3_rows if abs(r[2]) >= 0.05), key=lambda r: -abs(r[2]))
    p3_display = (nonzero_p3 if nonzero_p3 else p3_rows)[:12]

    # Header
    y = 20.0
    parts.append(
        f'  <text x="{pad}" y="{y + 16}" fill="{c["fg"]}" font-family="{_SANS}" '
        f'font-size="16" font-weight="700">BSSan Before / After Diff'
        f'<tspan dx="10" fill="{c["muted"]}" font-family="{_MONO}" font-size="12" font-weight="500">'
        f'{_esc(_trunc(f"{base_lbl} {_ARROW} {cand_lbl}", 52))}</tspan></text>'
    )
    p1_changed = len(diff_data.get("pass1", {}).get("headers") or [])
    p2_new = len(diff_data.get("pass2", {}).get("new_findings") or [])
    p2_fixed = len(diff_data.get("pass2", {}).get("fixed_findings") or [])
    p3_cnt = len(p3_tus)
    sub = f"Pass 1: {p1_changed} header delta(s)  ·  Pass 2: +{p2_new} new / -{p2_fixed} fixed  ·  Pass 3: {p3_cnt} TU(s)"
    parts.append(
        f'  <text x="{pad}" y="{y + 35}" fill="{c["muted"]}" font-family="{_SANS}" '
        f'font-size="11">{_esc(sub)}</text>'
    )

    y += 48.0
    parts.append(
        f'  <line x1="{pad}" y1="{y:.1f}" x2="{width - pad}" y2="{y:.1f}" stroke="{c["line"]}" stroke-width="1"/>'
    )
    y += 14.0

    # Panel A: Delta Tornado
    tornado_sections: list[tuple[str, list[tuple[str, str, float, str]]]] = []
    if p1_rows:
        tornado_sections.append(("Pass 1 — Preprocessed LOC Deltas", p1_rows))
    if p3_display:
        tornado_sections.append(("Pass 3 — Deterministic AST / Object / Trace Deltas", p3_display))

    all_t_pcts = [abs(r[2]) for _, grp in tornado_sections for r in grp]
    scale_pct = max(25.0, min(150.0, max(all_t_pcts, default=25.0)))

    t_row_h = 24.0
    t_sec_h = 22.0
    if tornado_sections:
        panel_a_h = 42.0 + sum(t_sec_h + len(grp) * t_row_h + 8.0 for _, grp in tornado_sections) + 6.0
    else:
        panel_a_h = 84.0

    parts.append(
        f'  <rect x="{pad}" y="{y:.1f}" width="{inner_w}" height="{panel_a_h:.1f}" rx="8" '
        f'fill="{c["panel"]}" stroke="{c["border"]}" stroke-width="1"/>'
    )
    parts.append(
        f'  <text x="{pad + 14}" y="{y + 22:.1f}" fill="{c["fg"]}" font-family="{_SANS}" '
        f'font-size="12.5" font-weight="600">Delta Tornado (Before {_ARROW} After)</text>'
    )

    lbl_x = pad + 14.0
    chart_l = pad + 296.0
    chart_w = 340.0
    x_zero = chart_l + chart_w / 2.0
    half_span = chart_w / 2.0 - 8.0
    readout_rx = pad + inner_w - 14.0

    parts.append(
        f'  <text x="{chart_l:.1f}" y="{y + 22:.1f}" fill="{c["good"]}" '
        f'font-family="{_SANS}" font-size="10" font-weight="600">\u2190 improved</text>'
    )
    parts.append(
        f'  <text x="{x_zero:.1f}" y="{y + 22:.1f}" text-anchor="middle" fill="{c["muted"]}" '
        f'font-family="{_MONO}" font-size="10">0%</text>'
    )
    parts.append(
        f'  <text x="{chart_l + chart_w:.1f}" y="{y + 22:.1f}" text-anchor="end" fill="{c["bad"]}" '
        f'font-family="{_SANS}" font-size="10" font-weight="600">regressed \u2192</text>'
    )

    if tornado_sections:
        spine_top = y + 32.0
        spine_bot = y + panel_a_h - 10.0
        parts.append(
            f'  <line x1="{x_zero:.1f}" y1="{spine_top:.1f}" x2="{x_zero:.1f}" y2="{spine_bot:.1f}" '
            f'stroke="{c["border"]}" stroke-width="1.2"/>'
        )
        cy = y + 36.0
        for sec_title, srows in tornado_sections:
            parts.append(
                f'  <text x="{lbl_x:.1f}" y="{cy + 14:.1f}" fill="{c["muted"]}" '
                f'font-family="{_SANS}" font-size="10.5" font-weight="600">{_esc(sec_title)}</text>'
            )
            cy += t_sec_h
            for name, _, pct, readout in srows:
                parts.append(
                    f'  <text x="{lbl_x + 6:.1f}" y="{cy + 15:.1f}" fill="{c["fg"]}" '
                    f'font-family="{_MONO}" font-size="10.5">{_esc(_trunc(name, 36))}</text>'
                )
                parts.append(
                    f'  <rect x="{chart_l:.1f}" y="{cy + 5:.1f}" width="{chart_w:.1f}" height="13" '
                    f'rx="2.5" fill="{c["track"]}"/>'
                )
                clamped = max(-scale_pct, min(scale_pct, pct))
                bw = (abs(clamped) / scale_pct) * half_span
                if pct < -0.05:
                    bx = x_zero - max(2.5, bw)
                    parts.append(
                        f'  <rect x="{bx:.1f}" y="{cy + 5:.1f}" width="{max(2.5, bw):.1f}" height="13" '
                        f'rx="2.5" fill="{c["good"]}"/>'
                    )
                    rcol = c["good"]
                elif pct > 0.05:
                    parts.append(
                        f'  <rect x="{x_zero:.1f}" y="{cy + 5:.1f}" width="{max(2.5, bw):.1f}" height="13" '
                        f'rx="2.5" fill="{c["bad"]}"/>'
                    )
                    rcol = c["bad"]
                else:
                    parts.append(
                        f'  <circle cx="{x_zero:.1f}" cy="{cy + 11.5:.1f}" r="3" fill="{c["muted"]}"/>'
                    )
                    rcol = c["muted"]

                parts.append(
                    f'  <text x="{readout_rx:.1f}" y="{cy + 15:.1f}" text-anchor="end" '
                    f'fill="{rcol}" font-family="{_MONO}" font-size="10.5" font-weight="600">{_esc(readout)}</text>'
                )
                cy += t_row_h
            cy += 8.0
    else:
        parts.append(
            f'  <text x="{width / 2:.1f}" y="{y + 58:.1f}" text-anchor="middle" fill="{c["good"]}" '
            f'font-family="{_SANS}" font-size="12">Zero PP LOC or Pass 3 metric deltas between snapshots.</text>'
        )

    y += panel_a_h + 14.0

    # Panel B: Heavy Stdlib / SIMD Poison — Before -> After Scorecard
    before_snap = snapshots[0] if snapshots and len(snapshots) >= 2 else None
    after_snap = snapshots[-1] if snapshots else None
    scorecard = _extract_banned_scorecard(before_snap, after_snap)

    panel_b_title = (
        f"Heavy Stdlib / SIMD Poison — Before {_ARROW} After"
        if before_snap is not None
        else "Heavy Stdlib / SIMD Poison"
    )

    if not scorecard:
        panel_b_h = 74.0
        parts.append(
            f'  <rect x="{pad}" y="{y:.1f}" width="{inner_w}" height="{panel_b_h:.1f}" rx="8" '
            f'fill="{c["panel"]}" stroke="{c["border"]}" stroke-width="1"/>'
        )
        parts.append(
            f'  <text x="{pad + 14}" y="{y + 22:.1f}" fill="{c["fg"]}" font-family="{_SANS}" '
            f'font-size="12.5" font-weight="600">{_esc(panel_b_title)}</text>'
        )
        parts.append(
            f'  <text x="{pad + 14}" y="{y + 50:.1f}" fill="{c["good"]}" font-family="{_SANS}" '
            f'font-size="11.5" font-weight="600">\u2713 Zero banned stdlib or SIMD headers detected.</text>'
        )
    else:
        shown_sc = scorecard[:14]
        omitted_sc = len(scorecard) - len(shown_sc)
        sc_row_h = 30.0
        panel_b_h = 56.0 + len(shown_sc) * sc_row_h + (18.0 if omitted_sc > 0 else 8.0)

        parts.append(
            f'  <rect x="{pad}" y="{y:.1f}" width="{inner_w}" height="{panel_b_h:.1f}" rx="8" '
            f'fill="{c["panel"]}" stroke="{c["border"]}" stroke-width="1"/>'
        )
        parts.append(
            f'  <text x="{pad + 14}" y="{y + 22:.1f}" fill="{c["fg"]}" font-family="{_SANS}" '
            f'font-size="12.5" font-weight="600">{_esc(panel_b_title)}</text>'
        )
        parts.append(
            _draw_legend(
                [
                    ("Eliminated", c["good"]),
                    ("Reduced", c["teal"]),
                    ("Unchanged", c["warn"]),
                    ("Increased/Added", c["bad"]),
                ],
                pad + inner_w - 14,
                y + 21.0,
                c,
            )
        )

        # Column headers
        hdr_y = y + 42.0
        sc_lbl_x = pad + 14.0
        sc_bar_x = pad + 136.0
        sc_bar_w = 210.0
        sc_cnt_rx = sc_bar_x + sc_bar_w + 76.0
        sc_bdg_x = sc_cnt_rx + 12.0
        sc_bdg_w = 94.0
        sc_cul_x = sc_bdg_x + sc_bdg_w + 14.0

        parts.append(
            f'  <text x="{sc_lbl_x:.1f}" y="{hdr_y:.1f}" fill="{c["muted"]}" '
            f'font-family="{_SANS}" font-size="9.5" font-weight="600">BANNED HEADER</text>'
        )
        parts.append(
            f'  <text x="{sc_bar_x:.1f}" y="{hdr_y:.1f}" fill="{c["muted"]}" '
            f'font-family="{_SANS}" font-size="9.5" font-weight="600">INFECTED HEADERS (BEFORE / AFTER)</text>'
        )
        parts.append(
            f'  <text x="{sc_cul_x:.1f}" y="{hdr_y:.1f}" fill="{c["muted"]}" '
            f'font-family="{_SANS}" font-size="9.5" font-weight="600">PROJECT CULPRITS</text>'
        )

        max_inf = max(
            max(int(r["before_cnt"]), int(r["after_cnt"])) for r in shown_sc
        )
        if max_inf <= 0:
            max_inf = 1

        def _fmt_cul_list(items: list[str], limit: int = 2) -> str:
            short = [_short_culprit_name(x) for x in items[:limit]]
            extra = len(items) - len(short)
            out = ", ".join(short)
            if extra > 0:
                out += f" (+{extra})"
            return out

        ry = y + 50.0
        for idx, row in enumerate(shown_sc):
            if idx % 2 == 1:
                parts.append(
                    f'  <rect x="{pad + 8:.1f}" y="{ry:.1f}" width="{inner_w - 16:.1f}" height="{sc_row_h:.1f}" '
                    f'rx="4" fill="{c["panel_alt"]}" fill-opacity="0.55"/>'
                )
            st = row["status"]
            b_cnt = int(row["before_cnt"])
            a_cnt = int(row["after_cnt"])
            if st == "eliminated":
                st_fg, st_bg = c["good"], c["good_bg"]
                bdg_txt = "\u2713 ELIMINATED"
            elif st == "reduced":
                st_fg, st_bg = c["teal"], c["good_bg"]
                bdg_txt = _fmt_pct(row["pct"], 0)
            elif st == "increased":
                st_fg, st_bg = c["bad"], c["bad_bg"]
                bdg_txt = "+NEW" if b_cnt == 0 else _fmt_pct(row["pct"], 0)
            else:
                st_fg, st_bg = c["warn"], c["warn_bg"]
                bdg_txt = "0%" if before_snap is not None else f"{a_cnt} hdrs"

            # Left: banned header name
            parts.append(
                f'  <text x="{sc_lbl_x:.1f}" y="{ry + 19.0:.1f}" fill="{c["fg"]}" '
                f'font-family="{_MONO}" font-size="10.8" font-weight="600">{_esc(_trunc(row["label"], 17))}</text>'
            )

            # Middle: Before (muted ghost) vs After (bright solid) bar
            parts.append(
                f'  <rect x="{sc_bar_x:.1f}" y="{ry + 8.0:.1f}" width="{sc_bar_w:.1f}" height="14" '
                f'rx="3" fill="{c["track"]}"/>'
            )
            if before_snap is not None:
                if b_cnt > 0:
                    bw_b = max(2.5, (b_cnt / max_inf) * sc_bar_w)
                    parts.append(
                        f'  <rect x="{sc_bar_x:.1f}" y="{ry + 8.0:.1f}" width="{bw_b:.1f}" height="6" '
                        f'rx="2" fill="{c["slate"]}" fill-opacity="0.72"/>'
                    )
                if a_cnt > 0:
                    bw_a = max(2.5, (a_cnt / max_inf) * sc_bar_w)
                    parts.append(
                        f'  <rect x="{sc_bar_x:.1f}" y="{ry + 15.0:.1f}" width="{bw_a:.1f}" height="7" '
                        f'rx="2" fill="{st_fg}"/>'
                    )
                cnt_txt = f"{b_cnt} {_ARROW} {a_cnt}"
            else:
                if a_cnt > 0:
                    bw_a = max(2.5, (a_cnt / max_inf) * sc_bar_w)
                    parts.append(
                        f'  <rect x="{sc_bar_x:.1f}" y="{ry + 9.0:.1f}" width="{bw_a:.1f}" height="12" '
                        f'rx="2.5" fill="{st_fg}"/>'
                    )
                cnt_txt = f"{a_cnt}"

            parts.append(
                f'  <text x="{sc_cnt_rx:.1f}" y="{ry + 19.0:.1f}" text-anchor="end" fill="{c["fg"]}" '
                f'font-family="{_MONO}" font-size="10.2" font-weight="600">{_esc(cnt_txt)}</text>'
            )

            # Delta badge pill
            ps, _ = _pill(
                sc_bdg_x,
                ry + 6.0,
                bdg_txt,
                st_fg,
                st_bg,
                border=st_fg if st in ("eliminated", "increased") else None,
                width=sc_bdg_w,
                height=18.0,
                font_size=9.2,
            )
            parts.append(ps)

            # Right: concise inline project culprit summary
            fixed_culs: list[str] = row["fixed_culprits"]
            rem_culs: list[str] = row["remaining_culprits"]
            added_culs: list[str] = row["added_culprits"]

            cul_parts: list[str] = []
            if st == "eliminated" and fixed_culs:
                cul_txt = f"\u2713 fixed: {_fmt_cul_list(fixed_culs, 2)}"
                cul_parts.append(
                    f'<tspan fill="{c["good"]}">{_esc(_trunc(cul_txt, 58))}</tspan>'
                )
            elif st == "reduced":
                if fixed_culs and rem_culs:
                    f_s = _trunc(f"\u2713 fixed: {_fmt_cul_list(fixed_culs, 1)}", 29)
                    r_s = _trunc(f"via: {_fmt_cul_list(rem_culs, 1)}", 27)
                    cul_parts.append(f'<tspan fill="{c["good"]}">{_esc(f_s)}</tspan>')
                    cul_parts.append(f'<tspan fill="{c["muted"]}">  \u00b7  {_esc(r_s)}</tspan>')
                elif rem_culs:
                    cul_parts.append(
                        f'<tspan fill="{c["muted"]}">{_esc(_trunc("via: " + _fmt_cul_list(rem_culs, 2), 58))}</tspan>'
                    )
                elif fixed_culs:
                    fx_txt = "\u2713 fixed: " + _fmt_cul_list(fixed_culs, 2)
                    cul_parts.append(
                        f'<tspan fill="{c["good"]}">{_esc(_trunc(fx_txt, 58))}</tspan>'
                    )
            elif st == "increased":
                if added_culs:
                    a_s = _trunc(f"+added: {_fmt_cul_list(added_culs, 2)}", 36 if rem_culs else 58)
                    cul_parts.append(f'<tspan fill="{c["bad"]}">{_esc(a_s)}</tspan>')
                    if rem_culs:
                        r_s = _trunc(f"via: {_fmt_cul_list(rem_culs, 1)}", 20)
                        cul_parts.append(f'<tspan fill="{c["muted"]}">  \u00b7  {_esc(r_s)}</tspan>')
                elif rem_culs:
                    cul_parts.append(
                        f'<tspan fill="{c["bad"]}">{_esc(_trunc("via: " + _fmt_cul_list(rem_culs, 2), 58))}</tspan>'
                    )
            else:
                if rem_culs:
                    cul_parts.append(
                        f'<tspan fill="{c["muted"]}">{_esc(_trunc("via: " + _fmt_cul_list(rem_culs, 2), 58))}</tspan>'
                    )

            if cul_parts:
                parts.append(
                    f'  <text x="{sc_cul_x:.1f}" y="{ry + 19.0:.1f}" '
                    f'font-family="{_MONO}" font-size="9.6">{"".join(cul_parts)}</text>'
                )
            ry += sc_row_h

        if omitted_sc > 0:
            parts.append(
                f'  <text x="{sc_lbl_x:.1f}" y="{ry + 12.0:.1f}" fill="{c["muted"]}" '
                f'font-family="{_SANS}" font-size="9.5">+{omitted_sc} lower-impact banned header(s) omitted</text>'
            )

    y += panel_b_h + 14.0
    parts.append(
        f'  <line x1="{pad}" y1="{y:.1f}" x2="{width - pad}" y2="{y:.1f}" stroke="{c["line"]}" stroke-width="1"/>'
    )
    y += 18.0
    parts.append(
        f'  <text x="{pad}" y="{y:.1f}" fill="{c["muted"]}" font-family="{_SANS}" font-size="10">'
        f'BSSan diff · left=improved (trimmed), right=regressed · banned stdlib &amp; SIMD header scorecard</text>'
    )
    parts.append(
        f'  <text x="{width - pad}" y="{y:.1f}" text-anchor="end" fill="{c["muted"]}" '
        f'font-family="{_MONO}" font-size="10">theme={theme}</text>'
    )
    return _svg_shell(width, y + 16.0, title, c, parts)


# =============================================================================
# 4. BUILD SVG: Whole-Build Parallel Worker Swimlane Gantt + Slowest TUs
# =============================================================================


def _nice_time_ticks(max_s: float) -> list[float]:
    """Generate 5..8 clean human-readable X-axis time ticks in seconds."""
    if max_s <= 0:
        return [0.0, 1.0]
    candidates = [0.1, 0.2, 0.5, 1.0, 2.0, 5.0, 10.0, 15.0, 20.0, 30.0, 60.0, 120.0, 180.0, 300.0, 600.0, 1200.0]
    step = candidates[-1]
    for cand in candidates:
        if max_s / cand <= 8.5:
            step = cand
            break
    ticks: list[float] = [0.0]
    cur = step
    while cur < max_s - step * 0.15:
        ticks.append(round(cur, 3))
        cur += step
    return ticks


def _fmt_axis_sec(sec: float) -> str:
    if sec == 0:
        return "0s"
    if sec >= 10.0 or float(sec).is_integer():
        return f"{sec:.0f}s"
    return f"{sec:.1f}s"


def render_build_svg(
    report: dict[str, Any],
    *,
    before: dict[str, Any] | None = None,
    comparison: dict[str, Any] | None = None,
    theme: str = "dark",
) -> str:
    """
    Render whole-build Gantt Swimlane + Top-10 Slowest TUs & Directory Share card
    for `bssan build --svg` (supports both single build and `--vs` stacked mode).
    """
    if theme not in SVG_THEMES:
        raise ValueError(f"Unsupported SVG theme {theme!r}")
    c = SVG_THEMES[theme]

    width = 980
    pad = 20
    inner_w = width - 2 * pad
    parts: list[str] = []

    has_vs = before is not None
    label = str(report.get("label") or "build")
    b_label = str(before.get("label") or "before") if before else ""
    title = (
        f"BSSan Build Timeline — {b_label} {_ARROW} {label}"
        if has_vs
        else f"BSSan Build Timeline — {label}"
    )

    wall_s = float(report.get("wall_ms") or 0) / 1000.0
    cpu_s = float(report.get("total_cpu_ms") or 0) / 1000.0
    eff_par = float(report.get("effective_parallelism") or 0.0)
    peak_w = int(report.get("peak_concurrency") or 0)
    tail_s = float(report.get("idle_tail_ms") or 0) / 1000.0
    tu_cnt = int(report.get("tu_count") or 0)

    # Header
    y = 20.0
    hdr_sub = f"{b_label} {_ARROW} {label}" if has_vs else label
    parts.append(
        f'  <text x="{pad}" y="{y + 16}" fill="{c["fg"]}" font-family="{_SANS}" '
        f'font-size="16" font-weight="700">BSSan Whole-Build Timeline'
        f'<tspan dx="10" fill="{c["muted"]}" font-family="{_MONO}" font-size="12" font-weight="500">'
        f'{_esc(_trunc(hdr_sub, 48))}</tspan></text>'
    )

    if has_vs and before is not None:
        b_wall_s = float(before.get("wall_ms") or 0) / 1000.0
        b_cpu_s = float(before.get("total_cpu_ms") or 0) / 1000.0
        b_tus = int(before.get("tu_count") or 0)
        b_peak = int(before.get("peak_concurrency") or 0)
        sub_txt = (
            f"{b_tus:,} {_ARROW} {tu_cnt:,} TUs  ·  "
            f"Wall {b_wall_s:.1f}s {_ARROW} {wall_s:.1f}s  ·  "
            f"CPU {b_cpu_s:.1f}s {_ARROW} {cpu_s:.1f}s  ·  "
            f"Peak {b_peak} {_ARROW} {peak_w} workers"
        )
        wall_pct = (
            ((wall_s - b_wall_s) / b_wall_s) * 100.0 if b_wall_s > 0 else None
        )
        cpu_pct = (
            ((cpu_s - b_cpu_s) / b_cpu_s) * 100.0 if b_cpu_s > 0 else None
        )
        fg, bg = _delta_colors(wall_pct, c)
        hero_txt = f"{_fmt_pct(wall_pct, 0)} wall · {_fmt_pct(cpu_pct, 0)} CPU"
        ps, _ = _pill(
            width - pad, y + 3, hero_txt, fg, bg, border=fg, height=24.0, font_size=11.0, align_right=True
        )
        parts.append(ps)
    else:
        sub_txt = (
            f"{tu_cnt:,} compile TUs  ·  Wall {wall_s:.1f}s  ·  CPU {cpu_s:.1f}s  ·  "
            f"{eff_par:.2f}x parallelism  ·  Peak {peak_w} workers  ·  Idle tail {tail_s:.1f}s"
        )
        ps, _ = _pill(
            width - pad,
            y + 3,
            f"Wall {wall_s:.1f}s · {eff_par:.1f}x parallel",
            c["blue"],
            c["blue_bg"],
            border=c["blue"],
            height=24.0,
            font_size=11.0,
            align_right=True,
        )
        parts.append(ps)

    parts.append(
        f'  <text x="{pad}" y="{y + 35}" fill="{c["muted"]}" font-family="{_SANS}" '
        f'font-size="11">{_esc(_trunc(sub_txt, 108))}</text>'
    )

    y += 48.0
    parts.append(
        f'  <line x1="{pad}" y1="{y:.1f}" x2="{width - pad}" y2="{y:.1f}" stroke="{c["line"]}" stroke-width="1"/>'
    )
    y += 14.0

    # -------------------------------------------------------------------------
    # Top Panel: Parallel Worker Swimlane Gantt
    # -------------------------------------------------------------------------
    chart_x = pad + 48.0
    chart_w = inner_w - 66.0  # 874px
    max_lanes_cap = 24

    bands: list[tuple[str, dict[str, Any], str]] = []
    if has_vs and before is not None:
        bands.append(("BEFORE", before, c["slate"]))
        bands.append(("AFTER", report, c["blue"]))
    else:
        bands.append(("BUILD", report, c["blue"]))

    max_wall_ms = max(
        max((int(b_rep.get("wall_ms") or 0) for _, b_rep, _ in bands), default=0),
        1,
    )
    max_wall_s = max_wall_ms / 1000.0
    ticks = _nice_time_ticks(max_wall_s)

    def _band_metrics(b_rep: dict[str, Any]) -> tuple[int, int, float, float, float]:
        pk = max(1, int(b_rep.get("peak_concurrency") or 0))
        shown = min(pk, max_lanes_cap)
        omitted = max(0, pk - shown)
        if has_vs:
            lh = 9.5 if shown <= 12 else (7.5 if shown <= 18 else 6.5)
            lg = 1.5
        else:
            lh = 12.0 if shown <= 12 else (9.5 if shown <= 18 else 8.0)
            lg = 2.0
        body_h = shown * (lh + lg) + 4.0 + (15.0 if omitted > 0 else 0.0)
        return (shown, omitted, lh, lg, body_h)

    band_layouts = [_band_metrics(b_rep) for _, b_rep, _ in bands]
    band_hdr_h = 22.0
    band_gap = 12.0 if has_vs else 0.0
    gantt_h = (
        38.0
        + sum(band_hdr_h + bl[4] for bl in band_layouts)
        + (band_gap if has_vs else 0.0)
        + 26.0
    )

    parts.append(
        f'  <rect x="{pad}" y="{y:.1f}" width="{inner_w}" height="{gantt_h:.1f}" rx="8" '
        f'fill="{c["panel"]}" stroke="{c["border"]}" stroke-width="1"/>'
    )
    parts.append(
        f'  <text x="{pad + 14}" y="{y + 22:.1f}" fill="{c["fg"]}" font-family="{_SANS}" '
        f'font-size="12.5" font-weight="600">Parallel Worker Swimlane Gantt</text>'
    )
    parts.append(
        _draw_legend(
            [
                ("Compile", c["blue"]),
                ("PCH", c["purple"]),
                ("Link", c["orange"]),
                ("Long-pole", c["amber"]),
                ("Other", c["slate"]),
            ],
            pad + inner_w - 14,
            y + 21.0,
            c,
        )
    )

    kind_colors = {
        "compile": c["blue"],
        "pch": c["purple"],
        "link": c["orange"],
        "other": c["slate"],
    }

    by_cur = y + 36.0
    after_finish_x = (
        chart_x + (float(report.get("wall_ms") or 0) / max_wall_ms) * chart_w
        if has_vs
        else None
    )

    for b_idx, ((b_tag, b_rep, _), (shown_lanes, omitted_lanes, lane_h, lane_gap, body_h)) in enumerate(
        zip(bands, band_layouts)
    ):
        bw_ms = int(b_rep.get("wall_ms") or 0)
        bw_s = bw_ms / 1000.0
        bcpu_s = float(b_rep.get("total_cpu_ms") or 0) / 1000.0
        bpar = float(b_rep.get("effective_parallelism") or 0.0)
        bpeak = int(b_rep.get("peak_concurrency") or 0)
        btail_ms = int(b_rep.get("idle_tail_ms") or 0)
        blbl = str(b_rep.get("label") or b_tag.lower())

        b_hdr_txt = (
            f"{b_tag} · {blbl}  —  Wall {bw_s:.1f}s · CPU {bcpu_s:.1f}s · "
            f"{bpar:.2f}x parallel · {bpeak} lanes"
        )
        tag_col = c["good"] if (has_vs and b_tag == "AFTER" and bw_ms < int(before.get("wall_ms") or 0)) else c["muted"]
        parts.append(
            f'  <text x="{chart_x:.1f}" y="{by_cur + 13.0:.1f}" fill="{tag_col}" '
            f'font-family="{_MONO}" font-size="10.2" font-weight="600">{_esc(_trunc(b_hdr_txt, 92))}</text>'
        )

        lanes_top = by_cur + band_hdr_h
        lanes_h = shown_lanes * (lane_h + lane_gap)

        # Lane background stripes & Y-axis labels
        label_stride = 1 if shown_lanes <= 12 else (2 if shown_lanes <= 18 else 4)
        for ln in range(shown_lanes):
            ly = lanes_top + ln * (lane_h + lane_gap)
            if ln % 2 == 1:
                parts.append(
                    f'  <rect x="{chart_x:.1f}" y="{ly:.1f}" width="{chart_w:.1f}" height="{lane_h:.1f}" '
                    f'fill="{c["panel_alt"]}" fill-opacity="0.5"/>'
                )
            if ln == 0 or ln == shown_lanes - 1 or (ln + 1) % label_stride == 0:
                parts.append(
                    f'  <text x="{chart_x - 6.0:.1f}" y="{ly + lane_h - 1.5:.1f}" text-anchor="end" '
                    f'fill="{c["muted"]}" font-family="{_MONO}" font-size="8.2">#{ln + 1}</text>'
                )

        # Vertical tick gridlines inside band
        for tk in ticks:
            tx = chart_x + (tk / max_wall_s) * chart_w
            parts.append(
                f'  <line x1="{tx:.1f}" y1="{lanes_top:.1f}" x2="{tx:.1f}" y2="{lanes_top + lanes_h:.1f}" '
                f'stroke="{c["line"]}" stroke-width="1" stroke-dasharray="2,3"/>'
            )

        # Idle-tail shading when significant (>5% of wall)
        if btail_ms > 0 and bw_ms > 0 and (btail_ms / bw_ms) > 0.05:
            tail_x = chart_x + ((bw_ms - btail_ms) / max_wall_ms) * chart_w
            tail_w = max(2.0, (btail_ms / max_wall_ms) * chart_w)
            parts.append(
                f'  <rect x="{tail_x:.1f}" y="{lanes_top:.1f}" width="{tail_w:.1f}" height="{lanes_h:.1f}" '
                f'fill="{c["warn"]}" fill-opacity="0.09"/>'
            )

        # Find long-pole straggler (slowest compile TU, or slowest event)
        b_events: list[dict[str, Any]] = list(b_rep.get("events") or [])
        max_tu_info = b_rep.get("max_tu")
        long_pole_out = max_tu_info.get("output") if isinstance(max_tu_info, dict) else None
        if long_pole_out is None and b_events:
            long_pole_out = max(b_events, key=lambda e: int(e.get("dur_ms") or 0)).get("output")

        # Draw worker bars
        long_pole_geom: tuple[float, float, float, str] | None = None
        for ev in b_events:
            ln = int(ev.get("lane") or 0)
            if ln >= shown_lanes:
                continue
            st_ms = int(ev.get("rel_start_ms") or 0)
            dur_ms = int(ev.get("dur_ms") or 0)
            if dur_ms <= 0:
                continue
            ex = chart_x + (st_ms / max_wall_ms) * chart_w
            ew = max(1.5, (dur_ms / max_wall_ms) * chart_w)
            ey = lanes_top + ln * (lane_h + lane_gap)
            is_lp = ev.get("output") == long_pole_out
            fill_col = c["amber"] if is_lp else kind_colors.get(str(ev.get("kind") or "other"), c["slate"])
            stroke_attr = f' stroke="{c["fg"]}" stroke-width="0.9"' if is_lp else ""
            parts.append(
                f'  <rect x="{ex:.1f}" y="{ey:.1f}" width="{ew:.1f}" height="{lane_h:.1f}" '
                f'rx="2" fill="{fill_col}" fill-opacity="{"0.95" if is_lp else "0.86"}"{stroke_attr}/>'
            )
            short_base = str(ev.get("source_rel") or ev.get("display_name") or "").rsplit("/", 1)[-1]
            if is_lp:
                long_pole_geom = (ex, ey, ew, f"{short_base} ({dur_ms / 1000.0:.1f}s)")
            if ew >= 68.0 and lane_h >= 8.5:
                max_ch = max(4, int((ew - 6.0) / 4.9))
                txt_col = "#0d1117" if (is_lp and theme == "dark") else "#ffffff"
                if theme == "light" and is_lp:
                    txt_col = "#ffffff"
                parts.append(
                    f'  <text x="{ex + 3.0:.1f}" y="{ey + lane_h - 2.0:.1f}" fill="{txt_col}" '
                    f'font-family="{_MONO}" font-size="7.8" font-weight="600">'
                    f'{_esc(_trunc(short_base, max_ch))}</text>'
                )

        # Callout label for long-pole straggler if too narrow for inline text
        if long_pole_geom is not None and long_pole_geom[2] < 68.0:
            lpx, lpy, lpw, lplbl = long_pole_geom
            anchor = "end" if lpx > chart_x + chart_w * 0.65 else "start"
            tx = (lpx + lpw) if anchor == "end" else lpx
            parts.append(
                f'  <text x="{tx:.1f}" y="{max(lanes_top + 8.0, lpy - 2.0):.1f}" text-anchor="{anchor}" '
                f'fill="{c["amber"]}" font-family="{_MONO}" font-size="8.5" font-weight="700">'
                f'\u2605 {_esc(_trunc(lplbl, 36))}</text>'
            )

        # End-of-build finish marker line
        fin_x = chart_x + (bw_ms / max_wall_ms) * chart_w
        parts.append(
            f'  <line x1="{fin_x:.1f}" y1="{lanes_top - 2.0:.1f}" x2="{fin_x:.1f}" y2="{lanes_top + lanes_h + 2.0:.1f}" '
            f'stroke="{c["fg"]}" stroke-width="1.3" stroke-opacity="0.8"/>'
        )
        if has_vs and b_tag == "BEFORE" and after_finish_x is not None and after_finish_x < fin_x - 8.0:
            parts.append(
                f'  <line x1="{after_finish_x:.1f}" y1="{lanes_top:.1f}" x2="{after_finish_x:.1f}" y2="{lanes_top + lanes_h:.1f}" '
                f'stroke="{c["good"]}" stroke-width="1.3" stroke-dasharray="4,3"/>'
            )

        if omitted_lanes > 0:
            parts.append(
                f'  <text x="{chart_x:.1f}" y="{lanes_top + lanes_h + 12.0:.1f}" fill="{c["muted"]}" '
                f'font-family="{_SANS}" font-size="9.2">+{omitted_lanes} additional worker lane(s) omitted '
                f'(peak {bpeak} workers)</text>'
            )

        by_cur += band_hdr_h + body_h + (band_gap if (has_vs and b_idx == 0) else 0.0)

    # Shared X-axis line & ticks
    axis_y = y + gantt_h - 22.0
    parts.append(
        f'  <line x1="{chart_x:.1f}" y1="{axis_y:.1f}" x2="{chart_x + chart_w:.1f}" y2="{axis_y:.1f}" '
        f'stroke="{c["border"]}" stroke-width="1"/>'
    )
    for tk in ticks:
        tx = chart_x + (tk / max_wall_s) * chart_w
        parts.append(
            f'  <line x1="{tx:.1f}" y1="{axis_y:.1f}" x2="{tx:.1f}" y2="{axis_y + 4.0:.1f}" '
            f'stroke="{c["muted"]}" stroke-width="1"/>'
        )
        parts.append(
            f'  <text x="{tx:.1f}" y="{axis_y + 15.0:.1f}" text-anchor="middle" fill="{c["muted"]}" '
            f'font-family="{_MONO}" font-size="9.2">{_esc(_fmt_axis_sec(tk))}</text>'
        )
    parts.append(
        f'  <text x="{chart_x + chart_w:.1f}" y="{axis_y + 15.0:.1f}" text-anchor="end" fill="{c["fg"]}" '
        f'font-family="{_MONO}" font-size="9.2" font-weight="600">{max_wall_s:.1f}s</text>'
    )

    y += gantt_h + 14.0

    # -------------------------------------------------------------------------
    # Bottom Panel: Top-10 Slowest TUs + Directory CPU Share
    # -------------------------------------------------------------------------
    matched_vs: list[dict[str, Any]] = (
        list((comparison or {}).get("matched_tus") or [])[:10] if has_vs else []
    )
    top_single: list[dict[str, Any]] = list(report.get("top_tus") or [])[:10]
    dir_rows: list[dict[str, Any]] = list(report.get("by_directory") or [])[:8]

    tu_row_h = 24.0
    n_tu_rows = max(1, len(matched_vs) if matched_vs else len(top_single))
    n_dir_grid_rows = (len(dir_rows) + 1) // 2 if dir_rows else 0
    dir_sec_h = (34.0 + n_dir_grid_rows * 22.0 + 8.0) if n_dir_grid_rows > 0 else 0.0
    bot_h = 38.0 + n_tu_rows * tu_row_h + 12.0 + dir_sec_h

    parts.append(
        f'  <rect x="{pad}" y="{y:.1f}" width="{inner_w}" height="{bot_h:.1f}" rx="8" '
        f'fill="{c["panel"]}" stroke="{c["border"]}" stroke-width="1"/>'
    )
    bot_title = (
        f"Top Slowest TUs (Before {_ARROW} After)"
        if matched_vs
        else "Top Slowest Compilation Units (TUs)"
    )
    parts.append(
        f'  <text x="{pad + 14}" y="{y + 22:.1f}" fill="{c["fg"]}" font-family="{_SANS}" '
        f'font-size="12.5" font-weight="600">{_esc(bot_title)}</text>'
    )
    if matched_vs:
        parts.append(
            _draw_legend(
                [("Before", c["slate"]), ("After", c["blue"])],
                pad + inner_w - 14,
                y + 21.0,
                c,
            )
        )

    ry = y + 34.0
    if matched_vs:
        src_counts_vs = Counter(str(r.get("source_rel") or r["display_name"]) for r in matched_vs)
        max_tu_ms = max(
            max(int(r["before_ms"]), int(r["after_ms"])) for r in matched_vs
        )
        if max_tu_ms <= 0:
            max_tu_ms = 1
        t_lbl_x = pad + 14.0
        t_bar_x = pad + 312.0
        t_bar_w = 340.0
        t_val_rx = pad + inner_w - 82.0
        t_bdg_rx = pad + inner_w - 14.0
        for row in matched_vs:
            b_ms = int(row["before_ms"])
            a_ms = int(row["after_ms"])
            dp = row.get("pct")
            src_rel = str(row.get("source_rel") or row["display_name"])
            tu_lbl = (
                str(row["display_name"])
                if src_counts_vs[src_rel] > 1
                else src_rel
            )
            parts.append(
                f'  <text x="{t_lbl_x:.1f}" y="{ry + 15.0:.1f}" fill="{c["fg"]}" '
                f'font-family="{_MONO}" font-size="10">{_esc(_trunc(tu_lbl, 46))}</text>'
            )
            parts.append(
                f'  <rect x="{t_bar_x:.1f}" y="{ry + 5.0:.1f}" width="{t_bar_w:.1f}" height="12" '
                f'rx="2.5" fill="{c["track"]}"/>'
            )
            if b_ms > 0:
                bw_b = max(2.0, (b_ms / max_tu_ms) * t_bar_w)
                parts.append(
                    f'  <rect x="{t_bar_x:.1f}" y="{ry + 5.0:.1f}" width="{bw_b:.1f}" height="5.5" '
                    f'rx="1.5" fill="{c["slate"]}"/>'
                )
            if a_ms > 0:
                bw_a = max(2.0, (a_ms / max_tu_ms) * t_bar_w)
                bar_col = c["good"] if (dp is not None and dp <= -5.0) else (c["bad"] if (dp is not None and dp >= 5.0) else c["blue"])
                parts.append(
                    f'  <rect x="{t_bar_x:.1f}" y="{ry + 11.5:.1f}" width="{bw_a:.1f}" height="5.5" '
                    f'rx="1.5" fill="{bar_col}"/>'
                )
            parts.append(
                f'  <text x="{t_val_rx:.1f}" y="{ry + 15.0:.1f}" text-anchor="end" fill="{c["fg"]}" '
                f'font-family="{_MONO}" font-size="10">{b_ms / 1000.0:.2f}s {_ARROW} {a_ms / 1000.0:.2f}s</text>'
            )
            fg, bg = _delta_colors(dp, c)
            ps, _ = _pill(
                t_bdg_rx,
                ry + 3.0,
                _fmt_pct(dp, 0),
                fg,
                bg,
                width=60.0,
                height=17.0,
                font_size=9.5,
                align_right=True,
            )
            parts.append(ps)
            ry += tu_row_h
    elif top_single:
        src_counts_s = Counter(str(r.get("source_rel") or r["display_name"]) for r in top_single)
        max_tu_ms = max(int(r.get("dur_ms") or 0) for r in top_single)
        if max_tu_ms <= 0:
            max_tu_ms = 1
        t_lbl_x = pad + 14.0
        t_bar_x = pad + 332.0
        t_bar_w = 436.0
        t_val_rx = pad + inner_w - 14.0
        for idx, row in enumerate(top_single):
            d_ms = int(row.get("dur_ms") or 0)
            pct_cpu = float(row.get("pct_total_cpu") or 0.0)
            bar_col = c["amber"] if idx == 0 else c["blue"]
            src_rel = str(row.get("source_rel") or row["display_name"])
            tu_lbl = (
                str(row["display_name"])
                if src_counts_s[src_rel] > 1
                else src_rel
            )
            parts.append(
                f'  <text x="{t_lbl_x:.1f}" y="{ry + 15.0:.1f}" fill="{c["fg"]}" '
                f'font-family="{_MONO}" font-size="10">{_esc(_trunc(tu_lbl, 50))}</text>'
            )
            parts.append(
                f'  <rect x="{t_bar_x:.1f}" y="{ry + 6.0:.1f}" width="{t_bar_w:.1f}" height="11" '
                f'rx="2.5" fill="{c["track"]}"/>'
            )
            if d_ms > 0:
                bw = max(2.5, (d_ms / max_tu_ms) * t_bar_w)
                parts.append(
                    f'  <rect x="{t_bar_x:.1f}" y="{ry + 6.0:.1f}" width="{bw:.1f}" height="11" '
                    f'rx="2.5" fill="{bar_col}"/>'
                )
            parts.append(
                f'  <text x="{t_val_rx:.1f}" y="{ry + 15.0:.1f}" text-anchor="end" fill="{c["fg"]}" '
                f'font-family="{_MONO}" font-size="10">{d_ms / 1000.0:.2f}s ({pct_cpu:.1f}% CPU)</text>'
            )
            ry += tu_row_h
    else:
        parts.append(
            f'  <text x="{width / 2:.1f}" y="{ry + 16.0:.1f}" text-anchor="middle" fill="{c["muted"]}" '
            f'font-family="{_SANS}" font-size="11">No build targets found in .ninja_log.</text>'
        )
        ry += tu_row_h

    # Compact 2-column Directory CPU Share breakdown
    if dir_rows:
        ry += 8.0
        parts.append(
            f'  <line x1="{pad + 14:.1f}" y1="{ry:.1f}" x2="{pad + inner_w - 14:.1f}" y2="{ry:.1f}" '
            f'stroke="{c["line"]}" stroke-width="1"/>'
        )
        ry += 18.0
        parts.append(
            f'  <text x="{pad + 14:.1f}" y="{ry:.1f}" fill="{c["muted"]}" font-family="{_SANS}" '
            f'font-size="10.5" font-weight="600">CPU Share by Directory (Top {len(dir_rows)})</text>'
        )
        ry += 10.0
        max_dir_ms = max(int(d.get("cpu_ms") or 0) for d in dir_rows)
        if max_dir_ms <= 0:
            max_dir_ms = 1
        col_w = (inner_w - 44.0) / 2.0
        for idx, drow in enumerate(dir_rows):
            col_i = idx % 2
            row_i = idx // 2
            dx = pad + 14.0 + col_i * (col_w + 16.0)
            dy = ry + row_i * 22.0
            d_ms = int(drow.get("cpu_ms") or 0)
            d_pct = float(drow.get("pct_cpu") or 0.0)
            d_cnt = int(drow.get("count") or 0)
            parts.append(
                f'  <text x="{dx:.1f}" y="{dy + 13.0:.1f}" fill="{c["fg"]}" '
                f'font-family="{_MONO}" font-size="9.5">{_esc(_trunc(str(drow["directory"]), 24))}</text>'
            )
            dbar_x = dx + 158.0
            dbar_w = 152.0
            parts.append(
                f'  <rect x="{dbar_x:.1f}" y="{dy + 5.0:.1f}" width="{dbar_w:.1f}" height="9" '
                f'rx="2" fill="{c["track"]}"/>'
            )
            if d_ms > 0:
                dbw = max(2.0, (d_ms / max_dir_ms) * dbar_w)
                parts.append(
                    f'  <rect x="{dbar_x:.1f}" y="{dy + 5.0:.1f}" width="{dbw:.1f}" height="9" '
                    f'rx="2" fill="{c["cyan"]}"/>'
                )
            parts.append(
                f'  <text x="{dx + col_w:.1f}" y="{dy + 13.0:.1f}" text-anchor="end" fill="{c["muted"]}" '
                f'font-family="{_MONO}" font-size="9.2">{d_ms / 1000.0:.1f}s · {d_pct:.0f}% ({d_cnt})</text>'
            )

    y += bot_h + 14.0
    parts.append(
        f'  <line x1="{pad}" y1="{y:.1f}" x2="{width - pad}" y2="{y:.1f}" stroke="{c["line"]}" stroke-width="1"/>'
    )
    y += 18.0
    parts.append(
        f'  <text x="{pad}" y="{y:.1f}" fill="{c["muted"]}" font-family="{_SANS}" font-size="10">'
        f'BSSan build · .ninja_log worker-lane Gantt &amp; slowest TU profile (zero recompiles)</text>'
    )
    parts.append(
        f'  <text x="{width - pad}" y="{y:.1f}" text-anchor="end" fill="{c["muted"]}" '
        f'font-family="{_MONO}" font-size="10">theme={theme}</text>'
    )
    return _svg_shell(width, y + 16.0, title, c, parts)
