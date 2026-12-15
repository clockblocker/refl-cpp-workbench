#!/usr/bin/env python3
"""
BSSan Compile-Time & Peak-RSS Matrix (`bssan matrix`).

Generic multi-variant x multi-compiler x multi-TU single-threaded (-j1)
benchmark harness with:
  - Fail-fast `-fsyntax-only` preflight across all variants (`--no-preflight` escape hatch)
  - Per-row atomic JSON checkpointing + `--merge EXISTING.json` / `--only v1,v2`
  - Process-group `--timeout <seconds>` watchdog (`start_new_session` + `os.killpg`)
  - Read-only `git archive` ref export, optional Glaze competitor column
  - Clang `-Xclang -print-stats` + `-ftime-trace` + ELF section metrics
  - Terminal, Markdown, JSON (`schema_version = 1`), and SVG output.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any

from .core import inspect_object_symbols, parse_clang_print_stats
from .trace import (
    COMPILE_PRESETS,
    DEFAULT_TIMEOUT_S,
    SCHEMA_VERSION,
    Colors,
    detect_include_dirs_for_repo,
    fmt_int,
    fmt_kb,
    fmt_mb,
    parse_time_trace,
    resolve_preset_flags,
    resolve_ref_or_path_readonly,
    run_subprocess_guarded,
    run_timed_subprocess,
    shorten,
)

SUITE_NAMES: tuple[str, ...] = ("minimal", "medium", "wide64", "wide128")


# =============================================================================
# Built-In Generated Benchmark Suite TUs (generic C++, rfl, glaze)
# =============================================================================


def _generate_wide_struct_fields(n_fields: int) -> str:
    lines: list[str] = []
    for i in range(n_fields):
        kind = i % 5
        if kind == 0:
            lines.append(f"  int f_{i:03d} = {i};")
        elif kind == 1:
            lines.append(f"  double f_{i:03d} = {i}.5;")
        elif kind == 2:
            lines.append(f"  bool f_{i:03d} = {'true' if (i % 2 == 0) else 'false'};")
        elif kind == 3:
            lines.append(f'  std::string f_{i:03d} = "val_{i:03d}";')
        else:
            lines.append(f"  std::optional<int> f_{i:03d} = {i * 2};")
    return "\n".join(lines)


def _generate_medium_structs() -> str:
    return """\
enum class Severity { Debug, Info, Warn, Error };
enum class Region { UsEast, UsWest, EuCentral, ApSouth };

struct GeoPoint {
  double lat = 37.7749;
  double lon = -122.4194;
  std::optional<double> alt = std::nullopt;
};

struct Address {
  std::string street = "100 Main St";
  std::string city = "San Francisco";
  std::string country = "US";
  std::optional<std::string> postal = "94105";
  GeoPoint coords{};
};

struct Contact {
  std::string email = "ops@example.com";
  std::optional<std::string> phone = std::nullopt;
  bool verified = true;
};

struct UserProfile {
  int64_t id = 1001;
  std::string username = "alice";
  std::string display_name = "Alice";
  Contact contact{};
  Address address{};
  std::vector<std::string> roles = {"admin", "deployer"};
};

struct RetryPolicy {
  int max_attempts = 5;
  int backoff_ms = 125;
  bool jitter = true;
};

struct Endpoint {
  std::string host = "api.internal";
  int port = 8443;
  bool tls = true;
  std::optional<std::string> sni = "api.internal";
};

struct ServiceMeta {
  std::string name = "gateway";
  std::string version = "2.4.1";
  Region region = Region::UsWest;
  Severity min_level = Severity::Info;
};

struct MetricSample {
  int64_t ts_ms = 1700000000000LL;
  double value = 42.5;
  std::optional<std::string> unit = "ms";
};

struct AlertRule {
  std::string rule_id = "high_latency";
  std::string expr = "p99 > 250";
  double threshold = 250.0;
  Severity severity = Severity::Warn;
  bool enabled = true;
};

struct RateLimit {
  int rpm = 6000;
  int burst = 200;
  std::optional<int> penalty_sec = 30;
};

struct RouteConfig {
  std::string path = "/v1/metrics";
  std::string method = "POST";
  Endpoint upstream{};
  RateLimit limit{};
  std::vector<std::string> middlewares = {"auth", "ratelimit"};
};

struct AuditEntry {
  int64_t seq = 1;
  std::string actor = "alice";
  std::string action = "deploy";
  std::map<std::string, std::string> labels = {{"env", "prod"}};
};

struct FeatureFlag {
  std::string key = "fast_path";
  bool enabled = true;
  double rollout_pct = 100.0;
  std::vector<std::string> allowlist = {"tenant-a"};
};

struct DeploymentSpec {
  ServiceMeta meta{};
  RetryPolicy retry{};
  std::vector<RouteConfig> routes = {RouteConfig{}};
  std::vector<FeatureFlag> flags = {FeatureFlag{}};
};

struct TelemetryBatch {
  ServiceMeta meta{};
  std::vector<MetricSample> samples = {MetricSample{}};
  std::vector<AlertRule> alerts = {AlertRule{}};
  std::map<std::string, std::string> tags = {{"shard", "07"}};
};

struct ClusterSnapshot {
  std::string cluster_id = "prod-west-1";
  UserProfile owner{};
  DeploymentSpec deployment{};
  TelemetryBatch telemetry{};
  std::vector<AuditEntry> audit_log = {AuditEntry{}};
  std::optional<std::string> notes = "healthy";
};
"""


def generate_suite_tu(
    suite_name: str,
    backend: str = "generic",
    *,
    suite_header: str | None = None,
) -> str:
    """Generate deterministic C++ benchmark TU for generic, rfl, or glaze backends."""
    name = suite_name.strip().lower()
    if name not in SUITE_NAMES:
        raise ValueError(
            f"Unknown suite {suite_name!r}; expected one of: {', '.join(SUITE_NAMES)}"
        )
    be = backend.strip().lower()
    if be not in ("generic", "rfl", "glaze"):
        raise ValueError(
            f"Unknown suite backend {backend!r}; expected generic, rfl, or glaze"
        )

    if be == "generic":
        extra_inc = f"#include <{suite_header}>\n" if suite_header else ""
        if name == "minimal":
            return (
                (extra_inc or "#include <cstddef>\n")
                + "int bssan_matrix_minimal() { return 0; }\n"
            )
        if name == "medium":
            return f"""\
{extra_inc}#include <cstddef>
#include <cstdint>
#include <map>
#include <optional>
#include <string>
#include <vector>

namespace bssan_suite {{

{_generate_medium_structs()}

template <class T>
std::size_t touch_value(const T& val) {{
  T copy = val;
  return sizeof(copy);
}}

std::size_t run_medium() {{
  return touch_value(UserProfile{{}}) +
         touch_value(DeploymentSpec{{}}) +
         touch_value(TelemetryBatch{{}}) +
         touch_value(ClusterSnapshot{{}});
}}

}}  // namespace bssan_suite
"""
        n_fields = 64 if name == "wide64" else 128
        fields = _generate_wide_struct_fields(n_fields)
        return f"""\
{extra_inc}#include <cstddef>
#include <optional>
#include <string>

namespace bssan_suite {{

struct WideStruct{n_fields} {{
{fields}
}};

std::size_t run_wide{n_fields}() {{
  WideStruct{n_fields} a{{}};
  WideStruct{n_fields} b = a;
  return sizeof(b) + static_cast<std::size_t>(b.f_000);
}}

}}  // namespace bssan_suite
"""

    if be == "rfl":
        if name == "minimal":
            return (
                "#include <rfl/json.hpp>\n"
                "int bssan_matrix_minimal() { return 0; }\n"
            )
        if name == "medium":
            return f"""\
#include <cstdint>
#include <map>
#include <optional>
#include <rfl/json.hpp>
#include <string>
#include <vector>

namespace bssan_suite {{

{_generate_medium_structs()}

template <class T>
std::size_t roundtrip(const T& val) {{
  const auto encoded = rfl::json::write(val);
  const auto decoded = rfl::json::read<T>(encoded);
  if (!decoded) return 0;
  return rfl::json::write(*decoded).size();
}}

std::size_t run_medium() {{
  return roundtrip(UserProfile{{}}) +
         roundtrip(DeploymentSpec{{}}) +
         roundtrip(TelemetryBatch{{}}) +
         roundtrip(ClusterSnapshot{{}});
}}

}}  // namespace bssan_suite
"""
        n_fields = 64 if name == "wide64" else 128
        fields = _generate_wide_struct_fields(n_fields)
        return f"""\
#include <optional>
#include <rfl/json.hpp>
#include <string>

namespace bssan_suite {{

struct WideStruct{n_fields} {{
{fields}
}};

std::size_t run_wide{n_fields}() {{
  WideStruct{n_fields} v{{}};
  const auto encoded = rfl::json::write(v);
  const auto decoded = rfl::json::read<WideStruct{n_fields}>(encoded);
  if (!decoded) return 0;
  return rfl::json::write(*decoded).size();
}}

}}  // namespace bssan_suite
"""

    if name == "minimal":
        return (
            "#include <glaze/glaze.hpp>\n"
            "int bssan_matrix_minimal() { return 0; }\n"
        )

    glaze_preamble = """\
#ifndef GLAZE_BENCH_STRICT
#define GLAZE_BENCH_STRICT 1
#endif
inline constexpr glz::opts kReadOpts{
    .error_on_unknown_keys = true,
    .skip_null_members = true,
    .error_on_missing_keys = (GLAZE_BENCH_STRICT != 0),
};
inline constexpr glz::opts kWriteOpts{
    .skip_null_members = true,
};
"""
    if name == "medium":
        return f"""\
#include <cstdint>
#include <glaze/glaze.hpp>
#include <map>
#include <optional>
#include <string>
#include <vector>

namespace bssan_suite {{

{_generate_medium_structs()}

{glaze_preamble}

}}  // namespace bssan_suite

template <>
struct glz::meta<bssan_suite::Severity> {{
  using enum bssan_suite::Severity;
  static constexpr auto value = enumerate(Debug, Info, Warn, Error);
}};

template <>
struct glz::meta<bssan_suite::Region> {{
  using enum bssan_suite::Region;
  static constexpr auto value = enumerate(UsEast, UsWest, EuCentral, ApSouth);
}};

namespace bssan_suite {{

template <class T>
std::size_t roundtrip(const T& val) {{
  auto encoded = glz::write<kWriteOpts>(val);
  if (!encoded) return 0;
  T decoded{{}};
  auto ec = glz::read<kReadOpts>(decoded, *encoded);
  if (ec) return 0;
  auto reencoded = glz::write<kWriteOpts>(decoded);
  return reencoded ? reencoded->size() : 0;
}}

std::size_t run_medium() {{
  return roundtrip(UserProfile{{}}) +
         roundtrip(DeploymentSpec{{}}) +
         roundtrip(TelemetryBatch{{}}) +
         roundtrip(ClusterSnapshot{{}});
}}

}}  // namespace bssan_suite
"""

    n_fields = 64 if name == "wide64" else 128
    fields = _generate_wide_struct_fields(n_fields)
    return f"""\
#include <glaze/glaze.hpp>
#include <optional>
#include <string>

namespace bssan_suite {{

struct WideStruct{n_fields} {{
{fields}
}};

{glaze_preamble}

std::size_t run_wide{n_fields}() {{
  WideStruct{n_fields} v{{}};
  auto encoded = glz::write<kWriteOpts>(v);
  if (!encoded) return 0;
  WideStruct{n_fields} decoded{{}};
  auto ec = glz::read<kReadOpts>(decoded, *encoded);
  if (ec) return 0;
  auto reencoded = glz::write<kWriteOpts>(decoded);
  return reencoded ? reencoded->size() : 0;
}}

}}  // namespace bssan_suite
"""


# =============================================================================
# Spec Parsers & Checkpoint / Merge Helpers
# =============================================================================


def parse_ref_specs(raw_refs: list[str]) -> list[tuple[str, str]]:
    """Parse repeatable / comma-separated `label=ref` or bare `ref` specs."""
    out: list[tuple[str, str]] = []
    seen_labels: dict[str, int] = {}
    for item in raw_refs:
        for tok in item.split(","):
            s = tok.strip()
            if not s:
                continue
            if "=" in s:
                lbl, spec = s.split("=", 1)
                lbl = lbl.strip()
                spec = spec.strip()
            else:
                spec = s
                lbl = Path(s).name if Path(s).exists() else s.split("/")[-1]
            if not lbl:
                lbl = spec
            if lbl in seen_labels:
                seen_labels[lbl] += 1
                lbl = f"{lbl}_{seen_labels[lbl]}"
            else:
                seen_labels[lbl] = 1
            out.append((lbl, spec))
    return out


def parse_compiler_specs(raw: str) -> list[tuple[str, str, list[str]]]:
    """Parse comma-separated `compiler[:flags]` -> [(label, compiler_bin, flags)]."""
    specs: list[tuple[str, str, list[str]]] = []
    for tok in raw.split(","):
        s = tok.strip()
        if not s:
            continue
        if ":" in s:
            comp, flag_str = s.split(":", 1)
            comp = comp.strip()
            flags = shlex.split(flag_str.strip()) if flag_str.strip() else []
            label = (
                f"{Path(comp).name}:{flag_str.strip()}"
                if flag_str.strip()
                else Path(comp).name
            )
        else:
            comp = s
            flags = ["-O2"]
            label = f"{Path(comp).name}:-O2"
        specs.append((label, comp, flags))
    return specs


def parse_tu_specs(raw_tus: list[str]) -> list[tuple[str, Path]]:
    """Parse repeatable `[label=]path` TU specs."""
    out: list[tuple[str, Path]] = []
    for item in raw_tus:
        s = item.strip()
        if not s:
            continue
        if "=" in s and not Path(s).exists():
            lbl, pstr = s.split("=", 1)
            p = Path(pstr.strip()).resolve()
            out.append((lbl.strip() or p.stem, p))
        else:
            p = Path(s).resolve()
            out.append((p.stem, p))
    return out


def parse_suite_selection(suite_arg: str) -> list[str]:
    raw = suite_arg.strip().lower()
    if raw in ("none", "off", ""):
        return []
    if raw == "all":
        return list(SUITE_NAMES)
    out: list[str] = []
    for tok in raw.split(","):
        s = tok.strip()
        if not s:
            continue
        if s not in SUITE_NAMES:
            raise ValueError(
                f"Unknown suite {s!r}; expected 'all', 'none', or subset of: {', '.join(SUITE_NAMES)}"
            )
        if s not in out:
            out.append(s)
    return out


def parse_only_variants(raw_only: list[str] | None) -> set[str]:
    out: set[str] = set()
    for item in raw_only or []:
        for tok in item.split(","):
            s = tok.strip()
            if s:
                out.add(s)
    return out


def resolve_glaze_include_dir(
    explicit: str | None, *, default_glaze_include: Path | None = None
) -> Path | None:
    if explicit and explicit != "__AUTO__":
        p = Path(explicit).resolve()
        if (p / "include" / "glaze" / "glaze.hpp").is_file():
            return (p / "include").resolve()
        return p
    if default_glaze_include and (default_glaze_include / "glaze" / "glaze.hpp").is_file():
        return default_glaze_include.resolve()
    return None


def _is_clang_compiler(comp: str) -> bool:
    return "clang" in Path(comp).name.lower()


def _pct_delta(base: float | int | None, cur: float | int | None) -> float | None:
    if base is None or cur is None or base == 0:
        return None
    return round(((float(cur) - float(base)) / float(base)) * 100.0, 1)


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.parent / f".{path.name}.tmp.{os.getpid()}"
    tmp_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp_path, path)


def recompute_matrix_deltas(report: dict[str, Any]) -> dict[str, Any]:
    """Recompute delta_wall_pct / delta_rss_pct / delta_obj_pct vs first variant per (compiler, tu)."""
    variants = list(report.get("variants") or [])
    var_order = {v["label"]: i for i, v in enumerate(variants)}
    rows = list(report.get("rows") or [])

    groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    grp_order: list[tuple[str, str]] = []
    for r in rows:
        gk = (str(r.get("compiler") or ""), str(r.get("tu") or ""))
        if gk not in groups:
            grp_order.append(gk)
            groups[gk] = []
        groups[gk].append(r)

    ordered_rows: list[dict[str, Any]] = []
    for gk in grp_order:
        grows = sorted(
            groups[gk],
            key=lambda r: var_order.get(str(r.get("variant") or ""), 9999),
        )
        base_cell: dict[str, Any] | None = None
        for r in grows:
            if base_cell is None:
                base_cell = r
                r["delta_wall_pct"] = 0.0 if r.get("ok") else None
                r["delta_rss_pct"] = 0.0 if r.get("ok") else None
                r["delta_obj_pct"] = 0.0 if r.get("ok") else None
            elif r.get("ok") and base_cell.get("ok"):
                r["delta_wall_pct"] = _pct_delta(base_cell.get("wall_s"), r.get("wall_s"))
                r["delta_rss_pct"] = _pct_delta(base_cell.get("rss_mb"), r.get("rss_mb"))
                r["delta_obj_pct"] = _pct_delta(base_cell.get("obj_bytes"), r.get("obj_bytes"))
            else:
                r["delta_wall_pct"] = None
                r["delta_rss_pct"] = None
                r["delta_obj_pct"] = None
            ordered_rows.append(r)

    report["rows"] = ordered_rows
    return report


def merge_matrix_reports(
    existing: dict[str, Any], incoming: dict[str, Any]
) -> dict[str, Any]:
    """Merge incoming matrix cells into an existing matrix report and recompute deltas."""
    merged = json.loads(json.dumps(existing))
    merged["schema_version"] = SCHEMA_VERSION
    merged["tool"] = "bssan"
    merged["subcommand"] = "matrix"
    if incoming.get("suite_kind"):
        merged["suite_kind"] = incoming["suite_kind"]
    merged["stats_enabled"] = bool(
        existing.get("stats_enabled") or incoming.get("stats_enabled")
    )

    # Merge variants preserving existing baseline order, updating matching labels
    v_list: list[dict[str, Any]] = list(merged.get("variants") or [])
    v_idx = {v["label"]: i for i, v in enumerate(v_list)}
    for iv in incoming.get("variants") or []:
        lbl = iv["label"]
        if lbl in v_idx:
            v_list[v_idx[lbl]] = dict(iv)
        else:
            v_idx[lbl] = len(v_list)
            v_list.append(dict(iv))
    merged["variants"] = v_list

    for key in ("compilers", "tus"):
        cur = list(merged.get(key) or [])
        for item in incoming.get(key) or []:
            if item not in cur:
                cur.append(item)
        merged[key] = cur

    # Merge rows keyed by (compiler, tu, variant)
    row_map: dict[tuple[str, str, str], dict[str, Any]] = {}
    row_keys: list[tuple[str, str, str]] = []
    for r in merged.get("rows") or []:
        k = (str(r.get("compiler") or ""), str(r.get("tu") or ""), str(r.get("variant") or ""))
        row_map[k] = r
        row_keys.append(k)
    for r in incoming.get("rows") or []:
        k = (str(r.get("compiler") or ""), str(r.get("tu") or ""), str(r.get("variant") or ""))
        if k not in row_map:
            row_keys.append(k)
        row_map[k] = r
    merged["rows"] = [row_map[k] for k in row_keys]

    if incoming.get("preflight"):
        merged["preflight"] = incoming["preflight"]
    return recompute_matrix_deltas(merged)


# =============================================================================
# Fail-Fast Preflight + Single-Threaded Matrix Execution Engine
# =============================================================================


def _run_syntax_preflight(
    variants: list[dict[str, Any]],
    first_tu_entry: dict[str, Any],
    compiler_specs: list[tuple[str, str, list[str]]],
    extra_flags: list[str],
    timeout_s: float | None,
) -> list[dict[str, Any]]:
    """Run `-fsyntax-only` across active variants on the first TU to fail broken refs fast."""
    preflight_comp = None
    for _, comp_bin, _ in compiler_specs:
        if shutil.which(comp_bin):
            preflight_comp = comp_bin
            if _is_clang_compiler(comp_bin):
                break
    if not preflight_comp:
        return []

    results: list[dict[str, Any]] = []
    for v in variants:
        tu_path: Path | None = first_tu_entry.get(v["backend"])
        if tu_path is None:
            continue
        inc_flags = [f"-I{tu_path.parent.resolve()}"]
        for inc in v["include_dirs"]:
            if inc.resolve() != tu_path.parent.resolve():
                inc_flags.append(f"-I{inc.resolve()}")
        def_flags = [f"-D{d}" for d in v["defines"]]
        cmd = [
            preflight_comp,
            "-fsyntax-only",
            f"-std={v['std']}",
            *inc_flags,
            *def_flags,
            *extra_flags,
            str(tu_path),
        ]
        proc = run_subprocess_guarded(cmd, timeout_s=timeout_s)
        ok = (not proc.timed_out) and (proc.returncode == 0)
        err_lines = [
            ln
            for ln in proc.stderr.splitlines()
            if "TimeoutError:" in ln or "error:" in ln or "fatal error:" in ln
        ]
        results.append(
            {
                "variant": v["label"],
                "tu": first_tu_entry["label"],
                "compiler": preflight_comp,
                "ok": ok,
                "timed_out": proc.timed_out,
                "error": "" if ok else "\n".join((err_lines or proc.stderr.splitlines())[:8]),
            }
        )
    return results


def _compile_matrix_cell(
    *,
    tu_label: str,
    tu_path: Path,
    variant_label: str,
    compiler_label: str,
    compiler_bin: str,
    compiler_flags: list[str],
    std: str,
    include_dirs: list[Path],
    defines: list[str],
    extra_flags: list[str],
    collect_stats: bool,
    granularity: int,
    tmp_dir: Path,
    timeout_s: float | None = DEFAULT_TIMEOUT_S,
) -> dict[str, Any]:
    """Run one sequential (-j1) compile cell: timed wall/RSS/obj + optional clang stats/trace."""
    safe = re.sub(
        r"[^A-Za-z0-9._-]+", "_", f"{tu_label}_{variant_label}_{compiler_label}"
    )[:80]
    obj_path = tmp_dir / f"{safe}.o"

    inc_flags = [f"-I{tu_path.parent.resolve()}"]
    for inc in include_dirs:
        if inc.resolve() != tu_path.parent.resolve():
            inc_flags.append(f"-I{inc.resolve()}")
    def_flags = [f"-D{d}" for d in defines]

    base_cmd = [
        compiler_bin,
        *compiler_flags,
        f"-std={std}",
        *inc_flags,
        *def_flags,
        *extra_flags,
        "-c",
        str(tu_path),
        "-o",
        str(obj_path),
    ]

    proc, timing = run_timed_subprocess(base_cmd, timeout_s=timeout_s)
    if proc.timed_out or proc.returncode != 0:
        err_lines = [
            ln
            for ln in proc.stderr.splitlines()
            if "TimeoutError:" in ln or "error:" in ln or "fatal error:" in ln
        ]
        return {
            "tu": tu_label,
            "variant": variant_label,
            "compiler": compiler_label,
            "ok": False,
            "timed_out": proc.timed_out,
            "status": "TIMEOUT" if proc.timed_out else "FAIL",
            "error": "\n".join((err_lines or proc.stderr.splitlines())[:8]),
            "wall_s": timing.get("wall_s"),
            "user_s": timing.get("user_s"),
            "sys_s": timing.get("sys_s"),
            "rss_mb": timing.get("rss_mb"),
        }

    obj_info = inspect_object_symbols(obj_path, compiler_bin, top_n=5, timeout_s=timeout_s)
    secs = obj_info.get("sections") or {}

    ast_stats: dict[str, int] = {}
    trace_totals: dict[str, float] = {}
    max_depth: int | None = None

    if collect_stats and _is_clang_compiler(compiler_bin):
        stats_obj = tmp_dir / f"{safe}_stats.o"
        trace_path = tmp_dir / f"{safe}_trace.json"
        stats_cmd = [
            compiler_bin,
            *compiler_flags,
            f"-std={std}",
            *inc_flags,
            *def_flags,
            *extra_flags,
            "-Xclang",
            "-print-stats",
            f"-ftime-trace={trace_path}",
            f"-ftime-trace-granularity={granularity}",
            "-c",
            str(tu_path),
            "-o",
            str(stats_obj),
        ]
        sproc = run_subprocess_guarded(stats_cmd, timeout_s=timeout_s)
        if not sproc.timed_out and sproc.returncode == 0:
            ast_stats = parse_clang_print_stats(sproc.stderr)
            tr = parse_time_trace(
                trace_path, top_n=8, display_roots=include_dirs, clang=compiler_bin
            )
            trace_totals = tr.get("totals_ms") or {}
            max_depth = tr.get("max_instantiation_depth")
        for p in (stats_obj, trace_path):
            try:
                if p.exists():
                    p.unlink()
            except OSError:
                pass

    try:
        if obj_path.exists():
            obj_path.unlink()
    except OSError:
        pass

    return {
        "tu": tu_label,
        "variant": variant_label,
        "compiler": compiler_label,
        "ok": True,
        "timed_out": False,
        "status": "OK",
        "error": "",
        "wall_s": timing.get("wall_s"),
        "user_s": timing.get("user_s"),
        "sys_s": timing.get("sys_s"),
        "rss_mb": timing.get("rss_mb"),
        "obj_bytes": obj_info.get("obj_bytes"),
        "sections": secs,
        "text_bytes": secs.get(".text"),
        "strtab_bytes": secs.get(".strtab"),
        "debug_bytes": secs.get(".debug"),
        "ast_alloc_bytes": ast_stats.get("ast_alloc_bytes"),
        "class_tpl_specs": ast_stats.get("class_tpl_specs"),
        "template_spec_types": ast_stats.get("template_spec_types"),
        "subst_tpl_parm_types": ast_stats.get("subst_tpl_parm_types"),
        "max_cfg_blocks": ast_stats.get("max_cfg_blocks"),
        "max_instantiation_depth": max_depth,
        "fe_ms": trace_totals.get("Frontend"),
        "be_ms": trace_totals.get("Backend"),
        "exec_ms": trace_totals.get("ExecuteCompiler"),
    }


def run_matrix(
    *,
    ref_specs: list[tuple[str, str]],
    compiler_specs: list[tuple[str, str, list[str]]],
    suites: list[str],
    custom_tus: list[tuple[str, Path]],
    repo_path: Path | None = None,
    glaze_include: Path | None = None,
    suite_kind: str = "generic",
    suite_header: str | None = None,
    std: str = "c++20",
    preset: str = "default",
    extra_includes: list[Path] | None = None,
    defines: list[str] | None = None,
    extra_flags: list[str] | None = None,
    tu_flags: list[str] | None = None,
    collect_stats: bool = True,
    granularity: int = 25,
    keep_tmp: bool = False,
    preflight: bool = True,
    only_variants: set[str] | None = None,
    existing_report: dict[str, Any] | None = None,
    checkpoint_path: Path | None = None,
    timeout_s: float | None = DEFAULT_TIMEOUT_S,
    progress: bool = False,
) -> dict[str, Any]:
    """Run the full single-threaded compile-time & Peak-RSS benchmark matrix."""
    if not ref_specs and glaze_include is None:
        raise ValueError("Specify at least one --refs entry (or --with-glaze)")
    if not suites and not custom_tus:
        raise ValueError("Specify at least one --suite or --tu")
    if (
        suite_kind == "generic"
        and suites
        and not (suite_header and str(suite_header).strip())
        and (ref_specs or glaze_include is None)
    ):
        raise ValueError(
            "--suite-kind generic with --suite requires --suite-header <hdr.hpp> "
            "(otherwise generated TUs only compile stdlib headers and never include your library). "
            "Pass --suite-header <hdr.hpp>, --tu <file.cpp> --suite none, or --suite-kind rfl."
        )

    if keep_tmp:
        tmp_root = Path(tempfile.mkdtemp(prefix="bssan-matrix-"))
        cleanup = None
    else:
        cleanup = tempfile.TemporaryDirectory(prefix="bssan-matrix-")
        tmp_root = Path(cleanup.name)

    try:
        all_labels = [lbl for lbl, _ in ref_specs] + (["glaze"] if glaze_include is not None else [])
        if only_variants:
            unknown = sorted(only_variants - set(all_labels))
            if unknown:
                raise ValueError(
                    f"--only specified unknown variant(s) {unknown}; available: {all_labels}"
                )

        variants: list[dict[str, Any]] = []
        for idx, (lbl, spec) in enumerate(ref_specs):
            if only_variants and lbl not in only_variants:
                continue
            vdir, rev, exported = resolve_ref_or_path_readonly(
                spec, repo_path, tmp_root, slug=f"{idx}_{lbl}", timeout_s=timeout_s
            )
            inc_dirs = detect_include_dirs_for_repo(vdir)
            for ei in extra_includes or []:
                if ei.resolve() not in inc_dirs:
                    inc_dirs.append(ei.resolve())
            variants.append(
                {
                    "label": lbl,
                    "spec": spec,
                    "rev": rev,
                    "backend": "primary",
                    "path": str(vdir),
                    "exported": exported,
                    "include_dirs": inc_dirs,
                    "std": std,
                    "defines": list(defines or []),
                }
            )

        if glaze_include is not None and (not only_variants or "glaze" in only_variants):
            g_inc = [glaze_include.resolve()]
            for ei in extra_includes or []:
                if ei.resolve() not in g_inc:
                    g_inc.append(ei.resolve())
            variants.append(
                {
                    "label": "glaze",
                    "spec": str(glaze_include),
                    "rev": "local",
                    "backend": "glaze",
                    "path": str(glaze_include),
                    "exported": False,
                    "include_dirs": g_inc,
                    "std": "c++23",
                    "defines": [*list(defines or []), "GLAZE_BENCH_STRICT=1"],
                }
            )

        suite_dir = tmp_root / "suites"
        suite_dir.mkdir(parents=True, exist_ok=True)
        tu_entries: list[dict[str, Any]] = []
        for sname in suites:
            prim_tu = suite_dir / f"primary_{sname}.cpp"
            prim_tu.write_text(
                generate_suite_tu(sname, backend=suite_kind, suite_header=suite_header),
                encoding="utf-8",
            )
            glz_tu: Path | None = None
            if glaze_include is not None:
                glz_tu = suite_dir / f"glz_{sname}.cpp"
                glz_tu.write_text(
                    generate_suite_tu(sname, backend="glaze"), encoding="utf-8"
                )
            tu_entries.append(
                {
                    "label": sname,
                    "kind": "suite",
                    "primary": prim_tu,
                    "glaze": glz_tu,
                }
            )
        for lbl, p in custom_tus:
            tu_entries.append(
                {
                    "label": lbl,
                    "kind": "custom",
                    "primary": p,
                    "glaze": None,
                }
            )

        preset_extra = (
            resolve_preset_flags(preset, opt="") if preset != "default" else []
        )
        all_extra = [*preset_extra, *(extra_flags or []), *(tu_flags or [])]

        def _build_snapshot(
            cur_rows: list[dict[str, Any]],
            preflight_res: list[dict[str, Any]],
            preflight_failed: bool = False,
        ) -> dict[str, Any]:
            incoming: dict[str, Any] = {
                "schema_version": SCHEMA_VERSION,
                "tool": "bssan",
                "subcommand": "matrix",
                "suite_kind": suite_kind,
                "tmp_dir": str(tmp_root) if keep_tmp else None,
                "preflight": preflight_res,
                "preflight_failed": preflight_failed,
                "variants": [
                    {
                        "label": v["label"],
                        "spec": v["spec"],
                        "rev": v["rev"],
                        "backend": suite_kind if v["backend"] == "primary" else v["backend"],
                    }
                    for v in variants
                ],
                "compilers": [lbl for lbl, _, _ in compiler_specs],
                "tus": [e["label"] for e in tu_entries],
                "stats_enabled": collect_stats,
                "rows": list(cur_rows),
            }
            if existing_report is not None:
                out = merge_matrix_reports(existing_report, incoming)
                out["preflight_failed"] = preflight_failed
                return out
            return recompute_matrix_deltas(incoming)

        # Fail-fast `-fsyntax-only` preflight on first TU
        preflight_res: list[dict[str, Any]] = []
        if preflight and tu_entries and variants:
            if progress:
                print(
                    f"[bssan matrix] preflight ({len(variants)} variant(s) x {len(compiler_specs)} compiler(s))...",
                    file=sys.stderr,
                    flush=True,
                )
            preflight_res = _run_syntax_preflight(
                variants, tu_entries[0], compiler_specs, all_extra, timeout_s
            )
            failed_pf = [p for p in preflight_res if not p["ok"]]
            if failed_pf:
                if progress:
                    print(
                        f"[bssan matrix] preflight FAILED ({len(failed_pf)} cell(s))",
                        file=sys.stderr,
                        flush=True,
                    )
                snap = _build_snapshot([], preflight_res, preflight_failed=True)
                if checkpoint_path is not None:
                    _atomic_write_json(checkpoint_path, snap)
                return snap

        work_build = tmp_root / "build"
        work_build.mkdir(parents=True, exist_ok=True)

        total_cells = len(compiler_specs) * len(tu_entries) * len(variants)
        done_cells = 0
        rows: list[dict[str, Any]] = []
        for comp_lbl, comp_bin, comp_flags in compiler_specs:
            if not shutil.which(comp_bin):
                for tu_e in tu_entries:
                    for v in variants:
                        done_cells += 1
                        rows.append(
                            {
                                "tu": tu_e["label"],
                                "variant": v["label"],
                                "compiler": comp_lbl,
                                "ok": False,
                                "timed_out": False,
                                "status": "MISSING_COMPILER",
                                "error": f"compiler '{comp_bin}' not found on PATH",
                            }
                        )
                if progress:
                    print(
                        f"[bssan matrix {done_cells}/{total_cells}] {comp_lbl}: MISSING_COMPILER ({comp_bin})",
                        file=sys.stderr,
                        flush=True,
                    )
                if checkpoint_path is not None:
                    _atomic_write_json(checkpoint_path, _build_snapshot(rows, preflight_res))
                continue

            for tu_e in tu_entries:
                for v in variants:
                    done_cells += 1
                    tu_path: Path | None = tu_e.get(v["backend"])
                    if tu_path is None:
                        cell = {
                            "tu": tu_e["label"],
                            "variant": v["label"],
                            "compiler": comp_lbl,
                            "ok": False,
                            "timed_out": False,
                            "status": "N/A",
                            "error": "custom TU not applicable to glaze backend",
                        }
                        rows.append(cell)
                    else:
                        cell = _compile_matrix_cell(
                            tu_label=tu_e["label"],
                            tu_path=tu_path,
                            variant_label=v["label"],
                            compiler_label=comp_lbl,
                            compiler_bin=comp_bin,
                            compiler_flags=comp_flags,
                            std=v["std"],
                            include_dirs=v["include_dirs"],
                            defines=v["defines"],
                            extra_flags=all_extra,
                            collect_stats=collect_stats,
                            granularity=granularity,
                            tmp_dir=work_build,
                            timeout_s=timeout_s,
                        )
                        rows.append(cell)

                    if progress:
                        w_s = (
                            f"{cell['wall_s']:.2f}s"
                            if cell.get("wall_s") is not None
                            else "-"
                        )
                        r_s = (
                            f"{cell['rss_mb']:.0f} MB"
                            if cell.get("rss_mb") is not None
                            else "-"
                        )
                        o_s = (
                            fmt_kb(cell.get("obj_bytes"))
                            if cell.get("obj_bytes") is not None
                            else "-"
                        )
                        print(
                            f"[bssan matrix {done_cells}/{total_cells}] "
                            f"{tu_e['label']} · {v['label']} · {comp_lbl}  "
                            f"{w_s}  {r_s}  .o={o_s}  {cell.get('status', 'OK')}",
                            file=sys.stderr,
                            flush=True,
                        )

                    # Per-row atomic JSON checkpoint
                    if checkpoint_path is not None:
                        _atomic_write_json(
                            checkpoint_path, _build_snapshot(rows, preflight_res)
                        )

        final_report = _build_snapshot(rows, preflight_res, preflight_failed=False)
        if checkpoint_path is not None:
            _atomic_write_json(checkpoint_path, final_report)
        return final_report
    finally:
        if cleanup is not None:
            cleanup.cleanup()


# =============================================================================
# Formatting (Terminal & Markdown)
# =============================================================================


def _fmt_pct_cell(dp: float | None, is_base: bool, c: Colors) -> str:
    if is_base:
        return c.dim("base")
    if dp is None:
        return "-"
    s = f"{dp:+.1f}%"
    if dp <= -2.0:
        return c.green(s)
    if dp >= 2.0:
        return c.red(s)
    return c.dim(s)


def format_matrix_report(
    report: dict[str, Any],
    *,
    markdown: bool = False,
    colors: Colors | None = None,
) -> str:
    c = colors or Colors(False)
    lines: list[str] = []

    if report.get("preflight_failed"):
        lines.append(
            c.bold(c.red("=== BSSan Matrix Preflight FAILED (-fsyntax-only fail-fast) ==="))
            if not markdown
            else "## BSSan Matrix Preflight FAILED (`-fsyntax-only`)"
        )
        for pf in report.get("preflight") or []:
            st = "PASS" if pf["ok"] else ("TIMEOUT" if pf.get("timed_out") else "FAIL")
            if markdown:
                lines.append(f"- `{pf['variant']}` on `{pf['tu']}`: **{st}**")
            else:
                col = c.green if pf["ok"] else c.red
                lines.append(f"  {pf['variant']:<16} ({pf['tu']}): {col(st)}")
            if not pf["ok"] and pf.get("error"):
                for eln in pf["error"].splitlines()[:4]:
                    lines.append(f"    {eln}")
        lines.append("")
        return "\n".join(lines)

    rows: list[dict[str, Any]] = list(report.get("rows") or [])
    variants = list(report.get("variants") or [])
    base_label = variants[0]["label"] if variants else ""

    groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for r in rows:
        gk = (str(r.get("compiler") or ""), str(r.get("tu") or ""))
        groups.setdefault(gk, []).append(r)

    has_stats = any(
        r.get("ast_alloc_bytes") is not None or r.get("fe_ms") is not None for r in rows
    )

    if markdown:
        lines.append("## BSSan Compile-Time & Peak-RSS Matrix")
        lines.append("")
        if variants:
            v_str = " | ".join(
                f"**{v['label']}** (`{v['spec']}` @ `{v['rev']}`)" for v in variants
            )
            lines.append(v_str)
            lines.append("")
        cols = [
            "Compiler",
            "TU",
            "Variant",
            "Wall",
            "Δ Wall",
            "RSS",
            ".o",
            ".text",
            ".strtab",
        ]
        if has_stats:
            cols.extend(
                [
                    "AST",
                    "ClsTpl",
                    "TplTyp",
                    "Subst",
                    "MaxCFG",
                    "Depth",
                    "FE ms",
                    "BE ms",
                ]
            )
        lines.append("| " + " | ".join(cols) + " |")
        lines.append(
            "| "
            + " | ".join("---" if i < 3 else "---:" for i in range(len(cols)))
            + " |"
        )
        for (comp, tu), grows in groups.items():
            for idx, r in enumerate(grows):
                is_base = idx == 0 or r.get("variant") == base_label
                if not r.get("ok"):
                    pad_cols = ["-"] * (len(cols) - 4)
                    lines.append(
                        f"| `{comp}` | `{tu}` | `{r['variant']}` | {r.get('status', 'FAIL')} | "
                        + " | ".join(pad_cols)
                        + " |"
                    )
                    continue
                dw = (
                    "base"
                    if is_base
                    else (
                        f"{r['delta_wall_pct']:+.1f}%"
                        if r.get("delta_wall_pct") is not None
                        else "-"
                    )
                )
                rss_s = f"{r['rss_mb']:.0f} MB" if r.get("rss_mb") is not None else "-"
                vals = [
                    f"`{comp}`",
                    f"`{tu}`",
                    f"`{r['variant']}`",
                    f"{r['wall_s']:.2f}s" if r.get("wall_s") is not None else "-",
                    dw,
                    rss_s,
                    fmt_kb(r.get("obj_bytes")),
                    fmt_kb(r.get("text_bytes")),
                    fmt_kb(r.get("strtab_bytes")),
                ]
                if has_stats:
                    vals.extend(
                        [
                            fmt_mb(r.get("ast_alloc_bytes")),
                            fmt_int(r.get("class_tpl_specs")),
                            fmt_int(r.get("template_spec_types")),
                            fmt_int(r.get("subst_tpl_parm_types")),
                            fmt_int(r.get("max_cfg_blocks")),
                            fmt_int(r.get("max_instantiation_depth")),
                            f"{r['fe_ms']:.0f}" if r.get("fe_ms") is not None else "-",
                            f"{r['be_ms']:.0f}" if r.get("be_ms") is not None else "-",
                        ]
                    )
                lines.append("| " + " | ".join(vals) + " |")
        lines.append("")
        return "\n".join(lines) + "\n"

    lines.append(c.bold("=== BSSan Compile-Time & Peak-RSS Matrix (-j1) ==="))
    for v in variants:
        lines.append(f"  {c.bold(v['label']):<14} : {v['spec']} ({v['rev']})")
    if report.get("tmp_dir"):
        lines.append(f"  {'tmp_dir':<14} : {report['tmp_dir']}")

    for (comp, tu), grows in groups.items():
        lines.append(c.bold(c.cyan(f"\n[{comp}] TU: {tu}")))
        if has_stats:
            hdr = (
                f"  {'Variant':<14} {'Wall':>7} {'ΔWall':>8} {'RSS':>8} "
                f"{'.o':>9} {'.text':>9} {'.strtab':>9} "
                f"{'AST':>8} {'ClsTpl':>7} {'TplTyp':>8} {'Subst':>8} "
                f"{'MaxCFG':>6} {'Dep':>4} {'FE ms':>7} {'BE ms':>7}"
            )
            sep = (
                f"  {'-'*14} {'-'*7} {'-'*8} {'-'*8} "
                f"{'-'*9} {'-'*9} {'-'*9} "
                f"{'-'*8} {'-'*7} {'-'*8} {'-'*8} "
                f"{'-'*6} {'-'*4} {'-'*7} {'-'*7}"
            )
        else:
            hdr = (
                f"  {'Variant':<14} {'Wall':>7} {'ΔWall':>8} {'RSS':>8} "
                f"{'ΔRSS':>8} {'.o':>9} {'.text':>9} {'.strtab':>9}"
            )
            sep = (
                f"  {'-'*14} {'-'*7} {'-'*8} {'-'*8} "
                f"{'-'*8} {'-'*9} {'-'*9} {'-'*9}"
            )
        lines.append(hdr)
        lines.append(sep)
        for idx, r in enumerate(grows):
            is_base = idx == 0 or r.get("variant") == base_label
            v_s = shorten(str(r.get("variant") or ""), 14)
            if not r.get("ok"):
                err = shorten(
                    str(r.get("error") or "").splitlines()[0] if r.get("error") else "",
                    60,
                )
                lines.append(
                    f"  {v_s:<14} {c.red(r.get('status', 'FAIL')):<7}  {c.dim(err)}"
                )
                continue
            wall_s = f"{r['wall_s']:.2f}s" if r.get("wall_s") is not None else "-"
            rss_s = f"{r['rss_mb']:.0f} MB" if r.get("rss_mb") is not None else "-"
            dw_raw = (
                "base"
                if is_base
                else (
                    f"{r['delta_wall_pct']:+.1f}%"
                    if r.get("delta_wall_pct") is not None
                    else "-"
                )
            )
            dw_colored = _fmt_pct_cell(r.get("delta_wall_pct"), is_base, c)
            pad_dw = " " * max(0, 8 - len(dw_raw))

            if has_stats:
                fe_s = f"{r['fe_ms']:.0f}" if r.get("fe_ms") is not None else "-"
                be_s = f"{r['be_ms']:.0f}" if r.get("be_ms") is not None else "-"
                lines.append(
                    f"  {v_s:<14} {wall_s:>7} {pad_dw}{dw_colored} {rss_s:>8} "
                    f"{fmt_kb(r.get('obj_bytes')):>9} {fmt_kb(r.get('text_bytes')):>9} {fmt_kb(r.get('strtab_bytes')):>9} "
                    f"{fmt_mb(r.get('ast_alloc_bytes')):>8} {fmt_int(r.get('class_tpl_specs')):>7} "
                    f"{fmt_int(r.get('template_spec_types')):>8} {fmt_int(r.get('subst_tpl_parm_types')):>8} "
                    f"{fmt_int(r.get('max_cfg_blocks')):>6} {fmt_int(r.get('max_instantiation_depth')):>4} "
                    f"{fe_s:>7} {be_s:>7}"
                )
            else:
                dr_raw = (
                    "base"
                    if is_base
                    else (
                        f"{r['delta_rss_pct']:+.1f}%"
                        if r.get("delta_rss_pct") is not None
                        else "-"
                    )
                )
                dr_colored = _fmt_pct_cell(r.get("delta_rss_pct"), is_base, c)
                pad_dr = " " * max(0, 8 - len(dr_raw))
                lines.append(
                    f"  {v_s:<14} {wall_s:>7} {pad_dw}{dw_colored} {rss_s:>8} "
                    f"{pad_dr}{dr_colored} {fmt_kb(r.get('obj_bytes')):>9} "
                    f"{fmt_kb(r.get('text_bytes')):>9} {fmt_kb(r.get('strtab_bytes')):>9}"
                )
    lines.append("")
    return "\n".join(lines)


# =============================================================================
# CLI
# =============================================================================


def build_matrix_parser(
    prog: str = "bssan matrix", *, default_suite_kind: str = "generic"
) -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog=prog,
        description=(
            "Multi-variant x multi-compiler x multi-TU single-TU compile-time & Peak-RSS "
            "A/B benchmark matrix (fail-fast -fsyntax-only preflight, per-row JSON "
            "checkpointing, --merge/--only, read-only git archive export, optional Glaze)."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument(
        "--refs",
        action="append",
        default=[],
        help="Repeatable or comma-separated `label=ref_or_path` or bare `ref_or_path`",
    )
    ap.add_argument(
        "--only",
        action="append",
        default=[],
        help="Compile only selected variant label(s) (repeatable or comma-separated, e.g. --only proto1,proto2)",
    )
    ap.add_argument(
        "--merge",
        type=Path,
        help="Merge newly run variant rows into an existing matrix JSON file and recompute deltas/SVG",
    )
    ap.add_argument(
        "--no-preflight",
        action="store_true",
        help="Skip fail-fast -fsyntax-only preflight before full compile matrix",
    )
    ap.add_argument(
        "--repo",
        type=Path,
        help="Git repo or bare mirror path for resolving git refs",
    )
    ap.add_argument(
        "--with-glaze",
        nargs="?",
        const="__AUTO__",
        default=None,
        metavar="PATH",
        help="Add Glaze competitor column (pass PATH to glaze include/ dir or rely on adapter default)",
    )
    ap.add_argument(
        "--suite",
        default="minimal,medium,wide64",
        help="Built-in benchmark TUs: comma-separated subset of minimal,medium,wide64,wide128, all, or none (default: minimal,medium,wide64)",
    )
    ap.add_argument(
        "--suite-kind",
        default=default_suite_kind,
        choices=["generic", "rfl"],
        help=f"Built-in suite generator kind: generic (any C++ lib) or rfl (JSON roundtrip; default: {default_suite_kind})",
    )
    ap.add_argument(
        "--suite-header",
        help="Optional header to #include in --suite-kind generic TUs (e.g. mylib/api.hpp)",
    )
    ap.add_argument(
        "--tu",
        action="append",
        default=[],
        metavar="[LABEL=]PATH",
        help="Additional arbitrary C++ TU(s) to benchmark (repeatable)",
    )
    ap.add_argument(
        "--compilers",
        default="clang++:-O2,g++:-O2",
        help="Comma-separated `compiler[:flags]` specs (default: clang++:-O2,g++:-O2)",
    )
    ap.add_argument(
        "-I", dest="includes", action="append", default=[], help="Extra include dir (-I)"
    )
    ap.add_argument(
        "-D",
        dest="defines",
        action="append",
        default=[],
        help="Preprocessor define (-D)",
    )
    ap.add_argument(
        "--std", default="c++20", help="C++ standard for primary refs (default: c++20)"
    )
    ap.add_argument(
        "--preset",
        default="default",
        choices=list(COMPILE_PRESETS.keys()),
        help="Optional extra compile preset flags",
    )
    ap.add_argument(
        "--extra-flag",
        dest="extra_flags",
        action="append",
        default=[],
        help="Extra compiler flag (repeatable)",
    )
    ap.add_argument(
        "--tu-flag",
        dest="tu_flags",
        action="append",
        default=[],
        help="Extra flag applied to benchmark TUs (repeatable)",
    )
    stats_grp = ap.add_mutually_exclusive_group()
    stats_grp.add_argument(
        "--stats",
        dest="stats",
        action="store_true",
        default=True,
        help="Collect Clang -print-stats + -ftime-trace AST/FE/BE metrics (default: on)",
    )
    stats_grp.add_argument(
        "--no-stats",
        dest="stats",
        action="store_false",
        help="Skip extra Clang -print-stats / -ftime-trace stats pass",
    )
    ap.add_argument(
        "--granularity",
        "--trace-granularity",
        dest="granularity",
        type=int,
        default=25,
        help="-ftime-trace-granularity in microseconds for --stats pass (default: 25)",
    )
    ap.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_TIMEOUT_S,
        help=f"Per-command process-group timeout in seconds (0 = unlimited; default: {int(DEFAULT_TIMEOUT_S)})",
    )
    ap.add_argument(
        "--keep-tmp",
        action="store_true",
        help="Keep temporary git-archive export & generated suite directory",
    )
    ap.add_argument(
        "--markdown", action="store_true", help="Emit GitHub-flavored Markdown table"
    )
    ap.add_argument(
        "--json",
        dest="json_out",
        help="Write JSON matrix report (checkpointed per row) to PATH (or '-' for stdout)",
    )
    ap.add_argument("--svg", type=Path, help="Write SVG comparison card to PATH")
    ap.add_argument(
        "--theme",
        default="dark",
        choices=["dark", "light", "both"],
        help="SVG theme: dark, light, or both (default: dark)",
    )
    ap.add_argument(
        "-q",
        "--quiet",
        action="store_true",
        help="Suppress per-cell stderr progress lines during matrix runs",
    )
    ap.add_argument("--no-color", action="store_true", help="Disable ANSI colors")
    return ap


def run_matrix_cli(
    argv: list[str],
    *,
    prog: str = "bssan matrix",
    default_repo: Path | None = None,
    default_glaze_include: Path | None = None,
    default_suite_kind: str = "generic",
) -> int:
    ap = build_matrix_parser(prog=prog, default_suite_kind=default_suite_kind)
    args = ap.parse_args(argv)

    try:
        ref_specs = parse_ref_specs(args.refs)
        compiler_specs = parse_compiler_specs(args.compilers)
        suites = parse_suite_selection(args.suite)
        custom_tus = parse_tu_specs(args.tu)
        only_set = parse_only_variants(args.only)
    except ValueError as ex:
        print(f"error: {ex}", file=sys.stderr)
        return 2

    existing_report: dict[str, Any] | None = None
    if args.merge:
        if not args.merge.is_file():
            print(f"error: --merge file not found: {args.merge}", file=sys.stderr)
            return 2
        try:
            existing_report = json.loads(args.merge.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as ex:
            print(f"error: failed to load --merge {args.merge}: {ex}", file=sys.stderr)
            return 2

    glaze_inc: Path | None = None
    if args.with_glaze is not None:
        glaze_inc = resolve_glaze_include_dir(
            args.with_glaze, default_glaze_include=default_glaze_include
        )
        if glaze_inc is None or not glaze_inc.is_dir():
            print(
                f"error: Glaze include directory not found ({args.with_glaze!r}); "
                "pass --with-glaze /path/to/glaze/include",
                file=sys.stderr,
            )
            return 2

    if not ref_specs and glaze_inc is None:
        print("error: specify --refs label=ref,... (or --with-glaze)", file=sys.stderr)
        return 2

    if (
        args.suite_kind == "generic"
        and suites
        and not (args.suite_header and str(args.suite_header).strip())
        and (ref_specs or glaze_inc is None)
    ):
        print(
            "error: --suite-kind generic with --suite requires --suite-header <hdr.hpp> "
            "(otherwise generated TUs only compile stdlib headers and never include your library). "
            "Pass --suite-header <hdr.hpp>, --tu <file.cpp> --suite none, or --suite-kind rfl.",
            file=sys.stderr,
        )
        return 2

    for lbl, p in custom_tus:
        if not p.is_file():
            print(f"error: custom TU '{lbl}' not found: {p}", file=sys.stderr)
            return 2

    repo = args.repo or default_repo
    checkpoint_path: Path | None = None
    if args.json_out and args.json_out != "-":
        checkpoint_path = Path(args.json_out)
    elif args.merge and not args.json_out:
        # When --merge is passed without --json, keep checkpoints non-destructive unless --json is given
        checkpoint_path = None

    try:
        report = run_matrix(
            ref_specs=ref_specs,
            compiler_specs=compiler_specs,
            suites=suites,
            custom_tus=custom_tus,
            repo_path=repo,
            glaze_include=glaze_inc,
            suite_kind=args.suite_kind,
            suite_header=args.suite_header,
            std=args.std,
            preset=args.preset,
            extra_includes=[Path(p) for p in args.includes],
            defines=args.defines,
            extra_flags=args.extra_flags,
            tu_flags=args.tu_flags,
            collect_stats=args.stats,
            granularity=args.granularity,
            keep_tmp=args.keep_tmp,
            preflight=(not args.no_preflight),
            only_variants=only_set or None,
            existing_report=existing_report,
            checkpoint_path=checkpoint_path,
            timeout_s=args.timeout,
            progress=(not args.quiet),
        )
    except (ValueError, RuntimeError, OSError) as ex:
        print(f"error: {ex}", file=sys.stderr)
        return 2

    if args.json_out == "-":
        sys.stdout.write(json.dumps(report, indent=2) + "\n")

    if args.svg and not report.get("preflight_failed"):
        from .svg import render_matrix_svg, write_svg_outputs

        written = write_svg_outputs(
            args.svg, args.theme, lambda th: render_matrix_svg(report, theme=th)
        )
        for wp in written:
            print(f"[bssan matrix] wrote SVG: {wp}", file=sys.stderr)

    if args.json_out != "-":
        c = Colors(
            enabled=(not args.no_color and not args.markdown and sys.stdout.isatty())
        )
        sys.stdout.write(
            format_matrix_report(report, markdown=args.markdown, colors=c)
        )

    if report.get("preflight_failed"):
        return 1
    failed = any(
        not r.get("ok") and r.get("status") != "N/A" for r in report.get("rows", [])
    )
    return 1 if failed else 0
