"""Join recorded family measurements across stages without summing their costs."""

from __future__ import annotations

from typing import Any

from .families import METRICS, family_values
from .identity import match_families


def _metric(
    mode: str, family: str,
    before: tuple[int | None, float] | None,
    after: tuple[int | None, float] | None,
) -> dict[str, Any] | None:
    if before is None and after is None:
        return None
    bc, b = before or (None, None)
    ac, a = after or (None, None)
    b_avg = round(b / bc, 6) if b is not None and bc and bc > 0 else None
    a_avg = round(a / ac, 6) if a is not None and ac and ac > 0 else None
    return {
        "family": family,
        "unit": "bytes" if mode == "elf" else "ms",
        "before": b, "after": a,
        "delta": round(a - b, 6) if b is not None and a is not None else None,
        "before_cnt": bc, "after_cnt": ac,
        "before_avg": b_avg, "after_avg": a_avg,
        "avg_delta": round(a_avg - b_avg, 6) if b_avg is not None and a_avg is not None else None,
    }


def attribute_families(
    result: dict[str, Any], before: dict[str, Any] | None = None
) -> list[dict[str, Any]]:
    """Match the union once so a collision on either side keeps both builds separate."""
    rows = []

    def collect(source: dict[str, Any], baseline: bool):
        measurements = {}
        for mode in METRICS:
            clipped = []
            measurements[mode] = family_values(source, mode, clipped=clipped)
            # Old reports can have only a shortened label. Preserve each
            # observation independently, even within the same stage.
            for kind, name, count, value in clipped:
                entry = (count, value)
                sides = (entry, None) if baseline else (None, entry)
                rows.append({
                    "family": name, "kind": kind, "match": "unmatched", "related_to": None,
                    **dict.fromkeys(METRICS), mode: _metric(mode, name, *sides),
                })
        return measurements

    left = collect(before or {}, True)
    right = collect(result, False)
    keys = {mode: left[mode].keys() | right[mode].keys() for mode in METRICS}
    if not any(keys.values()):
        return rows
    groups = match_families(
        keys["self"] | keys["inclusive"],
        {name for _, name in keys["optimizer"]},
        {name for _, name in keys["elf"]},
    )
    for group in groups:
        frontend = group["frontend"]
        kind, family = frontend or ("", group["optimizer"] or group["elf"])
        row = {
            "family": family, "kind": kind, "match": group["match"],
            "related_to": group["related_to"],
        }
        for mode in METRICS:
            key = frontend if mode in ("self", "inclusive") else ("", group[mode])
            row[mode] = None
            if key and key[1]:
                row[mode] = _metric(mode, key[1], left[mode].get(key), right[mode].get(key))
        rows.append(row)
    return sorted(rows, key=lambda row: (row['family'], row['kind']))
