#!/usr/bin/env python3
"""
BSSan Whole-Build `.ninja_log` TU Analyzer & Gantt Swimlane Engine (`bssan build`).

Fast (~10ms, zero-recompile) whole-build analysis supporting Ninja log v5 & v6:
  - Automatic latest-run epoch segmentation (works on both uncompacted appended
    logs AND Ninja-recompacted hash-order logs) plus `--all-runs` override.
  - Multi-output command deduplication (same `(start_ms, end_ms, cmd_hash)`).
  - Target classification (`compile`, `pch`, `link`, `other`) and clean CMake
    TU display names preserving `<target>` and source directory.
  - Exact sweep-line `peak_concurrency`, `effective_parallelism`, `idle_tail_ms`,
    latency percentiles (`p50`, `p90`, `p99`), and greedy interval lane packing
    (`lane 0..peak_concurrency-1`) for Gantt swimlane rendering.
  - `--vs <before_dir_or_ninja_log>` whole-build & per-TU comparison.
  - Terminal, Markdown, JSON (`schema_version = 1`), and Gantt Swimlane SVG.
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import math
import os
import re
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

from .trace import SCHEMA_VERSION, Colors, fmt_int, shorten

_NINJA_LOG_HEADER_RE = re.compile(r"^#\s*ninja\s+log\s+v(\d+)\s*$")
_CMAKE_DIR_RE = re.compile(r"^(?:(.+?)/)?CMakeFiles/([^/]+)\.dir/(.+)$")
_SO_VERSIONED_RE = re.compile(r"\.so\.\d+(?:\.\d+)*$")
_DYLIB_VERSIONED_RE = re.compile(r"\.\d+(?:\.\d+)*\.dylib$")

_KIND_PRIORITY = {"compile": 3, "pch": 2, "link": 1, "other": 0}
_NON_LINK_EXTS = frozenset(
    {
        ".cmake",
        ".stamp",
        ".rule",
        ".d",
        ".json",
        ".txt",
        ".rsp",
        ".dep",
        ".log",
        ".h",
        ".hpp",
        ".hh",
        ".hxx",
        ".c",
        ".cc",
        ".cpp",
        ".cxx",
        ".inl",
        ".inc",
        ".md",
        ".py",
        ".sh",
        ".xml",
        ".yaml",
        ".yml",
        ".pc",
        ".in",
        ".verify_globs",
    }
)


def resolve_ninja_log_path(target: Path | str) -> Path:
    """Resolve either a build directory (auto-finding `.ninja_log`) or direct log path."""
    p = Path(target).resolve()
    if p.is_dir():
        cand = p / ".ninja_log"
        if cand.is_file():
            return cand
        raise ValueError(f".ninja_log not found in build directory: {p}")
    if p.is_file():
        return p
    raise ValueError(f"Path not found: {p}")


def _derive_build_label(target: Path | str) -> str:
    p = Path(target).resolve()
    if p.name == ".ninja_log" and p.parent.name:
        return p.parent.name
    return p.name or str(p)


def classify_ninja_target(output: str) -> str:
    """Classify a Ninja output path into `compile`, `pch`, `link`, or `other`."""
    norm = output.replace("\\", "/")
    base = norm.rsplit("/", 1)[-1]
    low = base.lower()

    if (
        low.endswith((".pch", ".gch"))
        or ".pch." in low
        or ".gch." in low
        or low.endswith((".hxx.gch", ".hpp.gch", ".h.gch"))
    ):
        return "pch"

    if low.endswith((".o", ".obj")):
        return "compile"

    if (
        low.endswith((".a", ".so", ".dylib", ".dll", ".lib", ".exe", ".out", ".bin"))
        or _SO_VERSIONED_RE.search(low)
        or _DYLIB_VERSIONED_RE.search(low)
    ):
        return "link"

    if "cmakefiles/" in norm.lower() or low.startswith("cmake_") or low in (
        "build.ninja",
        "cmakecache.txt",
        "cmake.verify_globs",
    ):
        return "other"

    _, ext = os.path.splitext(low)
    if ext in _NON_LINK_EXTS:
        return "other"
    if not ext and base:
        return "link"
    return "other"


def parse_ninja_output_display(output: str) -> tuple[str, str, str, str]:
    """
    Strip `CMakeFiles/<target>.dir/` boilerplate while preserving `<target>` and
    source directory. Returns `(display_name, target, directory, source_rel)`.
    """
    norm = re.sub(r"^(?:\./)+", "", output.replace("\\", "/"))
    m = _CMAKE_DIR_RE.match(norm)
    if m:
        prefix, target, inner = m.group(1) or "", m.group(2), m.group(3)
        # Strip trailing .o / .obj for compile units while keeping .gch/.pch intact
        src_inner = re.sub(r"\.(?:o|obj)$", "", inner, flags=re.I)
        # Handle CMake `__/` parent-dir escaping inside CMakeFiles/<t>.dir/
        while src_inner.startswith("__/"):
            src_inner = src_inner[3:]
        source_rel = f"{prefix}/{src_inner}" if prefix else src_inner
        directory = source_rel.rsplit("/", 1)[0] if "/" in source_rel else "."
        display_name = f"{target}: {source_rel}"
        return (display_name, target, directory, source_rel)

    # Trim absolute build-dir prefix before CMakeFiles/ meta outputs (e.g. cmake.verify_globs)
    cm_idx = norm.find("/CMakeFiles/")
    if cm_idx != -1:
        norm = norm[cm_idx + 1 :]

    source_rel = re.sub(r"\.(?:o|obj)$", "", norm, flags=re.I)
    if "/" in source_rel:
        directory = source_rel.rsplit("/", 1)[0]
        target = directory.split("/")[0] if directory else "(root)"
    else:
        directory = "."
        target = "(root)"
    return (source_rel, target, directory, source_rel)


def _normalize_mtime_seconds(raw_mtime: int) -> float | None:
    """Convert Ninja log mtime (ns, ms, or s) into Unix epoch seconds, or None if unset/dummy."""
    if raw_mtime <= 0:
        return None
    if raw_mtime >= 10**14:
        sec = raw_mtime / 1e9
    elif raw_mtime >= 10**11:
        sec = raw_mtime / 1e3
    else:
        sec = float(raw_mtime)
    # Require a plausible Unix epoch (>= 1973) so dummy synthetic mtimes use monotonic split
    return sec if sec >= 1e8 else None


def _segment_ninja_runs(
    raw_entries: list[dict[str, Any]],
) -> list[list[dict[str, Any]]]:
    """
    Segment `.ninja_log` rows into individual build invocations.

    Handles both:
      1. Real Ninja logs with Unix-epoch mtimes (even after Ninja recompacts
         older runs into hash-table order): clusters by `origin_s = mtime_s - end_ms/1000`.
      2. Uncompacted or synthetic logs without Unix-epoch mtimes: detects
         monotonic `end_ms` resets.
    """
    if not raw_entries:
        return []

    epoch_rows = [e for e in raw_entries if e["origin_s"] is not None]
    if epoch_rows:
        # Sort by origin_s (tie-break by original line index) to cluster build invocations
        ordered = sorted(epoch_rows, key=lambda e: (e["origin_s"], e["seq"]))
        clusters: list[list[dict[str, Any]]] = []
        for e in ordered:
            if not clusters or (e["origin_s"] - clusters[-1][-1]["origin_s"]) > 5.0:
                clusters.append([e])
            else:
                clusters[-1].append(e)

        # Refine any cluster that contains two uncompacted back-to-back runs < 5s apart
        refined: list[list[dict[str, Any]]] = []
        for cl in clusters:
            cl_by_seq = sorted(cl, key=lambda e: e["seq"])
            # Check if this cluster is mostly chronological (uncompacted)
            sub: list[dict[str, Any]] = [cl_by_seq[0]]
            for cur in cl_by_seq[1:]:
                prev = sub[-1]
                if (
                    cur["end_ms"] < prev["end_ms"] - 50
                    and (cur["origin_s"] - prev["origin_s"]) > 0.5
                ):
                    refined.append(sub)
                    sub = [cur]
                else:
                    sub.append(cur)
            refined.append(sub)

        # Keep order by median origin_s so index -1 is always the latest build invocation
        refined.sort(key=lambda grp: grp[len(grp) // 2]["origin_s"])
        return refined

    # Fallback: monotonic reset detection on `end_ms`
    runs: list[list[dict[str, Any]]] = [[raw_entries[0]]]
    for cur in raw_entries[1:]:
        prev = runs[-1][-1]
        if cur["end_ms"] < prev["end_ms"]:
            runs.append([cur])
        else:
            runs[-1].append(cur)
    return runs


def parse_ninja_log(
    path: Path | str,
    *,
    all_runs: bool = False,
) -> dict[str, Any]:
    """Parse a `.ninja_log` (v5 or v6), selecting the latest build run unless `all_runs=True`."""
    log_path = resolve_ninja_log_path(path)
    lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
    if not lines:
        raise ValueError(f"Empty .ninja_log: {log_path}")

    version: int | None = None
    start_idx = 0
    for idx, ln in enumerate(lines):
        s = ln.strip()
        if not s:
            continue
        m = _NINJA_LOG_HEADER_RE.match(s)
        if m:
            version = int(m.group(1))
            start_idx = idx + 1
        break

    if version is None:
        raise ValueError(
            f"Unrecognized .ninja_log header in {log_path} (expected '# ninja log v5' or 'v6')"
        )
    if version not in (5, 6):
        raise ValueError(
            f"Unsupported .ninja_log version v{version} in {log_path} (supported: v5, v6)"
        )

    raw_entries: list[dict[str, Any]] = []
    seq = 0
    for ln in lines[start_idx:]:
        if not ln or ln.startswith("#"):
            continue
        parts = ln.split("\t")
        if len(parts) < 4:
            continue
        try:
            st = int(parts[0])
            en = int(parts[1])
            mt = int(parts[2])
        except ValueError:
            continue
        output = parts[3].strip()
        cmd_hash = parts[4].strip() if len(parts) >= 5 else ""
        if not output:
            continue
        if st < 0 or en < st:
            continue
        mt_s = _normalize_mtime_seconds(mt)
        origin_s = (mt_s - en / 1000.0) if mt_s is not None else None
        raw_entries.append(
            {
                "seq": seq,
                "start_ms": st,
                "end_ms": en,
                "dur_ms": en - st,
                "mtime": mt,
                "origin_s": origin_s,
                "output": output,
                "cmd_hash": cmd_hash,
            }
        )
        seq += 1

    runs = _segment_ninja_runs(raw_entries)
    if not runs:
        selected: list[dict[str, Any]] = []
        selected_run_idx = 0
    elif all_runs:
        selected = list(raw_entries)
        selected_run_idx = -1
    else:
        selected = list(runs[-1])
        selected_run_idx = len(runs) - 1

    # Deduplicate by output path taking the latest entry in the selected slice
    by_output: dict[str, dict[str, Any]] = {}
    for e in sorted(selected, key=lambda x: (x["mtime"], x["seq"])):
        by_output[e["output"]] = e

    # Classify and attach display names
    enriched: list[dict[str, Any]] = []
    for e in by_output.values():
        kind = classify_ninja_target(e["output"])
        display_name, target, directory, source_rel = parse_ninja_output_display(
            e["output"]
        )
        enriched.append(
            {
                "output": e["output"],
                "display_name": display_name,
                "source_rel": source_rel,
                "target": target,
                "directory": directory,
                "kind": kind,
                "start_ms": e["start_ms"],
                "end_ms": e["end_ms"],
                "dur_ms": e["dur_ms"],
                "mtime": e["mtime"],
                "cmd_hash": e["cmd_hash"],
            }
        )

    # Deduplicate multi-output Ninja commands sharing (start_ms, end_ms, cmd_hash)
    dedup_cmd: dict[tuple[int, int, str], dict[str, Any]] = {}
    final_entries: list[dict[str, Any]] = []
    for e in enriched:
        ch = e["cmd_hash"]
        if not ch:
            final_entries.append(e)
            continue
        ck = (e["start_ms"], e["end_ms"], ch)
        prev = dedup_cmd.get(ck)
        if prev is None:
            dedup_cmd[ck] = e
        else:
            p_cur = (_KIND_PRIORITY[e["kind"]], -len(e["output"]), e["output"])
            p_prev = (_KIND_PRIORITY[prev["kind"]], -len(prev["output"]), prev["output"])
            if p_cur > p_prev:
                dedup_cmd[ck] = e
    final_entries.extend(dedup_cmd.values())
    final_entries.sort(key=lambda e: (e["start_ms"], e["end_ms"], e["output"]))

    return {
        "log_path": str(log_path),
        "version": version,
        "runs_detected": len(runs),
        "selected_run_index": selected_run_idx,
        "all_runs": all_runs,
        "entries": final_entries,
    }


def _percentile(sorted_vals: list[int], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return float(sorted_vals[0])
    k = (len(sorted_vals) - 1) * (pct / 100.0)
    lo = int(math.floor(k))
    hi = int(math.ceil(k))
    if lo == hi:
        return float(sorted_vals[lo])
    frac = k - lo
    return round(sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * frac, 1)


def pack_interval_lanes(events: list[dict[str, Any]]) -> int:
    """
    Greedy earliest-start-time interval lane packing.
    Assigns `event['lane']` in `0 .. peak_concurrency - 1` with zero overlaps.
    Returns total lane count.
    """
    ordered = sorted(events, key=lambda e: (e["rel_start_ms"], e["rel_end_ms"], e["output"]))
    lane_ends: list[int] = []
    for ev in ordered:
        st = ev["rel_start_ms"]
        en = ev["rel_end_ms"]
        assigned: int | None = None
        for idx, lend in enumerate(lane_ends):
            if lend <= st:
                lane_ends[idx] = en
                assigned = idx
                break
        if assigned is None:
            assigned = len(lane_ends)
            lane_ends.append(en)
        ev["lane"] = assigned
    return len(lane_ends)


def _compute_concurrency_and_idle_tail(
    events: list[dict[str, Any]], max_end_ms: int
) -> tuple[int, int]:
    """
    Compute exact `(peak_concurrency, idle_tail_ms)` via sweep-line.
    `idle_tail_ms` = duration at the end of the build after active concurrency
    permanently dropped to `<= 2` (0 if peak concurrency never exceeded 2).
    """
    points: list[tuple[int, int]] = []
    for ev in events:
        if ev["rel_end_ms"] > ev["rel_start_ms"]:
            points.append((ev["rel_start_ms"], 1))
            points.append((ev["rel_end_ms"], -1))
    if not points:
        return (1 if events else 0, 0)

    # Process finishes (-1) before starts (+1) at identical millisecond handoffs
    points.sort(key=lambda x: (x[0], x[1]))

    active = 0
    peak = 0
    last_gt2_end = 0
    prev_t = points[0][0]
    i = 0
    n = len(points)
    while i < n:
        t = points[i][0]
        if t > prev_t and active > 2:
            last_gt2_end = t
        while i < n and points[i][0] == t:
            active += points[i][1]
            i += 1
        if active > peak:
            peak = active
        prev_t = t

    if peak <= 2:
        return (peak, 0)
    return (peak, max(0, max_end_ms - last_gt2_end))


def analyze_ninja_log(
    target: Path | str,
    *,
    top_n: int = 15,
    filter_glob: str | None = None,
    all_runs: bool = False,
    label: str | None = None,
) -> dict[str, Any]:
    """Parse and compute full whole-build metrics, lane packing, and breakdowns."""
    parsed = parse_ninja_log(target, all_runs=all_runs)
    entries: list[dict[str, Any]] = parsed["entries"]

    if filter_glob:
        pat = filter_glob.strip()
        if pat:
            low_pat = pat.lower()
            has_glob = any(ch in pat for ch in "*?[")
            filtered: list[dict[str, Any]] = []
            for e in entries:
                cands = (
                    e["output"],
                    e["display_name"],
                    e["source_rel"],
                    e["target"],
                    e["directory"],
                )
                if has_glob:
                    if any(
                        fnmatch.fnmatch(c, pat) or fnmatch.fnmatch(c.lower(), low_pat)
                        for c in cands
                    ):
                        filtered.append(e)
                else:
                    if any(low_pat in c.lower() for c in cands):
                        filtered.append(e)
            entries = filtered

    min_start = min((e["start_ms"] for e in entries), default=0)
    max_end = max((e["end_ms"] for e in entries), default=0)
    wall_ms = max(0, max_end - min_start) if entries else 0

    events: list[dict[str, Any]] = []
    for e in entries:
        ev = dict(e)
        ev["rel_start_ms"] = e["start_ms"] - min_start
        ev["rel_end_ms"] = e["end_ms"] - min_start
        events.append(ev)

    lane_count = pack_interval_lanes(events)
    peak_concurrency, idle_tail_ms = _compute_concurrency_and_idle_tail(events, wall_ms)
    if lane_count > peak_concurrency:
        peak_concurrency = lane_count

    total_cpu_ms = sum(e["dur_ms"] for e in events)
    compile_events = [e for e in events if e["kind"] == "compile"]
    pch_events = [e for e in events if e["kind"] == "pch"]
    link_events = [e for e in events if e["kind"] == "link"]
    other_events = [e for e in events if e["kind"] == "other"]

    compile_cpu_ms = sum(e["dur_ms"] for e in compile_events)
    pch_cpu_ms = sum(e["dur_ms"] for e in pch_events)
    link_cpu_ms = sum(e["dur_ms"] for e in link_events)
    other_cpu_ms = sum(e["dur_ms"] for e in other_events)

    eff_par = round(total_cpu_ms / wall_ms, 2) if wall_ms > 0 else 0.0

    lat_pool = compile_events if compile_events else events
    sorted_durs = sorted(e["dur_ms"] for e in lat_pool)
    p50_ms = _percentile(sorted_durs, 50.0)
    p90_ms = _percentile(sorted_durs, 90.0)
    p99_ms = _percentile(sorted_durs, 99.0)

    slowest_pool = sorted(lat_pool, key=lambda e: (-e["dur_ms"], e["display_name"]))
    max_tu = (
        {
            "display_name": slowest_pool[0]["display_name"],
            "source_rel": slowest_pool[0]["source_rel"],
            "output": slowest_pool[0]["output"],
            "target": slowest_pool[0]["target"],
            "directory": slowest_pool[0]["directory"],
            "kind": slowest_pool[0]["kind"],
            "dur_ms": slowest_pool[0]["dur_ms"],
            "rel_start_ms": slowest_pool[0]["rel_start_ms"],
            "rel_end_ms": slowest_pool[0]["rel_end_ms"],
            "lane": slowest_pool[0]["lane"],
        }
        if slowest_pool
        else None
    )

    denom_total = total_cpu_ms if total_cpu_ms > 0 else 1
    denom_compile = compile_cpu_ms if compile_cpu_ms > 0 else denom_total
    top_tus = [
        {
            "display_name": e["display_name"],
            "source_rel": e["source_rel"],
            "output": e["output"],
            "target": e["target"],
            "directory": e["directory"],
            "kind": e["kind"],
            "dur_ms": e["dur_ms"],
            "pct_total_cpu": round((e["dur_ms"] / denom_total) * 100.0, 2),
            "pct_compile_cpu": round((e["dur_ms"] / denom_compile) * 100.0, 2),
            "rel_start_ms": e["rel_start_ms"],
            "rel_end_ms": e["rel_end_ms"],
            "lane": e["lane"],
        }
        for e in slowest_pool[: max(top_n, 10)]
    ]

    # Per-directory and per-target CPU aggregation (compile + pch + link + other)
    dir_agg: dict[str, list[int]] = defaultdict(lambda: [0, 0, 0])  # [count, cpu_ms, max_ms]
    tgt_agg: dict[str, list[int]] = defaultdict(lambda: [0, 0, 0])
    for e in events:
        d_ent = dir_agg[e["directory"]]
        d_ent[0] += 1
        d_ent[1] += e["dur_ms"]
        if e["dur_ms"] > d_ent[2]:
            d_ent[2] = e["dur_ms"]

        t_ent = tgt_agg[e["target"]]
        t_ent[0] += 1
        t_ent[1] += e["dur_ms"]
        if e["dur_ms"] > t_ent[2]:
            t_ent[2] = e["dur_ms"]

    by_directory = [
        {
            "directory": dname,
            "count": vals[0],
            "cpu_ms": vals[1],
            "pct_cpu": round((vals[1] / denom_total) * 100.0, 2),
            "max_ms": vals[2],
        }
        for dname, vals in sorted(dir_agg.items(), key=lambda kv: (-kv[1][1], kv[0]))
    ]
    by_target = [
        {
            "target": tname,
            "count": vals[0],
            "cpu_ms": vals[1],
            "pct_cpu": round((vals[1] / denom_total) * 100.0, 2),
            "max_ms": vals[2],
        }
        for tname, vals in sorted(tgt_agg.items(), key=lambda kv: (-kv[1][1], kv[0]))
    ]

    return {
        "schema_version": SCHEMA_VERSION,
        "tool": "bssan",
        "subcommand": "build",
        "label": label or _derive_build_label(target),
        "log_path": parsed["log_path"],
        "ninja_log_version": parsed["version"],
        "runs_detected": parsed["runs_detected"],
        "selected_run_index": parsed["selected_run_index"],
        "all_runs": parsed["all_runs"],
        "filter": filter_glob,
        "tu_count": len(compile_events),
        "pch_count": len(pch_events),
        "link_count": len(link_events),
        "other_count": len(other_events),
        "total_targets": len(events),
        "wall_ms": wall_ms,
        "total_cpu_ms": total_cpu_ms,
        "compile_cpu_ms": compile_cpu_ms,
        "pch_cpu_ms": pch_cpu_ms,
        "link_cpu_ms": link_cpu_ms,
        "other_cpu_ms": other_cpu_ms,
        "effective_parallelism": eff_par,
        "peak_concurrency": peak_concurrency,
        "idle_tail_ms": idle_tail_ms,
        "p50_ms": p50_ms,
        "p90_ms": p90_ms,
        "p99_ms": p99_ms,
        "max_tu": max_tu,
        "top_tus": top_tus,
        "by_directory": by_directory,
        "by_target": by_target,
        "events": events,
    }


def _is_valid_nonneg_num(v: Any) -> bool:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return False
    fv = float(v)
    return math.isfinite(fv) and fv >= 0.0


def _pct_delta(before: float | int, after: float | int) -> float | None:
    if not _is_valid_nonneg_num(before) or not _is_valid_nonneg_num(after):
        return None
    if float(before) == 0.0:
        return None
    return round(((float(after) - float(before)) / float(before)) * 100.0, 1)


def _norm_nonneg_num_value(v: Any) -> int | float | None:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    try:
        fv = float(v)
    except OverflowError:
        return None
    if not math.isfinite(fv) or fv < 0.0:
        return None
    if isinstance(v, int):
        return v
    return int(fv) if fv.is_integer() else fv


def validate_build_event_interval(ev: dict[str, Any]) -> dict[str, Any]:
    """
    Shared interval validator for build events (`rel_start_ms`, `rel_end_ms`, `dur_ms`).

    Rules:
      - Valid ordered integral endpoints + explicit integral duration require exact
        `end - start == duration`.
      - Fractional values allow `abs_tol=1e-6 ms`, `rel_tol=1e-9` (still rejecting
        zero span with positive duration and positive span with zero duration).
      - Reversed intervals and contradictory/malformed triples are rejected.
      - Duration or end is derived ONLY when that field is genuinely absent (`None`/missing).
      - Missing coordinates alone do not invalidate an independently recorded duration.
    """
    raw_st = ev.get("rel_start_ms")
    raw_en = ev.get("rel_end_ms")
    raw_dur = ev.get("dur_ms")

    st_absent = ("rel_start_ms" not in ev) or (raw_st is None)
    en_absent = ("rel_end_ms" not in ev) or (raw_en is None)
    dur_absent = ("dur_ms" not in ev) or (raw_dur is None)

    st = None if st_absent else _norm_nonneg_num_value(raw_st)
    en = None if en_absent else _norm_nonneg_num_value(raw_en)
    dur = None if dur_absent else _norm_nonneg_num_value(raw_dur)

    if (not st_absent and st is None) or (not en_absent and en is None) or (not dur_absent and dur is None):
        return {
            "rel_start_ms": None,
            "rel_end_ms": None,
            "dur_ms": None,
            "interval_ok": False,
            "contradictory": True,
        }

    if st is not None and en is not None:
        st_f = float(st)
        en_f = float(en)
        if en_f < st_f:
            return {
                "rel_start_ms": None,
                "rel_end_ms": None,
                "dur_ms": None,
                "interval_ok": False,
                "contradictory": True,
            }
        span = en_f - st_f
        if dur is None:
            if isinstance(st, int) and isinstance(en, int):
                dur = en - st
            else:
                dur = int(span) if span.is_integer() else span
            return {
                "rel_start_ms": st,
                "rel_end_ms": en,
                "dur_ms": dur,
                "interval_ok": True,
                "contradictory": False,
            }
        dur_f = float(dur)
        if (span == 0.0 and dur_f > 0.0) or (span > 0.0 and dur_f == 0.0):
            return {
                "rel_start_ms": None,
                "rel_end_ms": None,
                "dur_ms": None,
                "interval_ok": False,
                "contradictory": True,
            }
        if st_f.is_integer() and en_f.is_integer() and dur_f.is_integer():
            if int(en_f) - int(st_f) != int(dur_f):
                return {
                    "rel_start_ms": None,
                    "rel_end_ms": None,
                    "dur_ms": None,
                    "interval_ok": False,
                    "contradictory": True,
                }
        else:
            if not math.isclose(span, dur_f, rel_tol=1e-9, abs_tol=1e-6):
                return {
                    "rel_start_ms": None,
                    "rel_end_ms": None,
                    "dur_ms": None,
                    "interval_ok": False,
                    "contradictory": True,
                }
        return {
            "rel_start_ms": st,
            "rel_end_ms": en,
            "dur_ms": dur,
            "interval_ok": True,
            "contradictory": False,
        }

    if st is not None and dur is not None and en_absent:
        if isinstance(st, int) and isinstance(dur, int):
            en_val: int | float = st + dur
        else:
            en_f = float(st) + float(dur)
            en_val = int(en_f) if en_f.is_integer() else en_f
        return {
            "rel_start_ms": st,
            "rel_end_ms": en_val,
            "dur_ms": dur,
            "interval_ok": True,
            "contradictory": False,
        }

    if dur is not None:
        return {
            "rel_start_ms": st,
            "rel_end_ms": en,
            "dur_ms": dur,
            "interval_ok": False,
            "contradictory": False,
        }

    return {
        "rel_start_ms": st,
        "rel_end_ms": en,
        "dur_ms": None,
        "interval_ok": False,
        "contradictory": False,
    }


def normalize_compile_identity(
    ev: dict[str, Any],
    *,
    fallback_idx: int = 0,
    side_prefix: str = "",
) -> dict[str, str]:
    """
    Normalize target, source_rel, output, directory, and display_name for a compile observation.
    Falls back to normalized display identity only when stronger source metadata is absent.
    """
    def _pick(field: str) -> str:
        if side_prefix:
            v = ev.get(f"{side_prefix}{field}")
            if isinstance(v, str) and v.strip():
                return v.strip()
        v = ev.get(field)
        return v.strip() if isinstance(v, str) else ""

    raw_out = _pick("output")
    norm_out = re.sub(r"^(?:\./)+", "", raw_out.replace("\\", "/"))
    raw_disp = _pick("display_name").replace("\\", "/")
    raw_tgt = _pick("target").replace("\\", "/")
    raw_src = _pick("source_rel").replace("\\", "/")

    if ": " in raw_disp:
        d_tgt, d_src = raw_disp.split(": ", 1)
        if not raw_tgt:
            raw_tgt = d_tgt.strip()
        if not raw_src:
            raw_src = d_src.strip()

    if norm_out and (not raw_src or not raw_tgt):
        _, p_tgt, _, p_src = parse_ninja_output_display(norm_out)
        if not raw_src:
            raw_src = p_src
        if not raw_tgt:
            raw_tgt = "" if p_tgt == "(root)" else p_tgt

    if not raw_src and raw_disp:
        raw_src = raw_disp

    source_rel = re.sub(r"^(?:\./)+", "", raw_src)
    norm_tgt = "" if raw_tgt in ("", "(root)") else raw_tgt
    directory = _pick("directory").replace("\\", "/")
    if not directory:
        directory = source_rel.rsplit("/", 1)[0] if "/" in source_rel else "."

    if raw_disp:
        # Preserve explicit normalized display_name when consistent, stripping leading ./ on bare path
        if ": " in raw_disp:
            dt, ds = raw_disp.split(": ", 1)
            dt_c = dt.strip()
            ds_c = re.sub(r"^(?:\./)+", "", ds.strip())
            display_name = f"{dt_c}: {ds_c}" if (dt_c and ds_c) else (ds_c or raw_disp)
        else:
            display_name = re.sub(r"^(?:\./)+", "", raw_disp)
    else:
        display_name = (
            f"{norm_tgt}: {source_rel}"
            if (norm_tgt and source_rel)
            else (source_rel or norm_out or f"tu#{fallback_idx}")
        )

    return {
        "norm_out": norm_out,
        "raw_out": raw_out,
        "norm_tgt": norm_tgt,
        "source_rel": source_rel,
        "directory": directory,
        "display_name": display_name,
    }


def _extract_compile_observations(report: dict[str, Any]) -> list[dict[str, Any]]:
    """Extract normalized `kind == 'compile'` observations without overwriting duplicates."""
    out: list[dict[str, Any]] = []
    for idx, ev in enumerate(report.get("events") or []):
        if not isinstance(ev, dict):
            continue
        if ev.get("kind") != "compile":
            continue

        iv = validate_build_event_interval(ev)
        dur_val = None if iv["contradictory"] else iv["dur_ms"]
        ident = normalize_compile_identity(ev, fallback_idx=idx)

        out.append(
            {
                "idx": idx,
                "norm_out": ident["norm_out"],
                "raw_out": ident["raw_out"],
                "norm_tgt": ident["norm_tgt"],
                "source_rel": ident["source_rel"],
                "directory": ident["directory"],
                "display_name": ident["display_name"],
                "dur_ms": dur_val,
                "exact_key": (ident["norm_tgt"], ident["source_rel"]),
            }
        )
    return out


def match_compile_observation_lists(
    b_obs: list[dict[str, Any]],
    a_obs: list[dict[str, Any]],
) -> dict[str, Any]:
    """
    One-to-one matcher operating directly on normalized compile observation lists.
    Shared by authoritative-event `match_compile_tus()` and comparison-only SVG rendering.
    """
    b_used: set[int] = set()
    a_used: set[int] = set()
    b_ambig: set[int] = set()
    a_ambig: set[int] = set()
    pairs: list[tuple[dict[str, Any], dict[str, Any]]] = []

    b_by_exact: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    a_by_exact: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for o in b_obs:
        if o["source_rel"]:
            b_by_exact[o["exact_key"]].append(o)
    for o in a_obs:
        if o["source_rel"]:
            a_by_exact[o["exact_key"]].append(o)

    # Pass 1: exact (target, source_rel) matching
    for ek in sorted(set(b_by_exact.keys()) & set(a_by_exact.keys())):
        bl = b_by_exact[ek]
        al = a_by_exact[ek]
        if len(bl) == 1 and len(al) == 1:
            pairs.append((bl[0], al[0]))
            b_used.add(bl[0]["idx"])
            a_used.add(al[0]["idx"])
        else:
            for o in bl:
                b_ambig.add(o["idx"])
            for o in al:
                a_ambig.add(o["idx"])
            b_by_out: dict[str, list[dict[str, Any]]] = defaultdict(list)
            a_by_out: dict[str, list[dict[str, Any]]] = defaultdict(list)
            for o in bl:
                if o["norm_out"]:
                    b_by_out[o["norm_out"]].append(o)
            for o in al:
                if o["norm_out"]:
                    a_by_out[o["norm_out"]].append(o)
            for nout in sorted(set(b_by_out.keys()) & set(a_by_out.keys())):
                if len(b_by_out[nout]) == 1 and len(a_by_out[nout]) == 1:
                    bo, ao = b_by_out[nout][0], a_by_out[nout][0]
                    pairs.append((bo, ao))
                    b_used.add(bo["idx"])
                    a_used.add(ao["idx"])

    # Also mark exact duplicates on a single side as ambiguous for fallback
    for ek, bl in b_by_exact.items():
        if len(bl) > 1:
            for o in bl:
                b_ambig.add(o["idx"])
    for ek, al in a_by_exact.items():
        if len(al) > 1:
            for o in al:
                a_ambig.add(o["idx"])

    # Pass 2: strictly one-to-one source-only fallback with compatible/absent target
    b_by_src: dict[str, list[dict[str, Any]]] = defaultdict(list)
    a_by_src: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for o in b_obs:
        if o["idx"] not in b_used and o["idx"] not in b_ambig and o["source_rel"]:
            b_by_src[o["source_rel"]].append(o)
    for o in a_obs:
        if o["idx"] not in a_used and o["idx"] not in a_ambig and o["source_rel"]:
            a_by_src[o["source_rel"]].append(o)

    for sr in sorted(set(b_by_src.keys()) & set(a_by_src.keys())):
        bl = b_by_src[sr]
        al = a_by_src[sr]
        if len(bl) == 1 and len(al) == 1:
            bo, ao = bl[0], al[0]
            bt, at = bo["norm_tgt"], ao["norm_tgt"]
            if bt == at or not bt or not at:
                pairs.append((bo, ao))
                b_used.add(bo["idx"])
                a_used.add(ao["idx"])

    matched: list[dict[str, Any]] = []
    unmatched_before: list[dict[str, Any]] = []
    unmatched_after: list[dict[str, Any]] = []

    for m_i, (bo, ao) in enumerate(pairs):
        bd = bo["dur_ms"]
        ad = ao["dur_ms"]
        if bd is None or ad is None:
            if bd is not None:
                unmatched_before.append(
                    {
                        "obs_key": f"b:{bo['idx']}:{bo['norm_tgt']}:{bo['source_rel']}:{bo['norm_out']}",
                        "display_name": bo["display_name"],
                        "before_display_name": bo["display_name"],
                        "after_display_name": "",
                        "target": bo["norm_tgt"],
                        "before_target": bo["norm_tgt"],
                        "after_target": "",
                        "source_rel": bo["source_rel"],
                        "before_source_rel": bo["source_rel"],
                        "after_source_rel": "",
                        "before_output": bo["norm_out"],
                        "after_output": "",
                        "directory": bo["directory"],
                        "before_ms": bd,
                        "after_ms": None,
                        "delta_ms": None,
                        "pct": None,
                        "matched": False,
                        "before_event_idx": bo["idx"],
                        "after_event_idx": None,
                    }
                )
            if ad is not None:
                unmatched_after.append(
                    {
                        "obs_key": f"a:{ao['idx']}:{ao['norm_tgt']}:{ao['source_rel']}:{ao['norm_out']}",
                        "display_name": ao["display_name"],
                        "before_display_name": "",
                        "after_display_name": ao["display_name"],
                        "target": ao["norm_tgt"],
                        "before_target": "",
                        "after_target": ao["norm_tgt"],
                        "source_rel": ao["source_rel"],
                        "before_source_rel": "",
                        "after_source_rel": ao["source_rel"],
                        "before_output": "",
                        "after_output": ao["norm_out"],
                        "directory": ao["directory"],
                        "before_ms": None,
                        "after_ms": ad,
                        "delta_ms": None,
                        "pct": None,
                        "matched": False,
                        "before_event_idx": None,
                        "after_event_idx": ao["idx"],
                    }
                )
            continue
        delta_ms = ad - bd
        matched.append(
            {
                "obs_key": f"m:{m_i}:{ao['norm_tgt'] or bo['norm_tgt']}:{ao['source_rel']}:{ao['norm_out'] or bo['norm_out']}",
                "display_name": ao["display_name"],
                "before_display_name": bo["display_name"],
                "after_display_name": ao["display_name"],
                "target": ao["norm_tgt"] or bo["norm_tgt"],
                "before_target": bo["norm_tgt"],
                "after_target": ao["norm_tgt"],
                "source_rel": ao["source_rel"] or bo["source_rel"],
                "before_source_rel": bo["source_rel"],
                "after_source_rel": ao["source_rel"],
                "before_output": bo["norm_out"],
                "after_output": ao["norm_out"],
                "directory": ao["directory"],
                "before_ms": bd,
                "after_ms": ad,
                "delta_ms": delta_ms,
                "pct": _pct_delta(bd, ad),
                "matched": True,
                "before_event_idx": bo["idx"],
                "after_event_idx": ao["idx"],
            }
        )

    for ao in a_obs:
        if ao["idx"] not in a_used and ao["dur_ms"] is not None:
            unmatched_after.append(
                {
                    "obs_key": f"a:{ao['idx']}:{ao['norm_tgt']}:{ao['source_rel']}:{ao['norm_out']}",
                    "display_name": ao["display_name"],
                    "before_display_name": "",
                    "after_display_name": ao["display_name"],
                    "target": ao["norm_tgt"],
                    "before_target": "",
                    "after_target": ao["norm_tgt"],
                    "source_rel": ao["source_rel"],
                    "before_source_rel": "",
                    "after_source_rel": ao["source_rel"],
                    "before_output": "",
                    "after_output": ao["norm_out"],
                    "directory": ao["directory"],
                    "before_ms": None,
                    "after_ms": ao["dur_ms"],
                    "delta_ms": None,
                    "pct": None,
                    "matched": False,
                    "before_event_idx": None,
                    "after_event_idx": ao["idx"],
                }
            )

    for bo in b_obs:
        if bo["idx"] not in b_used and bo["dur_ms"] is not None:
            unmatched_before.append(
                {
                    "obs_key": f"b:{bo['idx']}:{bo['norm_tgt']}:{bo['source_rel']}:{bo['norm_out']}",
                    "display_name": bo["display_name"],
                    "before_display_name": bo["display_name"],
                    "after_display_name": "",
                    "target": bo["norm_tgt"],
                    "before_target": bo["norm_tgt"],
                    "after_target": "",
                    "source_rel": bo["source_rel"],
                    "before_source_rel": bo["source_rel"],
                    "after_source_rel": "",
                    "before_output": bo["norm_out"],
                    "after_output": "",
                    "directory": bo["directory"],
                    "before_ms": bo["dur_ms"],
                    "after_ms": None,
                    "delta_ms": None,
                    "pct": None,
                    "matched": False,
                    "before_event_idx": bo["idx"],
                    "after_event_idx": None,
                }
            )

    return {
        "matched": matched,
        "unmatched_before": unmatched_before,
        "unmatched_after": unmatched_after,
        "before_compile_count": len(b_obs),
        "after_compile_count": len(a_obs),
    }


def match_compile_tus(
    before: dict[str, Any],
    after: dict[str, Any],
) -> dict[str, Any]:
    """
    One-to-one compile TU matcher shared by `compare_build_reports()` and `render_build_svg()`.

    Rules:
      1. Filter `kind == 'compile'` strictly; never fall back to non-compile jobs.
      2. Match unambiguous exact `(target, source_rel)` identities first, consuming both sides.
      3. Resolve duplicate exact identities only via unique matching normalized output path;
         leave remaining ambiguous duplicates unmatched.
      4. Allow source-only fallback only when exactly one unmatched non-ambiguous observation
         exists on each side and target metadata is absent or compatible.
      5. Retain all unmatched compile observations with the missing side set to `None`.
    """
    return match_compile_observation_lists(
        _extract_compile_observations(before),
        _extract_compile_observations(after),
    )


def compare_build_reports(
    before: dict[str, Any],
    after: dict[str, Any],
    *,
    top_n: int = 15,
) -> dict[str, Any]:
    """Compute whole-build & per-TU comparison between a baseline and candidate build."""

    def _metric_delta(key: str) -> dict[str, Any]:
        bv_raw = before.get(key)
        av_raw = after.get(key)
        bv = bv_raw if _is_valid_nonneg_num(bv_raw) else 0
        av = av_raw if _is_valid_nonneg_num(av_raw) else 0
        d = round(av - bv, 2) if isinstance(bv, float) or isinstance(av, float) else (av - bv)
        return {
            "before": bv,
            "after": av,
            "delta": d,
            "pct": _pct_delta(bv, av),
        }

    match_res = match_compile_tus(before, after)
    matched: list[dict[str, Any]] = [
        {
            "display_name": m["display_name"],
            "source_rel": m["source_rel"],
            "target": m["target"],
            "directory": m["directory"],
            "before_ms": m["before_ms"],
            "after_ms": m["after_ms"],
            "delta_ms": m["delta_ms"],
            "pct": m["pct"],
        }
        for m in match_res["matched"]
    ]

    speedups = sorted(
        (m for m in matched if m["delta_ms"] < 0),
        key=lambda m: (m["delta_ms"], m["display_name"]),
    )[:top_n]
    regressions = sorted(
        (m for m in matched if m["delta_ms"] > 0),
        key=lambda m: (-m["delta_ms"], m["display_name"]),
    )[:top_n]
    matched_by_max = sorted(
        matched,
        key=lambda m: (-max(m["before_ms"], m["after_ms"]), m["display_name"]),
    )

    removed_tus: list[dict[str, Any]] = [
        {
            "display_name": u["display_name"],
            "source_rel": u["source_rel"],
            "target": u["target"],
            "directory": u["directory"],
            "before_ms": u["before_ms"],
            "after_ms": None,
            "delta_ms": -u["before_ms"],
            "pct": -100.0 if u["before_ms"] > 0 else 0.0,
            "status": "removed",
        }
        for u in match_res["unmatched_before"]
        if u["before_ms"] is not None
    ]
    removed_tus.sort(key=lambda m: (-m["before_ms"], m["display_name"]))

    added_tus: list[dict[str, Any]] = [
        {
            "display_name": u["display_name"],
            "source_rel": u["source_rel"],
            "target": u["target"],
            "directory": u["directory"],
            "before_ms": None,
            "after_ms": u["after_ms"],
            "delta_ms": u["after_ms"],
            "pct": None,
            "status": "added",
        }
        for u in match_res["unmatched_after"]
        if u["after_ms"] is not None
    ]
    added_tus.sort(key=lambda m: (-m["after_ms"], m["display_name"]))

    b_tu = int(before.get("tu_count", 0)) if _is_valid_nonneg_num(before.get("tu_count", 0)) else 0
    a_tu = int(after.get("tu_count", 0)) if _is_valid_nonneg_num(after.get("tu_count", 0)) else 0

    return {
        "before_label": before.get("label", "before"),
        "after_label": after.get("label", "after"),
        "wall_ms": _metric_delta("wall_ms"),
        "total_cpu_ms": _metric_delta("total_cpu_ms"),
        "compile_cpu_ms": _metric_delta("compile_cpu_ms"),
        "tu_count": {
            "before": b_tu,
            "after": a_tu,
            "delta": a_tu - b_tu,
        },
        "effective_parallelism": _metric_delta("effective_parallelism"),
        "idle_tail_ms": _metric_delta("idle_tail_ms"),
        "matched_tu_count": len(matched),
        "removed_tu_count": len(removed_tus),
        "added_tu_count": len(added_tus),
        "top_speedups": speedups,
        "top_regressions": regressions,
        "removed_tus": removed_tus[: max(top_n, 50)],
        "added_tus": added_tus[: max(top_n, 50)],
        "matched_tus": matched_by_max[: max(top_n, 20)],
    }


# =============================================================================
# Terminal & Markdown Formatting
# =============================================================================


def _fmt_sec(ms: float | int | None) -> str:
    if ms is None:
        return "-"
    s = float(ms) / 1000.0
    if s >= 100.0:
        return f"{s:.1f}s"
    return f"{s:.2f}s"


def _fmt_pct_tag(pct: float | None) -> str:
    if pct is None:
        return "-"
    return f"{pct:+.1f}%"


def format_build_report(
    report: dict[str, Any],
    *,
    before: dict[str, Any] | None = None,
    comparison: dict[str, Any] | None = None,
    top_n: int = 15,
    markdown: bool = False,
    colors: Colors | None = None,
) -> str:
    c = colors or Colors(False)
    lines: list[str] = []
    label = report.get("label", "build")

    if markdown:
        if comparison is not None and before is not None:
            lines.append(
                f"## BSSan Whole-Build Comparison: `{before.get('label', 'before')}` → `{label}`"
            )
            lines.append("")
            lines.append("| Metric | Before | After | Delta |")
            lines.append("| --- | ---: | ---: | ---: |")
            w = comparison["wall_ms"]
            tc = comparison["total_cpu_ms"]
            cc = comparison["compile_cpu_ms"]
            tu = comparison["tu_count"]
            it = comparison["idle_tail_ms"]
            lines.append(
                f"| Wall Time | {_fmt_sec(w['before'])} | {_fmt_sec(w['after'])} | {_fmt_pct_tag(w['pct'])} |"
            )
            lines.append(
                f"| Total CPU | {_fmt_sec(tc['before'])} | {_fmt_sec(tc['after'])} | {_fmt_pct_tag(tc['pct'])} |"
            )
            lines.append(
                f"| Compile CPU | {_fmt_sec(cc['before'])} | {_fmt_sec(cc['after'])} | {_fmt_pct_tag(cc['pct'])} |"
            )
            rem_cnt = int(comparison.get("removed_tu_count") or 0)
            add_cnt = int(comparison.get("added_tu_count") or 0)
            tu_parts: list[str] = []
            if rem_cnt:
                tu_parts.append(f"{rem_cnt} removed")
            if add_cnt:
                tu_parts.append(f"{add_cnt} added")
            tu_delta_md = (
                f"{tu['delta']:+,} ({', '.join(tu_parts)})"
                if tu_parts
                else f"{tu['delta']:+,}"
            )
            lines.append(
                f"| Compile TUs | {tu['before']:,} | {tu['after']:,} | {tu_delta_md} |"
            )
            lines.append(
                f"| Idle Tail (≤2 workers) | {_fmt_sec(it['before'])} | {_fmt_sec(it['after'])} | {_fmt_pct_tag(it['pct'])} |"
            )
            lines.append("")
            speedup_rows = sorted(
                [
                    *(comparison.get("top_speedups") or []),
                    *(comparison.get("removed_tus") or []),
                ],
                key=lambda r: (
                    float(r.get("delta_ms") if r.get("delta_ms") is not None else 0.0),
                    str(r.get("display_name") or ""),
                ),
            )[:top_n]
            if speedup_rows:
                lines.append("### Biggest Per-TU Speedups")
                lines.append("| TU | Before | After | Delta |")
                lines.append("| --- | ---: | ---: | ---: |")
                for row in speedup_rows:
                    delta_cell = (
                        "`[removed]`"
                        if row.get("status") == "removed"
                        else _fmt_pct_tag(row.get("pct"))
                    )
                    lines.append(
                        f"| `{row['display_name']}` | {_fmt_sec(row['before_ms'])} | "
                        f"{_fmt_sec(row['after_ms'])} | {delta_cell} |"
                    )
                lines.append("")
            regression_rows = sorted(
                [
                    *(comparison.get("top_regressions") or []),
                    *(comparison.get("added_tus") or []),
                ],
                key=lambda r: (
                    -float(r.get("delta_ms") if r.get("delta_ms") is not None else 0.0),
                    str(r.get("display_name") or ""),
                ),
            )[:top_n]
            if regression_rows:
                lines.append("### Biggest Per-TU Regressions")
                lines.append("| TU | Before | After | Delta |")
                lines.append("| --- | ---: | ---: | ---: |")
                for row in regression_rows:
                    delta_cell = (
                        "`[added]`"
                        if row.get("status") == "added"
                        else _fmt_pct_tag(row.get("pct"))
                    )
                    lines.append(
                        f"| `{row['display_name']}` | {_fmt_sec(row['before_ms'])} | "
                        f"{_fmt_sec(row['after_ms'])} | {delta_cell} |"
                    )
                lines.append("")
        else:
            lines.append(f"## BSSan Whole-Build Profile: `{label}`")
            lines.append("")
            lines.append(
                f"**Wall**: {_fmt_sec(report['wall_ms'])} | "
                f"**Total CPU**: {_fmt_sec(report['total_cpu_ms'])} | "
                f"**Compile TUs**: {report['tu_count']:,} (targets: {report['total_targets']:,}) | "
                f"**Parallelism**: {report['effective_parallelism']:.2f}x (peak {report['peak_concurrency']}) | "
                f"**Idle Tail**: {_fmt_sec(report['idle_tail_ms'])}"
            )
            lines.append("")
            lines.append(
                f"**TU Latency**: p50={_fmt_sec(report['p50_ms'])} · "
                f"p90={_fmt_sec(report['p90_ms'])} · p99={_fmt_sec(report['p99_ms'])}"
            )
            lines.append("")

        top_tus = (report.get("top_tus") or [])[:top_n]
        if top_tus:
            lines.append(f"### Top {len(top_tus)} Slowest TUs")
            lines.append("| TU | Time | % CPU | Target |")
            lines.append("| --- | ---: | ---: | --- |")
            for row in top_tus:
                lines.append(
                    f"| `{row['display_name']}` | {_fmt_sec(row['dur_ms'])} | "
                    f"{row['pct_total_cpu']:.1f}% | `{row['target']}` |"
                )
            lines.append("")

        dirs = (report.get("by_directory") or [])[: min(top_n, 10)]
        if dirs:
            lines.append("### CPU Time by Directory")
            lines.append("| Directory | Targets | CPU | Share | Slowest |")
            lines.append("| --- | ---: | ---: | ---: | ---: |")
            for row in dirs:
                lines.append(
                    f"| `{row['directory']}` | {row['count']:,} | {_fmt_sec(row['cpu_ms'])} | "
                    f"{row['pct_cpu']:.1f}% | {_fmt_sec(row['max_ms'])} |"
                )
            lines.append("")
        return "\n".join(lines) + "\n"

    # Terminal output
    if comparison is not None and before is not None:
        lines.append(
            c.bold(
                f"=== BSSan Whole-Build Comparison: {before.get('label', 'before')} -> {label} ==="
            )
        )
        w = comparison["wall_ms"]
        tc = comparison["total_cpu_ms"]
        cc = comparison["compile_cpu_ms"]
        tu = comparison["tu_count"]
        it = comparison["idle_tail_ms"]

        def _col_pct(p: float | None) -> str:
            txt = _fmt_pct_tag(p)
            if p is None:
                return c.dim(txt)
            return c.green(txt) if p < -1.0 else (c.red(txt) if p > 1.0 else c.dim(txt))

        lines.append(
            f"  Wall Time    : {_fmt_sec(w['before']):>8} -> {c.bold(_fmt_sec(w['after'])):>8}  ({_col_pct(w['pct'])})"
        )
        lines.append(
            f"  Total CPU    : {_fmt_sec(tc['before']):>8} -> {c.bold(_fmt_sec(tc['after'])):>8}  ({_col_pct(tc['pct'])})"
        )
        lines.append(
            f"  Compile CPU  : {_fmt_sec(cc['before']):>8} -> {c.bold(_fmt_sec(cc['after'])):>8}  ({_col_pct(cc['pct'])})"
        )
        tu_after_str = f"{tu['after']:,}"
        rem_cnt = int(comparison.get("removed_tu_count") or 0)
        add_cnt = int(comparison.get("added_tu_count") or 0)
        tu_parts_term: list[str] = []
        if rem_cnt:
            tu_parts_term.append(f"{rem_cnt} removed")
        if add_cnt:
            tu_parts_term.append(f"{add_cnt} added")
        tu_delta_term = (
            f"{tu['delta']:+,}; {', '.join(tu_parts_term)}"
            if tu_parts_term
            else f"{tu['delta']:+,}"
        )
        lines.append(
            f"  Compile TUs  : {tu['before']:>8,} -> {c.bold(tu_after_str):>8}  ({tu_delta_term})"
        )
        lines.append(
            f"  Idle Tail    : {_fmt_sec(it['before']):>8} -> {c.bold(_fmt_sec(it['after'])):>8}  ({_col_pct(it['pct'])})"
        )
        lines.append(
            f"  Parallelism  : {before['effective_parallelism']:>7.2f}x -> {report['effective_parallelism']:>7.2f}x "
            f"(peak {before['peak_concurrency']} -> {report['peak_concurrency']} workers)"
        )

        speedup_rows_term = sorted(
            [
                *(comparison.get("top_speedups") or []),
                *(comparison.get("removed_tus") or []),
            ],
            key=lambda r: (
                float(r.get("delta_ms") if r.get("delta_ms") is not None else 0.0),
                str(r.get("display_name") or ""),
            ),
        )[:top_n]
        if speedup_rows_term:
            lines.append(c.bold(c.green("\nBiggest Per-TU Speedups:")))
            for row in speedup_rows_term:
                tag = (
                    "[removed]"
                    if row.get("status") == "removed"
                    else _fmt_pct_tag(row.get("pct"))
                )
                lines.append(
                    f"  {c.green(f'{tag:>9}')}  "
                    f"{_fmt_sec(row['before_ms']):>7} -> {_fmt_sec(row['after_ms']):>7}  "
                    f"{shorten(row['display_name'], 74)}"
                )
        regression_rows_term = sorted(
            [
                *(comparison.get("top_regressions") or []),
                *(comparison.get("added_tus") or []),
            ],
            key=lambda r: (
                -float(r.get("delta_ms") if r.get("delta_ms") is not None else 0.0),
                str(r.get("display_name") or ""),
            ),
        )[:top_n]
        if regression_rows_term:
            lines.append(c.bold(c.red("\nBiggest Per-TU Regressions:")))
            for row in regression_rows_term:
                tag = (
                    "[added]"
                    if row.get("status") == "added"
                    else _fmt_pct_tag(row.get("pct"))
                )
                lines.append(
                    f"  {c.red(f'{tag:>9}')}  "
                    f"{_fmt_sec(row['before_ms']):>7} -> {_fmt_sec(row['after_ms']):>7}  "
                    f"{shorten(row['display_name'], 74)}"
                )
    else:
        run_note = (
            f"all {report['runs_detected']} runs"
            if report.get("all_runs")
            else f"latest run ({report['selected_run_index'] + 1}/{max(1, report['runs_detected'])})"
        )
        lines.append(
            c.bold(f"=== BSSan Whole-Build Profile: {label} ({run_note}) ===")
        )
        lines.append(
            f"  Wall Time    : {c.bold(_fmt_sec(report['wall_ms']))} | "
            f"Total CPU: {c.bold(_fmt_sec(report['total_cpu_ms']))} | "
            f"Compile CPU: {_fmt_sec(report['compile_cpu_ms'])}"
        )
        lines.append(
            f"  Targets      : {c.bold(fmt_int(report['tu_count']))} compile TUs "
            f"({report['pch_count']} PCH, {report['link_count']} link, {report['other_count']} other; "
            f"total {fmt_int(report['total_targets'])})"
        )
        par_str = f"{report['effective_parallelism']:.2f}x"
        lines.append(
            f"  Parallelism  : {c.bold(par_str)} effective | "
            f"Peak concurrency: {c.bold(str(report['peak_concurrency']))} workers | "
            f"Idle tail (<=2 workers): {c.yellow(_fmt_sec(report['idle_tail_ms'])) if report['idle_tail_ms'] > 0 else c.green('0.00s')}"
        )
        lines.append(
            f"  TU Latency   : p50={_fmt_sec(report['p50_ms'])} | "
            f"p90={_fmt_sec(report['p90_ms'])} | p99={_fmt_sec(report['p99_ms'])}"
            + (
                f" | max={c.bold(_fmt_sec(report['max_tu']['dur_ms']))} ({shorten(report['max_tu']['display_name'], 48)})"
                if report.get("max_tu")
                else ""
            )
        )

    top_tus = (report.get("top_tus") or [])[:top_n]
    if top_tus:
        lines.append(c.bold(c.cyan(f"\nTop {len(top_tus)} Slowest TUs:")))
        w_name = max(28, min(68, max(len(r["display_name"]) for r in top_tus)))
        lines.append(f"  {'TU':<{w_name}} {'Time':>8} {'%CPU':>6} {'Lane':>5}  Window")
        lines.append(f"  {'-' * w_name} {'-' * 8} {'-' * 6} {'-' * 5}  {'-' * 17}")
        for r in top_tus:
            win = f"{_fmt_sec(r['rel_start_ms'])}..{_fmt_sec(r['rel_end_ms'])}"
            lines.append(
                f"  {shorten(r['display_name'], w_name):<{w_name}} "
                f"{_fmt_sec(r['dur_ms']):>8} {r['pct_total_cpu']:>5.1f}% "
                f"#{r['lane'] + 1:<4} {c.dim(win)}"
            )

    dirs = (report.get("by_directory") or [])[: min(top_n, 10)]
    if dirs:
        lines.append(c.bold(c.cyan("\nCPU Time by Directory:")))
        w_dir = max(24, min(54, max(len(r["directory"]) for r in dirs)))
        lines.append(f"  {'Directory':<{w_dir}} {'Cnt':>5} {'CPU':>8} {'Share':>6} {'Max':>8}")
        lines.append(f"  {'-' * w_dir} {'-' * 5} {'-' * 8} {'-' * 6} {'-' * 8}")
        for r in dirs:
            lines.append(
                f"  {shorten(r['directory'], w_dir):<{w_dir}} "
                f"{r['count']:>5,} {_fmt_sec(r['cpu_ms']):>8} "
                f"{r['pct_cpu']:>5.1f}% {_fmt_sec(r['max_ms']):>8}"
            )

    lines.append("")
    return "\n".join(lines)


# =============================================================================
# CLI
# =============================================================================


def build_build_parser(prog: str = "bssan build") -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog=prog,
        description=(
            "Analyze a Ninja build directory or .ninja_log (v5/v6) with zero recompiles: "
            "whole-build wall/CPU/parallelism/idle-tail metrics, greedy worker-lane Gantt "
            "swimlane SVG, slowest TUs, directory/target CPU share, and --vs comparison."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument(
        "target",
        type=Path,
        help="Build directory containing .ninja_log, or direct path to .ninja_log",
    )
    ap.add_argument(
        "--vs",
        type=Path,
        help="Optional baseline build directory or .ninja_log for Before/After comparison",
    )
    ap.add_argument(
        "--top",
        type=int,
        default=15,
        help="Number of slowest TUs / directories to show (default: 15)",
    )
    ap.add_argument(
        "--filter",
        dest="filter_glob",
        help="Filter targets by substring or glob matching output/TU/target/directory",
    )
    ap.add_argument(
        "--all-runs",
        action="store_true",
        help="Include all build invocations in .ninja_log instead of only the latest run",
    )
    ap.add_argument(
        "--svg",
        type=Path,
        help="Write Gantt Swimlane + Top Slowest TUs SVG to PATH",
    )
    ap.add_argument(
        "--theme",
        default="dark",
        choices=["dark", "light", "both"],
        help="SVG theme: dark, light, or both (default: dark)",
    )
    ap.add_argument("--markdown", action="store_true", help="Emit Markdown tables")
    ap.add_argument(
        "--json",
        dest="json_out",
        help="Write JSON report to PATH (or '-' for stdout)",
    )
    ap.add_argument("--no-color", action="store_true", help="Disable ANSI colors")
    return ap


def run_build_cli(argv: list[str], *, prog: str = "bssan build") -> int:
    ap = build_build_parser(prog=prog)
    args = ap.parse_args(argv)

    try:
        report = analyze_ninja_log(
            args.target,
            top_n=args.top,
            filter_glob=args.filter_glob,
            all_runs=args.all_runs,
        )
    except (ValueError, OSError) as ex:
        print(f"error: {ex}", file=sys.stderr)
        return 2

    before_rep: dict[str, Any] | None = None
    comparison: dict[str, Any] | None = None
    if args.vs is not None:
        try:
            before_rep = analyze_ninja_log(
                args.vs,
                top_n=args.top,
                filter_glob=args.filter_glob,
                all_runs=args.all_runs,
            )
        except (ValueError, OSError) as ex:
            print(f"error: --vs {ex}", file=sys.stderr)
            return 2
        comparison = compare_build_reports(before_rep, report, top_n=args.top)

    payload: dict[str, Any] = dict(report)
    if before_rep is not None and comparison is not None:
        payload["before"] = before_rep
        payload["comparison"] = comparison

    if args.json_out:
        raw_json = json.dumps(payload, indent=2) + "\n"
        if args.json_out == "-":
            sys.stdout.write(raw_json)
        else:
            out_p = Path(args.json_out)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text(raw_json, encoding="utf-8")

    if args.svg:
        from .svg import render_build_svg, write_svg_outputs

        svg_comparison = comparison
        if before_rep is not None:
            full_top = max(
                len(before_rep.get("events") or []),
                len(report.get("events") or []),
                1,
            )
            svg_comparison = compare_build_reports(
                before_rep, report, top_n=full_top
            )

        written = write_svg_outputs(
            args.svg,
            args.theme,
            lambda th: render_build_svg(
                report, before=before_rep, comparison=svg_comparison, theme=th
            ),
        )
        for wp in written:
            print(f"[bssan build] wrote SVG: {wp}", file=sys.stderr)

    if args.json_out != "-":
        c = Colors(
            enabled=(not args.no_color and not args.markdown and sys.stdout.isatty())
        )
        sys.stdout.write(
            format_build_report(
                report,
                before=before_rep,
                comparison=comparison,
                top_n=args.top,
                markdown=args.markdown,
                colors=c,
            )
        )

    return 0
