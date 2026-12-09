"""Deterministic Unified Swiss Grid HTML and dark/light SVG dashboards for tracked-bench."""

from __future__ import annotations

import hashlib
import html
import re
from dataclasses import dataclass
from typing import Any

DEFAULT_WORKBENCH_RAW_BASE = (
    "https://raw.githubusercontent.com/clockblocker/refl-cpp-workbench/main"
)

_MINUS = "\u2212"  # typographic minus sign
_SYNTHETIC_CONSUMERS = frozenset(
    {"synthetic", "reflect-cpp-self", "reflect-cpp-bench-json", "consumer-runtime"}
)


@dataclass(frozen=True)
class DashboardTuRow:
    consumer: str
    tu: str
    is_synthetic: bool
    wall_a: float
    wall_b: float
    wall_delta_pct: float
    rss_a_kb: float | None
    rss_b_kb: float | None
    rss_delta_pct: float | None
    obj_a_bytes: int | None
    obj_b_bytes: int | None
    obj_delta_pct: float | None


@dataclass(frozen=True)
class DashboardBuildRow:
    consumer: str
    is_synthetic: bool
    tests_passed: int
    object_count: int
    wall_a: float
    wall_b: float
    wall_delta_pct: float
    rss_a_kb: float | None
    rss_b_kb: float | None
    rss_delta_pct: float | None
    bin_a_bytes: int | None
    bin_b_bytes: int | None
    bin_delta_pct: float | None
    obj_delta_pct: float | None
    debug_info_confounder: bool


@dataclass(frozen=True)
class DashboardRuntimeRow:
    name: str
    context: str
    unit: str
    higher_is_better: bool
    decimals: int
    range_decimals: int
    val_a: float
    val_b: float
    delta_pct: float
    n_a: int
    min_a: float
    max_a: float
    spread_a_pct: float
    n_b: int
    min_b: float
    max_b: float
    spread_b_pct: float
    split_before: bool = False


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
    active_items: int | None
    lib_delta_pct: float | None
    lib_a_bytes: int | None
    lib_b_bytes: int | None
    pass_count: int
    total_consumers: int
    total_tests: int
    wire_matched: int
    wire_total: int
    schema_changed: bool
    schema_checked: bool
    tu_rows: tuple[DashboardTuRow, ...]
    build_rows: tuple[DashboardBuildRow, ...]
    runtime_rows: tuple[DashboardRuntimeRow, ...]
    has_debug_confounder: bool
    reused_count: int
    reps: int | None
    consumer_runtime_rows: tuple[DashboardRuntimeRow, ...] = ()


def dashboard_asset_filenames(platform_id: str) -> tuple[str, str, str]:
    """Return deterministic filenames (html, dark_svg, light_svg) for a platform."""
    slug = platform_id.strip().lower()
    return (
        f"tracked-bench-{slug}.html",
        f"tracked-bench-{slug}-dark.svg",
        f"tracked-bench-{slug}-light.svg",
    )


def dashboard_svg_cache_token(payload: dict[str, Any]) -> str:
    """Return a deterministic short cache-bust token (`<cand8>-<sha8>`) for raw/Camo/browser caches."""
    prov = payload.get("provenance") or {}
    cand8 = str(prov.get("candidate_short_sha") or "head")[:8]
    run_id = str(prov.get("run_id") or "")
    h = hashlib.sha256()
    if run_id:
        h.update(run_id.encode("utf-8"))
        h.update(b"\n")
    h.update(render_dashboard_svg(payload, theme="dark").encode("utf-8"))
    h.update(b"\n")
    h.update(render_dashboard_svg(payload, theme="light").encode("utf-8"))
    return f"{cand8}-{h.hexdigest()[:8]}"


def render_pr_header_picture_block(
    platform_id: str,
    *,
    platform_label: str,
    base_sha8: str,
    cand_sha8: str,
    cache_bust: str | None = None,
    raw_base_url: str = DEFAULT_WORKBENCH_RAW_BASE,
) -> list[str]:
    """Render a GitHub dark/light adaptive <picture> block for queue/pr-header.md (zero bare #N)."""
    _, dark_svg, light_svg = dashboard_asset_filenames(platform_id)
    base = raw_base_url.rstrip("/")
    suffix = f"?v={cache_bust}" if cache_bust else ""
    dark_url = f"{base}/queue/assets/{dark_svg}{suffix}"
    light_url = f"{base}/queue/assets/{light_svg}{suffix}"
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
    if val < 0:
        return f"{_MINUS}{abs(val):.{decimals}f}%"
    return f"+{val:.{decimals}f}%"


def _fmt_bytes_pair_compact(a_bytes: int | None, b_bytes: int | None) -> str:
    """Compact byte pair: G only when BOTH >= 1024 MiB, K when BOTH < 1 MiB, else M."""
    if not a_bytes or not b_bytes:
        return "—"
    mib = 1024.0 * 1024.0
    gib = 1024.0 * mib
    if a_bytes >= gib and b_bytes >= gib:
        return f"{a_bytes / gib:.2f}→{b_bytes / gib:.2f}G"
    if a_bytes < mib and b_bytes < mib:
        return f"{a_bytes / 1024.0:.0f}→{b_bytes / 1024.0:.0f}K"
    a_m = a_bytes / mib
    b_m = b_bytes / mib
    if max(a_m, b_m) >= 100.0:
        return f"{a_m:.0f}→{b_m:.0f}M"
    if max(a_m, b_m) >= 10.0:
        return f"{a_m:.1f}→{b_m:.1f}M"
    return f"{a_m:.2f}→{b_m:.2f}M"


def _fmt_rss_pair_compact(a_kb: float | None, b_kb: float | None) -> str:
    """Compact RSS pair from KiB: G only when BOTH >= 1024 MiB, else M."""
    if not a_kb or not b_kb:
        return "—"
    a_m = a_kb / 1024.0
    b_m = b_kb / 1024.0
    if a_m >= 1024.0 and b_m >= 1024.0:
        return f"{a_m / 1024.0:.2f}→{b_m / 1024.0:.2f}G"
    return f"{a_m:.0f}→{b_m:.0f}M"


def _fmt_sec_pair(a_s: float, b_s: float, *, decimals: int = 2) -> str:
    return f"{a_s:.{decimals}f}→{b_s:.{decimals}f}s"


def _fmt_rt_pair(val_a: float, val_b: float, unit: str, decimals: int) -> str:
    if decimals == 0:
        return f"{val_a:.0f}→{val_b:.0f} {unit}"
    return f"{val_a:.{decimals}f}→{val_b:.{decimals}f} {unit}"


def _fmt_rt_range(lo: float, hi: float, decimals: int) -> str:
    if decimals == 0:
        return f"{lo:.0f}–{hi:.0f}"
    return f"{lo:.{decimals}f}–{hi:.{decimals}f}"


def _signed_improvement(delta_pct: float, *, higher_is_better: bool = False) -> float:
    return delta_pct if higher_is_better else -delta_pct


def _semantic_state(signed_imp: float, *, threshold: float = 3.0) -> str:
    if signed_imp >= threshold:
        return "good"
    if signed_imp <= -threshold:
        return "warn"
    return "flat"


_ZERO_PCT = 32.0


def _lollipop_x_pct(signed_imp: float) -> float:
    """Map signed improvement % onto Track 2 [4%, 96%] with 0% anchored at 32%."""
    return max(4.0, min(96.0, _ZERO_PCT + signed_imp * 0.90))


def _short_machine_label(machine: dict[str, Any]) -> str:
    cpu = str(machine.get("cpu_brand") or "").strip()
    if cpu:
        cpu = re.sub(r"\s+\d+-Core\s+Processor$", "", cpu)
        cpu = re.sub(r"\s+Processor$", "", cpu)
        return cpu.strip()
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


def _extract_runtime_entry(
    consumers: dict[str, Any], metric_key: str
) -> tuple[dict[str, Any], dict[str, Any]] | None:
    for c in consumers.values():
        inter = c.get("interleaved")
        if isinstance(inter, dict):
            rb = inter.get("runtime_benchmarks") or {}
            if isinstance(rb, dict):
                for group in rb.values():
                    if not isinstance(group, dict):
                        continue
                    entry = group.get(metric_key)
                    if (
                        isinstance(entry, dict)
                        and isinstance(entry.get("A"), dict)
                        and isinstance(entry.get("B"), dict)
                        and entry["A"].get("median") is not None
                        and entry["B"].get("median") is not None
                    ):
                        return (entry["A"], entry["B"])
    return None


def _build_runtime_rows(
    consumers: dict[str, Any],
    specs: tuple[tuple[str, str, str, str, bool, int, int, float], ...],
    *,
    split_first: bool = False,
    sort_by_improvement: bool = False,
) -> list[DashboardRuntimeRow]:
    rows: list[DashboardRuntimeRow] = []
    for key, label, ctx, unit, hib, dec, rdec, scale in specs:
        pair = _extract_runtime_entry(consumers, key)
        if pair is None:
            continue
        ea, eb = pair
        fa = float(ea["median"]) * scale
        fb = float(eb["median"]) * scale
        dp = (
            float(eb["delta_vs_first_pct"])
            if eb.get("delta_vs_first_pct") is not None
            else (((fb - fa) / fa) * 100.0 if fa else 0.0)
        )
        min_a = float(ea["min_val"]) * scale if ea.get("min_val") is not None else fa
        max_a = float(ea["max_val"]) * scale if ea.get("max_val") is not None else fa
        min_b = float(eb["min_val"]) * scale if eb.get("min_val") is not None else fb
        max_b = float(eb["max_val"]) * scale if eb.get("max_val") is not None else fb
        rows.append(
            DashboardRuntimeRow(
                name=label,
                context=ctx,
                unit=unit,
                higher_is_better=hib,
                decimals=dec,
                range_decimals=rdec,
                val_a=fa,
                val_b=fb,
                delta_pct=dp,
                n_a=int(ea.get("n") or 0),
                min_a=min_a,
                max_a=max_a,
                spread_a_pct=float(ea.get("spread_pct") or 0.0),
                n_b=int(eb.get("n") or 0),
                min_b=min_b,
                max_b=max_b,
                spread_b_pct=float(eb.get("spread_pct") or 0.0),
                split_before=False,
            )
        )
    if sort_by_improvement:
        rows.sort(
            key=lambda r: (
                -_signed_improvement(r.delta_pct, higher_is_better=r.higher_is_better),
                r.name,
            )
        )
    if split_first and rows:
        first = rows[0]
        rows[0] = DashboardRuntimeRow(
            name=first.name,
            context=first.context,
            unit=first.unit,
            higher_is_better=first.higher_is_better,
            decimals=first.decimals,
            range_decimals=first.range_decimals,
            val_a=first.val_a,
            val_b=first.val_b,
            delta_pct=first.delta_pct,
            n_a=first.n_a,
            min_a=first.min_a,
            max_a=first.max_a,
            spread_a_pct=first.spread_a_pct,
            n_b=first.n_b,
            min_b=first.min_b,
            max_b=first.max_b,
            spread_b_pct=first.spread_b_pct,
            split_before=True,
        )
    return rows


def extract_dashboard_model(payload: dict[str, Any]) -> DashboardModel:
    """Deterministically extract structured Swiss Grid metrics from tracked-bench.json."""
    prov = payload["provenance"]
    machine = prov["machine"]
    tc = prov["toolchain"]
    consumers = payload.get("consumers") or {}

    base_sha8 = str(prov.get("base_short_sha") or prov.get("base_sha") or "main")[:8]
    cand_sha8 = str(prov.get("candidate_short_sha") or prov.get("candidate_sha") or "cand")[:8]
    queue_info = prov.get("queue") or {}
    active_items_raw = queue_info.get("active_items")
    active_items = int(active_items_raw) if active_items_raw is not None else None

    build_rows: list[DashboardBuildRow] = []
    pass_count = 0
    total_tests = 0
    reused_count = 0
    rfl_lib_entries: list[tuple[float, int, int]] = []
    wire_matched = 0
    wire_total = 0
    schema_checked = False
    schema_changed = False

    for name, c in consumers.items():
        if not c.get("has_failure") and str(c.get("status_b", "")).startswith("PASS"):
            pass_count += 1
        if c.get("baseline_source") == "reused":
            reused_count += 1

        ra = c.get("a") or {}
        rb = c.get("b") or {}
        d = c.get("deltas") or {}

        tests_passed = int(rb.get("tests_passed") or 0)
        total_tests += tests_passed
        obj_count = int(rb.get("object_count") or 0)

        # Golden wire vs schema hashes
        ga = ra.get("golden_hashes") or {}
        gb = rb.get("golden_hashes") or {}
        if isinstance(ga, dict) and isinstance(gb, dict):
            for gk in sorted(set(ga) & set(gb)):
                if gk.startswith("schema_"):
                    schema_checked = True
                    if ga[gk] != gb[gk]:
                        schema_changed = True
                else:
                    wire_total += 1
                    if ga[gk] == gb[gk]:
                        wire_matched += 1

        wa = float(ra.get("build_sec") or 0.0)
        wb = float(rb.get("build_sec") or 0.0)
        w_pct = (
            float(d["build_sec_pct"])
            if d.get("build_sec_pct") is not None
            else (((wb - wa) / wa) * 100.0 if wa > 0 else 0.0)
        )
        rss_a = float(ra["build_peak_rss_kb"]) if ra.get("build_peak_rss_kb") else None
        rss_b = float(rb["build_peak_rss_kb"]) if rb.get("build_peak_rss_kb") else None
        rss_pct = float(d["peak_rss_pct"]) if d.get("peak_rss_pct") is not None else None
        obj_pct = (
            float(d["object_total_bytes_pct"])
            if d.get("object_total_bytes_pct") is not None
            else None
        )

        # Sum linked consumer binaries excluding libreflectcpp.a ("reflectcpp")
        a_bins = ra.get("binary_sizes") or {}
        b_bins = rb.get("binary_sizes") or {}
        common_bins = [
            k
            for k in sorted(a_bins)
            if k in b_bins and k != "reflectcpp" and int(a_bins[k] or 0) > 0 and int(b_bins[k] or 0) > 0
        ]
        if common_bins:
            bin_a = sum(int(a_bins[k]) for k in common_bins)
            bin_b = sum(int(b_bins[k]) for k in common_bins)
            bin_pct: float | None = ((bin_b - bin_a) / bin_a) * 100.0 if bin_a > 0 else 0.0
        else:
            bin_a = None
            bin_b = None
            bin_pct = None

        debug_confounder = bool(
            obj_pct is not None
            and bin_pct is not None
            and obj_pct < -80.0
            and abs(obj_pct - bin_pct) > 40.0
        )

        build_rows.append(
            DashboardBuildRow(
                consumer=name,
                is_synthetic=(name in _SYNTHETIC_CONSUMERS),
                tests_passed=tests_passed,
                object_count=obj_count,
                wall_a=wa,
                wall_b=wb,
                wall_delta_pct=w_pct,
                rss_a_kb=rss_a,
                rss_b_kb=rss_b,
                rss_delta_pct=rss_pct,
                bin_a_bytes=bin_a,
                bin_b_bytes=bin_b,
                bin_delta_pct=bin_pct,
                obj_delta_pct=obj_pct,
                debug_info_confounder=debug_confounder,
            )
        )

        bsizes_pct = d.get("binary_sizes_pct") or {}
        if isinstance(bsizes_pct, dict) and bsizes_pct.get("reflectcpp") is not None:
            rfl_lib_entries.append(
                (
                    float(bsizes_pct["reflectcpp"]),
                    int(a_bins.get("reflectcpp") or 0),
                    int(b_bins.get("reflectcpp") or 0),
                )
            )

    # Sort: real OSS consumers first (fastest speedup first), then synthetic/self
    build_rows.sort(key=lambda r: (1 if r.is_synthetic else 0, r.wall_delta_pct, r.consumer))

    # Surgical single-TU rows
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
            ra_rss = (va.get("peak_rss_kb") or {}).get("median")
            rb_rss = (vb.get("peak_rss_kb") or {}).get("median")
            rd = (
                float(vb["rss_delta_vs_first_pct"])
                if vb.get("rss_delta_vs_first_pct") is not None
                else (
                    (((float(rb_rss) - float(ra_rss)) / float(ra_rss)) * 100.0)
                    if (ra_rss and rb_rss)
                    else None
                )
            )
            oa = (va.get("object_bytes") or {}).get("median")
            ob = (vb.get("object_bytes") or {}).get("median")
            od = (
                float(vb["object_delta_vs_first_pct"])
                if vb.get("object_delta_vs_first_pct") is not None
                else (
                    (((float(ob) - float(oa)) / float(oa)) * 100.0)
                    if (oa and ob)
                    else None
                )
            )
            tu_rows.append(
                DashboardTuRow(
                    consumer=name,
                    tu=tu_name,
                    is_synthetic=(name in _SYNTHETIC_CONSUMERS),
                    wall_a=wa,
                    wall_b=wb,
                    wall_delta_pct=wd,
                    rss_a_kb=float(ra_rss) if ra_rss else None,
                    rss_b_kb=float(rb_rss) if rb_rss else None,
                    rss_delta_pct=rd,
                    obj_a_bytes=int(oa) if oa else None,
                    obj_b_bytes=int(ob) if ob else None,
                    obj_delta_pct=od,
                )
            )

    # Real OSS consumer TUs first, then at most 1 synthetic stress reference
    # (prefer compile_stress_wide.cpp) so real downstream consumers dominate.
    real_tus = sorted(
        (r for r in tu_rows if not r.is_synthetic),
        key=lambda r: (r.wall_delta_pct, r.consumer, r.tu),
    )
    synth_tus = sorted(
        (r for r in tu_rows if r.is_synthetic),
        key=lambda r: (0 if r.tu == "compile_stress_wide.cpp" else 1, r.wall_delta_pct, r.consumer, r.tu),
    )
    tu_rows = real_tus + synth_tus[:1]

    # All synthetic JSON + all official reflect-cpp-bench-json benchmarks (zero cherry-picking)
    synth_rt_specs = (
        ("citm_write_mb_s", "citm_write", "throughput · MB/s", "MB/s", True, 0, 0, 1.0),
        ("json_write_us", "json_write", "latency · µs", "µs", False, 2, 2, 1.0),
        ("citm_read_mb_s", "citm_read", "throughput · MB/s", "MB/s", True, 0, 0, 1.0),
        ("json_read_us", "json_read", "latency · µs", "µs", False, 2, 2, 1.0),
    )
    official_rt_specs = (
        ("BM_canada_reflect_cpp.real_time_ns", "BM_canada", "official · latency · ms", "ms", False, 2, 2, 1e-6),
        ("BM_licenses_reflect_cpp.real_time_ns", "BM_licenses", "official · latency · µs", "µs", False, 1, 1, 1e-3),
        ("BM_person_read_reflect_cpp.real_time_ns", "BM_person_read", "official · latency · ns", "ns", False, 0, 0, 1.0),
        ("BM_parser_inlining_json<Record2, true>/100000.MB_s", "Record2 (strict)", "official · throughput · MB/s", "MB/s", True, 0, 0, 1.0),
        ("BM_parser_inlining_json<Record2>/100000.MB_s", "Record2 (flex)", "official · throughput · MB/s", "MB/s", True, 0, 0, 1.0),
        ("BM_parser_inlining_json<Record16, true>/100000.MB_s", "Record16 (strict)", "official · throughput · MB/s", "MB/s", True, 0, 0, 1.0),
        ("BM_parser_inlining_json<Record16>/100000.MB_s", "Record16 (flex)", "official · throughput · MB/s", "MB/s", True, 0, 0, 1.0),
    )
    synth_runtime_rows = _build_runtime_rows(consumers, synth_rt_specs)
    official_runtime_rows = _build_runtime_rows(
        consumers, official_rt_specs, split_first=bool(synth_runtime_rows)
    )
    runtime_rows = synth_runtime_rows + official_runtime_rows

    # All 11 real OSS consumer runtime workloads (verbatim schemas + committed data; zero cherry-picking)
    consumer_rt_specs = (
        ("slang_config_schema_us", "slang_config_schema", "slang-server · JSON schema · µs", "µs", False, 1, 1, 1.0),
        ("moqx_json_schema_us", "moqx_json_schema", "moqx · JSON schema · µs", "µs", False, 0, 0, 1.0),
        ("slang_config_json_read_us", "slang_config_read", "slang-server · JSON read · µs", "µs", False, 2, 2, 1.0),
        ("slang_lsp_json_read_us", "slang_lsp_read", "slang-server · JSON read · µs", "µs", False, 1, 1, 1.0),
        ("slang_lsp_json_write_us", "slang_lsp_write", "slang-server · JSON write · µs", "µs", False, 1, 1, 1.0),
        ("fanuc_rmi_json_read_us", "fanuc_rmi_read", "fanuc_libs · JSON read · µs", "µs", False, 2, 2, 1.0),
        ("fanuc_rmi_json_write_us", "fanuc_rmi_write", "fanuc_libs · JSON write · µs", "µs", False, 2, 2, 1.0),
        ("fanuc_gpio_yaml_read_us", "fanuc_gpio_yaml", "fanuc_libs · YAML read · µs", "µs", False, 1, 1, 1.0),
        ("moqx_yaml_read_us", "moqx_yaml_read", "moqx · YAML read · µs", "µs", False, 0, 0, 1.0),
        ("wolf_toml_read_us", "wolf_toml_read", "wolf · TOML read · µs", "µs", False, 0, 0, 1.0),
        ("wolf_toml_write_us", "wolf_toml_write", "wolf · TOML write · µs", "µs", False, 1, 1, 1.0),
    )
    consumer_runtime_rows = _build_runtime_rows(
        consumers, consumer_rt_specs, sort_by_improvement=True
    )

    lib_delta_pct: float | None = None
    lib_a_bytes: int | None = None
    lib_b_bytes: int | None = None
    if rfl_lib_entries:
        best_lib = min(rfl_lib_entries, key=lambda x: x[0])
        lib_delta_pct = best_lib[0]
        lib_a_bytes = best_lib[1] if best_lib[1] > 0 else None
        lib_b_bytes = best_lib[2] if best_lib[2] > 0 else None

    return DashboardModel(
        platform_id=str(machine.get("platform_id") or "host"),
        platform_label=str(machine.get("platform_label") or "Host"),
        machine_short=_short_machine_label(machine),
        compiler_short=_short_compiler_display(tc),
        build_type=str(tc.get("build_type") or "Release"),
        date=str(prov.get("date") or ""),
        base_sha8=base_sha8,
        cand_sha8=cand_sha8,
        active_items=active_items,
        lib_delta_pct=lib_delta_pct,
        lib_a_bytes=lib_a_bytes,
        lib_b_bytes=lib_b_bytes,
        pass_count=pass_count,
        total_consumers=len(consumers),
        total_tests=total_tests,
        wire_matched=wire_matched,
        wire_total=wire_total,
        schema_changed=schema_changed,
        schema_checked=schema_checked,
        tu_rows=tuple(tu_rows),
        build_rows=tuple(build_rows),
        runtime_rows=tuple(runtime_rows),
        has_debug_confounder=any(r.debug_info_confounder for r in build_rows),
        reused_count=reused_count,
        reps=reps,
        consumer_runtime_rows=tuple(consumer_runtime_rows),
    )


def _header_subtitle(m: DashboardModel) -> str:
    q_part = (
        f"upstream-queue ({m.active_items} PRs)"
        if m.active_items
        else "upstream-queue"
    )
    return f"{q_part} · {m.machine_short} · {m.compiler_short} · {m.build_type}"


def _header_verify_sub(m: DashboardModel) -> str:
    bits: list[str] = []
    if m.total_tests > 0:
        bits.append(f"{m.total_tests:,} tests")
    if m.wire_total > 0:
        bits.append(f"{m.wire_matched}/{m.wire_total} wire")
    return " · ".join(bits) if bits else m.date


def _footer_lines(m: DashboardModel) -> tuple[str, str]:
    left_bits: list[str] = []
    if m.reused_count == m.total_consumers and m.total_consumers > 0:
        left_bits.append(f"Baseline A reused {m.reused_count}/{m.total_consumers} (non-interleaved)")
    elif m.reused_count > 0:
        left_bits.append(f"Baseline A reused {m.reused_count}/{m.total_consumers} (mixed)")
    elif m.reps is not None:
        left_bits.append(f"N={m.reps} interleaved")
    if m.schema_checked:
        left_bits.append(
            "schema FNV-1a updated" if m.schema_changed else "schema FNV-1a exact"
        )
    if m.has_debug_confounder:
        left_bits.append("† .o drops test -ggdb; Binaries = linked sum")
    return (" · ".join(left_bits), m.date)


def _secondary_cls(delta_pct: float | None, *, higher_is_better: bool = False) -> str:
    if delta_pct is None:
        return "dim"
    imp = _signed_improvement(delta_pct, higher_is_better=higher_is_better)
    if imp <= -3.0:
        return "warn"
    if abs(imp) < 3.0:
        return "dim"
    return "neu"


def render_dashboard_html(payload: dict[str, Any]) -> str:
    """Render the flat, cardless 5-track Unified Swiss Grid HTML dashboard."""
    m = extract_dashboard_model(payload)
    esc = html.escape

    # Header right stats
    stats_html_parts: list[str] = []
    if m.lib_delta_pct is not None:
        lib_cls = _semantic_state(_signed_improvement(m.lib_delta_pct))
        lib_sub = (
            f"libreflectcpp.a {_fmt_bytes_pair_compact(m.lib_a_bytes, m.lib_b_bytes)}"
            if (m.lib_a_bytes and m.lib_b_bytes)
            else "libreflectcpp.a"
        )
        stats_html_parts.append(
            "      <div class=\"hstat\">\n"
            f"        <div class=\"c-top {lib_cls}\">{esc(_fmt_pct(m.lib_delta_pct))}</div>\n"
            f"        <div class=\"c-bot\">{esc(lib_sub)}</div>\n"
            "      </div>"
        )
    pass_cls = "good" if (m.pass_count == m.total_consumers and m.total_consumers > 0) else "warn"
    stats_html_parts.append(
        "      <div class=\"hstat\">\n"
        f"        <div class=\"c-top {pass_cls}\">{m.pass_count}/{m.total_consumers} pass</div>\n"
        f"        <div class=\"c-bot\">{esc(_header_verify_sub(m))}</div>\n"
        "      </div>"
    )

    def _lollipop_html(signed_imp: float) -> str:
        st = _semantic_state(signed_imp)
        x = _lollipop_x_pct(signed_imp)
        left = min(_ZERO_PCT, x)
        w = max(0.0, abs(x - _ZERO_PCT))
        return (
            "      <div class=\"axis\">\n"
            "        <div class=\"axis-zero\"></div>\n"
            f"        <div class=\"stem {st}\" style=\"left:{left:.2f}%;width:{w:.2f}%\"></div>\n"
            f"        <div class=\"dot {st}\" style=\"left:{x:.2f}%\"></div>\n"
            "      </div>"
        )

    def _metric_cell(top_txt: str, bot_txt: str, cls: str) -> str:
        return (
            "      <div class=\"cell\">\n"
            f"        <div class=\"c-top {cls}\">{esc(top_txt)}</div>\n"
            f"        <div class=\"c-bot\">{esc(bot_txt)}</div>\n"
            "      </div>"
        )

    sections: list[str] = []

    # Section 1: Cold Clean Builds
    if m.build_rows:
        rows_html: list[str] = []
        seen_real = any(not r.is_synthetic for r in m.build_rows)
        did_split = False
        for r in m.build_rows:
            split_cls = ""
            if seen_real and r.is_synthetic and not did_split:
                split_cls = " split"
                did_split = True
            imp = _signed_improvement(r.wall_delta_pct)
            p_cls = _semantic_state(imp)
            rss_cls = _secondary_cls(r.rss_delta_pct)
            bin_cls = _secondary_cls(r.bin_delta_pct)
            cname = f"{r.consumer}†" if r.debug_info_confounder else r.consumer
            ctx_bits: list[str] = []
            if r.tests_passed > 0:
                ctx_bits.append(f"{r.tests_passed} {'test' if r.tests_passed == 1 else 'tests'}")
            if r.object_count > 0:
                ctx_bits.append(f"{r.object_count} .o")
            ctx_str = " · ".join(ctx_bits) or "cold clean"
            rows_html.append(
                f"    <div class=\"row{split_cls}\">\n"
                "      <div class=\"lbl\">\n"
                f"        <div class=\"lbl-a\">{esc(cname)}</div>\n"
                f"        <div class=\"lbl-b\">{esc(ctx_str)}</div>\n"
                "      </div>\n"
                + _lollipop_html(imp) + "\n"
                + _metric_cell(_fmt_pct(r.wall_delta_pct), _fmt_sec_pair(r.wall_a, r.wall_b, decimals=1), p_cls) + "\n"
                + _metric_cell(_fmt_pct(r.rss_delta_pct), _fmt_rss_pair_compact(r.rss_a_kb, r.rss_b_kb), rss_cls) + "\n"
                + _metric_cell(_fmt_pct(r.bin_delta_pct), _fmt_bytes_pair_compact(r.bin_a_bytes, r.bin_b_bytes), bin_cls) + "\n"
                "    </div>"
            )
        sections.append(
            "  <section class=\"sec\">\n"
            "    <div class=\"row th\">\n"
            "      <div class=\"sec-title\">Cold Clean Builds</div>\n"
            "      <div class=\"th-axis\"><span class=\"ax-l\">← worse</span><span class=\"ax-0\">0%</span><span class=\"ax-r\">better →</span></div>\n"
            "      <div class=\"th-r\">Build Wall</div>\n"
            "      <div class=\"th-r\">Peak RSS</div>\n"
            "      <div class=\"th-r\">Binaries</div>\n"
            "    </div>\n"
            + "\n".join(rows_html)
            + "\n  </section>"
        )

    # Section 2: Single-TU Compile
    if m.tu_rows:
        rows_html = []
        seen_real = any(not r.is_synthetic for r in m.tu_rows)
        did_split = False
        for r in m.tu_rows:
            split_cls = ""
            if seen_real and r.is_synthetic and not did_split:
                split_cls = " split"
                did_split = True
            imp = _signed_improvement(r.wall_delta_pct)
            p_cls = _semantic_state(imp)
            rss_cls = _secondary_cls(r.rss_delta_pct)
            obj_cls = _secondary_cls(r.obj_delta_pct)
            rows_html.append(
                f"    <div class=\"row{split_cls}\">\n"
                "      <div class=\"lbl\">\n"
                f"        <div class=\"lbl-a\">{esc(r.tu)}</div>\n"
                f"        <div class=\"lbl-b\">{esc(r.consumer)}</div>\n"
                "      </div>\n"
                + _lollipop_html(imp) + "\n"
                + _metric_cell(_fmt_pct(r.wall_delta_pct), _fmt_sec_pair(r.wall_a, r.wall_b), p_cls) + "\n"
                + _metric_cell(_fmt_pct(r.rss_delta_pct), _fmt_rss_pair_compact(r.rss_a_kb, r.rss_b_kb), rss_cls) + "\n"
                + _metric_cell(_fmt_pct(r.obj_delta_pct), _fmt_bytes_pair_compact(r.obj_a_bytes, r.obj_b_bytes), obj_cls) + "\n"
                "    </div>"
            )
        axis_hdr = (
            "<span class=\"ax-l\">← worse</span><span class=\"ax-0\">0%</span><span class=\"ax-r\">better →</span>"
            if not m.build_rows
            else "<span class=\"ax-0\">0%</span>"
        )
        sections.append(
            "  <section class=\"sec\">\n"
            "    <div class=\"row th\">\n"
            "      <div class=\"sec-title\">Single-TU Compile</div>\n"
            f"      <div class=\"th-axis\">{axis_hdr}</div>\n"
            "      <div class=\"th-r\">Wall</div>\n"
            "      <div class=\"th-r\">Peak RSS</div>\n"
            "      <div class=\"th-r\">.o Size</div>\n"
            "    </div>\n"
            + "\n".join(rows_html)
            + "\n  </section>"
        )

    def _emit_runtime_section_html(
        title: str, rows: tuple[DashboardRuntimeRow, ...]
    ) -> None:
        if not rows:
            return
        n_rep = rows[0].n_b or m.reps or 3
        rows_html: list[str] = []
        for r in rows:
            split_cls = " split" if r.split_before else ""
            imp = _signed_improvement(r.delta_pct, higher_is_better=r.higher_is_better)
            p_cls = _semantic_state(imp)
            sp_a = f"±{r.spread_a_pct:.1f}%"
            sp_b = f"±{r.spread_b_pct:.1f}%"
            rows_html.append(
                f"    <div class=\"row{split_cls}\">\n"
                "      <div class=\"lbl\">\n"
                f"        <div class=\"lbl-a\">{esc(r.name)}</div>\n"
                f"        <div class=\"lbl-b\">{esc(r.context)}</div>\n"
                "      </div>\n"
                + _lollipop_html(imp) + "\n"
                + _metric_cell(_fmt_pct(r.delta_pct), _fmt_rt_pair(r.val_a, r.val_b, r.unit, r.decimals), p_cls) + "\n"
                + _metric_cell(sp_a, _fmt_rt_range(r.min_a, r.max_a, r.range_decimals), "dim") + "\n"
                + _metric_cell(sp_b, _fmt_rt_range(r.min_b, r.max_b, r.range_decimals), "dim") + "\n"
                "    </div>"
            )
        sections.append(
            "  <section class=\"sec\">\n"
            "    <div class=\"row th\">\n"
            f"      <div class=\"sec-title\">{esc(title)}</div>\n"
            "      <div class=\"th-axis\"><span class=\"ax-0\">0%</span></div>\n"
            "      <div class=\"th-r\">Median</div>\n"
            f"      <div class=\"th-r\">Main (N={n_rep})</div>\n"
            f"      <div class=\"th-r\">Cand (N={n_rep})</div>\n"
            "    </div>\n"
            + "\n".join(rows_html)
            + "\n  </section>"
        )

    # Section 3: Real Consumer Runtime (verbatim OSS consumer schemas + committed data)
    _emit_runtime_section_html("Real Consumer Runtime", m.consumer_runtime_rows)

    # Section 4: JSON Runtime (synthetic + official reflect-cpp-bench-json)
    _emit_runtime_section_html("JSON Runtime", m.runtime_rows)

    foot_l, foot_r = _footer_lines(m)

    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<style>
  :root {{
    --_fg: var(--foreground, #e6edf3);
    --_muted: var(--muted-foreground, #8b949e);
    --_line: var(--border, #21262d);
    --_good: var(--success, #3fb950);
    --_warn: var(--warning, #d29922);
  }}
  @media (prefers-color-scheme: light) {{
    :root {{
      --_fg: var(--foreground, #1f2328);
      --_muted: var(--muted-foreground, #59636e);
      --_line: var(--border, #d0d7de);
      --_good: var(--success, #1a7f37);
      --_warn: var(--warning, #9a6700);
    }}
  }}
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{
    font-family: var(--font-sans, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif);
    color: var(--_fg);
    font-size: 13px;
    line-height: 1.35;
  }}
  .wrap {{
    width: 100%;
    display: flex;
    flex-direction: column;
    gap: 20px;
  }}
  .hdr {{
    display: flex;
    justify-content: space-between;
    align-items: flex-end;
    gap: 16px;
    padding-bottom: 12px;
    border-bottom: 1px solid var(--_line);
  }}
  .hdr-title {{
    font-size: 14.5px;
    font-weight: 600;
    letter-spacing: -0.01em;
    color: var(--_fg);
  }}
  .hdr-rev {{
    font-family: var(--font-mono, ui-monospace, SFMono-Regular, monospace);
    font-size: 12px;
    font-weight: 400;
    color: var(--_muted);
    margin-left: 8px;
  }}
  .hdr-sub {{
    font-size: 10.5px;
    color: var(--_muted);
    margin-top: 3px;
  }}
  .hstats {{
    display: flex;
    gap: 20px;
    flex-shrink: 0;
  }}
  .hstat {{
    text-align: right;
  }}
  .sec {{
    display: flex;
    flex-direction: column;
  }}
  .row {{
    display: grid;
    grid-template-columns: 196px 156px 104px 104px 104px;
    column-gap: 12px;
    align-items: center;
    padding: 7px 0;
    border-top: 1px solid var(--_line);
  }}
  .row.th {{
    border-top: none;
    padding: 0 0 7px 0;
    align-items: baseline;
  }}
  .row.split {{
    border-top: 1px dashed var(--_line);
  }}
  .sec-title {{
    font-size: 12px;
    font-weight: 600;
    letter-spacing: 0.01em;
    color: var(--_fg);
  }}
  .th-axis {{
    position: relative;
    height: 14px;
    font-size: 10px;
    color: var(--_muted);
    font-variant-numeric: tabular-nums;
  }}
  .ax-l {{ position: absolute; right: calc(68% + 16px); top: 0; white-space: nowrap; }}
  .ax-0 {{ position: absolute; left: 32%; transform: translateX(-50%); top: 0; white-space: nowrap; }}
  .ax-r {{ position: absolute; right: 0; top: 0; white-space: nowrap; }}
  .th-r {{
    font-size: 10.5px;
    font-weight: 500;
    color: var(--_muted);
    text-align: right;
    white-space: nowrap;
  }}
  .lbl {{
    min-width: 0;
  }}
  .lbl-a {{
    font-family: var(--font-mono, ui-monospace, SFMono-Regular, monospace);
    font-size: 12.5px;
    font-weight: 500;
    color: var(--_fg);
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }}
  .lbl-b {{
    font-size: 10px;
    color: var(--_muted);
    margin-top: 1.5px;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }}
  .axis {{
    position: relative;
    height: 22px;
  }}
  .axis-zero {{
    position: absolute;
    left: 32%;
    top: -8px;
    bottom: -8px;
    width: 1px;
    background: var(--_line);
  }}
  .stem {{
    position: absolute;
    top: 50%;
    height: 1.75px;
    transform: translateY(-50%);
    opacity: 0.7;
    border-radius: 1px;
  }}
  .dot {{
    position: absolute;
    top: 50%;
    width: 5.5px;
    height: 5.5px;
    border-radius: 50%;
    transform: translate(-50%, -50%);
  }}
  .stem.good, .dot.good {{ background: var(--_good); }}
  .stem.warn, .dot.warn {{ background: var(--_warn); }}
  .stem.flat, .dot.flat {{ background: var(--_muted); }}
  .cell {{
    text-align: right;
  }}
  .c-top {{
    font-family: var(--font-mono, ui-monospace, SFMono-Regular, monospace);
    font-size: 12.5px;
    font-weight: 600;
    font-variant-numeric: tabular-nums;
    white-space: nowrap;
  }}
  .c-top.good {{ color: var(--_good); }}
  .c-top.warn {{ color: var(--_warn); }}
  .c-top.neu  {{ color: var(--_fg); font-weight: 500; }}
  .c-top.dim, .c-top.flat {{ color: var(--_muted); font-weight: 500; }}
  .c-bot {{
    font-family: var(--font-mono, ui-monospace, SFMono-Regular, monospace);
    font-size: 10px;
    font-variant-numeric: tabular-nums;
    color: var(--_muted);
    margin-top: 2px;
    white-space: nowrap;
  }}
  .foot {{
    display: flex;
    justify-content: space-between;
    align-items: baseline;
    gap: 12px;
    padding-top: 10px;
    border-top: 1px solid var(--_line);
    font-size: 10px;
    color: var(--_muted);
    flex-wrap: wrap;
  }}
  @media (max-width: 680px) {{
    .hdr {{ flex-direction: column; align-items: flex-start; }}
    .hstats {{ width: 100%; justify-content: flex-start; }}
    .hstat {{ text-align: left; }}
    .row {{
      grid-template-columns: minmax(110px, 1.3fr) minmax(70px, 1fr) repeat(3, minmax(64px, 0.85fr));
      column-gap: 8px;
    }}
  }}
</style>
</head>
<body>
<div class="wrap">
  <header class="hdr">
    <div>
      <div class="hdr-title">reflect-cpp Benchmark<span class="hdr-rev">{esc(m.base_sha8)} → {esc(m.cand_sha8)}</span></div>
      <div class="hdr-sub">{esc(_header_subtitle(m))}</div>
    </div>
    <div class="hstats">
{chr(10).join(stats_html_parts)}
    </div>
  </header>

{chr(10).join(sections)}

  <footer class="foot">
    <span>{esc(foot_l)}</span>
    <span>{esc(foot_r)}</span>
  </footer>
</div>
</body>
</html>
"""


_SVG_THEMES: dict[str, dict[str, str]] = {
    "dark": {
        "bg": "#0d1117",
        "fg": "#e6edf3",
        "muted": "#8b949e",
        "line": "#21262d",
        "good": "#3fb950",
        "warn": "#d29922",
    },
    "light": {
        "bg": "#ffffff",
        "fg": "#1f2328",
        "muted": "#59636e",
        "line": "#d0d7de",
        "good": "#1a7f37",
        "warn": "#9a6700",
    },
}


def render_dashboard_svg(payload: dict[str, Any], *, theme: str = "dark") -> str:
    """Render the flat, cardless 5-track Unified Swiss Grid SVG (dark or light)."""
    if theme not in _SVG_THEMES:
        raise ValueError(f"Unsupported SVG theme {theme!r}; expected 'dark' or 'light'.")
    c = _SVG_THEMES[theme]
    m = extract_dashboard_model(payload)
    esc = html.escape

    width = 728
    pad_x = 12
    # Exact 5-track geometry: 192 | 152 | 104 | 104 | 104, gap 12 (total = 704 + 24 = 728)
    x1 = pad_x  # 12
    w1 = 192
    x2 = x1 + w1 + 12  # 216
    w2 = 152
    x_zero = x2 + w2 * (_ZERO_PCT / 100.0)  # 264.64
    x3_r = x2 + w2 + 12 + 104  # 484
    x4_r = x3_r + 12 + 104  # 600
    x5_r = x4_r + 12 + 104  # 716 (= width - pad_x)

    sans = "-apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif"
    mono = "ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace"

    parts: list[str] = []
    y = 14

    def _col(cls: str) -> str:
        if cls == "good":
            return c["good"]
        if cls == "warn":
            return c["warn"]
        if cls in ("dim", "flat"):
            return c["muted"]
        return c["fg"]

    def _weight(cls: str) -> str:
        return "600" if cls in ("good", "warn") else "500"

    # 1. Flat Header
    parts.append(
        f'  <text x="{x1}" y="{y + 15}" fill="{c["fg"]}" font-family="{sans}" '
        f'font-size="14.5" font-weight="600">reflect-cpp Benchmark'
        f'<tspan dx="8" fill="{c["muted"]}" font-family="{mono}" font-size="12" font-weight="400">'
        f'{esc(m.base_sha8)} → {esc(m.cand_sha8)}</tspan></text>'
    )
    parts.append(
        f'  <text x="{x1}" y="{y + 32}" fill="{c["muted"]}" font-family="{sans}" '
        f'font-size="10.5">{esc(_header_subtitle(m))}</text>'
    )

    # Right header stats (2 quiet stacked 2-line stats)
    pass_cls = "good" if (m.pass_count == m.total_consumers and m.total_consumers > 0) else "warn"
    parts.append(
        f'  <text x="{x5_r}" y="{y + 15}" text-anchor="end" fill="{_col(pass_cls)}" '
        f'font-family="{mono}" font-size="12.5" font-weight="600">{m.pass_count}/{m.total_consumers} pass</text>'
    )
    parts.append(
        f'  <text x="{x5_r}" y="{y + 31}" text-anchor="end" fill="{c["muted"]}" '
        f'font-family="{mono}" font-size="10">{esc(_header_verify_sub(m))}</text>'
    )
    if m.lib_delta_pct is not None:
        lib_cls = _semantic_state(_signed_improvement(m.lib_delta_pct))
        lib_sub = (
            f"libreflectcpp.a {_fmt_bytes_pair_compact(m.lib_a_bytes, m.lib_b_bytes)}"
            if (m.lib_a_bytes and m.lib_b_bytes)
            else "libreflectcpp.a"
        )
        x_lib = x5_r - 150
        parts.append(
            f'  <text x="{x_lib}" y="{y + 15}" text-anchor="end" fill="{_col(lib_cls)}" '
            f'font-family="{mono}" font-size="12.5" font-weight="600">{esc(_fmt_pct(m.lib_delta_pct))}</text>'
        )
        parts.append(
            f'  <text x="{x_lib}" y="{y + 31}" text-anchor="end" fill="{c["muted"]}" '
            f'font-family="{mono}" font-size="10">{esc(lib_sub)}</text>'
        )

    y += 45
    parts.append(
        f'  <line x1="{x1}" y1="{y}" x2="{x5_r}" y2="{y}" stroke="{c["line"]}" stroke-width="1"/>'
    )
    y += 22

    row_h = 42

    def _emit_section(
        title: str,
        col_headers: tuple[str, str, str],
        show_axis_arrows: bool,
        rows: list[tuple[str, str, bool, float, tuple[str, str, str], tuple[str, str, str], tuple[str, str, str]]],
    ) -> None:
        nonlocal y
        # Section header row
        parts.append(
            f'  <text x="{x1}" y="{y + 12}" fill="{c["fg"]}" font-family="{sans}" '
            f'font-size="12" font-weight="600">{esc(title)}</text>'
        )
        if show_axis_arrows:
            parts.append(
                f'  <text x="{x_zero - 16:.2f}" y="{y + 12}" text-anchor="end" fill="{c["muted"]}" '
                f'font-family="{sans}" font-size="10">← worse</text>'
            )
            parts.append(
                f'  <text x="{x2 + w2}" y="{y + 12}" text-anchor="end" fill="{c["muted"]}" '
                f'font-family="{sans}" font-size="10">better →</text>'
            )
        parts.append(
            f'  <text x="{x_zero:.2f}" y="{y + 12}" text-anchor="middle" fill="{c["muted"]}" '
            f'font-family="{sans}" font-size="10">0%</text>'
        )
        parts.append(
            f'  <text x="{x3_r}" y="{y + 12}" text-anchor="end" fill="{c["muted"]}" '
            f'font-family="{sans}" font-size="10.5" font-weight="500">{esc(col_headers[0])}</text>'
        )
        parts.append(
            f'  <text x="{x4_r}" y="{y + 12}" text-anchor="end" fill="{c["muted"]}" '
            f'font-family="{sans}" font-size="10.5" font-weight="500">{esc(col_headers[1])}</text>'
        )
        parts.append(
            f'  <text x="{x5_r}" y="{y + 12}" text-anchor="end" fill="{c["muted"]}" '
            f'font-family="{sans}" font-size="10.5" font-weight="500">{esc(col_headers[2])}</text>'
        )
        y += 20

        spine_y0 = y
        spine_y1 = y + len(rows) * row_h
        # Continuous 0% vertical spine spanning seamlessly across all rows in the section
        parts.append(
            f'  <line x1="{x_zero:.2f}" y1="{spine_y0}" x2="{x_zero:.2f}" y2="{spine_y1}" '
            f'stroke="{c["line"]}" stroke-width="1"/>'
        )

        for lbl_a, lbl_b, is_split, signed_imp, c3, c4, c5 in rows:
            dash = ' stroke-dasharray="3,3"' if is_split else ""
            parts.append(
                f'  <line x1="{x1}" y1="{y}" x2="{x5_r}" y2="{y}" stroke="{c["line"]}" stroke-width="1"{dash}/>'
            )
            mid_y = y + row_h / 2.0
            # Track 1: 2-line left label
            parts.append(
                f'  <text x="{x1}" y="{y + 17}" fill="{c["fg"]}" font-family="{mono}" '
                f'font-size="12.5" font-weight="500">{esc(lbl_a)}</text>'
            )
            parts.append(
                f'  <text x="{x1}" y="{y + 32}" fill="{c["muted"]}" font-family="{sans}" '
                f'font-size="10">{esc(lbl_b)}</text>'
            )
            # Track 2: Diverging stem + solid dot
            st = _semantic_state(signed_imp)
            st_col = _col(st)
            dot_x = x2 + (_lollipop_x_pct(signed_imp) / 100.0) * w2
            sx1 = min(x_zero, dot_x)
            sx2 = max(x_zero, dot_x)
            if sx2 - sx1 > 0.2:
                parts.append(
                    f'  <line x1="{sx1:.2f}" y1="{mid_y:.2f}" x2="{sx2:.2f}" y2="{mid_y:.2f}" '
                    f'stroke="{st_col}" stroke-width="1.75" stroke-opacity="0.7" stroke-linecap="round"/>'
                )
            parts.append(
                f'  <circle cx="{dot_x:.2f}" cy="{mid_y:.2f}" r="2.75" fill="{st_col}"/>'
            )
            # Tracks 3..5: Universal 2-line stacked metric cells
            for xr, (top_t, bot_t, cls) in ((x3_r, c3), (x4_r, c4), (x5_r, c5)):
                parts.append(
                    f'  <text x="{xr}" y="{y + 17}" text-anchor="end" fill="{_col(cls)}" '
                    f'font-family="{mono}" font-size="12.5" font-weight="{_weight(cls)}">{esc(top_t)}</text>'
                )
                parts.append(
                    f'  <text x="{xr}" y="{y + 32}" text-anchor="end" fill="{c["muted"]}" '
                    f'font-family="{mono}" font-size="10">{esc(bot_t)}</text>'
                )
            y += row_h
        y += 22

    # Section 1: Cold Clean Builds
    if m.build_rows:
        seen_real = any(not r.is_synthetic for r in m.build_rows)
        did_split = False
        sec_rows = []
        for r in m.build_rows:
            sp = bool(seen_real and r.is_synthetic and not did_split)
            if sp:
                did_split = True
            imp = _signed_improvement(r.wall_delta_pct)
            cname = f"{r.consumer}†" if r.debug_info_confounder else r.consumer
            ctx_bits: list[str] = []
            if r.tests_passed > 0:
                ctx_bits.append(f"{r.tests_passed} {'test' if r.tests_passed == 1 else 'tests'}")
            if r.object_count > 0:
                ctx_bits.append(f"{r.object_count} .o")
            sec_rows.append(
                (
                    cname,
                    " · ".join(ctx_bits) or "cold clean",
                    sp,
                    imp,
                    (_fmt_pct(r.wall_delta_pct), _fmt_sec_pair(r.wall_a, r.wall_b, decimals=1), _semantic_state(imp)),
                    (_fmt_pct(r.rss_delta_pct), _fmt_rss_pair_compact(r.rss_a_kb, r.rss_b_kb), _secondary_cls(r.rss_delta_pct)),
                    (_fmt_pct(r.bin_delta_pct), _fmt_bytes_pair_compact(r.bin_a_bytes, r.bin_b_bytes), _secondary_cls(r.bin_delta_pct)),
                )
            )
        _emit_section("Cold Clean Builds", ("Build Wall", "Peak RSS", "Binaries"), True, sec_rows)

    # Section 2: Single-TU Compile
    if m.tu_rows:
        seen_real = any(not r.is_synthetic for r in m.tu_rows)
        did_split = False
        sec_rows = []
        for r in m.tu_rows:
            sp = bool(seen_real and r.is_synthetic and not did_split)
            if sp:
                did_split = True
            imp = _signed_improvement(r.wall_delta_pct)
            sec_rows.append(
                (
                    r.tu,
                    r.consumer,
                    sp,
                    imp,
                    (_fmt_pct(r.wall_delta_pct), _fmt_sec_pair(r.wall_a, r.wall_b), _semantic_state(imp)),
                    (_fmt_pct(r.rss_delta_pct), _fmt_rss_pair_compact(r.rss_a_kb, r.rss_b_kb), _secondary_cls(r.rss_delta_pct)),
                    (_fmt_pct(r.obj_delta_pct), _fmt_bytes_pair_compact(r.obj_a_bytes, r.obj_b_bytes), _secondary_cls(r.obj_delta_pct)),
                )
            )
        _emit_section("Single-TU Compile", ("Wall", "Peak RSS", ".o Size"), not m.build_rows, sec_rows)

    def _emit_runtime_section_svg(
        title: str, rows: tuple[DashboardRuntimeRow, ...]
    ) -> None:
        if not rows:
            return
        n_rep = rows[0].n_b or m.reps or 3
        sec_rows = []
        for r in rows:
            imp = _signed_improvement(r.delta_pct, higher_is_better=r.higher_is_better)
            sec_rows.append(
                (
                    r.name,
                    r.context,
                    r.split_before,
                    imp,
                    (_fmt_pct(r.delta_pct), _fmt_rt_pair(r.val_a, r.val_b, r.unit, r.decimals), _semantic_state(imp)),
                    (f"±{r.spread_a_pct:.1f}%", _fmt_rt_range(r.min_a, r.max_a, r.range_decimals), "dim"),
                    (f"±{r.spread_b_pct:.1f}%", _fmt_rt_range(r.min_b, r.max_b, r.range_decimals), "dim"),
                )
            )
        _emit_section(title, ("Median", f"Main (N={n_rep})", f"Cand (N={n_rep})"), False, sec_rows)

    # Section 3: Real Consumer Runtime (verbatim OSS consumer schemas + committed data)
    _emit_runtime_section_svg("Real Consumer Runtime", m.consumer_runtime_rows)

    # Section 4: JSON Runtime (synthetic + official reflect-cpp-bench-json)
    _emit_runtime_section_svg("JSON Runtime", m.runtime_rows)

    # Footer
    y -= 6
    parts.append(
        f'  <line x1="{x1}" y1="{y}" x2="{x5_r}" y2="{y}" stroke="{c["line"]}" stroke-width="1"/>'
    )
    foot_l, foot_r = _footer_lines(m)
    y += 18
    parts.append(
        f'  <text x="{x1}" y="{y}" fill="{c["muted"]}" font-family="{sans}" font-size="10">{esc(foot_l)}</text>'
    )
    parts.append(
        f'  <text x="{x5_r}" y="{y}" text-anchor="end" fill="{c["muted"]}" font-family="{sans}" font-size="10">{esc(foot_r)}</text>'
    )
    total_h = y + 12

    title_txt = (
        f"reflect-cpp Benchmark ({m.platform_label}: "
        f"main {m.base_sha8} vs upstream-queue {m.cand_sha8})"
    )
    header = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{total_h}" '
        f'viewBox="0 0 {width} {total_h}" role="img" aria-label="{esc(title_txt, quote=True)}">',
        f"  <title>{esc(title_txt)}</title>",
        f'  <rect x="0" y="0" width="{width}" height="{total_h}" fill="{c["bg"]}"/>',
    ]
    return "\n".join(header + parts + ["</svg>", ""])
