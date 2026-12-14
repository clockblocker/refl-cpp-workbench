#!/usr/bin/env python3
"""Generate publication-grade benchmark PNG charts for reflect-cpp PR #335.

Reads the committed 30-round cyclic-interleaved JSON receipts in
``benchmarks/json-maxxing/results/`` and writes two high-DPI figures into
``benchmarks/json-maxxing/charts/``:

  - ``overall_perf.png``: Overall geomean speedup vs upstream/main (yyjson)
    and stephenberry/glaze (strict), paired with compile-time and .o footprint.
  - ``consumer_workflows.png``: Detailed per-workload speedups across all 22
    existing OSS consumer workloads and all 12 held-out potential-adopter PoCs.

Usage:
    python3 benchmarks/json-maxxing/plot_pr_charts.py
"""

from __future__ import annotations

import argparse
import json
import math
from collections import defaultdict
from pathlib import Path
from typing import Any

import matplotlib
matplotlib.use("Agg")
import matplotlib.gridspec as gridspec
import matplotlib.lines as mlines
import matplotlib.patches as mpatches
import matplotlib.pyplot as plt


# Visual palette (clean light card, colorblind-safe Okabe-Ito-inspired accents)
BG_FIG = "#FFFFFF"
BG_AX = "#FFFFFF"
BG_BAND = "#F1F5F9"
GRID_COLOR = "#E2E8F0"
SPINE_COLOR = "#CBD5E1"
TEXT_PRIMARY = "#0F172A"
TEXT_SECONDARY = "#475569"
TEXT_MUTED = "#64748B"

COLOR_DIRECT = "#2563EB"       # Royal blue — reflect-cpp Direct Engine / Read
COLOR_WRITE = "#0D9488"        # Teal/emerald — Write workloads
COLOR_GLAZE = "#F59E0B"        # Warm amber — Glaze (strict)
COLOR_MAIN = "#94A3B8"         # Cool slate — upstream/main (yyjson)
COLOR_POS_DELTA = "#059669"    # Emerald — win / faster / smaller
COLOR_NEG_DELTA = "#B45309"    # Muted amber-brown — slight overhead
COLOR_DIAMOND = "#0F172A"      # Obsidian — Glaze overlay marker on Chart 2
REF_LINE = "#64748B"


def configure_matplotlib() -> None:
    plt.rcParams.update({
        "font.family": "sans-serif",
        "font.sans-serif": ["DejaVu Sans"],
        "axes.edgecolor": SPINE_COLOR,
        "axes.linewidth": 0.8,
        "axes.facecolor": BG_AX,
        "figure.facecolor": BG_FIG,
        "savefig.facecolor": BG_FIG,
        "text.color": TEXT_PRIMARY,
        "axes.labelcolor": TEXT_PRIMARY,
        "xtick.color": TEXT_SECONDARY,
        "ytick.color": TEXT_PRIMARY,
        "axes.axisbelow": True,
    })


def load_json(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def geomean(values: list[float]) -> float:
    return math.exp(sum(math.log(v) for v in values) / len(values))


def count_wins(
    cases: list[dict[str, Any]],
    variant_a: str,
    variant_b: str,
    direction: str | None = None,
) -> tuple[int, int]:
    filtered = [c for c in cases if direction is None or c.get("direction") == direction]
    wins = sum(
        1 for c in filtered
        if c["variants"][variant_a]["med_us"] < c["variants"][variant_b]["med_us"]
    )
    return wins, len(filtered)


def clean_axes(ax: plt.Axes, keep_bottom: bool = True, keep_left: bool = True) -> None:
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.spines["bottom"].set_visible(keep_bottom)
    ax.spines["left"].set_visible(keep_left)
    if keep_bottom:
        ax.spines["bottom"].set_color(SPINE_COLOR)
    if keep_left:
        ax.spines["left"].set_color(SPINE_COLOR)


def add_card_border(fig: plt.Figure) -> None:
    rect = mpatches.Rectangle(
        (0.002, 0.002), 0.996, 0.996,
        transform=fig.transFigure,
        fill=False,
        edgecolor=GRID_COLOR,
        linewidth=1.2,
        zorder=100,
    )
    fig.add_artist(rect)


def place_paired_labels(
    fig: plt.Figure,
    pending: list[dict[str, Any]],
) -> None:
    """Place secondary styled text right after primary text using exact bbox geometry."""
    if not pending:
        return
    fig.canvas.draw()
    renderer = fig.canvas.get_renderer()
    for item in pending:
        ax = item["ax"]
        primary_artist = item["primary"]
        bbox = primary_artist.get_window_extent(renderer=renderer)
        inv = ax.transData.inverted()
        x_end, _ = inv.transform((bbox.x1 + item.get("gap_px", 6.0), bbox.y0))
        text_kwargs: dict[str, Any] = {
            "va": "center",
            "ha": "left",
            "fontsize": item["fontsize"],
            "fontweight": item.get("fontweight", "normal"),
            "color": item["color"],
            "zorder": item.get("zorder", 5),
        }
        if item.get("halo", False):
            text_kwargs["bbox"] = {
                "facecolor": BG_AX,
                "edgecolor": "none",
                "pad": 1.0,
            }
        ax.text(x_end, item["y"], item["text"], **text_kwargs)


def plot_overall_perf(
    main_40w: dict[str, Any],
    glaze_30w: dict[str, Any],
    glaze_30w_reuse: dict[str, Any] | None,
    glaze_21w: dict[str, Any],
    glaze_21w_reuse: dict[str, Any] | None,
    guinea_12w: dict[str, Any],
    out_path: Path,
) -> None:
    """Chart 1: Overall speedup vs main & Glaze + build time / .o footprint."""
    # Extract every plotted value directly from JSON receipts
    m40_all = main_40w["geomeans"]["All"]["V_json_max"]
    m40_r = main_40w["geomeans"]["Reads"]["V_json_max"]
    m40_w = main_40w["geomeans"]["Writes"]["V_json_max"]
    m40_cons = main_40w["geomeans"]["Real-Consumers"]["V_json_max"]
    n_cons = sum(1 for c in main_40w["cases"] if c.get("category") == "consumer")

    gp_all = guinea_12w["geomeans"]["V_json_max"]["all_vs_v0"]
    gp_r = guinea_12w["geomeans"]["V_json_max"]["read_vs_v0"]
    gp_w = guinea_12w["geomeans"]["V_json_max"]["write_vs_v0"]
    n_gp = len(guinea_12w["cases"])

    g30_all_d = glaze_30w["geomeans"]["All"]["V_json_max"]
    g30_all_g = glaze_30w["geomeans"]["All"]["Glaze_strict"]
    g30_all_margin = (1.0 / glaze_30w["geomeans_vs_v2"]["All"]["Glaze_strict"] - 1.0) * 100.0
    g30_wins, g30_total = count_wins(glaze_30w["cases"], "V_json_max", "Glaze_strict")

    g30r_src = glaze_30w_reuse if glaze_30w_reuse is not None else glaze_30w
    g30r_all_d = g30r_src["geomeans"]["All"]["V_json_max"]
    g30r_all_g = g30r_src["geomeans"]["All"]["Glaze_strict"]
    g30r_all_margin = (1.0 / g30r_src["geomeans_vs_v2"]["All"]["Glaze_strict"] - 1.0) * 100.0
    g30r_wins, g30r_total = count_wins(g30r_src["cases"], "V_json_max", "Glaze_strict")

    g21_all_d = glaze_21w["geomeans"]["All"]["V_json_max"]
    g21_all_g = glaze_21w["geomeans"]["All"]["Glaze_strict"]
    g21_all_margin = (1.0 / glaze_21w["geomeans_vs_v2"]["All"]["Glaze_strict"] - 1.0) * 100.0
    g21_wins, g21_total = count_wins(glaze_21w["cases"], "V_json_max", "Glaze_strict")

    g21r_src = glaze_21w_reuse if glaze_21w_reuse is not None else glaze_21w
    g21r_all_d = g21r_src["geomeans"]["All"]["V_json_max"]
    g21r_all_g = g21r_src["geomeans"]["All"]["Glaze_strict"]
    g21r_all_margin = (1.0 / g21r_src["geomeans_vs_v2"]["All"]["Glaze_strict"] - 1.0) * 100.0
    g21r_wins, g21r_total = count_wins(g21r_src["cases"], "V_json_max", "Glaze_strict")

    # Build metrics (exact seconds and MiB = bytes / 1024^2)
    b40_main_s = main_40w["build"]["V0_main"]["suite"]["total_compile_s"]
    b40_dir_s = main_40w["build"]["V_json_max"]["suite"]["total_compile_s"]
    b40_main_mib = main_40w["build"]["V0_main"]["suite"]["total_obj_bytes"] / (1024 * 1024)
    b40_dir_mib = main_40w["build"]["V_json_max"]["suite"]["total_obj_bytes"] / (1024 * 1024)
    b40_tus = len(main_40w["build"]["V0_main"]["suite"]["tus"])

    b21_glz_s = glaze_21w["build"]["Glaze_strict"]["suite"]["total_compile_s"]
    b21_dir_s = glaze_21w["build"]["V_json_max"]["suite"]["total_compile_s"]
    b21_glz_mib = glaze_21w["build"]["Glaze_strict"]["suite"]["total_obj_bytes"] / (1024 * 1024)
    b21_dir_mib = glaze_21w["build"]["V_json_max"]["suite"]["total_obj_bytes"] / (1024 * 1024)
    b21_tus = len(glaze_21w["build"]["Glaze_strict"]["suite"]["tus"])

    # Parity & host metadata from receipts
    n_40_exact = main_40w["golden_exact_matches"]
    n_40_total = len(main_40w["cases"])
    gp_parity_ok = guinea_12w["golden_parity"]
    rounds = main_40w["rounds"]
    core = main_40w["host"]["core"]

    # Figure layout
    fig = plt.figure(figsize=(13.8, 6.4), dpi=200)
    outer = gridspec.GridSpec(
        1, 2,
        width_ratios=[1.56, 1.0],
        wspace=0.25,
        left=0.180, right=0.975, top=0.775, bottom=0.115,
    )
    ax_left = fig.add_subplot(outer[0])
    right_gs = gridspec.GridSpecFromSubplotSpec(
        2, 1, subplot_spec=outer[1], hspace=0.54,
    )
    ax_rtop = fig.add_subplot(right_gs[0])
    ax_rbot = fig.add_subplot(right_gs[1])

    # Title & subtitle with clean breathing room above panels
    fig.text(
        0.024, 0.955,
        "An Alternative JSON Engine for yyjson — Overall Performance",
        fontsize=15.2, fontweight="bold", color=TEXT_PRIMARY, va="top",
    )
    parity_str = f"{n_40_exact}/{n_40_total} + {n_gp}/{n_gp}" if gp_parity_ok else f"{n_40_exact}/{n_40_total}"
    fig.text(
        0.024, 0.903,
        f"Clang 23.1.6 (-O3 -DNDEBUG, portable SSE2) · {rounds} cyclic rounds · core {core} · {parity_str} exact golden FNV-1a parity",
        fontsize=9.6, color=TEXT_SECONDARY, va="top",
    )

    pending_labels: list[dict[str, Any]] = []

    # ---- LEFT PANEL: Geomean speedup vs upstream/main ----
    rows = [
        {
            "label": f"{n_40_total}w Full Suite (all)",
            "direct": m40_all,
            "glaze": None,
            "sub": f"(R {m40_r:.2f}× / W {m40_w:.2f}×)",
            "sub_color": TEXT_SECONDARY,
            "sub_weight": "normal",
            "y": 0.0,
        },
        {
            "label": f"Real OSS Consumers ({n_cons}w)",
            "direct": m40_cons,
            "glaze": None,
            "sub": "(5 OSS projects, 0 regressions)",
            "sub_color": TEXT_SECONDARY,
            "sub_weight": "normal",
            "y": 0.96,
        },
        {
            "label": f"Held-Out Adopters ({n_gp}w)",
            "direct": gp_all,
            "glaze": None,
            "sub": f"(R {gp_r:.2f}× / W {gp_w:.2f}×)",
            "sub_color": TEXT_SECONDARY,
            "sub_weight": "normal",
            "y": 1.92,
        },
        {
            "label": f"{g30_total}w Cross-Lib (1-arg write)",
            "direct": g30_all_d,
            "glaze": g30_all_g,
            "sub": f"(+{g30_all_margin:.0f}% vs Glaze, {g30_wins}/{g30_total})",
            "sub_color": COLOR_POS_DELTA,
            "sub_weight": "bold",
            "y": 3.28,
        },
        {
            "label": f"{g30r_total}w Cross-Lib (reused buf)",
            "direct": g30r_all_d,
            "glaze": g30r_all_g,
            "sub": f"(+{g30r_all_margin:.0f}% vs Glaze, {g30r_wins}/{g30r_total})",
            "sub_color": COLOR_POS_DELTA,
            "sub_weight": "bold",
            "y": 4.38,
        },
        {
            "label": f"{g21_total}w In-Repo (1-arg write)",
            "direct": g21_all_d,
            "glaze": g21_all_g,
            "sub": f"(+{g21_all_margin:.0f}% vs Glaze, {g21_wins}/{g21_total})",
            "sub_color": COLOR_POS_DELTA,
            "sub_weight": "bold",
            "y": 5.48,
        },
        {
            "label": f"{g21r_total}w In-Repo (reused buf)",
            "direct": g21r_all_d,
            "glaze": g21r_all_g,
            "sub": f"(+{g21r_all_margin:.0f}% vs Glaze, {g21r_wins}/{g21r_total})",
            "sub_color": COLOR_POS_DELTA,
            "sub_weight": "bold",
            "y": 6.58,
        },
    ]

    ax_left.set_title(
        "Geomean Speedup vs upstream/main (higher is better)",
        fontsize=11.0, fontweight="bold", color=TEXT_PRIMARY, loc="left", pad=24,
    )
    ax_left.grid(axis="x", color=GRID_COLOR, linewidth=0.8, zorder=0)
    ax_left.axvline(1.0, color=REF_LINE, linestyle="--", linewidth=1.2, zorder=2)

    left_xmax = 5.65
    sep_y = 2.58
    ax_left.axhline(sep_y, color=SPINE_COLOR, linestyle=":", linewidth=1.0, zorder=1)
    ax_left.text(
        left_xmax - 0.08, sep_y - 0.08,
        "Cross-library comparisons vs Glaze (strict)",
        fontsize=8.0, color=TEXT_MUTED, ha="right", va="bottom", style="italic",
    )

    single_h = 0.48
    pair_h = 0.34
    pair_off = 0.19

    for r in rows:
        y = r["y"]
        if r["glaze"] is None:
            ax_left.barh(
                y, r["direct"], height=single_h,
                color=COLOR_DIRECT, edgecolor="none", zorder=3,
            )
            t = ax_left.text(
                r["direct"] + 0.08, y, f"{r['direct']:.2f}×",
                va="center", ha="left", fontsize=9.2, fontweight="bold",
                color=TEXT_PRIMARY, zorder=4,
            )
            pending_labels.append({
                "ax": ax_left, "primary": t, "y": y,
                "text": r["sub"], "fontsize": 8.6,
                "fontweight": r["sub_weight"], "color": r["sub_color"],
                "gap_px": 7.0,
            })
        else:
            ax_left.barh(
                y - pair_off, r["direct"], height=pair_h,
                color=COLOR_DIRECT, edgecolor="none", zorder=3,
            )
            ax_left.barh(
                y + pair_off, r["glaze"], height=pair_h,
                color=COLOR_GLAZE, edgecolor="none", zorder=3,
            )
            t = ax_left.text(
                r["direct"] + 0.08, y - pair_off, f"{r['direct']:.2f}×",
                va="center", ha="left", fontsize=9.0, fontweight="bold",
                color=TEXT_PRIMARY, zorder=4,
            )
            pending_labels.append({
                "ax": ax_left, "primary": t, "y": y - pair_off,
                "text": r["sub"], "fontsize": 8.4,
                "fontweight": r["sub_weight"], "color": r["sub_color"],
                "gap_px": 7.0,
            })
            ax_left.text(
                r["glaze"] + 0.08, y + pair_off, f"{r['glaze']:.2f}×",
                va="center", ha="left", fontsize=8.5, color=TEXT_SECONDARY, zorder=4,
            )

    ax_left.set_yticks([r["y"] for r in rows])
    ax_left.set_yticklabels([r["label"] for r in rows], fontsize=9.4, fontweight="medium")
    ax_left.tick_params(axis="y", length=0, pad=7)
    ax_left.set_xlim(0, left_xmax)
    ax_left.set_xticks([0, 1, 2, 3, 4, 5])
    ax_left.set_xticklabels(["0×", "1×\n(main)", "2×", "3×", "4×", "5×"], fontsize=8.8)
    ax_left.set_ylim(7.28, -0.60)
    clean_axes(ax_left, keep_bottom=True, keep_left=True)

    leg_handles = [
        mpatches.Patch(facecolor=COLOR_DIRECT, label="reflect-cpp Direct Engine"),
        mpatches.Patch(facecolor=COLOR_GLAZE, label="Glaze (strict)"),
        mlines.Line2D([], [], color=REF_LINE, linestyle="--", linewidth=1.2, label="upstream/main (1.0×)"),
    ]
    ax_left.legend(
        handles=leg_handles, loc="upper left", bbox_to_anchor=(-0.01, 1.078),
        ncol=3, frameon=False, fontsize=8.5, handlelength=1.4, columnspacing=1.2,
    )

    # ---- RIGHT PANELS: Build Time & .o Size Footprint ----
    def draw_build_subpanel(
        ax: plt.Axes,
        title: str,
        baseline_label: str,
        baseline_color: str,
        base_s: float,
        dir_s: float,
        base_mib: float,
        dir_mib: float,
        mib_fmt: str,
    ) -> None:
        s_pct = (dir_s / base_s) * 100.0
        s_delta = s_pct - 100.0
        m_pct = (dir_mib / base_mib) * 100.0
        m_delta = m_pct - 100.0

        ax.set_title(title, fontsize=10.2, fontweight="bold", color=TEXT_PRIMARY, loc="left", pad=20)
        ax.grid(axis="x", color=GRID_COLOR, linewidth=0.8, zorder=0)
        ax.axvline(100.0, color=REF_LINE, linestyle="--", linewidth=1.1, zorder=2)

        y_pos = [0.0, 1.15]
        h = 0.35
        off = 0.195
        halo_kw = {"facecolor": BG_AX, "edgecolor": "none", "pad": 1.0}

        # Compile time bars
        ax.barh(y_pos[0] - off, 100.0, height=h, color=baseline_color, zorder=3)
        ax.barh(y_pos[0] + off, s_pct, height=h, color=COLOR_DIRECT, zorder=3)
        ax.text(
            103.0, y_pos[0] - off, f"{base_s:.1f} s",
            va="center", ha="left", fontsize=8.7, color=TEXT_SECONDARY,
            bbox=halo_kw, zorder=5,
        )
        s_sign = "+" if s_delta >= 0 else "−"
        s_col = COLOR_POS_DELTA if s_delta < 0 else COLOR_NEG_DELTA
        s_delta_str = f"({s_sign}{abs(s_delta):.1f}%)" if abs(s_delta) < 10 else f"({s_sign}{abs(s_delta):.0f}%)"
        t_s = ax.text(
            s_pct + 3.0, y_pos[0] + off, f"{dir_s:.1f} s",
            va="center", ha="left", fontsize=8.9, fontweight="bold",
            color=TEXT_PRIMARY, bbox=halo_kw, zorder=5,
        )
        pending_labels.append({
            "ax": ax, "primary": t_s, "y": y_pos[0] + off,
            "text": s_delta_str, "fontsize": 8.6,
            "fontweight": "bold", "color": s_col,
            "gap_px": 7.0, "halo": True, "zorder": 5,
        })

        # .o size bars
        ax.barh(y_pos[1] - off, 100.0, height=h, color=baseline_color, zorder=3)
        ax.barh(y_pos[1] + off, m_pct, height=h, color=COLOR_DIRECT, zorder=3)
        ax.text(
            103.0, y_pos[1] - off, f"{base_mib:{mib_fmt}} MiB",
            va="center", ha="left", fontsize=8.7, color=TEXT_SECONDARY,
            bbox=halo_kw, zorder=5,
        )
        m_sign = "+" if m_delta >= 0 else "−"
        m_col = COLOR_POS_DELTA if m_delta < 0 else COLOR_NEG_DELTA
        m_delta_str = f"({m_sign}{abs(m_delta):.1f}%)" if abs(m_delta) < 10 else f"({m_sign}{abs(m_delta):.0f}%)"
        t_m = ax.text(
            m_pct + 3.0, y_pos[1] + off, f"{dir_mib:{mib_fmt}} MiB",
            va="center", ha="left", fontsize=8.9, fontweight="bold",
            color=TEXT_PRIMARY, bbox=halo_kw, zorder=5,
        )
        pending_labels.append({
            "ax": ax, "primary": t_m, "y": y_pos[1] + off,
            "text": m_delta_str, "fontsize": 8.6,
            "fontweight": "bold", "color": m_col,
            "gap_px": 7.0, "halo": True, "zorder": 5,
        })

        ax.set_yticks(y_pos)
        ax.set_yticklabels(["Compile\ntime", "Total .o\nsize"], fontsize=9.1, fontweight="medium")
        ax.tick_params(axis="y", length=0, pad=6)
        ax.set_xlim(0, 198)
        ax.set_xticks([0, 50, 100, 150])
        ax.set_xticklabels(["0%", "50%", "100%", "150%"], fontsize=8.5)
        ax.set_ylim(1.78, -0.60)
        clean_axes(ax, keep_bottom=True, keep_left=True)

        sub_leg = [
            mpatches.Patch(facecolor=baseline_color, label=baseline_label),
            mpatches.Patch(facecolor=COLOR_DIRECT, label="Direct Engine"),
        ]
        ax.legend(
            handles=sub_leg, loc="upper left", bbox_to_anchor=(-0.02, 1.16),
            ncol=2, frameon=False, fontsize=8.3, handlelength=1.2, columnspacing=1.1,
        )

    draw_build_subpanel(
        ax=ax_rtop,
        title=f"Build Footprint: {n_40_total}w Suite ({b40_tus} TUs)",
        baseline_label="main (yyjson)",
        baseline_color=COLOR_MAIN,
        base_s=b40_main_s,
        dir_s=b40_dir_s,
        base_mib=b40_main_mib,
        dir_mib=b40_dir_mib,
        mib_fmt=".1f",
    )

    draw_build_subpanel(
        ax=ax_rbot,
        title=f"Build Footprint: {g21_total}w In-Repo ({b21_tus} TUs)",
        baseline_label="Glaze (strict)",
        baseline_color=COLOR_GLAZE,
        base_s=b21_glz_s,
        dir_s=b21_dir_s,
        base_mib=b21_glz_mib,
        dir_mib=b21_dir_mib,
        mib_fmt=".2f",
    )
    ax_rbot.set_xlabel(
        "Relative to baseline (lower is better, --compile-jobs 1)",
        fontsize=8.5, color=TEXT_SECONDARY, labelpad=7,
    )

    place_paired_labels(fig, pending_labels)
    add_card_border(fig)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, dpi=200)
    plt.close(fig)


def plot_consumer_workflows(
    main_40w: dict[str, Any],
    glaze_30w: dict[str, Any],
    guinea_12w: dict[str, Any],
    out_path: Path,
    fanuc_probe: dict[str, Any] | None = None,
) -> None:
    """Chart 2: Detailed consumer workflow speedups (22 OSS + 12 held-out PoCs)."""
    # Glaze strict speedup map (excluding fanuc_rmi_probe_miss which rejects unknown keys at ~72x)
    glaze_map: dict[str, float] = {}
    for c in glaze_30w["cases"]:
        if c["name"] == "fanuc_rmi_probe_miss":
            continue
        if "Glaze_strict" in c["variants"]:
            glaze_map[c["name"]] = c["variants"]["Glaze_strict"]["speedup_vs_v0"]

    project_display = {
        "holoscan": "holoscan-sdk",
        "moqx": "moqx",
        "slang": "slang-server",
        "fanuc": "fanuc-libs",
        "wolf": "wolf",
        "obs-websocket": "obs-websocket",
        "transmission": "transmission",
        "solidity": "solidity",
        "osmium-tool": "osmium-tool",
    }

    def group_cases(
        cases: list[dict[str, Any]],
        geomean_lookup: dict[str, float] | None = None,
    ):
        by_proj: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for c in cases:
            by_proj[c["consumer"]].append(c)

        groups = []
        for proj, items in by_proj.items():
            if geomean_lookup is not None and f"Consumer:{proj}" in geomean_lookup:
                gm = geomean_lookup[f"Consumer:{proj}"]
            else:
                gm = geomean([it["variants"]["V_json_max"]["speedup_vs_v0"] for it in items])
            items_sorted = sorted(
                items,
                key=lambda it: it["variants"]["V_json_max"]["speedup_vs_v0"],
                reverse=True,
            )
            groups.append((proj, project_display.get(proj, proj), gm, items_sorted))
        groups.sort(key=lambda g: g[2], reverse=True)
        return groups

    oss_cases = [c for c in main_40w["cases"] if c.get("category") == "consumer"]
    oss_gm_lookup = {
        k: v["V_json_max"] for k, v in main_40w["geomeans"].items() if k.startswith("Consumer:")
    }
    oss_groups = group_cases(oss_cases, oss_gm_lookup)
    gp_groups = group_cases(guinea_12w["cases"])

    oss_overall_gm = main_40w["geomeans"]["Real-Consumers"]["V_json_max"]
    gp_overall_gm = guinea_12w["geomeans"]["V_json_max"]["all_vs_v0"]

    # Retrieve exact footnote values from JSON
    fanuc_miss_x = next(
        c["variants"]["V_json_max"]["speedup_vs_v0"]
        for c in oss_cases if c["name"] == "fanuc_rmi_probe_miss"
    )
    trans_write_x = next(
        c["variants"]["V_json_max"]["speedup_vs_v0"]
        for c in guinea_12w["cases"] if c["name"] == "transmission_torrent_get_write"
    )

    def build_panel_layout(groups):
        entries = []
        y = 0.0
        for g_idx, (_proj_key, disp_name, gm, items) in enumerate(groups):
            if g_idx > 0:
                y += 0.40
            entries.append({
                "kind": "header",
                "y": y,
                "title": disp_name,
                "gm": gm,
                "count": len(items),
            })
            y += 0.90
            for it in items:
                entries.append({"kind": "bar", "y": y, "case": it})
                y += 0.94
        return entries, y - 0.94

    oss_entries, oss_ymax = build_panel_layout(oss_groups)
    gp_entries, gp_ymax = build_panel_layout(gp_groups)

    top_span = oss_ymax + 1.15
    bot_span = gp_ymax + 1.15

    fig = plt.figure(figsize=(13.4, 14.2), dpi=200)
    gs = gridspec.GridSpec(
        2, 1,
        height_ratios=[top_span, bot_span],
        hspace=0.145,
        left=0.236, right=0.972, top=0.875, bottom=0.092,
    )
    ax_top = fig.add_subplot(gs[0])
    ax_bot = fig.add_subplot(gs[1], sharex=ax_top)

    # Main figure title & subtitle
    fig.text(
        0.024, 0.975,
        "Consumer & Potential-Adopter Workflows — Speedup vs upstream/main (yyjson)",
        fontsize=14.8, fontweight="bold", color=TEXT_PRIMARY, va="top",
    )
    fig.text(
        0.024, 0.948,
        (
            f"All {len(oss_cases)} existing OSS consumer workloads (geomean {oss_overall_gm:.2f}×) + "
            f"all {len(guinea_12w['cases'])} held-out potential-adopter PoCs (geomean {gp_overall_gm:.2f}×) · 30 rounds · 0 regressions"
        ),
        fontsize=9.4, color=TEXT_SECONDARY, va="top",
    )

    legend_handles = [
        mpatches.Patch(facecolor=COLOR_DIRECT, label="Direct Engine — Read"),
        mpatches.Patch(facecolor=COLOR_WRITE, label="Direct Engine — Write"),
        mlines.Line2D(
            [], [], color="none", marker="D", markersize=6.8,
            markerfacecolor=COLOR_DIAMOND, markeredgecolor="#FFFFFF", markeredgewidth=1.0,
            label="Glaze (strict, reused buf) speedup vs main (where run)",
        ),
        mlines.Line2D(
            [], [], color=REF_LINE, linestyle="--", linewidth=1.2,
            label="upstream/main (yyjson, 1.0×)",
        ),
    ]
    fig.legend(
        handles=legend_handles, loc="upper left", bbox_to_anchor=(0.020, 0.925),
        ncol=4, frameon=False, fontsize=8.9, handlelength=1.5, columnspacing=1.5,
    )

    xmax = 16.8
    pending_labels: list[dict[str, Any]] = []

    def render_panel(
        ax: plt.Axes,
        panel_title: str,
        entries: list[dict[str, Any]],
        ymax: float,
        show_glaze: bool,
        show_xlabel: bool,
    ) -> None:
        ax.set_title(
            panel_title,
            fontsize=10.8, fontweight="bold", color=TEXT_PRIMARY, loc="left", pad=9,
        )
        ax.grid(axis="x", color=GRID_COLOR, linewidth=0.75, zorder=0)
        ax.axvline(1.0, color=REF_LINE, linestyle="--", linewidth=1.2, zorder=2)

        yticks = []
        ylabels = []

        for ent in entries:
            y = ent["y"]
            if ent["kind"] == "header":
                ax.axhspan(y - 0.39, y + 0.37, facecolor=BG_BAND, edgecolor="none", zorder=3)
                ax.text(
                    0.16, y - 0.01,
                    ent["title"],
                    va="center", ha="left", fontsize=9.4, fontweight="bold",
                    color=TEXT_PRIMARY, zorder=4,
                )
                ax.text(
                    xmax - 0.18, y - 0.01,
                    f"geomean {ent['gm']:.2f}×  ({ent['count']}w)",
                    va="center", ha="right", fontsize=8.8, fontweight="bold",
                    color=COLOR_DIRECT, zorder=4,
                )
            else:
                c = ent["case"]
                name = c["name"]
                direction = c["direction"]
                vjm = c["variants"]["V_json_max"]
                speedup = vjm["speedup_vs_v0"]
                mb_s = vjm["med_mb_s"]

                bar_color = COLOR_DIRECT if direction == "read" else COLOR_WRITE
                ax.barh(y, speedup, height=0.65, color=bar_color, edgecolor="none", zorder=3)

                marker_x = None
                if show_glaze and name in glaze_map:
                    marker_x = glaze_map[name]
                    ax.scatter(
                        [marker_x], [y],
                        marker="D", s=44,
                        facecolor=COLOR_DIAMOND, edgecolor="#FFFFFF", linewidth=1.05,
                        zorder=5,
                    )

                suffix = ""
                if name == "fanuc_rmi_probe_miss":
                    suffix = "†"
                elif name == "transmission_torrent_get_write":
                    suffix = "*"

                yticks.append(y)
                ylabels.append(f"{name}{suffix}")

                text_x = max(speedup, marker_x if marker_x is not None else 0.0) + 0.16
                if marker_x is not None and marker_x > speedup:
                    text_x = marker_x + 0.25

                t = ax.text(
                    text_x, y,
                    f"{speedup:.2f}×{suffix}",
                    va="center", ha="left", fontsize=8.7, fontweight="bold",
                    color=TEXT_PRIMARY, zorder=4,
                )
                pending_labels.append({
                    "ax": ax, "primary": t, "y": y,
                    "text": f"({mb_s:,.0f} MB/s)",
                    "fontsize": 8.4, "fontweight": "normal", "color": TEXT_SECONDARY,
                    "gap_px": 6.0, "zorder": 4,
                })

        ax.set_yticks(yticks)
        ax.set_yticklabels(ylabels, fontsize=8.9, color=TEXT_PRIMARY)
        ax.tick_params(axis="y", length=0, pad=6)
        ax.set_xlim(0, xmax)
        ax.set_xticks([0, 1, 2, 4, 6, 8, 10, 12, 14])
        ax.set_xticklabels(["0×", "1×", "2×", "4×", "6×", "8×", "10×", "12×", "14×"], fontsize=8.8)
        ax.set_ylim(ymax + 0.65, -0.52)
        clean_axes(ax, keep_bottom=True, keep_left=True)

        if show_xlabel:
            ax.set_xlabel(
                "Speedup vs upstream/main (yyjson = 1.0×, linear scale; higher is better)",
                fontsize=9.3, fontweight="medium", color=TEXT_SECONDARY, labelpad=7,
            )
        else:
            ax.tick_params(axis="x", labelbottom=True, labelsize=8.6)

    render_panel(
        ax=ax_top,
        panel_title=f"Existing OSS Consumers — {len(oss_cases)} workloads (geomean {oss_overall_gm:.2f}× vs main)",
        entries=oss_entries,
        ymax=oss_ymax,
        show_glaze=True,
        show_xlabel=False,
    )
    render_panel(
        ax=ax_bot,
        panel_title=f"Held-Out Potential Adopters (PoCs) — {len(guinea_12w['cases'])} workloads (geomean {gp_overall_gm:.2f}× vs main)",
        entries=gp_entries,
        ymax=gp_ymax,
        show_glaze=False,
        show_xlabel=True,
    )

    if fanuc_probe is not None and "results" in fanuc_probe:
        fp_res = fanuc_probe["results"]
        ff_entry = fp_res.get("V_json_max:no_extra_fields_fail_fast", fp_res.get("V_json_max:no_extra_fields"))
        v0_ne_entry = fp_res.get("V0_main:no_extra_fields")
        glz_entry = fp_res.get("Glaze_strict:strict")
        ff_x = ff_entry["speedup_vs_v0"]
        ff_us = ff_entry["med_us"]
        glz_us = glz_entry["med_us"]
        vs_ne_str = (
            f"; {v0_ne_entry['med_us'] / ff_us:.1f}× vs main NoExtraFields"
            if v0_ne_entry is not None
            else ""
        )
        probe_note = (
            f"opt-in rfl::NoExtraFields+FailFast runs in {ff_us:.2f} us ({ff_x:.2f}× vs main FailFast{vs_ne_str}; "
            f"Glaze strict {glz_us:.2f} us omitted — rejects unknown keys at byte ~11)."
        )
    else:
        probe_note = (
            "opt-in rfl::NoExtraFields+FailFast rejects unknown keys zero-DOM (Glaze strict marker omitted on this row)."
        )
    footnote = (
        f"*transmission_torrent_get_write: {trans_write_x:.2f}× vs main (V0_main crosses glibc 128 KiB M_MMAP_THRESHOLD).   "
        f"†fanuc_rmi_probe_miss: default rfl::json::read ignores unknown keys ({fanuc_miss_x:.2f}× vs main);\n"
        f"{probe_note}"
    )
    fig.text(
        0.024, 0.015,
        footnote,
        fontsize=8.1, color=TEXT_MUTED, va="bottom", ha="left", linespacing=1.38,
    )

    place_paired_labels(fig, pending_labels)
    add_card_border(fig)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, dpi=200)
    plt.close(fig)


def main() -> None:
    script_dir = Path(__file__).resolve().parent
    parser = argparse.ArgumentParser(description="Generate PR benchmark charts from JSON receipts.")
    parser.add_argument(
        "--results-dir",
        type=Path,
        default=script_dir / "results",
        help="Directory containing the 4 JSON receipt files.",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=script_dir / "charts",
        help="Output directory for generated PNG charts.",
    )
    args = parser.parse_args()

    configure_matplotlib()

    main_40w = load_json(args.results_dir / "main_40w_30r.json")
    glaze_30w = load_json(args.results_dir / "glaze_main30_30r.json")
    glaze_30w_reuse_p = args.results_dir / "glaze_main30_reuse_30r.json"
    glaze_30w_reuse = load_json(glaze_30w_reuse_p) if glaze_30w_reuse_p.exists() else None
    glaze_21w = load_json(args.results_dir / "glaze_inrepo21_30r.json")
    glaze_21w_reuse_p = args.results_dir / "glaze_inrepo21_reuse_30r.json"
    glaze_21w_reuse = load_json(glaze_21w_reuse_p) if glaze_21w_reuse_p.exists() else None
    guinea_12w = load_json(args.results_dir / "guinea_pigs_12w_30r.json")
    fanuc_probe_path = args.results_dir / "fanuc_probe_miss_30r.json"
    fanuc_probe = load_json(fanuc_probe_path) if fanuc_probe_path.exists() else None

    out_overall = args.out_dir / "overall_perf.png"
    out_consumers = args.out_dir / "consumer_workflows.png"

    plot_overall_perf(
        main_40w, glaze_30w, glaze_30w_reuse, glaze_21w, glaze_21w_reuse, guinea_12w, out_overall
    )
    plot_consumer_workflows(
        main_40w,
        glaze_30w_reuse if glaze_30w_reuse is not None else glaze_30w,
        guinea_12w,
        out_consumers,
        fanuc_probe,
    )

    print(f"Wrote {out_overall}")
    print(f"Wrote {out_consumers}")


if __name__ == "__main__":
    main()
