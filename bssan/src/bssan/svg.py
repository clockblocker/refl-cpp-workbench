#!/usr/bin/env python3
"""
Zero-dependency SVG visualization engine for BSSan (`matrix`, `trace`, `diff`, `build`).

Shared Tokyo Night / Latte palettes, Swiss-grid typography, shared materiality
classification, rounded clip-path bars, exact Decimal tooltips, and deterministic
finite geometry for compile-time comparison cards.
"""

from __future__ import annotations

import html
import math
import re
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable

from .build import (
    match_compile_observation_lists,
    match_compile_tus,
    normalize_compile_identity,
    parse_ninja_output_display,
    validate_build_event_interval,
)
from .diff import canonicalize_banned_key, canonicalize_banned_observations
from .palette import PALETTE_TOKENS

_MINUS = "\u2212"
_ARROW = "\u2192"
_EMDASH = "\u2014"
_ELLIPSIS = "\u2026"
_MULT = "\u00d7"
_MIDDOT = " \u00b7 "
_EPS = 1e-9

_SANS = "-apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, 'DejaVu Sans', sans-serif"
_MONO = "ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, 'DejaVu Sans Mono', monospace"

_CARD_TITLE_CONTEXT_X: dict[str, float] = {
    "BSSan Diff": 146.0,
    "BSSan Compiler Trace": 264.0,
    "BSSan Compile Matrix": 264.0,
    "BSSan Build Timeline": 256.0,
}


def _mix_hex_srgb(c1: str, c2: str, t: float) -> str:
    """Mix two #rrggbb colors in sRGB channel space with half-up integer rounding."""
    r1, g1, b1 = int(c1[1:3], 16), int(c1[3:5], 16), int(c1[5:7], 16)
    r2, g2, b2 = int(c2[1:3], 16), int(c2[3:5], 16), int(c2[5:7], 16)
    r = int(r1 * (1.0 - t) + r2 * t + 0.5)
    g = int(g1 * (1.0 - t) + g2 * t + 0.5)
    b = int(b1 * (1.0 - t) + b2 * t + 0.5)
    return f"#{max(0, min(255, r)):02x}{max(0, min(255, g)):02x}{max(0, min(255, b)):02x}"


def _build_svg_themes() -> dict[str, dict[str, str]]:
    tn = PALETTE_TOKENS["tokyo-night"]
    la = PALETTE_TOKENS["latte"]

    dark = {
        "bg": tn["field"],
        "panel": tn["sheet"],
        "panel_alt": _mix_hex_srgb(tn["sheet"], tn["line"], 0.22),
        "border": tn["line"],
        "line": tn["line"],
        "track": _mix_hex_srgb(tn["sheet"], tn["line"], 0.60),
        "fg": tn["ink"],
        "muted": tn["soft"],
        "baseline_text": tn["soft"],
        "slate": _mix_hex_srgb(tn["link"], tn["ink"], 0.18),
        "blue": tn["blue"],
        "purple": tn["purple"],
        "cyan": tn["cyan"],
        "good": tn["green"],
        "teal": tn["green"],
        "bad": tn["red"],
        "pink": tn["red"],
        "amber": tn["amber"],
        "warn": tn["amber"],
        "orange": tn["amber"],
        "blue_bg": tn["tint"],
        "good_bg": tn["mint"],
        "warn_bg": tn["peach"],
        "bad_bg": _mix_hex_srgb(tn["sheet"], tn["red"], 0.12),
        "bar_ink": tn["field"],
        "spine": tn["soft"],
        "finish_halo": tn["field"],
    }

    la_blue = _mix_hex_srgb(la["blue"], "#000000", 0.10)
    la_purple = _mix_hex_srgb(la["purple"], "#000000", 0.10)
    la_cyan = _mix_hex_srgb(la["cyan"], "#000000", 0.10)
    la_green = _mix_hex_srgb(la["green"], "#000000", 0.10)
    la_red = _mix_hex_srgb(la["red"], "#000000", 0.10)
    la_amber = _mix_hex_srgb(la["amber"], "#000000", 0.10)

    light = {
        "bg": la["field"],
        "panel": la["sheet"],
        "panel_alt": _mix_hex_srgb(la["sheet"], la["line"], 0.22),
        "border": la["line"],
        "line": la["line"],
        "track": _mix_hex_srgb(la["sheet"], la["line"], 0.60),
        "fg": la["ink"],
        "muted": la["soft"],
        "baseline_text": la["soft"],
        "slate": _mix_hex_srgb(la["link"], la["ink"], 0.35),
        "blue": la_blue,
        "purple": la_purple,
        "cyan": la_cyan,
        "good": la_green,
        "teal": la_green,
        "bad": la_red,
        "pink": la_red,
        "amber": la_amber,
        "warn": la_amber,
        "orange": la_amber,
        "blue_bg": la["tint"],
        "good_bg": la["mint"],
        "warn_bg": la["peach"],
        "bad_bg": _mix_hex_srgb(la["sheet"], la["red"], 0.12),
        "bar_ink": "#ffffff",
        "spine": la["soft"],
        "finish_halo": "#ffffff",
    }
    return {"dark": dark, "light": light}


SVG_THEMES: dict[str, dict[str, str]] = _build_svg_themes()


# =============================================================================
# Shared Utilities: Output, Escaping, Materiality, Formatting & Layout Primitives
# =============================================================================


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


def _is_valid_num(v: Any) -> bool:
    """True iff v is a finite nonnegative int/float (excluding booleans)."""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return False
    fv = float(v)
    return math.isfinite(fv) and fv >= 0.0


def _is_valid_nonneg_int(v: Any) -> bool:
    """True iff v is an exact finite nonnegative integer (excluding booleans)."""
    if isinstance(v, bool):
        return False
    if isinstance(v, int):
        return v >= 0
    if isinstance(v, float):
        return math.isfinite(v) and v >= 0.0 and v.is_integer()
    return False


def absolute_floor(metric: str, total_ms: float | None = None) -> float:
    """Return the minimum absolute change required for a material delta."""
    if metric in ("trace_ms", "fe_ms", "be_ms", "hotspot_ms", "phase_ms"):
        if _is_valid_num(total_ms) and float(total_ms) > 0.0:
            return max(50.0, 0.005 * float(total_ms))
        return 50.0
    if metric in ("matrix_wall_s", "wall_s"):
        return 0.10
    if metric in ("build_ms", "build_wall_ms", "build_work_ms", "build_tu_ms"):
        return 100.0
    if metric == "rss_mb":
        return 8.0
    if metric == "ast_alloc_bytes":
        return float(8 * 1024 * 1024)
    if metric in ("obj_bytes", "sec_text", "sec_strtab", "sec_debug"):
        return float(4 * 1024)
    if metric == "pp_loc":
        return 100.0
    if metric == "banned_reduction":
        return 3.0
    return 0.0


def classify_delta(
    before: Any,
    after: Any,
    metric: str,
    *,
    total_ms: float | None = None,
) -> tuple[str, float | None]:
    """
    Classify a lower-is-better raw measurement pair into:
      ("missing" | "same" | "new" | "noise" | "good" | "bad", pct_or_None).
    Requires >= 5.0% relative change AND >= absolute_floor(metric, total_ms).
    """
    if not _is_valid_num(before) or not _is_valid_num(after):
        return "missing", None
    b = float(before)
    a = float(after)
    if b == 0.0:
        return ("same" if a == 0.0 else "new"), None

    delta = a - b
    pct = 100.0 * delta / b
    floor = absolute_floor(metric, total_ms)

    if abs(delta) <= _EPS:
        return "same", 0.0
    if abs(pct) + _EPS < 5.0 or abs(delta) + _EPS < floor:
        return "noise", pct
    return ("good" if delta < 0.0 else "bad"), pct


def _fmt_pct_signed(val: float | None, *, cap_100: bool = False) -> str:
    """Format signed percentage with Unicode minus and 1 decimal, never rounding nonzero to 0.0%."""
    if val is None or not math.isfinite(val):
        return _EMDASH
    if abs(val) <= _EPS:
        return "0.0%"
    if cap_100 and val > 100.0 + _EPS:
        return ">100%"
    if abs(val) < 0.05:
        return f"{_MINUS}<0.1%" if val < 0.0 else "+<0.1%"
    if val < 0.0:
        return f"{_MINUS}{abs(val):.1f}%"
    return f"+{val:.1f}%"


def _fmt_bytes_bin(b: int | float | None) -> str:
    """Format byte size using binary KiB/MiB, never rounding nonzero to zero."""
    if not _is_valid_num(b):
        return _EMDASH
    val = float(b)
    if val == 0.0:
        return "0 B"
    if val >= 1024.0 * 1024.0:
        mib = val / (1024.0 * 1024.0)
        return f"{mib:.0f} MiB" if mib >= 1000.0 else f"{mib:.1f} MiB"
    if val >= 1024.0:
        kib = val / 1024.0
        return f"{kib:.0f} KiB" if kib >= 100.0 else f"{kib:.1f} KiB"
    if val < 1.0:
        return "<1 B"
    return f"{int(round(val))} B"


def _fmt_rss_mib(mb: int | float | None) -> str:
    if not _is_valid_num(mb):
        return _EMDASH
    v = float(mb)
    if v == 0.0:
        return "0 MiB"
    if v < 0.1:
        return "<0.1 MiB"
    if v < 10.0:
        return f"{v:.1f} MiB"
    return f"{v:,.0f} MiB"


def _fmt_wall_s(sec: int | float | None) -> str:
    """Two-decimal wall/TU seconds with short-duration millisecond branch."""
    if not _is_valid_num(sec):
        return _EMDASH
    v = float(sec)
    if v == 0.0:
        return "0.00s"
    if v < 0.001:
        return "<1 ms"
    if v < 0.050:
        return f"{int(round(v * 1000.0))} ms"
    return f"{v:.2f}s"


def _fmt_build_s(sec: int | float | None) -> str:
    """Whole-build duration formatter with short-duration millisecond branch."""
    if not _is_valid_num(sec):
        return _EMDASH
    v = float(sec)
    if v == 0.0:
        return "0s"
    if v < 0.001:
        return "<1 ms"
    if v < 0.050:
        return f"{int(round(v * 1000.0))} ms"
    s = f"{v:.1f}s"
    return "<0.1s" if s == "0.0s" else s


def _fmt_build_tu_ms(ms: int | float | None) -> str:
    """Format a build TU duration in ms/s, preserving true zero-duration compiles as '0 ms'."""
    if not _is_valid_num(ms):
        return _EMDASH
    v = float(ms)
    if v == 0.0:
        return "0 ms"
    return _fmt_wall_s(v / 1000.0)


def _fmt_build_tu_pair(before_ms: int | float | None, after_ms: int | float | None) -> str:
    return _collapse_unit_pair(_fmt_build_tu_ms(before_ms), _fmt_build_tu_ms(after_ms))


def _collapse_unit_pair(bs: str, as_: str) -> str:
    """Collapse a repeated duration unit across an endpoint pair ONLY when both share that exact unit."""
    if bs == _EMDASH or as_ == _EMDASH:
        return f"{bs} {_ARROW} {as_}"
    if bs.endswith(" ms") and as_.endswith(" ms"):
        return f"{bs[:-3]} {_ARROW} {as_}"
    if (
        bs.endswith("s")
        and not bs.endswith(" ms")
        and as_.endswith("s")
        and not as_.endswith(" ms")
    ):
        return f"{bs[:-1]} {_ARROW} {as_}"
    return f"{bs} {_ARROW} {as_}"


def _fmt_build_s_pair(before_s: float | None, after_s: float | None) -> str:
    return _collapse_unit_pair(_fmt_build_s(before_s), _fmt_build_s(after_s))


def _fmt_wall_s_pair(before_s: float | None, after_s: float | None) -> str:
    return _collapse_unit_pair(_fmt_wall_s(before_s), _fmt_wall_s(after_s))


def _fmt_ms_compact(ms: int | float | None) -> str:
    """Compact millisecond display, never rounding nonzero to 0 ms."""
    if not _is_valid_num(ms):
        return _EMDASH
    v = float(ms)
    if v == 0.0:
        return "0 ms"
    if v < 0.1:
        return "<0.1 ms"
    if v < 1.0:
        return f"{v:.1f} ms"
    if v < 10.0 and abs(v - round(v)) >= 0.05:
        return f"{v:.1f} ms"
    return f"{v:,.0f} ms"


def _fmt_ms_pair(before_ms: float | None, after_ms: float | None) -> str:
    b_ok = _is_valid_num(before_ms)
    a_ok = _is_valid_num(after_ms)
    if b_ok and a_ok:
        bs = _fmt_ms_compact(before_ms)
        as_ = _fmt_ms_compact(after_ms)
        return _collapse_unit_pair(bs, as_)
    if b_ok:
        return f"{_fmt_ms_compact(before_ms)} {_ARROW} {_EMDASH}"
    if a_ok:
        return f"{_EMDASH} {_ARROW} {_fmt_ms_compact(after_ms)}"
    return f"{_EMDASH} {_ARROW} {_EMDASH}"


def _fmt_bytes_pair(before_b: float | None, after_b: float | None) -> str:
    b_ok = _is_valid_num(before_b)
    a_ok = _is_valid_num(after_b)
    if b_ok and a_ok:
        bs = _fmt_bytes_bin(before_b)
        as_ = _fmt_bytes_bin(after_b)
        b_parts = bs.rsplit(" ", 1)
        a_parts = as_.rsplit(" ", 1)
        if len(b_parts) == 2 and len(a_parts) == 2 and b_parts[1] == a_parts[1]:
            return f"{b_parts[0]} {_ARROW} {as_}"
        return f"{bs} {_ARROW} {as_}"
    return f"{_fmt_bytes_bin(before_b)} {_ARROW} {_fmt_bytes_bin(after_b)}"


def _fmt_rss_pair(before_mb: float | None, after_mb: float | None) -> str:
    b_ok = _is_valid_num(before_mb)
    a_ok = _is_valid_num(after_mb)
    if b_ok and a_ok:
        bs = _fmt_rss_mib(before_mb)
        as_ = _fmt_rss_mib(after_mb)
        if bs.endswith(" MiB") and as_.endswith(" MiB"):
            return f"{bs[:-4]} {_ARROW} {as_}"
        return f"{bs} {_ARROW} {as_}"
    return f"{_fmt_rss_mib(before_mb)} {_ARROW} {_fmt_rss_mib(after_mb)}"


def _fmt_loc_pair(before_loc: int | None, after_loc: int | None) -> str:
    bs = f"{int(before_loc):,}" if _is_valid_num(before_loc) else _EMDASH
    as_ = f"{int(after_loc):,}" if _is_valid_num(after_loc) else _EMDASH
    return f"{bs} {_ARROW} {as_}"


def _fmt_signed_ms(delta_ms: float) -> str:
    if abs(delta_ms) <= _EPS:
        return "0 ms"
    sign = _MINUS if delta_ms < 0 else "+"
    mag = abs(delta_ms)
    if mag < 0.1:
        return f"{sign}<0.1 ms"
    if mag < 1.0:
        return f"{sign}{mag:.1f} ms"
    return f"{sign}{mag:,.0f} ms"


def _dec(val: int | float) -> Decimal:
    return Decimal(str(val))


def _fmt_dec_fixed(
    d: Decimal,
    min_places: int,
    *,
    thousands: bool = False,
    signed: bool = False,
) -> str:
    """Format Decimal with >= min_places decimals, retaining extra precision and using Unicode minus."""
    if d < 0:
        sign = _MINUS
        mag = -d
    elif d > 0 and signed:
        sign = "+"
        mag = d
    else:
        sign = ""
        mag = abs(d)
    raw = format(mag, "f")
    if "." in raw:
        ip, fp = raw.split(".", 1)
        fp = fp.rstrip("0")
        if len(fp) < min_places:
            fp = fp.ljust(min_places, "0")
    else:
        ip = raw
        fp = "0" * min_places
    if thousands:
        ip = f"{int(ip):,}"
    return f"{sign}{ip}.{fp}" if fp else f"{sign}{ip}"


def _fmt_tooltip_val(val: int | float | None, unit: str) -> str:
    """Format a single raw endpoint value at full tooltip precision."""
    if not _is_valid_num(val):
        return _EMDASH
    d = _dec(val)  # type: ignore[arg-type]
    if unit == "wall_s":
        return f"{_fmt_dec_fixed(d, 4, thousands=False)}s"
    if unit == "ms":
        return f"{_fmt_dec_fixed(d, 2, thousands=True)} ms"
    if unit == "exact_ms":
        if d == d.to_integral_value():
            return f"{int(d):,} ms"
        return f"{_fmt_dec_fixed(d, 2, thousands=True)} ms"
    if unit == "bytes":
        return f"{int(d.to_integral_value()) if d == d.to_integral_value() else int(round(float(d))):,} B"
    if unit == "rss_mb":
        return f"{_fmt_dec_fixed(d, 2, thousands=False)} MiB"
    if unit == "int":
        return f"{int(d.to_integral_value()) if d == d.to_integral_value() else int(round(float(d))):,}"
    return str(val)


def _fmt_tooltip_delta(before: int | float, after: int | float, unit: str) -> str:
    """Format exact signed absolute difference using Decimal arithmetic and Unicode minus."""
    diff = _dec(after) - _dec(before)
    if unit == "wall_s":
        return f"{_fmt_dec_fixed(diff, 4, thousands=False, signed=True)}s"
    if unit == "ms":
        return f"{_fmt_dec_fixed(diff, 2, thousands=True, signed=True)} ms"
    if unit == "exact_ms":
        if diff == diff.to_integral_value():
            iv = int(diff)
            if iv < 0:
                return f"{_MINUS}{abs(iv):,} ms"
            if iv > 0:
                return f"+{iv:,} ms"
            return "0 ms"
        return f"{_fmt_dec_fixed(diff, 2, thousands=True, signed=True)} ms"
    if unit == "bytes":
        iv = int(diff.to_integral_value()) if diff == diff.to_integral_value() else int(round(float(diff)))
        if iv < 0:
            return f"{_MINUS}{abs(iv):,} B"
        if iv > 0:
            return f"+{iv:,} B"
        return "0 B"
    if unit == "rss_mb":
        return f"{_fmt_dec_fixed(diff, 2, thousands=False, signed=True)} MiB"
    if unit == "int":
        iv = int(diff.to_integral_value()) if diff == diff.to_integral_value() else int(round(float(diff)))
        if iv < 0:
            return f"{_MINUS}{abs(iv):,}"
        if iv > 0:
            return f"+{iv:,}"
        return "0"
    return _fmt_dec_fixed(diff, 2, signed=True)


def _fmt_tooltip_pair(
    before: int | float | None,
    after: int | float | None,
    unit: str,
    *,
    pct: float | None = None,
    state: str | None = None,
) -> str:
    """Shared raw endpoint pair + signed absolute delta + uncapped percentage formatter."""
    b_ok = _is_valid_num(before)
    a_ok = _is_valid_num(after)
    bs = _fmt_tooltip_val(before, unit)
    as_ = _fmt_tooltip_val(after, unit)
    if b_ok and a_ok:
        delta_s = _fmt_tooltip_delta(before, after, unit)  # type: ignore[arg-type]
        out = f"{bs} {_ARROW} {as_}{_MIDDOT}\u0394 {delta_s}"
        if pct is not None and math.isfinite(pct):
            out += f"{_MIDDOT}{_fmt_pct_signed(pct)}"
        elif state == "new":
            out += f"{_MIDDOT}new"
        elif state == "same":
            out += f"{_MIDDOT}unchanged"
        return out
    return f"{bs} {_ARROW} {as_}"


def _est_sans_width(text: str, font_size: float, *, bold: bool = False) -> float:
    """Conservative DejaVu-safe sans width estimate including narrow t/r/f/j and wide capitals."""
    very_narrow = set("ilI1.,|:;'![]() ")
    semi_narrow = set("trfj")
    wide = set("MWmw@#%&")
    units = 0.0
    for ch in text:
        if ch in very_narrow:
            units += 0.34
        elif ch in semi_narrow:
            units += 0.42
        elif ch in wide:
            units += 0.92
        elif ch.isupper():
            units += 0.74
        else:
            units += 0.63
    return units * font_size * (1.08 if bold else 1.0)


def _fit_mono_chars(
    text: str,
    budget: int,
    *,
    suffix: str = "",
    middle: bool = False,
) -> str:
    """Fit `text + suffix` into at most `budget` monospace characters (guaranteed len <= budget)."""
    if budget <= 0:
        return ""
    if len(text) + len(suffix) <= budget:
        return text + suffix
    if len(suffix) >= budget:
        return suffix[:budget]
    core_budget = budget - len(suffix)
    if core_budget <= 0:
        return suffix
    if core_budget <= 3:
        return text[:core_budget] + suffix

    if middle:
        remaining = core_budget - 1  # reserve 1 char for ellipsis; remaining >= 3
        if "/" in text:
            base = text.rsplit("/", 1)[-1]
            if len(base) + 1 <= remaining:
                right_n = len(base) + 1  # include '/'
                left_n = remaining - right_n
                if left_n > 0:
                    return text[:left_n] + _ELLIPSIS + text[-right_n:] + suffix
                return _ELLIPSIS + text[-right_n:] + suffix
            right_n = max(1, min(remaining - 1, (remaining * 3) // 5))
            left_n = remaining - right_n
            return text[:left_n] + _ELLIPSIS + text[-right_n:] + suffix
        if "::" in text:
            tail = text.rsplit("::", 1)[-1]
            if len(tail) + 2 <= remaining:
                right_n = len(tail) + 2  # include '::'
                left_n = remaining - right_n
                if left_n > 0:
                    return text[:left_n] + _ELLIPSIS + text[-right_n:] + suffix
                return _ELLIPSIS + text[-right_n:] + suffix
            right_n = max(1, min(remaining - 1, remaining // 2))
            left_n = remaining - right_n
            return text[:left_n] + _ELLIPSIS + text[-right_n:] + suffix
        right_n = max(1, min(remaining - 1, remaining // 2))
        left_n = remaining - right_n
        return text[:left_n] + _ELLIPSIS + text[-right_n:] + suffix

    return text[: core_budget - 1] + _ELLIPSIS + suffix


def _fit_mono(
    text: str,
    available_px: float,
    font_size: float,
    *,
    suffix: str = "",
    middle: bool = False,
) -> str:
    """Width-aware monospace fitting using floor(available_px / (0.64 * font_size))."""
    if available_px <= 0.0 or font_size <= 0.0:
        return ""
    budget = int(math.floor(available_px / (0.64 * font_size)))
    return _fit_mono_chars(text, budget, suffix=suffix, middle=middle)


def _ensure_unique_fitted_labels(
    keys: list[Any],
    fitted: dict[Any, str],
    full_sources: dict[Any, str],
    budget: int,
    *,
    middle: bool = True,
) -> dict[Any, str]:
    """Recheck uniqueness after fitting; resolve collisions via paths, tails, then numbered suffixes."""
    out = dict(fitted)
    if len(keys) <= 1 or budget <= 0:
        return out

    def _find_collisions() -> list[list[Any]]:
        by_lbl: dict[str, list[Any]] = defaultdict(list)
        for k in keys:
            by_lbl[out[k]].append(k)
        return [grp for grp in by_lbl.values() if len(grp) > 1]

    # Step 1: distinguishing path/namespace tails or differing span
    collisions = _find_collisions()
    if collisions:
        for grp in collisions:
            fulls = [full_sources[k] for k in grp]
            lcp = 0
            min_len = min(len(f) for f in fulls)
            while lcp < min_len and len({f[lcp] for f in fulls}) == 1:
                lcp += 1
            if 0 < lcp < min_len:
                cand_map: dict[Any, str] = {}
                for k in grp:
                    tail = full_sources[k][lcp:].lstrip(":/ ")
                    cand = f"{_ELLIPSIS}{tail}" if tail else full_sources[k]
                    cand_map[k] = _fit_mono_chars(cand, budget, middle=middle)
                if len(set(cand_map.values())) == len(grp):
                    for k, cv in cand_map.items():
                        out[k] = cv

    # Step 2: deterministic numbered suffixes allocated inside original budget
    for _ in range(len(keys) + 2):
        collisions = _find_collisions()
        if not collisions:
            break
        used = set(out.values())
        for grp in collisions:
            # Keep an exact short match intact if uniquely matching its raw source
            exact_owners = [
                k for k in grp if full_sources[k] == out[k] and len(full_sources[k]) <= budget
            ]
            keep_k = exact_owners[0] if len(exact_owners) == 1 else None
            counter = 2 if keep_k is not None else 1
            for k in grp:
                if k == keep_k:
                    continue
                while True:
                    sfx = f"#{counter}"
                    cand = _fit_mono_chars(full_sources[k], budget, suffix=sfx, middle=middle)
                    counter += 1
                    if cand not in used:
                        out[k] = cand
                        used.add(cand)
                        break
    return out


def _fit_pair_context(
    left: str,
    right: str,
    available_px: float,
    font_size: float,
    *,
    sep: str = f" {_ARROW} ",
    prefix: str = "",
    suffix: str = "",
) -> str:
    """Fit a two-endpoint context string independently, reserving separator and fixed affixes."""
    budget = int(math.floor(available_px / (0.64 * font_size))) if (available_px > 0 and font_size > 0) else 0
    if budget <= 0:
        return ""
    full = f"{prefix}{left}{sep}{right}{suffix}"
    if len(full) <= budget:
        return full

    fixed_len = len(sep) + len(suffix)
    rem = budget - fixed_len
    if rem <= 4:
        return _fit_mono_chars(full, budget)

    fit_prefix = prefix
    if prefix:
        # Reserve prefix stem + separator while keeping room for both endpoints
        p_sep = _MIDDOT if prefix.endswith(_MIDDOT) else ""
        p_stem = prefix[: -len(p_sep)] if p_sep else prefix
        min_pair = min(len(left) + len(right), 14)
        max_p_stem = max(4, rem - len(p_sep) - min_pair)
        if len(p_stem) > max_p_stem:
            p_stem = _fit_mono_chars(p_stem, max_p_stem, middle=True)
        fit_prefix = f"{p_stem}{p_sep}"
        rem = max(4, rem - len(fit_prefix))

    half_l = rem // 2
    half_r = rem - half_l
    if len(left) <= half_l:
        half_l = len(left)
        half_r = rem - half_l
    elif len(right) <= half_r:
        half_r = len(right)
        half_l = rem - half_r

    fl = _fit_mono_chars(left, max(1, half_l), middle=("/" in left or "-" in left or "::" in left))
    fr = _fit_mono_chars(right, max(1, half_r), middle=("/" in right or "-" in right or "::" in right))
    return f"{fit_prefix}{fl}{sep}{fr}{suffix}"


_DUAL_TC_VER_RE = re.compile(
    r"(?:^|(?<=[^a-z0-9]))"
    r"(?P<family>clang-cl|clang\+\+|clang|g\+\+|gcc|msvc)"
    r"(?P<ver>(?:[-_.]?\d+(?:\.\d+)*)?)"
    r"(?=$|[^a-z0-9])",
    re.IGNORECASE,
)
_DUAL_CL_VER_RE = re.compile(
    r"(?:^|(?<=[^a-z0-9]))"
    r"(?P<family>cl)"
    r"(?P<ver>(?:[-_.]?\d+(?:\.\d+)*)?)"
    r"(?=$|[^a-z0-9])",
    re.IGNORECASE,
)


def _fit_dual_toolchain_label(raw_label: str, other_label: str, budget: int) -> str:
    """
    Compact an overflowing dual-toolchain label while collapsing long shared prefixes
    (>=6 chars at a separator boundary) and preserving the toolchain+version token
    (falling back to compiler family only when the version cannot fit).
    """
    if budget <= 0:
        return ""
    if len(raw_label) <= budget:
        return raw_label

    # 1. Collapse longest shared prefix ending at '-', '_', '/' or whitespace when >= 6 chars
    min_len = min(len(raw_label), len(other_label))
    lcp = 0
    while lcp < min_len and raw_label[lcp] == other_label[lcp]:
        lcp += 1
    sep_lcp = 0
    for i in range(lcp, 0, -1):
        if raw_label[i - 1] in "-_/ \t":
            sep_lcp = i
            break
    if sep_lcp >= 6 and sep_lcp < len(raw_label):
        collapsed = f"{_ELLIPSIS}{raw_label[sep_lcp:]}"
    else:
        collapsed = raw_label

    if len(collapsed) <= budget:
        return collapsed

    # 2. Detect bounded toolchain token (+ optional version) in original label
    m = _DUAL_TC_VER_RE.search(raw_label) or _DUAL_CL_VER_RE.search(raw_label)
    if m is None:
        return _fit_mono_chars(collapsed, budget, middle=True)

    fam_tok = m.group("family")
    full_tok = f"{fam_tok}{m.group('ver') or ''}"

    # 3. If ordinary middle fitting preserves full token, keep it
    plain_fit = _fit_mono_chars(collapsed, budget, middle=True)
    if full_tok in plain_fit:
        return plain_fit

    def _fit_preserving(tok: str) -> str | None:
        # Prefer working in collapsed string if it still contains tok
        if tok in collapsed:
            src = collapsed
            idx = src.find(tok)
        else:
            src = raw_label
            idx = src.find(tok)
            if idx < 0:
                return None

        before = src[:idx]
        after = src[idx + len(tok) :]
        has_before = len(before) > 0
        has_after = len(after) > 0

        lead = _ELLIPSIS if (has_before and before != _ELLIPSIS) else before
        if len(lead) + len(tok) > budget:
            if len(tok) <= budget:
                lead = ""
            else:
                return None

        rem = budget - len(lead) - len(tok)
        if not has_after:
            if rem <= 0 or not has_before:
                return f"{lead}{tok}"
            if len(before) <= rem + len(lead):
                return f"{before}{tok}"
            # Fill head up to remaining budget before ellipsis
            head_keep = (rem + len(lead)) - 1
            if head_keep > 0 and not before.startswith(_ELLIPSIS):
                return f"{before[:head_keep]}{_ELLIPSIS}{tok}"
            return f"{_ELLIPSIS}{tok}"

        # Both token and trailing components exist
        if len(after) <= rem:
            return f"{lead}{tok}{after}"
        if rem >= 2:
            tail_n = rem - 1
            return f"{lead}{tok}{_ELLIPSIS}{after[-tail_n:]}"
        if rem == 1:
            return f"{lead}{tok}{_ELLIPSIS}"
        return f"{lead}{tok}"

    # Reserve full toolchain+version first; if version cannot fit, preserve family
    kept = _fit_preserving(full_tok)
    if kept is not None and len(kept) <= budget:
        return kept
    if fam_tok != full_tok:
        kept_fam = _fit_preserving(fam_tok)
        if kept_fam is not None and len(kept_fam) <= budget:
            return kept_fam
    return plain_fit


def _hero_width(text: str, font_size: float = 12.0) -> float:
    return float(math.ceil(0.64 * font_size * len(text)) + 24)


def _render_card_header(
    parts: list[str],
    *,
    c: dict[str, str],
    title_text: str,
    context_text: str = "",
    context: dict[str, Any] | None = None,
    subtitle_text: str = "",
    subtitle_title: str = "",
    subtitle_cells: list[Any] | None = None,
    hero: dict[str, Any] | None = None,
) -> None:
    """Render standardized 68px top card header with reserved context x and collision-safe hero."""
    hero_left = 960.0
    if hero is not None:
        htxt = str(hero.get("text") or "")
        hcompact = str(hero.get("compact") or "")
        hw = _hero_width(htxt, 12.0)
        if hw > 354.0 and hcompact:
            htxt = hcompact
            hw = _hero_width(htxt, 12.0)
        if hw > 354.0:
            htxt = _fit_mono(htxt, 330.0, 12.0)
            hw = min(354.0, _hero_width(htxt, 12.0))
        hero_left = 960.0 - hw
        h_fg = str(hero["fg"])
        h_bg = str(hero["bg"])
        h_border = hero.get("border")
        h_state = str(hero.get("state") or "neutral")
        h_title = str(hero.get("title") or htxt)
        stroke_attr = f' stroke="{h_border}" stroke-width="1"' if h_border else ""
        parts.append(f'  <g data-role="hero" data-state="{_esc(h_state)}">')
        parts.append(f"    <title>{_esc(h_title)}</title>")
        parts.append(
            f'    <rect x="{hero_left:.3f}" y="13.000" width="{hw:.3f}" height="26.000" '
            f'rx="13.000" fill="{h_bg}"{stroke_attr}/>'
        )
        parts.append(
            f'    <text x="{hero_left + hw / 2.0:.3f}" y="30.500" text-anchor="middle" '
            f'fill="{h_fg}" font-family="{_MONO}" font-size="12" font-weight="600">'
            f"{_esc(htxt)}</text>"
        )
        parts.append("  </g>")

    parts.append(
        f'  <text data-role="card-title" x="20.000" y="31.000" fill="{c["fg"]}" '
        f'font-family="{_SANS}" font-size="18" font-weight="700">{_esc(title_text)}</text>'
    )

    ctx_x = _CARD_TITLE_CONTEXT_X.get(
        title_text,
        20.0 + _est_sans_width(title_text, 18.0, bold=True) + 20.0,
    )
    right_lim = (hero_left - 16.0) if hero is not None else 960.0
    avail = right_lim - ctx_x

    ctx_spec = context
    if ctx_spec is None and context_text:
        if f" {_ARROW} " in context_text:
            lp, rp = context_text.split(f" {_ARROW} ", 1)
            ctx_spec = {"kind": "pair", "left": lp, "right": rp, "title": context_text}
        else:
            ctx_spec = {"kind": "single", "text": context_text, "title": context_text}

    if ctx_spec is not None and avail >= 32.0:
        kind = str(ctx_spec.get("kind") or "single")
        ctx_title = str(ctx_spec.get("title") or context_text or "")
        parts.append('  <g data-role="context">')
        if ctx_title:
            parts.append(f"    <title>{_esc(ctx_title)}</title>")
        if kind == "dual":
            l_tag = str(ctx_spec.get("left_tag") or "A")
            r_tag = str(ctx_spec.get("right_tag") or "B")
            l_val = str(ctx_spec.get("left") or "")
            r_val = str(ctx_spec.get("right") or "")
            l_pre = f"{l_tag}{_MIDDOT}"
            r_pre = f"{r_tag}{_MIDDOT}"
            char_w = 0.64 * 12.0  # 7.68px
            gap = 20.0
            avail_text = max(0.0, avail - gap)
            total_chars = int(math.floor(avail_text / char_w))
            rem = max(2, total_chars - len(l_pre) - len(r_pre))
            half_l = rem // 2
            half_r = rem - half_l
            if len(l_val) <= half_l:
                half_l = len(l_val)
                half_r = rem - half_l
            elif len(r_val) <= half_r:
                half_r = len(r_val)
                half_l = rem - half_r
            fit_l = (
                l_val
                if len(l_val) <= half_l
                else _fit_dual_toolchain_label(l_val, r_val, max(1, half_l))
            )
            fit_r = (
                r_val
                if len(r_val) <= half_r
                else _fit_dual_toolchain_label(r_val, l_val, max(1, half_r))
            )
            left_s = f"{l_pre}{fit_l}"
            right_s = f"{r_pre}{fit_r}"
            right_x = ctx_x + len(left_s) * char_w + gap
            parts.append(
                f'    <text x="{ctx_x:.3f}" y="31.000" fill="{c["muted"]}" '
                f'font-family="{_MONO}" font-size="12" font-weight="500">{_esc(left_s)}</text>'
            )
            parts.append(
                f'    <text x="{right_x:.3f}" y="31.000" fill="{c["muted"]}" '
                f'font-family="{_MONO}" font-size="12" font-weight="500">{_esc(right_s)}</text>'
            )
        elif kind == "pair":
            l_val = str(ctx_spec.get("left") or "")
            r_val = str(ctx_spec.get("right") or "")
            prefix = str(ctx_spec.get("prefix") or "")
            suffix = str(ctx_spec.get("suffix") or "")
            sep = str(ctx_spec.get("sep") or f" {_ARROW} ")
            char_w = 0.64 * 12.0
            budget = int(math.floor(avail / char_w))
            full_s = f"{prefix}{l_val}{sep}{r_val}{suffix}"
            if len(full_s) > budget and ctx_spec.get("compact_left") and ctx_spec.get("compact_right"):
                l_val = str(ctx_spec["compact_left"])
                r_val = str(ctx_spec["compact_right"])
            fitted_ctx = _fit_pair_context(
                l_val,
                r_val,
                avail,
                12.0,
                sep=sep,
                prefix=prefix,
                suffix=suffix,
            )
            parts.append(
                f'    <text x="{ctx_x:.3f}" y="31.000" fill="{c["muted"]}" '
                f'font-family="{_MONO}" font-size="12" font-weight="500">{_esc(fitted_ctx)}</text>'
            )
        else:
            txt = str(ctx_spec.get("text") or "")
            fitted_ctx = _fit_mono(txt, avail, 12.0, middle=("/" in txt or "::" in txt))
            parts.append(
                f'    <text x="{ctx_x:.3f}" y="31.000" fill="{c["muted"]}" '
                f'font-family="{_MONO}" font-size="12" font-weight="500">{_esc(fitted_ctx)}</text>'
            )
        parts.append("  </g>")

    if subtitle_cells:
        xs = [20.0, 330.0, 640.0]
        widths = [300.0, 300.0, 320.0]
        for idx, cell in enumerate(subtitle_cells[:3]):
            if isinstance(cell, dict):
                c_txt = str(cell.get("text") or "")
                c_tt = str(cell.get("title") or c_txt)
                c_role = str(cell.get("role") or "subtitle-metric")
                cx = float(cell["x"]) if "x" in cell else xs[idx]
                cw = float(cell["width"]) if "width" in cell else widths[idx]
                fitted_cell = _fit_mono(c_txt, cw, 11.0)
                parts.append(f'  <g data-role="{_esc(c_role)}">')
                parts.append(f"    <title>{_esc(c_tt)}</title>")
                parts.append(
                    f'    <text x="{cx:.3f}" y="54.000" fill="{c["muted"]}" '
                    f'font-family="{_MONO}" font-size="11">{_esc(fitted_cell)}</text>'
                )
                parts.append("  </g>")
            else:
                fitted_cell = _fit_mono(str(cell), widths[idx], 11.0)
                parts.append(
                    f'  <text data-role="subtitle" x="{xs[idx]:.3f}" y="54.000" fill="{c["muted"]}" '
                    f'font-family="{_MONO}" font-size="11">{_esc(fitted_cell)}</text>'
                )
    elif subtitle_text:
        fitted_sub = _fit_mono(subtitle_text, 940.0, 11.0)
        if subtitle_title or fitted_sub != subtitle_text:
            parts.append('  <g data-role="subtitle">')
            parts.append(f"    <title>{_esc(subtitle_title or subtitle_text)}</title>")
            parts.append(
                f'    <text x="20.000" y="54.000" fill="{c["muted"]}" '
                f'font-family="{_MONO}" font-size="11">{_esc(fitted_sub)}</text>'
            )
            parts.append("  </g>")
        else:
            parts.append(
                f'  <text data-role="subtitle" x="20.000" y="54.000" fill="{c["muted"]}" '
                f'font-family="{_MONO}" font-size="11">{_esc(fitted_sub)}</text>'
            )


_LEGEND_SANS_ADVANCES_11: dict[str, float] = {
    "Slowest TU": 60.844,
    "Total": 25.690,
    "Compile": 44.988,
    "Other": 31.233,
    "PCH": 22.585,
    "Link": 22.526,
    "Frontend": 48.544,
    "Backend": 47.035,
    "Before": 35.965,
    "After": 26.415,
    "A": 7.525,
    "B": 7.546,
    ".text": 25.207,
    ".strtab": 36.099,
    ".debug": 38.183,
}


def _legend_calibrated_advance(label: str, *, mono: bool = False, font_size: float = 11.0) -> float:
    """Calibrated painted text advance for end-anchored legend entries (11px DejaVu metrics)."""
    scale = font_size / 11.0
    if mono:
        return 6.6226 * scale * len(label)
    if label in _LEGEND_SANS_ADVANCES_11:
        return _LEGEND_SANS_ADVANCES_11[label] * scale
    return _est_sans_width(label, font_size, bold=False)


def _legend_entry_text_width(label: str, *, mono: bool = False, font_size: float = 11.0) -> float:
    """Conservative layout width for wrapping/reservations, never below calibrated advance."""
    cal = _legend_calibrated_advance(label, mono=mono, font_size=font_size)
    if mono:
        est = 0.64 * font_size * len(label)
    else:
        est = _est_sans_width(label, font_size, bold=False)
    return max(est, cal)


def _layout_legend(
    items: list[tuple[str, str]],
    *,
    inline_max_w: float,
    full_max_w: float,
    mono: bool = False,
) -> dict[str, Any]:
    """
    Single layout function for horizontal/wrapped swatch legends.
    Swatch 10x10 (r=2), swatch-to-text gap 5px, entry gap 16px, font 11px, line pitch 18px.
    """
    if not items:
        return {"inline": True, "lines": [], "line_widths": [], "dedicated_lines": 0}
    measured: list[dict[str, Any]] = []
    for label, color in items:
        tw = _legend_entry_text_width(label, mono=mono, font_size=11.0)
        measured.append(
            {
                "label": label,
                "color": color,
                "text_w": tw,
                "entry_w": 10.0 + 5.0 + tw,
                "mono": mono,
            }
        )
    single_w = sum(e["entry_w"] for e in measured) + 16.0 * max(0, len(measured) - 1)
    if single_w <= inline_max_w + _EPS:
        return {
            "inline": True,
            "lines": [measured],
            "line_widths": [single_w],
            "dedicated_lines": 0,
        }
    lines: list[list[dict[str, Any]]] = []
    line_widths: list[float] = []
    cur_line: list[dict[str, Any]] = []
    cur_w = 0.0
    for ent in measured:
        add_w = ent["entry_w"] if not cur_line else (16.0 + ent["entry_w"])
        if cur_line and cur_w + add_w > full_max_w + _EPS:
            lines.append(cur_line)
            line_widths.append(cur_w)
            cur_line = [ent]
            cur_w = ent["entry_w"]
        else:
            cur_line.append(ent)
            cur_w += add_w
    if cur_line:
        lines.append(cur_line)
        line_widths.append(cur_w)
    return {
        "inline": False,
        "lines": lines,
        "line_widths": line_widths,
        "dedicated_lines": len(lines),
    }


def _render_legend(
    layout: dict[str, Any],
    *,
    x_right: float,
    inline_y: float,
    dedicated_y: float,
    c: dict[str, str],
) -> str:
    """Render laid-out legend lines walking right-to-left with exact x_right end-anchor."""
    lines: list[list[dict[str, Any]]] = layout.get("lines") or []
    if not lines:
        return ""
    is_inline = bool(layout.get("inline", True))
    out = ['  <g data-role="legend">']
    for line_idx, line_entries in enumerate(lines):
        ly = inline_y if is_inline else (dedicated_y + 18.0 * line_idx)
        cursor_right = x_right
        placed: list[tuple[float, float, str, float | None, dict[str, Any]]] = []
        n_ent = len(line_entries)
        for rev_i in range(n_ent - 1, -1, -1):
            ent = line_entries[rev_i]
            is_last = rev_i == n_ent - 1
            tw = (
                _legend_calibrated_advance(ent["label"], mono=bool(ent["mono"]), font_size=11.0)
                if is_last
                else float(ent["text_w"])
            )
            swatch_x = cursor_right - tw - 15.0
            if is_last:
                text_x = x_right
                anchor = "end"
                text_len: float | None = tw
            else:
                text_x = swatch_x + 15.0
                anchor = "start"
                text_len = None
            placed.append((swatch_x, text_x, anchor, text_len, ent))
            cursor_right = swatch_x - 16.0
        for swatch_x, text_x, anchor, text_len, ent in reversed(placed):
            ff = _MONO if ent["mono"] else _SANS
            anchor_attr = ' text-anchor="end"' if anchor == "end" else ""
            tl_attr = (
                f' textLength="{text_len:.3f}" lengthAdjust="spacingAndGlyphs"'
                if text_len is not None
                else ""
            )
            out.append(
                f'    <rect x="{swatch_x:.3f}" y="{ly - 8.5:.3f}" width="10.000" height="10.000" '
                f'rx="2.000" fill="{ent["color"]}"/>'
            )
            out.append(
                f'    <text x="{text_x:.3f}" y="{ly:.3f}"{anchor_attr}{tl_attr} fill="{c["muted"]}" '
                f'font-family="{ff}" font-size="11">{_esc(ent["label"])}</text>'
            )
    out.append("  </g>")
    return "\n".join(out)


def _add_clip_rect(
    defs: list[str],
    clip_id: str,
    x: float,
    y: float,
    width: float,
    height: float,
    rx: float,
) -> str:
    """Register a positive-size userSpaceOnUse rounded rect clipPath in <defs>."""
    r = min(rx, width / 2.0, height / 2.0)
    defs.append(f'    <clipPath id="{_esc(clip_id)}" clipPathUnits="userSpaceOnUse">')
    defs.append(
        f'      <rect x="{x:.6f}" y="{y:.6f}" width="{width:.6f}" height="{height:.6f}" rx="{r:.6f}"/>'
    )
    defs.append("    </clipPath>")
    return clip_id


def _render_compound_bar(
    parts: list[str],
    defs: list[str],
    *,
    clip_id: str,
    x: float,
    y: float,
    total_w: float,
    height: float,
    rx: float,
    segments: list[tuple[str, float, str, str]],
    divider_x: float | None = None,
    divider_color: str = "",
    indent: str = "      ",
) -> None:
    """Render contiguous measured bar segments clipped to the rounded total measured width."""
    pos_segs = [(nm, sw, col, tt) for nm, sw, col, tt in segments if sw > 0.0]
    if total_w <= 0.0 or not pos_segs:
        return
    _add_clip_rect(defs, clip_id, x, y, total_w, height, rx)
    parts.append(f'{indent}<g data-role="clipped-bar" clip-path="url(#{_esc(clip_id)})">')
    sx = x
    for _, sw, col, tt in pos_segs:
        if tt:
            parts.append(
                f'{indent}  <rect x="{sx:.6f}" y="{y:.3f}" width="{sw:.6f}" '
                f'height="{height:.3f}" fill="{col}"><title>{_esc(tt)}</title></rect>'
            )
        else:
            parts.append(
                f'{indent}  <rect x="{sx:.6f}" y="{y:.3f}" width="{sw:.6f}" '
                f'height="{height:.3f}" fill="{col}"/>'
            )
        sx += sw
    if divider_x is not None and divider_color:
        parts.append(
            f'{indent}  <line x1="{divider_x:.6f}" y1="{y:.3f}" x2="{divider_x:.6f}" '
            f'y2="{y + height:.3f}" stroke="{divider_color}" stroke-width="1.5"/>'
        )
    parts.append(f"{indent}</g>")


def _render_paired_bars(
    parts: list[str],
    defs: list[str],
    *,
    clip_id: str,
    x: float,
    y: float,
    track_w: float,
    top_w: float,
    bot_w: float,
    top_fill: str,
    bot_fill: str,
    indent: str = "      ",
) -> None:
    """Render paired 6px/6px (2px gap) fills clipped to the rounded outer track (14px, rx=2.5)."""
    if top_w <= 0.0 and bot_w <= 0.0:
        return
    _add_clip_rect(defs, clip_id, x, y, track_w, 14.0, 2.5)
    parts.append(f'{indent}<g data-role="clipped-pair" clip-path="url(#{_esc(clip_id)})">')
    if top_w > 0.0:
        parts.append(
            f'{indent}  <rect x="{x:.6f}" y="{y:.3f}" width="{top_w:.6f}" height="6.000" '
            f'rx="{min(1.5, top_w / 2.0):.6f}" fill="{top_fill}"/>'
        )
    if bot_w > 0.0:
        parts.append(
            f'{indent}  <rect x="{x:.6f}" y="{y + 8.0:.3f}" width="{bot_w:.6f}" height="6.000" '
            f'rx="{min(1.5, bot_w / 2.0):.6f}" fill="{bot_fill}"/>'
        )
    parts.append(f"{indent}</g>")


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


def _state_text_color(state: str, c: dict[str, str], *, neutral_good_bad: bool = False) -> str:
    if state == "good":
        return c["blue"] if neutral_good_bad else c["good"]
    if state == "bad":
        return c["warn"] if neutral_good_bad else c["bad"]
    if state == "new":
        return c["blue"]
    return c["muted"]


def _shortest_unique_suffixes(paths: list[str]) -> dict[str, str]:
    """Compute shortest unambiguous trailing path suffix for each unique path."""
    uniq = list(dict.fromkeys(paths))
    if not uniq:
        return {}
    parts_map = {p: [seg for seg in p.replace("\\", "/").split("/") if seg] for p in uniq}
    depths = {p: 1 for p in uniq}

    for _ in range(12):
        by_lbl: dict[str, list[str]] = defaultdict(list)
        for p in uniq:
            segs = parts_map[p]
            lbl = "/".join(segs[-depths[p] :]) if segs else p
            by_lbl[lbl].append(p)
        changed = False
        for grp in by_lbl.values():
            if len(grp) > 1:
                for p in grp:
                    if depths[p] < len(parts_map[p]):
                        depths[p] += 1
                        changed = True
        if not changed:
            break

    return {
        p: ("/".join(parts_map[p][-depths[p] :]) if parts_map[p] else p)
        for p in uniq
    }


# =============================================================================
# 1. MATRIX SVG: Compile Wall Time, Peak RSS & Object Size Comparison Card
# =============================================================================


_DIGIT_STEM_RE = re.compile(r"^([A-Za-z_]*\d+[A-Za-z0-9]*)")


def _build_matrix_variant_aliases(var_names: list[str], budget: int = 9) -> dict[str, str]:
    """
    Build unique, deterministic <= budget-character aliases for matrix variants.
    1. Keep <= budget names intact when unique.
    2. Prefer unique final path component or clean suffix/middle-fit preserving digits.
    3. Resolve remaining collisions with distinguishing path/span parts, then #N suffixes.
    """
    uniq = list(dict.fromkeys(var_names))
    if not uniq:
        return {}

    def _base_alias(name: str) -> str:
        if len(name) <= budget:
            return name
        leaf = name.rsplit("/", 1)[-1] if "/" in name else name
        if len(leaf) <= budget:
            return leaf
        m = _DIGIT_STEM_RE.match(leaf)
        if m and 2 <= len(m.group(1)) <= budget - 3:
            stem = m.group(1)
            right_n = max(1, budget - 1 - len(stem))
            return f"{stem}{_ELLIPSIS}{leaf[-right_n:]}"
        # Prefer clean boundary suffix `…<tail>` when the cut lands right after a separator
        if len(leaf) >= budget and leaf[-budget] in "-_./:":
            return f"{_ELLIPSIS}{leaf[-(budget - 1) :]}"
        return _fit_mono_chars(leaf, budget, middle=True)

    aliases: dict[str, str] = {v: _base_alias(v) for v in uniq}

    def _find_collisions() -> list[list[str]]:
        by_lbl: dict[str, list[str]] = defaultdict(list)
        for v in uniq:
            by_lbl[aliases[v]].append(v)
        return [grp for grp in by_lbl.values() if len(grp) > 1]

    # Step 1: Resolve collisions with distinguishing path components or differing span
    for grp in _find_collisions():
        exact_owners = [v for v in grp if len(v) <= budget and v == aliases[v]]
        keep_v = exact_owners[0] if len(exact_owners) == 1 else None
        to_fix = [v for v in grp if v != keep_v]
        if not to_fix:
            continue

        # Try distinguishing trailing path suffix if paths differ before leaf
        if any("/" in v for v in to_fix):
            path_sufs = _shortest_unique_suffixes(to_fix)
            cand_p = {v: _fit_mono_chars(path_sufs[v], budget, middle=True) for v in to_fix}
            used_other = {aliases[u] for u in uniq if u not in to_fix}
            if len(set(cand_p.values())) == len(to_fix) and not (set(cand_p.values()) & used_other):
                for v, cv in cand_p.items():
                    aliases[v] = cv
                continue

        # Try differing span from longest common prefix/suffix across colliding full names
        lcp = 0
        min_len = min(len(v) for v in grp)
        while lcp < min_len and len({v[lcp] for v in grp}) == 1:
            lcp += 1
        if 0 < lcp < min_len:
            cand_s: dict[str, str] = {}
            for v in to_fix:
                tail = v[lcp:].lstrip("/-_.: ")
                raw = f"{_ELLIPSIS}{tail}" if tail else v
                cand_s[v] = _fit_mono_chars(raw, budget, middle=True)
            used_other = {aliases[u] for u in uniq if u not in to_fix}
            if len(set(cand_s.values())) == len(to_fix) and not (set(cand_s.values()) & used_other):
                for v, cv in cand_s.items():
                    aliases[v] = cv
                continue

    # Step 2: Deterministic numbered suffix fallback allocated inside budget, globally rechecked
    for _ in range(len(uniq) + 4):
        collisions = _find_collisions()
        if not collisions:
            break
        used = set(aliases.values())
        for grp in collisions:
            exact_owners = [v for v in grp if len(v) <= budget and v == aliases[v]]
            keep_v = exact_owners[0] if len(exact_owners) == 1 else None
            counter = 2 if keep_v is not None else 1
            for v in grp:
                if v == keep_v:
                    continue
                leaf = v.rsplit("/", 1)[-1] if "/" in v else v
                while True:
                    sfx = f"#{counter}"
                    cand = _fit_mono_chars(leaf, budget, suffix=sfx, middle=True)
                    counter += 1
                    if cand not in used:
                        aliases[v] = cand
                        used.add(cand)
                        break

    return aliases


def _classify_object_composition(
    row: dict[str, Any],
    c: dict[str, str],
) -> tuple[str, list[tuple[str, float, str]], str]:
    """
    Single object composition decision shared by legend construction and painting.
    Returns (mode: 'none'|'segmented'|'total', segments: [(name, bytes, color)], detail_note).
    """
    if not row.get("ok") or not _is_valid_num(row.get("obj_bytes")):
        return ("none", [], "")
    ob_f = float(row["obj_bytes"])
    if ob_f <= 0.0:
        return ("none", [], "")

    raw_secs = row.get("sections")
    if not isinstance(raw_secs, dict) or not raw_secs:
        return ("total", [], "ELF section breakdown unavailable; showing unsegmented Total bar")

    invalid_sec = False
    sec_vals: dict[str, float] = {}
    for sk in (".text", ".strtab", ".debug"):
        sv = raw_secs.get(sk)
        if sv is None:
            sec_vals[sk] = 0.0
        elif _is_valid_num(sv):
            sec_vals[sk] = float(sv)
        else:
            invalid_sec = True
            sec_vals[sk] = 0.0

    if invalid_sec:
        return ("total", [], "Invalid ELF section values; showing unsegmented Total bar")

    txt_b = sec_vals[".text"]
    str_b = sec_vals[".strtab"]
    dbg_b = sec_vals[".debug"]
    known_sum = txt_b + str_b + dbg_b

    if known_sum <= 0.0:
        return ("total", [], "ELF section breakdown unavailable; showing unsegmented Total bar")

    if known_sum > ob_f + _EPS:
        return (
            "total",
            [],
            (
                f"Section sum ({int(round(known_sum)):,} B) exceeds object total "
                f"({int(round(ob_f)):,} B); showing unsegmented Total bar"
            ),
        )

    other_b = max(0.0, ob_f - known_sum)
    segs: list[tuple[str, float, str]] = []
    if txt_b > _EPS:
        segs.append((".text", txt_b, c["blue"]))
    if str_b > _EPS:
        segs.append((".strtab", str_b, c["purple"]))
    if dbg_b > _EPS:
        segs.append((".debug", dbg_b, c["amber"]))
    if other_b > _EPS:
        segs.append(("Other", other_b, c["slate"]))

    note = (
        f".text {int(round(txt_b)):,} B, .strtab {int(round(str_b)):,} B, "
        f".debug {int(round(dbg_b)):,} B, Other {int(round(other_b)):,} B"
    )
    return ("segmented", segs, note)


def _matrix_metric_tooltip(
    *,
    grp_lbl: str,
    vname: str,
    metric_label: str,
    unit: str,
    ok: bool,
    val: int | float | None,
    is_base: bool,
    base_var: str,
    base_val: int | float | None,
    base_failed: bool,
    base_ambig_count: int = 0,
    state: str,
    pct: float | None,
    row: dict[str, Any],
    extra_notes: list[str] | None = None,
) -> str:
    """Build consistent exact-precision tooltip for Wall, RSS, and Object rows."""
    bits = [f"{grp_lbl}{_MIDDOT}{vname}"]
    if not ok:
        st_s = str(row.get("status") or "FAIL")
        err_s = str(row.get("error") or "").strip()
        bits.append(f"Status: {st_s}" + (f" ({err_s})" if err_s else ""))
    elif val is None:
        bits.append(f"{metric_label} measurement unavailable")
    elif is_base:
        bits.append(f"{metric_label} {_fmt_tooltip_val(val, unit)} (baseline)")
    else:
        if base_ambig_count > 0:
            bits.append(f"{metric_label} {_fmt_tooltip_val(val, unit)}")
            bits.append(f"Baseline {base_var} ambiguous{_MIDDOT}{base_ambig_count} observations")
        elif base_failed:
            bits.append(f"{metric_label} {_fmt_tooltip_val(val, unit)}")
            bits.append(f"Baseline {base_var} failed")
        elif base_val is None:
            bits.append(f"{metric_label} {_fmt_tooltip_val(val, unit)}")
            bits.append(f"Baseline {base_var} unavailable")
        elif float(base_val) == 0.0 and float(val) > 0.0:
            bits.append(
                f"{metric_label} {_fmt_tooltip_val(base_val, unit)} {_ARROW} {_fmt_tooltip_val(val, unit)}"
            )
            bits.append(f"Baseline {base_var} measured zero{_MIDDOT}new")
        elif float(base_val) == 0.0 and float(val) == 0.0:
            bits.append(
                f"{metric_label} {_fmt_tooltip_val(base_val, unit)} {_ARROW} {_fmt_tooltip_val(val, unit)}"
            )
            bits.append(f"Both measurements zero{_MIDDOT}unchanged")
        else:
            bits.append(
                f"{metric_label} {_fmt_tooltip_pair(base_val, val, unit, pct=pct, state=state)}"
            )
    if extra_notes:
        for n in extra_notes:
            if n:
                bits.append(n)
    return _MIDDOT.join(bits)


def _render_matrix_status_pill(
    parts: list[str],
    *,
    track_x: float,
    track_w: float,
    cy: float,
    status_label: str,
    bg_color: str,
    fg_color: str,
) -> None:
    """Render 20px-high status pill inside track column with 12px bold status text."""
    fitted = _fit_mono(status_label, track_w - 16.0, 12.0)
    parts.append(
        f'      <rect x="{track_x:.3f}" y="{cy + 3.0:.3f}" width="{track_w:.3f}" '
        f'height="20.000" rx="5.000" fill="{bg_color}"/>'
    )
    parts.append(
        f'      <text x="{track_x + 8.0:.3f}" y="{cy + 17.0:.3f}" fill="{fg_color}" '
        f'font-family="{_MONO}" font-size="12" font-weight="700">{_esc(fitted)}</text>'
    )


def _render_matrix_fail_pill(
    parts: list[str],
    *,
    track_x: float,
    track_w: float,
    cy: float,
    status_label: str,
    c: dict[str, str],
) -> None:
    """Render 20px-high bad_bg failure pill inside track column with 12px bold status text."""
    _render_matrix_status_pill(
        parts,
        track_x=track_x,
        track_w=track_w,
        cy=cy,
        status_label=status_label,
        bg_color=c["bad_bg"],
        fg_color=c["bad"],
    )


def _fmt_obj_seg_tooltip(seg_name: str, seg_bytes: float) -> str:
    """Format object section tooltip, appending KiB/MiB approximation only when unit differs."""
    exact_b = f"{int(round(seg_bytes)):,} B"
    human_b = _fmt_bytes_bin(seg_bytes)
    if human_b == exact_b or human_b.endswith(" B"):
        return f"{seg_name}: {exact_b}"
    return f"{seg_name}: {exact_b} ({human_b})"


def _append_matrix_section_heading(
    parts: list[str],
    *,
    x: float,
    y: float,
    grp_lbl: str,
    hdr_avail: float,
    c: dict[str, str],
) -> None:
    """Emit Matrix group heading, wrapping in a titled group whenever truncated."""
    fitted_grp = _fit_mono(grp_lbl, hdr_avail, 12.0, middle=True)
    if fitted_grp != grp_lbl:
        parts.append('    <g data-role="section-heading-group">')
        parts.append(f"      <title>{_esc(grp_lbl)}</title>")
        parts.append(
            f'      <text data-role="section-heading" x="{x:.3f}" y="{y:.3f}" fill="{c["muted"]}" '
            f'font-family="{_MONO}" font-size="12" font-weight="600">{_esc(fitted_grp)}</text>'
        )
        parts.append("    </g>")
    else:
        parts.append(
            f'    <text data-role="section-heading" x="{x:.3f}" y="{y:.3f}" fill="{c["muted"]}" '
            f'font-family="{_MONO}" font-size="12" font-weight="600">{_esc(fitted_grp)}</text>'
        )


_MATRIX_EXTRA_INTER_COLORS: dict[str, tuple[str, str]] = {
    "dark": ("#53d3bc", "#f193d4"),
    "light": ("#00685f", "#92246f"),
}


def render_matrix_svg(matrix_report: dict[str, Any], *, theme: str = "dark") -> str:
    """Render 3-panel grouped comparison card for `bssan matrix --svg`."""
    if theme not in SVG_THEMES:
        raise ValueError(f"Unsupported SVG theme {theme!r}")
    c = SVG_THEMES[theme]

    width = 980
    parts: list[str] = []
    defs: list[str] = []

    variants: list[dict[str, Any]] = list(matrix_report.get("variants") or [])
    raw_rows: list[dict[str, Any]] = list(matrix_report.get("rows") or [])
    declared_compilers: list[str] = list(matrix_report.get("compilers") or [])
    declared_tus: list[str] = list(matrix_report.get("tus") or [])

    # §4.1 Freeze declared variant list BEFORE inspecting row variants
    declared_var_names = list(
        dict.fromkeys(
            str(v.get("label") or v.get("spec") or f"v{i}")
            for i, v in enumerate(variants)
            if isinstance(v, dict)
        )
    )
    undeclared_variants: list[str] = []
    if declared_var_names:
        var_names = list(declared_var_names)
        declared_set = set(var_names)
        rows: list[dict[str, Any]] = []
        for r in raw_rows:
            if not isinstance(r, dict):
                continue
            vn = str(r.get("variant") or "")
            if vn in declared_set:
                rows.append(r)
            elif vn:
                if vn not in undeclared_variants:
                    undeclared_variants.append(vn)
    else:
        rows = [r for r in raw_rows if isinstance(r, dict)]
        var_names = list(dict.fromkeys(str(r.get("variant") or "") for r in rows if r.get("variant")))

    base_var = var_names[0] if var_names else ""
    cand_var = var_names[-1] if len(var_names) >= 2 else ""

    # §4.2 Build single consistent alias mapping (<= 9 chars, guaranteed unique)
    var_aliases = _build_matrix_variant_aliases(var_names, budget=9)

    # Variant categorical colors: baseline slate, final candidate blue,
    # up to 5 distinct intermediates (cyan, purple, amber, teal-mint, magenta-rose),
    # and neutral slate for additional intermediates beyond 5 (no color cycling).
    inter_4, inter_5 = _MATRIX_EXTRA_INTER_COLORS[theme]
    inter_palette = [c["cyan"], c["purple"], c["amber"], inter_4, inter_5]
    var_colors: dict[str, str] = {}
    for idx, vn in enumerate(var_names):
        if idx == 0:
            var_colors[vn] = c["slate"] if len(var_names) >= 2 else c["blue"]
        elif idx == len(var_names) - 1:
            var_colors[vn] = c["blue"]
        else:
            inter_idx = idx - 1
            var_colors[vn] = (
                inter_palette[inter_idx]
                if inter_idx < len(inter_palette)
                else c["slate"]
            )

    # §4.1 One authoritative observation map by (tu, compiler, declared_variant)
    buckets: dict[tuple[str, str], dict[str, list[dict[str, Any]]]] = defaultdict(
        lambda: defaultdict(list)
    )
    grp_order: list[tuple[str, str]] = []
    for r in rows:
        gk = (str(r.get("tu") or "tu"), str(r.get("compiler") or "compiler"))
        if gk not in buckets:
            grp_order.append(gk)
        vn = str(r.get("variant") or "")
        if vn:
            buckets[gk][vn].append(r)

    resolved_cells: dict[tuple[str, str], dict[str, dict[str, Any]]] = {}
    for gk in grp_order:
        cell_map: dict[str, dict[str, Any]] = {}
        for vn in var_names:
            obs_list = buckets[gk].get(vn) or []
            if len(obs_list) == 1:
                cell_map[vn] = {
                    "_cell_kind": "single",
                    "tu": gk[0],
                    "compiler": gk[1],
                    "variant": vn,
                    "row": obs_list[0],
                }
            elif len(obs_list) >= 2:
                # Internal sentinel with identity and observation count only (zero numerical payload)
                cell_map[vn] = {
                    "_cell_kind": "ambiguous",
                    "tu": gk[0],
                    "compiler": gk[1],
                    "variant": vn,
                    "obs_count": len(obs_list),
                }
        resolved_cells[gk] = cell_map

    groups: list[tuple[str, str, list[dict[str, Any]]]] = []
    for gk in grp_order:
        cmap = resolved_cells[gk]
        ordered_cells = [cmap[vn] for vn in var_names if vn in cmap]
        groups.append((gk[0], gk[1], ordered_cells))

    seen_compilers = list(
        dict.fromkeys(declared_compilers or [g[1] for g in groups if g[1]])
    )
    seen_tus = list(dict.fromkeys(declared_tus or [g[0] for g in groups if g[0]]))
    multi_compiler = len(seen_compilers) > 1

    # Expected group universe for coverage calculation
    expected_keys: set[tuple[str, str]] = set(grp_order)
    if declared_tus and declared_compilers:
        for t in declared_tus:
            for comp in declared_compilers:
                expected_keys.add((str(t), str(comp)))
    total_expected = len(expected_keys) if expected_keys else len(groups)

    # Primary aggregate comparison: frozen first declared variant vs last declared variant
    hero_spec: dict[str, Any] | None = None
    if len(var_names) >= 2 and total_expected > 0:
        matched: list[tuple[tuple[str, str], dict[str, Any], dict[str, Any]]] = []
        slower_groups: list[str] = []
        for gk in grp_order:
            cmap = resolved_cells[gk]
            bc = cmap.get(base_var)
            cc = cmap.get(cand_var)
            if (
                bc is None
                or cc is None
                or bc["_cell_kind"] != "single"
                or cc["_cell_kind"] != "single"
            ):
                continue
            br = bc["row"]
            cr = cc["row"]
            if (
                br.get("ok")
                and cr.get("ok")
                and _is_valid_num(br.get("wall_s"))
                and _is_valid_num(cr.get("wall_s"))
            ):
                matched.append((gk, br, cr))
                g_state, _ = classify_delta(br["wall_s"], cr["wall_s"], "matrix_wall_s")
                if g_state == "bad":
                    slower_groups.append(f"{gk[0]} [{gk[1]}]" if multi_compiler else gk[0])

        n_matched = len(matched)
        if n_matched == 0:
            hero_spec = {
                "text": "No matched measurements",
                "fg": c["muted"],
                "bg": c["panel_alt"],
                "border": c["border"],
                "state": "missing",
                "title": (
                    f"Primary comparison {base_var} {_ARROW} {cand_var}: "
                    f"0/{total_expected} matched successful wall measurements"
                ),
            }
        else:
            before_sum_dec = sum((_dec(br["wall_s"]) for _, br, _ in matched), Decimal("0"))
            after_sum_dec = sum((_dec(cr["wall_s"]) for _, _, cr in matched), Decimal("0"))
            before_sum = float(before_sum_dec)
            after_sum = float(after_sum_dec)
            agg_state, agg_pct = classify_delta(before_sum, after_sum, "matrix_wall_s")
            pct_str = "new" if agg_state == "new" else _fmt_pct_signed(agg_pct)
            cov_str = f"{n_matched}/{total_expected} matched"
            n_slower = len(slower_groups)

            if agg_state == "bad":
                h_fg, h_bg, h_state = c["bad"], c["bad_bg"], "bad"
                h_txt = f"\u03a3 Wall {pct_str} \u00b7 {cov_str}"
                h_compact = f"\u03a3 Wall {pct_str} ({n_matched}/{total_expected})"
            elif n_slower > 0:
                h_fg, h_bg, h_state = c["warn"], c["warn_bg"], "warn"
                if n_matched < total_expected:
                    h_txt = f"\u03a3 Wall {pct_str} \u00b7 {n_slower} slower \u00b7 {n_matched}/{total_expected}"
                    h_compact = f"\u03a3 Wall {pct_str} \u00b7 {n_slower} slower"
                else:
                    h_txt = f"\u03a3 Wall {pct_str} \u00b7 {n_slower} slower"
                    h_compact = h_txt
            elif n_matched < total_expected:
                if agg_state == "good":
                    h_fg, h_bg, h_state = c["warn"], c["warn_bg"], "warn"
                else:
                    h_fg, h_bg, h_state = c["muted"], c["panel_alt"], agg_state
                h_txt = f"\u03a3 Wall {pct_str} \u00b7 {cov_str}"
                h_compact = f"\u03a3 Wall {pct_str} ({n_matched}/{total_expected})"
            elif agg_state == "good":
                h_fg, h_bg, h_state = c["good"], c["good_bg"], "good"
                h_txt = f"\u03a3 Wall {pct_str} \u00b7 {cov_str}"
                h_compact = f"\u03a3 Wall {pct_str} ({n_matched}/{total_expected})"
            else:
                h_fg, h_bg, h_state = c["muted"], c["panel_alt"], agg_state
                h_txt = f"\u03a3 Wall {pct_str} \u00b7 {cov_str}"
                h_compact = f"\u03a3 Wall {pct_str} ({n_matched}/{total_expected})"

            agg_delta_dec = after_sum_dec - before_sum_dec
            agg_pair_tt = (
                f"{_fmt_dec_fixed(before_sum_dec, 4)}s {_ARROW} {_fmt_dec_fixed(after_sum_dec, 4)}s"
                f"{_MIDDOT}\u0394 {_fmt_dec_fixed(agg_delta_dec, 4, signed=True)}s{_MIDDOT}{pct_str}"
            )
            hero_title_parts = [
                f"Aggregate wall comparison ({base_var} {_ARROW} {cand_var})",
                agg_pair_tt,
                cov_str,
            ]
            if n_slower > 0:
                hero_title_parts.append(f"Materially slower: {', '.join(slower_groups)}")
            hero_spec = {
                "text": h_txt,
                "compact": h_compact,
                "fg": h_fg,
                "bg": h_bg,
                "border": h_fg if h_state in ("good", "bad", "warn") else c["border"],
                "state": h_state,
                "title": _MIDDOT.join(hero_title_parts),
            }

    # Structured header context (uses consistent aliases when compacting)
    ctx_spec: dict[str, Any] | None = None
    if len(var_names) == 2:
        ctx_full = f"{base_var} {_ARROW} {cand_var}"
        ctx_spec = {
            "kind": "pair",
            "left": base_var,
            "right": cand_var,
            "compact_left": var_aliases[base_var],
            "compact_right": var_aliases[cand_var],
            "title": ctx_full,
        }
    elif len(var_names) >= 3:
        ctx_full = f"{base_var} {_ARROW} {cand_var} ({len(var_names)} variants)"
        ctx_spec = {
            "kind": "pair",
            "left": base_var,
            "right": cand_var,
            "compact_left": var_aliases[base_var],
            "compact_right": var_aliases[cand_var],
            "suffix": f" ({len(var_names)} variants)",
            "title": f"{ctx_full}: {', '.join(var_names)}",
        }
    elif len(var_names) == 1:
        ctx_full = base_var
        ctx_spec = {"kind": "single", "text": base_var, "title": base_var}
    else:
        ctx_full = ""

    title = f"BSSan Compile Matrix \u2014 {ctx_full}" if ctx_full else "BSSan Compile Matrix"

    # §4.2 Reserve mandatory compiler/TU/omission metadata before compacting variants (budget=133)
    sub_budget = int(math.floor(940.0 / (0.64 * 11.0)))  # 133 chars
    full_var_with_rev: list[str] = []
    full_var_no_rev: list[str] = []
    if variants:
        for v in variants:
            if not isinstance(v, dict):
                continue
            vlbl = str(v.get("label") or v.get("spec") or "?")
            rev = str(v.get("rev") or "").strip()
            full_var_with_rev.append(f"{vlbl} {rev[:8]}" if rev else vlbl)
            full_var_no_rev.append(vlbl)
    elif var_names:
        full_var_with_rev.extend(var_names)
        full_var_no_rev.extend(var_names)

    comp_str = (
        f"{len(seen_compilers)} compilers"
        if multi_compiler
        else (seen_compilers[0] if seen_compilers else "")
    )
    n_tus = len(seen_tus)
    tu_str = f"{n_tus} translation unit{'s' if n_tus != 1 else ''}"
    omit_str = (
        f"{len(undeclared_variants)} undeclared variant{'s' if len(undeclared_variants) != 1 else ''} omitted"
        if undeclared_variants
        else ""
    )
    tail_fixed_parts = [tu_str] + ([omit_str] if omit_str else [])
    suffix_parts = ([comp_str] if comp_str else []) + tail_fixed_parts
    full_suffix = _MIDDOT.join(suffix_parts)

    var_candidates: list[str] = []
    if var_names:
        if full_var_with_rev:
            var_candidates.append(_MIDDOT.join(full_var_with_rev))
        if full_var_no_rev:
            no_rev_s = _MIDDOT.join(full_var_no_rev)
            if no_rev_s not in var_candidates:
                var_candidates.append(no_rev_s)
        alias_all_s = _MIDDOT.join(var_aliases[vn] for vn in var_names)
        if alias_all_s not in var_candidates:
            var_candidates.append(alias_all_s)
        if len(var_names) >= 3:
            n_inter = len(var_names) - 2
            mid_s = (
                f"{var_aliases[base_var]}{_MIDDOT}"
                f"{n_inter} intermediate{'s' if n_inter != 1 else ''}"
                f"{_MIDDOT}{var_aliases[cand_var]}"
            )
            if mid_s not in var_candidates:
                var_candidates.append(mid_s)
        endpoint_s = (
            f"{var_aliases[base_var]} {_ARROW} {var_aliases[cand_var]}"
            if len(var_names) >= 2
            else var_aliases[base_var]
        )
        if endpoint_s not in var_candidates:
            var_candidates.append(endpoint_s)

    sub_text = ""
    if var_candidates:
        for vp in var_candidates:
            cand_sub = f"{vp}{_MIDDOT}{full_suffix}" if full_suffix else vp
            if len(cand_sub) <= sub_budget:
                sub_text = cand_sub
                break
        if not sub_text:
            ep = var_candidates[-1]
            fixed_tail = _MIDDOT.join(tail_fixed_parts)
            if comp_str:
                rem_comp = sub_budget - len(ep) - len(_MIDDOT) - len(_MIDDOT) - len(fixed_tail)
                if rem_comp >= 1:
                    fit_comp = _fit_mono_chars(comp_str, rem_comp, middle=True)
                    sub_text = f"{ep}{_MIDDOT}{fit_comp}{_MIDDOT}{fixed_tail}"
                else:
                    rem_ep = sub_budget - len(_MIDDOT) - len(fixed_tail)
                    sub_text = (
                        f"{_fit_mono_chars(ep, rem_ep, middle=True)}{_MIDDOT}{fixed_tail}"
                        if rem_ep >= 1
                        else fixed_tail
                    )
            else:
                rem_ep = sub_budget - len(_MIDDOT) - len(fixed_tail)
                sub_text = (
                    f"{_fit_mono_chars(ep, rem_ep, middle=True)}{_MIDDOT}{fixed_tail}"
                    if rem_ep >= 1
                    else fixed_tail
                )
    else:
        if len(full_suffix) <= sub_budget:
            sub_text = full_suffix
        else:
            fixed_tail = _MIDDOT.join(tail_fixed_parts)
            if comp_str:
                rem_comp = sub_budget - len(_MIDDOT) - len(fixed_tail)
                sub_text = (
                    f"{_fit_mono_chars(comp_str, rem_comp, middle=True)}{_MIDDOT}{fixed_tail}"
                    if rem_comp >= 1
                    else fixed_tail
                )
            else:
                sub_text = fixed_tail

    orig_title_parts: list[str] = []
    if full_var_with_rev:
        orig_title_parts.extend(full_var_with_rev)
    if seen_compilers:
        orig_title_parts.append(", ".join(seen_compilers))
    orig_title_parts.append(tu_str)
    if undeclared_variants:
        orig_title_parts.append(omit_str)
        orig_title_parts.append(f"Omitted undeclared variants: {', '.join(undeclared_variants)}")
    full_orig_title = _MIDDOT.join(orig_title_parts)
    sub_title = full_orig_title if (full_orig_title != sub_text or undeclared_variants or multi_compiler) else ""

    _render_card_header(
        parts,
        c=c,
        title_text="BSSan Compile Matrix",
        context=ctx_spec,
        subtitle_text=sub_text,
        subtitle_title=sub_title,
        hero=hero_spec,
    )

    y = 68.0
    if not groups:
        empty_h = 84.0
        parts.append('  <g data-role="panel" data-metric="empty">')
        parts.append(
            f'    <rect x="20.000" y="{y:.3f}" width="940.000" height="{empty_h:.3f}" '
            f'rx="8.000" fill="{c["panel"]}" stroke="{c["border"]}" stroke-width="1"/>'
        )
        parts.append(
            f'    <text x="490.000" y="{y + 46.0:.3f}" text-anchor="middle" fill="{c["muted"]}" '
            f'font-family="{_SANS}" font-size="12">No matrix measurements available.</text>'
        )
        parts.append("  </g>")
        return _svg_shell(width, y + empty_h + 16.0, title, c, parts)

    # Global maxima across EVERY unambiguous validated successful declared cell in EVERY group
    wall_max = max(
        (
            float(cell["row"]["wall_s"])
            for _, _, gcells in groups
            for cell in gcells
            if cell["_cell_kind"] == "single"
            and cell["row"].get("ok")
            and _is_valid_num(cell["row"].get("wall_s"))
        ),
        default=0.0,
    )
    rss_max = max(
        (
            float(cell["row"]["rss_mb"])
            for _, _, gcells in groups
            for cell in gcells
            if cell["_cell_kind"] == "single"
            and cell["row"].get("ok")
            and _is_valid_num(cell["row"].get("rss_mb"))
        ),
        default=0.0,
    )
    obj_max = max(
        (
            float(cell["row"]["obj_bytes"])
            for _, _, gcells in groups
            for cell in gcells
            if cell["_cell_kind"] == "single"
            and cell["row"].get("ok")
            and _is_valid_num(cell["row"].get("obj_bytes"))
        ),
        default=0.0,
    )

    # Precompute object composition decision ONCE per unambiguous cell (reused for legend and painting)
    obj_comp_by_id: dict[int, tuple[str, list[tuple[str, float, str]], str]] = {}
    obj_drawn_secs: set[str] = set()
    obj_drawn_total = False
    for _, _, gcells in groups:
        for cell in gcells:
            if cell["_cell_kind"] != "single":
                continue
            r = cell["row"]
            decision = _classify_object_composition(r, c)
            obj_comp_by_id[id(r)] = decision
            mode, segs, _ = decision
            if mode == "segmented":
                for seg_nm, seg_b, _ in segs:
                    if seg_b > _EPS:
                        obj_drawn_secs.add(seg_nm)
            elif mode == "total":
                obj_drawn_total = True

    # Active-only legend items (suppress unused swatches & empty legends; ambiguous cells excluded)
    wall_drawn_vars = [
        vn
        for vn in var_names
        if any(
            cell["_cell_kind"] == "single"
            and cell["variant"] == vn
            and cell["row"].get("ok")
            and _is_valid_num(cell["row"].get("wall_s"))
            and float(cell["row"]["wall_s"]) > 0.0
            for _, _, gcells in groups
            for cell in gcells
        )
    ]
    rss_drawn_vars = [
        vn
        for vn in var_names
        if any(
            cell["_cell_kind"] == "single"
            and cell["variant"] == vn
            and cell["row"].get("ok")
            and _is_valid_num(cell["row"].get("rss_mb"))
            and float(cell["row"]["rss_mb"]) > 0.0
            for _, _, gcells in groups
            for cell in gcells
        )
    ]

    wall_legend_items = [(var_aliases[vn], var_colors[vn]) for vn in wall_drawn_vars]
    rss_legend_items = [(var_aliases[vn], var_colors[vn]) for vn in rss_drawn_vars]
    obj_legend_items: list[tuple[str, str]] = []
    for sec_nm, sec_col in (
        (".text", c["blue"]),
        (".strtab", c["purple"]),
        (".debug", c["amber"]),
        ("Other", c["slate"]),
    ):
        if sec_nm in obj_drawn_secs:
            obj_legend_items.append((sec_nm, sec_col))
    if obj_drawn_total:
        obj_legend_items.append(("Total", c["cyan"]))

    # §4.2 Bounded legend layout (exact panel inline reservations & full interior wrapping)
    wall_leg = _layout_legend(wall_legend_items, inline_max_w=750.0, full_max_w=912.0, mono=True)
    rss_leg = _layout_legend(rss_legend_items, inline_max_w=340.0, full_max_w=434.0, mono=True)
    obj_leg = _layout_legend(obj_legend_items, inline_max_w=294.0, full_max_w=434.0, mono=False)

    wall_extra = 18.0 * wall_leg["dedicated_lines"]
    bottom_extra = 18.0 * max(rss_leg["dedicated_lines"], obj_leg["dedicated_lines"])

    # §4.3 Panel heights
    body_h = (
        sum(22.0 + 26.0 * len(g[2]) for g in groups)
        + 8.0 * max(0, len(groups) - 1)
    )
    wall_panel_h = 36.0 + wall_extra + body_h + 10.0
    bot_panel_h = 36.0 + bottom_extra + body_h + 10.0

    wall_max_cue = f"max {_fmt_wall_s(wall_max)}" if wall_max > 0.0 else ""
    rss_max_cue = f"max {_fmt_rss_mib(rss_max)}" if rss_max > 0.0 else ""
    obj_max_cue = f"max {_fmt_bytes_bin(obj_max)}" if obj_max > 0.0 else ""

    # -------------------------------------------------------------------------
    # Panel 1: Compile wall time (full width: x=20, w=940, interior 34..946)
    # -------------------------------------------------------------------------
    parts.append('  <g data-role="panel" data-metric="wall_s">')
    parts.append(
        f'    <rect x="20.000" y="{y:.3f}" width="940.000" height="{wall_panel_h:.3f}" '
        f'rx="8.000" fill="{c["panel"]}" stroke="{c["border"]}" stroke-width="1"/>'
    )
    parts.append(
        f'    <text data-role="panel-title" x="34.000" y="{y + 23.0:.3f}" fill="{c["fg"]}" '
        f'font-family="{_SANS}" font-size="14" font-weight="600">Compile wall time</text>'
    )
    if wall_legend_items:
        parts.append(
            _render_legend(
                wall_leg,
                x_right=946.0,
                inline_y=y + 23.0,
                dedicated_y=y + 41.0,
                c=c,
            )
        )

    cy = y + 36.0 + wall_extra
    for g_idx, (tu_name, comp_name, grows) in enumerate(groups):
        if g_idx > 0:
            parts.append(
                f'    <line x1="34.000" y1="{cy + 4.0:.3f}" x2="946.000" y2="{cy + 4.0:.3f}" '
                f'stroke="{c["line"]}" stroke-width="1" stroke-opacity="0.8"/>'
            )
            cy += 8.0

        grp_lbl = f"{tu_name}{_MIDDOT}{comp_name}" if multi_compiler else tu_name
        if g_idx == 0 and wall_max_cue:
            cue_w = len(wall_max_cue) * 7.04 + 16.0
            hdr_avail = max(48.0, (712.0 - cue_w) - 34.0)
            parts.append(
                f'    <text x="712.000" y="{cy + 15.0:.3f}" text-anchor="end" fill="{c["muted"]}" '
                f'font-family="{_MONO}" font-size="11">{_esc(wall_max_cue)}</text>'
            )
        else:
            hdr_avail = 912.0
        _append_matrix_section_heading(
            parts,
            x=34.0,
            y=cy + 15.0,
            grp_lbl=grp_lbl,
            hdr_avail=hdr_avail,
            c=c,
        )
        cy += 22.0

        cmap = resolved_cells[(tu_name, comp_name)]
        base_cell = cmap.get(base_var)
        base_ambig_count = (
            int(base_cell["obs_count"])
            if (base_cell is not None and base_cell["_cell_kind"] == "ambiguous")
            else 0
        )
        base_r = (
            base_cell["row"]
            if (base_cell is not None and base_cell["_cell_kind"] == "single")
            else None
        )
        base_failed = base_r is not None and not bool(base_r.get("ok"))
        base_wall = (
            base_r.get("wall_s")
            if (base_r is not None and base_r.get("ok") and _is_valid_num(base_r.get("wall_s")))
            else None
        )

        for cell in grows:
            vname = str(cell["variant"])
            alias = var_aliases.get(vname, _fit_mono_chars(vname, 9, middle=True))
            is_base = vname == base_var
            if cell["_cell_kind"] == "ambiguous":
                obs_cnt = int(cell["obs_count"])
                tt_amb = (
                    f"{grp_lbl}{_MIDDOT}{vname}{_MIDDOT}Wall{_MIDDOT}"
                    f"{obs_cnt} observations{_MIDDOT}Ambiguous observations{_MIDDOT}measurement excluded"
                )
                parts.append(
                    f'    <g data-role="matrix-bar" data-metric="wall_s" '
                    f'data-group="{_esc(grp_lbl)}" data-variant="{_esc(vname)}" '
                    f'data-baseline="{"true" if is_base else "false"}" data-state="ambiguous">'
                )
                parts.append(f"      <title>{_esc(tt_amb)}</title>")
                parts.append(
                    f'      <text x="42.000" y="{cy + 17.0:.3f}" fill="{c["fg"]}" '
                    f'font-family="{_MONO}" font-size="12" font-weight="500">{_esc(alias)}</text>'
                )
                _render_matrix_status_pill(
                    parts,
                    track_x=160.0,
                    track_w=552.0,
                    cy=cy,
                    status_label="DUPLICATE",
                    bg_color=c["warn_bg"],
                    fg_color=c["warn"],
                )
                parts.append("    </g>")
                cy += 26.0
                continue

            r = cell["row"]
            ok = bool(r.get("ok"))
            ws = r.get("wall_s") if ok and _is_valid_num(r.get("wall_s")) else None
            # §4.4 strict state precedence: fail > missing > baseline > classify_delta
            if not ok:
                state, pct = ("fail", None)
            elif ws is None:
                state, pct = ("missing", None)
            elif is_base:
                state, pct = ("baseline", None)
            elif base_ambig_count > 0:
                state, pct = ("missing", None)
            else:
                state, pct = classify_delta(base_wall, ws, "matrix_wall_s")

            fe_ms = r.get("fe_ms")
            be_ms = r.get("be_ms")
            fe_share_txt = ""
            fe_share_note = ""
            if (
                ok
                and _is_valid_num(fe_ms)
                and _is_valid_num(be_ms)
                and float(be_ms) >= 50.0
                and (float(fe_ms) + float(be_ms)) > 0.0
            ):
                fe_frac = float(fe_ms) / (float(fe_ms) + float(be_ms))
                if 0.05 <= fe_frac <= 0.95:
                    fe_share_txt = f"{fe_frac * 100.0:.0f}% FE"
                    fe_share_note = (
                        f"Separate instrumentation run: FE {_fmt_tooltip_val(fe_ms, 'ms')}, "
                        f"BE {_fmt_tooltip_val(be_ms, 'ms')} ({fe_frac * 100.0:.1f}% FE)"
                    )

            tt_str = _matrix_metric_tooltip(
                grp_lbl=grp_lbl,
                vname=vname,
                metric_label="Wall",
                unit="wall_s",
                ok=ok,
                val=ws,
                is_base=is_base,
                base_var=base_var,
                base_val=base_wall,
                base_failed=base_failed,
                base_ambig_count=base_ambig_count,
                state=state,
                pct=pct,
                row=r,
                extra_notes=[fe_share_note] if fe_share_note else None,
            )

            parts.append(
                f'    <g data-role="matrix-bar" data-metric="wall_s" '
                f'data-group="{_esc(grp_lbl)}" data-variant="{_esc(vname)}" '
                f'data-baseline="{"true" if is_base else "false"}" data-state="{_esc(state)}">'
            )
            parts.append(f"      <title>{_esc(tt_str)}</title>")
            parts.append(
                f'      <text x="42.000" y="{cy + 17.0:.3f}" fill="{c["fg"]}" '
                f'font-family="{_MONO}" font-size="12" font-weight="500">{_esc(alias)}</text>'
            )
            if not ok:
                _render_matrix_fail_pill(
                    parts,
                    track_x=160.0,
                    track_w=552.0,
                    cy=cy,
                    status_label=str(r.get("status") or "FAIL"),
                    c=c,
                )
            else:
                parts.append(
                    f'      <rect x="160.000" y="{cy + 6.0:.3f}" width="552.000" height="14.000" '
                    f'rx="2.500" fill="{c["track"]}"/>'
                )
                if ws is not None:
                    if float(ws) > 0.0 and wall_max > 0.0:
                        bw = 552.0 * float(ws) / wall_max
                        parts.append(
                            f'      <rect x="160.000" y="{cy + 6.0:.3f}" width="{bw:.6f}" height="14.000" '
                            f'rx="{min(2.5, bw / 2.0, 7.0):.6f}" fill="{var_colors.get(vname, c["blue"])}"/>'
                        )
                    parts.append(
                        f'      <text x="790.000" y="{cy + 17.0:.3f}" text-anchor="end" fill="{c["fg"]}" '
                        f'font-family="{_MONO}" font-size="12" font-weight="500">{_esc(_fmt_wall_s(ws))}</text>'
                    )
                    if fe_share_txt:
                        parts.append(
                            f'      <text x="864.000" y="{cy + 17.0:.3f}" text-anchor="end" fill="{c["muted"]}" '
                            f'font-family="{_MONO}" font-size="11">{_esc(fe_share_txt)}</text>'
                        )
                    if not is_base:
                        if state in ("missing", "same"):
                            d_txt = _EMDASH
                        elif state == "new":
                            d_txt = "new"
                        else:
                            d_txt = _fmt_pct_signed(pct)
                        d_col = _state_text_color(state, c)
                        parts.append(
                            f'      <text x="946.000" y="{cy + 17.0:.3f}" text-anchor="end" fill="{d_col}" '
                            f'font-family="{_MONO}" font-size="12" font-weight="600">{_esc(d_txt)}</text>'
                        )
                else:
                    parts.append(
                        f'      <text x="790.000" y="{cy + 17.0:.3f}" text-anchor="end" fill="{c["muted"]}" '
                        f'font-family="{_MONO}" font-size="12">{_EMDASH}</text>'
                    )
                    if not is_base:
                        parts.append(
                            f'      <text x="946.000" y="{cy + 17.0:.3f}" text-anchor="end" fill="{c["muted"]}" '
                            f'font-family="{_MONO}" font-size="12">{_EMDASH}</text>'
                        )
            parts.append("    </g>")
            cy += 26.0
    parts.append("  </g>")

    y_bot = y + wall_panel_h + 12.0

    # -------------------------------------------------------------------------
    # Panel 2 (left half): Peak RSS (x=20, w=462, interior 34..468)
    # -------------------------------------------------------------------------
    parts.append('  <g data-role="panel" data-metric="rss_mb">')
    parts.append(
        f'    <rect x="20.000" y="{y_bot:.3f}" width="462.000" height="{bot_panel_h:.3f}" '
        f'rx="8.000" fill="{c["panel"]}" stroke="{c["border"]}" stroke-width="1"/>'
    )
    parts.append(
        f'    <text data-role="panel-title" x="34.000" y="{y_bot + 23.0:.3f}" fill="{c["fg"]}" '
        f'font-family="{_SANS}" font-size="14" font-weight="600">Peak RSS</text>'
    )
    if rss_legend_items:
        parts.append(
            _render_legend(
                rss_leg,
                x_right=468.0,
                inline_y=y_bot + 23.0,
                dedicated_y=y_bot + 41.0,
                c=c,
            )
        )

    cy = y_bot + 36.0 + bottom_extra
    for g_idx, (tu_name, comp_name, grows) in enumerate(groups):
        if g_idx > 0:
            parts.append(
                f'    <line x1="34.000" y1="{cy + 4.0:.3f}" x2="468.000" y2="{cy + 4.0:.3f}" '
                f'stroke="{c["line"]}" stroke-width="1" stroke-opacity="0.8"/>'
            )
            cy += 8.0

        grp_lbl = f"{tu_name}{_MIDDOT}{comp_name}" if multi_compiler else tu_name
        if g_idx == 0 and rss_max_cue:
            cue_w = len(rss_max_cue) * 7.04 + 16.0
            hdr_avail = max(48.0, (314.0 - cue_w) - 34.0)
            parts.append(
                f'    <text x="314.000" y="{cy + 15.0:.3f}" text-anchor="end" fill="{c["muted"]}" '
                f'font-family="{_MONO}" font-size="11">{_esc(rss_max_cue)}</text>'
            )
        else:
            hdr_avail = 434.0
        _append_matrix_section_heading(
            parts,
            x=34.0,
            y=cy + 15.0,
            grp_lbl=grp_lbl,
            hdr_avail=hdr_avail,
            c=c,
        )
        cy += 22.0

        cmap = resolved_cells[(tu_name, comp_name)]
        base_cell = cmap.get(base_var)
        base_ambig_count = (
            int(base_cell["obs_count"])
            if (base_cell is not None and base_cell["_cell_kind"] == "ambiguous")
            else 0
        )
        base_r = (
            base_cell["row"]
            if (base_cell is not None and base_cell["_cell_kind"] == "single")
            else None
        )
        base_failed = base_r is not None and not bool(base_r.get("ok"))
        base_rss = (
            base_r.get("rss_mb")
            if (base_r is not None and base_r.get("ok") and _is_valid_num(base_r.get("rss_mb")))
            else None
        )

        for cell in grows:
            vname = str(cell["variant"])
            alias = var_aliases.get(vname, _fit_mono_chars(vname, 9, middle=True))
            is_base = vname == base_var
            if cell["_cell_kind"] == "ambiguous":
                obs_cnt = int(cell["obs_count"])
                tt_amb = (
                    f"{grp_lbl}{_MIDDOT}{vname}{_MIDDOT}Peak RSS{_MIDDOT}"
                    f"{obs_cnt} observations{_MIDDOT}Ambiguous observations{_MIDDOT}measurement excluded"
                )
                parts.append(
                    f'    <g data-role="matrix-bar" data-metric="rss_mb" '
                    f'data-group="{_esc(grp_lbl)}" data-variant="{_esc(vname)}" '
                    f'data-baseline="{"true" if is_base else "false"}" data-state="ambiguous">'
                )
                parts.append(f"      <title>{_esc(tt_amb)}</title>")
                parts.append(
                    f'      <text x="40.000" y="{cy + 17.0:.3f}" fill="{c["fg"]}" '
                    f'font-family="{_MONO}" font-size="12" font-weight="500">{_esc(alias)}</text>'
                )
                _render_matrix_status_pill(
                    parts,
                    track_x=122.0,
                    track_w=192.0,
                    cy=cy,
                    status_label="DUPLICATE",
                    bg_color=c["warn_bg"],
                    fg_color=c["warn"],
                )
                parts.append("    </g>")
                cy += 26.0
                continue

            r = cell["row"]
            ok = bool(r.get("ok"))
            rss = r.get("rss_mb") if ok and _is_valid_num(r.get("rss_mb")) else None
            if not ok:
                state, pct = ("fail", None)
            elif rss is None:
                state, pct = ("missing", None)
            elif is_base:
                state, pct = ("baseline", None)
            elif base_ambig_count > 0:
                state, pct = ("missing", None)
            else:
                state, pct = classify_delta(base_rss, rss, "rss_mb")

            tt_str = _matrix_metric_tooltip(
                grp_lbl=grp_lbl,
                vname=vname,
                metric_label="Peak RSS",
                unit="rss_mb",
                ok=ok,
                val=rss,
                is_base=is_base,
                base_var=base_var,
                base_val=base_rss,
                base_failed=base_failed,
                base_ambig_count=base_ambig_count,
                state=state,
                pct=pct,
                row=r,
            )

            parts.append(
                f'    <g data-role="matrix-bar" data-metric="rss_mb" '
                f'data-group="{_esc(grp_lbl)}" data-variant="{_esc(vname)}" '
                f'data-baseline="{"true" if is_base else "false"}" data-state="{_esc(state)}">'
            )
            parts.append(f"      <title>{_esc(tt_str)}</title>")
            parts.append(
                f'      <text x="40.000" y="{cy + 17.0:.3f}" fill="{c["fg"]}" '
                f'font-family="{_MONO}" font-size="12" font-weight="500">{_esc(alias)}</text>'
            )
            if not ok:
                _render_matrix_fail_pill(
                    parts,
                    track_x=122.0,
                    track_w=192.0,
                    cy=cy,
                    status_label=str(r.get("status") or "FAIL"),
                    c=c,
                )
            else:
                parts.append(
                    f'      <rect x="122.000" y="{cy + 6.0:.3f}" width="192.000" height="14.000" '
                    f'rx="2.500" fill="{c["track"]}"/>'
                )
                if rss is not None:
                    if float(rss) > 0.0 and rss_max > 0.0:
                        bw = 192.0 * float(rss) / rss_max
                        parts.append(
                            f'      <rect x="122.000" y="{cy + 6.0:.3f}" width="{bw:.6f}" height="14.000" '
                            f'rx="{min(2.5, bw / 2.0, 7.0):.6f}" fill="{var_colors.get(vname, c["blue"])}"/>'
                        )
                    parts.append(
                        f'      <text x="398.000" y="{cy + 17.0:.3f}" text-anchor="end" fill="{c["fg"]}" '
                        f'font-family="{_MONO}" font-size="12" font-weight="500">{_esc(_fmt_rss_mib(rss))}</text>'
                    )
                    if not is_base:
                        d_txt = _EMDASH if state in ("missing", "same") else ("new" if state == "new" else _fmt_pct_signed(pct))
                        d_col = _state_text_color(state, c)
                        parts.append(
                            f'      <text x="468.000" y="{cy + 17.0:.3f}" text-anchor="end" fill="{d_col}" '
                            f'font-family="{_MONO}" font-size="12" font-weight="600">{_esc(d_txt)}</text>'
                        )
                else:
                    parts.append(
                        f'      <text x="398.000" y="{cy + 17.0:.3f}" text-anchor="end" fill="{c["muted"]}" '
                        f'font-family="{_MONO}" font-size="12">{_EMDASH}</text>'
                    )
                    if not is_base:
                        parts.append(
                            f'      <text x="468.000" y="{cy + 17.0:.3f}" text-anchor="end" fill="{c["muted"]}" '
                            f'font-family="{_MONO}" font-size="12">{_EMDASH}</text>'
                        )
            parts.append("    </g>")
            cy += 26.0
    parts.append("  </g>")

    # -------------------------------------------------------------------------
    # Panel 3 (right half): Object size (.o) (x=498, w=462, interior 512..946)
    # -------------------------------------------------------------------------
    parts.append('  <g data-role="panel" data-metric="obj_bytes">')
    parts.append(
        f'    <rect x="498.000" y="{y_bot:.3f}" width="462.000" height="{bot_panel_h:.3f}" '
        f'rx="8.000" fill="{c["panel"]}" stroke="{c["border"]}" stroke-width="1"/>'
    )
    parts.append(
        f'    <text data-role="panel-title" x="512.000" y="{y_bot + 23.0:.3f}" fill="{c["fg"]}" '
        f'font-family="{_SANS}" font-size="14" font-weight="600">Object size (.o)</text>'
    )
    if obj_legend_items:
        parts.append(
            _render_legend(
                obj_leg,
                x_right=946.0,
                inline_y=y_bot + 23.0,
                dedicated_y=y_bot + 41.0,
                c=c,
            )
        )

    cy = y_bot + 36.0 + bottom_extra
    obj_row_counter = 0
    for g_idx, (tu_name, comp_name, grows) in enumerate(groups):
        if g_idx > 0:
            parts.append(
                f'    <line x1="512.000" y1="{cy + 4.0:.3f}" x2="946.000" y2="{cy + 4.0:.3f}" '
                f'stroke="{c["line"]}" stroke-width="1" stroke-opacity="0.8"/>'
            )
            cy += 8.0

        grp_lbl = f"{tu_name}{_MIDDOT}{comp_name}" if multi_compiler else tu_name
        if g_idx == 0 and obj_max_cue:
            cue_w = len(obj_max_cue) * 7.04 + 16.0
            hdr_avail = max(48.0, (792.0 - cue_w) - 512.0)
            parts.append(
                f'    <text x="792.000" y="{cy + 15.0:.3f}" text-anchor="end" fill="{c["muted"]}" '
                f'font-family="{_MONO}" font-size="11">{_esc(obj_max_cue)}</text>'
            )
        else:
            hdr_avail = 434.0
        _append_matrix_section_heading(
            parts,
            x=512.0,
            y=cy + 15.0,
            grp_lbl=grp_lbl,
            hdr_avail=hdr_avail,
            c=c,
        )
        cy += 22.0

        cmap = resolved_cells[(tu_name, comp_name)]
        base_cell = cmap.get(base_var)
        base_ambig_count = (
            int(base_cell["obs_count"])
            if (base_cell is not None and base_cell["_cell_kind"] == "ambiguous")
            else 0
        )
        base_r = (
            base_cell["row"]
            if (base_cell is not None and base_cell["_cell_kind"] == "single")
            else None
        )
        base_failed = base_r is not None and not bool(base_r.get("ok"))
        base_obj = (
            base_r.get("obj_bytes")
            if (base_r is not None and base_r.get("ok") and _is_valid_num(base_r.get("obj_bytes")))
            else None
        )

        for cell in grows:
            vname = str(cell["variant"])
            alias = var_aliases.get(vname, _fit_mono_chars(vname, 9, middle=True))
            is_base = vname == base_var
            if cell["_cell_kind"] == "ambiguous":
                obs_cnt = int(cell["obs_count"])
                tt_amb = (
                    f"{grp_lbl}{_MIDDOT}{vname}{_MIDDOT}Object{_MIDDOT}"
                    f"{obs_cnt} observations{_MIDDOT}Ambiguous observations{_MIDDOT}measurement excluded"
                )
                parts.append(
                    f'    <g data-role="matrix-bar" data-metric="obj_bytes" '
                    f'data-group="{_esc(grp_lbl)}" data-variant="{_esc(vname)}" '
                    f'data-baseline="{"true" if is_base else "false"}" data-state="ambiguous">'
                )
                parts.append(f"      <title>{_esc(tt_amb)}</title>")
                parts.append(
                    f'      <text x="518.000" y="{cy + 17.0:.3f}" fill="{c["fg"]}" '
                    f'font-family="{_MONO}" font-size="12" font-weight="500">{_esc(alias)}</text>'
                )
                _render_matrix_status_pill(
                    parts,
                    track_x=600.0,
                    track_w=192.0,
                    cy=cy,
                    status_label="DUPLICATE",
                    bg_color=c["warn_bg"],
                    fg_color=c["warn"],
                )
                parts.append("    </g>")
                obj_row_counter += 1
                cy += 26.0
                continue

            r = cell["row"]
            ok = bool(r.get("ok"))
            ob = r.get("obj_bytes") if ok and _is_valid_num(r.get("obj_bytes")) else None
            if not ok:
                state, pct = ("fail", None)
            elif ob is None:
                state, pct = ("missing", None)
            elif is_base:
                state, pct = ("baseline", None)
            elif base_ambig_count > 0:
                state, pct = ("missing", None)
            else:
                state, pct = classify_delta(base_obj, ob, "obj_bytes")

            comp_mode, comp_segs, comp_note = obj_comp_by_id.get(id(r), ("none", [], ""))
            extra_notes = [comp_note] if comp_note else None
            tt_str = _matrix_metric_tooltip(
                grp_lbl=grp_lbl,
                vname=vname,
                metric_label="Object",
                unit="bytes",
                ok=ok,
                val=ob,
                is_base=is_base,
                base_var=base_var,
                base_val=base_obj,
                base_failed=base_failed,
                base_ambig_count=base_ambig_count,
                state=state,
                pct=pct,
                row=r,
                extra_notes=extra_notes,
            )

            parts.append(
                f'    <g data-role="matrix-bar" data-metric="obj_bytes" '
                f'data-group="{_esc(grp_lbl)}" data-variant="{_esc(vname)}" '
                f'data-baseline="{"true" if is_base else "false"}" data-state="{_esc(state)}">'
            )
            parts.append(f"      <title>{_esc(tt_str)}</title>")
            parts.append(
                f'      <text x="518.000" y="{cy + 17.0:.3f}" fill="{c["fg"]}" '
                f'font-family="{_MONO}" font-size="12" font-weight="500">{_esc(alias)}</text>'
            )
            if not ok:
                _render_matrix_fail_pill(
                    parts,
                    track_x=600.0,
                    track_w=192.0,
                    cy=cy,
                    status_label=str(r.get("status") or "FAIL"),
                    c=c,
                )
            else:
                parts.append(
                    f'      <rect x="600.000" y="{cy + 6.0:.3f}" width="192.000" height="14.000" '
                    f'rx="2.500" fill="{c["track"]}"/>'
                )
                if ob is not None:
                    ob_f = float(ob)
                    if ob_f > 0.0 and obj_max > 0.0:
                        tot_w = 192.0 * ob_f / obj_max
                        if comp_mode == "segmented" and comp_segs:
                            seg_tuples = [
                                (
                                    sn,
                                    192.0 * sb / obj_max,
                                    sc,
                                    _fmt_obj_seg_tooltip(sn, sb),
                                )
                                for sn, sb, sc in comp_segs
                                if sb > _EPS
                            ]
                            _render_compound_bar(
                                parts,
                                defs,
                                clip_id=f"matrix-object-{obj_row_counter}",
                                x=600.0,
                                y=cy + 6.0,
                                total_w=tot_w,
                                height=14.0,
                                rx=2.5,
                                segments=seg_tuples,
                            )
                        elif comp_mode == "total":
                            parts.append(
                                f'      <rect x="600.000" y="{cy + 6.0:.3f}" width="{tot_w:.6f}" height="14.000" '
                                f'rx="{min(2.5, tot_w / 2.0, 7.0):.6f}" fill="{c["cyan"]}"/>'
                            )
                    parts.append(
                        f'      <text x="876.000" y="{cy + 17.0:.3f}" text-anchor="end" fill="{c["fg"]}" '
                        f'font-family="{_MONO}" font-size="12" font-weight="500">{_esc(_fmt_bytes_bin(ob))}</text>'
                    )
                    if not is_base:
                        d_txt = _EMDASH if state in ("missing", "same") else ("new" if state == "new" else _fmt_pct_signed(pct))
                        d_col = _state_text_color(state, c)
                        parts.append(
                            f'      <text x="946.000" y="{cy + 17.0:.3f}" text-anchor="end" fill="{d_col}" '
                            f'font-family="{_MONO}" font-size="12" font-weight="600">{_esc(d_txt)}</text>'
                        )
                else:
                    parts.append(
                        f'      <text x="876.000" y="{cy + 17.0:.3f}" text-anchor="end" fill="{c["muted"]}" '
                        f'font-family="{_MONO}" font-size="12">{_EMDASH}</text>'
                    )
                    if not is_base:
                        parts.append(
                            f'      <text x="946.000" y="{cy + 17.0:.3f}" text-anchor="end" fill="{c["muted"]}" '
                            f'font-family="{_MONO}" font-size="12">{_EMDASH}</text>'
                        )
            parts.append("    </g>")
            obj_row_counter += 1
            cy += 26.0
    parts.append("  </g>")

    total_h = y_bot + bot_panel_h + 16.0
    return _svg_shell(width, total_h, title, c, parts, defs=defs or None)


# =============================================================================
# 2. TRACE SVG: Honest Compiler Phases + Single Full-Width Hotspot Table
# =============================================================================


_DROP_NS_SEGMENTS = frozenset({"__1", "__cxx11", "detail", "internal", "impl", "__details"})
_TRAILING_QUALS_RE = re.compile(r"\s*(?:const|volatile|noexcept|&&|&)\s*$")
_CLOSURE_OP_RE = re.compile(r"^operator\s*\(\s*(?:\.\.\.)?\s*\)$")
_ANON_CLOSURE_RE = re.compile(r"^(?:\(\.\.\.\)|\(lambda\b.*\)|\(anonymous\b.*\)|\$_\d+)$")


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


def _strip_trailing_qualifiers(s: str) -> str:
    prev = None
    cur = s.strip()
    while cur != prev:
        prev = cur
        cur = _TRAILING_QUALS_RE.sub("", cur).strip()
    return cur


def _strip_return_type(s: str) -> str:
    """Strip leading C++ return type while preserving overloaded operator spellings."""
    if " " not in s:
        return s.lstrip("*&")
    tokens = [t for t in _split_top_level(s, " ") if t]
    if not tokens:
        return s
    # Preserve `...::operator bool` / `...::operator new` / `operator+` etc.
    if len(tokens) >= 2 and (tokens[-2] == "operator" or tokens[-2].endswith("::operator")):
        res = f"{tokens[-2]} {tokens[-1]}"
    else:
        qual = [t for t in tokens if "::" in t]
        res = qual[-1] if qual else tokens[-1]
    return res.lstrip("*&")


def _clean_enclosing_segment(seg: str) -> str:
    """Strip placeholder parameter lists from an enclosing function/method segment."""
    s = _strip_trailing_qualifiers(seg)
    s = re.sub(r"(?<!operator)\(\.\.\.\)\s*$", "", s).strip()
    s = re.sub(r"(?<!operator)\(\)\s*$", "", s).strip()
    return s


def _normalize_cpp_symbol(raw: str) -> str:
    """
    Normalize a C++ symbol in §3.3 order:
      1. Remove `<...>` placeholders first.
      2. Recognize closure signatures (`...::method(...)::(...)::operator(...)`) before dropping segments.
      3. Strip trailing qualifiers, ordinary placeholder arg lists, and return types while preserving operators.
    """
    s = raw.strip()
    if not s:
        return ""
    # Step 1: Remove placeholder `<...>` BEFORE stripping parameter lists and qualifiers
    s = s.replace("<...>", "")
    s = _strip_trailing_qualifiers(s)
    s = _strip_return_type(s)
    s = re.sub(r"::{2,}", "::", s).strip(":")
    if not s:
        return ""

    # Step 2: Check closure signature (`...::(...)::operator(...)` or `(lambda...)::operator(...)`)
    segs = [seg for seg in _split_top_level(s, "::") if seg]
    if len(segs) >= 2 and _CLOSURE_OP_RE.match(_strip_trailing_qualifiers(segs[-1])) and _ANON_CLOSURE_RE.match(segs[-2].strip()):
        end_idx = len(segs) - 2
        while (
            end_idx >= 2
            and _CLOSURE_OP_RE.match(_strip_trailing_qualifiers(segs[end_idx - 1]))
            and _ANON_CLOSURE_RE.match(segs[end_idx - 2].strip())
        ):
            end_idx -= 2
        enclosing = [_clean_enclosing_segment(seg) for seg in segs[:end_idx]]
        enclosing = [seg for seg in enclosing if seg]
        if enclosing:
            return "::".join(enclosing) + f" {_ARROW} \u03bb::operator()"
        return "\u03bb::operator()"

    # Step 3: Ordinary symbol: strip trailing placeholder arg list without breaking operator()
    if re.search(r"operator\s*\(\.\.\.\)\s*$", s):
        s = re.sub(r"operator\s*\(\.\.\.\)\s*$", "operator()", s)
    else:
        s = re.sub(r"(?<!operator)\(\.\.\.\)\s*$", "", s).strip()
        s = re.sub(r"(?<!operator)\(\)\s*$", "", s).strip()
        s = _strip_trailing_qualifiers(s)
    s = re.sub(r"::{2,}", "::", s).strip(":")
    return s


def _shorten_cpp_symbol(raw: str, max_chars: int = 52, *, keep_segments: int = 2) -> str:
    """
    Shorten a C++ symbol/family label preserving Class::method identity and
    normalizing recognized closures to `Class::method → λ::operator()`.
    """
    s = _normalize_cpp_symbol(raw)
    if not s:
        return ""

    closure_sfx = f" {_ARROW} \u03bb::operator()"
    if s.endswith(closure_sfx):
        owner = s[: -len(closure_sfx)]
        if "::" in owner:
            segs = [seg for seg in _split_top_level(owner, "::") if seg]
            if len(segs) > keep_segments:
                segs = [seg for seg in segs[:-keep_segments] if seg not in _DROP_NS_SEGMENTS] + segs[-keep_segments:]
            if len(segs) > keep_segments:
                owner = "::".join(segs[-keep_segments:])
            else:
                owner = "::".join(segs)
        out = f"{owner}{closure_sfx}" if owner else "\u03bb::operator()"
        if len(out) <= max_chars:
            return out
        return _fit_mono_chars(owner, max_chars, suffix=closure_sfx, middle=True)

    if "::" in s:
        segs = [seg for seg in _split_top_level(s, "::") if seg]
        if segs and segs[-1].startswith("operator"):
            keep = max(keep_segments, 3)
        else:
            keep = keep_segments
        if len(segs) > keep:
            segs = [seg for seg in segs[:-keep] if seg not in _DROP_NS_SEGMENTS] + segs[-keep:]
        if len(segs) > keep:
            s = "::".join(segs[-keep:])
        else:
            s = "::".join(segs)

    if len(s) <= max_chars:
        return s
    return _fit_mono_chars(s, max_chars, middle=True)


def _disambiguate_trace_labels(
    rows: list[dict[str, Any]],
    max_chars: int = 52,
) -> dict[int, str]:
    """Produce distinct display labels for trace hotspot rows, rechecking post-fit uniqueness."""
    labels: dict[int, str] = {}
    for idx, row in enumerate(rows):
        cat = row["category"]
        full = row["full_name"]
        if cat == "pass":
            labels[idx] = _fit_mono_chars(full, max_chars, middle=True)
        else:
            labels[idx] = _shorten_cpp_symbol(full, max_chars=max_chars, keep_segments=2)

    # Step 1: Restore extra namespace segments for colliding symbols
    for keep in (3, 4, 5, 8):
        groups: dict[str, list[int]] = defaultdict(list)
        for idx, lbl in labels.items():
            groups[lbl].append(idx)
        collisions = [g for g in groups.values() if len(g) > 1]
        if not collisions:
            break
        for grp in collisions:
            for idx in grp:
                row = rows[idx]
                if row["category"] != "pass":
                    labels[idx] = _shorten_cpp_symbol(row["full_name"], max_chars=max_chars, keep_segments=keep)

    # Step 2: Preserve differing tail when symbols share a very long prefix
    groups = defaultdict(list)
    for idx, lbl in labels.items():
        groups[lbl].append(idx)
    for grp in groups.values():
        if len(grp) <= 1:
            continue
        fulls = [rows[idx]["full_name"] for idx in grp]
        lcp = 0
        min_len = min(len(f) for f in fulls)
        while lcp < min_len and len({f[lcp] for f in fulls}) == 1:
            lcp += 1
        if 0 < lcp < min_len:
            for idx in grp:
                tail = rows[idx]["full_name"][lcp:].lstrip(": ")
                cand = f"{_ELLIPSIS}{tail}"
                labels[idx] = _fit_mono_chars(cand, max_chars, middle=True)

    # Step 3: Kind disambiguator, then shared deterministic uniqueness recheck
    groups = defaultdict(list)
    for idx, lbl in labels.items():
        groups[lbl].append(idx)
    for grp in groups.values():
        if len(grp) <= 1:
            continue
        kinds = {rows[idx].get("kind") or "" for idx in grp}
        if len(kinds) == len(grp):
            for idx in grp:
                kshort = str(rows[idx].get("kind") or "").replace("Instantiate", "")
                sfx = f" [{kshort}]" if kshort else ""
                labels[idx] = _fit_mono_chars(labels[idx], max_chars, suffix=sfx, middle=True)

    return _ensure_unique_fitted_labels(
        list(range(len(rows))),
        labels,
        {idx: rows[idx]["full_name"] for idx in range(len(rows))},
        max_chars,
        middle=True,
    )


def _extract_honest_phases(tr: dict[str, Any]) -> dict[str, Any]:
    """
    Compute honest non-overlapping phase split from raw totals_ms.
    Retains valid zero ExecuteCompiler distinctly from unavailable (None).
    Never rescales or sums inclusive sub-timers.
    """
    totals = tr.get("totals_ms") if isinstance(tr.get("totals_ms"), dict) else {}
    e_raw = totals.get("ExecuteCompiler")
    f_raw = totals.get("Frontend")
    b_raw = totals.get("Backend")
    overlap = bool(tr.get("frontend_backend_overlap"))

    e_val = float(e_raw) if _is_valid_num(e_raw) else None
    f_val = float(f_raw) if _is_valid_num(f_raw) else None
    b_val = float(b_raw) if _is_valid_num(b_raw) else None

    segments: list[tuple[str, float]] | None = None
    reason = ""
    state = "missing"

    if e_val is None:
        reason = "ExecuteCompiler total unavailable"
        state = "missing"
        other_dec: Decimal | None = None
    elif e_val == 0.0:
        other_dec = None
        if overlap:
            reason = "Overlapping Frontend/Backend spans in raw trace"
            state = "unsplit"
        elif (f_val is not None and f_val > _EPS) or (b_val is not None and b_val > _EPS):
            reason = (
                f"Frontend ({_fmt_tooltip_val(f_raw, 'ms')}) + Backend ({_fmt_tooltip_val(b_raw, 'ms')}) "
                f"exceeds ExecuteCompiler (0.00 ms)"
            )
            state = "unsplit"
        else:
            segments = []
            state = "zero"
            other_dec = Decimal("0")
    elif overlap:
        reason = "Overlapping Frontend/Backend spans in raw trace"
        state = "unsplit"
        other_dec = None
    elif f_val is None or b_val is None:
        reason = "Frontend or Backend total unavailable"
        state = "unsplit"
        other_dec = None
    else:
        e_dec = _dec(e_raw)
        f_dec = _dec(f_raw)
        b_dec = _dec(b_raw)
        res_dec = e_dec - f_dec - b_dec
        if res_dec < Decimal("0"):
            reason = (
                f"Frontend ({_fmt_tooltip_val(f_raw, 'ms')}) + Backend ({_fmt_tooltip_val(b_raw, 'ms')}) "
                f"exceeds ExecuteCompiler ({_fmt_tooltip_val(e_raw, 'ms')})"
            )
            state = "unsplit"
            other_dec = None
        else:
            other_dec = res_dec
            other_f = float(other_dec)
            segs: list[tuple[str, float]] = []
            if f_val > _EPS:
                segs.append(("Frontend", f_val))
            if b_val > _EPS:
                segs.append(("Backend", b_val))
            if other_dec > Decimal("0") and other_f > _EPS:
                segs.append(("Other", other_f))
            segments = segs
            state = "ok"

    return {
        "exec_ms": e_val,
        "exec_raw": e_raw if e_val is not None else None,
        "fe_ms": f_val,
        "fe_raw": f_raw if f_val is not None else None,
        "be_ms": b_val,
        "be_raw": b_raw if b_val is not None else None,
        "other_dec": other_dec,
        "segments": segments,
        "state": state,
        "reason": reason,
    }


def _fmt_trace_hotspot_delta_bounded(delta_ms: float, *, max_chars: int = 11) -> str:
    """Width-aware formatter for signed Trace hotspot ms deltas (budget <= 11 chars)."""
    base = _fmt_signed_ms(delta_ms)
    if len(base) <= max_chars:
        return base
    sign = _MINUS if delta_ms < 0 else "+"
    sec = abs(delta_ms) / 1000.0
    for dec, th in ((2, True), (1, True), (0, True), (0, False)):
        cand = f"{sign}{_fmt_sec_clean(sec, dec, thousands=th)}s"
        if len(cand) <= max_chars:
            return cand
    for dec in (2, 1, 0):
        cand = f"{sign}{_fmt_sci_compact(sec, dec)}s"
        if len(cand) <= max_chars:
            return cand
    return _fit_mono_chars(f"{sign}{_fmt_sci_compact(sec, 0)}s", max_chars)


def _fmt_trace_hotspot_pct_bounded(pct: float | None, *, max_chars: int = 11) -> str:
    """Width-aware formatter for signed Trace hotspot percentage deltas (budget <= 11 chars)."""
    base = _fmt_pct_signed(pct)
    if pct is None or len(base) <= max_chars:
        return base
    sign = _MINUS if pct < 0 else "+"
    mag = abs(pct)
    for fmt in (f"{sign}{mag:,.0f}%", f"{sign}{mag:.0f}%"):
        if len(fmt) <= max_chars:
            return fmt
    for dec in (2, 1, 0):
        cand = f"{sign}{_fmt_sci_compact(mag, dec)}%"
        if len(cand) <= max_chars:
            return cand
    return _fit_mono_chars(f"{sign}{_fmt_sci_compact(mag, 0)}%", max_chars)


def _format_trace_hotspot_delta(
    before_ms: float | None,
    after_ms: float | None,
    total_ms: float | None,
) -> tuple[str, str]:
    """
    Format and classify a trace hotspot delta cell.
    Returns (display_text, state). When before < 20ms and both present, displays signed ms.
    """
    state, pct = classify_delta(before_ms, after_ms, "hotspot_ms", total_ms=total_ms)
    if state == "missing":
        return (_EMDASH, "missing")
    if state == "same":
        return (_EMDASH, "same")
    if state == "new":
        return ("new", "new")
    assert before_ms is not None and after_ms is not None
    if float(before_ms) < 20.0:
        return (_fmt_trace_hotspot_delta_bounded(float(after_ms) - float(before_ms), max_chars=11), state)
    return (_fmt_trace_hotspot_pct_bounded(pct, max_chars=11), state)


def _derive_trace_context_spec(
    after: dict[str, Any],
    before: dict[str, Any] | None,
) -> tuple[dict[str, Any], str]:
    """Return structured header context spec and plain title context string."""

    def _split_label(rep: dict[str, Any]) -> tuple[str, str]:
        raw_lbl = str(rep.get("label") or rep.get("input") or "trace").strip()
        v_lbl = str(rep.get("variant_label") or "").strip()
        m = re.match(r"^(.*?)\s*\[(.+)\]$", raw_lbl)
        if m:
            base = m.group(1).strip()
            bracket = m.group(2).strip()
            if not v_lbl:
                v_lbl = re.sub(r"\s*\([0-9a-fA-F]{6,12}\)$", "", bracket).strip()
        else:
            base = raw_lbl
        base = Path(base).name if "/" in base else base
        return base, v_lbl

    a_tu, a_var = _split_label(after)
    if before is None:
        full = f"{a_tu}{_MIDDOT}{a_var}" if a_var else a_tu
        return ({"kind": "single", "text": full, "title": full}, full)

    b_tu, b_var = _split_label(before)
    full_b_var = b_var
    full_a_var = a_var
    if b_var.startswith("origin/") and a_var.startswith("origin/"):
        b_var = b_var[len("origin/") :]
        a_var = a_var[len("origin/") :]
    if b_var and a_var:
        full_disp = f"{a_tu}{_MIDDOT}{b_var} {_ARROW} {a_var}"
        full_tt = f"{a_tu}{_MIDDOT}{full_b_var} {_ARROW} {full_a_var}"
        return (
            {
                "kind": "pair",
                "prefix": f"{a_tu}{_MIDDOT}",
                "left": b_var,
                "right": a_var,
                "title": full_tt,
            },
            full_disp,
        )
    if b_tu != a_tu:
        full_disp = f"{b_tu} {_ARROW} {a_tu}"
        return ({"kind": "pair", "left": b_tu, "right": a_tu, "title": full_disp}, full_disp)
    full_disp = f"{a_tu}{_MIDDOT}before {_ARROW} after"
    return (
        {"kind": "pair", "prefix": f"{a_tu}{_MIDDOT}", "left": "before", "right": "after", "title": full_disp},
        full_disp,
    )


def _build_trace_category_map(
    items: list[dict[str, Any]],
    *,
    key_fn: Callable[[dict[str, Any]], tuple[Any, str, str, bool]],
    val_field: str,
) -> tuple[dict[Any, dict[str, Any]], set[Any]]:
    """
    Build {key: entry} and set of ambiguous truncated keys from a trace list.
    key_fn returns (key, full_name, kind, is_truncated_legacy).
    """
    out: dict[Any, dict[str, Any]] = {}
    counts: Counter[Any] = Counter()
    ambiguous: set[Any] = set()
    for r in items:
        if not isinstance(r, dict):
            continue
        val = r.get(val_field)
        if not _is_valid_num(val):
            continue
        k, full_nm, kind, is_trunc = key_fn(r)
        if not full_nm:
            continue
        counts[k] += 1
        if is_trunc and counts[k] > 1:
            ambiguous.add(k)
        v_f = float(val)
        cnt = int(r["count"]) if _is_valid_nonneg_int(r.get("count")) else None
        if k not in out or v_f > out[k]["ms"]:
            out[k] = {
                "full_name": full_nm,
                "kind": kind,
                "ms": v_f,
                "raw_ms": val,
                "count": cnt,
            }
    return out, ambiguous


def _smell_evidence_title(smell: dict[str, Any], endpoint_label: str) -> str:
    """Build rich diagnostic tooltip from producer summary and structured details."""
    sid = str(smell.get("id") or "diagnostic")
    summary = str(smell.get("summary") or "").strip()
    details = smell.get("details") if isinstance(smell.get("details"), dict) else {}
    bits = [f"{endpoint_label}: {sid}"]
    if summary:
        bits.append(summary)
    if details:
        det_parts: list[str] = []
        if _is_valid_num(details.get("threshold")):
            det_parts.append(f"threshold {details['threshold']}")
        if _is_valid_num(details.get("total_count")):
            det_parts.append(f"count {int(details['total_count']):,}x")
        elif _is_valid_num(details.get("count")):
            det_parts.append(f"count {int(details['count']):,}x")
        if _is_valid_num(details.get("total_self_ms")):
            det_parts.append(f"self {_fmt_tooltip_val(details['total_self_ms'], 'ms')}")
        elif _is_valid_num(details.get("self_ms")):
            det_parts.append(f"self {_fmt_tooltip_val(details['self_ms'], 'ms')}")
        if _is_valid_num(details.get("max_cfg_blocks")):
            det_parts.append(f"MaxCFG {int(details['max_cfg_blocks']):,} blocks")
        top_fams = details.get("top_families")
        if isinstance(top_fams, list) and top_fams:
            first = top_fams[0]
            if isinstance(first, dict):
                fam = str(first.get("full_family") or first.get("family") or "")
                fcnt = first.get("count")
                fself = first.get("self_ms")
                if fam:
                    fbit = f"top family {fam}"
                    if _is_valid_num(fcnt):
                        fbit += f" ({int(fcnt):,}x"
                        if _is_valid_num(fself):
                            fbit += f", {_fmt_tooltip_val(fself, 'ms')} self"
                        fbit += ")"
                    elif _is_valid_num(fself):
                        fbit += f" ({_fmt_tooltip_val(fself, 'ms')} self)"
                    det_parts.append(fbit)
        if det_parts:
            bits.append("; ".join(det_parts))
    return _MIDDOT.join(bits)


def _fmt_sec_clean(sec: float, decimals: int, *, thousands: bool = True) -> str:
    """Format nonnegative seconds with nonzero guard and stripped trailing zeros."""
    if sec == 0.0:
        return "0"
    thresh = 0.5 * (10.0 ** (-decimals))
    if sec < thresh:
        if decimals > 0:
            return f"<{10.0 ** (-decimals):.{decimals}f}"
        return "<1"
    s = f"{sec:,.{decimals}f}" if thousands else f"{sec:.{decimals}f}"
    if decimals > 0 and "." in s:
        s = s.rstrip("0").rstrip(".")
    return s


def _fmt_sci_compact(val: float, decimals: int) -> str:
    if val == 0.0:
        return "0"
    if val < 1e-6:
        return "<1e-6"
    raw = f"{val:.{decimals}e}"
    mant, exp_s = raw.split("e", 1)
    if "." in mant:
        mant = mant.rstrip("0").rstrip(".")
    return f"{mant}e{int(exp_s)}"


def _fmt_trace_hotspot_ms_single(ms: float | None, *, max_chars: int = 17) -> str:
    """Width-aware formatter for a single or one-sided Trace hotspot duration."""
    if not _is_valid_num(ms):
        return _EMDASH
    base = _fmt_ms_compact(ms)
    if len(base) <= max_chars:
        return base
    sec = float(ms) / 1000.0
    for dec, th in ((2, True), (1, True), (0, True), (0, False)):
        cand = f"{_fmt_sec_clean(sec, dec, thousands=th)}s"
        if len(cand) <= max_chars:
            return cand
    for dec in (2, 1, 0):
        cand = f"{_fmt_sci_compact(sec, dec)}s"
        if len(cand) <= max_chars:
            return cand
    return _fit_mono_chars(f"{_fmt_sci_compact(sec, 0)}s", max_chars)


def _fmt_trace_hotspot_ms_pair(
    before_ms: float | None,
    after_ms: float | None,
    *,
    max_chars: int = 17,
) -> str:
    """Width-aware formatter for Trace comparison hotspot pairs (budget 17 chars = 136px)."""
    b_ok = _is_valid_num(before_ms)
    a_ok = _is_valid_num(after_ms)
    base = _fmt_ms_pair(before_ms, after_ms)
    if len(base) <= max_chars:
        return base
    if not (b_ok and a_ok):
        bs = _fmt_trace_hotspot_ms_single(before_ms, max_chars=max(4, max_chars - 4))
        as_ = _fmt_trace_hotspot_ms_single(after_ms, max_chars=max(4, max_chars - 4))
        return f"{bs} {_ARROW} {as_}"

    bs_f = float(before_ms) / 1000.0
    as_f = float(after_ms) / 1000.0
    for dec, th in ((2, True), (1, True), (0, True), (0, False)):
        cand = (
            f"{_fmt_sec_clean(bs_f, dec, thousands=th)} {_ARROW} "
            f"{_fmt_sec_clean(as_f, dec, thousands=th)}s"
        )
        if len(cand) <= max_chars:
            return cand
    for dec in (1, 0):
        cand = f"{_fmt_sci_compact(bs_f, dec)} {_ARROW} {_fmt_sci_compact(as_f, dec)}s"
        if len(cand) <= max_chars:
            return cand
    cand_tight = f"{_fmt_sci_compact(bs_f, 0)}{_ARROW}{_fmt_sci_compact(as_f, 0)}s"
    if len(cand_tight) <= max_chars:
        return cand_tight
    return _fit_mono_chars(cand_tight, max_chars)


def _fmt_trace_hero_dur(ms: float) -> str:
    """Format ExecuteCompiler duration for hero pill (seconds for >= 50ms, ms below)."""
    if ms == 0.0:
        return "0 ms"
    if ms < 50.0:
        return _fmt_ms_compact(ms)
    return _fmt_wall_s(ms / 1000.0)


def render_trace_svg(
    after: dict[str, Any],
    *,
    before: dict[str, Any] | None = None,
    theme: str = "dark",
) -> str:
    """Render honest compiler phase split + single full-width hotspot table for `bssan trace --svg`."""
    if theme not in SVG_THEMES:
        raise ValueError(f"Unsupported SVG theme {theme!r}")
    c = SVG_THEMES[theme]

    width = 980
    parts: list[str] = []
    defs: list[str] = []
    has_vs = before is not None

    a_tr = after.get("trace") if isinstance(after.get("trace"), dict) else {}
    b_tr = (before.get("trace") if isinstance(before.get("trace"), dict) else {}) if before else {}

    a_phase = _extract_honest_phases(a_tr)
    b_phase = _extract_honest_phases(b_tr) if has_vs else None

    ctx_spec, ctx_str = _derive_trace_context_spec(after, before)
    title = f"BSSan Compiler Trace \u2014 {ctx_str}"

    # Hero badge from measured ExecuteCompiler only (zero is a measured endpoint!)
    a_exec = a_phase["exec_ms"]
    b_exec = b_phase["exec_ms"] if b_phase is not None else None
    positive_execs = [v for v in (b_exec, a_exec) if v is not None and v > 0.0]
    gate_total_ms = max(positive_execs) if positive_execs else None

    if has_vs:
        if b_exec is not None and a_exec is not None:
            h_state, h_pct = classify_delta(b_exec, a_exec, "phase_ms", total_ms=gate_total_ms)
            b_disp = _fmt_trace_hero_dur(b_exec)
            a_disp = _fmt_trace_hero_dur(a_exec)
            if h_state == "new":
                suffix_s = "new"
            elif h_state == "same" and b_exec == 0.0 and a_exec == 0.0:
                suffix_s = "same"
            else:
                suffix_s = _fmt_pct_signed(h_pct)
            h_txt = f"{b_disp} {_ARROW} {a_disp}{_MIDDOT}{suffix_s}"
            b_comp = _fmt_build_s(b_exec / 1000.0)
            a_comp = _fmt_build_s(a_exec / 1000.0)
            h_compact = f"{b_comp} {_ARROW} {a_comp}{_MIDDOT}{suffix_s}"
            if h_state == "good":
                h_fg, h_bg = c["good"], c["good_bg"]
            elif h_state == "bad":
                h_fg, h_bg = c["bad"], c["bad_bg"]
            else:
                h_fg, h_bg = c["muted"], c["panel_alt"]
            hero_tt = (
                f"ExecuteCompiler{_MIDDOT}"
                f"{_fmt_tooltip_pair(b_phase['exec_raw'], a_phase['exec_raw'], 'ms', pct=h_pct, state=h_state)}"
            )
            hero_spec = {
                "text": h_txt,
                "compact": h_compact,
                "fg": h_fg,
                "bg": h_bg,
                "border": h_fg if h_state in ("good", "bad") else c["border"],
                "state": h_state,
                "title": hero_tt,
            }
        else:
            hero_spec = {
                "text": "Compiler total unavailable",
                "fg": c["muted"],
                "bg": c["panel_alt"],
                "border": c["border"],
                "state": "missing",
                "title": (
                    f"ExecuteCompiler total missing on "
                    f"{'both sides' if (b_exec is None and a_exec is None) else ('before' if b_exec is None else 'after')}"
                ),
            }
    else:
        if a_exec is not None:
            hero_spec = {
                "text": f"ExecuteCompiler {_fmt_trace_hero_dur(a_exec)}",
                "fg": c["blue"],
                "bg": c["blue_bg"],
                "border": c["blue"],
                "state": "single",
                "title": f"Measured ExecuteCompiler: {_fmt_tooltip_val(a_phase['exec_raw'], 'ms')}",
            }
        else:
            hero_spec = {
                "text": "Compiler total unavailable",
                "fg": c["muted"],
                "bg": c["panel_alt"],
                "border": c["border"],
                "state": "missing",
                "title": "ExecuteCompiler total missing in trace",
            }

    # Three independent titled subtitle cells: RSS (x=20), AST (x=330), .o (x=640)
    a_timing = after.get("timing") or {}
    b_timing = (before or {}).get("timing") or {}
    a_ast = after.get("ast_stats") or {}
    b_ast = (before or {}).get("ast_stats") or {}
    a_obj = after.get("object") or {}
    b_obj = (before or {}).get("object") or {}

    sub_cells: list[dict[str, Any]] = []
    a_rss = a_timing.get("rss_mb") if _is_valid_num(a_timing.get("rss_mb")) else None
    b_rss = b_timing.get("rss_mb") if (has_vs and _is_valid_num(b_timing.get("rss_mb"))) else None
    if has_vs and (b_rss is not None or a_rss is not None):
        r_st, r_pct = classify_delta(b_rss, a_rss, "rss_mb")
        sub_cells.append(
            {
                "x": 20.0,
                "width": 300.0,
                "text": f"RSS {_fmt_rss_pair(b_rss, a_rss)}",
                "title": f"Peak RSS{_MIDDOT}{_fmt_tooltip_pair(b_rss, a_rss, 'rss_mb', pct=r_pct, state=r_st)}",
                "role": "subtitle-metric",
            }
        )
    elif not has_vs and a_rss is not None:
        sub_cells.append(
            {
                "x": 20.0,
                "width": 300.0,
                "text": f"RSS {_fmt_rss_mib(a_rss)}",
                "title": f"Peak RSS{_MIDDOT}{_fmt_tooltip_val(a_rss, 'rss_mb')}",
                "role": "subtitle-metric",
            }
        )

    a_ast_b = a_ast.get("ast_alloc_bytes") if _is_valid_num(a_ast.get("ast_alloc_bytes")) else None
    b_ast_b = b_ast.get("ast_alloc_bytes") if (has_vs and _is_valid_num(b_ast.get("ast_alloc_bytes"))) else None
    if has_vs and (b_ast_b is not None or a_ast_b is not None):
        as_st, as_pct = classify_delta(b_ast_b, a_ast_b, "ast_alloc_bytes")
        sub_cells.append(
            {
                "x": 330.0,
                "width": 300.0,
                "text": f"AST {_fmt_bytes_pair(b_ast_b, a_ast_b)}",
                "title": f"AST memory{_MIDDOT}{_fmt_tooltip_pair(b_ast_b, a_ast_b, 'bytes', pct=as_pct, state=as_st)}",
                "role": "subtitle-metric",
            }
        )
    elif not has_vs and a_ast_b is not None:
        sub_cells.append(
            {
                "x": 330.0,
                "width": 300.0,
                "text": f"AST {_fmt_bytes_bin(a_ast_b)}",
                "title": f"AST memory{_MIDDOT}{_fmt_tooltip_val(a_ast_b, 'bytes')}",
                "role": "subtitle-metric",
            }
        )

    a_obj_b = a_obj.get("obj_bytes") if _is_valid_num(a_obj.get("obj_bytes")) else None
    b_obj_b = b_obj.get("obj_bytes") if (has_vs and _is_valid_num(b_obj.get("obj_bytes"))) else None
    if has_vs and (b_obj_b is not None or a_obj_b is not None):
        ob_st, ob_pct = classify_delta(b_obj_b, a_obj_b, "obj_bytes")
        sub_cells.append(
            {
                "x": 640.0,
                "width": 320.0,
                "text": f".o {_fmt_bytes_pair(b_obj_b, a_obj_b)}",
                "title": f"Object (.o){_MIDDOT}{_fmt_tooltip_pair(b_obj_b, a_obj_b, 'bytes', pct=ob_pct, state=ob_st)}",
                "role": "subtitle-metric",
            }
        )
    elif not has_vs and a_obj_b is not None:
        sub_cells.append(
            {
                "x": 640.0,
                "width": 320.0,
                "text": f".o {_fmt_bytes_bin(a_obj_b)}",
                "title": f"Object (.o){_MIDDOT}{_fmt_tooltip_val(a_obj_b, 'bytes')}",
                "role": "subtitle-metric",
            }
        )

    _render_card_header(
        parts,
        c=c,
        title_text="BSSan Compiler Trace",
        context=ctx_spec,
        subtitle_cells=sub_cells,
        hero=hero_spec,
    )

    # -------------------------------------------------------------------------
    # Panel A: Compiler phases — precompute diagnostics BEFORE height calculation
    # -------------------------------------------------------------------------
    y = 68.0
    phase_rows: list[tuple[str, str, dict[str, Any], float, float]] = []
    if has_vs and b_phase is not None:
        phase_rows.append(("Before", "before", b_phase, y + 33.0, y + 46.0))
        phase_rows.append(("After", "after", a_phase, y + 61.0, y + 74.0))
    else:
        phase_rows.append(("Total", "total", a_phase, y + 33.0, y + 46.0))

    smell_labels = {
        "dual-path-instantiation": "Dual-path instantiation",
        "std-tuple-recursive-blowup": "std::_Nth_type / tuple recursion",
        "backend-dominated-codegen": "Backend-dominated codegen",
        "max-cfg-cliff": "MaxCFG cliff (>500)",
        "lambda-pack-explosion": "Lambda pack >50\u00d7",
    }
    a_smells = {
        str(s.get("id") or ""): s
        for s in (after.get("smells") or [])
        if isinstance(s, dict) and s.get("id")
    }
    b_smells = (
        {
            str(s.get("id") or ""): s
            for s in (before.get("smells") or [])
            if isinstance(s, dict) and s.get("id")
        }
        if before
        else {}
    )

    diag_items: list[dict[str, str]] = []
    if has_vs and b_phase is not None:
        if b_phase["state"] == "missing":
            diag_items.append(
                {
                    "text": "Before compiler total unavailable",
                    "state": "missing",
                    "color": c["muted"],
                    "title": f"Before: {b_phase['reason']}",
                }
            )
        elif b_phase["state"] == "unsplit":
            diag_items.append(
                {
                    "text": "Before phase split unavailable",
                    "state": "unsplit",
                    "color": c["muted"],
                    "title": f"Before: {b_phase['reason']}",
                }
            )
        if a_phase["state"] == "missing":
            diag_items.append(
                {
                    "text": "After compiler total unavailable",
                    "state": "missing",
                    "color": c["muted"],
                    "title": f"After: {a_phase['reason']}",
                }
            )
        elif a_phase["state"] == "unsplit":
            diag_items.append(
                {
                    "text": "After phase split unavailable",
                    "state": "unsplit",
                    "color": c["muted"],
                    "title": f"After: {a_phase['reason']}",
                }
            )
    else:
        if a_phase["state"] == "missing":
            diag_items.append(
                {
                    "text": "Compiler total unavailable",
                    "state": "missing",
                    "color": c["muted"],
                    "title": a_phase["reason"],
                }
            )
        elif a_phase["state"] == "unsplit":
            diag_items.append(
                {
                    "text": "Phase split unavailable",
                    "state": "unsplit",
                    "color": c["muted"],
                    "title": a_phase["reason"],
                }
            )

    for sid, smell in a_smells.items():
        diag_items.append(
            {
                "text": smell_labels.get(sid, sid),
                "state": "warn",
                "color": c["warn"],
                "title": _smell_evidence_title(smell, "After" if has_vs else "Active"),
            }
        )
    if has_vs:
        for sid, smell in b_smells.items():
            if sid not in a_smells:
                diag_items.append(
                    {
                        "text": f"Resolved{_MIDDOT}{smell_labels.get(sid, sid)}",
                        "state": "resolved",
                        "color": c["muted"],
                        "title": _smell_evidence_title(smell, "Resolved (present in Before, gone in After)"),
                    }
                )

    # Pack titled diagnostic groups within x=34..946 (912px at 11px mono = 7.04px/char), 18px line pitch
    diag_lines: list[list[dict[str, Any]]] = []
    if diag_items:
        char_w = 0.64 * 11.0  # 7.04px
        sep_w = len(_MIDDOT) * char_w
        max_line_w = 912.0
        cur_line: list[dict[str, Any]] = []
        cur_w = 0.0
        for item in diag_items:
            fitted_t = _fit_mono(item["text"], max_line_w, 11.0)
            iw = len(fitted_t) * char_w
            add_w = iw if not cur_line else (sep_w + iw)
            if cur_line and cur_w + add_w > max_line_w + _EPS:
                diag_lines.append(cur_line)
                cur_line = [dict(item, fitted=fitted_t, width=iw)]
                cur_w = iw
            else:
                cur_line.append(dict(item, fitted=fitted_t, width=iw))
                cur_w += add_w
        if cur_line:
            diag_lines.append(cur_line)

    panel_a_h = (86.0 if has_vs else 58.0) + 18.0 * len(diag_lines)

    # Active phase legend: ONLY observed segments + cyan `Total` if any positive unsplit bar
    phase_palette = {
        "Frontend": c["blue"],
        "Backend": c["purple"],
        "Other": c["slate"],
    }
    phase_scale = (668.0 / max(positive_execs)) if positive_execs else 0.0
    drawn_phases: set[str] = set()
    any_positive_unsplit = False
    for _, _, pinfo, _, _ in phase_rows:
        if pinfo["state"] == "ok" and pinfo["segments"] and phase_scale > 0.0:
            for nm, val in pinfo["segments"]:
                if val > _EPS:
                    drawn_phases.add(nm)
        elif pinfo["state"] == "unsplit" and pinfo["exec_ms"] is not None and pinfo["exec_ms"] > 0.0 and phase_scale > 0.0:
            any_positive_unsplit = True

    phase_legend_items = [
        (nm, phase_palette[nm]) for nm in ("Frontend", "Backend", "Other") if nm in drawn_phases
    ]
    if any_positive_unsplit:
        phase_legend_items.append(("Total", c["cyan"]))
    phase_leg = _layout_legend(phase_legend_items, inline_max_w=760.0, full_max_w=912.0, mono=False)

    parts.append('  <g data-role="panel" data-metric="phases">')
    parts.append(
        f'    <rect x="20.000" y="{y:.3f}" width="940.000" height="{panel_a_h:.3f}" '
        f'rx="8.000" fill="{c["panel"]}" stroke="{c["border"]}" stroke-width="1"/>'
    )
    parts.append(
        f'    <text data-role="panel-title" x="34.000" y="{y + 23.0:.3f}" fill="{c["fg"]}" '
        f'font-family="{_SANS}" font-size="14" font-weight="600">Compiler phases</text>'
    )
    if phase_legend_items:
        parts.append(
            _render_legend(
                phase_leg,
                x_right=946.0,
                inline_y=y + 23.0,
                dedicated_y=y + 41.0,
                c=c,
            )
        )

    for row_idx, (row_lbl, series_key, pinfo, bar_y, base_y) in enumerate(phase_rows):
        e_v = pinfo["exec_ms"]
        f_v = pinfo["fe_ms"]
        b_v = pinfo["be_ms"]
        segs = pinfo["segments"]
        p_state = pinfo["state"]

        tt_bits = [f"{row_lbl} compiler phases"]
        if e_v is not None:
            tt_bits.append(f"ExecuteCompiler {_fmt_tooltip_val(pinfo['exec_raw'], 'ms')}")
        if f_v is not None:
            tt_bits.append(f"Frontend {_fmt_tooltip_val(pinfo['fe_raw'], 'ms')}")
        if b_v is not None:
            tt_bits.append(f"Backend {_fmt_tooltip_val(pinfo['be_raw'], 'ms')}")
        if p_state == "zero":
            tt_bits.append("Zero measured compiler duration")
        elif p_state in ("unsplit", "missing") and pinfo["reason"]:
            tt_bits.append(f"Phase split unavailable: {pinfo['reason']}")

        parts.append(
            f'    <g data-role="phase" data-series="{_esc(series_key)}" data-state="{_esc(p_state)}">'
        )
        parts.append(f"      <title>{_esc(_MIDDOT.join(tt_bits))}</title>")
        parts.append(
            f'      <text x="34.000" y="{base_y:.3f}" fill="{c["fg"]}" '
            f'font-family="{_MONO}" font-size="12" font-weight="500">{_esc(row_lbl)}</text>'
        )
        parts.append(
            f'      <rect x="108.000" y="{bar_y:.3f}" width="668.000" height="18.000" '
            f'rx="3.000" fill="{c["track"]}"/>'
        )
        if p_state == "ok" and segs is not None and e_v is not None and e_v > 0.0 and phase_scale > 0.0:
            tot_w = e_v * phase_scale
            fe_w = (f_v or 0.0) * phase_scale
            be_w = (b_v or 0.0) * phase_scale
            seg_tuples = []
            for seg_nm, seg_ms in segs:
                if seg_ms <= _EPS:
                    continue
                if seg_nm == "Frontend":
                    seg_val_s = _fmt_tooltip_val(pinfo["fe_raw"], "ms")
                elif seg_nm == "Backend":
                    seg_val_s = _fmt_tooltip_val(pinfo["be_raw"], "ms")
                elif seg_nm == "Other" and pinfo.get("other_dec") is not None:
                    seg_val_s = f"{_fmt_dec_fixed(pinfo['other_dec'], 2, thousands=True)} ms"
                else:
                    seg_val_s = _fmt_tooltip_val(seg_ms, "ms")
                seg_tuples.append(
                    (
                        seg_nm,
                        seg_ms * phase_scale,
                        phase_palette[seg_nm],
                        f"{row_lbl} {seg_nm}: {seg_val_s} ({(seg_ms / e_v) * 100.0:.1f}% of ExecuteCompiler)",
                    )
                )
            has_div = f_v is not None and f_v > 0.0 and b_v is not None and b_v > 0.0
            div_x = (108.0 + f_v * phase_scale) if has_div else None
            _render_compound_bar(
                parts,
                defs,
                clip_id=f"trace-phase-{series_key}-{row_idx}",
                x=108.0,
                y=bar_y,
                total_w=tot_w,
                height=18.0,
                rx=3.0,
                segments=seg_tuples,
                divider_x=div_x,
                divider_color=c["bg"],
            )
            if has_div and div_x is not None and fe_w >= 32.0 and be_w >= 32.0:
                parts.append(
                    f'      <text x="{div_x - 6.0:.3f}" y="{bar_y + 13.0:.3f}" '
                    f'text-anchor="end" fill="{c["bar_ink"]}" font-family="{_MONO}" '
                    f'font-size="11" font-weight="700">FE</text>'
                )
                parts.append(
                    f'      <text x="{div_x + 6.0:.3f}" y="{bar_y + 13.0:.3f}" '
                    f'text-anchor="start" fill="{c["bar_ink"]}" font-family="{_MONO}" '
                    f'font-size="11" font-weight="700">BE</text>'
                )
            fe_pct = ((f_v or 0.0) / e_v) * 100.0
            val_txt = f"{_fmt_ms_compact(e_v)}{_MIDDOT}{fe_pct:.0f}% FE"
            parts.append(
                f'      <text x="946.000" y="{base_y:.3f}" text-anchor="end" fill="{c["fg"]}" '
                f'font-family="{_MONO}" font-size="12" font-weight="500">{_esc(val_txt)}</text>'
            )
        elif p_state == "unsplit" and e_v is not None and e_v > 0.0 and phase_scale > 0.0:
            tot_w = e_v * phase_scale
            parts.append(
                f'      <rect x="108.000" y="{bar_y:.3f}" width="{tot_w:.6f}" height="18.000" '
                f'rx="{min(3.0, tot_w / 2.0, 9.0):.6f}" fill="{c["cyan"]}"/>'
            )
            parts.append(
                f'      <text x="946.000" y="{base_y:.3f}" text-anchor="end" fill="{c["fg"]}" '
                f'font-family="{_MONO}" font-size="12" font-weight="500">{_esc(_fmt_ms_compact(e_v))}</text>'
            )
        elif p_state == "zero" or (e_v is not None and e_v == 0.0):
            parts.append(
                f'      <text x="946.000" y="{base_y:.3f}" text-anchor="end" fill="{c["fg"]}" '
                f'font-family="{_MONO}" font-size="12" font-weight="500">0 ms</text>'
            )
        else:
            parts.append(
                f'      <text x="946.000" y="{base_y:.3f}" text-anchor="end" fill="{c["muted"]}" '
                f'font-family="{_MONO}" font-size="12">{_EMDASH}</text>'
            )
        parts.append("    </g>")

    if diag_lines:
        first_diag_y = y + (92.0 if has_vs else 64.0)
        char_w = 0.64 * 11.0
        sep_w = len(_MIDDOT) * char_w
        for line_i, dline in enumerate(diag_lines):
            dy = first_diag_y + 18.0 * line_i
            dx = 34.0
            for ent_i, ent in enumerate(dline):
                if ent_i > 0:
                    parts.append(
                        f'    <text x="{dx:.3f}" y="{dy:.3f}" fill="{c["muted"]}" '
                        f'font-family="{_MONO}" font-size="11">{_esc(_MIDDOT)}</text>'
                    )
                    dx += sep_w
                parts.append(
                    f'    <g data-role="diagnostic" data-state="{_esc(ent["state"])}">'
                )
                parts.append(f"      <title>{_esc(ent['title'])}</title>")
                parts.append(
                    f'      <text x="{dx:.3f}" y="{dy:.3f}" fill="{ent["color"]}" '
                    f'font-family="{_MONO}" font-size="11">{_esc(ent["fitted"])}</text>'
                )
                parts.append("    </g>")
                dx += float(ent["width"])
    parts.append("  </g>")

    # -------------------------------------------------------------------------
    # Panel B: Compiler hotspots (single full-width table)
    # -------------------------------------------------------------------------
    y_b = y + panel_a_h + 12.0

    # Category 1: Frontend — enforce single measurement type across both endpoints (§3.1)
    def _fe_key(r: dict[str, Any]) -> tuple[Any, str, str, bool]:
        kind = str(r.get("kind") or "")
        full = str(r.get("full_family") or r.get("full_name") or r.get("family") or r.get("name") or "")
        has_full = bool(r.get("full_family") or r.get("full_name"))
        is_trunc = (not has_full) and (full.endswith("...") or full.endswith(_ELLIPSIS))
        return ((kind, full), full, kind, is_trunc)

    a_fe_excl_map, a_fe_excl_amb = _build_trace_category_map(
        list(a_tr.get("top_families_by_self_time") or []), key_fn=_fe_key, val_field="self_ms"
    )
    b_fe_excl_map, b_fe_excl_amb = (
        _build_trace_category_map(
            list(b_tr.get("top_families_by_self_time") or []), key_fn=_fe_key, val_field="self_ms"
        )
        if has_vs
        else ({}, set())
    )
    a_fe_incl_map, a_fe_incl_amb = _build_trace_category_map(
        list(a_tr.get("top_templates_by_time") or []), key_fn=_fe_key, val_field="total_ms"
    )
    b_fe_incl_map, b_fe_incl_amb = (
        _build_trace_category_map(
            list(b_tr.get("top_templates_by_time") or []), key_fn=_fe_key, val_field="total_ms"
        )
        if has_vs
        else ({}, set())
    )

    fe_heading = "Frontend \u00b7 exclusive self time"
    fe_incompat_before_note = ""
    fe_incompat_after_note = ""

    if not has_vs:
        if a_fe_excl_map:
            a_fe_map, a_fe_amb = a_fe_excl_map, a_fe_excl_amb
            b_fe_map, b_fe_amb = {}, set()
            fe_heading = "Frontend \u00b7 exclusive self time"
        else:
            a_fe_map, a_fe_amb = a_fe_incl_map, a_fe_incl_amb
            b_fe_map, b_fe_amb = {}, set()
            fe_heading = "Frontend \u00b7 inclusive template time"
    else:
        has_a_excl = bool(a_fe_excl_map)
        has_b_excl = bool(b_fe_excl_map)
        has_a_incl = bool(a_fe_incl_map)
        has_b_incl = bool(b_fe_incl_map)

        if has_a_excl and has_b_excl:
            a_fe_map, a_fe_amb = a_fe_excl_map, a_fe_excl_amb
            b_fe_map, b_fe_amb = b_fe_excl_map, b_fe_excl_amb
            fe_heading = "Frontend \u00b7 exclusive self time"
        elif not has_a_excl and not has_b_excl:
            a_fe_map, a_fe_amb = a_fe_incl_map, a_fe_incl_amb
            b_fe_map, b_fe_amb = b_fe_incl_map, b_fe_incl_amb
            fe_heading = "Frontend \u00b7 inclusive template time"
        elif has_a_excl and not has_b_excl:
            if has_b_incl and has_a_incl:
                a_fe_map, a_fe_amb = a_fe_incl_map, a_fe_incl_amb
                b_fe_map, b_fe_amb = b_fe_incl_map, b_fe_incl_amb
                fe_heading = "Frontend \u00b7 inclusive template time"
            else:
                a_fe_map, a_fe_amb = a_fe_excl_map, a_fe_excl_amb
                b_fe_map, b_fe_amb = {}, set()
                fe_heading = "Frontend \u00b7 exclusive self time"
                if has_b_incl:
                    fe_incompat_before_note = (
                        "Before provides only inclusive template time (cannot pair with exclusive self time)"
                    )
        else:  # has_b_excl and not has_a_excl
            if has_a_incl and has_b_incl:
                a_fe_map, a_fe_amb = a_fe_incl_map, a_fe_incl_amb
                b_fe_map, b_fe_amb = b_fe_incl_map, b_fe_incl_amb
                fe_heading = "Frontend \u00b7 inclusive template time"
            else:
                a_fe_map, a_fe_amb = {}, set()
                b_fe_map, b_fe_amb = b_fe_excl_map, b_fe_excl_amb
                fe_heading = "Frontend \u00b7 exclusive self time"
                if has_a_incl:
                    fe_incompat_after_note = (
                        "After provides only inclusive template time (cannot pair with exclusive self time)"
                    )

    # Category 2: Optimizer functions
    a_opt_raw = list(a_tr.get("top_opt_function_families") or [])
    b_opt_raw = list(b_tr.get("top_opt_function_families") or [])
    if not a_opt_raw and not b_opt_raw:
        a_opt_raw = list(a_tr.get("top_opt_functions") or [])
        b_opt_raw = list(b_tr.get("top_opt_functions") or [])

    def _opt_key(r: dict[str, Any]) -> tuple[Any, str, str, bool]:
        full = str(
            r.get("full_family")
            or r.get("full_demangled")
            or r.get("family")
            or r.get("demangled")
            or r.get("symbol")
            or ""
        )
        has_full = bool(r.get("full_family") or r.get("full_demangled"))
        is_trunc = (not has_full) and (full.endswith("...") or full.endswith(_ELLIPSIS))
        return (full, full, "OptFunction", is_trunc)

    a_opt_map, a_opt_amb = _build_trace_category_map(a_opt_raw, key_fn=_opt_key, val_field="total_ms")
    b_opt_map, b_opt_amb = _build_trace_category_map(b_opt_raw, key_fn=_opt_key, val_field="total_ms")

    # Category 3: LLVM passes
    a_pass_raw = list(a_tr.get("top_run_passes") or [])
    b_pass_raw = list(b_tr.get("top_run_passes") or [])

    def _pass_key(r: dict[str, Any]) -> tuple[Any, str, str, bool]:
        full = str(r.get("full_name") or r.get("name") or "")
        has_full = bool(r.get("full_name"))
        is_trunc = (not has_full) and (full.endswith("...") or full.endswith(_ELLIPSIS))
        return (full, full, "RunPass", is_trunc)

    a_pass_map, a_pass_amb = _build_trace_category_map(a_pass_raw, key_fn=_pass_key, val_field="total_ms")
    b_pass_map, b_pass_amb = _build_trace_category_map(b_pass_raw, key_fn=_pass_key, val_field="total_ms")

    def _collect_candidates(
        cat_id: str,
        cat_idx: int,
        a_map: dict[Any, dict[str, Any]],
        b_map: dict[Any, dict[str, Any]],
        ambiguous: set[Any],
    ) -> list[dict[str, Any]]:
        keys = set(a_map.keys()) | (set(b_map.keys()) if has_vs else set())
        out_rows: list[dict[str, Any]] = []
        for k in keys:
            if k in ambiguous:
                continue
            ae = a_map.get(k)
            be = b_map.get(k) if has_vs else None
            a_ms = ae["ms"] if ae is not None else None
            b_ms = be["ms"] if be is not None else None

            # §3.1 exact hotspot eligibility rule
            if positive_execs:
                qualifies = any(
                    ms is not None
                    and total is not None
                    and total > 0.0
                    and ms + _EPS >= 0.01 * total
                    for ms, total in ((b_ms, b_exec), (a_ms, a_exec))
                )
            else:
                qualifies = any(
                    ms is not None and ms + _EPS >= 50.0
                    for ms in (b_ms, a_ms)
                )
            if not qualifies:
                continue

            full_nm = (ae or be)["full_name"]  # type: ignore[index]
            kind = (ae or be)["kind"]  # type: ignore[index]
            out_rows.append(
                {
                    "category": cat_id,
                    "cat_idx": cat_idx,
                    "key": k,
                    "full_name": full_nm,
                    "kind": kind,
                    "before_ms": b_ms,
                    "before_raw": be["raw_ms"] if be is not None else None,
                    "after_ms": a_ms,
                    "after_raw": ae["raw_ms"] if ae is not None else None,
                    "before_count": be["count"] if be is not None else None,
                    "after_count": ae["count"] if ae is not None else None,
                    "max_ms": max(b_ms or 0.0, a_ms or 0.0),
                }
            )
        out_rows.sort(key=lambda r: (-r["max_ms"], r["full_name"], str(r["kind"])))
        return out_rows

    fe_cands = _collect_candidates("frontend", 0, a_fe_map, b_fe_map, a_fe_amb | b_fe_amb)
    opt_cands = _collect_candidates("optimizer", 1, a_opt_map, b_opt_map, a_opt_amb | b_opt_amb)
    pass_cands = _collect_candidates("pass", 2, a_pass_map, b_pass_map, a_pass_amb | b_pass_amb)

    # Initial quotas: 4 frontend, 2 optimizer, 2 pass; backfill up to 8 total
    chosen_by_cat: dict[str, list[dict[str, Any]]] = {
        "frontend": fe_cands[:4],
        "optimizer": opt_cands[:2],
        "pass": pass_cands[:2],
    }
    used = sum(len(v) for v in chosen_by_cat.values())
    if used < 8:
        leftovers = [*fe_cands[4:], *opt_cands[2:], *pass_cands[2:]]
        leftovers.sort(key=lambda r: (-r["max_ms"], r["cat_idx"], r["full_name"]))
        for item in leftovers[: 8 - used]:
            chosen_by_cat[item["category"]].append(item)

    cat_meta = [
        ("frontend", fe_heading),
        ("optimizer", "Optimizer functions \u00b7 recorded time"),
        ("pass", "LLVM passes \u00b7 recorded time"),
    ]
    active_cats = [
        (cid, ctitle, sorted(chosen_by_cat[cid], key=lambda r: (-r["max_ms"], r["full_name"])))
        for cid, ctitle in cat_meta
        if chosen_by_cat[cid]
    ]

    flat_rows = [row for _, _, crows in active_cats for row in crows]
    disp_labels = _disambiguate_trace_labels(flat_rows, max_chars=52)

    if active_cats:
        panel_b_h = (
            34.0
            + 24.0 * len(active_cats)
            + 26.0 * len(flat_rows)
            + 8.0 * max(0, len(active_cats) - 1)
            + 10.0
        )
    else:
        panel_b_h = 70.0

    # Active-only hotspot legend: restricted to positive bars present among selected rows
    hs_legend_items: list[tuple[str, str]] = []
    if has_vs and flat_rows:
        if any(r["before_ms"] is not None and r["before_ms"] > 0.0 for r in flat_rows):
            hs_legend_items.append(("Before", c["slate"]))
        if any(r["after_ms"] is not None and r["after_ms"] > 0.0 for r in flat_rows):
            hs_legend_items.append(("After", c["blue"]))
    hs_leg = _layout_legend(hs_legend_items, inline_max_w=750.0, full_max_w=912.0, mono=False)

    parts.append('  <g data-role="panel" data-metric="hotspots">')
    parts.append(
        f'    <rect x="20.000" y="{y_b:.3f}" width="940.000" height="{panel_b_h:.3f}" '
        f'rx="8.000" fill="{c["panel"]}" stroke="{c["border"]}" stroke-width="1"/>'
    )
    parts.append(
        f'    <text data-role="panel-title" x="34.000" y="{y_b + 23.0:.3f}" fill="{c["fg"]}" '
        f'font-family="{_SANS}" font-size="14" font-weight="600">Compiler hotspots</text>'
    )
    if hs_legend_items:
        parts.append(
            _render_legend(
                hs_leg,
                x_right=946.0,
                inline_y=y_b + 23.0,
                dedicated_y=y_b + 41.0,
                c=c,
            )
        )

    if active_cats:
        hs_track_w = 252.0 if has_vs else 396.0
        hs_max_end_x = 452.0 + hs_track_w  # 704.0 comparison, 848.0 single
        cursor = y_b + 34.0
        flat_idx = 0
        for cat_pos, (cid, ctitle, crows) in enumerate(active_cats):
            if cat_pos > 0:
                parts.append(
                    f'    <line x1="34.000" y1="{cursor + 4.0:.3f}" x2="946.000" y2="{cursor + 4.0:.3f}" '
                    f'stroke="{c["line"]}" stroke-width="1" stroke-opacity="0.8"/>'
                )
                cursor += 8.0

            cat_max = max(r["max_ms"] for r in crows)
            parts.append(
                f'    <text data-role="section-heading" x="34.000" y="{cursor + 16.0:.3f}" fill="{c["muted"]}" '
                f'font-family="{_SANS}" font-size="12" font-weight="600">{_esc(ctitle)}</text>'
            )
            parts.append(
                f'    <text x="{hs_max_end_x:.3f}" y="{cursor + 16.0:.3f}" text-anchor="end" '
                f'fill="{c["muted"]}" font-family="{_MONO}" font-size="11">'
                f'{_esc(f"max {_fmt_trace_hotspot_ms_single(cat_max, max_chars=14)}")}</text>'
            )
            cursor += 24.0

            # Emit alternating zebra backgrounds BEFORE datum groups within each category
            for row_i in range(len(crows)):
                if row_i % 2 == 1:
                    zy = cursor + 26.0 * row_i
                    parts.append(
                        f'    <rect x="28.000" y="{zy:.3f}" width="924.000" height="26.000" '
                        f'rx="3.000" fill="{c["panel_alt"]}"/>'
                    )

            for r in crows:
                lbl = disp_labels[flat_idx]
                row_clip_idx = flat_idx
                flat_idx += 1
                b_ms = r["before_ms"]
                a_ms = r["after_ms"]

                one_sided_before = has_vs and b_ms is not None and a_ms is None
                one_sided_after = has_vs and b_ms is None and a_ms is not None

                if has_vs:
                    if one_sided_before:
                        d_txt, h_state = ("Before only", "missing")
                        val_txt = _fmt_trace_hotspot_ms_single(b_ms, max_chars=17)
                    elif one_sided_after:
                        d_txt, h_state = ("After only", "missing")
                        val_txt = _fmt_trace_hotspot_ms_single(a_ms, max_chars=17)
                    else:
                        d_txt, h_state = _format_trace_hotspot_delta(b_ms, a_ms, gate_total_ms)
                        val_txt = _fmt_trace_hotspot_ms_pair(b_ms, a_ms, max_chars=17)
                else:
                    d_txt, h_state = ("", "single")
                    val_txt = _fmt_trace_hotspot_ms_single(a_ms, max_chars=11)

                tt_bits = [r["full_name"], f"Category: {cid}"]
                if r["kind"]:
                    tt_bits.append(f"Kind: {r['kind']}")
                if has_vs:
                    if b_ms is not None:
                        bc_s = f" ({r['before_count']}x)" if r["before_count"] is not None else ""
                        tt_bits.append(f"Before {_fmt_tooltip_val(r['before_raw'], 'ms')}{bc_s}")
                    else:
                        tt_bits.append(
                            fe_incompat_before_note
                            if (cid == "frontend" and fe_incompat_before_note)
                            else "Before unavailable in reported top events"
                        )
                    if a_ms is not None:
                        ac_s = f" ({r['after_count']}x)" if r["after_count"] is not None else ""
                        tt_bits.append(f"After {_fmt_tooltip_val(r['after_raw'], 'ms')}{ac_s}")
                    else:
                        tt_bits.append(
                            fe_incompat_after_note
                            if (cid == "frontend" and fe_incompat_after_note)
                            else "After unavailable in reported top events"
                        )
                    if b_ms is not None and a_ms is not None:
                        _, exact_pct = classify_delta(b_ms, a_ms, "hotspot_ms", total_ms=gate_total_ms)
                        tt_bits.append(
                            f"\u0394 {_fmt_tooltip_delta(r['before_raw'], r['after_raw'], 'ms')}"
                            + (f"{_MIDDOT}{_fmt_pct_signed(exact_pct)}" if exact_pct is not None else "")
                        )
                else:
                    if a_ms is not None:
                        ac_s = f" ({r['after_count']}x)" if r["after_count"] is not None else ""
                        tt_bits.append(f"Recorded {_fmt_tooltip_val(r['after_raw'], 'ms')}{ac_s}")

                parts.append(
                    f'    <g data-role="hotspot" data-category="{_esc(cid)}" data-state="{_esc(h_state)}">'
                )
                parts.append(f"      <title>{_esc(_MIDDOT.join(tt_bits))}</title>")
                parts.append(
                    f'      <text x="34.000" y="{cursor + 17.0:.3f}" fill="{c["fg"]}" '
                    f'font-family="{_MONO}" font-size="12" font-weight="500">{_esc(lbl)}</text>'
                )
                parts.append(
                    f'      <rect x="452.000" y="{cursor + 6.0:.3f}" width="{hs_track_w:.3f}" height="14.000" '
                    f'rx="2.500" fill="{c["track"]}"/>'
                )
                if has_vs:
                    bw_b = (hs_track_w * b_ms / cat_max) if (b_ms is not None and b_ms > 0.0 and cat_max > 0.0) else 0.0
                    bw_a = (hs_track_w * a_ms / cat_max) if (a_ms is not None and a_ms > 0.0 and cat_max > 0.0) else 0.0
                    _render_paired_bars(
                        parts,
                        defs,
                        clip_id=f"trace-hs-{row_clip_idx}",
                        x=452.0,
                        y=cursor + 6.0,
                        track_w=hs_track_w,
                        top_w=bw_b,
                        bot_w=bw_a,
                        top_fill=c["slate"],
                        bot_fill=c["blue"],
                    )
                    parts.append(
                        f'      <text x="848.000" y="{cursor + 17.0:.3f}" text-anchor="end" fill="{c["fg"]}" '
                        f'font-family="{_MONO}" font-size="12" font-weight="500">{_esc(val_txt)}</text>'
                    )
                    d_col = _state_text_color(h_state, c)
                    parts.append(
                        f'      <text x="946.000" y="{cursor + 17.0:.3f}" text-anchor="end" fill="{d_col}" '
                        f'font-family="{_MONO}" font-size="12" font-weight="600">{_esc(d_txt)}</text>'
                    )
                else:
                    if a_ms is not None and a_ms > 0.0 and cat_max > 0.0:
                        bw_a = hs_track_w * a_ms / cat_max
                        parts.append(
                            f'      <rect x="452.000" y="{cursor + 6.0:.3f}" width="{bw_a:.6f}" height="14.000" '
                            f'rx="{min(2.5, bw_a / 2.0, 7.0):.6f}" fill="{c["blue"]}"/>'
                        )
                    parts.append(
                        f'      <text x="946.000" y="{cursor + 17.0:.3f}" text-anchor="end" fill="{c["fg"]}" '
                        f'font-family="{_MONO}" font-size="12" font-weight="500">{_esc(val_txt)}</text>'
                    )
                parts.append("    </g>")
                cursor += 26.0
    else:
        parts.append(
            f'    <text x="490.000" y="{y_b + 50.0:.3f}" text-anchor="middle" fill="{c["muted"]}" '
            f'font-family="{_SANS}" font-size="12">No compiler hotspots above reporting threshold.</text>'
        )
    parts.append("  </g>")

    total_h = y_b + panel_b_h + 16.0
    return _svg_shell(width, total_h, title, c, parts, defs=defs or None)


# =============================================================================
# 3. DIFF SVG: Compile Outcomes & Header Impact Tornado + Banned Includes
# =============================================================================


def _short_culprit_name(path_str: str) -> str:
    """Normalize path separators only (no arbitrary 26-char cutoff)."""
    return path_str.replace("\\", "/")


def _norm_diff_header(raw: Any) -> str:
    if not isinstance(raw, str):
        return ""
    s = raw.strip().replace("\\", "/")
    while s.startswith("./"):
        s = s[2:]
    return s


def _is_diff_header_ok(row: Any) -> bool:
    if not isinstance(row, dict):
        return False
    if row.get("timed_out"):
        return False
    if "ok" in row:
        if row["ok"] is not True:
            return False
    else:
        if str(row.get("error") or "").strip():
            return False
        st = str(row.get("status") or "").strip().upper()
        if st in ("FAIL", "FAILED", "ERROR", "TIMEOUT", "TIMED_OUT"):
            return False
    return True


def _index_diff_pass1(snap: dict[str, Any] | None) -> dict[str, Any]:
    """Validate and index a single Pass 1 snapshot once by normalized header path."""
    if not isinstance(snap, dict):
        return {"has_headers": False}
    p1 = snap.get("pass1")
    if not isinstance(p1, dict) or not isinstance(p1.get("headers"), list):
        return {"has_headers": False}

    hdrs: list[Any] = p1["headers"]
    valid_by_path: dict[str, dict[str, Any]] = {}
    canon_banned_by_path: dict[str, dict[str, list[str]]] = {}
    canon_culprits_by_path: dict[str, dict[str, str]] = {}
    all_paths: set[str] = set()
    duplicate_paths: set[str] = set()
    failed_paths: set[str] = set()
    timed_out_paths: set[str] = set()
    invalid_loc_paths: set[str] = set()
    invalid_banned_paths: set[str] = set()
    invalid_id_count = 0

    for item in hdrs:
        if not isinstance(item, dict):
            invalid_id_count += 1
            continue
        hp = _norm_diff_header(item.get("header"))
        if not hp:
            invalid_id_count += 1
            continue
        if hp in all_paths:
            duplicate_paths.add(hp)
            valid_by_path.pop(hp, None)
            canon_banned_by_path.pop(hp, None)
            canon_culprits_by_path.pop(hp, None)
            continue
        all_paths.add(hp)
        if item.get("timed_out"):
            timed_out_paths.add(hp)
            failed_paths.add(hp)
            continue
        if not _is_diff_header_ok(item):
            failed_paths.add(hp)
            continue
        valid_by_path[hp] = item
        if not _is_valid_nonneg_int(item.get("pp_loc")):
            invalid_loc_paths.add(hp)
        c_banned, c_culs, b_ok = canonicalize_banned_observations(
            hp,
            item.get("banned"),
            item.get("banned_culprits"),
        )
        if not b_ok:
            invalid_banned_paths.add(hp)
        else:
            canon_banned_by_path[hp] = c_banned
            canon_culprits_by_path[hp] = c_culs

    # Check declared banned_list using shared canonicalization helper
    has_banned_list = "banned_list" in p1 and p1["banned_list"] is not None
    banned_list_valid = True
    banned_set: frozenset[str] | None = None
    if has_banned_list:
        raw_bl = p1["banned_list"]
        if isinstance(raw_bl, list):
            canon_bl: set[str] = set()
            for x in raw_bl:
                cx = canonicalize_banned_key(x)
                if cx is None:
                    banned_list_valid = False
                    break
                canon_bl.add(cx)
            if banned_list_valid:
                banned_set = frozenset(canon_bl)
        else:
            banned_list_valid = False

    # Check preprocess_failures and headers_scanned consistency
    pp_fail_reported = False
    if "preprocess_failures" in p1 and p1["preprocess_failures"] is not None:
        if not _is_valid_nonneg_int(p1["preprocess_failures"]) or int(p1["preprocess_failures"]) > 0:
            pp_fail_reported = True

    scanned_contradiction = False
    if "headers_scanned" in p1 and p1["headers_scanned"] is not None:
        if not _is_valid_nonneg_int(p1["headers_scanned"]) or int(p1["headers_scanned"]) != len(hdrs):
            scanned_contradiction = True

    return {
        "has_headers": True,
        "raw_count": len(hdrs),
        "valid_by_path": valid_by_path,
        "canon_banned_by_path": canon_banned_by_path,
        "canon_culprits_by_path": canon_culprits_by_path,
        "all_paths": all_paths,
        "duplicate_paths": duplicate_paths,
        "failed_paths": failed_paths,
        "timed_out_paths": timed_out_paths,
        "invalid_loc_paths": invalid_loc_paths,
        "invalid_banned_paths": invalid_banned_paths,
        "invalid_id_count": invalid_id_count,
        "has_banned_list": has_banned_list,
        "banned_list_valid": banned_list_valid,
        "banned_set": banned_set,
        "pp_fail_reported": pp_fail_reported,
        "scanned_contradiction": scanned_contradiction,
    }


def _validate_banned_comparison(
    base_idx: dict[str, Any],
    cand_idx: dict[str, Any],
) -> tuple[bool, str, str]:
    """
    Validate whole-scan banned-include comparability before assigning improvement states.
    Returns (eligible, unavailable_reason, population_tooltip_note).
    """
    if not base_idx.get("has_headers") or not cand_idx.get("has_headers"):
        return (False, "", "")
    if base_idx["raw_count"] == 0 or cand_idx["raw_count"] == 0:
        return (False, "Empty Pass 1 header scan", "")

    if base_idx["has_banned_list"] != cand_idx["has_banned_list"]:
        return (False, "Banned list missing on one side", "")
    if base_idx["has_banned_list"]:
        if not base_idx["banned_list_valid"] or not cand_idx["banned_list_valid"]:
            return (False, "Invalid banned list declaration", "")
        if base_idx["banned_set"] != cand_idx["banned_set"]:
            return (False, "Different banned lists", "")

    for side_lbl, idx in (("baseline", base_idx), ("candidate", cand_idx)):
        if idx["pp_fail_reported"]:
            return (False, f"Preprocessing failures in {side_lbl}", "")
        if idx["scanned_contradiction"]:
            return (False, f"Contradictory scan count in {side_lbl}", "")
        if idx["invalid_id_count"] > 0:
            return (False, f"Invalid header identity in {side_lbl}", "")
        if idx["duplicate_paths"]:
            return (False, f"Duplicate header identity in {side_lbl}", "")
        if idx["timed_out_paths"]:
            return (False, f"Timed-out header scan in {side_lbl}", "")
        if idx["failed_paths"]:
            return (False, f"Failed header scan in {side_lbl}", "")
        if idx["invalid_banned_paths"]:
            return (False, f"Invalid banned map in {side_lbl}", "")

    b_paths = set(base_idx["valid_by_path"].keys())
    a_paths = set(cand_idx["valid_by_path"].keys())
    covered = b_paths & a_paths
    if len(covered) < len(b_paths):
        return (
            False,
            f"{len(covered)}/{len(b_paths)} baseline headers covered",
            "",
        )

    if len(a_paths) > len(b_paths):
        added_n = len(a_paths - b_paths)
        pop_note = (
            f"Scan population: {len(b_paths):,} baseline headers {_ARROW} "
            f"{len(a_paths):,} candidate headers (+{added_n:,} added; "
            f"all {len(b_paths):,} baseline headers covered)"
        )
    else:
        pop_note = f"Scan population: {len(b_paths):,} headers scanned on both sides"
    return (True, "", pop_note)


def _extract_banned_scorecard(
    base_idx: dict[str, Any],
    cand_idx: dict[str, Any],
) -> list[dict[str, Any]]:
    """
    Build exact per-banned-header Before -> After distinct affected-header counts
    and deduplicated culprit counters from validated Pass 1 indexes.
    """

    def _collect(idx: dict[str, Any]) -> tuple[dict[str, set[str]], dict[str, Counter[str]]]:
        b_hdrs: dict[str, set[str]] = defaultdict(set)
        b_culs: dict[str, Counter[str]] = defaultdict(Counter)
        cb_map = idx.get("canon_banned_by_path") or {}
        cc_map = idx.get("canon_culprits_by_path") or {}
        for hname, h in idx["valid_by_path"].items():
            if hname in cb_map:
                c_banned = cb_map[hname]
                c_culs = cc_map.get(hname, {})
            else:
                c_banned, c_culs, ok_b = canonicalize_banned_observations(
                    hname, h.get("banned"), h.get("banned_culprits")
                )
                if not ok_b:
                    continue
            for bn in c_banned:
                b_hdrs[bn].add(hname)
                culprit = c_culs.get(bn) or hname
                b_culs[bn][_short_culprit_name(str(culprit))] += 1
        return b_hdrs, b_culs

    b_hdrs, b_culs = _collect(base_idx)
    a_hdrs, a_culs = _collect(cand_idx)

    rows: list[dict[str, Any]] = []
    for bn in sorted(set(b_hdrs) | set(a_hdrs)):
        b_cnt = len(b_hdrs.get(bn, set()))
        a_cnt = len(a_hdrs.get(bn, set()))
        bc = b_culs.get(bn, Counter())
        ac = a_culs.get(bn, Counter())

        # Deterministic ranking: descending affected-header count, then path
        b_ranked = sorted(bc.items(), key=lambda kv: (-kv[1], kv[0]))
        a_ranked = sorted(ac.items(), key=lambda kv: (-kv[1], kv[0]))

        fixed_culs = [(cul, cnt) for cul, cnt in b_ranked if cul not in ac]
        rem_culs = [(cul, cnt) for cul, cnt in a_ranked if cul in bc]
        added_culs = [(cul, cnt) for cul, cnt in a_ranked if cul not in bc]
        current_culs = list(a_ranked)

        pct: float | None = None
        if b_cnt == 0 and a_cnt > 0:
            status = "added"
            sort_group = 0
            sort_mag = -a_cnt
        elif a_cnt > b_cnt > 0:
            status = "increased"
            pct = 100.0 * (a_cnt - b_cnt) / b_cnt
            sort_group = 0
            sort_mag = -(a_cnt - b_cnt)
        elif b_cnt > 0 and a_cnt == 0:
            status = "eliminated"
            pct = -100.0
            sort_group = 1
            sort_mag = -b_cnt
        elif a_cnt < b_cnt:
            pct = 100.0 * (a_cnt - b_cnt) / b_cnt
            if (b_cnt - a_cnt) >= 3 and abs(pct) + _EPS >= 5.0:
                status = "reduced"
                sort_group = 2
                sort_mag = -(b_cnt - a_cnt)
            else:
                status = "small_reduction"
                sort_group = 4
                sort_mag = -(b_cnt - a_cnt)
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
                "current_culprits": current_culs,
                "before_counter": bc,
                "_sort_key": (sort_group, sort_mag, bn),
            }
        )

    rows.sort(key=lambda r: r["_sort_key"])
    return rows


def _format_diff_metric_pair(bv: float | None, av: float | None, unit: str) -> str:
    if unit == "ms":
        return _fmt_ms_pair(bv, av)
    if unit == "rss_mb":
        return _fmt_rss_pair(bv, av)
    if unit == "bytes":
        return _fmt_bytes_pair(bv, av)
    return _fmt_loc_pair(int(bv) if _is_valid_num(bv) else None, int(av) if _is_valid_num(av) else None)


def _tornado_bar_path(bar_x: float, bar_y: float, bar_w: float, bar_h: float, *, negative: bool, overflow: bool) -> str:
    """
    Build a tornado bar <path> with a square edge at zero (x=512) and rounded free end r=min(2, w/2).
    For pct > 100 (overflow), square both ends so the overflow triangle attaches without holes.
    """
    x0 = bar_x
    x1 = bar_x + bar_w
    y0 = bar_y
    y1 = bar_y + bar_h
    if overflow or bar_w <= 0.0:
        return (
            f"M {x0:.3f} {y0:.3f} L {x1:.3f} {y0:.3f} "
            f"L {x1:.3f} {y1:.3f} L {x0:.3f} {y1:.3f} Z"
        )
    r = min(2.0, bar_w / 2.0, bar_h / 2.0)
    if negative:
        # Square on right (zero spine), rounded on left free end
        return (
            f"M {x1:.3f} {y0:.3f} "
            f"L {x0 + r:.3f} {y0:.3f} "
            f"A {r:.3f} {r:.3f} 0 0 0 {x0:.3f} {y0 + r:.3f} "
            f"L {x0:.3f} {y1 - r:.3f} "
            f"A {r:.3f} {r:.3f} 0 0 0 {x0 + r:.3f} {y1:.3f} "
            f"L {x1:.3f} {y1:.3f} Z"
        )
    # Positive: square on left (zero spine), rounded on right free end
    return (
        f"M {x0:.3f} {y0:.3f} "
        f"L {x1 - r:.3f} {y0:.3f} "
        f"A {r:.3f} {r:.3f} 0 0 1 {x1:.3f} {y0 + r:.3f} "
        f"L {x1:.3f} {y1 - r:.3f} "
        f"A {r:.3f} {r:.3f} 0 0 1 {x1 - r:.3f} {y1:.3f} "
        f"L {x0:.3f} {y1:.3f} Z"
    )


def _fmt_banned_count_pair(b_cnt: int, a_cnt: int, *, max_chars: int = 13) -> str:
    """Format affected-header counts with commas, removing arrow padding or compacting only above max_chars."""
    s = f"{b_cnt:,} {_ARROW} {a_cnt:,}"
    if len(s) <= max_chars:
        return s
    s_tight = f"{b_cnt:,}{_ARROW}{a_cnt:,}"
    if len(s_tight) <= max_chars:
        return s_tight

    def _compact_int(n: int) -> str:
        if n >= 1_000_000_000:
            v = n / 1_000_000_000.0
            return f"{v:.0f}B" if v >= 100.0 else f"{v:.1f}B".replace(".0B", "B")
        if n >= 1_000_000:
            v = n / 1_000_000.0
            return f"{v:.0f}M" if v >= 100.0 else f"{v:.1f}M".replace(".0M", "M")
        if n >= 1_000:
            v = n / 1_000.0
            return f"{v:.0f}k" if v >= 100.0 else f"{v:.1f}k".replace(".0k", "k")
        return str(n)

    c_pad = f"{_compact_int(b_cnt)} {_ARROW} {_compact_int(a_cnt)}"
    if len(c_pad) <= max_chars:
        return c_pad
    return f"{_compact_int(b_cnt)}{_ARROW}{_compact_int(a_cnt)}"


def _disambiguate_diff_header_labels(top_hdr_groups: list[dict[str, Any]], *, max_chars: int = 39) -> dict[str, str]:
    """
    Collectively fit and disambiguate selected tornado header group labels after ranking/grouping.
    Keys each row by its normalized full representative path, preserves exact ` (+N same)` suffix,
    resolves colliding cores via `_ensure_unique_fitted_labels()`, rechecks globally, and allocates
    deterministic `#1`, `#2` discriminators inside the core budget if necessary.
    """
    keys: list[str] = []
    sfxs: dict[str, str] = {}
    core_budgets: dict[str, int] = {}
    cores: dict[str, str] = {}
    labels: dict[str, str] = {}

    for grp in top_hdr_groups:
        k = grp["rep"]
        n_extra = len(grp["members"]) - 1
        sfx = f" (+{n_extra} same)" if n_extra > 0 else ""
        cb = max(1, max_chars - len(sfx))
        core = _fit_mono_chars(k, cb, middle=True)
        keys.append(k)
        sfxs[k] = sfx
        core_budgets[k] = cb
        cores[k] = core
        labels[k] = f"{core}{sfx}"

    if len(keys) <= 1:
        return labels

    def _label_collisions() -> list[list[str]]:
        by_lbl: dict[str, list[str]] = defaultdict(list)
        for k in keys:
            by_lbl[labels[k]].append(k)
        return [grp for grp in by_lbl.values() if len(grp) > 1]

    # Step 1: resolve colliding visible labels over colliding cores using smallest core budget in group
    for cgrp in _label_collisions():
        min_cb = min(core_budgets[k] for k in cgrp)
        resolved = _ensure_unique_fitted_labels(
            cgrp,
            {k: cores[k] for k in cgrp},
            {k: k for k in cgrp},
            min_cb,
            middle=True,
        )
        for k in cgrp:
            cores[k] = resolved[k]
            labels[k] = f"{cores[k]}{sfxs[k]}"

    # Step 2: global recheck with deterministic #1, #2 discriminators inside each row's core budget
    for _ in range(len(keys) + 4):
        cols = _label_collisions()
        if not cols:
            break
        used = set(labels.values())
        for cgrp in cols:
            counter = 1
            for k in cgrp:
                cb = core_budgets[k]
                sfx = sfxs[k]
                while True:
                    disc = f"#{counter}"
                    cand_core = _fit_mono_chars(k, cb, suffix=disc, middle=True)
                    cand_lbl = f"{cand_core}{sfx}"
                    counter += 1
                    if cand_lbl not in used:
                        cores[k] = cand_core
                        labels[k] = cand_lbl
                        used.add(cand_lbl)
                        break

    return labels


def render_diff_svg(
    diff_data: dict[str, Any],
    *,
    snapshots: list[dict[str, Any]] | None = None,
    theme: str = "dark",
) -> str:
    """Render 2-panel Change vs Baseline Tornado + Banned Includes comparison card."""
    if theme not in SVG_THEMES:
        raise ValueError(f"Unsupported SVG theme {theme!r}")
    c = SVG_THEMES[theme]

    width = 980
    parts: list[str] = []
    defs: list[str] = []

    snaps_is_seq = isinstance(snapshots, (list, tuple))
    labels: list[str] = list(diff_data.get("labels") or ["before", "after"])
    base_lbl = labels[0] if labels else "before"
    cand_lbl = labels[-1] if len(labels) >= 2 else base_lbl
    multi_snap = len(labels) > 2 or (snaps_is_seq and len(snapshots) > 2)

    title = f"BSSan Diff \u2014 {base_lbl} {_ARROW} {cand_lbl}"
    ctx_spec = {
        "kind": "pair",
        "left": base_lbl,
        "right": cand_lbl,
        "title": f"{base_lbl} {_ARROW} {cand_lbl}",
    }

    p1_data = diff_data.get("pass1") if isinstance(diff_data.get("pass1"), dict) else {}
    p1_source = (
        p1_data.get("_all_changed")
        if isinstance(p1_data.get("_all_changed"), list)
        else (p1_data.get("headers") if isinstance(p1_data.get("headers"), list) else [])
    )
    raw_total_changed = p1_data.get("total_changed_headers")
    has_explicit_total_changed = _is_valid_nonneg_int(raw_total_changed)
    total_changed_headers = (
        int(raw_total_changed)
        if has_explicit_total_changed
        else len(p1_source)
    )

    p3_data = diff_data.get("pass3") if isinstance(diff_data.get("pass3"), dict) else {}
    p3_tus: list[dict[str, Any]] = list(p3_data.get("tus") or [])
    n_tus = len(p3_tus)

    # §2.1 Three explicit snapshot branches:
    #   1. snapshots is None -> direct reduced diff observations
    #   2. supplied sequence of >=2 snapshots with valid Pass 1 header lists -> indexed exclusively
    #   3. any other supplied snapshots collection -> Pass 1 comparison unavailable (no fallback!)
    has_two_snaps = bool(snaps_is_seq and len(snapshots) >= 2)
    base_p1_idx = _index_diff_pass1(snapshots[0]) if has_two_snaps else {"has_headers": False}
    cand_p1_idx = _index_diff_pass1(snapshots[-1]) if has_two_snaps else {"has_headers": False}
    have_p1_indexes = bool(base_p1_idx.get("has_headers") and cand_p1_idx.get("has_headers"))

    # Validate LOC pairs and determine coverage completeness
    hdr_groups_map: dict[tuple[int, int], list[str]] = defaultdict(list)
    any_eligible_loc_pair = False
    comparable_loc_changes = 0
    unavailable_headers_set: set[str] = set()
    unavailable_count = 0
    coverage_incomplete = False
    supplied_unusable_reason = ""

    if snapshots is None:
        # Branch 1: Direct render_diff_svg(diff_data) without snapshots
        seen_p1_counts: Counter[str] = Counter()
        for row in p1_source:
            if isinstance(row, dict):
                hp = _norm_diff_header(row.get("header"))
                if hp:
                    seen_p1_counts[hp] += 1
        dup_p1 = {hp for hp, cnt in seen_p1_counts.items() if cnt > 1}
        unavailable_headers_set |= dup_p1
        if dup_p1:
            coverage_incomplete = True

        for row in p1_source:
            if not isinstance(row, dict):
                coverage_incomplete = True
                continue
            hp = _norm_diff_header(row.get("header"))
            if not hp or hp in dup_p1:
                continue
            vals = row.get("pp_loc")
            if (
                not isinstance(vals, list)
                or len(vals) < 2
                or not _is_valid_nonneg_int(vals[0])
                or not _is_valid_nonneg_int(vals[-1])
            ):
                unavailable_headers_set.add(hp)
                coverage_incomplete = True
                continue
            bv_i, av_i = int(vals[0]), int(vals[-1])
            any_eligible_loc_pair = True
            if bv_i != av_i:
                comparable_loc_changes += 1
            state, _ = classify_delta(bv_i, av_i, "pp_loc")
            if state in ("good", "bad") or (state == "new" and av_i >= absolute_floor("pp_loc") - _EPS):
                hdr_groups_map[(bv_i, av_i)].append(hp)

        has_comp_flag = p1_data.get("_has_comparable_loc")
        if not p1_source:
            if has_comp_flag is False:
                any_eligible_loc_pair = False
            elif has_explicit_total_changed and int(raw_total_changed) == 0 and has_comp_flag is not False:
                any_eligible_loc_pair = True
            else:
                any_eligible_loc_pair = False
                if has_explicit_total_changed and int(raw_total_changed) > 0:
                    coverage_incomplete = True
        elif has_comp_flag is False and not any_eligible_loc_pair:
            any_eligible_loc_pair = False
        unavailable_count = len(unavailable_headers_set)
    elif have_p1_indexes:
        # Branch 2: Authoritative indexed endpoint Pass 1 snapshots
        b_valid = base_p1_idx["valid_by_path"]
        a_valid = cand_p1_idx["valid_by_path"]
        unavailable_headers_set |= (
            base_p1_idx["failed_paths"]
            | cand_p1_idx["failed_paths"]
            | base_p1_idx["duplicate_paths"]
            | cand_p1_idx["duplicate_paths"]
            | base_p1_idx["invalid_loc_paths"]
            | cand_p1_idx["invalid_loc_paths"]
            | (set(b_valid.keys()) - set(a_valid.keys()))
        )
        unavail_extra = base_p1_idx["invalid_id_count"] + cand_p1_idx["invalid_id_count"]
        if (
            unavailable_headers_set
            or unavail_extra > 0
            or base_p1_idx["pp_fail_reported"]
            or cand_p1_idx["pp_fail_reported"]
            or base_p1_idx["scanned_contradiction"]
            or cand_p1_idx["scanned_contradiction"]
        ):
            coverage_incomplete = True

        # Check whether ANY valid comparable header exists across the snapshots
        shared_valid_paths = (
            (set(b_valid.keys()) - base_p1_idx["invalid_loc_paths"])
            & (set(a_valid.keys()) - cand_p1_idx["invalid_loc_paths"])
        )
        if shared_valid_paths and not p1_source:
            any_eligible_loc_pair = True

        seen_diff_paths: set[str] = set()
        for row in p1_source:
            if not isinstance(row, dict):
                continue
            hp = _norm_diff_header(row.get("header"))
            if not hp or hp in seen_diff_paths:
                continue
            seen_diff_paths.add(hp)
            if hp not in shared_valid_paths:
                continue
            bv_i = int(b_valid[hp]["pp_loc"])
            av_i = int(a_valid[hp]["pp_loc"])
            any_eligible_loc_pair = True
            if bv_i != av_i:
                comparable_loc_changes += 1
            state, _ = classify_delta(bv_i, av_i, "pp_loc")
            if state in ("good", "bad") or (state == "new" and av_i >= absolute_floor("pp_loc") - _EPS):
                hdr_groups_map[(bv_i, av_i)].append(hp)

        if not any_eligible_loc_pair and shared_valid_paths:
            # All shared valid headers may simply be unchanged (not in p1_source)
            any_eligible_loc_pair = True
        unavailable_count = len(unavailable_headers_set) + unavail_extra
    else:
        # Branch 3: Supplied snapshots collection is unusable — NEVER fall back to reduced diff data!
        coverage_incomplete = True
        comparable_loc_changes = 0
        any_eligible_loc_pair = False
        unavail_extra = 0
        if not snaps_is_seq:
            supplied_unusable_reason = "Invalid snapshots collection"
        elif len(snapshots) < 2:
            supplied_unusable_reason = "Fewer than two snapshots supplied"
            if len(snapshots) == 1:
                only_idx = _index_diff_pass1(snapshots[0])
                if only_idx.get("has_headers"):
                    unavailable_headers_set |= only_idx["all_paths"]
                    unavail_extra += only_idx["invalid_id_count"]
        else:
            if base_p1_idx.get("has_headers"):
                unavailable_headers_set |= base_p1_idx["all_paths"]
                unavail_extra += base_p1_idx["invalid_id_count"]
            if cand_p1_idx.get("has_headers"):
                unavailable_headers_set |= cand_p1_idx["all_paths"]
                unavail_extra += cand_p1_idx["invalid_id_count"]
            if not base_p1_idx.get("has_headers") and not cand_p1_idx.get("has_headers"):
                supplied_unusable_reason = "Missing or invalid Pass 1 header scan on both sides"
            elif not base_p1_idx.get("has_headers"):
                supplied_unusable_reason = "Missing or invalid Pass 1 header scan in baseline"
            else:
                supplied_unusable_reason = "Missing or invalid Pass 1 header scan in candidate"
        unavailable_count = len(unavailable_headers_set) + unavail_extra

    if coverage_incomplete:
        sub_parts = [
            f"{comparable_loc_changes:,} comparable LOC change{'s' if comparable_loc_changes != 1 else ''}",
            f"{n_tus} translation unit{'s' if n_tus != 1 else ''}",
        ]
        if unavailable_count > 0:
            sub_parts.append(
                f"{unavailable_count:,} header{'s' if unavailable_count != 1 else ''} unavailable"
            )
        else:
            sub_parts.append("incomplete scan coverage")
    else:
        sub_parts = [
            f"{total_changed_headers:,} changed header{'s' if total_changed_headers != 1 else ''}",
            f"{n_tus} translation unit{'s' if n_tus != 1 else ''}",
        ]
    if multi_snap:
        sub_parts.append("first vs last snapshot")

    _render_card_header(
        parts,
        c=c,
        title_text="BSSan Diff",
        context=ctx_spec,
        subtitle_text=_MIDDOT.join(sub_parts),
        hero=None,
    )

    # Extract measured ExecuteCompiler per TU from snapshots (if supplied) for timing gate
    tu_exec_gate_ms: dict[str, float] = {}
    if snaps_is_seq and len(snapshots) >= 2:
        for snap in (snapshots[0], snapshots[-1]):
            if not isinstance(snap, dict):
                continue
            sp3 = snap.get("pass3")
            if not isinstance(sp3, dict) or not isinstance(sp3.get("tus"), list):
                continue
            for tu_obj in sp3["tus"]:
                if not isinstance(tu_obj, dict):
                    continue
                tname = str(tu_obj.get("tu") or "")
                tr_o = tu_obj.get("trace")
                tot_o = tr_o.get("totals_ms") if isinstance(tr_o, dict) else None
                ex = tot_o.get("ExecuteCompiler") if isinstance(tot_o, dict) else None
                if tname and _is_valid_num(ex) and float(ex) > 0.0:
                    tu_exec_gate_ms[tname] = max(tu_exec_gate_ms.get(tname, 0.0), float(ex))

    # -------------------------------------------------------------------------
    # Compile outcomes selection (only 6 eligible metrics, all TUs scanned)
    # -------------------------------------------------------------------------
    outcome_specs = [
        ("fe_ms", "Frontend time", "ms"),
        ("be_ms", "Backend time", "ms"),
        ("rss_mb", "Peak RSS", "rss_mb"),
        ("ast_alloc_bytes", "AST memory", "bytes"),
        ("obj_bytes", "Object (.o)", "bytes"),
        ("sec_strtab", "Symbols (.strtab)", "bytes"),
    ]
    metric_rank = {m[0]: idx for idx, m in enumerate(outcome_specs)}

    all_tu_names = [str(t.get("tu") or f"tu{i}") for i, t in enumerate(p3_tus)]
    tu_suffix_map = _shortest_unique_suffixes(all_tu_names)

    any_paired_compile = False
    outcome_candidates: dict[str, list[dict[str, Any]]] = defaultdict(list)
    structural_warnings: list[dict[str, Any]] = []

    for tu_entry in p3_tus:
        tu_name = str(tu_entry.get("tu") or "tu")
        metrics = tu_entry.get("metrics") or {}

        gate_ms: float | None = tu_exec_gate_ms.get(tu_name)
        if gate_ms is None:
            fe_vals = (metrics.get("fe_ms") or {}).get("values") or []
            be_vals = (metrics.get("be_ms") or {}).get("values") or []
            sums: list[float] = []
            if len(fe_vals) >= 2 and len(be_vals) >= 2:
                if _is_valid_num(fe_vals[0]) and _is_valid_num(be_vals[0]):
                    sums.append(float(fe_vals[0]) + float(be_vals[0]))
                if _is_valid_num(fe_vals[-1]) and _is_valid_num(be_vals[-1]):
                    sums.append(float(fe_vals[-1]) + float(be_vals[-1]))
            if sums and max(sums) > 0.0:
                gate_ms = max(sums)

        for mkey, mlabel, munit in outcome_specs:
            md = metrics.get(mkey)
            if not isinstance(md, dict):
                continue
            vals = md.get("values") or []
            if len(vals) < 2:
                continue
            bv, av = vals[0], vals[-1]
            if not _is_valid_num(bv) or not _is_valid_num(av):
                continue
            any_paired_compile = True
            bv_f, av_f = float(bv), float(av)
            state, pct = classify_delta(bv_f, av_f, mkey, total_ms=gate_ms)
            floor = absolute_floor(mkey, gate_ms)
            if state == "bad":
                prio = 0
            elif state == "good":
                prio = 1
            elif state == "new" and av_f + _EPS >= floor:
                prio = 2
            else:
                continue

            outcome_candidates[mkey].append(
                {
                    "metric": mkey,
                    "metric_label": mlabel,
                    "unit": munit,
                    "tu": tu_name,
                    "tu_short": tu_suffix_map.get(tu_name, Path(tu_name).name),
                    "before": bv_f,
                    "before_raw": bv,
                    "after": av_f,
                    "after_raw": av,
                    "state": state,
                    "pct": pct,
                    "prio": prio,
                }
            )

        # Structural warnings: MaxCFG cliff & MaxDepth >= 256
        cfg_vals = (metrics.get("max_cfg_blocks") or {}).get("values") or []
        if len(cfg_vals) >= 2 and _is_valid_num(cfg_vals[0]) and _is_valid_num(cfg_vals[-1]):
            b_cfg = float(cfg_vals[0])
            a_cfg = float(cfg_vals[-1])
            if a_cfg > 500.0 and (b_cfg <= 500.0 or a_cfg > 2.0 * b_cfg):
                structural_warnings.append(
                    {
                        "severity": a_cfg / 500.0,
                        "tu": tu_name,
                        "short_text": (
                            f"MaxCFG cliff {int(round(b_cfg)):,} {_ARROW} {int(round(a_cfg)):,} "
                            f"in {tu_suffix_map.get(tu_name, Path(tu_name).name)}"
                        ),
                        "detail": f"MaxCFG cliff in {tu_name}: {int(round(b_cfg)):,} {_ARROW} {int(round(a_cfg)):,} blocks",
                    }
                )
        depth_vals = (metrics.get("max_instantiation_depth") or {}).get("values") or []
        if len(depth_vals) >= 1 and _is_valid_num(depth_vals[-1]):
            a_depth = float(depth_vals[-1])
            if a_depth >= 256.0:
                structural_warnings.append(
                    {
                        "severity": a_depth / 256.0,
                        "tu": tu_name,
                        "short_text": (
                            f"Instantiation depth {int(round(a_depth))} "
                            f"in {tu_suffix_map.get(tu_name, Path(tu_name).name)}"
                        ),
                        "detail": f"Max instantiation depth in {tu_name}: {int(round(a_depth))} (>= 256)",
                    }
                )

    selected_outcomes: list[dict[str, Any]] = []
    for mkey, _, _ in outcome_specs:
        cands = outcome_candidates.get(mkey) or []
        if not cands:
            continue
        cands.sort(
            key=lambda x: (
                x["prio"],
                -(abs(x["pct"]) if x["pct"] is not None else 0.0),
                -abs(x["after"] - x["before"]),
                x["tu"],
            )
        )
        rep = dict(cands[0])
        rep["others"] = cands[1:]
        selected_outcomes.append(rep)

    selected_outcomes.sort(
        key=lambda x: (
            1 if x["state"] == "new" else 0,
            -(abs(x["pct"]) if x["pct"] is not None else 0.0),
            metric_rank[x["metric"]],
        )
    )
    structural_warnings.sort(key=lambda w: (-w["severity"], w["tu"]))

    # Shared representative hoisting (§2.2)
    unique_rep_tus = list(dict.fromkeys(item["tu"] for item in selected_outcomes))
    shared_rep_tu = unique_rep_tus[0] if len(unique_rep_tus) == 1 else None
    shared_rep_short = selected_outcomes[0]["tu_short"] if shared_rep_tu is not None else ""

    # -------------------------------------------------------------------------
    # Header PP LOC grouping & ranking (top 6 groups)
    # -------------------------------------------------------------------------
    hdr_groups: list[dict[str, Any]] = []
    for (bv_i, av_i), members in hdr_groups_map.items():
        members_sorted = sorted(dict.fromkeys(members))
        rep_hdr = members_sorted[0]
        state, pct = classify_delta(bv_i, av_i, "pp_loc")
        hdr_groups.append(
            {
                "rep": rep_hdr,
                "members": members_sorted,
                "before": bv_i,
                "after": av_i,
                "abs_delta": abs(av_i - bv_i),
                "state": state,
                "pct": pct,
            }
        )

    hdr_groups.sort(
        key=lambda g: (
            -g["abs_delta"],
            -(abs(g["pct"]) if g["pct"] is not None else 0.0),
            g["rep"],
        )
    )
    top_hdr_groups = hdr_groups[:6]
    top_hdr_groups.sort(
        key=lambda g: (
            1 if g["state"] == "new" else 0,
            -(abs(g["pct"]) if g["pct"] is not None else 0.0),
            -g["abs_delta"],
            g["rep"],
        )
    )

    # -------------------------------------------------------------------------
    # Panel A — Change vs baseline (y=68)
    # -------------------------------------------------------------------------
    y = 68.0
    outcome_rows_count = max(1, len(selected_outcomes))
    header_rows_count = max(1, len(top_hdr_groups))
    warning_present = 1 if structural_warnings else 0
    panel_a_h = (
        34.0
        + (24.0 + 26.0 * outcome_rows_count)
        + 12.0
        + (24.0 + 26.0 * header_rows_count)
        + 22.0 * warning_present
        + 10.0
    )

    parts.append('  <g data-role="panel" data-metric="diff-tornado">')
    parts.append(
        f'    <rect x="20.000" y="{y:.3f}" width="940.000" height="{panel_a_h:.3f}" '
        f'rx="8.000" fill="{c["panel"]}" stroke="{c["border"]}" stroke-width="1"/>'
    )
    parts.append(
        f'    <text data-role="panel-title" x="34.000" y="{y + 23.0:.3f}" fill="{c["fg"]}" '
        f'font-family="{_SANS}" font-size="14" font-weight="600">Change vs baseline</text>'
    )
    # Axis labels and direction captions on baseline y+23
    parts.append(
        f'    <text x="352.000" y="{y + 23.0:.3f}" text-anchor="start" fill="{c["muted"]}" '
        f'font-family="{_MONO}" font-size="11">{_MINUS}100%</text>'
    )
    parts.append(
        f'    <text x="444.000" y="{y + 23.0:.3f}" text-anchor="middle" fill="{c["muted"]}" '
        f'font-family="{_SANS}" font-size="11">Improvement</text>'
    )
    parts.append(
        f'    <text x="512.000" y="{y + 23.0:.3f}" text-anchor="middle" fill="{c["muted"]}" '
        f'font-family="{_MONO}" font-size="11">0%</text>'
    )
    parts.append(
        f'    <text x="580.000" y="{y + 23.0:.3f}" text-anchor="middle" fill="{c["muted"]}" '
        f'font-family="{_SANS}" font-size="11">Regression</text>'
    )
    parts.append(
        f'    <text x="672.000" y="{y + 23.0:.3f}" text-anchor="end" fill="{c["muted"]}" '
        f'font-family="{_MONO}" font-size="11">+100%</text>'
    )

    sec1_hdr_y = y + 34.0
    sec1_rows_y = sec1_hdr_y + 24.0
    sep_y = sec1_rows_y + 26.0 * outcome_rows_count
    sec2_hdr_y = sep_y + 12.0
    sec2_rows_y = sec2_hdr_y + 24.0
    warn_y = sec2_rows_y + 26.0 * header_rows_count

    # Prepare tornado row specs to obey exact §2.2 drawing order:
    # 1. Zebra backgrounds and tracks (plus headings & section hairline)
    # 2. Restrained endpoint guides at 352 / 672 (after tracks, behind fills)
    # 3. Measured colored paths inside datum groups
    # 4. Exactly one continuous zero spine on top
    tornado_row_specs: list[dict[str, Any]] = []
    sec1_track_ys: list[float] = []
    sec2_track_ys: list[float] = []

    for idx, item in enumerate(selected_outcomes):
        ry = sec1_rows_y + 26.0 * idx
        sec1_track_ys.append(ry + 6.0)
        if shared_rep_tu is not None:
            fitted_lbl = _fit_mono_chars(item["metric_label"], 39, middle=True)
        else:
            prefix = f"{item['metric_label']}{_MIDDOT}"
            tu_budget = max(1, 39 - len(prefix))
            fitted_tu = _fit_mono_chars(item["tu_short"], tu_budget, middle=True)
            fitted_lbl = f"{prefix}{fitted_tu}"
        val_txt = _format_diff_metric_pair(item["before"], item["after"], item["unit"])
        rep_pair_tt = _fmt_tooltip_pair(
            item["before_raw"],
            item["after_raw"],
            item["unit"],
            pct=item["pct"],
            state=item["state"],
        )
        tt_bits = [f"{item['metric_label']}{_MIDDOT}{item['tu']}", rep_pair_tt]
        if item["others"]:
            other_entries = []
            for o in item["others"]:
                op_tt = _fmt_tooltip_pair(
                    o["before_raw"], o["after_raw"], o["unit"], pct=o["pct"], state=o["state"]
                )
                other_entries.append(f"{o['tu']} ({op_tt})")
            tt_bits.append(f"Other materially changed TUs: {'; '.join(other_entries)}")
        tornado_row_specs.append(
            {
                "section": 1,
                "row_y": ry,
                "zebra": (idx % 2 == 1),
                "label_txt": fitted_lbl,
                "val_txt": val_txt,
                "state": item["state"],
                "pct": item["pct"],
                "metric_attr": item["metric"],
                "tooltip": _MIDDOT.join(tt_bits),
            }
        )

    resolved_hdr_labels = _disambiguate_diff_header_labels(top_hdr_groups, max_chars=39)
    for idx, grp in enumerate(top_hdr_groups):
        ry = sec2_rows_y + 26.0 * idx
        sec2_track_ys.append(ry + 6.0)
        fitted_hdr = resolved_hdr_labels[grp["rep"]]
        val_txt = _fmt_loc_pair(grp["before"], grp["after"])
        loc_pair_tt = _fmt_tooltip_pair(
            grp["before"], grp["after"], "int", pct=grp["pct"], state=grp["state"]
        )
        tt_bits = [", ".join(grp["members"]), f"PP LOC {loc_pair_tt}"]
        tornado_row_specs.append(
            {
                "section": 2,
                "row_y": ry,
                "zebra": (idx % 2 == 1),
                "label_txt": fitted_hdr,
                "val_txt": val_txt,
                "state": grp["state"],
                "pct": grp["pct"],
                "metric_attr": "pp_loc",
                "tooltip": _MIDDOT.join(tt_bits),
            }
        )

    # Headings and separator hairline (clear of x=512)
    parts.append(
        f'    <text data-role="section-heading" x="34.000" y="{sec1_hdr_y + 16.0:.3f}" fill="{c["muted"]}" '
        f'font-family="{_SANS}" font-size="12" font-weight="600">Compile outcomes</text>'
    )
    if shared_rep_tu is not None and shared_rep_short:
        fitted_rep = _fit_mono(shared_rep_short, 488.0 - 176.0, 12.0, middle=True)
        parts.append('    <g data-role="section-context">')
        parts.append(f"      <title>Representative TU for all shown compile outcomes: {_esc(shared_rep_tu)}</title>")
        parts.append(
            f'      <text x="176.000" y="{sec1_hdr_y + 16.0:.3f}" fill="{c["muted"]}" '
            f'font-family="{_MONO}" font-size="12" font-weight="500">{_esc(fitted_rep)}</text>'
        )
        parts.append("    </g>")

    parts.append(
        f'    <line x1="34.000" y1="{sep_y + 6.0:.3f}" x2="946.000" y2="{sep_y + 6.0:.3f}" '
        f'stroke="{c["line"]}" stroke-width="1" stroke-opacity="0.8"/>'
    )
    parts.append(
        f'    <text data-role="section-heading" x="34.000" y="{sec2_hdr_y + 16.0:.3f}" fill="{c["muted"]}" '
        f'font-family="{_SANS}" font-size="12" font-weight="600">Preprocessed lines</text>'
    )

    # Layer 1: Zebra backgrounds and tracks (BEFORE datum groups)
    for spec in tornado_row_specs:
        ry = spec["row_y"]
        if spec["zebra"]:
            parts.append(
                f'    <rect x="28.000" y="{ry:.3f}" width="924.000" height="26.000" '
                f'rx="3.000" fill="{c["panel_alt"]}"/>'
            )
        parts.append(
            f'    <rect x="352.000" y="{ry + 6.0:.3f}" width="320.000" height="14.000" '
            f'rx="2.500" fill="{c["track"]}"/>'
        )

    # Layer 2: Restrained endpoint guides AFTER tracks and BEHIND fills
    for sec_tracks in (sec1_track_ys, sec2_track_ys):
        if sec_tracks:
            g_top = sec_tracks[0]
            g_bot = sec_tracks[-1] + 14.0
            parts.append(
                f'    <line x1="352.000" y1="{g_top:.3f}" x2="352.000" y2="{g_bot:.3f}" '
                f'stroke="{c["muted"]}" stroke-width="1" stroke-opacity="0.32"/>'
            )
            parts.append(
                f'    <line x1="672.000" y1="{g_top:.3f}" x2="672.000" y2="{g_bot:.3f}" '
                f'stroke="{c["muted"]}" stroke-width="1" stroke-opacity="0.32"/>'
            )

    # Empty section messages (when a section has zero rows)
    if not selected_outcomes:
        empty_msg = (
            "No material compile changes"
            if any_paired_compile
            else "No comparable compile measurements"
        )
        parts.append(
            f'    <text x="34.000" y="{sec1_rows_y + 17.0:.3f}" fill="{c["muted"]}" '
            f'font-family="{_MONO}" font-size="12">{_esc(empty_msg)}</text>'
        )
    if not top_hdr_groups:
        empty_loc_msg = (
            "No material preprocessed line changes"
            if any_eligible_loc_pair
            else "No comparable preprocessed line measurements"
        )
        parts.append(
            f'    <text x="34.000" y="{sec2_rows_y + 17.0:.3f}" fill="{c["muted"]}" '
            f'font-family="{_MONO}" font-size="12">{_esc(empty_loc_msg)}</text>'
        )

    # Layer 3: Measured colored paths inside datum groups
    sec1_measured_ys: list[float] = []
    sec2_measured_ys: list[float] = []
    for spec in tornado_row_specs:
        ry = spec["row_y"]
        st = spec["state"]
        pct = spec["pct"]
        parts.append(
            f'    <g data-role="tornado-row" data-metric="{_esc(spec["metric_attr"])}" data-state="{_esc(st)}">'
        )
        parts.append(f"      <title>{_esc(spec['tooltip'])}</title>")
        parts.append(
            f'      <text x="34.000" y="{ry + 17.0:.3f}" fill="{c["fg"]}" '
            f'font-family="{_MONO}" font-size="12" font-weight="500">{_esc(spec["label_txt"])}</text>'
        )
        if st in ("good", "bad") and pct is not None:
            bar_w = 160.0 * min(abs(pct), 100.0) / 100.0
            bar_x = (512.0 - bar_w) if pct < 0.0 else 512.0
            bar_col = c["good"] if pct < 0.0 else c["bad"]
            is_overflow = pct > 100.0 + _EPS
            if bar_w > 0.0:
                if spec["section"] == 1:
                    sec1_measured_ys.append(ry + 6.0)
                else:
                    sec2_measured_ys.append(ry + 6.0)
                d_path = _tornado_bar_path(
                    bar_x, ry + 6.0, bar_w, 14.0, negative=(pct < 0.0), overflow=is_overflow
                )
                parts.append(
                    f'      <path d="{d_path}" fill="{bar_col}" '
                    f'data-x="{bar_x:.3f}" data-width="{bar_w:.3f}"/>'
                )
            if is_overflow:
                pts = (
                    f"672.000,{ry + 6.0:.3f} "
                    f"679.000,{ry + 13.0:.3f} "
                    f"672.000,{ry + 20.0:.3f}"
                )
                parts.append(f'      <polygon points="{pts}" fill="{c["bad"]}"/>')
            d_txt = _fmt_pct_signed(pct, cap_100=True)
            d_col = bar_col
        elif st == "new":
            d_txt = "new"
            d_col = c["blue"]
        else:
            d_txt = _EMDASH
            d_col = c["muted"]

        parts.append(
            f'      <text x="856.000" y="{ry + 17.0:.3f}" text-anchor="end" fill="{c["fg"]}" '
            f'font-family="{_MONO}" font-size="12" font-weight="500">{_esc(spec["val_txt"])}</text>'
        )
        parts.append(
            f'      <text x="946.000" y="{ry + 17.0:.3f}" text-anchor="end" fill="{d_col}" '
            f'font-family="{_MONO}" font-size="12" font-weight="600">{_esc(d_txt)}</text>'
        )
        parts.append("    </g>")

    # Layer 4: Exactly ONE segmented zero-spine <path> spanning per-section measured track ranges
    spine_cmds: list[str] = []
    for sec_ys in (sec1_measured_ys, sec2_measured_ys):
        if sec_ys:
            s_top = min(sec_ys)
            s_bot = max(sec_ys) + 14.0
            spine_cmds.append(f"M 512.000 {s_top:.3f} V {s_bot:.3f}")
    if spine_cmds:
        parts.append(
            f'    <path data-role="zero-spine" d="{" ".join(spine_cmds)}" '
            f'fill="none" stroke="{c["spine"]}" stroke-width="1.5" stroke-linecap="butt"/>'
        )

    # Optional structural warning (22px allocation, baseline +16)
    if structural_warnings:
        top_w = structural_warnings[0]
        extra_w = len(structural_warnings) - 1
        sfx_w = f" (+{extra_w} more)" if extra_w > 0 else ""
        w_txt = _fit_mono(f"Warning: {top_w['short_text']}", 912.0, 11.0, suffix=sfx_w)
        w_tt = _MIDDOT.join(w["detail"] for w in structural_warnings)
        parts.append('    <g data-role="warning" data-state="warn">')
        parts.append(f"      <title>{_esc(w_tt)}</title>")
        parts.append(
            f'      <text x="34.000" y="{warn_y + 16.0:.3f}" fill="{c["warn"]}" '
            f'font-family="{_MONO}" font-size="11" font-weight="600">{_esc(w_txt)}</text>'
        )
        parts.append("    </g>")
    parts.append("  </g>")

    # -------------------------------------------------------------------------
    # Panel B — Banned Includes (12px after Panel A)
    # -------------------------------------------------------------------------
    y_b = y + panel_a_h + 12.0
    banned_ok, banned_unavail_reason, banned_pop_note = _validate_banned_comparison(
        base_p1_idx, cand_p1_idx
    )
    if not banned_ok and not banned_unavail_reason and supplied_unusable_reason:
        banned_unavail_reason = supplied_unusable_reason

    if not banned_ok:
        panel_b_h = 68.0
        msg = (
            f"Banned include comparison unavailable{_MIDDOT}{banned_unavail_reason}"
            if banned_unavail_reason
            else "Banned include comparison unavailable"
        )
        parts.append('  <g data-role="panel" data-metric="banned-includes">')
        parts.append(
            f'    <rect x="20.000" y="{y_b:.3f}" width="940.000" height="{panel_b_h:.3f}" '
            f'rx="8.000" fill="{c["panel"]}" stroke="{c["border"]}" stroke-width="1"/>'
        )
        parts.append(
            f'    <text data-role="panel-title" x="34.000" y="{y_b + 23.0:.3f}" fill="{c["fg"]}" '
            f'font-family="{_SANS}" font-size="14" font-weight="600">Banned Includes</text>'
        )
        parts.append('    <g data-role="banned-unavailable" data-state="missing">')
        parts.append(f"      <title>{_esc(msg)}</title>")
        parts.append(
            f'      <text x="34.000" y="{y_b + 48.0:.3f}" fill="{c["muted"]}" '
            f'font-family="{_MONO}" font-size="11">{_esc(_fit_mono(msg, 912.0, 11.0))}</text>'
        )
        parts.append("    </g>")
        parts.append("  </g>")
        return _svg_shell(width, y_b + panel_b_h + 16.0, title, c, parts, defs=defs or None)

    scorecard = _extract_banned_scorecard(base_p1_idx, cand_p1_idx)
    material_sc = [r for r in scorecard if r["status"] in ("added", "increased", "eliminated", "reduced")]
    unchanged_sc = [r for r in scorecard if r["status"] == "unchanged"]
    small_red_sc = [r for r in scorecard if r["status"] == "small_reduction"]

    shown_sc = material_sc[:6]
    overflow_sc = material_sc[6:]

    summary_parts: list[str] = []
    if unchanged_sc:
        summary_parts.append(f"{len(unchanged_sc)} unchanged")
    if small_red_sc:
        summary_parts.append(
            f"{len(small_red_sc)} small reduction{'s' if len(small_red_sc) != 1 else ''}"
        )
    if overflow_sc:
        summary_parts.append(
            f"{len(overflow_sc)} additional material change{'s' if len(overflow_sc) != 1 else ''}"
        )

    # Zero displayed rows (none detected OR summary-only) -> exact 68px, message at +48, zero legends/headers
    if not shown_sc:
        panel_b_h = 68.0
        parts.append('  <g data-role="panel" data-metric="banned-includes">')
        parts.append(
            f'    <rect x="20.000" y="{y_b:.3f}" width="940.000" height="{panel_b_h:.3f}" '
            f'rx="8.000" fill="{c["panel"]}" stroke="{c["border"]}" stroke-width="1"/>'
        )
        parts.append('    <g data-role="panel-heading">')
        parts.append(f"      <title>{_esc(banned_pop_note)}</title>")
        parts.append(
            f'      <text data-role="panel-title" x="34.000" y="{y_b + 23.0:.3f}" fill="{c["fg"]}" '
            f'font-family="{_SANS}" font-size="14" font-weight="600">Banned Includes</text>'
        )
        parts.append("    </g>")
        if summary_parts:
            sum_txt = _MIDDOT.join(summary_parts)
            omitted_all = [*overflow_sc, *small_red_sc, *unchanged_sc]
            sum_tt = "Omitted banned includes: " + ", ".join(
                f"{r['label']} {r['before_cnt']}{_ARROW}{r['after_cnt']}" for r in omitted_all
            )
            parts.append('    <g data-role="banned-summary" data-state="noise">')
            parts.append(f"      <title>{_esc(sum_tt)}</title>")
            parts.append(
                f'      <text x="34.000" y="{y_b + 48.0:.3f}" fill="{c["muted"]}" '
                f'font-family="{_MONO}" font-size="11">{_esc(_fit_mono(sum_txt, 912.0, 11.0))}</text>'
            )
            parts.append("    </g>")
        else:
            parts.append(
                f'    <text x="34.000" y="{y_b + 48.0:.3f}" fill="{c["muted"]}" '
                f'font-family="{_MONO}" font-size="11">No banned includes detected</text>'
            )
        parts.append("  </g>")
        return _svg_shell(width, y_b + panel_b_h + 16.0, title, c, parts, defs=defs or None)

    summary_present = 1 if summary_parts else 0
    panel_b_h = 52.0 + 26.0 * len(shown_sc) + 22.0 * summary_present + 10.0

    # Active-only Before/After legend derived from positive displayed bars
    banned_leg_items: list[tuple[str, str]] = []
    if any(int(r["before_cnt"]) > 0 for r in shown_sc):
        banned_leg_items.append(("Before", c["slate"]))
    if any(int(r["after_cnt"]) > 0 for r in shown_sc):
        banned_leg_items.append(("After", c["blue"]))
    banned_leg = _layout_legend(banned_leg_items, inline_max_w=760.0, full_max_w=912.0, mono=False)

    parts.append('  <g data-role="panel" data-metric="banned-includes">')
    parts.append(
        f'    <rect x="20.000" y="{y_b:.3f}" width="940.000" height="{panel_b_h:.3f}" '
        f'rx="8.000" fill="{c["panel"]}" stroke="{c["border"]}" stroke-width="1"/>'
    )
    parts.append('    <g data-role="panel-heading">')
    parts.append(f"      <title>{_esc(banned_pop_note)}</title>")
    parts.append(
        f'      <text data-role="panel-title" x="34.000" y="{y_b + 23.0:.3f}" fill="{c["fg"]}" '
        f'font-family="{_SANS}" font-size="14" font-weight="600">Banned Includes</text>'
    )
    parts.append("    </g>")
    if banned_leg_items:
        parts.append(
            _render_legend(
                banned_leg,
                x_right=946.0,
                inline_y=y_b + 23.0,
                dedicated_y=y_b + 41.0,
                c=c,
            )
        )

    # Column headings at +44 (11px sans 600)
    parts.append(
        f'    <text x="34.000" y="{y_b + 44.0:.3f}" fill="{c["muted"]}" '
        f'font-family="{_SANS}" font-size="11" font-weight="600">Header</text>'
    )
    parts.append(
        f'    <text x="176.000" y="{y_b + 44.0:.3f}" fill="{c["muted"]}" '
        f'font-family="{_SANS}" font-size="11" font-weight="600">Affected Headers</text>'
    )
    parts.append(
        f'    <text x="450.000" y="{y_b + 44.0:.3f}" fill="{c["muted"]}" '
        f'font-family="{_SANS}" font-size="11" font-weight="600">Change</text>'
    )
    parts.append(
        f'    <text x="558.000" y="{y_b + 44.0:.3f}" fill="{c["muted"]}" '
        f'font-family="{_SANS}" font-size="11" font-weight="600">Included Through</text>'
    )

    max_inf = max(
        (max(int(r["before_cnt"]), int(r["after_cnt"])) for r in shown_sc),
        default=0,
    )

    # Emit alternating zebra backgrounds BEFORE datum groups
    for idx in range(len(shown_sc)):
        if idx % 2 == 1:
            zy = y_b + 52.0 + 26.0 * idx
            parts.append(
                f'    <rect x="28.000" y="{zy:.3f}" width="924.000" height="26.000" '
                f'rx="3.000" fill="{c["panel_alt"]}"/>'
            )

    ry = y_b + 52.0
    path_col_budget = int(math.floor(388.0 / (0.64 * 12.0)))  # 50 mono chars
    for idx, row in enumerate(shown_sc):
        b_cnt = int(row["before_cnt"])
        a_cnt = int(row["after_cnt"])
        st = row["status"]

        if st == "eliminated":
            st_txt = "Eliminated"
            st_col = c["good"]
            st_attr = "good"
        elif st == "added":
            st_txt = "Added"
            st_col = c["bad"]
            st_attr = "bad"
        elif st == "increased":
            st_txt = f"+{a_cnt - b_cnt}"
            st_col = c["bad"]
            st_attr = "bad"
        else:
            st_txt = _fmt_pct_signed(row["pct"])
            st_col = c["good"]
            st_attr = "good"

        fixed_culs: list[tuple[str, int]] = row["fixed_culprits"]
        rem_culs: list[tuple[str, int]] = row["remaining_culprits"]
        added_culs: list[tuple[str, int]] = row["added_culprits"]
        cur_culs: list[tuple[str, int]] = row["current_culprits"]
        before_counter: Counter[str] = row["before_counter"]

        cul_prefix = ""
        cul_list: list[tuple[str, int]] = []
        if st == "eliminated":
            cul_prefix = "Removed via "
            cul_list = fixed_culs
        elif st == "added":
            cul_prefix = "Added via "
            cul_list = added_culs or cur_culs
        elif st == "increased":
            # Rank complete candidate frequency counter by (-count, path); use "Added via " ONLY if winner is genuinely new
            cul_list = cur_culs
            if cul_list and cul_list[0][0] not in before_counter:
                cul_prefix = "Added via "
        else:
            cul_list = cur_culs or fixed_culs

        cul_disp = ""
        if cul_list:
            top_cul = _short_culprit_name(cul_list[0][0])
            extra_cul = len(cul_list) - 1
            sfx_cul = f" (+{extra_cul})" if extra_cul > 0 else ""
            path_budget = max(1, path_col_budget - len(cul_prefix) - len(sfx_cul))
            fitted_path = _fit_mono_chars(top_cul, path_budget, middle=True)
            cul_disp = f"{cul_prefix}{fitted_path}{sfx_cul}"

        delta_inf = _fmt_tooltip_delta(b_cnt, a_cnt, "int")
        tt_head_parts = [
            row["label"],
            f"Affected headers: {b_cnt:,} {_ARROW} {a_cnt:,}",
            f"\u0394 {delta_inf}",
        ]
        if row["pct"] is not None:
            tt_head_parts.append(_fmt_pct_signed(row["pct"]))
        if st == "eliminated":
            tt_head_parts.append("Eliminated")
        elif st == "added":
            tt_head_parts.append("Added")
        elif st == "increased":
            tt_head_parts.append("Increased")
        elif st == "reduced":
            tt_head_parts.append("Reduced")
        tt_bits = [_MIDDOT.join(tt_head_parts)]
        if added_culs:
            tt_bits.append("Added: " + ", ".join(f"{p} ({n})" for p, n in added_culs))
        if fixed_culs:
            tt_bits.append("Removed: " + ", ".join(f"{p} ({n})" for p, n in fixed_culs))
        if rem_culs:
            tt_bits.append("Remaining: " + ", ".join(f"{p} ({n})" for p, n in rem_culs))

        cnt_disp = _fmt_banned_count_pair(b_cnt, a_cnt, max_chars=13)
        parts.append(
            f'    <g data-role="banned-row" data-state="{_esc(st_attr)}">'
        )
        parts.append(f"      <title>{_esc(_MIDDOT.join(tt_bits))}</title>")
        parts.append(
            f'      <text x="34.000" y="{ry + 17.0:.3f}" fill="{c["fg"]}" '
            f'font-family="{_MONO}" font-size="12" font-weight="500">'
            f"{_esc(_fit_mono(row['label'], 130.0, 12.0))}</text>"
        )
        parts.append(
            f'      <rect x="176.000" y="{ry + 6.0:.3f}" width="154.000" height="14.000" '
            f'rx="2.500" fill="{c["track"]}"/>'
        )
        bw_b = (154.0 * b_cnt / max_inf) if (b_cnt > 0 and max_inf > 0) else 0.0
        bw_a = (154.0 * a_cnt / max_inf) if (a_cnt > 0 and max_inf > 0) else 0.0
        _render_paired_bars(
            parts,
            defs,
            clip_id=f"diff-banned-{idx}",
            x=176.0,
            y=ry + 6.0,
            track_w=154.0,
            top_w=bw_b,
            bot_w=bw_a,
            top_fill=c["slate"],
            bot_fill=c["blue"],
        )
        parts.append(
            f'      <text x="434.000" y="{ry + 17.0:.3f}" text-anchor="end" fill="{c["fg"]}" '
            f'font-family="{_MONO}" font-size="12" font-weight="500">'
            f"{_esc(cnt_disp)}</text>"
        )
        parts.append(
            f'      <text x="450.000" y="{ry + 17.0:.3f}" fill="{st_col}" '
            f'font-family="{_MONO}" font-size="12" font-weight="600">'
            f"{_esc(_fit_mono(st_txt, 94.0, 12.0))}</text>"
        )
        if cul_disp:
            parts.append(
                f'      <text x="558.000" y="{ry + 17.0:.3f}" fill="{c["muted"]}" '
                f'font-family="{_MONO}" font-size="12">{_esc(cul_disp)}</text>'
            )
        parts.append("    </g>")
        ry += 26.0

    if summary_parts:
        sum_txt = _MIDDOT.join(summary_parts)
        omitted_all = [*overflow_sc, *small_red_sc, *unchanged_sc]
        sum_tt = "Omitted banned includes: " + ", ".join(
            f"{r['label']} {r['before_cnt']}{_ARROW}{r['after_cnt']}" for r in omitted_all
        )
        parts.append('    <g data-role="banned-summary" data-state="noise">')
        parts.append(f"      <title>{_esc(sum_tt)}</title>")
        parts.append(
            f'      <text x="34.000" y="{ry + 16.0:.3f}" fill="{c["muted"]}" '
            f'font-family="{_MONO}" font-size="11">{_esc(_fit_mono(sum_txt, 912.0, 11.0))}</text>'
        )
        parts.append("    </g>")
    parts.append("  </g>")

    total_h = y_b + panel_b_h + 16.0
    return _svg_shell(width, total_h, title, c, parts, defs=defs or None)


# =============================================================================
# 4. BUILD SVG: Collision-Free Parallel Jobs Timeline + Actionable TU Changes
# =============================================================================


_TOOLCHAIN_TOKEN_RE = re.compile(
    r"(?:^|[^a-z0-9])(clang-cl|clang\+\+|clang|g\+\+|gcc|msvc)(?:\d+)?(?=$|[^a-z0-9])",
    re.IGNORECASE,
)
_MSVC_CL_TOKEN_RE = re.compile(r"(?:^|[^a-z0-9])cl(?=$|[^a-z0-9])", re.IGNORECASE)


def _normalize_toolchain(tok: str) -> str | None:
    low = tok.strip().lower()
    if not low:
        return None
    if "clang-cl" in low:
        return "clang-cl"
    if "clang" in low:
        return "clang"
    if "gcc" in low or "g++" in low:
        return "gcc"
    if "msvc" in low or low == "cl":
        return "msvc"
    return None


def _detect_toolchain(rep: dict[str, Any] | None) -> str | None:
    """Detect toolchain only from explicit compiler metadata or bounded label tokens."""
    if not isinstance(rep, dict):
        return None
    for key in ("compiler", "toolchain", "cxx_compiler"):
        val = rep.get(key)
        if isinstance(val, str) and val.strip():
            norm = _normalize_toolchain(val)
            if norm:
                return norm
    lbl = str(rep.get("label") or "")
    m = _TOOLCHAIN_TOKEN_RE.search(lbl)
    if m:
        return _normalize_toolchain(m.group(1))
    if _MSVC_CL_TOKEN_RE.search(lbl):
        return "msvc"
    return None


def _nice_time_ticks(max_s: float) -> list[float]:
    """Generate clean candidate interior X-axis time ticks in seconds (excluding 0 and max_s)."""
    if max_s <= 0.0:
        return []
    candidates = [
        0.0001, 0.0002, 0.0005, 0.001, 0.002,
        0.005, 0.01, 0.02, 0.05,
        0.1, 0.2, 0.5, 1.0, 2.0, 5.0, 10.0, 15.0, 20.0,
        30.0, 60.0, 120.0, 180.0, 300.0, 600.0, 1200.0,
    ]
    step = candidates[-1]
    for cand in candidates:
        if max_s / cand <= 8.5:
            step = cand
            break
    ticks: list[float] = []
    cur = step
    while cur < max_s - _EPS:
        ticks.append(round(cur, 8))
        cur += step
    return ticks


def _fmt_axis_sec(
    sec: float,
    *,
    terminal: bool = False,
    use_ms: bool = False,
    decimals: int | None = None,
) -> str:
    if use_ms:
        ms = sec * 1000.0
        if abs(ms) <= _EPS:
            return "0 ms"
        if decimals is not None:
            if decimals == 0:
                if ms >= 0.5 and abs(ms - round(ms)) < 1e-6:
                    return f"{int(round(ms))} ms"
                # Fall through to fractional precision if sub-integer
                s = f"{ms:.3f}".rstrip("0").rstrip(".")
                return f"{s} ms" if s != "0" else f"{ms:.4g} ms"
            s = f"{ms:.{decimals}f}".rstrip("0").rstrip(".")
            if s == "0" and ms > 0.0:
                for p in range(decimals + 1, 7):
                    s2 = f"{ms:.{p}f}".rstrip("0").rstrip(".")
                    if s2 != "0":
                        return f"{s2} ms"
                return f"{ms:.2g} ms"
            return f"{s} ms"
        if ms >= 1.0 - 1e-6 and abs(ms - round(ms)) < 1e-6:
            return f"{int(round(ms))} ms"
        prec = 2 if ms >= 0.01 else (4 if ms >= 0.0001 else 6)
        s = f"{ms:.{prec}f}".rstrip("0").rstrip(".")
        if s == "0" and ms > 0.0:
            return f"{ms:.2g} ms"
        return f"{s} ms"

    if abs(sec) <= _EPS:
        return "0s"
    if decimals is not None:
        if decimals == 0 and abs(sec - round(sec)) < 1e-6:
            return f"{int(round(sec))}s"
        return f"{sec:.{decimals}f}s"
    if sec < 0.050:
        return _fmt_build_s(sec)
    if terminal:
        if sec >= 1.0 and abs(sec - round(sec)) < 1e-6:
            return f"{int(round(sec))}s"
        return _fmt_build_s(sec)
    if sec >= 10.0 or abs(sec - round(sec)) < 1e-6:
        return f"{int(round(sec))}s"
    return f"{sec:.1f}s"


def _select_collision_free_ticks(
    max_wall_s: float,
    chart_x: float,
    chart_w: float,
    *,
    min_gap_px: float = 12.0,
) -> list[tuple[float, float, str, str]]:
    """
    Return [(sec, x_px, label, anchor), ...] reserving origin and exact max_wall_s,
    selecting one unit from max_wall_s (ms for <1s, s for >=1s), guaranteeing unique
    labels and >= min_gap_px bbox separation at 11px mono (7.04px/char).
    """
    if max_wall_s <= 0.0:
        return []

    def _tw(lbl: str) -> float:
        return len(lbl) * 7.04

    use_ms = max_wall_s < 1.0 - _EPS
    raw_ticks = _nice_time_ticks(max_wall_s)

    # Pick minimum precision that distinguishes all candidate tick values
    chosen_dec: int | None = None
    for cand_dec in (None, 1, 2, 3, 4):
        probe_lbls = [
            _fmt_axis_sec(0.0, use_ms=use_ms, decimals=cand_dec),
            *[_fmt_axis_sec(tk, terminal=False, use_ms=use_ms, decimals=cand_dec) for tk in raw_ticks],
            _fmt_axis_sec(max_wall_s, terminal=True, use_ms=use_ms, decimals=cand_dec),
        ]
        if len(set(probe_lbls)) == len(probe_lbls):
            chosen_dec = cand_dec
            break

    origin_lbl = _fmt_axis_sec(0.0, use_ms=use_ms, decimals=chosen_dec)
    origin_w = _tw(origin_lbl)
    origin_right = chart_x + origin_w

    end_lbl = _fmt_axis_sec(max_wall_s, terminal=True, use_ms=use_ms, decimals=chosen_dec)
    end_w = _tw(end_lbl)
    end_x = chart_x + chart_w
    end_left = end_x - end_w

    accepted: list[tuple[float, float, str, str]] = [(0.0, chart_x, origin_lbl, "start")]
    used_labels: set[str] = {origin_lbl, end_lbl}
    prev_right = origin_right

    for tk in raw_ticks:
        lbl = _fmt_axis_sec(tk, terminal=False, use_ms=use_ms, decimals=chosen_dec)
        if lbl in used_labels:
            continue
        tx = chart_x + (tk / max_wall_s) * chart_w
        tw = _tw(lbl)
        left = tx - tw / 2.0
        right = tx + tw / 2.0
        if left >= prev_right + min_gap_px and right <= end_left - min_gap_px:
            accepted.append((tk, tx, lbl, "middle"))
            used_labels.add(lbl)
            prev_right = right

    if end_left >= origin_right + min_gap_px:
        accepted.append((max_wall_s, end_x, end_lbl, "end"))
    return accepted


def _build_lane_layout(shown_lanes: int) -> tuple[float, float]:
    """Return (pitch, bar_height) for shown worker lanes (§5.4)."""
    if shown_lanes <= 8:
        return (16.0, 13.0)
    if shown_lanes <= 12:
        return (13.0, 10.0)
    if shown_lanes <= 18:
        return (10.0, 8.0)
    return (9.0, 7.0)


def _norm_num_opt(v: Any) -> int | float | None:
    if not _is_valid_num(v):
        return None
    if isinstance(v, int):
        return v
    fv = float(v)
    return int(fv) if fv.is_integer() else fv


def _norm_int_opt(v: Any) -> int | None:
    return int(v) if _is_valid_nonneg_int(v) else None


def _normalize_build_band(rep: dict[str, Any]) -> dict[str, Any]:
    """
    Construct a validated per-band view before hero, subtitle, scale, events,
    slowest jobs, directory rows, or finish positions (§5.1, §5.6).
    """
    wall_ms = _norm_num_opt(rep.get("wall_ms"))
    raw_work_supplied = ("total_cpu_ms" in rep) and (rep.get("total_cpu_ms") is not None)
    explicit_work_ms = _norm_num_opt(rep.get("total_cpu_ms"))
    eff_par = float(rep["effective_parallelism"]) if _is_valid_num(rep.get("effective_parallelism")) else None
    peak = _norm_int_opt(rep.get("peak_concurrency"))
    tu_count = _norm_int_opt(rep.get("tu_count"))
    idle_tail_ms = _norm_num_opt(rep.get("idle_tail_ms"))
    has_events_array = isinstance(rep.get("events"), list)

    timeline_events: list[dict[str, Any]] = []
    compile_events: list[dict[str, Any]] = []
    positive_compile_events: list[dict[str, Any]] = []
    all_valid_events: list[dict[str, Any]] = []
    recorded_compile_count = 0
    all_events_complete = has_events_array
    observed_kind_counts: Counter[str] = Counter()

    if has_events_array:
        for ev_idx, ev in enumerate(rep["events"]):
            if not isinstance(ev, dict):
                all_events_complete = False
                continue
            iv = validate_build_event_interval(ev)
            st = iv["rel_start_ms"]
            en = iv["rel_end_ms"]
            dur = iv["dur_ms"]
            lane = _norm_int_opt(ev.get("lane"))
            kind_raw = str(ev.get("kind") or "other").strip() or "other"
            kind_bucket = kind_raw if kind_raw in ("compile", "pch", "link", "other") else "other"
            observed_kind_counts[kind_bucket] += 1
            if kind_raw == "compile":
                recorded_compile_count += 1

            if iv["contradictory"] or dur is None:
                all_events_complete = False

            timeline_ok = bool(
                iv["interval_ok"]
                and lane is not None
                and dur is not None
                and float(dur) > 0.0
            )

            ident = normalize_compile_identity(ev, fallback_idx=ev_idx)
            rec = {
                "event_idx": ev_idx,
                "output": ident["raw_out"],
                "norm_out": ident["norm_out"],
                "display_name": ident["display_name"],
                "source_rel": ident["source_rel"],
                "target": ident["norm_tgt"],
                "directory": ident["directory"],
                "kind": kind_raw,
                "rel_start_ms": st,
                "rel_end_ms": en,
                "dur_ms": dur,
                "lane": lane,
                "timeline_ok": timeline_ok,
                "contradictory": bool(iv["contradictory"]),
            }
            if not iv["contradictory"] and dur is not None:
                all_valid_events.append(rec)
            if timeline_ok:
                timeline_events.append(rec)
            if kind_raw == "compile" and not iv["contradictory"] and dur is not None:
                compile_events.append(rec)
                if float(dur) > 0.0:
                    positive_compile_events.append(rec)

    # §5.1 Resolve Work denominator ONCE before constructing either panel
    work_ms: int | float | None = None
    if explicit_work_ms is not None:
        work_ms = explicit_work_ms
    elif not raw_work_supplied and has_events_array and all_events_complete:
        total_targets = _norm_int_opt(rep.get("total_targets"))
        if total_targets is not None and total_targets == len(rep["events"]):
            kind_counts_ok = True
            for field_k, kind_k in (
                ("tu_count", "compile"),
                ("pch_count", "pch"),
                ("link_count", "link"),
                ("other_count", "other"),
            ):
                if field_k in rep and rep[field_k] is not None:
                    val_c = _norm_int_opt(rep[field_k])
                    if val_c is None or val_c != observed_kind_counts[kind_k]:
                        kind_counts_ok = False
                        break
            if kind_counts_ok:
                total_sum = sum((float(e["dur_ms"]) for e in all_valid_events), 0.0)
                work_ms = int(total_sum) if total_sum.is_integer() else total_sum

    # Derive layout-only lane count if peak_concurrency is missing (display '—' for actual missing peak)
    if peak is not None and peak > 0:
        layout_lanes = peak
    else:
        layout_lanes = max((int(e["lane"]) + 1 for e in timeline_events if e["lane"] is not None), default=1)

    # Slowest compile TU (positive durations only; never non-compile; events array overrides stale max_tu)
    slowest_compile: dict[str, Any] | None = None
    max_tu_compile: dict[str, Any] | None = None
    if has_events_array:
        if positive_compile_events:
            slowest_compile = min(
                positive_compile_events,
                key=lambda e: (
                    -float(e["dur_ms"]),
                    e["display_name"],
                    float(e["rel_start_ms"]) if e["rel_start_ms"] is not None else 0.0,
                    int(e["lane"]) if e["lane"] is not None else 0,
                    e["output"],
                    e["event_idx"],
                ),
            )
    else:
        mt = rep.get("max_tu")
        if isinstance(mt, dict) and (mt.get("kind") in (None, "", "compile")):
            recorded_compile_count += 1
            mt_iv = validate_build_event_interval(mt)
            if not mt_iv["contradictory"] and mt_iv["dur_ms"] is not None:
                mt_ident = normalize_compile_identity(mt, fallback_idx=0)
                if mt_ident["display_name"] or mt_ident["source_rel"]:
                    max_tu_compile = {
                        "event_idx": None,
                        "output": mt_ident["raw_out"],
                        "norm_out": mt_ident["norm_out"],
                        "display_name": mt_ident["display_name"],
                        "source_rel": mt_ident["source_rel"],
                        "target": mt_ident["norm_tgt"],
                        "directory": mt_ident["directory"],
                        "kind": "compile",
                        "rel_start_ms": mt_iv["rel_start_ms"],
                        "rel_end_ms": mt_iv["rel_end_ms"],
                        "dur_ms": mt_iv["dur_ms"],
                        "lane": _norm_int_opt(mt.get("lane")),
                        "timeline_ok": False,
                    }
                    if float(mt_iv["dur_ms"]) > 0.0:
                        slowest_compile = max_tu_compile

    # Validate top_tus (when no events array) and directory rows BEFORE checking Work trustworthiness
    raw_top_tus: list[dict[str, Any]] = []
    if not has_events_array:
        for t_idx, tr in enumerate(rep.get("top_tus") or []):
            if not isinstance(tr, dict):
                continue
            if tr.get("kind") not in (None, "", "compile"):
                continue
            recorded_compile_count += 1
            t_iv = validate_build_event_interval(tr)
            if t_iv["contradictory"] or t_iv["dur_ms"] is None:
                continue
            t_ident = normalize_compile_identity(tr, fallback_idx=t_idx)
            if not t_ident["display_name"]:
                continue
            raw_top_tus.append(
                {
                    "obs_key": f"t:{t_idx}:{t_ident['display_name']}",
                    "display_name": t_ident["display_name"],
                    "source_rel": t_ident["source_rel"],
                    "target": t_ident["norm_tgt"],
                    "dur_ms": t_iv["dur_ms"],
                    "kind": "compile",
                }
            )
        if not raw_top_tus and max_tu_compile is not None and max_tu_compile.get("dur_ms") is not None:
            raw_top_tus.append(
                {
                    "obs_key": f"m:0:{max_tu_compile['display_name']}",
                    "display_name": max_tu_compile["display_name"],
                    "source_rel": max_tu_compile["source_rel"],
                    "target": max_tu_compile["target"],
                    "dur_ms": max_tu_compile["dur_ms"],
                    "kind": "compile",
                }
            )

    raw_dir_rows: list[dict[str, Any]] = []
    for dr in rep.get("by_directory") or []:
        if not isinstance(dr, dict):
            continue
        dms = _norm_num_opt(dr.get("cpu_ms"))
        if dms is None or float(dms) <= 0.0:
            continue
        dcnt = _norm_int_opt(dr.get("count"))
        raw_dir_rows.append(
            {
                "directory": str(dr.get("directory") or "."),
                "cpu_ms": dms,
                "count": dcnt,
            }
        )

    # Check Work denominator trustworthiness and disjoint-sum consistency ONCE (§5.1)
    # Propagates suppressed contradictory Work to hero, subtitle, TU shares, and directory shares.
    ev_sum = sum((float(e["dur_ms"]) for e in all_valid_events), 0.0) if has_events_array else 0.0
    top_sum = sum((float(t["dur_ms"]) for t in raw_top_tus), 0.0) if not has_events_array else 0.0
    max_tu_dur = float(max_tu_compile["dur_ms"]) if max_tu_compile is not None else 0.0
    known_activity_lb = max(ev_sum, top_sum, max_tu_dur)
    if work_ms is not None:
        w_raw_f = float(work_ms)
        w_chk_tol = max(1e-6, 1e-9 * max(w_raw_f, known_activity_lb))
        if known_activity_lb > w_raw_f + w_chk_tol:
            work_ms = None

    work_f = float(work_ms) if (work_ms is not None and float(work_ms) > 0.0) else None
    work_tol = max(1e-6, 1e-9 * work_f) if work_f is not None else 0.0
    dirs_sum_ok = True
    if work_f is not None and raw_dir_rows:
        dir_sum = sum((float(d["cpu_ms"]) for d in raw_dir_rows), 0.0)
        if dir_sum > work_f + work_tol:
            dirs_sum_ok = False

    # Validated single-mode compile rows (complete events array takes precedence over stale top_tus)
    single_compile_rows: list[dict[str, Any]] = []
    if has_events_array:
        ordered_c = sorted(
            compile_events,
            key=lambda e: (-float(e["dur_ms"]), e["display_name"], e["event_idx"]),
        )
        for ce in ordered_c[:8]:
            cdur_f = float(ce["dur_ms"])
            if work_f is not None and cdur_f <= work_f + work_tol:
                pct_val: float | None = round((cdur_f / work_f) * 100.0, 1)
            else:
                pct_val = None
            single_compile_rows.append(
                {
                    "obs_key": f"s:{ce['event_idx']}:{ce['display_name']}",
                    "display_name": ce["display_name"],
                    "source_rel": ce["source_rel"],
                    "target": ce["target"],
                    "dur_ms": ce["dur_ms"],
                    "pct_total_cpu": pct_val,
                    "kind": "compile",
                }
            )
    else:
        for row_t in raw_top_tus[:8]:
            tdur_f = float(row_t["dur_ms"])
            if work_f is not None and tdur_f <= work_f + work_tol:
                row_t["pct_total_cpu"] = round((tdur_f / work_f) * 100.0, 1)
            else:
                row_t["pct_total_cpu"] = None
            single_compile_rows.append(row_t)

    # Recalculate directory shares from resolved trustworthy Work (ignore stale supplied pct_cpu)
    dir_rows: list[dict[str, Any]] = []
    for dr in raw_dir_rows[:8]:
        dms_f = float(dr["cpu_ms"])
        if work_f is not None and dirs_sum_ok and dms_f <= work_f + work_tol:
            dpct: float | None = round((dms_f / work_f) * 100.0, 1)
        else:
            dpct = None
        dir_rows.append(
            {
                "directory": dr["directory"],
                "cpu_ms": dr["cpu_ms"],
                "pct_cpu": dpct,
                "count": dr["count"],
            }
        )

    return {
        "label": str(rep.get("label") or "build"),
        "wall_ms": wall_ms,
        "work_ms": work_ms,
        "eff_par": eff_par,
        "peak": peak,
        "layout_lanes": layout_lanes,
        "tu_count": tu_count,
        "idle_tail_ms": idle_tail_ms,
        "has_events_array": has_events_array,
        "timeline_events": timeline_events,
        "compile_events": compile_events,
        "positive_compile_events": positive_compile_events,
        "recorded_compile_count": recorded_compile_count,
        "slowest_compile": slowest_compile,
        "max_tu_compile": max_tu_compile,
        "single_compile_rows": single_compile_rows,
        "dir_rows": dir_rows,
    }


def _disambiguate_tu_labels(
    items: list[dict[str, Any]],
    all_pool: list[dict[str, Any]],
    *,
    max_chars: int = 38,
) -> dict[str, str]:
    """
    Strip common directory components to minimal unambiguous suffix per displayed TU,
    preserving target identity if one source occurs in multiple targets, then recheck
    post-fit uniqueness within max_chars.
    """
    src_targets: dict[str, set[str]] = defaultdict(set)
    for r in all_pool:
        dn = str(r.get("display_name") or "")
        sr = str(r.get("source_rel") or "")
        tgt = str(r.get("target") or "")
        if ": " in dn:
            t_p, s_p = dn.split(": ", 1)
            if not tgt:
                tgt = t_p.strip()
            if not sr:
                sr = s_p.strip()
        elif not sr:
            sr = dn
        sr_norm = sr.replace("\\", "/")
        src_targets[sr_norm].add(tgt or dn)

    meta: dict[str, tuple[str, list[str], str]] = {}
    keys_order: list[str] = []
    for idx, r in enumerate(items):
        key = str(r.get("obs_key") or r.get("display_name") or f"row#{idx}")
        dn = str(r.get("display_name") or "")
        sr = str(r.get("source_rel") or "")
        tgt = str(r.get("target") or "")
        if ": " in dn:
            t_part, s_part = dn.split(": ", 1)
            if not tgt:
                tgt = t_part.strip()
            if not sr:
                sr = s_part.strip()
        elif not sr:
            sr = dn
        sr_norm = sr.replace("\\", "/")
        multi_tgt = len(src_targets.get(sr_norm, set())) > 1
        prefix = f"{tgt}: " if (multi_tgt and tgt) else ""
        segs = [s for s in sr_norm.split("/") if s]
        meta[key] = (prefix, segs, dn)
        keys_order.append(key)

    depths = {k: 1 for k in keys_order}
    for _ in range(12):
        by_lbl: dict[str, list[str]] = defaultdict(list)
        for k in keys_order:
            prefix, segs, dn = meta[k]
            tail = "/".join(segs[-depths[k] :]) if segs else dn
            by_lbl[f"{prefix}{tail}"].append(k)
        changed = False
        for grp in by_lbl.values():
            if len(grp) > 1:
                for k in grp:
                    if depths[k] < len(meta[k][1]):
                        depths[k] += 1
                        changed = True
        if not changed:
            break

    fitted: dict[str, str] = {}
    full_sources: dict[str, str] = {}
    for k in keys_order:
        prefix, segs, dn = meta[k]
        tail = "/".join(segs[-depths[k] :]) if segs else dn
        raw_lbl = f"{prefix}{tail}"
        if prefix and len(raw_lbl) > max_chars:
            # Preserve target prefix when fitting
            rem_b = max(1, max_chars - len(prefix))
            fitted[k] = f"{prefix}{_fit_mono_chars(tail, rem_b, middle=True)}"
        else:
            fitted[k] = _fit_mono_chars(raw_lbl, max_chars, middle=True)
        full_sources[k] = f"{prefix}{'/'.join(segs)}" if segs else dn

    return _ensure_unique_fitted_labels(keys_order, fitted, full_sources, max_chars, middle=True)


def render_build_svg(
    report: dict[str, Any],
    *,
    before: dict[str, Any] | None = None,
    comparison: dict[str, Any] | None = None,
    theme: str = "dark",
) -> str:
    """
    Render whole-build Parallel Jobs Timeline + Translation-Unit Changes card
    for `bssan build --svg` (supports both single build and `--vs` stacked mode).
    """
    if theme not in SVG_THEMES:
        raise ValueError(f"Unsupported SVG theme {theme!r}")
    c = SVG_THEMES[theme]

    width = 980
    parts: list[str] = []
    defs: list[str] = []

    has_vs = before is not None
    a_view = _normalize_build_band(report)
    b_view = _normalize_build_band(before) if (has_vs and before is not None) else None

    label = a_view["label"]
    b_label = b_view["label"] if b_view is not None else ""

    tc_a = _detect_toolchain(report)
    tc_b = _detect_toolchain(before) if has_vs else None
    diff_toolchains = bool(has_vs and tc_a is not None and tc_b is not None and tc_a != tc_b)

    wall_ms_a = a_view["wall_ms"]
    work_ms_a = a_view["work_ms"]
    eff_par_a = a_view["eff_par"]
    peak_a = a_view["peak"]
    tail_ms_a = a_view["idle_tail_ms"]
    tu_cnt_a = a_view["tu_count"]

    wall_s_a = (float(wall_ms_a) / 1000.0) if wall_ms_a is not None else None
    work_s_a = (float(work_ms_a) / 1000.0) if work_ms_a is not None else None
    tail_s_a = (float(tail_ms_a) / 1000.0) if tail_ms_a is not None else None

    if has_vs and b_view is not None:
        wall_ms_b = b_view["wall_ms"]
        work_ms_b = b_view["work_ms"]
        peak_b = b_view["peak"]
        tu_cnt_b = b_view["tu_count"]
        wall_s_b = (float(wall_ms_b) / 1000.0) if wall_ms_b is not None else None
        work_s_b = (float(work_ms_b) / 1000.0) if work_ms_b is not None else None

        if diff_toolchains:
            title = f"BSSan Build Timeline \u2014 A \u00b7 {b_label} / B \u00b7 {label}"
            ctx_spec: dict[str, Any] = {
                "kind": "dual",
                "left_tag": "A",
                "left": b_label,
                "right_tag": "B",
                "right": label,
                "title": f"A \u00b7 {b_label} \u00b7 B \u00b7 {label}",
            }
        else:
            title = f"BSSan Build Timeline \u2014 {b_label} {_ARROW} {label}"
            ctx_spec = {
                "kind": "pair",
                "left": b_label,
                "right": label,
                "title": f"{b_label} {_ARROW} {label}",
            }

        tu_b_s = f"{tu_cnt_b:,}" if tu_cnt_b is not None else _EMDASH
        tu_a_s = f"{tu_cnt_a:,}" if tu_cnt_a is not None else _EMDASH
        pk_b_s = str(peak_b) if peak_b is not None else _EMDASH
        pk_a_s = str(peak_a) if peak_a is not None else _EMDASH
        tu_unit_cmp = "TU" if (tu_cnt_b == 1 and tu_cnt_a == 1) else "TUs"
        pk_unit_cmp = "worker" if (peak_b == 1 and peak_a == 1) else "workers"

        sub_txt = (
            f"{tu_b_s} {_ARROW} {tu_a_s} {tu_unit_cmp}{_MIDDOT}"
            f"Wall {_fmt_build_s_pair(wall_s_b, wall_s_a)}{_MIDDOT}"
            f"Work {_fmt_build_s_pair(work_s_b, work_s_a)}{_MIDDOT}"
            f"Peak {pk_b_s} {_ARROW} {pk_a_s} {pk_unit_cmp}"
        )

        # Hero classification with strict worker-mismatch > toolchain > regression precedence
        w_state, w_pct = classify_delta(wall_ms_b, wall_ms_a, "build_wall_ms")
        k_state, k_pct = classify_delta(work_ms_b, work_ms_a, "build_work_ms")
        w_pct_s = _fmt_pct_signed(w_pct) if w_pct is not None else ("new" if w_state == "new" else _EMDASH)
        k_pct_s = _fmt_pct_signed(k_pct) if k_pct is not None else ("new" if k_state == "new" else _EMDASH)
        workers_differ = (
            peak_b is not None and peak_a is not None and peak_b > 0 and peak_a > 0 and peak_b != peak_a
        )

        hero_reason = ""
        if workers_differ:
            h_fg, h_bg, h_state = c["warn"], c["warn_bg"], "warn"
            h_txt = f"Workers {peak_b} {_ARROW} {peak_a}{_MIDDOT}Wall {w_pct_s}"
            h_compact = f"Workers {peak_b} {_ARROW} {peak_a}"
            hero_reason = "Observed peak worker concurrency changed between logs (does not by itself establish configured -j)"
        elif diff_toolchains:
            if k_state == "bad":
                h_fg, h_bg, h_state = c["warn"], c["warn_bg"], "warn"
                h_txt = f"Wall {w_pct_s}{_MIDDOT}Work {k_pct_s}"
                hero_reason = f"Different toolchains ({tc_b} vs {tc_a}) with material Work increase"
            else:
                h_fg, h_bg, h_state = c["blue"], c["blue_bg"], "neutral"
                h_txt = f"Wall {w_pct_s}{_MIDDOT}Work {k_pct_s}"
                hero_reason = f"Observed difference across different toolchains ({tc_b} vs {tc_a})"
            h_compact = h_txt
        elif w_state == "bad":
            h_fg, h_bg, h_state = c["bad"], c["bad_bg"], "bad"
            h_txt = f"Wall {w_pct_s}{_MIDDOT}Work {k_pct_s}"
            h_compact = h_txt
            hero_reason = "Material Wall regression"
        elif w_state == "good" and k_state == "bad":
            h_fg, h_bg, h_state = c["warn"], c["warn_bg"], "warn"
            h_txt = f"Wall {w_pct_s}{_MIDDOT}Work {k_pct_s}"
            h_compact = h_txt
            hero_reason = "Mixed result: Wall improved while Work materially regressed"
        elif k_state == "bad":
            h_fg, h_bg, h_state = c["bad"], c["bad_bg"], "bad"
            h_txt = f"Wall {w_pct_s}{_MIDDOT}Work {k_pct_s}"
            h_compact = h_txt
            hero_reason = "Material Work regression without Wall improvement"
        elif w_state == "good" and k_state in ("good", "noise", "same"):
            h_fg, h_bg, h_state = c["good"], c["good_bg"], "good"
            h_txt = f"Wall {w_pct_s}{_MIDDOT}Work {k_pct_s}"
            h_compact = h_txt
            hero_reason = "Material Wall improvement with safe Work"
        else:
            h_fg, h_bg, h_state = (
                c["muted"],
                c["panel_alt"],
                ("missing" if "missing" in (w_state, k_state) else "noise"),
            )
            h_txt = f"Wall {w_pct_s}{_MIDDOT}Work {k_pct_s}"
            h_compact = h_txt
            hero_reason = "Missing measurement or change below materiality threshold (>=5% and >=100ms)"

        hero_tt = (
            f"Wall {_fmt_tooltip_pair(wall_ms_b, wall_ms_a, 'exact_ms', pct=w_pct, state=w_state)}{_MIDDOT}"
            f"Work (sum of job elapsed durations) {_fmt_tooltip_pair(work_ms_b, work_ms_a, 'exact_ms', pct=k_pct, state=k_state)}{_MIDDOT}"
            f"Peak {pk_b_s} {_ARROW} {pk_a_s} {pk_unit_cmp}{_MIDDOT}{hero_reason}"
        )
        hero_spec = {
            "text": h_txt,
            "compact": h_compact,
            "fg": h_fg,
            "bg": h_bg,
            "border": h_fg if h_state in ("good", "bad", "warn", "neutral") else c["border"],
            "state": h_state,
            "title": hero_tt,
        }
    else:
        title = f"BSSan Build Timeline \u2014 {label}"
        ctx_spec = {"kind": "single", "text": label, "title": label}
        tu_a_s = f"{tu_cnt_a:,}" if tu_cnt_a is not None else _EMDASH
        tu_unit_s = "TU" if tu_cnt_a == 1 else "TUs"
        par_s = f"{eff_par_a:.2f}{_MULT} parallel" if eff_par_a is not None else f"{_EMDASH} parallel"
        pk_a_s = (
            f"Peak {peak_a} {'worker' if peak_a == 1 else 'workers'}"
            if peak_a is not None
            else f"Peak {_EMDASH} workers"
        )
        tail_part = f"{_MIDDOT}Idle tail {_fmt_build_s(tail_s_a)}" if tail_s_a is not None else ""
        sub_txt = (
            f"{tu_a_s} {tu_unit_s}{_MIDDOT}Wall {_fmt_build_s(wall_s_a)}{_MIDDOT}"
            f"Work {_fmt_build_s(work_s_a)}{_MIDDOT}{par_s}{_MIDDOT}{pk_a_s}{tail_part}"
        )
        par_hero = f"{eff_par_a:.1f}{_MULT} parallel" if eff_par_a is not None else f"{_EMDASH} parallel"
        hero_spec = {
            "text": f"Wall {_fmt_build_s(wall_s_a)}{_MIDDOT}{par_hero}",
            "compact": f"Wall {_fmt_build_s(wall_s_a)}",
            "fg": c["blue"] if wall_ms_a is not None else c["muted"],
            "bg": c["blue_bg"] if wall_ms_a is not None else c["panel_alt"],
            "border": c["blue"] if wall_ms_a is not None else c["border"],
            "state": "single" if wall_ms_a is not None else "missing",
            "title": (
                f"Wall {_fmt_tooltip_val(wall_ms_a, 'exact_ms')}{_MIDDOT}"
                f"Work (sum of job elapsed durations) {_fmt_tooltip_val(work_ms_a, 'exact_ms')}{_MIDDOT}"
                f"{par_s}"
            ),
        }

    _render_card_header(
        parts,
        c=c,
        title_text="BSSan Build Timeline",
        context=ctx_spec,
        subtitle_text=sub_txt,
        hero=hero_spec,
    )

    # -------------------------------------------------------------------------
    # Panel A — Parallel jobs (y=68)
    # -------------------------------------------------------------------------
    y = 68.0
    chart_x = 68.0
    chart_w = 874.0
    max_lanes_cap = 24

    bands: list[tuple[str, str, dict[str, Any], str]] = []
    if has_vs and b_view is not None:
        if diff_toolchains:
            bands.append(("A", "band-a", b_view, c["muted"]))
            bands.append(("B", "band-b", a_view, c["blue"]))
        else:
            bands.append(("Before", "before", b_view, c["muted"]))
            bands.append(("After", "after", a_view, c["blue"]))
    else:
        bands.append(("Build", "build", a_view, c["blue"]))

    valid_walls = [float(bv["wall_ms"]) for _, _, bv, _ in bands if bv["wall_ms"] is not None and float(bv["wall_ms"]) > 0.0]
    max_wall_ms = max(valid_walls) if valid_walls else 0.0
    max_wall_s = max_wall_ms / 1000.0
    scale = (chart_w / max_wall_ms) if max_wall_ms > 0.0 else 0.0

    # Kind colors (§1.4): Link=cyan, Slowest TU=amber (distinct!)
    kind_colors = {
        "compile": c["blue"],
        "pch": c["purple"],
        "link": c["cyan"],
        "other": c["slate"],
    }

    # §5.3 Compute finish positions & reference eligibility BEFORE inline label fitting
    pre_has_valid = [
        bv["wall_ms"] is not None and float(bv["wall_ms"]) > 0.0 and scale > 0.0
        for _, _, bv, _ in bands
    ]
    pre_fin_x = [
        round(chart_x + float(bv["wall_ms"]) * scale, 3) if pre_has_valid[i] else chart_x
        for i, (_, _, bv, _) in enumerate(bands)
    ]
    ref_x_global: float | None = None
    longer_band_idx: int | None = None
    if has_vs and len(bands) == 2 and pre_has_valid[0] and pre_has_valid[1]:
        fx0, fx1 = pre_fin_x[0], pre_fin_x[1]
        if abs(fx0 - fx1) >= 8.0:
            if fx1 < fx0:
                ref_x_global = fx1
                longer_band_idx = 0
            else:
                ref_x_global = fx0
                longer_band_idx = 1

    # Precompute band layouts, drawn categories, and whether slowest compile fits inline in amber bar
    band_layouts: list[dict[str, Any]] = []
    drawn_kinds: set[str] = set()
    any_slowest_drawn = False

    for b_idx, (_, _, bv, _) in enumerate(bands):
        has_valid_wall = pre_has_valid[b_idx]
        layout_pk = max(1, int(bv["layout_lanes"]))
        shown = min(layout_pk, max_lanes_cap)
        omitted = max(0, layout_pk - shown)
        pitch, lh = _build_lane_layout(shown)
        if has_valid_wall:
            body_h = shown * pitch + (18.0 if omitted > 0 else 0.0)
        else:
            body_h = 26.0

        sc = bv["slowest_compile"]
        sc_idx = sc["event_idx"] if sc is not None else None
        slowest_inline_fits = False
        band_fin_x = pre_fin_x[b_idx]

        if has_valid_wall:
            by_lane_pre: dict[int, list[dict[str, Any]]] = defaultdict(list)
            for ev in bv["timeline_events"]:
                ln = ev["lane"]
                if ln is not None and 0 <= ln < shown and ev["dur_ms"] is not None and float(ev["dur_ms"]) > 0.0:
                    by_lane_pre[ln].append(ev)

            for ln, levs in by_lane_pre.items():
                levs.sort(key=lambda e: (float(e["rel_start_ms"]), float(e["rel_end_ms"]), e["output"], e["event_idx"]))
                for ev_i, ev in enumerate(levs):
                    x_ev = round(chart_x + float(ev["rel_start_ms"]) * scale, 3)
                    nat_end = round(chart_x + (float(ev["rel_start_ms"]) + float(ev["dur_ms"])) * scale, 3)
                    if ev_i + 1 < len(levs):
                        nxt_x = round(chart_x + float(levs[ev_i + 1]["rel_start_ms"]) * scale, 3)
                    else:
                        nxt_x = band_fin_x
                    ev_end = min(nat_end, nxt_x, band_fin_x)
                    w_ev = round(max(0.0, ev_end - x_ev), 3)
                    if w_ev <= 0.0:
                        continue
                    is_slowest = sc_idx is not None and ev["event_idx"] == sc_idx
                    if is_slowest:
                        any_slowest_drawn = True
                        if lh >= 13.0:
                            base_nm = ev["source_rel"].replace("\\", "/").rsplit("/", 1)[-1]
                            if base_nm and w_ev >= len(base_nm) * 6.72 + 10.0:
                                clear_of_ref = True
                                if ref_x_global is not None and b_idx == longer_band_idx:
                                    ref_left = ref_x_global - 5.0
                                    ref_right = ref_x_global + 5.0
                                    text_left = x_ev + 5.0
                                    text_right = text_left + 6.72 * len(base_nm)
                                    if text_left <= ref_right and text_right >= ref_left:
                                        clear_of_ref = False
                                if clear_of_ref:
                                    slowest_inline_fits = True
                    else:
                        k = ev["kind"]
                        drawn_kinds.add(k if k in ("compile", "pch", "link", "other") else "other")

        band_layouts.append(
            {
                "has_valid_wall": has_valid_wall,
                "shown": shown,
                "omitted": omitted,
                "pitch": pitch,
                "lh": lh,
                "body_h": body_h,
                "band_fin_x": band_fin_x,
                "slowest_inline_fits": slowest_inline_fits,
            }
        )

    gantt_legend_items: list[tuple[str, str]] = []
    for k, lbl_k in (
        ("compile", "Compile"),
        ("pch", "PCH"),
        ("link", "Link"),
        ("other", "Other"),
    ):
        if k in drawn_kinds:
            gantt_legend_items.append((lbl_k, kind_colors[k]))
    if any_slowest_drawn:
        gantt_legend_items.append(("Slowest TU", c["amber"]))
    gantt_leg = _layout_legend(gantt_legend_items, inline_max_w=780.0, full_max_w=912.0, mono=False)

    header_h = 36.0
    band_hdr_h = 24.0
    band_gap = 24.0 if has_vs else 0.0
    axis_allow = 36.0 if max_wall_ms > 0.0 else 12.0
    gantt_h = (
        header_h
        + sum(band_hdr_h + bl["body_h"] for bl in band_layouts)
        + (band_gap if has_vs else 0.0)
        + axis_allow
    )

    accepted_ticks = (
        _select_collision_free_ticks(max_wall_s, chart_x, chart_w, min_gap_px=12.0)
        if max_wall_ms > 0.0
        else []
    )

    parts.append('  <g data-role="panel" data-metric="build-gantt">')
    parts.append(
        f'    <rect x="20.000" y="{y:.3f}" width="940.000" height="{gantt_h:.3f}" '
        f'rx="8.000" fill="{c["panel"]}" stroke="{c["border"]}" stroke-width="1"/>'
    )
    parts.append(
        f'    <text data-role="panel-title" x="34.000" y="{y + 23.0:.3f}" fill="{c["fg"]}" '
        f'font-family="{_SANS}" font-size="14" font-weight="600">Parallel jobs</text>'
    )
    if gantt_legend_items:
        parts.append(
            _render_legend(
                gantt_leg,
                x_right=946.0,
                inline_y=y + 23.0,
                dedicated_y=y + 41.0,
                c=c,
            )
        )

    by_cur = y + header_h
    band_geom_records: list[dict[str, Any]] = []

    for b_idx, ((b_tag, b_id, bv, tag_col), bl) in enumerate(zip(bands, band_layouts)):
        has_valid_wall = bl["has_valid_wall"]
        shown = bl["shown"]
        omitted = bl["omitted"]
        pitch = bl["pitch"]
        lh = bl["lh"]
        body_h = bl["body_h"]
        band_fin_x = bl["band_fin_x"]
        slowest_inline_fits = bl["slowest_inline_fits"]

        bw_ms = bv["wall_ms"]
        bw_s = (float(bw_ms) / 1000.0) if bw_ms is not None else None
        bpar = bv["eff_par"]
        bpeak = bv["peak"]
        blbl = bv["label"]
        sc = bv["slowest_compile"]

        # Right cell (x=582..942): slowest compile callout ONLY when present & NOT fitting inline
        show_right_callout = sc is not None and not slowest_inline_fits
        hdr_baseline = by_cur + 16.0

        # Left cell (x=68..566 when right cell present, else x=68..942): reserve numeric metadata first!
        wall_disp = _fmt_build_s(bw_s)
        par_disp = f"{bpar:.2f}{_MULT} parallel" if bpar is not None else f"{_EMDASH} parallel"
        peak_disp = (
            f"{bpeak} peak {'worker' if bpeak == 1 else 'workers'}"
            if bpeak is not None
            else f"{_EMDASH} peak workers"
        )
        meta_tail = f"{_MIDDOT}{wall_disp}{_MIDDOT}{par_disp}{_MIDDOT}{peak_disp}"
        left_cell_w = (566.0 - chart_x) if show_right_callout else chart_w
        left_budget = int(math.floor(left_cell_w / 7.04))
        fixed_left = len(b_tag) + len(_MIDDOT) + len(meta_tail)
        lbl_budget = max(4, left_budget - fixed_left)
        fitted_blbl = _fit_mono_chars(blbl, lbl_budget, middle=True)
        # If total still exceeds budget (tiny space), fit entire tail cleanly
        left_rest = f"{_MIDDOT}{fitted_blbl}{meta_tail}"
        if len(b_tag) + len(left_rest) > left_budget:
            left_rest = _fit_mono_chars(left_rest, max(1, left_budget - len(b_tag)))

        parts.append(
            f'    <text x="{chart_x:.3f}" y="{hdr_baseline:.3f}" font-family="{_MONO}" font-size="11">'
            f'<tspan fill="{tag_col}" font-weight="600">{_esc(b_tag)}</tspan>'
            f'<tspan fill="{c["muted"]}">{_esc(left_rest)}</tspan></text>'
        )

        if show_right_callout and sc is not None:
            sc_base = sc["source_rel"].replace("\\", "/").rsplit("/", 1)[-1]
            sc_dur_s = _fmt_wall_s(float(sc["dur_ms"]) / 1000.0)
            rc_pre = f"\u25cf Slowest TU{_MIDDOT}"
            rc_suf = f"{_MIDDOT}{sc_dur_s}"
            rc_budget = int(math.floor((942.0 - 582.0) / 7.04))  # 51 chars
            sc_name_budget = max(4, rc_budget - len(rc_pre) - len(rc_suf))
            fitted_sc = _fit_mono_chars(sc_base, sc_name_budget, middle=True)
            sc_tt = (
                f"Slowest compile TU in {b_tag}: {sc['display_name']}{_MIDDOT}"
                f"{_fmt_tooltip_val(sc['dur_ms'], 'exact_ms')}"
            )
            parts.append(f'    <g data-role="slowest-callout" data-band="{_esc(b_id)}">')
            parts.append(f"      <title>{_esc(sc_tt)}</title>")
            parts.append(
                f'      <text x="942.000" y="{hdr_baseline:.3f}" text-anchor="end" '
                f'font-family="{_MONO}" font-size="11">'
                f'<tspan fill="{c["amber"]}">\u25cf </tspan>'
                f'<tspan fill="{c["muted"]}">Slowest TU{_MIDDOT}</tspan>'
                f'<tspan fill="{c["fg"]}" font-weight="500">{_esc(fitted_sc)}</tspan>'
                f'<tspan fill="{c["muted"]}">{_esc(rc_suf)}</tspan></text>'
            )
            parts.append("    </g>")

        lanes_top = by_cur + band_hdr_h
        if not has_valid_wall:
            msg = (
                "Wall measurement unavailable"
                if bw_ms is None
                else "Zero recorded build duration"
            )
            parts.append(
                f'    <text x="{chart_x:.3f}" y="{lanes_top + 17.0:.3f}" fill="{c["muted"]}" '
                f'font-family="{_MONO}" font-size="11">{_esc(msg)}</text>'
            )
            band_geom_records.append(
                {
                    "id": b_id,
                    "tag": b_tag,
                    "wall_ms": bw_ms,
                    "has_valid_wall": False,
                    "fin_x": chart_x,
                    "lanes_top": lanes_top,
                    "lanes_bot": lanes_top + body_h,
                    "body_bot": lanes_top + body_h,
                }
            )
            by_cur += band_hdr_h + body_h + (band_gap if (has_vs and b_idx == 0) else 0.0)
            continue

        lanes_h = shown * pitch
        lanes_bot = lanes_top + lanes_h

        # Alternating lane stripes & strided lane labels (>= 14px vertical separation, 10.5px mono)
        stride = max(1, int(math.ceil(14.0 / pitch)))
        for ln in range(shown):
            ly = lanes_top + ln * pitch
            if ln % 2 == 1:
                parts.append(
                    f'    <rect x="{chart_x:.3f}" y="{ly:.3f}" width="{chart_w:.3f}" height="{lh:.3f}" '
                    f'fill="{c["panel_alt"]}" fill-opacity="0.5"/>'
                )
            show_lbl = False
            if ln == 0 or ln == shown - 1:
                show_lbl = True
            elif ln % stride == 0 and (shown - 1 - ln) * pitch >= 14.0 - _EPS:
                show_lbl = True
            if show_lbl:
                lbl_y = ly + (lh / 2.0) + 3.6
                parts.append(
                    f'    <text x="58.000" y="{lbl_y:.3f}" text-anchor="end" fill="{c["muted"]}" '
                    f'font-family="{_MONO}" font-size="10.5">#{ln + 1}</text>'
                )

        # Vertical tick gridlines (skip origin, global terminal edge, solid finish, and reference x)
        for _, tx, _, _ in accepted_ticks:
            if abs(tx - chart_x) <= 0.5 or abs(tx - (chart_x + chart_w)) <= 0.5:
                continue
            if abs(tx - band_fin_x) <= 0.5:
                continue
            if ref_x_global is not None and abs(tx - ref_x_global) <= 0.5:
                continue
            parts.append(
                f'    <line x1="{tx:.3f}" y1="{lanes_top:.3f}" x2="{tx:.3f}" y2="{lanes_bot:.3f}" '
                f'stroke="{c["line"]}" stroke-width="1" stroke-opacity="0.45" stroke-dasharray="2,3"/>'
            )

        # Collision-free events grouped by lane
        by_lane: dict[int, list[dict[str, Any]]] = defaultdict(list)
        for ev in bv["timeline_events"]:
            ln = ev["lane"]
            if ln is not None and 0 <= ln < shown and ev["dur_ms"] is not None and float(ev["dur_ms"]) > 0.0:
                by_lane[ln].append(ev)

        sc_idx = sc["event_idx"] if sc is not None else None
        for ln in range(shown):
            lane_evs = by_lane.get(ln)
            if not lane_evs:
                continue
            lane_evs.sort(
                key=lambda e: (float(e["rel_start_ms"]), float(e["rel_end_ms"]), e["output"], e["event_idx"])
            )
            ey = lanes_top + ln * pitch
            prev_drawn_end: float | None = None
            for ev_i, ev in enumerate(lane_evs):
                st_ms = ev["rel_start_ms"]
                dur_ms = ev["dur_ms"]
                end_ms = ev["rel_end_ms"]
                x_ev = round(chart_x + float(st_ms) * scale, 3)
                nat_end = round(chart_x + (float(st_ms) + float(dur_ms)) * scale, 3)
                if ev_i + 1 < len(lane_evs):
                    nxt_x = round(chart_x + float(lane_evs[ev_i + 1]["rel_start_ms"]) * scale, 3)
                else:
                    nxt_x = band_fin_x
                ev_end = min(nat_end, nxt_x, band_fin_x)
                w_ev = round(max(0.0, ev_end - x_ev), 3)
                if w_ev <= 0.0:
                    continue

                ev_kind = ev["kind"]
                is_slowest = sc_idx is not None and ev["event_idx"] == sc_idx
                fill_col = c["amber"] if is_slowest else kind_colors.get(ev_kind, c["slate"])
                series_attr = "slowest-tu" if is_slowest else ev_kind
                rx_ev = round(min(1.5, w_ev / 2.0), 3)

                src_full = ev["source_rel"] or ev["display_name"] or ev["output"]
                tgt_full = ev["target"]
                out_full = ev["output"]
                tt_str = (
                    f"{src_full}{_MIDDOT}target={tgt_full or '-'}{_MIDDOT}output={out_full}{_MIDDOT}"
                    f"type={ev_kind}{_MIDDOT}lane #{ln + 1}{_MIDDOT}"
                    f"{_fmt_tooltip_val(st_ms, 'exact_ms')}..{_fmt_tooltip_val(end_ms, 'exact_ms')} "
                    f"({_fmt_tooltip_val(dur_ms, 'exact_ms')})"
                )

                parts.append(
                    f'    <g data-role="job" data-band="{_esc(b_id)}" data-lane="{ln + 1}" '
                    f'data-series="{_esc(series_attr)}">'
                )
                parts.append(f"      <title>{_esc(tt_str)}</title>")
                parts.append(
                    f'      <rect x="{x_ev:.3f}" y="{ey:.3f}" width="{w_ev:.3f}" height="{lh:.3f}" '
                    f'rx="{rx_ev:.3f}" fill="{fill_col}"/>'
                )
                # Fine internal leading separator for adjacent jobs when w_ev >= 4px and prev end within 1px
                if w_ev >= 4.0 and prev_drawn_end is not None and abs(x_ev - prev_drawn_end) <= 1.0 + _EPS:
                    parts.append(
                        f'      <line x1="{x_ev + 0.65:.3f}" y1="{ey + 1.0:.3f}" '
                        f'x2="{x_ev + 0.65:.3f}" y2="{ey + lh - 1.0:.3f}" '
                        f'stroke="{c["bg"]}" stroke-width="1.1" stroke-opacity="0.65"/>'
                    )
                if is_slowest and slowest_inline_fits and lh >= 13.0:
                    short_base = src_full.replace("\\", "/").rsplit("/", 1)[-1]
                    parts.append(
                        f'      <text x="{x_ev + 5.0:.3f}" y="{ey + lh - 2.6:.3f}" '
                        f'fill="{c["bar_ink"]}" font-family="{_MONO}" font-size="10.5" '
                        f'font-weight="700">{_esc(short_base)}</text>'
                    )
                parts.append("    </g>")
                prev_drawn_end = ev_end

        # Solid band finish line
        fin_ms_s = _fmt_tooltip_val(bw_ms, "exact_ms")
        parts.append(f'    <g data-role="finish" data-band="{_esc(b_id)}" data-series="solid">')
        parts.append(
            f"      <title>{_esc(f'{b_tag} finished at {fin_ms_s} ({_fmt_build_s(bw_s)})')}</title>"
        )
        parts.append(
            f'      <line x1="{band_fin_x:.3f}" y1="{lanes_top - 2.0:.3f}" '
            f'x2="{band_fin_x:.3f}" y2="{lanes_bot + 2.0:.3f}" '
            f'stroke="{c["fg"]}" stroke-width="1.3" stroke-opacity="0.85"/>'
        )
        parts.append("    </g>")

        if omitted > 0:
            pk_txt = (
                f"peak {bpeak} {'worker' if bpeak == 1 else 'workers'}"
                if bpeak is not None
                else f"{bv['layout_lanes']} active {'lane' if bv['layout_lanes'] == 1 else 'lanes'}"
            )
            parts.append(
                f'    <text x="{chart_x:.3f}" y="{lanes_bot + 14.0:.3f}" fill="{c["muted"]}" '
                f'font-family="{_SANS}" font-size="10.5">+{omitted} additional worker lane(s) omitted '
                f"({pk_txt})</text>"
            )

        band_geom_records.append(
            {
                "id": b_id,
                "tag": b_tag,
                "wall_ms": bw_ms,
                "has_valid_wall": True,
                "fin_x": band_fin_x,
                "lanes_top": lanes_top,
                "lanes_bot": lanes_bot,
                "body_bot": lanes_top + body_h,
            }
        )
        by_cur += band_hdr_h + body_h + (band_gap if (has_vs and b_idx == 0) else 0.0)

    # Shorter-build reference: halo underlay + foreground dashed line + gap anchor tick + bold 11px label
    if (
        has_vs
        and len(band_geom_records) == 2
        and band_geom_records[0]["has_valid_wall"]
        and band_geom_records[1]["has_valid_wall"]
    ):
        rec_a, rec_b = band_geom_records[0], band_geom_records[1]
        if abs(rec_a["fin_x"] - rec_b["fin_x"]) >= 8.0:
            if rec_b["fin_x"] < rec_a["fin_x"]:
                shorter, longer, ref_col = rec_b, rec_a, c["blue"]
            else:
                shorter, longer, ref_col = rec_a, rec_b, c["muted"]
            ref_x = shorter["fin_x"]
            ref_lbl = f"{shorter['tag']} {_fmt_build_s(float(shorter['wall_ms']) / 1000.0)}"
            gap_baseline = rec_a["body_bot"] + 15.0
            est_w = len(ref_lbl) * 7.04
            if ref_x + 7.0 + est_w <= chart_x + chart_w:
                lx, anchor = ref_x + 7.0, "start"
            else:
                lx, anchor = ref_x - 7.0, "end"
            ref_tt = (
                f"{shorter['tag']} finish reference ({_fmt_tooltip_val(shorter['wall_ms'], 'exact_ms')}) "
                f"vs {longer['tag']} ({_fmt_tooltip_val(longer['wall_ms'], 'exact_ms')})"
            )
            parts.append('    <g data-role="finish" data-series="reference">')
            parts.append(f"      <title>{_esc(ref_tt)}</title>")
            parts.append(
                f'      <line x1="{ref_x:.3f}" y1="{longer["lanes_top"]:.3f}" '
                f'x2="{ref_x:.3f}" y2="{longer["lanes_bot"]:.3f}" '
                f'stroke="{c["finish_halo"]}" stroke-width="3.6" '
                f'stroke-dasharray="4,3" stroke-dashoffset="0" stroke-linecap="butt"/>'
            )
            parts.append(
                f'      <line x1="{ref_x:.3f}" y1="{longer["lanes_top"]:.3f}" '
                f'x2="{ref_x:.3f}" y2="{longer["lanes_bot"]:.3f}" '
                f'stroke="{c["fg"]}" stroke-width="1.4" '
                f'stroke-dasharray="4,3" stroke-dashoffset="0" stroke-linecap="butt"/>'
            )
            parts.append(
                f'      <line x1="{ref_x:.3f}" y1="{rec_a["body_bot"] + 8.0:.3f}" '
                f'x2="{ref_x:.3f}" y2="{rec_a["body_bot"] + 14.0:.3f}" '
                f'stroke="{ref_col}" stroke-width="1.4"/>'
            )
            parts.append(
                f'      <text x="{lx:.3f}" y="{gap_baseline:.3f}" text-anchor="{anchor}" '
                f'fill="{ref_col}" font-family="{_MONO}" font-size="11" font-weight="700">'
                f"{_esc(ref_lbl)}</text>"
            )
            parts.append("    </g>")

    # Shared X-axis & collision-free ticks (suppressed when no positive Wall exists)
    if max_wall_ms > 0.0:
        axis_y = y + gantt_h - 24.0
        parts.append(
            f'    <line x1="{chart_x:.3f}" y1="{axis_y:.3f}" x2="{chart_x + chart_w:.3f}" '
            f'y2="{axis_y:.3f}" stroke="{c["border"]}" stroke-width="1"/>'
        )
        for tk_s, tx, tlbl, anchor in accepted_ticks:
            is_end = abs(tk_s - max_wall_s) <= _EPS and max_wall_s > 0.0
            parts.append(
                f'    <line x1="{tx:.3f}" y1="{axis_y:.3f}" x2="{tx:.3f}" y2="{axis_y + 4.0:.3f}" '
                f'stroke="{c["muted"]}" stroke-width="1"/>'
            )
            t_fill = c["fg"] if is_end else c["muted"]
            t_wt = ' font-weight="600"' if is_end else ""
            parts.append(
                f'    <text x="{tx:.3f}" y="{axis_y + 16.0:.3f}" text-anchor="{anchor}" '
                f'fill="{t_fill}" font-family="{_MONO}" font-size="11"{t_wt}>{_esc(tlbl)}</text>'
            )
    parts.append("  </g>")

    # -------------------------------------------------------------------------
    # Panel B — Translation-unit changes (Comparison) or Slowest TUs + Dir Work (Single)
    # -------------------------------------------------------------------------
    y_b = y + gantt_h + 12.0

    if has_vs and before is not None and b_view is not None:
        # §5.1 & §5.5 Shared one-to-one matcher for events OR normalized comparison-only observations
        if b_view["has_events_array"] or a_view["has_events_array"]:
            match_res = match_compile_tus(before, report)
            matched_items = list(match_res["matched"])
            unmatched_items = [*match_res["unmatched_after"], *match_res["unmatched_before"]]
            all_pool = [*matched_items, *unmatched_items]
            matched_total_count = len(matched_items)
            has_recorded_compiles = (
                match_res["before_compile_count"] > 0
                or match_res["after_compile_count"] > 0
                or b_view["recorded_compile_count"] > 0
                or a_view["recorded_compile_count"] > 0
            )
            has_valid_compiles = bool(all_pool)
        else:
            # Comparison-only inputs without event arrays: extract normalized per-side observations,
            # coalesce repeated identical entries across presentation lists, preserve conflicting
            # explicit targets & same-side measurements, and apply the shared one-to-one matcher.
            b_side_obs: list[dict[str, Any]] = []
            a_side_obs: list[dict[str, Any]] = []
            cmp_recorded_count = 0

            def _dur_same(d1: int | float, d2: int | float) -> bool:
                return math.isclose(float(d1), float(d2), rel_tol=1e-9, abs_tol=1e-6)

            def _add_side_obs(
                side_list: list[dict[str, Any]],
                ident: dict[str, str],
                dur_ms: int | float,
            ) -> None:
                if not ident["source_rel"] and not ident["display_name"]:
                    return
                # Check if an identical/compatible observation already exists on this side
                compat_idxs: list[int] = []
                for oi, ex in enumerate(side_list):
                    if ex["source_rel"] != ident["source_rel"]:
                        continue
                    if not _dur_same(ex["dur_ms"], dur_ms):
                        continue
                    t1, t2 = ex["norm_tgt"], ident["norm_tgt"]
                    o1, o2 = ex["norm_out"], ident["norm_out"]
                    tgt_compat = (t1 == t2) or (not t1) or (not t2)
                    out_compat = (o1 == o2) or (not o1) or (not o2)
                    if tgt_compat and out_compat:
                        compat_idxs.append(oi)
                if len(compat_idxs) == 1:
                    ex = side_list[compat_idxs[0]]
                    # Merge richer metadata without overwriting explicit differing targets
                    if not ex["norm_tgt"] and ident["norm_tgt"]:
                        ex["norm_tgt"] = ident["norm_tgt"]
                        ex["exact_key"] = (ex["norm_tgt"], ex["source_rel"])
                        if ": " not in ex["display_name"]:
                            ex["display_name"] = ident["display_name"]
                    if not ex["norm_out"] and ident["norm_out"]:
                        ex["norm_out"] = ident["norm_out"]
                        ex["raw_out"] = ident["raw_out"]
                    if ex["directory"] == "." and ident["directory"] != ".":
                        ex["directory"] = ident["directory"]
                    return
                if len(compat_idxs) > 1:
                    # Prefer exact target+output duplicate if present
                    for oi in compat_idxs:
                        ex = side_list[oi]
                        if ex["norm_tgt"] == ident["norm_tgt"] and ex["norm_out"] == ident["norm_out"]:
                            return
                idx_new = len(side_list)
                side_list.append(
                    {
                        "idx": idx_new,
                        "norm_out": ident["norm_out"],
                        "raw_out": ident["raw_out"],
                        "norm_tgt": ident["norm_tgt"],
                        "source_rel": ident["source_rel"],
                        "directory": ident["directory"],
                        "display_name": ident["display_name"],
                        "dur_ms": dur_ms,
                        "exact_key": (ident["norm_tgt"], ident["source_rel"]),
                    }
                )

            cmp_matched_rows_seen: set[tuple[str, str, str, str, float, float]] = set()
            cmp_conflicting_pairs: set[tuple[str, str, str, str, float, float]] = set()
            if isinstance(comparison, dict):
                for key_list in ("matched_tus", "top_regressions", "top_speedups"):
                    for m_idx, m in enumerate(comparison.get(key_list) or []):
                        if not isinstance(m, dict):
                            continue
                        if m.get("kind") not in (None, "", "compile"):
                            continue
                        cmp_recorded_count += 1
                        b_m = _norm_num_opt(m.get("before_ms"))
                        a_m = _norm_num_opt(m.get("after_ms"))
                        b_ident = (
                            normalize_compile_identity(m, fallback_idx=m_idx, side_prefix="before_")
                            if b_m is not None
                            else None
                        )
                        a_ident = (
                            normalize_compile_identity(m, fallback_idx=m_idx, side_prefix="after_")
                            if a_m is not None
                            else None
                        )
                        if b_ident is not None and b_m is not None:
                            _add_side_obs(b_side_obs, b_ident, b_m)
                        if a_ident is not None and a_m is not None:
                            _add_side_obs(a_side_obs, a_ident, a_m)
                        if b_ident is not None and a_ident is not None and b_m is not None and a_m is not None:
                            pair_sig = (
                                b_ident["norm_tgt"],
                                b_ident["source_rel"],
                                a_ident["norm_tgt"],
                                a_ident["source_rel"],
                                float(b_m),
                                float(a_m),
                            )
                            if key_list == "matched_tus":
                                cmp_matched_rows_seen.add(pair_sig)
                            if (
                                b_ident["norm_tgt"]
                                and a_ident["norm_tgt"]
                                and b_ident["norm_tgt"] != a_ident["norm_tgt"]
                            ) or (
                                b_ident["source_rel"]
                                and a_ident["source_rel"]
                                and b_ident["source_rel"] != a_ident["source_rel"]
                            ):
                                cmp_conflicting_pairs.add(pair_sig)

            # Include validated compile max_tu records (including zero-duration compiles)
            for side_list, view_obj in ((b_side_obs, b_view), (a_side_obs, a_view)):
                mt_rec = view_obj.get("max_tu_compile")
                if mt_rec is not None and mt_rec.get("dur_ms") is not None:
                    mt_ident = {
                        "norm_out": mt_rec["norm_out"],
                        "raw_out": mt_rec["output"],
                        "norm_tgt": mt_rec["target"],
                        "source_rel": mt_rec["source_rel"],
                        "directory": mt_rec["directory"],
                        "display_name": mt_rec["display_name"],
                    }
                    _add_side_obs(side_list, mt_ident, mt_rec["dur_ms"])

            match_res = match_compile_observation_lists(b_side_obs, a_side_obs)
            matched_items = list(match_res["matched"])
            unmatched_items = [*match_res["unmatched_after"], *match_res["unmatched_before"]]
            all_pool = [*matched_items, *unmatched_items]
            cmp_mc = _norm_int_opt((comparison or {}).get("matched_tu_count"))
            n_matched = len(matched_items)
            if cmp_mc is not None:
                reconciled_mc = max(0, cmp_mc - len(cmp_conflicting_pairs))
                if len(cmp_matched_rows_seen) >= cmp_mc:
                    reconciled_mc = n_matched
                else:
                    n_b_obs = len(b_side_obs)
                    n_a_obs = len(a_side_obs)
                    unmatched_b = n_b_obs - n_matched
                    unmatched_a = n_a_obs - n_matched
                    tu_b_c = b_view["tu_count"]
                    tu_a_c = a_view["tu_count"]
                    if tu_b_c is not None and tu_a_c is not None:
                        unseen_b = max(0, tu_b_c - n_b_obs)
                        unseen_a = max(0, tu_a_c - n_a_obs)
                        max_possible = n_matched + min(
                            unmatched_b + unseen_b,
                            unmatched_a + unseen_a,
                            unseen_b + unseen_a,
                        )
                        reconciled_mc = min(reconciled_mc, max_possible)
                    elif tu_b_c is not None:
                        reconciled_mc = min(reconciled_mc, tu_b_c)
                    elif tu_a_c is not None:
                        reconciled_mc = min(reconciled_mc, tu_a_c)
                matched_total_count = max(n_matched, reconciled_mc)
            else:
                matched_total_count = n_matched
            has_recorded_compiles = (
                cmp_recorded_count > 0
                or b_view["recorded_compile_count"] > 0
                or a_view["recorded_compile_count"] > 0
            )
            has_valid_compiles = bool(all_pool)

        if not has_valid_compiles:
            panel_b_h = 68.0
            empty_tu_msg = (
                "No valid compilation durations"
                if has_recorded_compiles
                else "No compilation jobs recorded"
            )
            parts.append('  <g data-role="panel" data-metric="tu-changes">')
            parts.append(
                f'    <rect x="20.000" y="{y_b:.3f}" width="940.000" height="{panel_b_h:.3f}" '
                f'rx="8.000" fill="{c["panel"]}" stroke="{c["border"]}" stroke-width="1"/>'
            )
            parts.append(
                f'    <text data-role="panel-title" x="34.000" y="{y_b + 23.0:.3f}" fill="{c["fg"]}" '
                f'font-family="{_SANS}" font-size="14" font-weight="600">Translation-unit changes</text>'
            )
            parts.append(
                f'    <text x="34.000" y="{y_b + 48.0:.3f}" fill="{c["muted"]}" '
                f'font-family="{_MONO}" font-size="11">{_esc(empty_tu_msg)}</text>'
            )
            parts.append("  </g>")
            return _svg_shell(width, y_b + panel_b_h + 16.0, title, c, parts, defs=defs or None)

        # Classify every pooled TU using shared build materiality (unmatched stay missing/neutral!)
        mat_regressions: list[dict[str, Any]] = []
        mat_savings: list[dict[str, Any]] = []
        enriched_all: list[dict[str, Any]] = []
        for item in all_pool:
            st, pct = classify_delta(item["before_ms"], item["after_ms"], "build_tu_ms")
            enr = dict(item)
            enr["state"] = st
            enr["pct"] = pct
            enriched_all.append(enr)
            if item.get("matched"):
                if st == "bad":
                    mat_regressions.append(enr)
                elif st == "good":
                    mat_savings.append(enr)

        mat_regressions.sort(
            key=lambda r: (-(float(r["after_ms"]) - float(r["before_ms"])), r["display_name"], r["obs_key"])
        )
        mat_savings.sort(
            key=lambda r: (-(float(r["before_ms"]) - float(r["after_ms"])), r["display_name"], r["obs_key"])
        )

        # Identify candidate band's slowest compile TU row (normalized identity fallback for comparison-only)
        cand_sc = a_view["slowest_compile"]
        slowest_cand: dict[str, Any] | None = None
        if cand_sc is not None:
            cand_ev_idx = cand_sc.get("event_idx")
            for enr in enriched_all:
                if cand_ev_idx is not None and enr.get("after_event_idx") == cand_ev_idx:
                    slowest_cand = enr
                    break
            if slowest_cand is None:
                sc_tgt = cand_sc.get("target") or ""
                sc_src = cand_sc.get("source_rel") or ""
                sc_out = cand_sc.get("norm_out") or ""
                sc_dur = float(cand_sc["dur_ms"])
                # Pass 1: exact normalized (target, source_rel) + matching duration
                for enr in enriched_all:
                    if enr["after_ms"] is None:
                        continue
                    e_tgt = enr.get("after_target") or enr.get("target") or ""
                    e_src = enr.get("after_source_rel") or enr.get("source_rel") or ""
                    e_out = enr.get("after_output") or ""
                    if (
                        e_src == sc_src
                        and e_tgt == sc_tgt
                        and (not sc_out or not e_out or e_out == sc_out)
                        and math.isclose(float(enr["after_ms"]), sc_dur, rel_tol=1e-9, abs_tol=1e-6)
                    ):
                        slowest_cand = enr
                        break
                # Pass 2: compatible target when one side omitted target
                if slowest_cand is None:
                    for enr in enriched_all:
                        if enr["after_ms"] is None:
                            continue
                        e_tgt = enr.get("after_target") or enr.get("target") or ""
                        e_src = enr.get("after_source_rel") or enr.get("source_rel") or ""
                        if (
                            e_src == sc_src
                            and (e_tgt == sc_tgt or not e_tgt or not sc_tgt)
                            and math.isclose(float(enr["after_ms"]), sc_dur, rel_tol=1e-9, abs_tol=1e-6)
                        ):
                            slowest_cand = enr
                            break
        slowest_cand_key = slowest_cand["obs_key"] if slowest_cand is not None else None

        # Select up to 7 rows: reserve slowest_cand + up to 3 regressions + up to 3 savings, then backfill
        selected_map: dict[str, dict[str, Any]] = {}
        if slowest_cand is not None:
            selected_map[slowest_cand["obs_key"]] = slowest_cand
        for r in mat_regressions[:3]:
            selected_map.setdefault(r["obs_key"], r)
        for s in mat_savings[:3]:
            selected_map.setdefault(s["obs_key"], s)

        matched_by_after_desc = sorted(
            (e for e in enriched_all if e.get("matched")),
            key=lambda r: (-(float(r["after_ms"]) if r["after_ms"] is not None else 0.0), r["display_name"], r["obs_key"]),
        )
        unmatched_by_dur_desc = sorted(
            (e for e in enriched_all if not e.get("matched")),
            key=lambda r: (
                -max(float(r["after_ms"]) if r["after_ms"] is not None else 0.0, float(r["before_ms"]) if r["before_ms"] is not None else 0.0),
                r["display_name"],
                r["obs_key"],
            ),
        )
        for backfill in (mat_regressions, mat_savings, matched_by_after_desc, unmatched_by_dur_desc):
            for item in backfill:
                if len(selected_map) >= 7:
                    break
                selected_map.setdefault(item["obs_key"], item)

        sel_regs = sorted(
            (r for r in selected_map.values() if r["state"] == "bad"),
            key=lambda r: (-(float(r["after_ms"]) - float(r["before_ms"])), r["display_name"], r["obs_key"]),
        )
        sel_savs = sorted(
            (r for r in selected_map.values() if r["state"] == "good"),
            key=lambda r: (-(float(r["before_ms"]) - float(r["after_ms"])), r["display_name"], r["obs_key"]),
        )
        sel_rest = sorted(
            (r for r in selected_map.values() if r["state"] not in ("bad", "good")),
            key=lambda r: (
                -max(float(r["after_ms"]) if r["after_ms"] is not None else 0.0, float(r["before_ms"]) if r["before_ms"] is not None else 0.0),
                r["display_name"],
                r["obs_key"],
            ),
        )
        displayed_rows = [*sel_regs, *sel_savs, *sel_rest][:7]
        displayed_keys = {r["obs_key"] for r in displayed_rows}
        omitted_regs = sum(1 for r in mat_regressions if r["obs_key"] not in displayed_keys)

        n_disp = max(1, len(displayed_rows))
        panel_b_h = 50.0 + 26.0 * n_disp + 10.0

        # Active-only legend: only series with positive displayed fills
        tu_leg_items: list[tuple[str, str]] = []
        if any(r["before_ms"] is not None and float(r["before_ms"]) > 0.0 for r in displayed_rows):
            tu_leg_items.append(("A" if diff_toolchains else "Before", c["slate"]))
        if any(r["after_ms"] is not None and float(r["after_ms"]) > 0.0 for r in displayed_rows):
            tu_leg_items.append(("B" if diff_toolchains else "After", c["blue"]))
        tu_leg = _layout_legend(tu_leg_items, inline_max_w=700.0, full_max_w=912.0, mono=False)

        parts.append('  <g data-role="panel" data-metric="tu-changes">')
        parts.append(
            f'    <rect x="20.000" y="{y_b:.3f}" width="940.000" height="{panel_b_h:.3f}" '
            f'rx="8.000" fill="{c["panel"]}" stroke="{c["border"]}" stroke-width="1"/>'
        )
        parts.append(
            f'    <text data-role="panel-title" x="34.000" y="{y_b + 23.0:.3f}" fill="{c["fg"]}" '
            f'font-family="{_SANS}" font-size="14" font-weight="600">Translation-unit changes</text>'
        )
        if tu_leg_items:
            parts.append(
                _render_legend(
                    tu_leg,
                    x_right=946.0,
                    inline_y=y_b + 23.0,
                    dedicated_y=y_b + 41.0,
                    c=c,
                )
            )

        tu_word = "TU" if matched_total_count == 1 else "TUs"
        sec_note = f"Material change \u22655% and \u22650.10s{_MIDDOT}{matched_total_count} matched {tu_word}"
        if omitted_regs > 0:
            sec_note += f"{_MIDDOT}{omitted_regs} more material regression{'s' if omitted_regs != 1 else ''}"
        parts.append(
            f'    <text x="34.000" y="{y_b + 42.0:.3f}" fill="{c["muted"]}" '
            f'font-family="{_MONO}" font-size="11">{_esc(_fit_mono(sec_note, 912.0, 11.0))}</text>'
        )

        ry = y_b + 50.0
        if displayed_rows:
            # Emit alternating zebra backgrounds BEFORE datum groups
            for idx in range(len(displayed_rows)):
                if idx % 2 == 1:
                    zy = ry + 26.0 * idx
                    parts.append(
                        f'    <rect x="28.000" y="{zy:.3f}" width="924.000" height="26.000" '
                        f'rx="3.000" fill="{c["panel_alt"]}"/>'
                    )

            tu_disp_map = _disambiguate_tu_labels(displayed_rows, enriched_all, max_chars=38)
            max_tu_ms = max(
                max(
                    float(r["before_ms"]) if r["before_ms"] is not None else 0.0,
                    float(r["after_ms"]) if r["after_ms"] is not None else 0.0,
                )
                for r in displayed_rows
            )

            for r_idx, row in enumerate(displayed_rows):
                b_ms = row["before_ms"]
                a_ms = row["after_ms"]
                st = row["state"]
                pct = row["pct"]
                dn = row["display_name"]
                obs_k = row["obs_key"]
                is_cand_slowest = slowest_cand_key is not None and obs_k == slowest_cand_key
                short_tu = tu_disp_map.get(obs_k, _fit_mono_chars(dn, 38, middle=True))

                pair_txt = _fmt_build_tu_pair(b_ms, a_ms)

                if st in ("missing", "same"):
                    d_txt = _EMDASH
                elif st == "new":
                    d_txt = "new"
                else:
                    d_txt = _fmt_pct_signed(pct)
                d_col = _state_text_color(st, c, neutral_good_bad=diff_toolchains)

                tt_bits = [dn]
                if b_ms is not None and a_ms is not None:
                    tt_bits.append(_fmt_tooltip_pair(b_ms, a_ms, "exact_ms", pct=pct, state=st))
                elif b_ms is None and a_ms is not None:
                    tt_bits.append(
                        f"Before unavailable{_MIDDOT}{_EMDASH} {_ARROW} {_fmt_tooltip_val(a_ms, 'exact_ms')}"
                    )
                elif b_ms is not None and a_ms is None:
                    tt_bits.append(
                        f"After unavailable{_MIDDOT}{_fmt_tooltip_val(b_ms, 'exact_ms')} {_ARROW} {_EMDASH}"
                    )
                else:
                    tt_bits.append("Duration unavailable on both sides")
                if is_cand_slowest:
                    tt_bits.append(f"Slowest TU in {'B' if diff_toolchains else 'After'}")

                parts.append(
                    f'    <g data-role="tu-row" data-state="{_esc(st)}"'
                    + (' data-slowest="true"' if is_cand_slowest else "")
                    + ">"
                )
                parts.append(f"      <title>{_esc(_MIDDOT.join(tt_bits))}</title>")
                if is_cand_slowest:
                    parts.append(
                        f'      <circle cx="36.000" cy="{ry + 13.0:.3f}" r="3.000" fill="{c["amber"]}"/>'
                    )
                parts.append(
                    f'      <text x="46.000" y="{ry + 17.0:.3f}" fill="{c["fg"]}" '
                    f'font-family="{_MONO}" font-size="12" font-weight="500">{_esc(short_tu)}</text>'
                )
                parts.append(
                    f'      <rect x="356.000" y="{ry + 6.0:.3f}" width="330.000" height="14.000" '
                    f'rx="2.500" fill="{c["track"]}"/>'
                )
                bw_b = (330.0 * float(b_ms) / max_tu_ms) if (b_ms is not None and float(b_ms) > 0.0 and max_tu_ms > 0.0) else 0.0
                bw_a = (330.0 * float(a_ms) / max_tu_ms) if (a_ms is not None and float(a_ms) > 0.0 and max_tu_ms > 0.0) else 0.0
                _render_paired_bars(
                    parts,
                    defs,
                    clip_id=f"build-tu-{r_idx}",
                    x=356.0,
                    y=ry + 6.0,
                    track_w=330.0,
                    top_w=bw_b,
                    bot_w=bw_a,
                    top_fill=c["slate"],
                    bot_fill=c["blue"],
                )
                parts.append(
                    f'      <text x="854.000" y="{ry + 17.0:.3f}" text-anchor="end" fill="{c["fg"]}" '
                    f'font-family="{_MONO}" font-size="12" font-weight="500">{_esc(pair_txt)}</text>'
                )
                parts.append(
                    f'      <text x="946.000" y="{ry + 17.0:.3f}" text-anchor="end" fill="{d_col}" '
                    f'font-family="{_MONO}" font-size="12" font-weight="600">{_esc(d_txt)}</text>'
                )
                parts.append("    </g>")
                ry += 26.0
        else:
            parts.append(
                f'    <text x="490.000" y="{ry + 17.0:.3f}" text-anchor="middle" fill="{c["muted"]}" '
                f'font-family="{_SANS}" font-size="12">No matched translation units available.</text>'
            )
        parts.append("  </g>")
    else:
        # Single-build mode: slowest compile TUs + optional Work by directory (>= 2 meaningful dirs)
        top_single = list(a_view["single_compile_rows"])
        dir_rows = list(a_view["dir_rows"])
        show_dirs = len(dir_rows) >= 2
        n_dir_grid = (len(dir_rows) + 1) // 2 if show_dirs else 0
        dir_sec_h = (36.0 + n_dir_grid * 26.0) if show_dirs else 0.0
        panel_b_h = 36.0 + max(1, len(top_single)) * 26.0 + 10.0 + dir_sec_h

        parts.append('  <g data-role="panel" data-metric="tu-single">')
        parts.append(
            f'    <rect x="20.000" y="{y_b:.3f}" width="940.000" height="{panel_b_h:.3f}" '
            f'rx="8.000" fill="{c["panel"]}" stroke="{c["border"]}" stroke-width="1"/>'
        )
        parts.append(
            f'    <text data-role="panel-title" x="34.000" y="{y_b + 23.0:.3f}" fill="{c["fg"]}" '
            f'font-family="{_SANS}" font-size="14" font-weight="600">Slowest translation units</text>'
        )

        ry = y_b + 36.0
        if top_single:
            for idx in range(len(top_single)):
                if idx % 2 == 1:
                    zy = ry + 26.0 * idx
                    parts.append(
                        f'    <rect x="28.000" y="{zy:.3f}" width="924.000" height="26.000" '
                        f'rx="3.000" fill="{c["panel_alt"]}"/>'
                    )
            tu_disp_map = _disambiguate_tu_labels(top_single, top_single, max_chars=38)
            max_tu_ms = max(float(r["dur_ms"]) for r in top_single)
            for idx, row in enumerate(top_single):
                d_ms = row["dur_ms"]
                pct_work = row["pct_total_cpu"]
                dn = row["display_name"]
                short_tu = tu_disp_map.get(row["obs_key"], _fit_mono_chars(dn, 38, middle=True))
                is_slowest_s = idx == 0 and float(d_ms) > 0.0
                bar_col = c["amber"] if is_slowest_s else c["blue"]
                pct_s = f"{pct_work:.1f}% Work" if pct_work is not None else f"{_EMDASH} Work"
                tt_str = f"{dn}{_MIDDOT}{_fmt_tooltip_val(d_ms, 'exact_ms')} ({pct_s})"

                parts.append('    <g data-role="tu-row" data-state="single">')
                parts.append(f"      <title>{_esc(tt_str)}</title>")
                if is_slowest_s:
                    parts.append(
                        f'      <circle cx="36.000" cy="{ry + 13.0:.3f}" r="3.000" fill="{c["amber"]}"/>'
                    )
                parts.append(
                    f'      <text x="46.000" y="{ry + 17.0:.3f}" fill="{c["fg"]}" '
                    f'font-family="{_MONO}" font-size="12" font-weight="500">{_esc(short_tu)}</text>'
                )
                parts.append(
                    f'      <rect x="356.000" y="{ry + 6.0:.3f}" width="390.000" height="14.000" '
                    f'rx="2.500" fill="{c["track"]}"/>'
                )
                if float(d_ms) > 0.0 and max_tu_ms > 0.0:
                    bw = 390.0 * float(d_ms) / max_tu_ms
                    parts.append(
                        f'      <rect x="356.000" y="{ry + 6.0:.3f}" width="{bw:.6f}" height="14.000" '
                        f'rx="{min(2.5, bw / 2.0, 7.0):.6f}" fill="{bar_col}"/>'
                    )
                single_val_txt = f"{_fmt_build_tu_ms(d_ms)}{_MIDDOT}{pct_s}"
                parts.append(
                    f'      <text x="946.000" y="{ry + 17.0:.3f}" text-anchor="end" fill="{c["fg"]}" '
                    f'font-family="{_MONO}" font-size="12" font-weight="500">'
                    f"{_esc(single_val_txt)}</text>"
                )
                parts.append("    </g>")
                ry += 26.0
        else:
            empty_single_msg = (
                "No valid compilation durations"
                if a_view["recorded_compile_count"] > 0
                else "No compilation jobs recorded"
            )
            parts.append(
                f'    <text x="34.000" y="{ry + 17.0:.3f}" fill="{c["muted"]}" '
                f'font-family="{_MONO}" font-size="11">{_esc(empty_single_msg)}</text>'
            )
            ry += 26.0

        if show_dirs:
            parts.append(
                f'    <line x1="34.000" y1="{ry + 6.0:.3f}" x2="946.000" y2="{ry + 6.0:.3f}" '
                f'stroke="{c["line"]}" stroke-width="1" stroke-opacity="0.8"/>'
            )
            parts.append(
                f'    <text data-role="section-heading" x="34.000" y="{ry + 26.0:.3f}" fill="{c["muted"]}" '
                f'font-family="{_SANS}" font-size="12" font-weight="600">Work by directory</text>'
            )
            ry += 36.0
            max_dir_ms = max(float(d["cpu_ms"]) for d in dir_rows)
            col_w = 448.0
            for idx, drow in enumerate(dir_rows):
                col_i = idx % 2
                row_i = idx // 2
                dx = 34.0 + col_i * (col_w + 16.0)
                dy = ry + row_i * 26.0
                d_ms = drow["cpu_ms"]
                d_pct = drow["pct_cpu"]
                d_cnt = drow["count"]
                d_name = drow["directory"]
                pct_part = f"{d_pct:.0f}%" if d_pct is not None else _EMDASH
                cnt_part = f" ({d_cnt})" if d_cnt is not None else ""
                tt_cnt = f", {d_cnt} {'job' if d_cnt == 1 else 'jobs'}" if d_cnt is not None else ""
                dir_ms_s = _fmt_tooltip_val(d_ms, "exact_ms")
                parts.append('    <g data-role="dir-row" data-state="single">')
                parts.append(
                    f"      <title>{_esc(f'{d_name}: {dir_ms_s} Work ({pct_part}{tt_cnt})')}</title>"
                )
                parts.append(
                    f'      <text x="{dx:.3f}" y="{dy + 17.0:.3f}" fill="{c["fg"]}" '
                    f'font-family="{_MONO}" font-size="11">{_esc(_fit_mono(d_name, 148.0, 11.0, middle=True))}</text>'
                )
                dbar_x = dx + 156.0
                dbar_w = 136.0
                parts.append(
                    f'      <rect x="{dbar_x:.3f}" y="{dy + 7.0:.3f}" width="{dbar_w:.3f}" '
                    f'height="12.000" rx="2.000" fill="{c["track"]}"/>'
                )
                if float(d_ms) > 0.0 and max_dir_ms > 0.0:
                    dbw = dbar_w * float(d_ms) / max_dir_ms
                    parts.append(
                        f'      <rect x="{dbar_x:.3f}" y="{dy + 7.0:.3f}" width="{dbw:.6f}" '
                        f'height="12.000" rx="{min(2.0, dbw / 2.0, 6.0):.6f}" fill="{c["cyan"]}"/>'
                    )
                dir_val_txt = f"{_fmt_build_s(float(d_ms) / 1000.0)}{_MIDDOT}{pct_part}{cnt_part}"
                parts.append(
                    f'      <text x="{dx + col_w:.3f}" y="{dy + 17.0:.3f}" text-anchor="end" '
                    f'fill="{c["muted"]}" font-family="{_MONO}" font-size="11">'
                    f"{_esc(dir_val_txt)}</text>"
                )
                parts.append("    </g>")
        parts.append("  </g>")

    total_h = y_b + panel_b_h + 16.0
    return _svg_shell(width, total_h, title, c, parts, defs=defs or None)
