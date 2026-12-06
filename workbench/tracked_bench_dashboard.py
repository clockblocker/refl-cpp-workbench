"""Deterministic HTML and dark/light SVG benchmark dashboard generation for tracked-bench."""

from __future__ import annotations

import html
from dataclasses import dataclass
from typing import Any

DEFAULT_WORKBENCH_RAW_BASE = (
    "https://raw.githubusercontent.com/clockblocker/refl-cpp-workbench/main"
)


@dataclass(frozen=True)
class DashboardKpi:
    label: str
    value: str
    sub1: str
    sub2: str
    positive: bool = True


@dataclass(frozen=True)
class DashboardTuRow:
    consumer: str
    tu: str
    wall_a: float
    wall_b: float
    wall_delta_pct: float
    rss_delta_pct: float | None
    obj_delta_pct: float | None


@dataclass(frozen=True)
class DashboardBuildRow:
    consumer: str
    wall_a: float
    wall_b: float
    wall_delta_pct: float
    rss_delta_pct: float | None
    obj_delta_pct: float | None


@dataclass(frozen=True)
class DashboardRuntimeRow:
    title: str
    val_a: float
    val_b: float
    unit: str
    delta_pct: float
    higher_is_better: bool
    decimals: int


@dataclass(frozen=True)
class DashboardModel:
    platform_id: str
    platform_label: str
    machine_short: str
    compiler_short: str
    build_type: str
    date: str
    base_sha8: str
    cand_sha8: str
    cand_label: str
    pass_count: int
    total_consumers: int
    total_tests: int
    kpis: tuple[DashboardKpi, ...]
    tu_rows: tuple[DashboardTuRow, ...]
    build_rows: tuple[DashboardBuildRow, ...]
    runtime_rows: tuple[DashboardRuntimeRow, ...]
    footer_left: str
    footer_right: str


def dashboard_asset_filenames(platform_id: str) -> tuple[str, str, str]:
    """Return deterministic filenames (html, dark_svg, light_svg) for a platform."""
    slug = platform_id.strip().lower()
    return (
        f"tracked-bench-{slug}.html",
        f"tracked-bench-{slug}-dark.svg",
        f"tracked-bench-{slug}-light.svg",
    )


def render_pr_header_picture_block(
    platform_id: str,
    *,
    platform_label: str,
    base_sha8: str,
    cand_sha8: str,
    raw_base_url: str = DEFAULT_WORKBENCH_RAW_BASE,
) -> list[str]:
    """Render a GitHub dark/light adaptive <picture> block for queue/pr-header.md (zero bare #N)."""
    _, dark_svg, light_svg = dashboard_asset_filenames(platform_id)
    base = raw_base_url.rstrip("/")
    dark_url = f"{base}/queue/assets/{dark_svg}"
    light_url = f"{base}/queue/assets/{light_svg}"
    alt = (
        f"Tracked A/B benchmark summary ({platform_label}: "
        f"main {base_sha8} vs upstream-queue {cand_sha8})"
    )
    return [
        "<picture>",
        f'  <source media="(prefers-color-scheme: dark)" srcset="{dark_url}">',
        f'  <source media="(prefers-color-scheme: light)" srcset="{light_url}">',
        f'  <img alt="{html.escape(alt, quote=True)}" src="{dark_url}" width="728">',
        "</picture>",
    ]


def _fmt_pct(val: float | None, *, decimals: int = 1) -> str:
    if val is None:
        return "n/a"
    if abs(val) < (0.05 if decimals == 1 else 0.5):
        return f"0.{'0' * decimals}%" if decimals > 0 else "0%"
    sign = "+" if val > 0 else ""
    return f"{sign}{val:.{decimals}f}%"


def _fmt_bytes_pair(a_bytes: int, b_bytes: int) -> str:
    if max(a_bytes, b_bytes) >= 1024 * 1024:
        return f"{a_bytes / (1024.0 * 1024.0):.2f} → {b_bytes / (1024.0 * 1024.0):.2f} MiB"
    return f"{a_bytes / 1024.0:.0f} → {b_bytes / 1024.0:.0f} KiB"


def _fmt_rt_val(val: float, unit: str, decimals: int) -> str:
    if decimals == 0:
        return f"{val:,.0f} {unit}"
    return f"{val:,.{decimals}f} {unit}"


def _extract_runtime_metric(
    consumers: dict[str, Any], metric_key: str
) -> tuple[float, float, float] | None:
    for c in consumers.values():
        inter = c.get("interleaved")
        if isinstance(inter, dict):
            rb = inter.get("runtime_benchmarks") or {}
            if isinstance(rb, dict):
                for group in rb.values():
                    if not isinstance(group, dict):
                        continue
                    entry = group.get(metric_key)
                    if isinstance(entry, dict) and "A" in entry and "B" in entry:
                        med_a = entry["A"].get("median")
                        med_b = entry["B"].get("median")
                        delta = entry["B"].get("delta_vs_first_pct")
                        if med_a is not None and med_b is not None:
                            fa, fb = float(med_a), float(med_b)
                            dp = (
                                float(delta)
                                if delta is not None
                                else (((fb - fa) / fa) * 100.0 if fa else 0.0)
                            )
                            return (fa, fb, dp)
    return None


def _short_machine_label(machine: dict[str, Any]) -> str:
    cpu = str(machine.get("cpu_brand") or "").strip()
    if cpu:
        return cpu
    return str(machine.get("platform_label") or machine.get("platform_id") or "Host")


def _short_compiler_display(tc: dict[str, Any]) -> str:
    raw = str(tc.get("compiler_short") or tc.get("compiler") or "").strip()
    if raw.startswith("AppleClang "):
        major = raw.split()[1].split(".")[0]
        return f"AppleClang {major}"
    parts = raw.split()
    if len(parts) >= 2:
        return f"{parts[0]} {parts[1].split('.')[0]}"
    return raw or "C++"


def extract_dashboard_model(payload: dict[str, Any]) -> DashboardModel:
    """Deterministically extract structured metrics from a tracked-bench payload."""
    prov = payload["provenance"]
    machine = prov["machine"]
    tc = prov["toolchain"]
    consumers = payload.get("consumers") or {}

    base_sha8 = str(prov.get("base_short_sha") or prov.get("base_sha") or "main")[:8]
    cand_sha8 = str(prov.get("candidate_short_sha") or prov.get("candidate_sha") or "cand")[:8]
    queue_info = prov.get("queue") or {}
    active_items = queue_info.get("active_items")
    cand_label = (
        f"upstream-queue ({cand_sha8}, {active_items} PRs)"
        if active_items
        else f"upstream-queue ({cand_sha8})"
    )

    # 1. Cold clean build rows
    build_rows: list[DashboardBuildRow] = []
    pass_count = 0
    total_tests = 0
    reused_count = 0
    golden_mismatches = 0
    rfl_lib_entries: list[tuple[float, int, int]] = []

    for name, c in consumers.items():
        if not c.get("has_failure") and str(c.get("status_b", "")).startswith("PASS"):
            pass_count += 1
        if c.get("baseline_source") == "reused":
            reused_count += 1
        golden_mismatches += len(c.get("golden_mismatches") or [])

        rb = c.get("b") or {}
        ra = c.get("a") or {}
        total_tests += int(rb.get("tests_passed") or 0)

        d = c.get("deltas") or {}
        wa = float(ra.get("build_sec") or 0.0)
        wb = float(rb.get("build_sec") or 0.0)
        w_pct = (
            float(d["build_sec_pct"])
            if d.get("build_sec_pct") is not None
            else (((wb - wa) / wa) * 100.0 if wa > 0 else 0.0)
        )
        rss_pct = float(d["peak_rss_pct"]) if d.get("peak_rss_pct") is not None else None
        obj_pct = (
            float(d["object_total_bytes_pct"])
            if d.get("object_total_bytes_pct") is not None
            else None
        )
        build_rows.append(
            DashboardBuildRow(
                consumer=name,
                wall_a=wa,
                wall_b=wb,
                wall_delta_pct=w_pct,
                rss_delta_pct=rss_pct,
                obj_delta_pct=obj_pct,
            )
        )

        bsizes_pct = d.get("binary_sizes_pct") or {}
        a_bins = ra.get("binary_sizes") or {}
        b_bins = rb.get("binary_sizes") or {}
        if isinstance(bsizes_pct, dict) and bsizes_pct.get("reflectcpp") is not None:
            rfl_lib_entries.append(
                (
                    float(bsizes_pct["reflectcpp"]),
                    int(a_bins.get("reflectcpp") or 0),
                    int(b_bins.get("reflectcpp") or 0),
                )
            )

    build_rows.sort(key=lambda r: (r.wall_delta_pct, r.consumer))

    # 2. Surgical single-TU rows
    tu_rows: list[DashboardTuRow] = []
    reps: int | None = None
    for name, c in consumers.items():
        inter = c.get("interleaved")
        if not isinstance(inter, dict):
            continue
        cur_reps = (inter.get("meta") or {}).get("repeats") or inter.get("repeats")
        if cur_reps is not None and reps is None:
            reps = int(cur_reps)
        for entry in inter.get("surgical_tus") or []:
            tu_name = str(entry.get("tu") or "").strip()
            va = (entry.get("variants") or {}).get("A")
            vb = (entry.get("variants") or {}).get("B")
            if not tu_name or not (
                isinstance(va, dict) and va.get("ok") and isinstance(vb, dict) and vb.get("ok")
            ):
                continue
            wa = float(va["wall_sec"]["median"])
            wb = float(vb["wall_sec"]["median"])
            wd = (
                float(vb["wall_delta_vs_first_pct"])
                if vb.get("wall_delta_vs_first_pct") is not None
                else (((wb - wa) / wa) * 100.0 if wa > 0 else 0.0)
            )
            rd = (
                float(vb["rss_delta_vs_first_pct"])
                if vb.get("rss_delta_vs_first_pct") is not None
                else None
            )
            od = (
                float(vb["object_delta_vs_first_pct"])
                if vb.get("object_delta_vs_first_pct") is not None
                else None
            )
            tu_rows.append(
                DashboardTuRow(
                    consumer=name,
                    tu=tu_name,
                    wall_a=wa,
                    wall_b=wb,
                    wall_delta_pct=wd,
                    rss_delta_pct=rd,
                    obj_delta_pct=od,
                )
            )

    tu_rows.sort(key=lambda r: (r.wall_delta_pct, r.consumer, r.tu))

    # 3. Runtime benchmark rows (deterministic priority order)
    runtime_specs = (
        ("citm_write_mb_s", "citm_write (MB/s, higher ↑)", "MB/s", True, 0),
        ("json_write_us", "json_write latency (µs, lower ↓)", "µs", False, 2),
        ("citm_read_mb_s", "citm_read (MB/s, higher ↑)", "MB/s", True, 0),
    )
    runtime_rows: list[DashboardRuntimeRow] = []
    for key, title, unit, higher_is_better, dec in runtime_specs:
        m = _extract_runtime_metric(consumers, key)
        if m is not None:
            runtime_rows.append(
                DashboardRuntimeRow(
                    title=title,
                    val_a=m[0],
                    val_b=m[1],
                    unit=unit,
                    delta_pct=m[2],
                    higher_is_better=higher_is_better,
                    decimals=dec,
                )
            )

    # 4. Top KPI strip (up to 4 high-signal tiles)
    kpis: list[DashboardKpi] = []
    by_consumer = {r.consumer: r for r in build_rows}
    used_consumers: set[str] = set()

    # Tile 1: reflect-cpp-self build (or best overall cold build)
    t1 = by_consumer.get("reflect-cpp-self") or (build_rows[0] if build_rows else None)
    if t1 is not None:
        used_consumers.add(t1.consumer)
        sub2_parts: list[str] = []
        if t1.obj_delta_pct is not None:
            sub2_parts.append(f".o {_fmt_pct(t1.obj_delta_pct)}")
        if t1.rss_delta_pct is not None:
            sub2_parts.append(f"RSS {_fmt_pct(t1.rss_delta_pct, decimals=0)}")
        kpis.append(
            DashboardKpi(
                label=f"{t1.consumer} Build",
                value=_fmt_pct(t1.wall_delta_pct),
                sub1=f"{t1.wall_a:.1f} → {t1.wall_b:.1f} s",
                sub2=" · ".join(sub2_parts) or "cold clean",
                positive=t1.wall_delta_pct <= 0.0,
            )
        )

    # Tile 2: Best surgical TU (compile_stress_wide.cpp preferred when tied/best)
    if tu_rows:
        best_tu = tu_rows[0]
        sub2_parts = []
        if best_tu.obj_delta_pct is not None:
            sub2_parts.append(f".o {_fmt_pct(best_tu.obj_delta_pct)}")
        if best_tu.rss_delta_pct is not None:
            sub2_parts.append(f"RSS {_fmt_pct(best_tu.rss_delta_pct, decimals=0)}")
        kpis.append(
            DashboardKpi(
                label=best_tu.tu.removesuffix(".cpp"),
                value=_fmt_pct(best_tu.wall_delta_pct),
                sub1=f"{best_tu.wall_a:.2f} → {best_tu.wall_b:.2f} s",
                sub2=" · ".join(sub2_parts) or best_tu.consumer,
                positive=best_tu.wall_delta_pct <= 0.0,
            )
        )

    # Tile 3: citm_write JSON throughput (or json_write latency)
    citm_w = _extract_runtime_metric(consumers, "citm_write_mb_s")
    citm_w_ms = _extract_runtime_metric(consumers, "citm_write_ms")
    if citm_w is not None:
        sub2 = (
            f"{citm_w_ms[0]:.3f} → {citm_w_ms[1]:.3f} ms"
            if citm_w_ms is not None
            else "JSON serialize"
        )
        kpis.append(
            DashboardKpi(
                label="citm_write JSON",
                value=_fmt_pct(citm_w[2]),
                sub1=f"{citm_w[0]:,.0f} → {citm_w[1]:,.0f} MB/s",
                sub2=sub2,
                positive=citm_w[2] >= 0.0,
            )
        )
    elif runtime_rows:
        rt0 = runtime_rows[0]
        kpis.append(
            DashboardKpi(
                label=rt0.title.split(" (")[0],
                value=_fmt_pct(rt0.delta_pct),
                sub1=f"{_fmt_rt_val(rt0.val_a, rt0.unit, rt0.decimals)} → {_fmt_rt_val(rt0.val_b, rt0.unit, rt0.decimals)}",
                sub2="JSON runtime",
                positive=(rt0.delta_pct >= 0.0 if rt0.higher_is_better else rt0.delta_pct <= 0.0),
            )
        )

    # Tile 4: Largest real-world OSS consumer (prefer slang-server, else heaviest remaining build)
    t4 = by_consumer.get("slang-server")
    if t4 is None:
        rem = [r for r in build_rows if r.consumer not in used_consumers and r.consumer != "synthetic"]
        if not rem:
            rem = [r for r in build_rows if r.consumer not in used_consumers]
        if rem:
            t4 = max(rem, key=lambda r: r.wall_a)
    if t4 is not None:
        saved_sec = t4.wall_b - t4.wall_a
        val_str = f"{saved_sec:+.1f} s" if abs(saved_sec) >= 5.0 else _fmt_pct(t4.wall_delta_pct)
        sub2_parts = []
        if t4.rss_delta_pct is not None:
            sub2_parts.append(f"RSS {_fmt_pct(t4.rss_delta_pct)}")
        if t4.obj_delta_pct is not None:
            sub2_parts.append(f".o {_fmt_pct(t4.obj_delta_pct)}")
        kpis.append(
            DashboardKpi(
                label=f"{t4.consumer} Build",
                value=val_str,
                sub1=f"{t4.wall_a:.1f} → {t4.wall_b:.1f} s",
                sub2=" · ".join(sub2_parts) or "cold clean",
                positive=t4.wall_delta_pct <= 0.0,
            )
        )

    # 5. Footer strings
    left_bits: list[str] = []
    if rfl_lib_entries:
        best_lib = min(rfl_lib_entries, key=lambda x: x[0])
        if best_lib[1] > 0 and best_lib[2] > 0:
            left_bits.append(
                f"libreflectcpp.a: {_fmt_bytes_pair(best_lib[1], best_lib[2])} ({_fmt_pct(best_lib[0])})"
            )
        else:
            left_bits.append(f"libreflectcpp.a: {_fmt_pct(best_lib[0])}")
    if golden_mismatches == 0:
        left_bits.append("exact golden & schema FNV-1a parity")
    else:
        left_bits.append(f"{golden_mismatches} golden mismatch(es)")
    footer_left = " · ".join(left_bits)

    n_cons = len(consumers)
    if reused_count == n_cons and n_cons > 0:
        footer_right = f"Baseline A reused {reused_count}/{n_cons} (non-interleaved timing)"
    elif reused_count > 0:
        footer_right = f"Baseline A reused {reused_count}/{n_cons} (mixed timing)"
    elif reps is not None:
        footer_right = f"N={reps} interleaved · {prov.get('date', '')}"
    else:
        footer_right = str(prov.get("date") or "")

    return DashboardModel(
        platform_id=str(machine.get("platform_id") or "host"),
        platform_label=str(machine.get("platform_label") or "Host"),
        machine_short=_short_machine_label(machine),
        compiler_short=_short_compiler_display(tc),
        build_type=str(tc.get("build_type") or "Release"),
        date=str(prov.get("date") or ""),
        base_sha8=base_sha8,
        cand_sha8=cand_sha8,
        cand_label=cand_label,
        pass_count=pass_count,
        total_consumers=n_cons,
        total_tests=total_tests,
        kpis=tuple(kpis),
        tu_rows=tuple(tu_rows),
        build_rows=tuple(build_rows),
        runtime_rows=tuple(runtime_rows),
        footer_left=footer_left,
        footer_right=footer_right,
    )


def _is_rt_good(row: DashboardRuntimeRow) -> bool | None:
    if abs(row.delta_pct) < 3.0:
        return None
    return row.delta_pct > 0.0 if row.higher_is_better else row.delta_pct < 0.0


def render_dashboard_html(payload: dict[str, Any]) -> str:
    """Render a deterministic, self-contained 2-series HTML dashboard (no Prior Queue)."""
    m = extract_dashboard_model(payload)
    esc = html.escape

    kpi_cards: list[str] = []
    for k in m.kpis:
        val_cls = "kpi-val" if k.positive else "kpi-val warn"
        kpi_cards.append(
            "    <div class=\"card kpi\">\n"
            f"      <div class=\"kpi-label\">{esc(k.label)}</div>\n"
            f"      <div class=\"{val_cls}\">{esc(k.value)}</div>\n"
            f"      <div class=\"kpi-sub\">{esc(k.sub1)}</div>\n"
            f"      <div class=\"kpi-sub\">{esc(k.sub2)}</div>\n"
            "    </div>"
        )
    kpis_html = ""
    if kpi_cards:
        cols = min(4, len(kpi_cards))
        kpis_html = (
            f"  <div class=\"kpis\" style=\"grid-template-columns: repeat({cols}, minmax(0, 1fr));\">\n"
            + "\n".join(kpi_cards)
            + "\n  </div>\n"
        )

    tu_html = ""
    if m.tu_rows:
        rows_markup: list[str] = []
        base_pct = 68.0
        for r in m.tu_rows:
            ratio = (r.wall_b / r.wall_a) if r.wall_a > 0 else 1.0
            b_pct = max(2.0, min(80.0, base_pct * ratio))
            sub_bits = [r.consumer]
            if r.obj_delta_pct is not None:
                sub_bits.append(f".o {_fmt_pct(r.obj_delta_pct)}")
            badge_cls = "badge" if r.wall_delta_pct <= -2.0 else "badge muted"
            rows_markup.append(
                "      <div class=\"tu-row\">\n"
                f"        <div class=\"tu-name\">{esc(r.tu)}<span>{esc(' · '.join(sub_bits))}</span></div>\n"
                "        <div class=\"bars\">\n"
                f"          <div class=\"bar-track\"><div class=\"bar-fill c-base\" style=\"width:{base_pct:.1f}%\"></div>"
                f"<span class=\"bar-num\">{r.wall_a:.2f} s</span></div>\n"
                f"          <div class=\"bar-track\"><div class=\"bar-fill c-new\" style=\"width:{b_pct:.1f}%\"></div>"
                f"<span class=\"bar-num strong\">{r.wall_b:.2f} s</span></div>\n"
                "        </div>\n"
                f"        <div class=\"{badge_cls}\">{esc(_fmt_pct(r.wall_delta_pct))}</div>\n"
                "      </div>"
            )
        tu_html = (
            "  <div class=\"card\">\n"
            "    <div class=\"section-head\">\n"
            "      <div class=\"section-title\">Surgical Single-TU Compile Time (normalized to main = 100%, lower is better)</div>\n"
            f"      <div class=\"section-note\">{esc(m.machine_short)} · {esc(m.compiler_short)} {esc(m.build_type)}</div>\n"
            "    </div>\n"
            "    <div class=\"legend\">\n"
            f"      <span class=\"legend-item\"><span class=\"swatch c-base\"></span>main ({esc(m.base_sha8)})</span>\n"
            f"      <span class=\"legend-item\"><span class=\"swatch c-new\"></span>{esc(m.cand_label)}</span>\n"
            "    </div>\n"
            "    <div class=\"tu-list\">\n"
            + "\n".join(rows_markup)
            + "\n    </div>\n"
            "  </div>\n"
        )

    # Bottom-left table: Cold Clean Builds vs main
    build_trs: list[str] = []
    for r in m.build_rows:
        w_cls = "pos" if r.wall_delta_pct <= -2.0 else "muted"
        rss_cls = "pos" if (r.rss_delta_pct is not None and r.rss_delta_pct <= -2.0) else "muted"
        obj_cls = "pos" if (r.obj_delta_pct is not None and r.obj_delta_pct <= -2.0) else "muted"
        build_trs.append(
            "          <tr>\n"
            f"            <td class=\"name\">{esc(r.consumer)}</td>\n"
            f"            <td class=\"r {w_cls}\">{esc(_fmt_pct(r.wall_delta_pct))}</td>\n"
            f"            <td class=\"r {rss_cls}\">{esc(_fmt_pct(r.rss_delta_pct))}</td>\n"
            f"            <td class=\"r {obj_cls}\">{esc(_fmt_pct(r.obj_delta_pct))}</td>\n"
            "          </tr>"
        )
    tests_note = (
        f"{m.pass_count}/{m.total_consumers} PASS · {m.total_tests:,} tests"
        if m.total_tests > 0
        else f"{m.pass_count}/{m.total_consumers} PASS"
    )
    builds_card = (
        "    <div class=\"card\">\n"
        "      <div class=\"section-head\">\n"
        "        <div class=\"section-title\">Cold Clean Builds vs main</div>\n"
        f"        <div class=\"section-note\">{esc(tests_note)}</div>\n"
        "      </div>\n"
        "      <table class=\"tbl\">\n"
        "        <thead>\n"
        "          <tr>\n"
        "            <th>Consumer</th>\n"
        "            <th class=\"r\">Wall</th>\n"
        "            <th class=\"r\">RSS</th>\n"
        "            <th class=\"r\">.o Size</th>\n"
        "          </tr>\n"
        "        </thead>\n"
        "        <tbody>\n"
        + "\n".join(build_trs)
        + "\n        </tbody>\n"
        "      </table>\n"
        "    </div>"
    )

    # Bottom-right card: JSON Runtime Performance (when present)
    rt_card = ""
    if m.runtime_rows:
        rt_items: list[str] = []
        for r in m.runtime_rows:
            vmax = max(r.val_a, r.val_b, 1e-9)
            a_pct = max(4.0, (r.val_a / vmax) * 68.0)
            b_pct = max(4.0, (r.val_b / vmax) * 68.0)
            good = _is_rt_good(r)
            d_cls = "pos" if good is True else ("warn" if good is False else "muted")
            rt_items.append(
                "        <div class=\"rt-item\">\n"
                "          <div class=\"rt-head\">\n"
                f"            <span class=\"rt-title\">{esc(r.title)}</span>\n"
                f"            <span class=\"rt-delta {d_cls}\">{esc(_fmt_pct(r.delta_pct))}</span>\n"
                "          </div>\n"
                "          <div class=\"bars\">\n"
                f"            <div class=\"bar-track\"><div class=\"bar-fill c-base\" style=\"width:{a_pct:.1f}%\"></div>"
                f"<span class=\"bar-num\">{esc(_fmt_rt_val(r.val_a, r.unit, r.decimals))}</span></div>\n"
                f"            <div class=\"bar-track\"><div class=\"bar-fill c-new\" style=\"width:{b_pct:.1f}%\"></div>"
                f"<span class=\"bar-num strong\">{esc(_fmt_rt_val(r.val_b, r.unit, r.decimals))}</span></div>\n"
                "          </div>\n"
                "        </div>"
            )
        rt_card = (
            "    <div class=\"card\">\n"
            "      <div class=\"section-head\">\n"
            "        <div class=\"section-title\">JSON Runtime Performance</div>\n"
            f"        <div class=\"section-note\">main vs {esc(m.cand_sha8)}</div>\n"
            "      </div>\n"
            "      <div class=\"rt-grid\">\n"
            + "\n".join(rt_items)
            + "\n      </div>\n"
            "    </div>"
        )

    if rt_card:
        bottom_html = f"  <div class=\"two-col\">\n{builds_card}\n\n{rt_card}\n  </div>\n"
    else:
        bottom_html = f"{builds_card}\n"

    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<style>
  :root {{
    --_fg: var(--foreground, #e6edf3);
    --_muted: var(--muted-foreground, #8b949e);
    --_card: var(--card, #161b22);
    --_border: var(--border, #30363d);
    --_accent: var(--chart-2, var(--success, #2dd4bf));
    --_warn: var(--warning, #f59e0b);
    --_radius: var(--radius, 10px);
  }}
  @media (prefers-color-scheme: light) {{
    :root {{
      --_fg: var(--foreground, #1f2328);
      --_muted: var(--muted-foreground, #57606a);
      --_card: var(--card, #f6f8fa);
      --_border: var(--border, #d0d7de);
      --_accent: var(--chart-2, var(--success, #0d9488));
    }}
  }}
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{
    font-family: var(--font-sans, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif);
    color: var(--_fg);
    font-size: 13px;
    line-height: 1.4;
  }}
  .wrap {{
    display: flex;
    flex-direction: column;
    gap: 12px;
    width: 100%;
  }}
  .kpis {{
    display: grid;
    grid-template-columns: repeat(4, minmax(0, 1fr));
    gap: 10px;
  }}
  @media (max-width: 560px) {{
    .kpis {{ grid-template-columns: repeat(2, minmax(0, 1fr)) !important; }}
  }}
  .card {{
    background: var(--_card);
    border: 1px solid var(--_border);
    border-radius: var(--_radius);
    padding: 16px;
  }}
  .kpi {{
    display: flex;
    flex-direction: column;
    gap: 3px;
  }}
  .kpi-label {{
    font-size: 11px;
    color: var(--_muted);
    font-weight: 500;
  }}
  .kpi-val {{
    font-family: var(--font-mono, ui-monospace, SFMono-Regular, monospace);
    font-size: 22px;
    font-weight: 700;
    color: var(--_accent);
    letter-spacing: -0.02em;
    line-height: 1.2;
  }}
  .kpi-val.warn {{ color: var(--_warn); }}
  .kpi-sub {{
    font-family: var(--font-mono, ui-monospace, SFMono-Regular, monospace);
    font-size: 10.5px;
    color: var(--_muted);
    white-space: nowrap;
  }}
  .section-head {{
    display: flex;
    flex-wrap: wrap;
    align-items: baseline;
    justify-content: space-between;
    gap: 6px;
    margin-bottom: 11px;
  }}
  .section-title {{
    font-size: 13px;
    font-weight: 600;
    color: var(--_fg);
  }}
  .section-note {{
    font-size: 11px;
    color: var(--_muted);
    white-space: nowrap;
  }}
  .legend {{
    display: flex;
    flex-wrap: wrap;
    gap: 14px;
    font-size: 11px;
    color: var(--_muted);
    margin-bottom: 12px;
  }}
  .legend-item {{
    display: inline-flex;
    align-items: center;
    gap: 6px;
  }}
  .swatch {{
    width: 10px;
    height: 10px;
    border-radius: 3px;
    display: inline-block;
    flex-shrink: 0;
  }}
  .tu-list {{
    display: flex;
    flex-direction: column;
    gap: 10px;
  }}
  .tu-row {{
    display: grid;
    grid-template-columns: 168px minmax(0, 1fr) 58px;
    align-items: center;
    gap: 10px;
  }}
  @media (max-width: 520px) {{
    .tu-row {{
      grid-template-columns: minmax(0, 1fr) 54px;
      gap: 4px 8px;
    }}
    .tu-name {{ grid-column: 1 / -1; }}
  }}
  .tu-name {{
    font-family: var(--font-mono, ui-monospace, SFMono-Regular, monospace);
    font-size: 11.5px;
    color: var(--_fg);
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }}
  .tu-name span {{
    display: block;
    font-family: var(--font-sans, sans-serif);
    font-size: 10.5px;
    color: var(--_muted);
  }}
  .bars {{
    display: flex;
    flex-direction: column;
    gap: 4px;
  }}
  .bar-track {{
    display: flex;
    align-items: center;
    gap: 6px;
    height: 11px;
  }}
  .bar-fill {{
    height: 9px;
    border-radius: 3px;
    min-width: 4px;
  }}
  .bar-num {{
    font-family: var(--font-mono, ui-monospace, SFMono-Regular, monospace);
    font-size: 10.5px;
    color: var(--_muted);
    white-space: nowrap;
  }}
  .bar-num.strong {{
    color: var(--_fg);
    font-weight: 600;
  }}
  .badge {{
    font-family: var(--font-mono, ui-monospace, SFMono-Regular, monospace);
    font-size: 11.5px;
    font-weight: 700;
    text-align: right;
    color: var(--_accent);
    white-space: nowrap;
  }}
  .badge.muted {{ color: var(--_muted); }}
  .two-col {{
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 12px;
  }}
  @media (max-width: 600px) {{
    .two-col {{ grid-template-columns: 1fr; }}
  }}
  .tbl {{
    width: 100%;
    border-collapse: collapse;
    font-size: 11.5px;
  }}
  .tbl th {{
    text-align: left;
    font-weight: 600;
    font-size: 10.5px;
    color: var(--_muted);
    padding: 0 4px 8px 0;
    border-bottom: 1px solid var(--_border);
  }}
  .tbl th.r, .tbl td.r {{ text-align: right; padding-right: 0; padding-left: 6px; }}
  .tbl td {{
    padding: 8px 4px 8px 0;
    border-bottom: 1px solid var(--_border);
    font-family: var(--font-mono, ui-monospace, SFMono-Regular, monospace);
  }}
  .tbl tr:last-child td {{ border-bottom: none; padding-bottom: 0; }}
  .tbl td.name {{
    font-weight: 600;
    color: var(--_fg);
  }}
  .pos {{ color: var(--_accent); font-weight: 600; }}
  .warn {{ color: var(--_warn); font-weight: 600; }}
  .muted {{ color: var(--_muted); }}
  .rt-grid {{
    display: flex;
    flex-direction: column;
    gap: 12px;
  }}
  .rt-item {{
    display: flex;
    flex-direction: column;
    gap: 5px;
  }}
  .rt-head {{
    display: flex;
    justify-content: space-between;
    align-items: baseline;
    gap: 8px;
  }}
  .rt-title {{
    font-family: var(--font-mono, ui-monospace, SFMono-Regular, monospace);
    font-size: 11.5px;
    font-weight: 600;
    color: var(--_fg);
  }}
  .rt-delta {{
    font-family: var(--font-mono, ui-monospace, SFMono-Regular, monospace);
    font-size: 11.5px;
    font-weight: 700;
  }}
  .c-base {{ background: var(--_muted); opacity: 0.45; }}
  .c-new  {{ background: var(--_accent); }}
  .foot {{
    font-size: 11px;
    color: var(--_muted);
    display: flex;
    justify-content: space-between;
    flex-wrap: wrap;
    gap: 6px;
    padding: 0 2px;
  }}
</style>
</head>
<body>
<div class="wrap">
{kpis_html}{tu_html}{bottom_html}  <div class="foot">
    <span>{esc(m.footer_left)}</span>
    <span>{esc(m.footer_right)}</span>
  </div>
</div>
</body>
</html>
"""


_SVG_THEMES: dict[str, dict[str, str]] = {
    "dark": {
        "bg": "#0d1117",
        "card": "#161b22",
        "border": "#30363d",
        "row_sep": "#21262d",
        "fg": "#e6edf3",
        "muted": "#8b949e",
        "base_bar": "#484f58",
        "accent": "#2dd4bf",
        "warn": "#f59e0b",
    },
    "light": {
        "bg": "#ffffff",
        "card": "#f6f8fa",
        "border": "#d0d7de",
        "row_sep": "#e5e9ef",
        "fg": "#1f2328",
        "muted": "#57606a",
        "base_bar": "#adb5bd",
        "accent": "#0d9488",
        "warn": "#d97706",
    },
}


def render_dashboard_svg(payload: dict[str, Any], *, theme: str = "dark") -> str:
    """Render a deterministic, pure-vector SVG dashboard (dark or light) matching the HTML layout."""
    if theme not in _SVG_THEMES:
        raise ValueError(f"Unsupported SVG theme {theme!r}; expected 'dark' or 'light'.")
    c = _SVG_THEMES[theme]
    m = extract_dashboard_model(payload)
    esc = html.escape

    width = 728
    pad = 12
    inner_w = width - 2 * pad
    gap = 12
    y = pad
    parts: list[str] = []

    sans = "-apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif"
    mono = "ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace"

    # 1. KPI strip
    if m.kpis:
        n_k = len(m.kpis)
        k_gap = 10
        k_w = (inner_w - k_gap * (n_k - 1)) / n_k
        k_h = 104
        for idx, k in enumerate(m.kpis):
            kx = pad + idx * (k_w + k_gap)
            val_col = c["accent"] if k.positive else c["warn"]
            parts.append(
                f'  <rect x="{kx:.1f}" y="{y}" width="{k_w:.1f}" height="{k_h}" rx="10" '
                f'fill="{c["card"]}" stroke="{c["border"]}" stroke-width="1"/>'
            )
            parts.append(
                f'  <text x="{kx + 16:.1f}" y="{y + 26}" fill="{c["muted"]}" '
                f'font-family="{sans}" font-size="11" font-weight="500">{esc(k.label)}</text>'
            )
            parts.append(
                f'  <text x="{kx + 16:.1f}" y="{y + 55}" fill="{val_col}" '
                f'font-family="{mono}" font-size="22" font-weight="700">{esc(k.value)}</text>'
            )
            parts.append(
                f'  <text x="{kx + 16:.1f}" y="{y + 75}" fill="{c["muted"]}" '
                f'font-family="{mono}" font-size="10.5">{esc(k.sub1)}</text>'
            )
            parts.append(
                f'  <text x="{kx + 16:.1f}" y="{y + 91}" fill="{c["muted"]}" '
                f'font-family="{mono}" font-size="10.5">{esc(k.sub2)}</text>'
            )
        y += k_h + gap

    # 2. Surgical Single-TU Compile Time card (2-series: main vs upstream-queue)
    if m.tu_rows:
        row_h = 38
        tu_card_h = 74 + len(m.tu_rows) * row_h + 10
        parts.append(
            f'  <rect x="{pad}" y="{y}" width="{inner_w}" height="{tu_card_h}" rx="10" '
            f'fill="{c["card"]}" stroke="{c["border"]}" stroke-width="1"/>'
        )
        parts.append(
            f'  <text x="{pad + 16}" y="{y + 28}" fill="{c["fg"]}" '
            f'font-family="{sans}" font-size="13" font-weight="600">'
            "Surgical Single-TU Compile Time (normalized to main = 100%, lower is better)</text>"
        )
        parts.append(
            f'  <text x="{width - pad - 16}" y="{y + 28}" text-anchor="end" fill="{c["muted"]}" '
            f'font-family="{sans}" font-size="11">'
            f"{esc(m.machine_short)} · {esc(m.compiler_short)} {esc(m.build_type)}</text>"
        )
        # Legend (2 items)
        ly = y + 45
        lx = pad + 16
        parts.append(
            f'  <rect x="{lx}" y="{ly}" width="10" height="10" rx="3" fill="{c["base_bar"]}"/>'
        )
        base_lbl = f"main ({m.base_sha8})"
        parts.append(
            f'  <text x="{lx + 16}" y="{ly + 9}" fill="{c["muted"]}" '
            f'font-family="{sans}" font-size="11">{esc(base_lbl)}</text>'
        )
        lx2 = lx + 16 + len(base_lbl) * 6.5 + 18
        parts.append(
            f'  <rect x="{lx2:.1f}" y="{ly}" width="10" height="10" rx="3" fill="{c["accent"]}"/>'
        )
        parts.append(
            f'  <text x="{lx2 + 16:.1f}" y="{ly + 9}" fill="{c["muted"]}" '
            f'font-family="{sans}" font-size="11">{esc(m.cand_label)}</text>'
        )

        bar_x = pad + 190
        bar_max_w = 334.0
        ry = y + 76
        for r in m.tu_rows:
            sub_bits = [r.consumer]
            if r.obj_delta_pct is not None:
                sub_bits.append(f".o {_fmt_pct(r.obj_delta_pct)}")
            parts.append(
                f'  <text x="{pad + 16}" y="{ry + 10}" fill="{c["fg"]}" '
                f'font-family="{mono}" font-size="11.5">{esc(r.tu)}</text>'
            )
            parts.append(
                f'  <text x="{pad + 16}" y="{ry + 24}" fill="{c["muted"]}" '
                f'font-family="{sans}" font-size="10.5">{esc(" · ".join(sub_bits))}</text>'
            )
            # Base bar (100%)
            w_base = bar_max_w
            ratio = (r.wall_b / r.wall_a) if r.wall_a > 0 else 1.0
            w_cand = max(6.0, min(bar_max_w * 1.15, bar_max_w * ratio))
            parts.append(
                f'  <rect x="{bar_x}" y="{ry + 1}" width="{w_base:.1f}" height="9" rx="3" fill="{c["base_bar"]}"/>'
            )
            parts.append(
                f'  <text x="{bar_x + w_base + 7:.1f}" y="{ry + 9}" fill="{c["muted"]}" '
                f'font-family="{mono}" font-size="10.5">{r.wall_a:.2f} s</text>'
            )
            parts.append(
                f'  <rect x="{bar_x}" y="{ry + 15}" width="{w_cand:.1f}" height="9" rx="3" fill="{c["accent"]}"/>'
            )
            parts.append(
                f'  <text x="{bar_x + w_cand + 7:.1f}" y="{ry + 23}" fill="{c["fg"]}" '
                f'font-family="{mono}" font-size="10.5" font-weight="600">{r.wall_b:.2f} s</text>'
            )
            b_col = c["accent"] if r.wall_delta_pct <= -2.0 else c["muted"]
            parts.append(
                f'  <text x="{width - pad - 16}" y="{ry + 17}" text-anchor="end" fill="{b_col}" '
                f'font-family="{mono}" font-size="11.5" font-weight="700">{esc(_fmt_pct(r.wall_delta_pct))}</text>'
            )
            ry += row_h
        y += tu_card_h + gap

    # 3. Bottom two-column section (Cold Clean Builds + JSON Runtime Performance)
    has_rt = bool(m.runtime_rows)
    col_w = (inner_w - gap) / 2.0 if has_rt else float(inner_w)
    left_h = 68 + max(1, len(m.build_rows)) * 31 + 8
    right_h = (56 + len(m.runtime_rows) * 56 + 6) if has_rt else 0
    bot_h = max(left_h, right_h)

    # Left card: Cold Clean Builds vs main
    parts.append(
        f'  <rect x="{pad}" y="{y}" width="{col_w:.1f}" height="{bot_h}" rx="10" '
        f'fill="{c["card"]}" stroke="{c["border"]}" stroke-width="1"/>'
    )
    parts.append(
        f'  <text x="{pad + 16}" y="{y + 28}" fill="{c["fg"]}" '
        f'font-family="{sans}" font-size="13" font-weight="600">Cold Clean Builds vs main</text>'
    )
    tests_note = (
        f"{m.pass_count}/{m.total_consumers} PASS · {m.total_tests:,} tests"
        if m.total_tests > 0
        else f"{m.pass_count}/{m.total_consumers} PASS"
    )
    parts.append(
        f'  <text x="{pad + col_w - 16:.1f}" y="{y + 28}" text-anchor="end" fill="{c["muted"]}" '
        f'font-family="{sans}" font-size="10.5">{esc(tests_note)}</text>'
    )
    # Table header
    ty = y + 52
    x_name = pad + 16
    x_obj = pad + col_w - 16
    x_rss = x_obj - 64
    x_wall = x_rss - 64
    parts.append(
        f'  <text x="{x_name}" y="{ty}" fill="{c["muted"]}" font-family="{sans}" font-size="10.5" font-weight="600">Consumer</text>'
    )
    parts.append(
        f'  <text x="{x_wall:.1f}" y="{ty}" text-anchor="end" fill="{c["muted"]}" font-family="{sans}" font-size="10.5" font-weight="600">Wall</text>'
    )
    parts.append(
        f'  <text x="{x_rss:.1f}" y="{ty}" text-anchor="end" fill="{c["muted"]}" font-family="{sans}" font-size="10.5" font-weight="600">RSS</text>'
    )
    parts.append(
        f'  <text x="{x_obj:.1f}" y="{ty}" text-anchor="end" fill="{c["muted"]}" font-family="{sans}" font-size="10.5" font-weight="600">.o Size</text>'
    )
    parts.append(
        f'  <line x1="{x_name}" y1="{ty + 8}" x2="{x_obj:.1f}" y2="{ty + 8}" stroke="{c["border"]}" stroke-width="1"/>'
    )
    ry = ty + 29
    for idx, r in enumerate(m.build_rows):
        w_col = c["accent"] if r.wall_delta_pct <= -2.0 else c["muted"]
        rss_col = c["accent"] if (r.rss_delta_pct is not None and r.rss_delta_pct <= -2.0) else c["muted"]
        obj_col = c["accent"] if (r.obj_delta_pct is not None and r.obj_delta_pct <= -2.0) else c["muted"]
        parts.append(
            f'  <text x="{x_name}" y="{ry}" fill="{c["fg"]}" font-family="{mono}" font-size="11.5" font-weight="600">{esc(r.consumer)}</text>'
        )
        parts.append(
            f'  <text x="{x_wall:.1f}" y="{ry}" text-anchor="end" fill="{w_col}" font-family="{mono}" font-size="11.5" font-weight="600">{esc(_fmt_pct(r.wall_delta_pct))}</text>'
        )
        parts.append(
            f'  <text x="{x_rss:.1f}" y="{ry}" text-anchor="end" fill="{rss_col}" font-family="{mono}" font-size="11.5" font-weight="600">{esc(_fmt_pct(r.rss_delta_pct))}</text>'
        )
        parts.append(
            f'  <text x="{x_obj:.1f}" y="{ry}" text-anchor="end" fill="{obj_col}" font-family="{mono}" font-size="11.5" font-weight="600">{esc(_fmt_pct(r.obj_delta_pct))}</text>'
        )
        if idx + 1 < len(m.build_rows):
            parts.append(
                f'  <line x1="{x_name}" y1="{ry + 10}" x2="{x_obj:.1f}" y2="{ry + 10}" stroke="{c["row_sep"]}" stroke-width="1"/>'
            )
        ry += 31

    # Right card: JSON Runtime Performance
    if has_rt:
        rx = pad + col_w + gap
        parts.append(
            f'  <rect x="{rx:.1f}" y="{y}" width="{col_w:.1f}" height="{bot_h}" rx="10" '
            f'fill="{c["card"]}" stroke="{c["border"]}" stroke-width="1"/>'
        )
        parts.append(
            f'  <text x="{rx + 16:.1f}" y="{y + 28}" fill="{c["fg"]}" '
            f'font-family="{sans}" font-size="13" font-weight="600">JSON Runtime Performance</text>'
        )
        parts.append(
            f'  <text x="{rx + col_w - 16:.1f}" y="{y + 28}" text-anchor="end" fill="{c["muted"]}" '
            f'font-family="{sans}" font-size="11">main vs {esc(m.cand_sha8)}</text>'
        )
        rty = y + 54
        rt_bar_max = col_w - 134.0
        for r in m.runtime_rows:
            good = _is_rt_good(r)
            d_col = c["accent"] if good is True else (c["warn"] if good is False else c["muted"])
            parts.append(
                f'  <text x="{rx + 16:.1f}" y="{rty}" fill="{c["fg"]}" '
                f'font-family="{mono}" font-size="11.5" font-weight="600">{esc(r.title)}</text>'
            )
            parts.append(
                f'  <text x="{rx + col_w - 16:.1f}" y="{rty}" text-anchor="end" fill="{d_col}" '
                f'font-family="{mono}" font-size="11.5" font-weight="700">{esc(_fmt_pct(r.delta_pct))}</text>'
            )
            vmax = max(r.val_a, r.val_b, 1e-9)
            wa = max(6.0, (r.val_a / vmax) * rt_bar_max)
            wb = max(6.0, (r.val_b / vmax) * rt_bar_max)
            parts.append(
                f'  <rect x="{rx + 16:.1f}" y="{rty + 8}" width="{wa:.1f}" height="9" rx="3" fill="{c["base_bar"]}"/>'
            )
            parts.append(
                f'  <text x="{rx + 16 + wa + 7:.1f}" y="{rty + 16}" fill="{c["muted"]}" '
                f'font-family="{mono}" font-size="10.5">{esc(_fmt_rt_val(r.val_a, r.unit, r.decimals))}</text>'
            )
            parts.append(
                f'  <rect x="{rx + 16:.1f}" y="{rty + 22}" width="{wb:.1f}" height="9" rx="3" fill="{c["accent"]}"/>'
            )
            parts.append(
                f'  <text x="{rx + 16 + wb + 7:.1f}" y="{rty + 30}" fill="{c["fg"]}" '
                f'font-family="{mono}" font-size="10.5" font-weight="600">{esc(_fmt_rt_val(r.val_b, r.unit, r.decimals))}</text>'
            )
            rty += 56

    y += bot_h + 18

    # 4. Footer
    parts.append(
        f'  <text x="{pad + 2}" y="{y}" fill="{c["muted"]}" '
        f'font-family="{sans}" font-size="11">{esc(m.footer_left)}</text>'
    )
    parts.append(
        f'  <text x="{width - pad - 2}" y="{y}" text-anchor="end" fill="{c["muted"]}" '
        f'font-family="{sans}" font-size="11">{esc(m.footer_right)}</text>'
    )
    total_h = y + 10

    title_txt = (
        f"Tracked A/B benchmark dashboard ({m.platform_label}: "
        f"main {m.base_sha8} vs upstream-queue {m.cand_sha8})"
    )
    header = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{total_h}" '
        f'viewBox="0 0 {width} {total_h}" role="img" aria-label="{esc(title_txt, quote=True)}">',
        f"  <title>{esc(title_txt)}</title>",
        f'  <rect x="0" y="0" width="{width}" height="{total_h}" rx="12" fill="{c["bg"]}"/>',
    ]
    return "\n".join(header + parts + ["</svg>", ""])
