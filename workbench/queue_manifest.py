"""Structured upstream PR queue manifest validation, Markdown rendering, and GitHub sync."""
from __future__ import annotations

import copy
import difflib
import heapq
import json
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Union
from urllib.parse import urlparse

from .gh_cli import bgh_supports, find_bgh, find_gh, run_bgh_json
from .pr_audit import (
    AuditFinding,
    audit_description_text,
    audit_diff_static,
    audit_git_pr,
    audit_queue_manifest,
    compile_check_description_snippets,
    extract_compilable_cpp_snippets,
    format_audit_findings,
)

DEFAULT_MANIFEST_REL = Path("queue/upstream-queue.json")
DEFAULT_MIRROR_REL = Path(".work/reflect-cpp/mirror.git")
DEFAULT_UPSTREAM_REPO = "munich-data-engineering/reflect-cpp"
DEFAULT_MERGED_COMMENT_MARKER = "<!-- merged-upstream -->"
DEFAULT_DESCRIPTIONS_COMMENT_MARKER = "<!-- pr-descriptions -->"
DEFAULT_WORKBENCH_REPO = "clockblocker/refl-cpp-workbench"
DEFAULT_PARKED_PR_URL = "https://github.com/clockblocker/reflect-cpp/pull/208"
DEFAULT_PARKED_PR_LABEL = "#208"
DEFAULT_SSOT_BRANCH_URL = "https://github.com/clockblocker/reflect-cpp/tree/discuss/ssot"
GITHUB_COMMENT_MAX_CHARS = 65_536

ItemKey = Union[int, str]


def item_key(item: dict[str, Any]) -> ItemKey:
    """Return canonical item identity: fork_pr (int) for PR-keyed items, else short commit SHA."""
    fork_pr = item.get("fork_pr")
    if _is_int(fork_pr):
        return fork_pr
    return str(item["commit"])


def item_key_label(key: ItemKey) -> str:
    return f"#{key}" if isinstance(key, int) else str(key)


def item_commits(item: dict[str, Any]) -> list[dict[str, str]]:
    """Return ordered bottom-to-top commit dicts ({commit, full_sha}) for an item or merged entry."""
    commits = item.get("commits")
    if isinstance(commits, list) and commits:
        return [c for c in commits if isinstance(c, dict)]
    if isinstance(item.get("commit"), str) and isinstance(item.get("full_sha"), str):
        return [{"commit": item["commit"], "full_sha": item["full_sha"]}]
    return []


def item_primary_commit(item: dict[str, Any]) -> tuple[str, str]:
    """Return (short_sha, full_sha) for the tip (last) commit of an item."""
    commits = item_commits(item)
    if not commits:
        return "", ""
    tip = commits[-1]
    return str(tip.get("commit", "")), str(tip.get("full_sha", ""))


def item_parents(item: dict[str, Any]) -> list[ItemKey]:
    """Return deduplicated ordered parent keys from item['parent'] and optional item['parents']."""
    out: list[ItemKey] = []
    par = item.get("parent")
    if par is not None:
        out.append(par)
    extra = item.get("parents")
    if isinstance(extra, list):
        for p in extra:
            if p is not None and p not in out:
                out.append(p)
    return out


def item_description_filename(item: dict[str, Any]) -> str:
    """Return description filename: pr-<fork_pr>.md for PR-keyed items, else <commit>.md."""
    fork_pr = item.get("fork_pr")
    if _is_int(fork_pr):
        return f"pr-{fork_pr}.md"
    return f"{item['commit']}.md"


def _fork_pr_url(pr: dict[str, Any], fork_pr: int) -> str:
    return f"https://github.com/{pr['repo']}/pull/{fork_pr}"

_TRUNCATED_WOLF_SHA = "ac2461f68feda1fdc7a7c8e812b9ab4b80520b7"
_INLINE_LINK_RE = re.compile(r"(\[(?:`[^`]*`|[^\[\]\\]|\\.)+\])\((https://[^\s)]+)\)")
_FENCE_RE = re.compile(r"^\s*```")

_HEX8_RE = re.compile(r"^[0-9a-f]{8}$")
_HEX40_RE = re.compile(r"^[0-9a-f]{40}$")
_HEX_SHORT_OR_FULL_RE = re.compile(r"^[0-9a-f]{7,40}$")
_REPO_RE = re.compile(r"^[^/\s]+/[^/\s]+$")
_PROD_LOC_RE = re.compile(r"^\+\d+/-\d+$")
_PLUS_SCORE_RE = re.compile(r"^(\d+)\+$")
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

_AXIS_LIMITS: dict[str, int] = {"S": 30, "M": 30, "D": 25, "R": 15}
_REQUIRED_TOP_LEVEL_KEYS = (
    "pr",
    "rubric",
    "items",
    "merged",
    "follow_ups",
    "parked",
    "verification",
)
_ALLOWED_TOP_LEVEL_KEYS = set(_REQUIRED_TOP_LEVEL_KEYS) | {"$schema"}


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_nonempty_str(value: Any) -> bool:
    return isinstance(value, str) and len(value.strip()) > 0


def _is_valid_https_url(value: Any) -> bool:
    if not isinstance(value, str) or not value or any(ch.isspace() for ch in value):
        return False
    parsed = urlparse(value)
    return parsed.scheme == "https" and bool(parsed.netloc) and "." in parsed.netloc


def _is_valid_iso_date(value: Any) -> bool:
    if not isinstance(value, str) or not _ISO_DATE_RE.match(value):
        return False
    try:
        datetime.strptime(value, "%Y-%m-%d")
    except ValueError:
        return False
    return True


def load_manifest(path: Path | str) -> dict[str, Any]:
    """Load and parse a queue manifest JSON file."""
    manifest_path = Path(path)
    raw = manifest_path.read_text(encoding="utf-8")
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError(f"Manifest root must be a JSON object, got {type(data).__name__}")
    return data


def save_manifest(path: Path | str, data: dict[str, Any]) -> None:
    """Write a queue manifest dict deterministically to JSON."""
    manifest_path = Path(path)
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(
        json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )


def _validate_pr(pr: Any, errors: list[str]) -> None:
    if not isinstance(pr, dict):
        errors.append("pr: must be an object")
        return
    for key in ("repo", "comment_marker", "branch", "base"):
        if not _is_nonempty_str(pr.get(key)):
            errors.append(f"pr.{key}: must be a non-empty string")
    if _is_nonempty_str(pr.get("repo")) and not _REPO_RE.match(pr["repo"]):
        errors.append(f"pr.repo: expected 'owner/name', got {pr['repo']!r}")
    if "upstream_repo" in pr and pr["upstream_repo"] is not None:
        if not _is_nonempty_str(pr["upstream_repo"]) or not _REPO_RE.match(pr["upstream_repo"]):
            errors.append(
                f"pr.upstream_repo: expected 'owner/name', got {pr['upstream_repo']!r}"
            )
    if not _is_int(pr.get("number")) or pr["number"] < 1:
        errors.append(f"pr.number: must be a positive integer, got {pr.get('number')!r}")
    if "comment_id" in pr and pr["comment_id"] is not None:
        if not _is_nonempty_str(pr["comment_id"]):
            errors.append("pr.comment_id: must be a non-empty string or null")
    if "merged_comment_marker" in pr and pr["merged_comment_marker"] is not None:
        if not _is_nonempty_str(pr["merged_comment_marker"]):
            errors.append("pr.merged_comment_marker: must be a non-empty string")
    if "merged_comment_id" in pr and pr["merged_comment_id"] is not None:
        if not _is_nonempty_str(pr["merged_comment_id"]):
            errors.append("pr.merged_comment_id: must be a non-empty string or null")
    if "descriptions_comment_marker" in pr and pr["descriptions_comment_marker"] is not None:
        if not _is_nonempty_str(pr["descriptions_comment_marker"]):
            errors.append("pr.descriptions_comment_marker: must be a non-empty string")
    if "descriptions_comment_id" in pr and pr["descriptions_comment_id"] is not None:
        if not _is_nonempty_str(pr["descriptions_comment_id"]):
            errors.append("pr.descriptions_comment_id: must be a non-empty string or null")
    if "comment_urls" in pr and pr["comment_urls"] is not None:
        curls = pr["comment_urls"]
        if not isinstance(curls, dict):
            errors.append("pr.comment_urls: must be an object")
        else:
            allowed_keys = {"agents", "descriptions", "merged"}
            unknown_keys = sorted(set(curls.keys()) - allowed_keys)
            if unknown_keys:
                errors.append(
                    f"pr.comment_urls: unexpected key(s): {', '.join(unknown_keys)}"
                )
            for k in sorted(set(curls.keys()) & allowed_keys):
                v = curls[k]
                if v is not None and not _is_valid_https_url(v):
                    errors.append(
                        f"pr.comment_urls.{k}: must be a valid https:// URL or null, got {v!r}"
                    )


def _validate_rubric(rubric: Any, errors: list[str]) -> None:
    if not isinstance(rubric, dict):
        errors.append("rubric: must be an object")
        return
    cutline = rubric.get("cutline")
    if not _is_int(cutline) or not (0 <= cutline <= 100):
        errors.append(f"rubric.cutline: must be an integer in 0..100, got {cutline!r}")
    if not _is_valid_https_url(rubric.get("corpus_issue_url")):
        errors.append(
            f"rubric.corpus_issue_url: must be a valid https:// URL, got {rubric.get('corpus_issue_url')!r}"
        )
    if "corpus_issue_label" in rubric and rubric["corpus_issue_label"] is not None:
        if not _is_nonempty_str(rubric["corpus_issue_label"]):
            errors.append("rubric.corpus_issue_label: must be a non-empty string")

    corpus = rubric.get("corpus")
    if not isinstance(corpus, list) or not corpus:
        errors.append("rubric.corpus: must be a non-empty list")
    else:
        for idx, entry in enumerate(corpus):
            if not isinstance(entry, dict):
                errors.append(f"rubric.corpus[{idx}]: must be an object")
                continue
            if not _is_nonempty_str(entry.get("name")):
                errors.append(f"rubric.corpus[{idx}].name: must be a non-empty string")
            if not _is_valid_https_url(entry.get("url")):
                errors.append(
                    f"rubric.corpus[{idx}].url: must be a valid https:// URL, got {entry.get('url')!r}"
                )

    axes = rubric.get("axes")
    if not isinstance(axes, list) or not axes:
        errors.append("rubric.axes: must be a non-empty list")
    else:
        seen_codes: set[str] = set()
        total_max = 0
        for idx, axis in enumerate(axes):
            if not isinstance(axis, dict):
                errors.append(f"rubric.axes[{idx}]: must be an object")
                continue
            code = axis.get("code")
            if code not in _AXIS_LIMITS:
                errors.append(f"rubric.axes[{idx}].code: expected one of S/M/D/R, got {code!r}")
            elif code in seen_codes:
                errors.append(f"rubric.axes[{idx}].code: duplicate axis code {code!r}")
            else:
                seen_codes.add(code)
            if not _is_nonempty_str(axis.get("label")):
                errors.append(f"rubric.axes[{idx}].label: must be a non-empty string")
            max_pts = axis.get("max_points")
            if not _is_int(max_pts) or max_pts < 1:
                errors.append(
                    f"rubric.axes[{idx}].max_points: must be a positive integer, got {max_pts!r}"
                )
            else:
                total_max += max_pts
                if code in _AXIS_LIMITS and max_pts != _AXIS_LIMITS[code]:
                    errors.append(
                        f"rubric.axes[{idx}].max_points: expected {_AXIS_LIMITS[code]} for {code}, got {max_pts}"
                    )
            if not _is_nonempty_str(axis.get("criteria")):
                errors.append(f"rubric.axes[{idx}].criteria: must be a non-empty string")
        if len(seen_codes) == 4 and total_max != 100:
            errors.append(f"rubric.axes: max_points sum to {total_max}, expected 100")


def _validate_score(score: Any, prefix: str, errors: list[str]) -> None:
    if not isinstance(score, dict):
        errors.append(f"{prefix}: must be an object")
        return

    total = score.get("total")
    numeric_total: int | None = None
    if _is_int(total):
        if not (0 <= total <= 100):
            errors.append(f"{prefix}.total: integer score must be in 0..100, got {total}")
        else:
            numeric_total = total
    elif isinstance(total, str):
        m = _PLUS_SCORE_RE.match(total)
        if not m:
            errors.append(
                f"{prefix}.total: string score must match '<int>+' (e.g. '67+'), got {total!r}"
            )
        else:
            val = int(m.group(1))
            if not (0 <= val <= 100):
                errors.append(f"{prefix}.total: numeric score out of 0..100 range: {total!r}")
            else:
                numeric_total = val
    else:
        errors.append(f"{prefix}.total: must be an integer or '<int>+' string, got {total!r}")

    if "note" in score and score["note"] is not None and not _is_nonempty_str(score["note"]):
        errors.append(f"{prefix}.note: must be a non-empty string or null")

    present_axes = [ax for ax in ("S", "M", "D", "R") if ax in score and score[ax] is not None]
    if not present_axes:
        return

    if len(present_axes) != 4:
        missing = [ax for ax in ("S", "M", "D", "R") if ax not in present_axes]
        errors.append(f"{prefix}: partial axis breakdown; missing {', '.join(missing)}")

    axis_sum = 0
    all_axes_valid = True
    for ax in present_axes:
        val = score[ax]
        limit = _AXIS_LIMITS[ax]
        if not _is_int(val):
            errors.append(f"{prefix}.{ax}: must be an integer, got {val!r}")
            all_axes_valid = False
        elif not (0 <= val <= limit):
            errors.append(f"{prefix}.{ax}: must be in 0..{limit}, got {val}")
            all_axes_valid = False
        else:
            axis_sum += val

    if len(present_axes) == 4 and all_axes_valid and numeric_total is not None:
        if axis_sum != numeric_total:
            errors.append(
                f"{prefix}: S+M+D+R = {axis_sum} does not equal total {total!r}"
            )


def _numeric_score(score: dict[str, Any]) -> int:
    total = score["total"]
    if _is_int(total):
        return total
    m = _PLUS_SCORE_RE.match(str(total))
    if m:
        return int(m.group(1))
    raise ValueError(f"Invalid score.total: {total!r}")


def assign_ranks(items: list[dict[str, Any]]) -> list[tuple[int, dict[str, Any]]]:
    """Compute 1..N ranks via score-prioritized topological sort (max-heap Kahn's algorithm).

    Supports both PR-keyed items (`fork_pr` int with `parent` / `parents` PR numbers,
    including multi-commit PRs) and legacy commit-keyed items (`commit` hex SHA).
    Ready items (in-degree 0) are popped in order of (-numeric_score, manifest_index),
    placing higher-score items first while strictly respecting every parent -> child
    dependency and breaking equal-score ties deterministically by manifest order.
    """
    by_key: dict[ItemKey, int] = {}
    for idx, item in enumerate(items):
        key = item_key(item)
        if key in by_key:
            raise ValueError(f"Duplicate item key {item_key_label(key)!r}")
        by_key[key] = idx

    children: dict[int, list[int]] = {idx: [] for idx in range(len(items))}
    in_degree: list[int] = [0] * len(items)

    for idx, item in enumerate(items):
        for par_key in item_parents(item):
            if par_key not in by_key:
                raise ValueError(
                    f"Item {item_key_label(item_key(item))!r} references missing parent "
                    f"{item_key_label(par_key)!r}"
                )
            parent_idx = by_key[par_key]
            children[parent_idx].append(idx)
            in_degree[idx] += 1

    heap: list[tuple[int, int]] = []
    for idx, deg in enumerate(in_degree):
        if deg == 0:
            heapq.heappush(heap, (-_numeric_score(items[idx]["score"]), idx))

    ranked: list[tuple[int, dict[str, Any]]] = []
    while heap:
        _, idx = heapq.heappop(heap)
        ranked.append((len(ranked) + 1, items[idx]))
        for child_idx in children[idx]:
            in_degree[child_idx] -= 1
            if in_degree[child_idx] == 0:
                heapq.heappush(heap, (-_numeric_score(items[child_idx]["score"]), child_idx))

    if len(ranked) != len(items):
        stuck = [item_key_label(item_key(items[i])) for i, deg in enumerate(in_degree) if deg > 0]
        raise ValueError(
            f"Parent dependency cycle detected involving item(s): {', '.join(stuck)}"
        )

    return ranked


def _validate_commit_list(
    entry: dict[str, Any],
    prefix: str,
    seen_commits: dict[str, int],
    seen_full_shas: dict[str, int],
    idx: int,
    errors: list[str],
    *,
    forbidden_commits: set[str] | None = None,
    forbidden_full_shas: set[str] | None = None,
) -> list[tuple[str, str]]:
    """Validate commits[] (or legacy commit + full_sha) on an item or merged entry."""
    pairs: list[tuple[str, str]] = []
    has_commits = "commits" in entry and entry["commits"] is not None
    if has_commits:
        raw_commits = entry["commits"]
        if not isinstance(raw_commits, list) or not raw_commits:
            errors.append(f"{prefix}.commits: must be a non-empty list of {{commit, full_sha}}")
            return pairs
        for c_idx, cref in enumerate(raw_commits):
            c_prefix = f"{prefix}.commits[{c_idx}]"
            if not isinstance(cref, dict):
                errors.append(f"{c_prefix}: must be an object")
                continue
            commit = cref.get("commit")
            full_sha = cref.get("full_sha")
            c_ok = isinstance(commit, str) and bool(_HEX8_RE.match(commit))
            f_ok = isinstance(full_sha, str) and bool(_HEX40_RE.match(full_sha))
            if not c_ok:
                errors.append(f"{c_prefix}.commit: must be an 8-char lowercase hex SHA, got {commit!r}")
            if not f_ok:
                errors.append(f"{c_prefix}.full_sha: must be a 40-char lowercase hex SHA, got {full_sha!r}")
            if c_ok and f_ok and not full_sha.startswith(commit):
                errors.append(f"{c_prefix}: full_sha {full_sha!r} does not start with commit {commit!r}")
            if c_ok:
                if commit in seen_commits:
                    errors.append(
                        f"{c_prefix}.commit: duplicate short SHA {commit!r} (first seen at index {seen_commits[commit]})"
                    )
                elif forbidden_commits and commit in forbidden_commits:
                    errors.append(f"{c_prefix}.commit: {commit!r} appears in both 'items' and 'merged'")
                else:
                    seen_commits[commit] = idx
            if f_ok:
                if full_sha in seen_full_shas:
                    errors.append(
                        f"{c_prefix}.full_sha: duplicate full SHA {full_sha!r} (first seen at index {seen_full_shas[full_sha]})"
                    )
                elif forbidden_full_shas and full_sha in forbidden_full_shas:
                    errors.append(f"{c_prefix}.full_sha: {full_sha!r} appears in both 'items' and 'merged'")
                else:
                    seen_full_shas[full_sha] = idx
            if c_ok and f_ok:
                pairs.append((commit, full_sha))
        return pairs

    commit = entry.get("commit")
    full_sha = entry.get("full_sha")
    commit_ok = isinstance(commit, str) and bool(_HEX8_RE.match(commit))
    full_ok = isinstance(full_sha, str) and bool(_HEX40_RE.match(full_sha))
    if not commit_ok:
        errors.append(f"{prefix}.commit: must be an 8-char lowercase hex SHA, got {commit!r}")
    else:
        if commit in seen_commits:
            errors.append(
                f"{prefix}.commit: duplicate short SHA {commit!r} (first seen at index {seen_commits[commit]})"
            )
        elif forbidden_commits and commit in forbidden_commits:
            errors.append(f"{prefix}.commit: {commit!r} appears in both 'items' and 'merged'")
        else:
            seen_commits[commit] = idx
    if not full_ok:
        errors.append(f"{prefix}.full_sha: must be a 40-char lowercase hex SHA, got {full_sha!r}")
    else:
        if full_sha in seen_full_shas:
            errors.append(
                f"{prefix}.full_sha: duplicate full SHA {full_sha!r} (first seen at index {seen_full_shas[full_sha]})"
            )
        elif forbidden_full_shas and full_sha in forbidden_full_shas:
            errors.append(f"{prefix}.full_sha: {full_sha!r} appears in both 'items' and 'merged'")
        else:
            seen_full_shas[full_sha] = idx
    if commit_ok and full_ok:
        if not full_sha.startswith(commit):
            errors.append(f"{prefix}: full_sha {full_sha!r} does not start with commit {commit!r}")
        pairs.append((commit, full_sha))
    return pairs


def _validate_items(items: Any, errors: list[str]) -> dict[ItemKey, dict[str, Any]]:
    by_key: dict[ItemKey, dict[str, Any]] = {}
    if not isinstance(items, list) or not items:
        errors.append("items: must be a non-empty list")
        return by_key

    seen_commits: dict[str, int] = {}
    seen_full_shas: dict[str, int] = {}
    seen_fork_prs: dict[int, int] = {}
    seen_branches: dict[str, int] = {}

    pr_keyed_count = sum(
        1 for it in items if isinstance(it, dict) and "fork_pr" in it and it["fork_pr"] is not None
    )
    is_pr_keyed = pr_keyed_count > 0

    for idx, item in enumerate(items):
        prefix = f"items[{idx}]"
        if not isinstance(item, dict):
            errors.append(f"{prefix}: must be an object")
            continue

        if "rank" in item:
            errors.append(
                f"{prefix}.rank: hand-written 'rank' is forbidden (ranks are computed from score + parent DAG)"
            )

        pairs = _validate_commit_list(item, prefix, seen_commits, seen_full_shas, idx, errors)

        if is_pr_keyed:
            fork_pr = item.get("fork_pr")
            if not _is_int(fork_pr) or fork_pr < 1:
                errors.append(
                    f"{prefix}.fork_pr: must be a positive integer in PR-keyed manifest, got {fork_pr!r}"
                )
            else:
                if fork_pr in seen_fork_prs:
                    errors.append(
                        f"{prefix}.fork_pr: duplicate PR #{fork_pr} (first seen at index {seen_fork_prs[fork_pr]})"
                    )
                else:
                    seen_fork_prs[fork_pr] = idx
                    by_key[fork_pr] = item
            branch = item.get("branch")
            if not _is_nonempty_str(branch):
                errors.append(f"{prefix}.branch: must be a non-empty string in PR-keyed manifest")
            elif branch in seen_branches:
                errors.append(
                    f"{prefix}.branch: duplicate branch {branch!r} (first seen at index {seen_branches[branch]})"
                )
            else:
                seen_branches[branch] = idx
        else:
            if pairs:
                by_key[pairs[-1][0]] = item
            elif isinstance(item.get("commit"), str) and _HEX8_RE.match(item["commit"]):
                by_key[item["commit"]] = item

        if not _is_nonempty_str(item.get("title")):
            errors.append(f"{prefix}.title: must be a non-empty string")
        if not _is_nonempty_str(item.get("status")):
            errors.append(f"{prefix}.status: must be a non-empty string")

        if "upstream_pr" in item and item["upstream_pr"] is not None:
            if not _is_int(item["upstream_pr"]) or item["upstream_pr"] < 1:
                errors.append(
                    f"{prefix}.upstream_pr: must be a positive integer or null, got {item['upstream_pr']!r}"
                )

        if "status_note" in item and item["status_note"] is not None:
            if not _is_nonempty_str(item["status_note"]):
                errors.append(f"{prefix}.status_note: must be a non-empty string or null")

        prod_loc = item.get("prod_loc")
        if not isinstance(prod_loc, str) or not _PROD_LOC_RE.match(prod_loc):
            errors.append(
                f"{prefix}.prod_loc: must match '+<add>/-<del>', got {prod_loc!r}"
            )

        files = item.get("files")
        if not _is_int(files) or files < 1:
            errors.append(f"{prefix}.files: must be a positive integer, got {files!r}")

        if "files_note" in item and item["files_note"] is not None:
            if not _is_nonempty_str(item["files_note"]):
                errors.append(f"{prefix}.files_note: must be a non-empty string or null")

        _validate_score(item.get("score"), f"{prefix}.score", errors)

        if "parent_note" in item and item["parent_note"] is not None:
            if not _is_nonempty_str(item["parent_note"]):
                errors.append(f"{prefix}.parent_note: must be a non-empty string or null")

        if "test_files" in item and item["test_files"] is not None:
            if not isinstance(item["test_files"], list) or not all(
                _is_nonempty_str(tf) for tf in item["test_files"]
            ):
                errors.append(f"{prefix}.test_files: must be a list of non-empty strings")

        if "agent_notes" in item and item["agent_notes"] is not None:
            if not isinstance(item["agent_notes"], list) or not all(
                _is_nonempty_str(an) for an in item["agent_notes"]
            ):
                errors.append(f"{prefix}.agent_notes: must be a list of non-empty strings")

        _validate_refs(item.get("refs"), f"{prefix}.refs", errors)

    # Second pass: validate parent/parents references and check for DAG cycles.
    parent_edges: dict[ItemKey, list[ItemKey]] = {}
    for idx, item in enumerate(items):
        if not isinstance(item, dict):
            continue
        prefix = f"items[{idx}]"
        raw_parents: list[tuple[str, Any]] = []
        if item.get("parent") is not None:
            raw_parents.append((f"{prefix}.parent", item["parent"]))
        if "parents" in item and item["parents"] is not None:
            if not isinstance(item["parents"], list):
                errors.append(f"{prefix}.parents: must be a list")
            else:
                for p_idx, pval in enumerate(item["parents"]):
                    raw_parents.append((f"{prefix}.parents[{p_idx}]", pval))

        if not raw_parents:
            continue

        cur_key: ItemKey | None = None
        if is_pr_keyed:
            fp = item.get("fork_pr")
            if _is_int(fp) and fp in by_key:
                cur_key = fp
        else:
            c_short, _ = item_primary_commit(item)
            if c_short and c_short in by_key:
                cur_key = c_short

        for field_label, pval in raw_parents:
            if is_pr_keyed:
                if not _is_int(pval) or pval < 1:
                    errors.append(
                        f"{field_label}: must be a positive fork_pr integer in PR-keyed manifest, got {pval!r}"
                    )
                    continue
            else:
                if not isinstance(pval, str) or not _HEX8_RE.match(pval):
                    errors.append(
                        f"{field_label}: must be an 8-char lowercase hex commit SHA or null, got {pval!r}"
                    )
                    continue
            if pval not in by_key:
                errors.append(
                    f"{field_label}: referenced parent {item_key_label(pval)!r} does not exist in items"
                )
                continue
            if cur_key is not None:
                if pval == cur_key:
                    errors.append(
                        f"{field_label}: item {item_key_label(cur_key)!r} cannot be its own parent (dependency cycle)"
                    )
                else:
                    parent_edges.setdefault(cur_key, [])
                    if pval not in parent_edges[cur_key]:
                        parent_edges[cur_key].append(pval)

    # Cycle detection across all valid parent -> child edges via Kahn's algorithm.
    if parent_edges:
        nodes = list(by_key.keys())
        children_map: dict[ItemKey, list[ItemKey]] = {k: [] for k in nodes}
        indeg: dict[ItemKey, int] = {k: 0 for k in nodes}
        for child, pars in parent_edges.items():
            for par in pars:
                children_map[par].append(child)
                indeg[child] += 1
        ready = [k for k, d in indeg.items() if d == 0]
        visited = 0
        while ready:
            cur = ready.pop()
            visited += 1
            for nxt in children_map[cur]:
                indeg[nxt] -= 1
                if indeg[nxt] == 0:
                    ready.append(nxt)
        if visited != len(nodes):
            cycle_nodes = sorted(
                (item_key_label(k) for k, d in indeg.items() if d > 0)
            )
            errors.append(
                f"items: parent dependency cycle detected involving item(s): {', '.join(cycle_nodes)}"
            )

    return by_key


def _validate_refs(refs: Any, prefix: str, errors: list[str]) -> None:
    if not isinstance(refs, list):
        errors.append(f"{prefix}: must be a list")
        return
    for r_idx, ref in enumerate(refs):
        r_prefix = f"{prefix}[{r_idx}]"
        if not isinstance(ref, dict):
            errors.append(f"{r_prefix}: must be an object")
            continue
        has_label = _is_nonempty_str(ref.get("label"))
        has_raw = _is_nonempty_str(ref.get("raw"))
        if not has_label and not has_raw:
            errors.append(f"{r_prefix}: must specify non-empty 'label' or 'raw'")
        if "url" in ref and ref["url"] is not None:
            if not _is_valid_https_url(ref["url"]):
                errors.append(
                    f"{r_prefix}.url: must be a valid https:// URL, got {ref['url']!r}"
                )
            if not has_label:
                errors.append(f"{r_prefix}: 'label' is required when 'url' is set")
        for opt_str in ("prefix", "suffix", "sep"):
            if opt_str in ref and ref[opt_str] is not None:
                if not isinstance(ref[opt_str], str):
                    errors.append(f"{r_prefix}.{opt_str}: must be a string")


def _validate_merged(
    merged: Any, active_by_key: dict[ItemKey, dict[str, Any]], errors: list[str]
) -> dict[str, dict[str, Any]]:
    by_commit: dict[str, dict[str, Any]] = {}
    if not isinstance(merged, list):
        errors.append("merged: must be a list")
        return by_commit

    active_short_shas: set[str] = set()
    active_full_shas: set[str] = set()
    active_fork_prs: set[int] = set()
    for it in active_by_key.values():
        if not isinstance(it, dict):
            continue
        if _is_int(it.get("fork_pr")):
            active_fork_prs.add(it["fork_pr"])
        for cref in item_commits(it):
            if cref.get("commit"):
                active_short_shas.add(cref["commit"])
            if cref.get("full_sha"):
                active_full_shas.add(cref["full_sha"])

    seen_commits: dict[str, int] = {}
    seen_full_shas: dict[str, int] = {}
    seen_fork_prs: dict[int, int] = {}

    for idx, entry in enumerate(merged):
        prefix = f"merged[{idx}]"
        if not isinstance(entry, dict):
            errors.append(f"{prefix}: must be an object")
            continue

        pairs = _validate_commit_list(
            entry,
            prefix,
            seen_commits,
            seen_full_shas,
            idx,
            errors,
            forbidden_commits=active_short_shas,
            forbidden_full_shas=active_full_shas,
        )
        for short_sha, _ in pairs:
            by_commit[short_sha] = entry

        if "fork_pr" in entry and entry["fork_pr"] is not None:
            fp = entry["fork_pr"]
            if not _is_int(fp) or fp < 1:
                errors.append(f"{prefix}.fork_pr: must be a positive integer or null, got {fp!r}")
            elif fp in seen_fork_prs:
                errors.append(f"{prefix}.fork_pr: duplicate PR #{fp}")
            elif fp in active_fork_prs:
                errors.append(f"{prefix}.fork_pr: PR #{fp} appears in both 'items' and 'merged'")
            else:
                seen_fork_prs[fp] = idx

        if "branch" in entry and entry["branch"] is not None:
            if not _is_nonempty_str(entry["branch"]):
                errors.append(f"{prefix}.branch: must be a non-empty string or null")

        if not _is_nonempty_str(entry.get("title")):
            errors.append(f"{prefix}.title: must be a non-empty string")
        if not _is_int(entry.get("upstream_pr")) or entry["upstream_pr"] < 1:
            errors.append(
                f"{prefix}.upstream_pr: must be a positive integer, got {entry.get('upstream_pr')!r}"
            )
        if "merged_at" in entry and entry["merged_at"] is not None:
            if not _is_valid_iso_date(entry["merged_at"]):
                errors.append(
                    f"{prefix}.merged_at: must be a valid YYYY-MM-DD date or null, got {entry['merged_at']!r}"
                )

        prod_loc = entry.get("prod_loc")
        if not isinstance(prod_loc, str) or not _PROD_LOC_RE.match(prod_loc):
            errors.append(f"{prefix}.prod_loc: must match '+<add>/-<del>', got {prod_loc!r}")

        files = entry.get("files")
        if not _is_int(files) or files < 1:
            errors.append(f"{prefix}.files: must be a positive integer, got {files!r}")

        if "files_note" in entry and entry["files_note"] is not None:
            if not _is_nonempty_str(entry["files_note"]):
                errors.append(f"{prefix}.files_note: must be a non-empty string or null")

        if "note" in entry and entry["note"] is not None:
            if not _is_nonempty_str(entry["note"]):
                errors.append(f"{prefix}.note: must be a non-empty string or null")

        _validate_score(entry.get("score"), f"{prefix}.score", errors)
        _validate_refs(entry.get("refs"), f"{prefix}.refs", errors)

    return by_commit


def _validate_follow_ups(
    follow_ups: Any, by_key: dict[ItemKey, dict[str, Any]], errors: list[str]
) -> None:
    if not isinstance(follow_ups, list):
        errors.append("follow_ups: must be a list")
        return
    commit_to_key: dict[str, ItemKey] = {}
    for k, it in by_key.items():
        for cref in item_commits(it):
            if cref.get("commit"):
                commit_to_key[cref["commit"]] = k

    for idx, fu in enumerate(follow_ups):
        prefix = f"follow_ups[{idx}]"
        if not isinstance(fu, dict):
            errors.append(f"{prefix}: must be an object")
            continue
        if "rank" in fu:
            errors.append(
                f"{prefix}.rank: hand-written 'rank' is forbidden (key follow-ups by 'fork_pr' or 'commit')"
            )
        has_pr = "fork_pr" in fu and fu["fork_pr"] is not None
        has_commit = "commit" in fu and fu["commit"] is not None
        if not has_pr and not has_commit:
            errors.append(f"{prefix}: must specify 'fork_pr' or 'commit'")
        if has_pr:
            fp = fu["fork_pr"]
            if not _is_int(fp) or fp < 1:
                errors.append(f"{prefix}.fork_pr: must be a positive integer, got {fp!r}")
            elif by_key and fp not in by_key:
                errors.append(f"{prefix}.fork_pr: referenced PR #{fp} does not exist in items")
        if has_commit:
            commit = fu["commit"]
            if not isinstance(commit, str) or not _HEX8_RE.match(commit):
                errors.append(
                    f"{prefix}.commit: must be an 8-char lowercase hex SHA, got {commit!r}"
                )
            elif by_key and commit not in by_key and commit not in commit_to_key:
                errors.append(
                    f"{prefix}.commit: referenced commit {commit!r} does not exist in items"
                )
        if not _is_nonempty_str(fu.get("note")):
            errors.append(f"{prefix}.note: must be a non-empty string")
        pr_ref = fu.get("pr_ref")
        if pr_ref is not None:
            if isinstance(pr_ref, str):
                if not pr_ref.strip():
                    errors.append(f"{prefix}.pr_ref: must be a non-empty string")
            elif isinstance(pr_ref, dict):
                if not _is_nonempty_str(pr_ref.get("label")):
                    errors.append(f"{prefix}.pr_ref.label: must be a non-empty string")
                if not _is_valid_https_url(pr_ref.get("url")):
                    errors.append(
                        f"{prefix}.pr_ref.url: must be a valid https:// URL, got {pr_ref.get('url')!r}"
                    )
                if "prefix" in pr_ref and pr_ref["prefix"] is not None:
                    if not isinstance(pr_ref["prefix"], str):
                        errors.append(f"{prefix}.pr_ref.prefix: must be a string")
            else:
                errors.append(f"{prefix}.pr_ref: must be a string, object, or null")


def _validate_parked(parked: Any, errors: list[str]) -> None:
    if not isinstance(parked, list):
        errors.append("parked: must be a list")
        return
    for idx, entry in enumerate(parked):
        prefix = f"parked[{idx}]"
        if not isinstance(entry, dict):
            errors.append(f"{prefix}: must be an object")
            continue
        if not _is_nonempty_str(entry.get("item")):
            errors.append(f"{prefix}.item: must be a non-empty string")
        score = entry.get("score")
        if _is_int(score):
            if not (0 <= score <= 100):
                errors.append(f"{prefix}.score: integer must be in 0..100, got {score}")
        elif not _is_nonempty_str(score):
            errors.append(f"{prefix}.score: must be an integer or non-empty string, got {score!r}")
        if not _is_nonempty_str(entry.get("why")):
            errors.append(f"{prefix}.why: must be a non-empty string")
        issue = entry.get("issue")
        if issue is not None:
            if not isinstance(issue, dict):
                errors.append(f"{prefix}.issue: must be an object or null")
            else:
                if not _is_nonempty_str(issue.get("label")):
                    errors.append(f"{prefix}.issue.label: must be a non-empty string")
                if not _is_valid_https_url(issue.get("url")):
                    errors.append(
                        f"{prefix}.issue.url: must be a valid https:// URL, got {issue.get('url')!r}"
                    )


def _validate_verification(verification: Any, errors: list[str]) -> None:
    if not isinstance(verification, list):
        errors.append("verification: must be a list")
        return
    for idx, entry in enumerate(verification):
        prefix = f"verification[{idx}]"
        if not isinstance(entry, dict):
            errors.append(f"{prefix}: must be an object")
            continue
        if not _is_nonempty_str(entry.get("target")):
            errors.append(f"{prefix}.target: must be a non-empty string")
        sha = entry.get("sha")
        if not isinstance(sha, str) or not _HEX_SHORT_OR_FULL_RE.match(sha):
            errors.append(f"{prefix}.sha: must be a 7..40-char lowercase hex SHA, got {sha!r}")
        if "note" in entry and entry["note"] is not None and not _is_nonempty_str(entry["note"]):
            errors.append(f"{prefix}.note: must be a non-empty string or null")
        checks = entry.get("checks")
        if not isinstance(checks, list) or not checks:
            errors.append(f"{prefix}.checks: must be a non-empty list")
        else:
            for c_idx, chk in enumerate(checks):
                c_prefix = f"{prefix}.checks[{c_idx}]"
                if not isinstance(chk, dict):
                    errors.append(f"{c_prefix}: must be an object")
                    continue
                if not _is_nonempty_str(chk.get("label")):
                    errors.append(f"{c_prefix}.label: must be a non-empty string")
                if "context" in chk and chk["context"] is not None:
                    if not _is_nonempty_str(chk["context"]):
                        errors.append(f"{c_prefix}.context: must be a non-empty string or null")
                if not _is_nonempty_str(chk.get("details")):
                    errors.append(f"{c_prefix}.details: must be a non-empty string")


def _validate_against_git(
    data: dict[str, Any],
    git_dir: Path | str,
    by_key: dict[ItemKey, dict[str, Any]],
    merged_by_commit: dict[str, dict[str, Any]],
    errors: list[str],
) -> None:
    git_path = Path(git_dir)
    if not git_path.exists():
        errors.append(f"git cross-check: git_dir does not exist: {git_path}")
        return

    pr = data.get("pr")
    items = data.get("items")
    if not isinstance(pr, dict) or not isinstance(items, list):
        return
    base = pr.get("base")
    branch = pr.get("branch")
    if not _is_nonempty_str(base) or not _is_nonempty_str(branch):
        return

    rev_range = f"{base}..{branch}"
    cmd = ["git", f"--git-dir={git_path}", "rev-list", "--reverse", rev_range]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()
        errors.append(f"git cross-check: `git rev-list --reverse {rev_range}` failed: {detail}")
        return

    git_shas = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
    git_pos = {sha: i for i, sha in enumerate(git_shas)}
    active_shas: list[str] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        for cref in item_commits(item):
            if cref.get("full_sha"):
                active_shas.append(cref["full_sha"])
    active_set = set(active_shas)
    merged_set: set[str] = set()
    for entry in merged_by_commit.values():
        if not isinstance(entry, dict):
            continue
        for cref in item_commits(entry):
            if cref.get("full_sha"):
                merged_set.add(cref["full_sha"])
    git_set = set(git_shas)

    # Commits already moved to `merged` may still sit on the branch prior to the next rebase.
    known_shas = active_set | merged_set
    missing_in_manifest = [sha[:8] for sha in git_shas if sha not in known_shas]
    extra_in_manifest = [sha[:8] for sha in active_shas if sha and sha not in git_set]

    if missing_in_manifest:
        errors.append(
            f"git cross-check: manifest is missing commit(s) from {rev_range}: "
            f"{', '.join(missing_in_manifest)}"
        )
    if extra_in_manifest:
        errors.append(
            f"git cross-check: manifest has extra commit(s) not in {rev_range}: "
            f"{', '.join(extra_in_manifest)}"
        )

    # Verify intra-PR commit order and parent -> child PR commit ordering on rev_range.
    for item in items:
        if not isinstance(item, dict):
            continue
        c_list = item_commits(item)
        child_positions = [git_pos[c["full_sha"]] for c in c_list if c.get("full_sha") in git_pos]
        if len(child_positions) > 1 and child_positions != sorted(child_positions):
            errors.append(
                f"git cross-check: commits inside item {item_key_label(item_key(item))!r} "
                f"are out of git order in {rev_range}"
            )
        if not child_positions:
            continue
        min_child_pos = min(child_positions)
        for par_key in item_parents(item):
            if par_key not in by_key:
                continue
            par_commits = item_commits(by_key[par_key])
            par_positions = [
                git_pos[c["full_sha"]] for c in par_commits if c.get("full_sha") in git_pos
            ]
            if par_positions and max(par_positions) >= min_child_pos:
                errors.append(
                    f"git cross-check: parent {item_key_label(par_key)!r} "
                    f"(max git pos {max(par_positions) + 1}) must precede child "
                    f"{item_key_label(item_key(item))!r} (min git pos {min_child_pos + 1}) in {rev_range}"
                )

    # Verify fork PR head branches exist in the mirror when PR-keyed.
    branch_items = [it for it in items if isinstance(it, dict) and _is_nonempty_str(it.get("branch"))]
    if branch_items:
        ref_proc = subprocess.run(
            ["git", f"--git-dir={git_path}", "for-each-ref", "--format=%(refname:short)", "refs/heads/", "refs/remotes/origin/"],
            capture_output=True,
            text=True,
            check=False,
        )
        if ref_proc.returncode == 0:
            available_refs = {ln.strip() for ln in ref_proc.stdout.splitlines() if ln.strip()}
            missing_branches = [
                f"{item_key_label(item_key(it))} ({it['branch']})"
                for it in branch_items
                if it["branch"] not in available_refs and f"origin/{it['branch']}" not in available_refs
            ]
            if missing_branches:
                errors.append(
                    f"git cross-check: missing PR branch ref(s) in {git_path}: "
                    + ", ".join(missing_branches[:10])
                    + (f" (+{len(missing_branches) - 10} more)" if len(missing_branches) > 10 else "")
                )


def _validate_queue_dir(
    data: dict[str, Any], queue_dir: Path | str, errors: list[str]
) -> None:
    qdir = Path(queue_dir)
    header_path = qdir / "pr-header.md"
    if not header_path.is_file():
        errors.append(f"queue_dir: missing required PR header file {header_path}")
    else:
        header_txt = header_path.read_text(encoding="utf-8")
        if not header_txt.strip():
            errors.append(f"queue_dir: PR header file is empty: {header_path}")
        if _TRUNCATED_WOLF_SHA in header_txt:
            errors.append(
                f"queue_dir: {header_path} contains truncated 39-char wolf SHA {_TRUNCATED_WOLF_SHA!r}"
            )

    agent_bench_path = qdir / "agent-benchmarks.md"
    if agent_bench_path.is_file():
        bench_txt = agent_bench_path.read_text(encoding="utf-8")
        if not bench_txt.strip():
            errors.append(f"queue_dir: agent benchmarks file is empty: {agent_bench_path}")
        if _TRUNCATED_WOLF_SHA in bench_txt:
            errors.append(
                f"queue_dir: {agent_bench_path} contains truncated 39-char wolf SHA {_TRUNCATED_WOLF_SHA!r}"
            )

    items = data.get("items")
    if not isinstance(items, list):
        return
    desc_dir = qdir / "descriptions"
    for item in items:
        if not isinstance(item, dict):
            continue
        if _is_int(item.get("fork_pr")):
            desc_path = desc_dir / f"pr-{item['fork_pr']}.md"
        else:
            commit = item.get("commit")
            if not isinstance(commit, str) or not _HEX8_RE.match(commit):
                continue
            desc_path = desc_dir / f"{commit}.md"
        if not desc_path.is_file():
            errors.append(f"queue_dir: missing PR description file {desc_path}")
            continue
        desc_txt = desc_path.read_text(encoding="utf-8")
        if not desc_txt.strip():
            errors.append(f"queue_dir: PR description file is empty: {desc_path}")
        if _TRUNCATED_WOLF_SHA in desc_txt:
            errors.append(
                f"queue_dir: {desc_path} contains truncated 39-char wolf SHA {_TRUNCATED_WOLF_SHA!r}"
            )


def validate_manifest(
    data: Any,
    git_dir: Path | str | None = None,
    queue_dir: Path | str | None = None,
) -> list[str]:
    """Validate a queue manifest dict, and optionally cross-check git commits and local description files.

    Returns a list of human-readable error strings (empty list means valid).
    """
    errors: list[str] = []
    if not isinstance(data, dict):
        return [f"manifest root: expected object, got {type(data).__name__}"]

    if _TRUNCATED_WOLF_SHA in json.dumps(data):
        errors.append(
            f"manifest: contains truncated 39-char wolf SHA {_TRUNCATED_WOLF_SHA!r} "
            "(expected 40-char ac2461f68feda41fdc7a7c8e812b9ab4b80520b7)"
        )

    for key in _REQUIRED_TOP_LEVEL_KEYS:
        if key not in data:
            errors.append(f"manifest root: missing required top-level key {key!r}")

    unknown = sorted(set(data.keys()) - _ALLOWED_TOP_LEVEL_KEYS)
    if unknown:
        errors.append(f"manifest root: unexpected top-level key(s): {', '.join(unknown)}")

    if "pr" in data:
        _validate_pr(data["pr"], errors)
    if "rubric" in data:
        _validate_rubric(data["rubric"], errors)
    by_commit: dict[str, dict[str, Any]] = {}
    if "items" in data:
        by_commit = _validate_items(data["items"], errors)
    merged_by_commit: dict[str, dict[str, Any]] = {}
    if "merged" in data:
        merged_by_commit = _validate_merged(data["merged"], by_commit, errors)
    if "follow_ups" in data:
        _validate_follow_ups(data["follow_ups"], by_commit, errors)
    if "parked" in data:
        _validate_parked(data["parked"], errors)
    if "verification" in data:
        _validate_verification(data["verification"], errors)

    if git_dir is not None:
        _validate_against_git(data, git_dir, by_commit, merged_by_commit, errors)
    if queue_dir is not None:
        _validate_queue_dir(data, queue_dir, errors)

    return errors


def _match_item_selector(items: list[dict[str, Any]], selector: str) -> int:
    sel = selector.strip()
    if not sel:
        raise ValueError(
            "Selector must be a non-empty fork PR number, upstream PR number, branch, or commit SHA prefix."
        )

    pr_num: int | None = None
    if sel.startswith("#") and sel[1:].isdigit():
        pr_num = int(sel[1:])
    elif sel.isdigit() and len(sel) <= 6:
        pr_num = int(sel)

    if pr_num is not None:
        pr_matches = [
            idx
            for idx, it in enumerate(items)
            if it.get("fork_pr") == pr_num or it.get("upstream_pr") == pr_num
        ]
        if len(pr_matches) == 1:
            return pr_matches[0]
        if len(pr_matches) > 1:
            labels = ", ".join(item_key_label(item_key(items[i])) for i in pr_matches)
            raise ValueError(
                f"Ambiguous PR selector {selector!r} matches multiple items: {labels}"
            )
        if sel.startswith("#"):
            raise ValueError(f"No queued item matches PR #{pr_num}.")

    # Branch name exact match
    branch_matches = [idx for idx, it in enumerate(items) if it.get("branch") == sel]
    if len(branch_matches) == 1:
        return branch_matches[0]

    sel_lower = sel.lower()
    sha_matches = [
        idx
        for idx, it in enumerate(items)
        if any(
            c.get("commit", "").startswith(sel_lower) or c.get("full_sha", "").startswith(sel_lower)
            for c in item_commits(it)
        )
    ]
    if len(sha_matches) == 1:
        return sha_matches[0]
    if len(sha_matches) > 1:
        labels = ", ".join(item_key_label(item_key(items[i])) for i in sha_matches)
        raise ValueError(
            f"Ambiguous commit selector {selector!r} matches multiple items: {labels}"
        )
    raise ValueError(f"No queued item matches selector {selector!r}.")


def mark_merged(
    data: dict[str, Any],
    selector: str,
    *,
    upstream_pr: int | None = None,
    merged_at: str | None = None,
    note: str | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Move a queued item matching `selector` into `merged`, unblocking children and follow-ups.

    Returns `(updated_manifest, summary_dict)`. Does not mutate `data` in place.
    """
    pre_errors = validate_manifest(data)
    if pre_errors:
        joined = "\n  - ".join(pre_errors)
        raise ValueError(f"Cannot mark-merged on invalid manifest:\n  - {joined}")

    updated = copy.deepcopy(data)
    items: list[dict[str, Any]] = updated["items"]
    match_idx = _match_item_selector(items, selector)
    item = items[match_idx]

    key = item_key(item)
    tip_short, tip_full = item_primary_commit(item)
    item_shas = {c["commit"] for c in item_commits(item) if c.get("commit")}

    resolved_pr = upstream_pr if upstream_pr is not None else item.get("upstream_pr")
    if not _is_int(resolved_pr) or resolved_pr < 1:
        raise ValueError(
            f"Item {item_key_label(key)!r} has no upstream_pr set; pass --upstream-pr <N>."
        )

    resolved_merged_at = (
        merged_at
        if merged_at is not None
        else datetime.now(timezone.utc).strftime("%Y-%m-%d")
    )
    if not _is_valid_iso_date(resolved_merged_at):
        raise ValueError(
            f"--merged-at must be a valid YYYY-MM-DD date, got {resolved_merged_at!r}."
        )

    merged_entry: dict[str, Any] = {}
    if _is_int(item.get("fork_pr")):
        merged_entry["fork_pr"] = item["fork_pr"]
    if item.get("branch"):
        merged_entry["branch"] = item["branch"]
    if isinstance(item.get("commits"), list) and item["commits"]:
        merged_entry["commits"] = item["commits"]
    else:
        merged_entry["commit"] = tip_short
        merged_entry["full_sha"] = tip_full
    merged_entry.update(
        {
            "title": item["title"],
            "upstream_pr": resolved_pr,
            "merged_at": resolved_merged_at,
            "prod_loc": item["prod_loc"],
            "files": item["files"],
        }
    )
    if item.get("files_note"):
        merged_entry["files_note"] = item["files_note"]
    merged_entry["score"] = item["score"]
    merged_entry["refs"] = item["refs"]
    if note:
        merged_entry["note"] = note

    del items[match_idx]
    updated["merged"].append(merged_entry)

    # Unblock children whose parent/parents pointed to this merged PR/commit.
    unblocked: list[str] = []
    unlock_note = f"parent merged upstream (`#{resolved_pr}`)"
    for child in items:
        changed = False
        if child.get("parent") == key:
            child.pop("parent", None)
            changed = True
        if isinstance(child.get("parents"), list) and key in child["parents"]:
            remaining = [p for p in child["parents"] if p != key]
            if remaining:
                child["parents"] = remaining
            else:
                child.pop("parents", None)
            changed = True
        if changed:
            existing_note = child.get("parent_note")
            if existing_note:
                child["parent_note"] = f"{existing_note}; {unlock_note}"
            else:
                child["parent_note"] = unlock_note
            unblocked.append(item_key_label(item_key(child)))

    # Drop any follow-ups targeting the merged PR or any of its commits.
    orig_follow_ups = updated["follow_ups"]
    kept_follow_ups = [
        fu
        for fu in orig_follow_ups
        if fu.get("fork_pr") != key and fu.get("commit") not in item_shas
    ]
    dropped_follow_ups = len(orig_follow_ups) - len(kept_follow_ups)
    updated["follow_ups"] = kept_follow_ups

    post_errors = validate_manifest(updated)
    if post_errors:
        joined = "\n  - ".join(post_errors)
        raise ValueError(f"Post-merge manifest validation failed:\n  - {joined}")

    summary = {
        "key": item_key_label(key),
        "commit": tip_short,
        "fork_pr": item.get("fork_pr"),
        "title": item["title"],
        "upstream_pr": resolved_pr,
        "merged_at": resolved_merged_at,
        "unblocked_children": unblocked,
        "dropped_follow_ups": dropped_follow_ups,
    }
    return updated, summary


class _LinkRegistry:
    """Deterministic URL deduplicator emitting sorted GFM reference-style link definitions."""

    _GH_PATTERNS: tuple[tuple[re.Pattern[str], Any], ...] = (
        (
            re.compile(r"^https://github\.com/munich-data-engineering/reflect-cpp/pull/(\d+)$"),
            lambda m: f"pr{m.group(1)}",
        ),
        (
            re.compile(r"^https://github\.com/munich-data-engineering/reflect-cpp/issues/(\d+)$"),
            lambda m: f"i{m.group(1)}",
        ),
        (
            re.compile(r"^https://github\.com/clockblocker/reflect-cpp/issues/(\d+)$"),
            lambda m: f"f{m.group(1)}",
        ),
        (
            re.compile(r"^https://github\.com/clockblocker/reflect-cpp/pull/(\d+)$"),
            lambda m: f"fpr{m.group(1)}",
        ),
        (
            re.compile(r"^https://github\.com/clockblocker/refl-cpp-workbench/issues/(\d+)$"),
            lambda m: f"wb{m.group(1)}",
        ),
        (
            re.compile(r"^https://github\.com/clockblocker/refl-cpp-workbench/pull/(\d+)$"),
            lambda m: f"wbpr{m.group(1)}",
        ),
        (
            re.compile(r"^https://github\.com/ZXShady/enchantum/commit/([0-9a-fA-F]+)$"),
            lambda m: "ench",
        ),
        (
            re.compile(r"^https://github\.com/[^/]+/[^/]+/pull/\d+/commits/([0-9a-fA-F]+)$"),
            lambda m: f"c-{m.group(1)[:8].lower()}",
        ),
        (
            re.compile(r"^https://github\.com/clockblocker/reflect-cpp/tree/discuss/ssot$"),
            lambda m: "ssot",
        ),
        (
            re.compile(r"^https://github\.com/[^/]+/([^/]+)/tree/([0-9a-fA-F]{8,40})$"),
            lambda m: f"{_slugify(m.group(1))}-repo",
        ),
        (
            re.compile(r"^https://github\.com/[^/]+/([^/]+)/commit/([0-9a-fA-F]+)$"),
            lambda m: f"{_slugify(m.group(1))}-{m.group(2)[:8].lower()}",
        ),
        (
            re.compile(r"^https://github\.com/[^/]+/([^/]+)/(pull|issues)/(\d+)$"),
            lambda m: f"{_slugify(m.group(1))}-{'pr' if m.group(2) == 'pull' else 'i'}{m.group(3)}",
        ),
    )

    def __init__(self) -> None:
        self._url_to_id: dict[str, str] = {}
        self._id_to_url: dict[str, str] = {}

    def register(self, url: str) -> str:
        existing = self._url_to_id.get(url)
        if existing is not None:
            return existing

        base_id = self._suggest_id(url)
        candidate = base_id
        suffix = 2
        while candidate in self._id_to_url:
            candidate = f"{base_id}-{suffix}"
            suffix += 1
        self._url_to_id[url] = candidate
        self._id_to_url[candidate] = url
        return candidate

    def link(self, label: str, url: str) -> str:
        ref_id = self.register(url)
        return f"[{label}][{ref_id}]"

    def _suggest_id(self, url: str) -> str:
        for pattern, builder in self._GH_PATTERNS:
            m = pattern.match(url)
            if m:
                return str(builder(m))
        parsed = urlparse(url)
        slug = _slugify(f"{parsed.netloc}-{parsed.path}")[:28].strip("-") or "link"
        return f"ref-{slug}"

    def render_definitions(self) -> list[str]:
        def _sort_key(item: tuple[str, str]) -> tuple[int, list[tuple[int, Any]]]:
            ref_id = item[0]
            group = _ref_group(ref_id)
            if ref_id.startswith("c-"):
                return (group, [(1, ref_id)])
            parts: list[tuple[int, Any]] = []
            for token in re.split(r"(\d+)", ref_id):
                if not token:
                    continue
                if token.isdigit():
                    parts.append((0, int(token)))
                else:
                    parts.append((1, token))
            return (group, parts)

        ordered = sorted(self._id_to_url.items(), key=_sort_key)
        return [f"[{ref_id}]: {url}" for ref_id, url in ordered]


def _slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def _ref_group(ref_id: str) -> int:
    if re.match(r"^pr\d+", ref_id):
        return 0
    if re.match(r"^i\d+", ref_id):
        return 1
    if re.match(r"^f\d+", ref_id):
        return 2
    if re.match(r"^fpr\d+", ref_id):
        return 3
    if re.match(r"^wb\d+", ref_id):
        return 4
    if re.match(r"^wbpr\d+", ref_id):
        return 5
    if ref_id.startswith("c-"):
        return 6
    return 7


def _escape_md_link_label(text: str) -> str:
    """Escape characters that could break GFM table cells, link labels, or raw HTML parsing."""
    return (
        text.replace("\\", "\\\\")
        .replace("|", "\\|")
        .replace("[", "\\[")
        .replace("]", "\\]")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def _escape_md_table_cell(text: str) -> str:
    """Escape unescaped pipe characters and newlines so a Markdown cell stays on one table row."""
    return re.sub(r"(?<!\\)\|", r"\\|", text).replace("\r\n", " ").replace("\n", " ").strip()


def _pr_commit_url(pr: dict[str, Any], full_sha: str) -> str:
    return f"https://github.com/{pr['repo']}/pull/{pr['number']}/commits/{full_sha}"


def _collect_url_counts(data: dict[str, Any]) -> dict[str, int]:
    counts: dict[str, int] = {}

    def _bump(url: Any) -> None:
        if isinstance(url, str) and url:
            counts[url] = counts.get(url, 0) + 1

    pr = data["pr"]
    upstream_repo = pr.get("upstream_repo") or DEFAULT_UPSTREAM_REPO
    rubric = data["rubric"]
    _bump(rubric["corpus_issue_url"])
    for c in rubric["corpus"]:
        _bump(c["url"])
    for item in data["items"]:
        _, tip_full = item_primary_commit(item)
        commit_url = _pr_commit_url(pr, tip_full) if tip_full else ""
        _bump(commit_url)
        fork_pr = item.get("fork_pr")
        if _is_int(fork_pr):
            _bump(_fork_pr_url(pr, fork_pr))
        if item.get("upstream_pr") is not None:
            pr_url = f"https://github.com/{upstream_repo}/pull/{item['upstream_pr']}"
            _bump(pr_url)
            _bump(pr_url)
        else:
            _bump(_fork_pr_url(pr, fork_pr) if _is_int(fork_pr) else commit_url)
        for ref in item.get("refs", []):
            _bump(ref.get("url"))
    for fu in data.get("follow_ups", []):
        pr_ref = fu.get("pr_ref")
        if isinstance(pr_ref, dict):
            _bump(pr_ref.get("url"))
    for p in data.get("parked", []):
        issue = p.get("issue")
        if isinstance(issue, dict):
            _bump(issue.get("url"))
    return counts


def _format_status(item: dict[str, Any], upstream_repo: str, registry: _LinkRegistry) -> str:
    parts = [item["status"]]
    upstream_pr = item.get("upstream_pr")
    if upstream_pr is not None:
        pr_url = f"https://github.com/{upstream_repo}/pull/{upstream_pr}"
        parts.append(registry.link(f"#{upstream_pr}", pr_url))
    return " ".join(parts)


def _format_prod_loc(item: dict[str, Any]) -> str:
    files = item["files"]
    files_note = item.get("files_note")
    if files_note:
        if files_note.startswith((",", ";")):
            file_part = f"({files}f{files_note})"
        else:
            file_part = f"({files}f {files_note})"
    else:
        file_part = f"({files}f)"
    return f"`{item['prod_loc']}` {file_part}"


def _format_score(score: dict[str, Any]) -> str:
    return f"**{_numeric_score(score)}**"


def _format_parked_score(raw_score: int | str) -> str:
    if _is_int(raw_score):
        return f"**{raw_score}**"
    m = re.match(r"^\s*(\d+)", str(raw_score))
    if m:
        return f"**{int(m.group(1))}**"
    return f"**{raw_score}**"


def _format_parent(
    item: dict[str, Any],
    *,
    rank_by_key: dict[ItemKey, int],
    by_key: dict[ItemKey, dict[str, Any]],
    pr: dict[str, Any],
    upstream_repo: str,
    registry: _LinkRegistry,
) -> str:
    parent_keys = item_parents(item)
    parent_note = item.get("parent_note")
    if not parent_keys:
        base = "—"
    else:
        rendered_parents: list[str] = []
        for pk in parent_keys:
            parent_rank = rank_by_key[pk]
            parent_item = by_key[pk]
            if parent_item.get("upstream_pr") is not None:
                pr_num = parent_item["upstream_pr"]
                target_url = f"https://github.com/{upstream_repo}/pull/{pr_num}"
                rendered_parents.append(registry.link(f"#{pr_num}", target_url))
            elif _is_int(parent_item.get("fork_pr")):
                fp_num = parent_item["fork_pr"]
                target_url = _fork_pr_url(pr, fp_num)
                rendered_parents.append(registry.link(f"#{fp_num}", target_url))
            else:
                _, parent_full = item_primary_commit(parent_item)
                target_url = _pr_commit_url(pr, parent_full)
                rendered_parents.append(registry.link(f"Rank {parent_rank}", target_url))
        base = ", ".join(rendered_parents)
    if parent_note:
        return f"{base} *({parent_note})*"
    return base


def _format_refs(refs: list[dict[str, Any]], registry: _LinkRegistry) -> str:
    if not refs:
        return "—"
    pieces: list[str] = []
    for idx, ref in enumerate(refs):
        prefix = ref.get("prefix", "")
        suffix = ref.get("suffix", "")
        if ref.get("url"):
            body = registry.link(ref["label"], ref["url"])
        elif ref.get("raw") is not None:
            body = ref["raw"]
        else:
            body = ref["label"]
        pieces.append(f"{prefix}{body}{suffix}")
        if idx < len(refs) - 1:
            pieces.append(ref.get("sep", ", "))
    return "".join(pieces)


def _deduplicate_inline_links_into_registry(markdown: str, registry: _LinkRegistry) -> str:
    """Factor repeated or already-registered inline `[label](https://...)` links through `registry`."""
    lines = markdown.splitlines()
    url_counts: dict[str, int] = {}
    in_fence = False
    for line in lines:
        if _FENCE_RE.match(line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        for match in _INLINE_LINK_RE.finditer(line):
            url = match.group(2)
            url_counts[url] = url_counts.get(url, 0) + 1

    existing_urls = set(registry._url_to_id.keys())
    factor_urls = {url for url, cnt in url_counts.items() if cnt >= 2 or url in existing_urls}
    if not factor_urls:
        return markdown

    out_lines: list[str] = []
    in_fence = False
    for line in lines:
        if _FENCE_RE.match(line):
            in_fence = not in_fence
            out_lines.append(line)
            continue
        if in_fence:
            out_lines.append(line)
            continue

        def _repl(match: re.Match[str]) -> str:
            label_bracketed, url = match.group(1), match.group(2)
            if url in factor_urls:
                ref_id = registry.register(url)
                return f"{label_bracketed}[{ref_id}]"
            return match.group(0)

        out_lines.append(_INLINE_LINK_RE.sub(_repl, line))
    return "\n".join(out_lines)


def render_agent_comments(
    data: dict[str, Any],
    *,
    source_label: str = "queue/upstream-queue.json",
    queue_dir: Path | str | None = None,
    max_chars: int = GITHUB_COMMENT_MAX_CHARS,
) -> list[tuple[str, str]]:
    """Deterministically render `<!-- for-agents -->` comment(s), auto-paginating only if >= max_chars.

    Returns a list of `(marker, rendered_markdown)` tuples where every comment is strictly
    shorter than `max_chars`. Small queues return a single `(base_marker, body)` entry.
    """
    errors = validate_manifest(data)
    if errors:
        joined = "\n  - ".join(errors)
        raise ValueError(f"Cannot render invalid queue manifest:\n  - {joined}")

    pr = data["pr"]
    base_marker = pr["comment_marker"]
    upstream_repo = pr.get("upstream_repo") or DEFAULT_UPSTREAM_REPO
    rubric = data["rubric"]
    items = data["items"]
    follow_ups = data["follow_ups"]
    parked = data["parked"]
    verification = data["verification"]

    ranked_items = assign_ranks(items)
    rank_by_key: dict[ItemKey, int] = {item_key(item): rank for rank, item in ranked_items}
    by_key: dict[ItemKey, dict[str, Any]] = {item_key(item): item for _, item in ranked_items}
    commit_to_key: dict[str, ItemKey] = {}
    for _, item in ranked_items:
        k = item_key(item)
        for cref in item_commits(item):
            if cref.get("commit"):
                commit_to_key[cref["commit"]] = k
    is_pr_keyed = any(_is_int(item.get("fork_pr")) for _, item in ranked_items)
    url_counts = _collect_url_counts(data)

    bench_raw: str | None = None
    if queue_dir is not None:
        bench_path = Path(queue_dir) / "agent-benchmarks.md"
        if bench_path.is_file():
            raw = bench_path.read_text(encoding="utf-8").strip()
            if raw:
                bench_raw = raw

    def _render_chunk(
        blocks: list[tuple[str, Any]],
        *,
        marker: str,
        heading: str,
        is_first_part: bool,
        part_note: str | None = None,
    ) -> str:
        registry = _LinkRegistry()

        def _rubric_link(label: str, url: str) -> str:
            if url_counts.get(url, 0) > 1:
                return registry.link(label, url)
            return f"[{label}]({url})"

        intro = (
            (
                "> Machine/agent reference context separated from the human-facing PR description above. "
                "Contains only non-derivable context not already in `git show <sha>`: mergeability rubric, "
                "full queue index, open follow-ups, parked scores, and CI/benchmark verification receipts."
            )
            if is_first_part
            else (part_note or "> Continuation of **For Agents**.")
        )

        lines: list[str] = [
            "> *AI-authored below this line.*",
            "",
            marker,
            f"<!-- generated-from: {source_label} -->",
            heading,
            "",
            intro,
        ]

        for kind, payload in blocks:
            if kind == "rubric":
                corpus_issue_url = rubric["corpus_issue_url"]
                corpus_issue_label = rubric.get("corpus_issue_label")
                if not corpus_issue_label:
                    tail = corpus_issue_url.rstrip("/").rsplit("/", 1)[-1]
                    corpus_issue_label = f"#{tail}" if tail.isdigit() else tail
                corpus_issue_md = _rubric_link(f"`{corpus_issue_label}`", corpus_issue_url)
                corpus_links = ", ".join(
                    _rubric_link(f"`{entry['name']}`", entry["url"]) for entry in rubric["corpus"]
                )
                lines.extend(
                    [
                        "",
                        "---",
                        "",
                        f"### 1. Mergeability Scoring Rubric (0–100, Cutline `>= {rubric['cutline']}`)",
                        "",
                        (
                            "Every candidate (and every commit in `discuss/ssot`) was evaluated by an "
                            "**isolated fresh Maintainer-Judge** calibrated against upstream review history "
                            "(`docs/maintainer-review-guide.md`) and verified against pinned real-world OSS "
                            f"consumers from the {corpus_issue_md} corpus ({corpus_links}):"
                        ),
                        "",
                        "| Axis | Points | Criteria |",
                        "| :--- | :---: | :--- |",
                    ]
                )
                for axis in rubric["axes"]:
                    lines.append(
                        f"| **{axis['code']} — {axis['label']}** | 0–{axis['max_points']} | {axis['criteria']} |"
                    )

            elif kind == "index":
                chunk_items: list[tuple[int, dict[str, Any]]] = payload["items"]
                is_split: bool = payload["split"]
                if is_split and chunk_items:
                    start_r, end_r = chunk_items[0][0], chunk_items[-1][0]
                    span = f"Rank {start_r}" if start_r == end_r else f"Ranks {start_r}–{end_r}"
                    idx_heading = f"### 2. Full Queue Index ({span})"
                else:
                    idx_heading = "### 2. Full Queue Index (Bottom → Top)"

                if is_pr_keyed:
                    lines.extend(
                        [
                            "",
                            "---",
                            "",
                            idx_heading,
                            "",
                            "| Rank | Fork PR | Commit(s) | Title | Status | Prod LOC | Score | Parent | Refs |",
                            "| :---: | :---: | :--- | :--- | :--- | :---: | :---: | :---: | :--- |",
                        ]
                    )
                else:
                    lines.extend(
                        [
                            "",
                            "---",
                            "",
                            idx_heading,
                            "",
                            "| Rank | Commit | PR | Status | Prod LOC | Score | Parent | Refs |",
                            "| :---: | :--- | :--- | :--- | :---: | :---: | :---: | :--- |",
                        ]
                    )

                for rank, item in chunk_items:
                    commits = item_commits(item)
                    tip_short, tip_full = item_primary_commit(item)
                    commit_url = _pr_commit_url(pr, tip_full)
                    commit_cell = registry.link(f"`{tip_short}`", commit_url)
                    if len(commits) > 1:
                        commit_cell = f"{commit_cell} *(+{len(commits) - 1})*"
                    title_label = _escape_md_link_label(item["title"])
                    fork_pr_num = item.get("fork_pr")
                    if item.get("upstream_pr") is not None:
                        pr_url = f"https://github.com/{upstream_repo}/pull/{item['upstream_pr']}"
                        pr_cell = registry.link(title_label, pr_url)
                    elif _is_int(fork_pr_num):
                        pr_cell = registry.link(title_label, _fork_pr_url(pr, fork_pr_num))
                    else:
                        pr_cell = registry.link(title_label, commit_url)
                    parent_cell = _format_parent(
                        item,
                        rank_by_key=rank_by_key,
                        by_key=by_key,
                        pr=pr,
                        upstream_repo=upstream_repo,
                        registry=registry,
                    )
                    if is_pr_keyed:
                        fork_pr_cell = (
                            registry.link(f"#{fork_pr_num}", _fork_pr_url(pr, fork_pr_num))
                            if _is_int(fork_pr_num)
                            else "—"
                        )
                        row = [
                            f"**{rank}**",
                            fork_pr_cell,
                            commit_cell,
                            pr_cell,
                            _format_status(item, upstream_repo, registry),
                            _format_prod_loc(item),
                            _format_score(item["score"]),
                            parent_cell,
                            _format_refs(item["refs"], registry),
                        ]
                    else:
                        row = [
                            f"**{rank}**",
                            commit_cell,
                            pr_cell,
                            _format_status(item, upstream_repo, registry),
                            _format_prod_loc(item),
                            _format_score(item["score"]),
                            parent_cell,
                            _format_refs(item["refs"], registry),
                        ]
                    lines.append("| " + " | ".join(row) + " |")

            elif kind == "follow_ups":
                lines.extend(["", "---", "", "### 3. Open Follow-Ups", ""])
                if follow_ups:
                    def _fu_key(fu: dict[str, Any]) -> ItemKey:
                        if _is_int(fu.get("fork_pr")) and fu["fork_pr"] in rank_by_key:
                            return fu["fork_pr"]
                        c = fu.get("commit", "")
                        return commit_to_key.get(c, c)

                    ordered_follow_ups = sorted(follow_ups, key=lambda fu: rank_by_key[_fu_key(fu)])
                    for fu in ordered_follow_ups:
                        fk = _fu_key(fu)
                        fu_rank = rank_by_key[fk]
                        if isinstance(fk, int):
                            detail = registry.link(f"#{fk}", _fork_pr_url(pr, fk))
                        else:
                            detail = f"`{fk}`"
                        pr_ref = fu.get("pr_ref")
                        if isinstance(pr_ref, dict):
                            prefix = pr_ref.get("prefix", "")
                            detail += f" — {prefix}{registry.link(pr_ref['label'], pr_ref['url'])}"
                        elif isinstance(pr_ref, str) and pr_ref:
                            detail += f" — {pr_ref}"
                        lines.append(f"- **Rank {fu_rank}** ({detail}): {fu['note']}")
                else:
                    lines.append("- None.")

            elif kind == "parked":
                lines.extend(
                    [
                        "",
                        "---",
                        "",
                        f"### 4. Parked `discuss/ssot` Scores (Below `< {rubric['cutline']}` Cutline)",
                        "",
                        "| Item | Score | Why Parked on `discuss/ssot` |",
                        "| :--- | :---: | :--- |",
                    ]
                )
                for entry in parked:
                    item_cell = entry["item"]
                    issue = entry.get("issue")
                    if isinstance(issue, dict):
                        item_cell = f"{item_cell} ({registry.link(issue['label'], issue['url'])})"
                    lines.append(
                        f"| {item_cell} | {_format_parked_score(entry['score'])} | {entry['why']} |"
                    )

            elif kind == "verification":
                wb_name = DEFAULT_WORKBENCH_REPO.split("/", 1)[1]
                lines.extend(
                    [
                        "",
                        "---",
                        "",
                        "### 5. CI & Sanitizer Checks",
                        "",
                        (
                            "Benchmark summary visual lives in the PR description above; detailed per-platform tables "
                            "are collapsed below and tracked in "
                            f"[`{wb_name}#34`](https://github.com/{DEFAULT_WORKBENCH_REPO}/issues/34) "
                            f"([`#44`](https://github.com/{DEFAULT_WORKBENCH_REPO}/issues/44)–"
                            f"[`#50`](https://github.com/{DEFAULT_WORKBENCH_REPO}/issues/50))."
                        ),
                    ]
                )
                for receipt in verification:
                    if receipt.get("note"):
                        header = f"**`{receipt['target']}` @ `{receipt['sha']}`** — {receipt['note']}"
                    else:
                        header = f"**`{receipt['target']}` @ `{receipt['sha']}`**"
                    lines.extend(
                        [
                            "",
                            header,
                            "",
                            "| Check | Scope | Result |",
                            "| :--- | :--- | :--- |",
                        ]
                    )
                    for chk in receipt["checks"]:
                        check_cell = f"**{_escape_md_table_cell(chk['label'])}**"
                        scope_cell = (
                            _escape_md_table_cell(chk["context"]) if chk.get("context") else "—"
                        )
                        result_cell = _escape_md_table_cell(chk["details"])
                        lines.append(f"| {check_cell} | {scope_cell} | {result_cell} |")

            elif kind == "benchmarks" and bench_raw is not None:
                bench_md = _deduplicate_inline_links_into_registry(bench_raw, registry)
                lines.extend(
                    [
                        "",
                        "---",
                        "",
                        "### 6. Detailed Benchmark Tables",
                        "",
                        "<details>",
                        "<summary><strong>Per-platform benchmark tables (macOS arm64, Linux x86_64, Compile Stress &amp; Runtime)</strong></summary>",
                        "",
                        bench_md,
                        "",
                        "</details>",
                    ]
                )

        defs = registry.render_definitions()
        if defs:
            lines.append("")
            lines.extend(defs)
        return "\n".join(lines) + "\n"

    all_blocks: list[tuple[str, Any]] = [
        ("rubric", None),
        ("index", {"items": ranked_items, "split": False}),
        ("follow_ups", None),
        ("parked", None),
        ("verification", None),
    ]
    if bench_raw is not None:
        all_blocks.append(("benchmarks", None))

    base_heading = "## For Agents — Queue Scoring, Commit Metadata & Verification"
    single = _render_chunk(
        all_blocks,
        marker=base_marker,
        heading=base_heading,
        is_first_part=True,
    )
    if len(single) < max_chars:
        return [(base_marker, single)]

    probe_marker = _part_comment_marker(base_marker, 99)
    probe_heading = f"{base_heading} (Part 99/99)"

    def _split_index(
        chunk_items: list[tuple[int, dict[str, Any]]], *, split_flag: bool
    ) -> list[tuple[str, Any]]:
        block = ("index", {"items": chunk_items, "split": split_flag})
        probe = _render_chunk(
            [block],
            marker=probe_marker,
            heading=probe_heading,
            is_first_part=True,
        )
        if len(probe) < max_chars:
            return [block]
        if len(chunk_items) <= 1:
            raise ValueError(
                f"Single Queue Index row ({len(probe)} chars) meets or exceeds limit ({max_chars} chars)."
            )
        mid = len(chunk_items) // 2
        return _split_index(chunk_items[:mid], split_flag=True) + _split_index(
            chunk_items[mid:], split_flag=True
        )

    atomic_blocks: list[tuple[str, Any]] = []
    for kind, payload in all_blocks:
        if kind == "index":
            atomic_blocks.extend(_split_index(payload["items"], split_flag=False))
        else:
            probe = _render_chunk(
                [(kind, payload)],
                marker=probe_marker,
                heading=probe_heading,
                is_first_part=(kind == "rubric"),
                part_note="> Continuation of **For Agents** (Part 99/99).",
            )
            if len(probe) >= max_chars:
                raise ValueError(
                    f"Single For Agents section {kind!r} ({len(probe)} chars) "
                    f"meets or exceeds GitHub limit ({max_chars} chars)."
                )
            atomic_blocks.append((kind, payload))

    grouped: list[list[tuple[str, Any]]] = []
    for block in atomic_blocks:
        if grouped:
            candidate = grouped[-1] + [block]
            is_first = len(grouped) == 1
            probe = _render_chunk(
                candidate,
                marker=probe_marker,
                heading=probe_heading,
                is_first_part=is_first,
                part_note="> Continuation of **For Agents** (Part 99/99).",
            )
            if len(probe) < max_chars:
                grouped[-1] = candidate
                continue
        grouped.append([block])

    total_parts = len(grouped)
    parts: list[tuple[str, str]] = []
    for part_idx, blocks in enumerate(grouped, start=1):
        marker = _part_comment_marker(base_marker, part_idx)
        heading = (
            base_heading if total_parts == 1 else f"{base_heading} (Part {part_idx}/{total_parts})"
        )
        rendered = _render_chunk(
            blocks,
            marker=marker,
            heading=heading,
            is_first_part=(part_idx == 1),
            part_note=f"> Continuation of **For Agents** (Part {part_idx}/{total_parts}).",
        )
        if len(rendered) >= max_chars:
            raise ValueError(
                f"Rendered agents part {part_idx}/{total_parts} ({len(rendered)} chars) "
                f"meets or exceeds GitHub limit ({max_chars} chars)."
            )
        parts.append((marker, rendered))
    return parts


def render_agent_comment(
    data: dict[str, Any],
    *,
    source_label: str = "queue/upstream-queue.json",
    queue_dir: Path | str | None = None,
) -> str:
    """Deterministically render the single `<!-- for-agents -->` comment (raises if multiple parts needed)."""
    parts = render_agent_comments(
        data, source_label=source_label, queue_dir=queue_dir
    )
    if len(parts) > 1:
        total_len = sum(len(body) for _, body in parts)
        raise ValueError(
            f"Rendered For Agents comment requires {len(parts)} comments ({total_len} chars total, "
            f"exceeding GitHub limit {GITHUB_COMMENT_MAX_CHARS} chars); "
            "use render_agent_comments() instead."
        )
    return parts[0][1]


def render_merged_comment(
    data: dict[str, Any], *, source_label: str = "queue/upstream-queue.json"
) -> str:
    """Deterministically render the 'Merged Upstream (Ex-Queue PRs)' GitHub PR comment."""
    errors = validate_manifest(data)
    if errors:
        joined = "\n  - ".join(errors)
        raise ValueError(f"Cannot render invalid queue manifest:\n  - {joined}")

    pr = data["pr"]
    upstream_repo = pr.get("upstream_repo") or DEFAULT_UPSTREAM_REPO
    marker = pr.get("merged_comment_marker") or DEFAULT_MERGED_COMMENT_MARKER
    merged: list[dict[str, Any]] = data.get("merged", [])
    registry = _LinkRegistry()

    count = len(merged)
    noun = "PR" if count == 1 else "PRs"
    lines: list[str] = [
        "> *AI-authored below this line.*",
        "",
        marker,
        f"<!-- generated-from: {source_label} -->",
        "## Merged Upstream (Ex-Queue PRs)",
        "",
        f"> **{count}** ex-queue {noun} merged upstream into `{upstream_repo}`.",
    ]

    if merged:
        lines.extend(
            [
                "",
                "| PR | Upstream PR | Merged | Commit | Prod LOC | Score | Refs |",
                "| :--- | :---: | :---: | :--- | :---: | :---: | :--- |",
            ]
        )
        for entry in merged:
            pr_num = entry["upstream_pr"]
            pr_url = f"https://github.com/{upstream_repo}/pull/{pr_num}"
            title_label = _escape_md_link_label(entry["title"])
            pr_title_cell = registry.link(title_label, pr_url)
            upstream_pr_cell = registry.link(f"#{pr_num}", pr_url)
            merged_at_cell = entry.get("merged_at") or "—"
            entry_commits = item_commits(entry)
            tip_short, _ = item_primary_commit(entry)
            commit_cell = f"`{tip_short}`"
            if len(entry_commits) > 1:
                commit_cell = f"{commit_cell} *(+{len(entry_commits) - 1})*"
            refs_cell = _format_refs(entry.get("refs", []), registry)
            note = entry.get("note")
            if note:
                refs_cell = note if refs_cell == "—" else f"{refs_cell}; {note}"
            row = [
                pr_title_cell,
                upstream_pr_cell,
                merged_at_cell,
                commit_cell,
                _format_prod_loc(entry),
                _format_score(entry["score"]),
                refs_cell,
            ]
            lines.append("| " + " | ".join(row) + " |")

    defs = registry.render_definitions()
    if defs:
        lines.append("")
        lines.extend(defs)

    rendered = "\n".join(lines) + "\n"
    if len(rendered) >= GITHUB_COMMENT_MAX_CHARS:
        raise ValueError(
            f"Rendered merged comment length ({len(rendered)} chars) meets or exceeds "
            f"GitHub limit ({GITHUB_COMMENT_MAX_CHARS} chars)."
        )
    return rendered


_TIER_META: dict[int, str] = {
    1: "Bug Fixes, Warning Cleanups &amp; Thin-Header Wins",
    2: "Correctness Fixes, Algorithmic Wins, Licensing Docs &amp; CLI/JSON Helpers",
    3: "Algorithmic Optimizations, Reflection APIs, Schema Processors &amp; CMake Packaging",
}


def _escape_heading_html(text: str) -> str:
    """Escape raw `<` / `>` outside backticks so GFM headings don't strip C++ template/header names."""
    parts = re.split(r"(`[^`]*`)", text)
    for i in range(0, len(parts), 2):
        parts[i] = parts[i].replace("<", "&lt;").replace(">", "&gt;")
    return "".join(parts)


def _format_pr_body_heading(
    rank: int,
    item: dict[str, Any],
    *,
    upstream_repo: str,
    fork_repo: str | None = None,
) -> str:
    title = _escape_heading_html(item["title"])

    # Link any inline `(#NNN)` in title to the matching upstream issue URL from `refs`.
    issue_prefix = f"https://github.com/{upstream_repo}/issues/"
    for ref in item.get("refs", []):
        url = ref.get("url")
        if isinstance(url, str) and url.startswith(issue_prefix):
            tail = url[len(issue_prefix) :]
            if tail.isdigit():
                token = f"(#{tail})"
                if token in title:
                    title = title.replace(token, f"([#{tail}]({url}))", 1)

    suffix_parts: list[str] = []
    fork_pr = item.get("fork_pr")
    if _is_int(fork_pr) and fork_repo:
        fpr_url = f"https://github.com/{fork_repo}/pull/{fork_pr}"
        suffix_parts.append(f"([#{fork_pr}]({fpr_url}))")
    upstream_pr = item.get("upstream_pr")
    if upstream_pr is not None:
        pr_url = f"https://github.com/{upstream_repo}/pull/{upstream_pr}"
        label = f"upstream #{upstream_pr}" if suffix_parts else f"#{upstream_pr}"
        suffix_parts.append(f"([{label}]({pr_url}))")

    if suffix_parts:
        return f"### {rank}. {title} {' '.join(suffix_parts)}"
    return f"### {rank}. {title}"


def _deduplicate_markdown_links(markdown: str) -> str:
    """Factor repeated inline `[label](https://...)` URLs outside code fences into sorted GFM ref defs."""
    lines = markdown.splitlines()
    url_counts: dict[str, int] = {}
    in_fence = False
    for line in lines:
        if _FENCE_RE.match(line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        for match in _INLINE_LINK_RE.finditer(line):
            url = match.group(2)
            url_counts[url] = url_counts.get(url, 0) + 1

    repeated_urls = {url for url, cnt in url_counts.items() if cnt >= 2}
    if not repeated_urls:
        return markdown

    registry = _LinkRegistry()
    out_lines: list[str] = []
    in_fence = False
    for line in lines:
        if _FENCE_RE.match(line):
            in_fence = not in_fence
            out_lines.append(line)
            continue
        if in_fence:
            out_lines.append(line)
            continue

        def _repl(match: re.Match[str]) -> str:
            label_bracketed, url = match.group(1), match.group(2)
            if url in repeated_urls:
                ref_id = registry.register(url)
                return f"{label_bracketed}[{ref_id}]"
            return match.group(0)

        out_lines.append(_INLINE_LINK_RE.sub(_repl, line))

    defs = registry.render_definitions()
    if defs:
        out_lines.append("")
        out_lines.extend(defs)
    return "\n".join(out_lines) + "\n"


def _format_jump_links(urls: dict[str, str]) -> str:
    def _item(label: str, key: str) -> str:
        url = urls.get(key)
        if url:
            return f"[{label}]({url})"
        return label

    parts = [
        _item("Full Queue Index", "agents"),
        _item("PR Descriptions", "descriptions"),
        _item("Merged Upstream", "merged"),
        f"[Parked Work ({DEFAULT_PARKED_PR_LABEL})]({DEFAULT_PARKED_PR_URL})",
    ]
    return "> **Jump to:** " + " · ".join(parts)


def render_pr_body(
    data: dict[str, Any],
    queue_dir: Path | str,
    *,
    source_label: str = "queue/upstream-queue.json",
    comment_urls: dict[str, str] | None = None,
) -> str:
    """Deterministically render the lean human-facing PR body (`pr-header.md` + `## Parked Work`)."""
    qdir = Path(queue_dir)
    errors = validate_manifest(data, queue_dir=qdir)
    if errors:
        joined = "\n  - ".join(errors)
        raise ValueError(f"Cannot render PR body for invalid manifest/queue_dir:\n  - {joined}")

    merged_urls: dict[str, str] = {}
    for k, v in (data["pr"].get("comment_urls") or {}).items():
        if isinstance(v, str) and v:
            merged_urls[k] = v
    if comment_urls:
        for k, v in comment_urls.items():
            if isinstance(v, str) and v:
                merged_urls[k] = v

    jump_line = _format_jump_links(merged_urls)
    header_text = (qdir / "pr-header.md").read_text(encoding="utf-8").strip()
    if "> <!-- jump-links -->" in header_text:
        header_text = header_text.replace("> <!-- jump-links -->", jump_line, 1)
    elif "<!-- jump-links -->" in header_text:
        header_text = header_text.replace("<!-- jump-links -->", jump_line, 1)
    else:
        header_text = f"{header_text}\n\n{jump_line}"

    parked_count = len(data["parked"])
    parked_noun = "proposal" if parked_count == 1 else "proposals"

    sections: list[str] = [
        "> *AI-authored below this line.*",
        "",
        f"<!-- generated-from: {source_label} -->",
        header_text,
        "",
        "---",
        "",
        "## Parked Work",
        "",
        (
            f"{parked_count} design-heavy {parked_noun} needing upstream maintainer sign-off "
            f"remain restacked on [`discuss/ssot`]({DEFAULT_SSOT_BRANCH_URL}) — see "
            f"[`{DEFAULT_PARKED_PR_LABEL}`]({DEFAULT_PARKED_PR_URL}) "
            "(*Discussion Queue Overview (`discuss/ssot`)*) and the **For Agents** comment below."
        ),
    ]

    raw_body = "\n".join(sections) + "\n"
    rendered = _deduplicate_markdown_links(raw_body)
    if len(rendered) >= GITHUB_COMMENT_MAX_CHARS:
        raise ValueError(
            f"Rendered PR body length ({len(rendered)} chars) meets or exceeds "
            f"GitHub limit ({GITHUB_COMMENT_MAX_CHARS} chars)."
        )
    return rendered


def _part_comment_marker(base_marker: str, part_index: int) -> str:
    """Derive a deterministic HTML marker for part_index >= 2 from base_marker."""
    if part_index <= 1:
        return base_marker
    m = re.fullmatch(r"<!--\s*(.*?)\s*-->", base_marker.strip())
    if m:
        return f"<!-- {m.group(1)}-part-{part_index} -->"
    return f"{base_marker}-part-{part_index}"


def _demote_embedded_headings(markdown: str) -> str:
    """Demote `## Heading` -> `#### Heading` outside code fences when embedding inside `### Rank`."""
    out: list[str] = []
    in_fence = False
    for line in markdown.splitlines():
        if _FENCE_RE.match(line):
            in_fence = not in_fence
            out.append(line)
            continue
        if not in_fence and line.startswith("## "):
            out.append("#### " + line[3:])
        else:
            out.append(line)
    return "\n".join(out)


def _render_description_chunk(
    tier_blocks: list[tuple[int, list[tuple[int, dict[str, Any]]]]],
    *,
    marker: str,
    heading: str,
    upstream_repo: str,
    fork_repo: str | None = None,
    desc_dir: Path,
    source_label: str,
) -> str:
    sections: list[str] = [
        "> *AI-authored below this line.*",
        "",
        marker,
        f"<!-- generated-from: {source_label} -->",
        heading,
    ]
    for tier_num, bucket in tier_blocks:
        if not bucket:
            continue
        start_rank = bucket[0][0]
        end_rank = bucket[-1][0]
        rank_span = (
            f"Rank {start_rank}" if start_rank == end_rank else f"Ranks {start_rank}–{end_rank}"
        )
        summary = f"Tier {tier_num} ({rank_span}) — {_TIER_META[tier_num]}"
        sections.append("")
        sections.append("<details>")
        sections.append(f"<summary><strong>{summary}</strong></summary>")
        for rank, item in bucket:
            desc_body = _demote_embedded_headings(
                (desc_dir / item_description_filename(item)).read_text(encoding="utf-8").strip()
            )
            item_heading = _format_pr_body_heading(
                rank, item, upstream_repo=upstream_repo, fork_repo=fork_repo
            )
            sections.append("")
            sections.append(item_heading)
            sections.append("")
            sections.append(desc_body)
        sections.append("")
        sections.append("</details>")

    raw_md = "\n".join(sections) + "\n"
    return _deduplicate_markdown_links(raw_md)


def render_descriptions_comments(
    data: dict[str, Any],
    queue_dir: Path | str,
    *,
    source_label: str = "queue/upstream-queue.json",
    max_chars: int = GITHUB_COMMENT_MAX_CHARS,
) -> list[tuple[str, str]]:
    """Deterministically render `<!-- pr-descriptions -->` comment(s), auto-paginating only if >= max_chars.

    Returns a list of `(marker, rendered_markdown)` tuples where every comment is strictly
    shorter than `max_chars`. Small queues return a single `(base_marker, body)` entry.
    """
    qdir = Path(queue_dir)
    errors = validate_manifest(data, queue_dir=qdir)
    if errors:
        joined = "\n  - ".join(errors)
        raise ValueError(
            f"Cannot render PR descriptions comment for invalid manifest/queue_dir:\n  - {joined}"
        )

    pr = data["pr"]
    fork_repo = pr["repo"]
    upstream_repo = pr.get("upstream_repo") or DEFAULT_UPSTREAM_REPO
    base_marker = pr.get("descriptions_comment_marker") or DEFAULT_DESCRIPTIONS_COMMENT_MARKER
    ranked_items = assign_ranks(data["items"])

    # Partition ranked items monotonically into 3 score tiers so rank ranges are always contiguous.
    tiers: dict[int, list[tuple[int, dict[str, Any]]]] = {1: [], 2: [], 3: []}
    current_tier = 1
    for rank, item in ranked_items:
        sc = _numeric_score(item["score"])
        base_tier = 1 if sc >= 89 else (2 if sc >= 83 else 3)
        if base_tier > current_tier:
            current_tier = base_tier
        tiers[current_tier].append((rank, item))

    nonempty_tiers: list[tuple[int, list[tuple[int, dict[str, Any]]]]] = [
        (t, tiers[t]) for t in (1, 2, 3) if tiers[t]
    ]
    desc_dir = qdir / "descriptions"

    single = _render_description_chunk(
        nonempty_tiers,
        marker=base_marker,
        heading="## PR Descriptions",
        upstream_repo=upstream_repo,
        fork_repo=fork_repo,
        desc_dir=desc_dir,
        source_label=source_label,
    )
    if len(single) < max_chars:
        return [(base_marker, single)]

    # Split oversized tiers first so every individual block fits comfortably in one comment.
    def _split_block(
        tier_num: int, bucket: list[tuple[int, dict[str, Any]]]
    ) -> list[tuple[int, list[tuple[int, dict[str, Any]]]]]:
        probe_marker = _part_comment_marker(base_marker, 99)
        probe = _render_description_chunk(
            [(tier_num, bucket)],
            marker=probe_marker,
            heading="## PR Descriptions (Part 99/99)",
            upstream_repo=upstream_repo,
            fork_repo=fork_repo,
            desc_dir=desc_dir,
            source_label=source_label,
        )
        if len(probe) < max_chars:
            return [(tier_num, bucket)]
        if len(bucket) == 1:
            raise ValueError(
                f"Single PR description for {item_key_label(item_key(bucket[0][1]))} ({len(probe)} chars) "
                f"meets or exceeds limit ({max_chars} chars)."
            )
        mid = len(bucket) // 2
        return _split_block(tier_num, bucket[:mid]) + _split_block(tier_num, bucket[mid:])

    atomic_blocks: list[tuple[int, list[tuple[int, dict[str, Any]]]]] = []
    for tier_num, bucket in nonempty_tiers:
        atomic_blocks.extend(_split_block(tier_num, bucket))

    # Greedily pack atomic tier blocks into consecutive comment parts under max_chars.
    grouped: list[list[tuple[int, list[tuple[int, dict[str, Any]]]]]] = []
    probe_marker = _part_comment_marker(base_marker, 99)
    for block in atomic_blocks:
        if grouped:
            candidate = grouped[-1] + [block]
            probe = _render_description_chunk(
                candidate,
                marker=probe_marker,
                heading="## PR Descriptions (Part 99/99)",
                upstream_repo=upstream_repo,
                fork_repo=fork_repo,
                desc_dir=desc_dir,
                source_label=source_label,
            )
            if len(probe) < max_chars:
                grouped[-1] = candidate
                continue
        grouped.append([block])

    total_parts = len(grouped)
    parts: list[tuple[str, str]] = []
    for part_idx, blocks in enumerate(grouped, start=1):
        marker = _part_comment_marker(base_marker, part_idx)
        heading = (
            "## PR Descriptions"
            if total_parts == 1
            else f"## PR Descriptions (Part {part_idx}/{total_parts})"
        )
        rendered = _render_description_chunk(
            blocks,
            marker=marker,
            heading=heading,
            upstream_repo=upstream_repo,
            fork_repo=fork_repo,
            desc_dir=desc_dir,
            source_label=source_label,
        )
        if len(rendered) >= max_chars:
            raise ValueError(
                f"Rendered descriptions part {part_idx}/{total_parts} ({len(rendered)} chars) "
                f"meets or exceeds GitHub limit ({max_chars} chars)."
            )
        parts.append((marker, rendered))
    return parts


def render_descriptions_comment(
    data: dict[str, Any],
    queue_dir: Path | str,
    *,
    source_label: str = "queue/upstream-queue.json",
) -> str:
    """Render the single `<!-- pr-descriptions -->` comment (raises if queue requires multiple parts)."""
    parts = render_descriptions_comments(data, queue_dir, source_label=source_label)
    if len(parts) > 1:
        total_len = sum(len(body) for _, body in parts)
        raise ValueError(
            f"Rendered descriptions require {len(parts)} comments ({total_len} chars total, "
            f"exceeding GitHub limit {GITHUB_COMMENT_MAX_CHARS} chars); "
            "use render_descriptions_comments() instead."
        )
    return parts[0][1]


_FETCH_COMMENTS_QUERY = """
query($owner: String!, $name: String!, $number: Int!, $cursor: String) {
  repository(owner: $owner, name: $name) {
    pullRequest(number: $number) {
      id
      url
      body
      comments(first: 100, after: $cursor) {
        nodes {
          id
          url
          body
        }
        pageInfo {
          hasNextPage
          endCursor
        }
      }
    }
  }
}
"""

_UPDATE_PR_BODY_MUTATION = """
mutation($pullRequestId: ID!, $body: String!) {
  updatePullRequest(input: {pullRequestId: $pullRequestId, body: $body}) {
    pullRequest {
      id
      url
    }
  }
}
"""

_UPDATE_COMMENT_MUTATION = """
mutation($id: ID!, $body: String!) {
  updateIssueComment(input: {id: $id, body: $body}) {
    issueComment {
      id
      url
    }
  }
}
"""

_ADD_COMMENT_MUTATION = """
mutation($subjectId: ID!, $body: String!) {
  addComment(input: {subjectId: $subjectId, body: $body}) {
    commentEdge {
      node {
        id
        url
      }
    }
  }
}
"""


def _queue_gh_transport() -> str:
    """Choose GitHub transport for queue sync: 'bgh-sync', 'bgh-cli', or 'graphql'."""
    bgh = find_bgh()
    if bgh:
        if bgh_supports("sync", exe=bgh):
            return "bgh-sync"
        if not find_gh():
            return "bgh-cli"
    return "graphql"


def _run_bgh_json(args: list[str], *, input_text: str | None = None) -> Any:
    return run_bgh_json(args, input_text=input_text)


def _run_gh_graphql(query: str, variables: dict[str, Any]) -> dict[str, Any]:
    bgh = find_bgh()
    if bgh and bgh_supports("api", exe=bgh):
        cmd = [bgh, "api", "graphql", "-f", f"query={query}"]
        cli_name = "bgh"
    else:
        cmd = ["gh", "api", "graphql", "-f", f"query={query}"]
        cli_name = "gh"
    for key, val in variables.items():
        if val is None:
            continue
        if isinstance(val, int) and not isinstance(val, bool):
            cmd.extend(["-F", f"{key}={val}"])
        else:
            cmd.extend(["-f", f"{key}={val}"])
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()
        raise RuntimeError(f"{cli_name} api graphql failed (rc={proc.returncode}): {detail}")
    payload = json.loads(proc.stdout)
    if payload.get("errors"):
        raise RuntimeError(f"GitHub GraphQL errors: {payload['errors']}")
    return payload["data"]


def _normalize_md(text: str) -> str:
    return text.replace("\r\n", "\n").rstrip("\n") + "\n"


def _fetch_pr_state(repo: str, number: int) -> tuple[str, str, str, list[dict[str, str]]]:
    if _queue_gh_transport() == "bgh-cli":
        pr_node = _run_bgh_json(
            ["pr", "view", str(number), "-R", repo, "--comments", "all", "--detail", "full"]
        )
        if not isinstance(pr_node, dict) or not pr_node.get("id"):
            raise RuntimeError(f"Pull request {repo}#{number} not found via bgh")
        comments: list[dict[str, str]] = []
        for node in pr_node.get("comments") or []:
            if isinstance(node, dict) and node.get("id"):
                comments.append(
                    {
                        "id": str(node["id"]),
                        "url": str(node.get("url") or ""),
                        "body": str(node.get("body") or ""),
                    }
                )
        return (
            str(pr_node["id"]),
            str(pr_node.get("url") or ""),
            str(pr_node.get("body") or ""),
            comments,
        )

    owner, name = repo.split("/", 1)
    cursor: str | None = None
    pr_id: str | None = None
    pr_url = ""
    pr_body = ""
    comments: list[dict[str, str]] = []

    while True:
        data = _run_gh_graphql(
            _FETCH_COMMENTS_QUERY,
            {"owner": owner, "name": name, "number": number, "cursor": cursor},
        )
        pr_node = (data.get("repository") or {}).get("pullRequest")
        if not pr_node:
            raise RuntimeError(f"Pull request {repo}#{number} not found via GraphQL")
        pr_id = pr_node["id"]
        pr_url = pr_node.get("url") or ""
        pr_body = pr_node.get("body") or ""
        conn = pr_node["comments"]
        for node in conn.get("nodes") or []:
            if node:
                comments.append(
                    {
                        "id": node["id"],
                        "url": node.get("url") or "",
                        "body": node.get("body") or "",
                    }
                )
        page = conn.get("pageInfo") or {}
        if not page.get("hasNextPage"):
            break
        cursor = page.get("endCursor")
        if not cursor:
            break

    assert pr_id is not None
    return pr_id, pr_url, pr_body, comments


def _find_target_comment(
    comments: list[dict[str, str]], *, comment_marker: str, comment_id: str | None
) -> dict[str, str] | None:
    if comment_id:
        for c in comments:
            if c["id"] == comment_id:
                return c
    matches = [c for c in comments if comment_marker in c["body"]]
    if len(matches) > 1:
        ids = ", ".join(c["id"] for c in matches)
        raise RuntimeError(
            f"Multiple comments contain marker {comment_marker!r} ({ids}); "
            "set pr.comment_id explicitly to disambiguate."
        )
    return matches[0] if matches else None


def _format_diff_summary(live: str, expected: str, *, max_lines: int = 60) -> str:
    diff_lines = list(
        difflib.unified_diff(
            live.splitlines(),
            expected.splitlines(),
            fromfile="github-live",
            tofile="manifest-rendered",
            lineterm="",
            n=2,
        )
    )
    added = sum(1 for ln in diff_lines if ln.startswith("+") and not ln.startswith("+++"))
    removed = sum(1 for ln in diff_lines if ln.startswith("-") and not ln.startswith("---"))
    header = f"Diff summary: +{added} / -{removed} line(s) ({len(live)} -> {len(expected)} chars)"
    if len(diff_lines) > max_lines:
        snippet = "\n".join(diff_lines[:max_lines]) + f"\n... ({len(diff_lines) - max_lines} more diff line(s))"
    else:
        snippet = "\n".join(diff_lines)
    return f"{header}\n{snippet}"


def _sync_single_comment(
    *,
    label: str,
    repo: str,
    number: int,
    pr_id: str,
    comments: list[dict[str, str]],
    marker: str,
    comment_id: str | None,
    rendered: str,
    check_only: bool,
    dry_run: bool,
) -> tuple[int, str | None]:
    target = _find_target_comment(comments, comment_marker=marker, comment_id=comment_id)
    expected_norm = _normalize_md(rendered)

    if target is not None:
        live_url = target["url"] or None
        live_norm = _normalize_md(target["body"])
        if live_norm == expected_norm:
            print(
                f"OK [{label}]: {repo}#{number} comment {target['id']} is up to date "
                f"({len(rendered)} chars) {target['url']}".rstrip()
            )
            return 0, live_url
        summary = _format_diff_summary(live_norm, expected_norm)
        if check_only:
            print(f"DRIFT [{label}]: {repo}#{number} comment {target['id']} differs from manifest.")
            print(summary)
            return 1, live_url
        if dry_run:
            print(
                f"[dry-run] [{label}] Would update comment {target['id']} on {repo}#{number} "
                f"({len(rendered)} chars) {target['url']}".rstrip()
            )
            print(summary)
            return 0, live_url
        if _queue_gh_transport() == "bgh-cli":
            updated = _run_bgh_json(
                ["issue", "comment-edit", target["id"], "-R", repo, "--body-file", "-"],
                input_text=rendered,
            )
            upd_id = (updated.get("id") if isinstance(updated, dict) else None) or target["id"]
            upd_url = (updated.get("url") if isinstance(updated, dict) else None) or live_url or ""
            print(
                f"Updated [{label}] {repo}#{number} comment {upd_id} "
                f"({len(rendered)} chars): {upd_url}"
            )
            return 0, (upd_url or live_url)
        res = _run_gh_graphql(
            _UPDATE_COMMENT_MUTATION,
            {"id": target["id"], "body": rendered},
        )
        updated = res["updateIssueComment"]["issueComment"]
        print(
            f"Updated [{label}] {repo}#{number} comment {updated['id']} "
            f"({len(rendered)} chars): {updated['url']}"
        )
        return 0, (updated.get("url") or live_url)

    if check_only:
        print(
            f"DRIFT [{label}]: No comment containing {marker!r} found on {repo}#{number}.",
            file=sys.stderr,
        )
        return 1, None
    if dry_run:
        print(
            f"[dry-run] [{label}] Would create new comment on {repo}#{number} "
            f"(subjectId={pr_id}, {len(rendered)} chars)."
        )
        return 0, None
    if _queue_gh_transport() == "bgh-cli":
        created = _run_bgh_json(
            ["issue", "comment", str(number), "-R", repo, "--body-file", "-"],
            input_text=rendered,
        )
        c_id = (created.get("id") if isinstance(created, dict) else None) or ""
        c_url = (created.get("url") if isinstance(created, dict) else None) or ""
        print(
            f"Created [{label}] {repo}#{number} comment {c_id} "
            f"({len(rendered)} chars): {c_url}"
        )
        return 0, (c_url or None)
    res = _run_gh_graphql(
        _ADD_COMMENT_MUTATION,
        {"subjectId": pr_id, "body": rendered},
    )
    created = res["addComment"]["commentEdge"]["node"]
    print(
        f"Created [{label}] {repo}#{number} comment {created['id']} "
        f"({len(rendered)} chars): {created['url']}"
    )
    return 0, (created.get("url") or None)


_AI_AUTHORED_MARKER = "> *AI-authored below this line.*"


def _preserve_human_prefix(live_body: str, rendered: str) -> str:
    """Preserve any human-authored text above the AI-authored demarcation line."""
    if not live_body or _AI_AUTHORED_MARKER not in rendered:
        return rendered
    norm_live = live_body.replace("\r\n", "\n")
    idx = norm_live.find(_AI_AUTHORED_MARKER)
    if idx <= 0:
        return rendered
    prefix = norm_live[:idx]
    if not prefix.strip():
        return rendered
    r_idx = rendered.find(_AI_AUTHORED_MARKER)
    return prefix + rendered[r_idx:]


def _sync_pr_body(
    *,
    repo: str,
    number: int,
    pr_id: str,
    pr_url: str,
    live_body: str,
    rendered: str,
    check_only: bool,
    dry_run: bool,
) -> int:
    rendered = _preserve_human_prefix(live_body, rendered)
    live_norm = _normalize_md(live_body)
    expected_norm = _normalize_md(rendered)
    if live_norm == expected_norm:
        print(
            f"OK [body]: {repo}#{number} PR description is up to date "
            f"({len(rendered)} chars) {pr_url}".rstrip()
        )
        return 0
    summary = _format_diff_summary(live_norm, expected_norm)
    if check_only:
        print(f"DRIFT [body]: {repo}#{number} PR description differs from local queue files.")
        print(summary)
        return 1
    if dry_run:
        print(
            f"[dry-run] [body] Would update PR description on {repo}#{number} "
            f"({len(rendered)} chars) {pr_url}".rstrip()
        )
        print(summary)
        return 0
    if _queue_gh_transport() == "bgh-cli":
        updated = _run_bgh_json(
            ["pr", "edit", str(number), "-R", repo, "--body-file", "-"],
            input_text=rendered,
        )
        upd_url = (updated.get("url") if isinstance(updated, dict) else None) or pr_url
        print(
            f"Updated [body] {repo}#{number} PR description ({len(rendered)} chars): {upd_url}"
        )
        return 0
    res = _run_gh_graphql(
        _UPDATE_PR_BODY_MUTATION,
        {"pullRequestId": pr_id, "body": rendered},
    )
    updated = res["updatePullRequest"]["pullRequest"]
    print(
        f"Updated [body] {repo}#{number} PR description ({len(rendered)} chars): {updated['url']}"
    )
    return 0


def _run_bgh_sync_plan(
    plan_payload: dict[str, Any],
    *,
    check_only: bool = False,
    dry_run: bool = False,
) -> tuple[int, dict[str, Any]]:
    """Invoke `bgh sync --from -` and return `(exit_code, parsed_json)`.

    In `--check` mode, `bgh sync` exits 1 when drift is detected while still
    emitting valid JSON on stdout; other non-zero exits raise RuntimeError.
    """
    bgh = find_bgh() or "bgh"
    cmd = [bgh, "sync", "--from", "-", "--format", "json"]
    if check_only:
        cmd.append("--check")
    if dry_run:
        cmd.append("--dry-run")
    proc = subprocess.run(
        cmd,
        input=json.dumps(plan_payload),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if proc.returncode == 0 or (check_only and proc.returncode == 1 and proc.stdout.strip().startswith("{")):
        parsed = json.loads(proc.stdout)
        if not isinstance(parsed, dict):
            raise RuntimeError("bgh sync returned unexpected non-object JSON payload")
        return proc.returncode, parsed
    detail = (proc.stderr or proc.stdout).strip()
    raise RuntimeError(f"bgh sync failed (rc={proc.returncode}): {detail}")


def _sync_comment_via_bgh_sync(
    data: dict[str, Any],
    *,
    repo: str,
    number: int,
    plan: list[tuple[str, str, str | None, str]],
    include_body: bool,
    resolved_qdir: Path,
    source_label: str,
    check_only: bool,
    dry_run: bool,
    manifest_path: Path | str | None,
) -> int:
    pr = data["pr"]
    live_urls: dict[str, str] = {
        k: v for k, v in (pr.get("comment_urls") or {}).items() if isinstance(v, str) and v
    }
    rc = 0

    if plan:
        comment_spec: list[dict[str, Any]] = []
        for label, marker, cid, rendered in plan:
            entry: dict[str, Any] = {
                "label": label,
                "marker": marker,
                "strictMarker": True,
                "body": rendered,
            }
            if cid:
                entry["commentId"] = cid
            comment_spec.append(entry)
        step_rc, payload = _run_bgh_sync_plan(
            {"repo": repo, "items": [{"number": number, "kind": "pr", "comments": comment_spec}]},
            check_only=check_only,
            dry_run=dry_run,
        )
        for res in payload.get("results") or []:
            if not isinstance(res, dict):
                continue
            target_name = str(res.get("target") or "")
            label = target_name.removeprefix("comment:") if target_name.startswith("comment:") else target_name
            action = str(res.get("action") or "unchanged")
            url = str(res.get("url") or "")
            cid_out = str(res.get("id") or "")
            if url and label:
                live_urls[label] = url
            if action == "unchanged":
                print(f"OK [{label}]: {repo}#{number} comment {cid_out} is up to date {url}".rstrip())
            elif action == "drifted":
                print(f"DRIFT [{label}]: {repo}#{number} comment {cid_out} differs from manifest.")
                if res.get("diff"):
                    print(res["diff"])
            elif dry_run:
                print(f"[dry-run] [{label}] Would {action} comment on {repo}#{number} {url}".rstrip())
                if res.get("diff"):
                    print(res["diff"])
            else:
                verb = "Created" if action == "created" else "Updated"
                print(f"{verb} [{label}] {repo}#{number} comment {cid_out}: {url}".rstrip())
        if step_rc != 0 or (check_only and payload.get("hasDrift")):
            rc = 1

    if include_body:
        rendered_body = render_pr_body(
            data,
            resolved_qdir,
            source_label=source_label,
            comment_urls=live_urls,
        )
        live_pr = _fetch_fork_prs_batch(repo, [number]).get(number)
        if live_pr:
            rendered_body = _preserve_human_prefix(live_pr.get("body") or "", rendered_body)
        body_rc, payload = _run_bgh_sync_plan(
            {"repo": repo, "items": [{"number": number, "kind": "pr", "body": rendered_body}]},
            check_only=check_only,
            dry_run=dry_run,
        )
        for res in payload.get("results") or []:
            if not isinstance(res, dict):
                continue
            action = str(res.get("action") or "unchanged")
            url = str(res.get("url") or "")
            if action == "unchanged":
                print(f"OK [body]: {repo}#{number} PR description is up to date {url}".rstrip())
            elif action == "drifted":
                print(f"DRIFT [body]: {repo}#{number} PR description differs from local queue files.")
                if res.get("diff"):
                    print(res["diff"])
            elif dry_run:
                print(f"[dry-run] [body] Would update PR description on {repo}#{number} {url}".rstrip())
                if res.get("diff"):
                    print(res["diff"])
            else:
                print(f"Updated [body] {repo}#{number} PR description ({len(rendered_body)} chars): {url}".rstrip())
        if body_rc != 0 or (check_only and payload.get("hasDrift")):
            rc = 1

    if manifest_path is not None and not check_only and not dry_run and live_urls:
        existing_urls = dict(pr.get("comment_urls") or {})
        merged_urls = {**existing_urls, **live_urls}
        ordered_urls = {
            k: merged_urls[k] for k in ("agents", "descriptions", "merged") if merged_urls.get(k)
        }
        if ordered_urls != existing_urls:
            updated_data = copy.deepcopy(data)
            updated_data["pr"]["comment_urls"] = ordered_urls
            save_manifest(manifest_path, updated_data)
            print(f"Updated pr.comment_urls in {source_label}")

    return rc


def sync_comment(
    data: dict[str, Any],
    *,
    check_only: bool = False,
    dry_run: bool = False,
    source_label: str = "queue/upstream-queue.json",
    target: str = "agents",
    queue_dir: Path | str | None = None,
    manifest_path: Path | str | None = None,
) -> int:
    """Check or sync managed GitHub PR comments & body ('all', 'body', 'descriptions', 'agents', or 'merged').

    Comments (`descriptions`, `agents`, `merged`) are synced BEFORE `body` so newly created
    comment URLs are immediately wired into the PR body's jump-links bar and cached back into
    `pr.comment_urls` when `manifest_path` is provided on a live sync.
    """
    if target not in ("all", "body", "descriptions", "agents", "merged"):
        raise ValueError(
            f"Unsupported sync target {target!r}; "
            "expected 'all', 'body', 'descriptions', 'agents', or 'merged'"
        )

    pr = data["pr"]
    repo = pr["repo"]
    number = pr["number"]

    default_qdir = Path(__file__).resolve().parent.parent / "queue"
    resolved_qdir = Path(queue_dir) if queue_dir is not None else default_qdir
    has_queue_files = queue_dir is not None and (Path(queue_dir) / "pr-header.md").is_file()
    include_body = target == "body" or (target == "all" and has_queue_files)

    desc_marker = pr.get("descriptions_comment_marker") or DEFAULT_DESCRIPTIONS_COMMENT_MARKER
    agents_marker = pr["comment_marker"]
    merged_marker = pr.get("merged_comment_marker") or DEFAULT_MERGED_COMMENT_MARKER

    plan: list[tuple[str, str, str | None, str]] = []
    if target == "descriptions" or (target == "all" and has_queue_files):
        desc_parts = render_descriptions_comments(
            data, resolved_qdir, source_label=source_label
        )
        for part_idx, (part_marker, part_body) in enumerate(desc_parts, start=1):
            plan.append(
                (
                    "descriptions" if part_idx == 1 else f"descriptions-part-{part_idx}",
                    part_marker,
                    pr.get("descriptions_comment_id") if part_idx == 1 else None,
                    part_body,
                )
            )
    if target in ("agents", "all"):
        agent_parts = render_agent_comments(
            data, source_label=source_label, queue_dir=queue_dir
        )
        for part_idx, (part_marker, part_body) in enumerate(agent_parts, start=1):
            plan.append(
                (
                    "agents" if part_idx == 1 else f"agents-part-{part_idx}",
                    part_marker,
                    pr.get("comment_id") if part_idx == 1 else None,
                    part_body,
                )
            )
    if target == "merged" or (target == "all" and data.get("merged")):
        plan.append(
            (
                "merged",
                merged_marker,
                pr.get("merged_comment_id"),
                render_merged_comment(data, source_label=source_label),
            )
        )

    if _queue_gh_transport() == "bgh-sync":
        return _sync_comment_via_bgh_sync(
            data,
            repo=repo,
            number=number,
            plan=plan,
            include_body=include_body,
            resolved_qdir=resolved_qdir,
            source_label=source_label,
            check_only=check_only,
            dry_run=dry_run,
            manifest_path=manifest_path,
        )

    pr_id, pr_url, pr_body, comments = _fetch_pr_state(repo, number)

    # Discover live URLs for any already-existing managed comments so jump links stay in sync.
    live_urls: dict[str, str] = {}
    for key, marker, cid in (
        ("agents", agents_marker, pr.get("comment_id")),
        ("descriptions", desc_marker, pr.get("descriptions_comment_id")),
        ("merged", merged_marker, pr.get("merged_comment_id")),
    ):
        found = _find_target_comment(comments, comment_marker=marker, comment_id=cid)
        if found and found.get("url"):
            live_urls[key] = found["url"]

    rc = 0
    for label, marker, cid, rendered in plan:
        step_rc, resolved_url = _sync_single_comment(
            label=label,
            repo=repo,
            number=number,
            pr_id=pr_id,
            comments=comments,
            marker=marker,
            comment_id=cid,
            rendered=rendered,
            check_only=check_only,
            dry_run=dry_run,
        )
        if resolved_url:
            live_urls[label] = resolved_url
        if step_rc != 0:
            rc = step_rc

    if include_body:
        rendered_body = render_pr_body(
            data,
            resolved_qdir,
            source_label=source_label,
            comment_urls=live_urls,
        )
        body_rc = _sync_pr_body(
            repo=repo,
            number=number,
            pr_id=pr_id,
            pr_url=pr_url,
            live_body=pr_body,
            rendered=rendered_body,
            check_only=check_only,
            dry_run=dry_run,
        )
        if body_rc != 0:
            rc = body_rc

    # Persist newly discovered/updated comment URLs back to manifest on live sync.
    if manifest_path is not None and not check_only and not dry_run and live_urls:
        existing_urls = dict(pr.get("comment_urls") or {})
        merged_urls = {**existing_urls, **live_urls}
        ordered_urls = {
            k: merged_urls[k] for k in ("agents", "descriptions", "merged") if merged_urls.get(k)
        }
        if ordered_urls != existing_urls:
            updated_data = copy.deepcopy(data)
            updated_data["pr"]["comment_urls"] = ordered_urls
            save_manifest(manifest_path, updated_data)
            print(f"Updated pr.comment_urls in {source_label}")

    return rc


def render_fork_pr_body(
    data: dict[str, Any],
    item: dict[str, Any],
    rank: int,
    queue_dir: Path | str,
    *,
    by_key: dict[ItemKey, dict[str, Any]] | None = None,
    source_label: str = "queue/upstream-queue.json",
) -> str:
    """Deterministically render an individual fork PR body from its local description + manifest metadata."""
    qdir = Path(queue_dir)
    pr = data["pr"]
    fork_repo = pr["repo"]
    upstream_repo = pr.get("upstream_repo") or DEFAULT_UPSTREAM_REPO
    queue_pr_url = f"https://github.com/{fork_repo}/pull/{pr['number']}"

    if by_key is None:
        by_key = {item_key(it): it for it in data.get("items", []) if isinstance(it, dict)}

    desc_path = qdir / "descriptions" / item_description_filename(item)
    desc_body = desc_path.read_text(encoding="utf-8").strip()

    sections: list[str] = [
        "> *AI-authored below this line.*",
        f"<!-- generated-from: {source_label} -->",
    ]

    # Top context line: upstream issue/PR links (no bare #N on the fork repo).
    upstream_links: list[str] = []
    up_prefix = f"https://github.com/{upstream_repo}/"
    for ref in item.get("refs", []):
        url = ref.get("url")
        if not isinstance(url, str) or not url.startswith(up_prefix):
            continue
        tail = url[len(up_prefix) :]
        m = re.match(r"^(issues|pull)/(\d+)$", tail)
        if not m:
            continue
        kind, num = m.group(1), m.group(2)
        prefix = (ref.get("prefix") or "").strip()
        if prefix.lower().startswith("closes"):
            verb = "Addresses"
        elif prefix:
            verb = prefix
        elif kind == "issues":
            verb = "Addresses"
        else:
            verb = "Related"
        upstream_links.append(f"{verb} [{upstream_repo}#{num}]({url})")
    if item.get("upstream_pr") is not None:
        up_num = item["upstream_pr"]
        up_url = f"https://github.com/{upstream_repo}/pull/{up_num}"
        upstream_links.insert(0, f"Upstream PR: [{upstream_repo}#{up_num}]({up_url})")
    if upstream_links:
        sections.append("")
        sections.append(" · ".join(upstream_links))

    # Stacked-on notice when this PR builds on parent fork PR(s).
    par_keys = item_parents(item)
    if par_keys:
        par_parts: list[str] = []
        for pk in par_keys:
            pit = by_key.get(pk)
            if pit and _is_int(pit.get("fork_pr")):
                fp_num = pit["fork_pr"]
                p_url = _fork_pr_url(pr, fp_num)
                p_branch = pit.get("branch")
                if p_branch:
                    par_parts.append(f"[#{fp_num}]({p_url}) (`{p_branch}`)")
                else:
                    par_parts.append(f"[#{fp_num}]({p_url})")
        if par_parts:
            sections.append("")
            sections.append("> **Stacked on:** " + ", ".join(par_parts))

    sections.append("")
    sections.append(desc_body)

    # Collapsible For Agents metadata block.
    commits = item_commits(item)
    commit_links = ", ".join(
        f"[`{c['commit']}`]({_pr_commit_url(pr, c['full_sha'])})" for c in commits
    )
    score = item["score"]
    score_parts = [f"`{score['total']}/100`"]
    if all(ax in score for ax in ("S", "M", "D", "R")):
        score_parts.append(
            f"(`S={score['S']}`, `M={score['M']}`, `D={score['D']}`, `R={score['R']}`)"
        )
    elif score.get("note"):
        score_parts.append(f"({score['note']})")

    agent_lines: list[str] = [
        f"- **Queue placement:** Rank {rank} in [`upstream-queue`]({queue_pr_url}) ({commit_links}) · Score {' '.join(score_parts)} · `{item['prod_loc']}` ({item['files']}f)",
    ]
    if item.get("parent_note"):
        agent_lines.append(f"- **Stacking note:** {item['parent_note']}")
    test_files = item.get("test_files") or []
    if test_files:
        tf_links = ", ".join(
            f"[`{tf}`](https://github.com/{DEFAULT_WORKBENCH_REPO}/blob/main/{tf})"
            for tf in test_files
        )
        agent_lines.append(f"- **Standalone regression tests:** {tf_links}")
    for note in item.get("agent_notes") or []:
        agent_lines.append(f"- {note}")

    sections.extend(
        [
            "",
            "<details>",
            "<summary><strong>For Agents</strong></summary>",
            "",
            *agent_lines,
            "",
            "</details>",
        ]
    )
    return "\n".join(sections) + "\n"


def _fetch_fork_prs_batch(
    repo: str, pr_numbers: list[int], *, batch_size: int = 20
) -> dict[int, dict[str, str]]:
    """Fetch id, url, body, baseRefName, and headRefName for multiple PRs in batched GraphQL calls."""
    if _queue_gh_transport() == "bgh-cli":
        result: dict[int, dict[str, str]] = {}
        for start in range(0, len(pr_numbers), batch_size):
            chunk = pr_numbers[start : start + batch_size]
            ref_spec = ",".join(str(n) for n in chunk)
            items = _run_bgh_json(["get", ref_spec, "-R", repo, "--detail", "full"])
            if isinstance(items, list):
                for node in items:
                    if isinstance(node, dict) and node.get("kind") == "pull_request":
                        num = int(node["number"])
                        result[num] = {
                            "id": str(node.get("id") or ""),
                            "url": str(node.get("url") or ""),
                            "body": str(node.get("body") or ""),
                            "baseRefName": str(node.get("baseRefName") or ""),
                            "headRefName": str(node.get("headRefName") or ""),
                            "state": str(node.get("state") or ""),
                        }
        return result

    owner, name = repo.split("/", 1)
    result: dict[int, dict[str, str]] = {}
    for start in range(0, len(pr_numbers), batch_size):
        chunk = pr_numbers[start : start + batch_size]
        fields = "\n".join(
            f"  pr{n}: pullRequest(number: {n}) {{ id url body baseRefName headRefName state }}"
            for n in chunk
        )
        query = f"""query($owner: String!, $name: String!) {{
  repository(owner: $owner, name: $name) {{
{fields}
  }}
}}"""
        data = _run_gh_graphql(query, {"owner": owner, "name": name})
        repo_node = data.get("repository") or {}
        for n in chunk:
            node = repo_node.get(f"pr{n}")
            if node:
                result[n] = {
                    "id": node["id"],
                    "url": node.get("url") or "",
                    "body": node.get("body") or "",
                    "baseRefName": node.get("baseRefName") or "",
                    "headRefName": node.get("headRefName") or "",
                    "state": node.get("state") or "",
                }
    return result


def sync_fork_prs(
    data: dict[str, Any],
    *,
    queue_dir: Path | str,
    check_only: bool = False,
    dry_run: bool = False,
    pr_numbers: list[int] | None = None,
    source_label: str = "queue/upstream-queue.json",
) -> int:
    """Check or sync individual fork PR bodies from queue/descriptions/pr-<N>.md + manifest metadata."""
    qdir = Path(queue_dir)
    errors = validate_manifest(data, queue_dir=qdir)
    if errors:
        joined = "\n  - ".join(errors)
        raise ValueError(f"Cannot sync fork PRs for invalid manifest/queue_dir:\n  - {joined}")

    pr = data["pr"]
    repo = pr["repo"]
    ranked_items = assign_ranks(data["items"])
    by_key: dict[ItemKey, dict[str, Any]] = {item_key(it): it for _, it in ranked_items}

    target_set = set(pr_numbers) if pr_numbers else None
    targets: list[tuple[int, dict[str, Any]]] = []
    for rank, item in ranked_items:
        fp = item.get("fork_pr")
        if not _is_int(fp):
            continue
        if target_set is not None and fp not in target_set:
            continue
        targets.append((rank, item))

    if target_set is not None:
        found_prs = {it["fork_pr"] for _, it in targets}
        missing_prs = sorted(target_set - found_prs)
        if missing_prs:
            raise ValueError(
                f"Requested --pr number(s) not found in manifest items: "
                + ", ".join(f"#{n}" for n in missing_prs)
            )

    if not targets:
        print("No PR-keyed items with fork_pr found in manifest.")
        return 0

    if _queue_gh_transport() == "bgh-sync":
        live_map = _fetch_fork_prs_batch(repo, [it["fork_pr"] for _, it in targets])
        sync_items: list[dict[str, Any]] = []
        item_by_fp: dict[int, dict[str, Any]] = {}
        for rank, item in targets:
            fp = int(item["fork_pr"])
            item_by_fp[fp] = item
            expected = render_fork_pr_body(
                data, item, rank, qdir, by_key=by_key, source_label=source_label
            )
            live = live_map.get(fp)
            if live:
                expected = _preserve_human_prefix(live.get("body") or "", expected)
            sync_items.append({"number": fp, "kind": "pr", "body": expected})
        step_rc, payload = _run_bgh_sync_plan(
            {"repo": repo, "items": sync_items},
            check_only=check_only,
            dry_run=dry_run,
        )
        up_to_date = 0
        updated_cnt = 0
        drifted_cnt = 0
        for res in payload.get("results") or []:
            if not isinstance(res, dict):
                continue
            fp = int(res.get("number") or 0)
            action = str(res.get("action") or "unchanged")
            url = str(res.get("url") or "")
            item = item_by_fp.get(fp, {})
            if action == "unchanged":
                up_to_date += 1
            elif action == "drifted":
                drifted_cnt += 1
                print(f"DRIFT [fork-pr #{fp}]: {repo}#{fp} ({item.get('branch', '')}) differs from pr-{fp}.md")
                if res.get("diff"):
                    print(res["diff"])
            elif dry_run:
                drifted_cnt += 1
                print(f"[dry-run] Would update {repo}#{fp} {url}".rstrip())
            else:
                updated_cnt += 1
                print(f"Updated [fork-pr #{fp}]: {url}".rstrip())
        if check_only:
            print(f"Fork PR check: {up_to_date}/{len(targets)} up to date, {drifted_cnt} drifted.")
        elif dry_run:
            print(f"[dry-run] Fork PR sync: {up_to_date}/{len(targets)} up to date, {drifted_cnt} would update.")
        else:
            print(f"Fork PR sync: {updated_cnt} updated, {up_to_date} already up to date ({len(targets)} total).")
        return 1 if (step_rc != 0 or (check_only and (payload.get("hasDrift") or drifted_cnt > 0))) else 0

    live_map = _fetch_fork_prs_batch(repo, [it["fork_pr"] for _, it in targets])

    rc = 0
    up_to_date = 0
    updated_cnt = 0
    drifted_cnt = 0

    for rank, item in targets:
        fp = item["fork_pr"]
        live = live_map.get(fp)
        if live is None:
            print(f"ERROR: fork PR {repo}#{fp} not found on GitHub.", file=sys.stderr)
            rc = 1
            continue
        expected = render_fork_pr_body(
            data, item, rank, qdir, by_key=by_key, source_label=source_label
        )
        expected = _preserve_human_prefix(live.get("body") or "", expected)
        live_norm = _normalize_md(live["body"])
        expected_norm = _normalize_md(expected)
        if live_norm == expected_norm:
            up_to_date += 1
            continue
        drifted_cnt += 1
        if check_only:
            print(f"DRIFT [fork-pr #{fp}]: {repo}#{fp} ({item['branch']}) differs from pr-{fp}.md")
            print(_format_diff_summary(live_norm, expected_norm, max_lines=20))
            rc = 1
        elif dry_run:
            print(f"[dry-run] Would update {repo}#{fp} ({len(expected)} chars) {live['url']}")
        else:
            if _queue_gh_transport() == "bgh-cli":
                _run_bgh_json(
                    ["pr", "edit", str(fp), "-R", repo, "--body-file", "-"],
                    input_text=expected,
                )
            else:
                _run_gh_graphql(
                    _UPDATE_PR_BODY_MUTATION,
                    {"pullRequestId": live["id"], "body": expected},
                )
            updated_cnt += 1
            print(f"Updated [fork-pr #{fp}] ({len(expected)} chars): {live['url']}")

    if check_only:
        print(f"Fork PR check: {up_to_date}/{len(targets)} up to date, {drifted_cnt} drifted.")
    elif dry_run:
        print(f"[dry-run] Fork PR sync: {up_to_date}/{len(targets)} up to date, {drifted_cnt} would update.")
    else:
        print(f"Fork PR sync: {updated_cnt} updated, {up_to_date} already up to date ({len(targets)} total).")
    return rc


# ---------------------------------------------------------------------------
# Live Queue Status (`bgh get` batched PR health check)
# ---------------------------------------------------------------------------


def _summarize_pr_checks(pr_node: dict[str, Any]) -> dict[str, Any]:
    checks = pr_node.get("checks")
    if not isinstance(checks, dict):
        return {"state": None, "total": 0, "passed": 0, "failed": 0, "cancelled": 0, "pending": 0}
    pending = (
        int(checks.get("inProgress") or 0)
        + int(checks.get("queued") or 0)
        + int(checks.get("pending") or 0)
        + int(checks.get("waiting") or 0)
    )
    return {
        "state": checks.get("state"),
        "total": int(checks.get("total") or 0),
        "passed": int(checks.get("passed") or 0),
        "failed": int(checks.get("failed") or 0),
        "cancelled": int(checks.get("cancelled") or 0),
        "pending": pending,
    }


def _repo_slug_from_item(node: dict[str, Any]) -> str:
    repo = node.get("repo")
    if isinstance(repo, dict):
        owner = repo.get("owner") or ""
        name = repo.get("name") or ""
        if owner and name:
            return f"{owner}/{name}".lower()
    if isinstance(repo, str):
        return repo.lower()
    return ""


def fetch_queue_status(
    data: dict[str, Any],
    *,
    pr_numbers: list[int] | None = None,
    cache_ttl: str | None = "60s",
    batch_size: int = 10,
) -> dict[str, Any]:
    """Cross-check live GitHub status of queued fork PRs and upstream PRs via batched `bgh get`."""
    if not find_bgh():
        raise RuntimeError(
            "`refl-wb queue status` requires `bgh` (better-gh) on PATH. "
            "Install from https://github.com/clockblocker/better-gh."
        )

    pr_meta = data["pr"]
    fork_repo = str(pr_meta["repo"])
    upstream_repo = str(pr_meta.get("upstream_repo") or DEFAULT_UPSTREAM_REPO)
    ranked = assign_ranks(data.get("items", []))
    by_key = {item_key(it): it for _, it in ranked}

    target_set = set(pr_numbers) if pr_numbers else None
    selected: list[tuple[int, dict[str, Any]]] = []
    for rank, item in ranked:
        fp = item.get("fork_pr")
        if target_set is not None and (not _is_int(fp) or fp not in target_set):
            continue
        selected.append((rank, item))

    if target_set is not None:
        found = {it.get("fork_pr") for _, it in selected if _is_int(it.get("fork_pr"))}
        missing = sorted(target_set - found)
        if missing:
            raise ValueError(
                "Requested --pr number(s) not found in manifest items: "
                + ", ".join(f"#{n}" for n in missing)
            )

    fork_nums = sorted({int(it["fork_pr"]) for _, it in selected if _is_int(it.get("fork_pr"))})
    upstream_nums = sorted(
        {int(it["upstream_pr"]) for _, it in selected if _is_int(it.get("upstream_pr"))}
    )

    ref_groups: list[tuple[str, list[int]]] = []
    if fork_nums:
        ref_groups.append((fork_repo, fork_nums))
    if upstream_nums:
        ref_groups.append((upstream_repo, upstream_nums))

    live_by_key: dict[tuple[str, int], dict[str, Any]] = {}
    for repo_slug, nums in ref_groups:
        for start in range(0, len(nums), batch_size):
            chunk = nums[start : start + batch_size]
            ref_arg = f"{repo_slug}#" + ",".join(str(n) for n in chunk)
            args = ["get", ref_arg, "--detail", "index"]
            if cache_ttl:
                args.extend(["--cache", cache_ttl])
            fetched = _run_bgh_json(args)
            if isinstance(fetched, list):
                for node in fetched:
                    if isinstance(node, dict) and node.get("number") is not None:
                        slug = _repo_slug_from_item(node) or repo_slug.lower()
                        live_by_key[(slug, int(node["number"]))] = node

    rows: list[dict[str, Any]] = []
    counts = {
        "total": len(selected),
        "merged_upstream": 0,
        "ci_failed": 0,
        "conflicts": 0,
        "unresolved_threads": 0,
        "base_drift": 0,
        "missing": 0,
        "green": 0,
    }

    for rank, item in selected:
        fp = item.get("fork_pr") if _is_int(item.get("fork_pr")) else None
        up = item.get("upstream_pr") if _is_int(item.get("upstream_pr")) else None
        fork_live = live_by_key.get((fork_repo.lower(), fp)) if fp is not None else None
        up_live = live_by_key.get((upstream_repo.lower(), up)) if up is not None else None

        issues_found: list[str] = []
        actions: list[str] = []

        fork_info: dict[str, Any] | None = None
        if fp is not None:
            if not fork_live or fork_live.get("kind") != "pull_request":
                counts["missing"] += 1
                issues_found.append(f"fork PR #{fp} not found")
                fork_info = {"number": fp, "state": "NOT_FOUND"}
            else:
                f_checks = _summarize_pr_checks(fork_live)
                f_state = str(fork_live.get("state") or "UNKNOWN")
                f_draft = bool(fork_live.get("isDraft"))
                f_mergeable = fork_live.get("mergeable")
                f_threads = int(fork_live.get("unresolvedThreadCount") or 0)
                f_base = str(fork_live.get("baseRefName") or "")

                expected_base: str | None = None
                parents = item_parents(item)
                if len(parents) == 1:
                    par_item = by_key.get(parents[0])
                    if par_item and par_item.get("branch"):
                        expected_base = str(par_item["branch"])
                elif not parents:
                    raw_base = str(pr_meta.get("base") or "main")
                    expected_base = raw_base.split("/", 1)[1] if raw_base.startswith("origin/") else raw_base

                if f_checks["failed"] > 0:
                    counts["ci_failed"] += 1
                    issues_found.append(f"fork CI failed ({f_checks['failed']})")
                if f_mergeable == "CONFLICTING":
                    counts["conflicts"] += 1
                    issues_found.append("fork conflict")
                if f_threads > 0:
                    counts["unresolved_threads"] += 1
                    issues_found.append(f"{f_threads} unresolved thread(s)")
                if expected_base and f_base and f_base != expected_base and f_state == "OPEN":
                    counts["base_drift"] += 1
                    issues_found.append(f"base={f_base} (expected {expected_base})")

                fork_info = {
                    "number": fp,
                    "url": fork_live.get("url") or _fork_pr_url(pr_meta, fp),
                    "state": f_state,
                    "is_draft": f_draft,
                    "mergeable": f_mergeable,
                    "base": f_base,
                    "head": fork_live.get("headRefName") or "",
                    "unresolved_threads": f_threads,
                    "checks": f_checks,
                }

        up_info: dict[str, Any] | None = None
        if up is not None:
            if not up_live or up_live.get("kind") != "pull_request":
                counts["missing"] += 1
                issues_found.append(f"upstream PR #{up} not found")
                up_info = {"number": up, "state": "NOT_FOUND"}
            else:
                u_checks = _summarize_pr_checks(up_live)
                u_state = str(up_live.get("state") or "UNKNOWN")
                u_mergeable = up_live.get("mergeable")
                u_threads = int(up_live.get("unresolvedThreadCount") or 0)
                if u_state == "MERGED":
                    counts["merged_upstream"] += 1
                    issues_found.append(f"upstream #{up} MERGED")
                    key_arg = str(fp) if fp is not None else str(item.get("commit", ""))
                    actions.append(f"refl-wb queue mark-merged {key_arg} --upstream-pr {up}")
                else:
                    if u_checks["failed"] > 0:
                        counts["ci_failed"] += 1
                        issues_found.append(f"upstream CI failed ({u_checks['failed']})")
                    if u_mergeable == "CONFLICTING":
                        counts["conflicts"] += 1
                        issues_found.append("upstream conflict")
                    if u_threads > 0:
                        counts["unresolved_threads"] += 1
                        issues_found.append(f"upstream {u_threads} unresolved thread(s)")
                up_info = {
                    "number": up,
                    "url": up_live.get("url") or f"https://github.com/{upstream_repo}/pull/{up}",
                    "state": u_state,
                    "is_draft": bool(up_live.get("isDraft")),
                    "mergeable": u_mergeable,
                    "review_decision": up_live.get("reviewDecision"),
                    "unresolved_threads": u_threads,
                    "checks": u_checks,
                }

        if not issues_found:
            counts["green"] += 1

        rows.append(
            {
                "rank": rank,
                "key": item_key_label(item_key(item)),
                "branch": item.get("branch") or "",
                "title": item.get("title") or "",
                "score": item["score"]["total"],
                "fork_pr": fork_info,
                "upstream_pr": up_info,
                "problems": issues_found,
                "actions": actions,
            }
        )

    return {
        "fork_repo": fork_repo,
        "upstream_repo": upstream_repo,
        "summary": counts,
        "items": rows,
    }


def _fmt_checks_badge(checks: dict[str, Any]) -> str:
    if not checks or checks.get("total", 0) == 0:
        return "-"
    parts: list[str] = []
    if checks.get("failed", 0):
        parts.append(f"{checks['failed']}F")
    if checks.get("pending", 0):
        parts.append(f"{checks['pending']}P")
    if checks.get("cancelled", 0):
        parts.append(f"{checks['cancelled']}C")
    if checks.get("passed", 0):
        parts.append(f"{checks['passed']}ok")
    return "/".join(parts) or "-"


def format_queue_status(report: dict[str, Any], *, problems_only: bool = False) -> str:
    """Format `fetch_queue_status()` output as a concise terminal table."""
    s = report["summary"]
    lines = [
        f"Queue Live Status ({report['fork_repo']} -> {report['upstream_repo']})",
        (
            f"Summary: {s['total']} queued | {s['green']} green | "
            f"{s['merged_upstream']} merged-upstream | {s['ci_failed']} CI-fail | "
            f"{s['conflicts']} conflict | {s['unresolved_threads']} threads | "
            f"{s['base_drift']} base-drift"
        ),
        "",
        f"{'RANK':<5} {'KEY':<8} {'FORK':<18} {'UPSTREAM':<18} {'CI':<12} {'NOTES'}",
        "-" * 92,
    ]
    shown = 0
    for row in report["items"]:
        if problems_only and not row["problems"]:
            continue
        shown += 1
        f = row["fork_pr"]
        u = row["upstream_pr"]
        if f:
            f_st = f"{f['state']}{'*' if f.get('is_draft') else ''}"
            fork_col = f"#{f['number']} {f_st}"
            ci_col = _fmt_checks_badge(f.get("checks") or {})
        else:
            fork_col = "-"
            ci_col = "-"
        if u:
            up_col = f"#{u['number']} {u['state']}"
            if u.get("checks", {}).get("failed"):
                ci_col = f"{ci_col} u:{_fmt_checks_badge(u['checks'])}"
        else:
            up_col = "-"
        notes = "; ".join(row["problems"]) if row["problems"] else "ok"
        lines.append(
            f"{row['rank']:<5} {row['key']:<8} {fork_col:<18} {up_col:<18} {ci_col:<12} {notes}"
        )

    if shown == 0:
        lines.append("(no items matching filter)")

    actions = [a for row in report["items"] for a in row["actions"]]
    if actions:
        lines.append("")
        lines.append("Recommended actions:")
        for act in actions:
            lines.append(f"  {act}")

    return "\n".join(lines) + "\n"
