"""Compact terminal and Markdown rendering for cross-stage family attribution."""

from __future__ import annotations

from itertools import zip_longest
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .trace import Colors

STAGES = {"self": "Self", "inclusive": "Inclusive", "optimizer": "OptFunction", "elf": "ELF"}


def _select(rows: list[dict[str, Any]], is_vs: bool, limit: int) -> list[dict[str, Any]]:
    """Interleave stage rankings without comparing milliseconds to bytes."""
    def rank(row, stage):
        metric = row[stage]
        linked = bool((row["self"] or row["inclusive"]) and (row["optimizer"] or row["elf"]))
        amount = max(metric["before"] or 0, metric["after"] or 0)
        if not is_vs:
            return linked, amount
        delta = metric["delta"]
        if delta is None:
            return 2, amount, linked
        if delta > 0:
            return 4, delta, linked
        if delta < 0:
            return 3, abs(delta), linked
        return int(metric["before_cnt"] != metric["after_cnt"]), amount, linked

    # A single large stage must not crowd the other stages out of the report.
    stages = ("elf", "optimizer", "self", "inclusive") if is_vs else tuple(STAGES)
    queues = []
    for stage in stages:
        indices = [i for i, row in enumerate(rows) if row[stage]]
        indices.sort(key=lambda i: rank(rows[i], stage), reverse=True)
        queues.append(indices[:limit])
    selected = {}
    for batch in zip_longest(*queues):
        # Show measured regressions before one-sided or unchanged evidence.
        candidates = [(stage, i) for stage, i in zip(stages, batch) if i is not None]
        candidates.sort(key=lambda item: rank(rows[item[1]], item[0])[0], reverse=True)
        for _, i in candidates:
            selected[i] = rows[i]
            if len(selected) == limit:
                return list(selected.values())
    return list(selected.values())


def _number(value, signed=False):
    if value is None:
        return "-"
    prefix = "+" if signed and value > 0 else ""
    if isinstance(value, int):
        return f"{prefix}{value:,}"
    if 0 < abs(value) < 0.01:
        return f"{prefix}{value:.3g}"
    return prefix + f"{value:,.3f}".rstrip("0").rstrip(".")


def _measurement(metric, is_vs):
    if not metric:
        return "-"
    unit = "B" if metric["unit"] == "bytes" else "ms"

    show_pair = is_vs and metric["delta"] is not None
    side = "before" if metric["after"] is None else "after"

    def pair(suffix):
        if show_pair:
            return _number(metric["before" + suffix]) + "->" + _number(metric["after" + suffix])
        return _number(metric[side + suffix])

    parts = [pair("") + " " + unit]
    if metric["delta"] is not None:
        parts.append(f"({_number(metric['delta'], signed=True)} {unit})")
    parts.append(pair("_cnt") + "x")
    if any((metric[key] or 0) > 1 for key in ("before_cnt", "after_cnt")):
        parts.append("avg " + pair("_avg"))
    if is_vs and not show_pair:
        parts.append(f"({side} only)")
    return " ".join(parts)


def _compact_name(name: str, max_len: int = 120) -> str:
    if len(name) <= max_len:
        return name
    head = (max_len - 3) // 2
    return name[:head].rstrip(".") + "..." + name[-head:].lstrip(".")


def _md_code(text: str) -> str:
    clean = text.replace("|", "\\|").replace("\n", " ").replace("\r", " ")
    if "`" in clean:
        return f"`` {clean} ``"
    return f"`{clean}`"


def format_attribution_section(
    rows: list[dict[str, Any]], *, is_vs: bool, top_n: int = 15,
    markdown: bool = False, colors: Colors | None = None,
) -> str:
    if not rows or top_n <= 0:
        return ""
    primary = _select([r for r in rows if not r["related_to"]], is_vs, min(top_n, 8))
    # Keep identifiable closures separate. Show those for the selected parents first.
    parents = {row["family"]: i for i, row in enumerate(primary)}
    related = [r for r in rows if r["related_to"]]
    related.sort(key=lambda r: (
        parents.get(r["related_to"], len(primary)),
        -max((r["elf"] or {}).get(side) or 0 for side in ("before", "after")),
        -max((r["optimizer"] or r["self"] or {}).get(side) or 0 for side in ("before", "after")),
    ))
    displayed = primary + related[:min(top_n, 5)]
    ambiguous = sum(row["match"] == "ambiguous" for row in rows)
    heading = f"Family attribution ({len(displayed)} of {len(rows):,} rows, {ambiguous} ambiguous)"
    lines = ["### " + heading if markdown else "\n" + (colors.bold(heading) if colors else heading)]
    note = "Name matches show association only. Missing measurements have no delta."
    if is_vs:
        note += " Values run from before to after."
    if not any(r["elf"] for r in rows):
        note += " No ELF sizes recorded."
    elif is_vs:
        for side in ("before", "after"):
            if not any(r["elf"] and r["elf"][side] is not None for r in rows):
                note += f" No ELF sizes recorded for {side}."
    lines.append(note)
    if markdown:
        lines.extend(["", "| Family | Match | Self | Inclusive | OptFunction | ELF |",
                      "| --- | --- | ---: | ---: | ---: | ---: |"])
    last_parent = None
    for row in displayed:
        parent = row["related_to"]
        name = row["family"]
        if parent:
            # The parent is shown just above this group. Keep the distinguishing
            # return type and closure suffix visible even for deep namespaces.
            stem = parent.removesuffix("<...>")
            prefix, found, suffix = name.rpartition(stem)
            if found and (not prefix or prefix.endswith(" ")):
                name = prefix + "{parent}" + suffix
        name = _compact_name(name)
        if row["kind"]:
            name = f"[{row['kind']}] {name}"
        match = row["match"]
        if markdown:
            label = _md_code(name)
            if parent:
                label += " (related to " + _md_code(_compact_name(parent)) + ")"
            cells = [_measurement(row[stage], is_vs) for stage in STAGES]
            lines.append("| " + " | ".join([label, match, *cells]) + " |")
            continue
        if parent and parent != last_parent:
            lines.append(f"  Related lambdas for {_compact_name(parent)} (separate costs)")
            last_parent = parent
        lines.append(f"  [{match}] {name}")
        for pair in (("self", "inclusive"), ("optimizer", "elf")):
            cells = [f"{STAGES[s]} {_measurement(row[s], is_vs)}" for s in pair if row[s]]
            if cells:
                lines.append("    " + "  |  ".join(cells))
    return "\n".join(lines) + ("\n" if markdown else "")
