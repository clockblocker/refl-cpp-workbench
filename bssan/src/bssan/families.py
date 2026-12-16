"""Family identity and measurements shared by trace reports and the grid."""

from __future__ import annotations

import math
from typing import Any

# Mode -> source list, measurement, count.
METRICS = {
    "self": ("top_families_by_self_time", "self_ms", "count"),
    "inclusive": ("top_families_by_inclusive_time", "inclusive_ms", "total_count"),
    "optimizer": ("top_opt_function_families", "total_ms", "count"),
    "elf": ("top_code_symbol_families", "total_code_bytes", "count"),
}


def trace_data(result: dict[str, Any]) -> dict[str, Any]:
    # Older standalone grid callers used time_trace.
    return result.get("trace", result.get("time_trace")) or {}


def has_symbol_sizes(*results: dict[str, Any]) -> bool:
    # A missing object (e.g. raw Clang JSON) differs from an inspected empty one.
    return all("top_code_symbol_families" in (r.get("object") or {}) for r in results)


def family_values(
    result: dict[str, Any], mode: str, *,
    clipped: list[tuple[str, str, int | None, float]] | None = None,
) -> dict[tuple[str, str], tuple[int | None, float]]:
    key, field, count = METRICS[mode]
    source = (result.get("object") or {}) if mode == "elf" else trace_data(result)
    values: dict[tuple[str, str], tuple[int | None, float]] = {}
    for row in source.get(key) or []:
        value = row.get(field) if isinstance(row, dict) else None
        if type(value) not in (int, float) or not math.isfinite(value):
            continue
        full = str(row.get("full_family") or "").strip()
        name = full or str(row.get("family") or "").strip()
        if not name:
            continue
        kind = str(row.get("kind") or "") if mode in ("self", "inclusive") else ""
        recorded = row.get(count)
        if recorded is None:
            recorded = row.get("count")
        if type(recorded) not in (int, float) or not math.isfinite(recorded) or recorded < 0:
            recorded = None
        else:
            recorded = int(recorded)
        # A clipped display label cannot safely identify a family, even if
        # there happens to be only one such prefix in the current report.
        if name.endswith(("...", "…")) or (
            not full and "..." in name.replace("<...>", "").replace("(...)", "")
        ):
            if clipped is not None:
                clipped.append((kind, name, recorded, value))
            continue
        identity = (kind, name)
        n, amount = values.get(identity, (0, 0))
        n = n + recorded if n is not None and recorded is not None else None
        values[identity] = (n, round(amount + value, 6))
    return values
