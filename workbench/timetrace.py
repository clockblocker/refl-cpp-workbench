from __future__ import annotations

import json
from pathlib import Path
from typing import Any

TRACKED_TOTALS = (
    "ExecuteCompiler",
    "Frontend",
    "Backend",
    "Total InstantiateClass",
    "Total InstantiateFunction",
    "Total ParseTemplate",
    "Total PerformPendingInstantiations",
    "Total OptModule",
    "Total CodeGen Function",
)

SKIP_DIR_NAMES = {
    "vcpkg_installed",
    "CMakeTmp",
    "CompilerIdC",
    "CompilerIdCXX",
}

SKIP_FILE_NAMES = {
    "-.json",
    "compile_commands.json",
    "vcpkg.json",
    "vcpkg-configuration.json",
    "CTestTestfile.cmake",
}


def _is_clang_time_trace(path: Path) -> bool:
    if path.name in SKIP_FILE_NAMES:
        return False
    parts = path.parts
    if any(p in SKIP_DIR_NAMES for p in parts):
        return False
    # Skip CMake compiler-id probe folders like CMakeFiles/4.5.0/...
    for idx, p in enumerate(parts[:-1]):
        if p == "CMakeFiles" and idx + 1 < len(parts) and parts[idx + 1][0:1].isdigit():
            return False
    try:
        if path.stat().st_size > 100 * 1024 * 1024:
            return False
        with path.open("rb") as f:
            head = f.read(256)
        return b'"traceEvents"' in head
    except OSError:
        return False


def summarize_time_traces(build_dir: Path, top_n: int = 10) -> dict[str, Any]:
    """Scan build_dir for Clang -ftime-trace JSON files and aggregate timings."""
    totals_us: dict[str, float] = {k: 0.0 for k in TRACKED_TOTALS}
    tpl_stats: dict[tuple[str, str], list[float]] = {}  # (kind, detail) -> [count, total_us, max_us]
    tu_times: list[tuple[float, str]] = []
    files_parsed = 0

    for path in sorted(build_dir.rglob("*.json")):
        if not _is_clang_time_trace(path):
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
        except Exception:
            continue
        events = data.get("traceEvents")
        if not isinstance(events, list):
            continue

        files_parsed += 1
        tu_exec_us = 0.0
        for ev in events:
            if not isinstance(ev, dict):
                continue
            name = ev.get("name")
            dur = ev.get("dur")
            if not isinstance(name, str) or not isinstance(dur, (int, float)):
                continue
            dur_f = float(dur)
            if name in totals_us:
                totals_us[name] += dur_f
            if name == "ExecuteCompiler" and dur_f > tu_exec_us:
                tu_exec_us = dur_f
            if name in ("InstantiateClass", "InstantiateFunction"):
                args = ev.get("args")
                detail = args.get("detail") if isinstance(args, dict) else None
                if isinstance(detail, str) and detail:
                    key = (name, detail)
                    entry = tpl_stats.get(key)
                    if entry is None:
                        tpl_stats[key] = [1.0, dur_f, dur_f]
                    else:
                        entry[0] += 1.0
                        entry[1] += dur_f
                        if dur_f > entry[2]:
                            entry[2] = dur_f

        if tu_exec_us > 0.0:
            try:
                rel = path.relative_to(build_dir).as_posix()
            except ValueError:
                rel = path.name
            tu_times.append((tu_exec_us, rel))

    if files_parsed == 0:
        return {}

    tu_times.sort(key=lambda item: item[0], reverse=True)
    top_tpl_items = sorted(tpl_stats.items(), key=lambda kv: kv[1][1], reverse=True)[:top_n]

    return {
        "files_count": files_parsed,
        "totals_ms": {k: round(v / 1000.0, 2) for k, v in totals_us.items() if v > 0.0},
        "top_tus": [
            {"file": rel, "ms": round(us / 1000.0, 2)} for us, rel in tu_times[:top_n]
        ],
        "top_templates": [
            {
                "kind": kind,
                "name": detail[:160],
                "count": int(stats[0]),
                "total_ms": round(stats[1] / 1000.0, 2),
                "max_ms": round(stats[2] / 1000.0, 2),
            }
            for (kind, detail), stats in top_tpl_items
        ],
    }
