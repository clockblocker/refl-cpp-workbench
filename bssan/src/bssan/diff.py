#!/usr/bin/env python3
"""
BSSan Multi-Snapshot Diff (`bssan diff a.json b.json [c.json ...]`).

Compares 2..N saved `bssan` JSON reports across Pass 1 (PP LOC + banned header
chains), Pass 2 (new & fixed hygiene findings), and Pass 3 (AST, template,
object/ELF, mangled symbols, Peak RSS, FE/BE timings, >2x MaxCFG cliff alert),
with `--fail-on-regressions` / `--max-regression-pct` CI gate, Markdown, JSON
(`schema_version = 1`), and SVG (Delta Tornado + Culprit DAG) outputs.
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import math
import re
import sys
from pathlib import Path
from typing import Any

from .trace import SCHEMA_VERSION, Colors, fmt_int, fmt_kb, fmt_mb, shorten

PASS3_METRICS: tuple[tuple[str, str, str], ...] = (
    ("ast_alloc_bytes", "AST MB", "mb"),
    ("class_tpl_specs", "ClsTpl", "int"),
    ("template_spec_types", "TplTyp", "int"),
    ("subst_tpl_parm_types", "Subst", "int"),
    ("decls_total", "Decls", "int"),
    ("stmts_total", "Stmts", "int"),
    ("max_cfg_blocks", "MaxCFG", "int"),
    ("max_instantiation_depth", "MaxDepth", "int"),
    ("obj_bytes", ".o", "kb"),
    ("sec_text", ".text", "kb"),
    ("sec_strtab", ".strtab", "kb"),
    ("total_mangled_name_bytes", "mangled", "kb"),
    ("max_mangled_name_len", "maxSym", "bytes"),
    ("rss_mb", "RSS", "rss"),
    ("fe_ms", "FE ms", "ms"),
    ("be_ms", "BE ms", "ms"),
)

DETERMINISTIC_PASS3_KEYS: frozenset[str] = frozenset(
    {
        "ast_alloc_bytes",
        "class_tpl_specs",
        "template_spec_types",
        "subst_tpl_parm_types",
        "decls_total",
        "stmts_total",
        "max_cfg_blocks",
        "max_instantiation_depth",
        "obj_bytes",
        "sec_text",
        "sec_strtab",
        "total_mangled_name_bytes",
        "max_mangled_name_len",
    }
)


def load_snapshot(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def derive_labels(
    paths: list[Path], explicit_labels: list[str] | None = None
) -> list[str]:
    if explicit_labels:
        flat: list[str] = []
        for item in explicit_labels:
            for tok in item.split(","):
                s = tok.strip()
                if s:
                    flat.append(s)
        if len(flat) == len(paths):
            return flat
        if flat:
            raise ValueError(
                f"--labels provided {len(flat)} label(s) for {len(paths)} snapshot file(s)"
            )

    stems = [p.stem for p in paths]
    if len(set(stems)) == len(stems):
        return stems
    out: list[str] = []
    seen: dict[str, int] = {}
    for p in paths:
        cand = f"{p.parent.name}/{p.stem}" if p.parent.name else p.stem
        if cand in seen:
            seen[cand] += 1
            cand = f"{cand}#{seen[cand]}"
        else:
            seen[cand] = 1
        out.append(cand)
    return out


def _matches_any(value: str, patterns: list[str]) -> bool:
    low = value.lower()
    for pat in patterns:
        p = pat.strip()
        if not p:
            continue
        if any(ch in p for ch in "*?["):
            if fnmatch.fnmatch(value, p) or fnmatch.fnmatch(low, p.lower()):
                return True
        else:
            if p == value or p.lower() in low:
                return True
    return False


def _normalize_finding(f: dict[str, Any]) -> dict[str, Any]:
    return {
        "file": str(f.get("file") or f.get("header") or ""),
        "line": int(f.get("line") or 0),
        "col": int(f.get("col") or 1),
        "check": str(f.get("check") or ""),
        "message": str(f.get("message") or ""),
    }


def _extract_pass3_metric(tu: dict[str, Any], key: str) -> float | int | None:
    if not tu or not tu.get("ok"):
        return None
    ast = tu.get("ast_stats") or {}
    obj = tu.get("object") or {}
    secs = obj.get("sections") or {}
    tr = tu.get("trace") or {}
    totals = tr.get("totals_ms") or {}
    timing = tu.get("timing") or {}

    if key in (
        "ast_alloc_bytes",
        "class_tpl_specs",
        "template_spec_types",
        "subst_tpl_parm_types",
        "decls_total",
        "stmts_total",
        "max_cfg_blocks",
    ):
        return ast.get(key)
    if key == "max_instantiation_depth":
        return tr.get("max_instantiation_depth")
    if key in ("obj_bytes", "total_mangled_name_bytes", "max_mangled_name_len"):
        return obj.get(key)
    if key == "sec_text":
        return secs.get(".text")
    if key == "sec_strtab":
        return secs.get(".strtab")
    if key == "rss_mb":
        return timing.get("rss_mb")
    if key == "fe_ms":
        return totals.get("Frontend")
    if key == "be_ms":
        return totals.get("Backend")
    return None


def _pct_delta(base: float | int | None, cur: float | int | None) -> float | None:
    if base is None or cur is None or base == 0:
        return None
    return round(((float(cur) - float(base)) / float(base)) * 100.0, 1)


def _norm_header_path(raw: Any) -> str:
    if not isinstance(raw, str):
        return ""
    s = raw.strip().replace("\\", "/")
    while s.startswith("./"):
        s = s[2:]
    return s


def _is_valid_nonneg_int(v: Any) -> bool:
    if isinstance(v, bool):
        return False
    if isinstance(v, int):
        return v >= 0
    if isinstance(v, float):
        return math.isfinite(v) and v >= 0.0 and v.is_integer()
    return False


def _is_header_row_ok(row: Any) -> bool:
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


def canonicalize_banned_key(raw: Any) -> str | None:
    """
    Canonicalize a banned-header identity for rules, observations, and culprits.
    Normalizes outer whitespace, one balanced enclosing <...> pair, slash direction,
    and leading './' while preserving case. Rejects empty, non-string, or malformed
    bracketed identities.
    """
    if not isinstance(raw, str):
        return None
    s = raw.strip()
    if not s:
        return None
    if s.startswith("<") or s.endswith(">"):
        if not (s.startswith("<") and s.endswith(">")):
            return None
        s = s[1:-1].strip()
        if not s or "<" in s or ">" in s:
            return None
    elif "<" in s or ">" in s:
        return None
    s = s.replace("\\", "/")
    while s.startswith("./"):
        s = s[2:]
    s = s.strip()
    if not s or "<" in s or ">" in s:
        return None
    return s


def canonicalize_banned_observations(
    header_name: str,
    banned_raw: Any,
    culprits_raw: Any = None,
) -> tuple[dict[str, list[str]], dict[str, str], bool]:
    """
    Canonicalize and deduplicate a single affected header's `banned` and
    `banned_culprits` maps.

    Returns `(canon_banned, canon_culprits, ok)`.
    For duplicate equivalent keys on the same header, resolves routes by priority:
      1. explicit canonical culprit from `banned_culprits`,
      2. valid chain predecessor (`chain[-2]`),
      3. the affected header itself,
    breaking equal-priority ties lexicographically for order independence.
    """
    if not isinstance(banned_raw, dict):
        return ({}, {}, False)
    if culprits_raw is not None and not isinstance(culprits_raw, dict):
        return ({}, {}, False)

    explicit_culs: dict[str, set[str]] = {}
    if isinstance(culprits_raw, dict):
        for ck, cv in culprits_raw.items():
            cb = canonicalize_banned_key(ck)
            if cb is None:
                return ({}, {}, False)
            if isinstance(cv, str):
                norm_c = _norm_header_path(cv)
                if norm_c:
                    explicit_culs.setdefault(cb, set()).add(norm_c)

    chains_by_canon: dict[str, list[list[str]]] = {}
    preds_by_canon: dict[str, set[str]] = {}
    for bk, chain in banned_raw.items():
        cb = canonicalize_banned_key(bk)
        if cb is None:
            return ({}, {}, False)
        norm_chain: list[str] = []
        if isinstance(chain, list):
            for el in chain:
                if isinstance(el, str):
                    norm_chain.append(el)
            # Walk backwards from chain[:-1] skipping intermediate system <...>
            # headers (e.g. TypeTraits.hpp -> <memory> -> <ostream>) to find
            # the project culprit header.
            for el in reversed(norm_chain[:-1]):
                el_s = el.strip()
                if el_s.startswith("<") and el_s.endswith(">"):
                    continue
                pred = _norm_header_path(el_s)
                if pred:
                    preds_by_canon.setdefault(cb, set()).add(pred)
                    break
        chains_by_canon.setdefault(cb, []).append(norm_chain)

    canon_banned: dict[str, list[str]] = {}
    canon_culprits: dict[str, str] = {}
    for cb in sorted(chains_by_canon.keys()):
        if explicit_culs.get(cb):
            chosen_cul = sorted(explicit_culs[cb])[0]
        elif preds_by_canon.get(cb):
            chosen_cul = sorted(preds_by_canon[cb])[0]
        else:
            chosen_cul = header_name
        canon_culprits[cb] = chosen_cul

        def _chain_proj_pred(ch: list[str]) -> str:
            for el in reversed(ch[:-1]):
                el_s = el.strip()
                if el_s.startswith("<") and el_s.endswith(">"):
                    continue
                return _norm_header_path(el_s)
            return ""

        # Deterministically pick a representative chain matching chosen_cul if available
        cands = chains_by_canon[cb]
        matching = [ch for ch in cands if len(ch) >= 2 and _chain_proj_pred(ch) == chosen_cul]
        pool = matching if matching else cands
        canon_banned[cb] = min(pool, key=lambda ch: tuple(ch)) if pool else []

    return (canon_banned, canon_culprits, True)


def compute_multi_diff(
    snapshots: list[dict[str, Any]],
    labels: list[str],
    *,
    headers_filter: list[str] | None = None,
    top_n: int = 15,
    finding_filter: list[str] | None = None,
) -> dict[str, Any]:
    """Compare 2..N bssan JSON snapshots across Pass 1, Pass 2, and Pass 3."""
    if len(snapshots) < 2:
        raise ValueError("compute_multi_diff requires at least 2 snapshots")
    if len(labels) != len(snapshots):
        raise ValueError("labels length must match snapshots length")

    h_pats = [
        tok.strip()
        for item in (headers_filter or [])
        for tok in item.split(",")
        if tok.strip()
    ]
    f_pats = [
        tok.strip()
        for item in (finding_filter or [])
        for tok in item.split(",")
        if tok.strip()
    ]

    # --- Pass 1 multi-snapshot diff ---
    p1_maps: list[dict[str, dict[str, Any]]] = []
    p1_dups: list[set[str]] = []
    p1_valid_lists: list[bool] = []
    p1_has_invalid_entry: list[bool] = []
    for s in snapshots:
        smap: dict[str, dict[str, Any]] = {}
        dups: set[str] = set()
        invalid_entry = False
        p1_obj = s.get("pass1") if isinstance(s, dict) else None
        raw_hdrs = p1_obj.get("headers") if isinstance(p1_obj, dict) else None
        if isinstance(raw_hdrs, list):
            p1_valid_lists.append(True)
            for h in raw_hdrs:
                if not isinstance(h, dict):
                    invalid_entry = True
                    continue
                hp = _norm_header_path(h.get("header"))
                if not hp:
                    invalid_entry = True
                    continue
                if hp in smap or hp in dups:
                    dups.add(hp)
                    smap.pop(hp, None)
                else:
                    smap[hp] = h
        else:
            p1_valid_lists.append(False)
        p1_maps.append(smap)
        p1_dups.append(dups)
        p1_has_invalid_entry.append(invalid_entry)

    all_headers = sorted(set().union(*(m.keys() for m in p1_maps)))
    p1_all_changed: list[dict[str, Any]] = []
    banned_changes: list[dict[str, Any]] = []
    has_comparable_loc = False

    first_valid_p1 = p1_valid_lists[0]
    last_valid_p1 = p1_valid_lists[-1]

    for hname in all_headers:
        if h_pats and not _matches_any(hname, h_pats):
            continue
        pp_locs: list[int | None] = []
        valid_rows: list[dict[str, Any] | None] = []
        for idx, m in enumerate(p1_maps):
            row_h = m.get(hname)
            if (
                p1_valid_lists[idx]
                and row_h is not None
                and hname not in p1_dups[idx]
                and _is_header_row_ok(row_h)
            ):
                valid_rows.append(row_h)
                raw_loc = row_h.get("pp_loc")
                pp_locs.append(int(raw_loc) if _is_valid_nonneg_int(raw_loc) else None)
            else:
                valid_rows.append(None)
                pp_locs.append(None)

        if (
            first_valid_p1
            and last_valid_p1
            and pp_locs[0] is not None
            and pp_locs[-1] is not None
        ):
            has_comparable_loc = True

        base_loc = pp_locs[0]
        deltas = [
            (v - base_loc) if (v is not None and base_loc is not None) else None
            for v in pp_locs
        ]
        pcts = [_pct_delta(base_loc, v) for v in pp_locs]

        base_row = valid_rows[0]
        base_has_failed = (
            (not p1_valid_lists[0])
            or p1_has_invalid_entry[0]
            or (hname in p1_maps[0] and base_row is None)
            or (hname in p1_dups[0])
        )
        if base_row is not None:
            base_banned, _, base_banned_ok = canonicalize_banned_observations(
                hname,
                base_row.get("banned"),
                base_row.get("banned_culprits"),
            )
        else:
            base_banned, base_banned_ok = {}, True

        per_snap_new: list[dict[str, list[str]]] = [{}]
        per_snap_removed: list[dict[str, list[str]]] = [{}]
        any_banned_change = False
        for idx in range(1, len(snapshots)):
            cur_row = valid_rows[idx]
            cur_has_failed = (
                (not p1_valid_lists[idx])
                or p1_has_invalid_entry[idx]
                or (hname in p1_maps[idx] and cur_row is None)
                or (hname in p1_dups[idx])
            )
            if base_has_failed or cur_has_failed or not base_banned_ok:
                per_snap_new.append({})
                per_snap_removed.append({})
                continue
            if cur_row is None:
                # Missing endpoint row must never imply banned-rule removal
                per_snap_new.append({})
                per_snap_removed.append({})
                continue
            cur_banned, _, cur_banned_ok = canonicalize_banned_observations(
                hname,
                cur_row.get("banned"),
                cur_row.get("banned_culprits"),
            )
            if not cur_banned_ok:
                per_snap_new.append({})
                per_snap_removed.append({})
                continue
            new_b = {
                b: cur_banned[b] for b in sorted(set(cur_banned) - set(base_banned))
            }
            rem_b = (
                {
                    b: base_banned[b]
                    for b in sorted(set(base_banned) - set(cur_banned))
                }
                if base_row is not None
                else {}
            )
            per_snap_new.append(new_b)
            per_snap_removed.append(rem_b)
            if new_b or rem_b:
                any_banned_change = True
                banned_changes.append(
                    {
                        "header": hname,
                        "snapshot": labels[idx],
                        "new_banned": new_b,
                        "removed_banned": rem_b,
                    }
                )

        max_abs_delta = max((abs(d) for d in deltas[1:] if d is not None), default=0)
        if h_pats or max_abs_delta > 0 or any_banned_change:
            p1_all_changed.append(
                {
                    "header": hname,
                    "pp_loc": pp_locs,
                    "deltas": deltas,
                    "pcts": pcts,
                    "max_abs_delta": max_abs_delta,
                    "new_banned": per_snap_new,
                    "removed_banned": per_snap_removed,
                }
            )

    p1_all_changed.sort(key=lambda r: (-r["max_abs_delta"], r["header"]))
    p1_rows = (
        p1_all_changed[:top_n] if (not h_pats and top_n > 0) else list(p1_all_changed)
    )

    # --- Pass 2 multi-snapshot diff ---
    # Normalize volatile line-count / line-number tokens in messages for diff-matching
    # and compare as multisets so duplicate findings on different lines preserve exact
    # `base_total + new_count - fixed_count == cur_total` accounting.
    _line_cnt_re = re.compile(r"\(\d+-line\b")
    _line_ref_re = re.compile(r"\bline\s+\d+\b")
    _loc_col_re = re.compile(r":\d+:\d+\b")

    def _finding_diff_key(f: dict[str, Any]) -> tuple[str, str, str]:
        msg_n = _line_cnt_re.sub("(<N>-line", f["message"])
        msg_n = _line_ref_re.sub("line <N>", msg_n)
        msg_n = _loc_col_re.sub(":<L>:<C>", msg_n)
        return (f["file"], f["check"], msg_n)

    def _p2_findings(snap: Any) -> list[dict[str, Any]]:
        if not isinstance(snap, dict):
            return []
        p2_obj = snap.get("pass2")
        if not isinstance(p2_obj, dict):
            return []
        raw_f = p2_obj.get("findings")
        if not isinstance(raw_f, list):
            return []
        return [_normalize_finding(f) for f in raw_f if isinstance(f, dict)]

    def _group_findings(items: list[dict[str, Any]]) -> dict[tuple[str, str, str], list[dict[str, Any]]]:
        grouped: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
        for f in items:
            grouped.setdefault(_finding_diff_key(f), []).append(f)
        for lst in grouped.values():
            lst.sort(key=lambda x: (x["line"], x["message"]))
        return grouped

    p2_totals = [
        (s["pass2"].get("total_findings") if (isinstance(s, dict) and isinstance(s.get("pass2"), dict)) else None)
        for s in snapshots
    ]
    base_findings_raw = _p2_findings(snapshots[0])
    base_groups = _group_findings(base_findings_raw)

    def _keep_finding(f: dict[str, Any]) -> bool:
        if not f_pats:
            return True
        hay = f"{f['file']} {f['check']} {f['message']}"
        return _matches_any(hay, f_pats)

    p2_comparisons: list[dict[str, Any]] = []
    final_new: list[dict[str, Any]] = []
    final_fixed: list[dict[str, Any]] = []

    for idx in range(1, len(snapshots)):
        cur_raw = _p2_findings(snapshots[idx])
        cur_groups = _group_findings(cur_raw)
        new_f_raw: list[dict[str, Any]] = []
        fixed_f_raw: list[dict[str, Any]] = []
        for k in set(base_groups) | set(cur_groups):
            b_lst = base_groups.get(k, [])
            c_lst = cur_groups.get(k, [])
            nb = len(b_lst)
            nc = len(c_lst)
            if nc > nb:
                new_f_raw.extend(c_lst[nb:])
            elif nb > nc:
                fixed_f_raw.extend(b_lst[nc:])
        new_f = sorted(
            (f for f in new_f_raw if _keep_finding(f)),
            key=lambda x: (x["file"], x["line"], x["check"]),
        )
        fixed_f = sorted(
            (f for f in fixed_f_raw if _keep_finding(f)),
            key=lambda x: (x["file"], x["line"], x["check"]),
        )
        p2_comparisons.append(
            {
                "snapshot": labels[idx],
                "new_count": len(new_f),
                "fixed_count": len(fixed_f),
                "new_findings": new_f,
                "fixed_findings": fixed_f,
            }
        )
        if idx == len(snapshots) - 1:
            final_new = new_f
            final_fixed = fixed_f

    # --- Pass 3 multi-snapshot diff ---
    p3_maps: list[dict[str, dict[str, Any]]] = []
    for s in snapshots:
        tmap: dict[str, dict[str, Any]] = {}
        p3_obj = s.get("pass3") if isinstance(s, dict) else None
        raw_tus = p3_obj.get("tus") if isinstance(p3_obj, dict) else None
        if isinstance(raw_tus, list):
            for t in raw_tus:
                if isinstance(t, dict) and isinstance(t.get("tu"), str) and t["tu"]:
                    tmap[t["tu"]] = t
        p3_maps.append(tmap)
    all_tus = sorted(set().union(*(m.keys() for m in p3_maps)))
    p3_tus: list[dict[str, Any]] = []
    p3_alerts: list[dict[str, Any]] = []

    for tu_name in all_tus:
        metrics_out: dict[str, Any] = {}
        for mkey, mlabel, mfmt in PASS3_METRICS:
            vals = [_extract_pass3_metric(m.get(tu_name, {}), mkey) for m in p3_maps]
            if all(v is None for v in vals):
                continue
            base_v = vals[0]
            pcts = [_pct_delta(base_v, v) for v in vals]
            deltas = [
                (
                    round(float(v) - float(base_v), 2)
                    if (v is not None and base_v is not None)
                    else None
                )
                for v in vals
            ]
            metrics_out[mkey] = {
                "label": mlabel,
                "format": mfmt,
                "values": vals,
                "deltas": deltas,
                "pcts": pcts,
            }
            # Detect >2x MaxCFG cliff regression
            if mkey == "max_cfg_blocks" and base_v is not None and float(base_v) > 0:
                for idx in range(1, len(vals)):
                    cv = vals[idx]
                    if cv is not None and float(cv) > 2.0 * float(base_v):
                        ratio = round(float(cv) / float(base_v), 2)
                        p3_alerts.append(
                            {
                                "id": "max-cfg-cliff",
                                "tu": tu_name,
                                "snapshot": labels[idx],
                                "base": int(base_v),
                                "cur": int(cv),
                                "ratio": ratio,
                                "summary": (
                                    f"MaxCFG cliff (>2x Sema AST growth) in {tu_name} [{labels[idx]}]: "
                                    f"{int(base_v):,} -> {int(cv):,} blocks ({ratio:.2f}x). "
                                    "Check backend time and emitted code before attributing a slowdown."
                                ),
                            }
                        )
        if metrics_out:
            p3_tus.append({"tu": tu_name, "metrics": metrics_out})

    return {
        "schema_version": SCHEMA_VERSION,
        "tool": "bssan",
        "subcommand": "diff",
        "labels": labels,
        "pass1": {
            "headers": p1_rows,
            "total_changed_headers": len(p1_all_changed),
            "banned_changes": banned_changes,
            "_all_changed": p1_all_changed,
            "_has_comparable_loc": has_comparable_loc,
        },
        "pass2": {
            "totals": p2_totals,
            "comparisons": p2_comparisons,
            "new_findings": final_new,
            "fixed_findings": final_fixed,
        },
        "pass3": {
            "tus": p3_tus,
            "alerts": p3_alerts,
        },
    }


def evaluate_diff_regressions(
    diff_data: dict[str, Any], *, max_regression_pct: float = 0.0
) -> list[str]:
    """
    Evaluate regressions across snapshots (comparing every subsequent snapshot
    against baseline S0). Returns list of human-readable regression strings.
    """
    labels: list[str] = diff_data.get("labels") or []
    thresh = float(max_regression_pct)
    regressions: list[str] = []

    p1 = diff_data.get("pass1") or {}
    p1_rows = p1.get("_all_changed") or p1.get("headers") or []
    for row in p1_rows:
        h = row["header"]
        for idx in range(1, len(labels)):
            d = row["deltas"][idx] if idx < len(row["deltas"]) else None
            p = row["pcts"][idx] if idx < len(row["pcts"]) else None
            if d is not None and d > 0 and p is not None and p > thresh:
                regressions.append(
                    f"Pass 1 [{labels[idx]}]: {h} pp_loc +{d:,} (+{p:.1f}% > {thresh:.1f}%)"
                )
            nb = row["new_banned"][idx] if idx < len(row["new_banned"]) else {}
            if nb:
                regressions.append(
                    f"Pass 1 [{labels[idx]}]: {h} newly pulls banned {sorted(nb.keys())}"
                )

    p2 = diff_data.get("pass2") or {}
    for comp in p2.get("comparisons") or []:
        if comp.get("new_count", 0) > 0:
            sample = comp["new_findings"][0]
            regressions.append(
                f"Pass 2 [{comp['snapshot']}]: +{comp['new_count']} new hygiene finding(s) "
                f"(e.g. {sample['file']}:{sample['line']} [{sample['check']}])"
            )

    p3 = diff_data.get("pass3") or {}
    for alert in p3.get("alerts") or []:
        regressions.append(f"Pass 3 [{alert['snapshot']}]: {alert['summary']}")

    for tu_entry in p3.get("tus") or []:
        tu_name = tu_entry["tu"]
        for mkey, md in (tu_entry.get("metrics") or {}).items():
            if mkey not in DETERMINISTIC_PASS3_KEYS:
                continue
            for idx in range(1, len(labels)):
                d = md["deltas"][idx] if idx < len(md["deltas"]) else None
                p = md["pcts"][idx] if idx < len(md["pcts"]) else None
                if d is not None and d > 0 and p is not None and p > thresh:
                    regressions.append(
                        f"Pass 3 [{labels[idx]}]: {tu_name} {md['label']} +{p:.1f}% > {thresh:.1f}%"
                    )

    return regressions


# =============================================================================
# Formatting (Terminal & Markdown)
# =============================================================================


def _fmt_metric_val(val: float | int | None, fmt: str) -> str:
    if val is None:
        return "-"
    if fmt == "mb":
        return fmt_mb(val)
    if fmt == "kb":
        return fmt_kb(val)
    if fmt == "bytes":
        return f"{int(val):,}B"
    if fmt == "rss":
        return f"{float(val):.1f} MB"
    if fmt == "ms":
        return f"{float(val):.1f}"
    return fmt_int(val)


def format_multi_diff_report(
    diff_data: dict[str, Any],
    *,
    markdown: bool = False,
    colors: Colors | None = None,
    top_n: int = 15,
    regressions: list[str] | None = None,
) -> str:
    c = colors or Colors(False)
    labels: list[str] = diff_data["labels"]
    lines: list[str] = []

    p1 = diff_data.get("pass1") or {}
    p2 = diff_data.get("pass2") or {}
    p3 = diff_data.get("pass3") or {}

    if markdown:
        lines.append(
            f"## BSSan Multi-Snapshot Diff: {' → '.join(f'`{l}`' for l in labels)}"
        )
        lines.append("")

        p1_rows = p1.get("headers") or []
        if p1_rows:
            lines.append("### Pass 1 — Header PP LOC & Banned Header Deltas")
            cols = ["Header", *labels]
            for lbl in labels[1:]:
                cols.append(f"Δ vs {labels[0]} ({lbl})")
            lines.append("| " + " | ".join(cols) + " |")
            lines.append("| --- | " + " | ".join("---:" for _ in cols[1:]) + " |")
            for row in p1_rows:
                vals = [f"`{row['header']}`"]
                for v in row["pp_loc"]:
                    vals.append(fmt_int(v))
                for idx in range(1, len(labels)):
                    d = row["deltas"][idx]
                    p = row["pcts"][idx]
                    if d is None:
                        vals.append("-")
                    else:
                        vals.append(
                            f"{d:+,} ({p:+.1f}%)" if p is not None else f"{d:+,}"
                        )
                lines.append("| " + " | ".join(vals) + " |")
            lines.append("")

        b_changes = p1.get("banned_changes") or []
        if b_changes:
            lines.append("### Pass 1 — Banned Header Changes & Culprit Chains")
            for ch in b_changes[: top_n * 2]:
                for bname, chain in ch["new_banned"].items():
                    lines.append(
                        f"- **NEW `<{bname}>`** in `{ch['header']}` ({ch['snapshot']}): `{' -> '.join(chain)}`"
                    )
                for bname, chain in ch["removed_banned"].items():
                    lines.append(
                        f"- **REMOVED `<{bname}>`** in `{ch['header']}` ({ch['snapshot']}): `{' -> '.join(chain)}`"
                    )
            lines.append("")

        p2_comps = p2.get("comparisons") or []
        if any(t is not None for t in (p2.get("totals") or [])):
            lines.append("### Pass 2 — Hygiene Findings Diff")
            tot_str = " → ".join(
                f"**{lbl}**: {t if t is not None else '-'}"
                for lbl, t in zip(labels, p2["totals"])
            )
            lines.append(tot_str)
            lines.append("")
            for comp in p2_comps:
                lines.append(
                    f"- vs `{labels[0]}` → `{comp['snapshot']}`: **+{comp['new_count']} new**, **-{comp['fixed_count']} fixed**"
                )
                for f in comp["new_findings"][:top_n]:
                    lines.append(
                        f"  - `[NEW]` `{f['file']}:{f['line']}` `[{f['check']}]` {f['message']}"
                    )
                for f in comp["fixed_findings"][:top_n]:
                    lines.append(
                        f"  - `[FIXED]` `{f['file']}:{f['line']}` `[{f['check']}]` {f['message']}"
                    )
            lines.append("")

        p3_tus = p3.get("tus") or []
        if p3_tus:
            lines.append("### Pass 3 — Deterministic AST / Object / Trace Diff")
            for alert in p3.get("alerts") or []:
                lines.append(f"- **ALERT (`{alert['id']}`)**: {alert['summary']}")
            for tu_entry in p3_tus:
                lines.append(f"#### TU: `{tu_entry['tu']}`")
                cols = ["Metric", *labels, *(f"Δ% ({l})" for l in labels[1:])]
                lines.append("| " + " | ".join(cols) + " |")
                lines.append("| --- | " + " | ".join("---:" for _ in cols[1:]) + " |")
                for mkey, _, _ in PASS3_METRICS:
                    md = tu_entry["metrics"].get(mkey)
                    if not md:
                        continue
                    row_cells = [md["label"]]
                    for v in md["values"]:
                        row_cells.append(_fmt_metric_val(v, md["format"]))
                    for idx in range(1, len(labels)):
                        p = md["pcts"][idx]
                        row_cells.append(f"{p:+.1f}%" if p is not None else "-")
                    lines.append("| " + " | ".join(row_cells) + " |")
                lines.append("")

        if regressions is not None:
            if regressions:
                lines.append(f"### Regression Gate: FAILED ({len(regressions)})")
                for r in regressions:
                    lines.append(f"- {r}")
            else:
                lines.append("### Regression Gate: PASS")
            lines.append("")

        return "\n".join(lines) + "\n"

    # Terminal output
    lines.append(c.bold(f"=== BSSan Multi-Snapshot Diff: {' -> '.join(labels)} ==="))

    p1_rows = p1.get("headers") or []
    lines.append(c.bold(c.cyan("\n[Pass 1] Preprocessed LOC & Banned Header Changes")))
    if p1_rows:
        hdr_w = max(24, max(len(r["header"]) for r in p1_rows))
        hdr_cols = [f"{'Header':<{hdr_w}}"]
        sep_cols = [f"{'-'*hdr_w}"]
        for lbl in labels:
            hdr_cols.append(f"{shorten(lbl, 12):>12}")
            sep_cols.append(f"{'-'*12}")
        for lbl in labels[1:]:
            hdr_cols.append(f"{'Δ ' + shorten(lbl, 14):>18}")
            sep_cols.append(f"{'-'*18}")
        lines.append("  " + " ".join(hdr_cols))
        lines.append("  " + " ".join(sep_cols))
        for row in p1_rows:
            cells = [f"{row['header']:<{hdr_w}}"]
            for v in row["pp_loc"]:
                cells.append(f"{fmt_int(v):>12}")
            for idx in range(1, len(labels)):
                d = row["deltas"][idx]
                p = row["pcts"][idx]
                if d is None:
                    cells.append(f"{'-':>18}")
                else:
                    raw = f"{d:+,} ({p:+.1f}%)" if p is not None else f"{d:+,}"
                    col = c.red if d > 0 else (c.green if d < 0 else c.dim)
                    cells.append(" " * max(0, 18 - len(raw)) + col(raw))
            lines.append("  " + " ".join(cells))
    else:
        lines.append(c.green("  Zero Pass 1 PP LOC or banned-header changes."))

    b_changes = p1.get("banned_changes") or []
    if b_changes:
        lines.append(c.bold("\n  Banned Header Changes (with culprit chains):"))
        for ch in b_changes[: top_n * 2]:
            for bname, chain in ch["new_banned"].items():
                lines.append(
                    f"    {c.red('+<' + bname + '>')} in {ch['header']} [{ch['snapshot']}]: "
                    f"{c.dim(' -> '.join(chain))}"
                )
            for bname, chain in ch["removed_banned"].items():
                lines.append(
                    f"    {c.green('-<' + bname + '>')} in {ch['header']} [{ch['snapshot']}]: "
                    f"{c.dim(' -> '.join(chain))}"
                )

    if any(t is not None for t in (p2.get("totals") or [])):
        lines.append(c.bold(c.cyan("\n[Pass 2] Hygiene Findings Diff")))
        tot_s = " -> ".join(
            f"{lbl}={t if t is not None else '-'}"
            for lbl, t in zip(labels, p2["totals"])
        )
        lines.append(f"  Totals: {tot_s}")
        for comp in p2.get("comparisons") or []:
            lines.append(
                f"  {labels[0]} -> {comp['snapshot']}: "
                f"{c.red('+' + str(comp['new_count']) + ' new') if comp['new_count'] else c.green('+0 new')}, "
                f"{c.green('-' + str(comp['fixed_count']) + ' fixed') if comp['fixed_count'] else c.dim('-0 fixed')}"
            )
            for f in comp["new_findings"][:top_n]:
                lines.append(
                    f"    {c.red('[NEW]')}   {f['file']}:{f['line']} [{f['check']}] {f['message']}"
                )
            for f in comp["fixed_findings"][:top_n]:
                lines.append(
                    f"    {c.green('[FIXED]')} {f['file']}:{f['line']} [{f['check']}] {f['message']}"
                )

    p3_tus = p3.get("tus") or []
    if p3_tus:
        lines.append(
            c.bold(c.cyan("\n[Pass 3] Deterministic AST / Object / RSS / Trace Diff"))
        )
        for alert in p3.get("alerts") or []:
            lines.append(f"  {c.red('[' + alert['id'] + ']')} {alert['summary']}")
        for tu_entry in p3_tus:
            lines.append(c.bold(f"\n  TU: {tu_entry['tu']}"))
            hdr_cols = [f"{'Metric':<12}"]
            sep_cols = [f"{'-'*12}"]
            for lbl in labels:
                hdr_cols.append(f"{shorten(lbl, 12):>12}")
                sep_cols.append(f"{'-'*12}")
            for lbl in labels[1:]:
                hdr_cols.append(f"{'Δ% ' + shorten(lbl, 8):>11}")
                sep_cols.append(f"{'-'*11}")
            lines.append("    " + " ".join(hdr_cols))
            lines.append("    " + " ".join(sep_cols))
            for mkey, _, _ in PASS3_METRICS:
                md = tu_entry["metrics"].get(mkey)
                if not md:
                    continue
                cells = [f"{md['label']:<12}"]
                for v in md["values"]:
                    cells.append(f"{_fmt_metric_val(v, md['format']):>12}")
                for idx in range(1, len(labels)):
                    p = md["pcts"][idx]
                    if p is None:
                        cells.append(f"{'-':>11}")
                    else:
                        raw = f"{p:+.1f}%"
                        col = c.red if p > 0.5 else (c.green if p < -0.5 else c.dim)
                        cells.append(" " * max(0, 11 - len(raw)) + col(raw))
                lines.append("    " + " ".join(cells))

    if regressions is not None:
        lines.append("")
        if regressions:
            lines.append(
                c.bold(
                    c.red(f"REGRESSION GATE: FAILED ({len(regressions)} regression(s))")
                )
            )
            for reg in regressions:
                lines.append(c.red(f"  \u2717 {reg}"))
        else:
            lines.append(c.bold(c.green("REGRESSION GATE: PASS")))

    lines.append("")
    return "\n".join(lines)


# =============================================================================
# CLI
# =============================================================================


def build_diff_parser(prog: str = "bssan diff") -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog=prog,
        description=(
            "Multi-snapshot comparison across 2..N saved BSSan JSON reports "
            "(Pass 1 PP LOC & banned culprit chains, Pass 2 new/fixed findings, "
            "Pass 3 AST/ELF/RSS/FE/BE side-by-side table, regression gate, and SVG)."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument(
        "snapshots",
        nargs="+",
        type=Path,
        help="2 or more saved BSSan JSON report files (first = baseline)",
    )
    ap.add_argument(
        "--labels",
        action="append",
        default=[],
        help="Optional comma-separated or repeatable labels for each snapshot (default: file stems)",
    )
    ap.add_argument(
        "--headers",
        action="extend",
        nargs="+",
        default=[],
        help="Pass 1 filter: exact header name, substring, or glob (space-separated, comma-separated, or repeatable)",
    )
    ap.add_argument(
        "--top",
        type=int,
        default=15,
        help="Top N largest PP LOC deltas / findings to display (default: 15)",
    )
    ap.add_argument(
        "--filter",
        dest="finding_filter",
        action="append",
        default=[],
        help="Pass 2 finding filter: substring or glob matching file, check, or message (repeatable)",
    )
    ap.add_argument(
        "--fail-on-regressions",
        action="store_true",
        help="Exit 1 if any Pass 1/2/3 regression is detected across saved snapshots",
    )
    ap.add_argument(
        "--max-regression-pct",
        type=float,
        default=None,
        help="Fail (exit 1) if any Pass 1 PP LOC or Pass 3 deterministic metric regresses > F%% (also catches new banned headers & Pass 2 findings)",
    )
    ap.add_argument("--markdown", action="store_true", help="Emit Markdown tables")
    ap.add_argument(
        "--json",
        dest="json_out",
        help="Write diff JSON to PATH (or '-' for stdout)",
    )
    ap.add_argument(
        "--svg", type=Path, help="Write SVG Delta Tornado + Culprit DAG to PATH"
    )
    ap.add_argument(
        "--theme",
        default="dark",
        choices=["dark", "light", "both"],
        help="SVG theme: dark, light, or both (default: dark)",
    )
    ap.add_argument("--no-color", action="store_true", help="Disable ANSI colors")
    return ap


def run_diff_cli(argv: list[str], *, prog: str = "bssan diff") -> int:
    ap = build_diff_parser(prog=prog)
    args = ap.parse_args(argv)

    if len(args.snapshots) < 2:
        print("error: diff requires at least 2 snapshot JSON files", file=sys.stderr)
        return 2

    snapshots: list[dict[str, Any]] = []
    for p in args.snapshots:
        if not p.is_file():
            print(f"error: snapshot file not found: {p}", file=sys.stderr)
            return 2
        try:
            snapshots.append(load_snapshot(p))
        except (OSError, json.JSONDecodeError) as ex:
            print(f"error: failed to load {p}: {ex}", file=sys.stderr)
            return 2

    try:
        labels = derive_labels(args.snapshots, args.labels or None)
        diff_data = compute_multi_diff(
            snapshots,
            labels,
            headers_filter=args.headers,
            top_n=args.top,
            finding_filter=args.finding_filter,
        )
    except ValueError as ex:
        print(f"error: {ex}", file=sys.stderr)
        return 2

    gate_enabled = bool(args.fail_on_regressions or args.max_regression_pct is not None)
    regressions: list[str] | None = None
    if gate_enabled:
        thresh = (
            float(args.max_regression_pct)
            if args.max_regression_pct is not None
            else 0.0
        )
        regressions = evaluate_diff_regressions(diff_data, max_regression_pct=thresh)
        diff_data["regressions"] = regressions
        diff_data["passed"] = len(regressions) == 0

    # Strip internal Pass 1 private metadata before public JSON serialization,
    # keeping local references for SVG rendering.
    p1_all_changed = None
    p1_has_comparable_loc = None
    if isinstance(diff_data.get("pass1"), dict):
        p1_all_changed = diff_data["pass1"].pop("_all_changed", None)
        p1_has_comparable_loc = diff_data["pass1"].pop("_has_comparable_loc", None)

    if args.json_out:
        raw = json.dumps(diff_data, indent=2) + "\n"
        if args.json_out == "-":
            sys.stdout.write(raw)
        else:
            out_p = Path(args.json_out)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text(raw, encoding="utf-8")

    if args.svg:
        from .svg import render_diff_svg, write_svg_outputs

        svg_diff = diff_data
        if (
            (p1_all_changed is not None or p1_has_comparable_loc is not None)
            and isinstance(diff_data.get("pass1"), dict)
        ):
            svg_diff = dict(diff_data)
            svg_diff["pass1"] = dict(diff_data["pass1"])
            if p1_all_changed is not None:
                svg_diff["pass1"]["_all_changed"] = p1_all_changed
            if p1_has_comparable_loc is not None:
                svg_diff["pass1"]["_has_comparable_loc"] = p1_has_comparable_loc

        written = write_svg_outputs(
            args.svg,
            args.theme,
            lambda th: render_diff_svg(svg_diff, snapshots=snapshots, theme=th),
        )
        for wp in written:
            print(f"[bssan diff] wrote SVG: {wp}", file=sys.stderr)

    if args.json_out != "-":
        c = Colors(
            enabled=(not args.no_color and not args.markdown and sys.stdout.isatty())
        )
        sys.stdout.write(
            format_multi_diff_report(
                diff_data,
                markdown=args.markdown,
                colors=c,
                top_n=args.top,
                regressions=regressions,
            )
        )

    if gate_enabled and regressions:
        return 1
    return 0
