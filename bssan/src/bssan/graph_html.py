#!/usr/bin/env python3
"""
Standalone Interactive HTML5 <canvas> Header-Poison Graph Explorer for BSSan.

Zero external dependencies; zero imports from workbench/harness code.
Extracts the full multi-hop `#include` DAG via parallel `clang++ -H -E -P`
(or ingests saved BSSan Pass 1 JSON), builds Before vs After diff payloads
with blast-radius & poison-sink analytics, and renders a self-contained
HTML5 `<canvas>` explorer with sink-specific paths and a full dependency view.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import fnmatch
import html
import io
import json
import math
import os
import re
import signal
import statistics
import subprocess
import sys
import tarfile
import tempfile
from collections import Counter, defaultdict, deque
from pathlib import Path
from typing import Any, Iterable, Sequence

if __package__:
    from .palette import PALETTE_CSS, THEME_SELECT
    from .report_html import REPLAY_CSS, REPLAY_JS, replay_notice
else:  # Running graph_html.py directly
    from palette import PALETTE_CSS, THEME_SELECT
    from report_html import REPLAY_CSS, REPLAY_JS, replay_notice

SCHEMA_VERSION = 1
DEFAULT_TIMEOUT_S = 60.0

SIMD_INTRINSIC_HEADERS: tuple[str, ...] = (
    "immintrin.h",
    "x86intrin.h",
    "emmintrin.h",
    "xmmintrin.h",
    "avxintrin.h",
    "arm_neon.h",
    "arm_sve.h",
)

DEFAULT_BANNED_HEADERS: tuple[str, ...] = (
    "iostream",
    "istream",
    "ostream",
    "fstream",
    "sstream",
    "iomanip",
    "locale",
    "regex",
    "ranges",
    "format",
    "print",
    "thread",
    "mutex",
    "shared_mutex",
    "condition_variable",
    "future",
    "filesystem",
    "random",
    "valarray",
    "complex",
    "codecvt",
    "syncstream",
    "spanstream",
    *SIMD_INTRINSIC_HEADERS,
)

STRICT_EXTRA_BANNED: tuple[str, ...] = (
    "functional",
    "algorithm",
    "chrono",
    "tuple",
    "stdexcept",
    "map",
    "set",
    "unordered_map",
    "unordered_set",
)

HEADER_EXTS: frozenset[str] = frozenset({".h", ".hpp", ".hh", ".hxx", ".h++"})
PRUNED_WALK_DIRS: frozenset[str] = frozenset(
    {
        ".git",
        ".work",
        "build",
        "out",
        "dist",
        "_deps",
        "CMakeFiles",
        "vcpkg_installed",
        "node_modules",
        "__pycache__",
        ".venv",
        ".cache",
    }
)
INTERNAL_DIR_SEGMENTS: frozenset[str] = frozenset(
    {
        "internal",
        "detail",
        "details",
        "impl",
        "private",
        "thirdparty",
        "third_party",
        "parsing",
        "vendor",
    }
)

STATUS_CLEAN = "clean"
STATUS_ELIMINATED = "eliminated"
STATUS_REMAINING = "remaining"
STATUS_ADDED = "added"

_STATUS_CODE: dict[str, int] = {
    STATUS_CLEAN: 0,
    STATUS_ELIMINATED: 1,
    STATUS_REMAINING: 2,
    STATUS_ADDED: 3,
}

H_LINE_RE = re.compile(r"^(\.+)\s+(.+)$")
STDLIB_HEADER_RE = re.compile(
    r"(?:^|/)(?:include/c\+\+/[^/]+|include/c\+\+/v\d+)/([A-Za-z0-9_]+)$"
)


# =============================================================================
# Path, Stdlib & Node Classification Helpers
# =============================================================================


def is_system_path(norm_path: str, user_roots: Sequence[str]) -> bool:
    """Return True if a normalized filesystem path is outside project roots."""
    for root in user_roots:
        if norm_path.startswith(root + "/") or norm_path == root:
            return False
    return (
        norm_path.startswith("/usr/")
        or norm_path.startswith("/opt/")
        or norm_path.startswith("/lib/")
        or "/include/c++/" in norm_path
        or "/lib/clang/" in norm_path
        or "/lib/gcc/" in norm_path
        or "/Library/Developer/" in norm_path
    )


def extract_banned_match(norm_path: str, banned_set: set[str]) -> str | None:
    """Match a system header path against banned stdlib / SIMD header names."""
    m = STDLIB_HEADER_RE.search(norm_path)
    if m and m.group(1) in banned_set:
        return m.group(1)
    base = os.path.basename(norm_path)
    if base in banned_set and "/" in norm_path and "." in base:
        return base
    return None


def is_toplevel_stdlib_path(norm_path: str) -> bool:
    """Return True if a system path is a top-level C++ stdlib header (not bits/*)."""
    return STDLIB_HEADER_RE.search(norm_path) is not None


def display_system_header(norm_path: str) -> str:
    """Render a normalized system header path cleanly as `<name>`."""
    m = STDLIB_HEADER_RE.search(norm_path)
    if m:
        return f"<{m.group(1)}>"
    return f"<{os.path.basename(norm_path)}>"


def rel_display(path: Path, roots: Sequence[Path]) -> str:
    """Render path relative to the first matching root (POSIX slashes)."""
    try:
        rp = path.resolve()
    except OSError:
        rp = path
    for root in roots:
        try:
            return rp.relative_to(root.resolve()).as_posix()
        except ValueError:
            continue
    return rp.as_posix()


def is_system_node_id(node_id: str) -> bool:
    return len(node_id) >= 3 and node_id.startswith("<") and node_id.endswith(">")


def strip_angle_brackets(node_id: str) -> str:
    if is_system_node_id(node_id):
        return node_id[1:-1]
    return node_id


def classify_node_kind(node_id: str, banned_set: set[str]) -> str:
    """Classify a node as `public`, `internal`, `stdlib`, or `banned`."""
    if is_system_node_id(node_id):
        inner = strip_angle_brackets(node_id)
        return "banned" if inner in banned_set else "stdlib"
    parts = [p.lower() for p in node_id.split("/")[:-1]]
    if any(seg in INTERNAL_DIR_SEGMENTS for seg in parts):
        return "internal"
    return "public"


def classify_node_group(node_id: str) -> str:
    """Assign a top-level folder group (`rfl`, `rfl/parsing`, `rfl/internal`, `stdlib`, ...)."""
    if is_system_node_id(node_id):
        return "stdlib"
    parts = node_id.split("/")
    if len(parts) >= 3:
        return f"{parts[0]}/{parts[1]}"
    if len(parts) == 2:
        return parts[0]
    stem = Path(node_id).stem
    return stem or "root"


def _walk_headers_pruned(root: Path) -> list[Path]:
    out: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in PRUNED_WALK_DIRS)
        dp = Path(dirpath)
        for fn in sorted(filenames):
            p = dp / fn
            if p.suffix.lower() in HEADER_EXTS:
                out.append(p)
    return out


def collect_headers(
    header_root: Path,
    *,
    explicit_headers: Sequence[str] | None = None,
    excludes: Sequence[str] | None = None,
) -> list[Path]:
    """Collect project headers under `header_root`, applying glob exclusions."""
    hr = header_root.resolve()
    excl = list(excludes or ())
    found: list[Path] = []
    seen: set[Path] = set()

    def add_if_ok(p: Path) -> None:
        rp = p.resolve()
        if not rp.is_file() or rp in seen:
            return
        try:
            rel = rp.relative_to(hr).as_posix()
        except ValueError:
            rel = rp.as_posix()
        for pat in excl:
            if fnmatch.fnmatch(rel, pat) or fnmatch.fnmatch(rp.name, pat):
                return
        seen.add(rp)
        found.append(rp)

    if explicit_headers:
        for item in explicit_headers:
            p = Path(item)
            if not p.is_absolute():
                cand = hr / item
                if cand.exists():
                    p = cand
            if p.is_file():
                add_if_ok(p)
            elif p.is_dir():
                for sub in _walk_headers_pruned(p):
                    add_if_ok(sub)
            else:
                for match in sorted(hr.glob(item)):
                    if match.is_file():
                        add_if_ok(match)
    else:
        for p in _walk_headers_pruned(hr):
            add_if_ok(p)

    return sorted(found)


# =============================================================================
# Process-Group-Guarded Subprocess & Read-Only Git Export
# =============================================================================


def _kill_process_group(proc: subprocess.Popen[Any]) -> None:
    if os.name != "nt":
        try:
            pgid = os.getpgid(proc.pid)
        except OSError:
            pgid = proc.pid
        for sig, pause in ((signal.SIGTERM, 0.15), (signal.SIGKILL, 0.0)):
            try:
                os.killpg(pgid, sig)
            except (ProcessLookupError, PermissionError, OSError):
                pass
            if pause > 0:
                try:
                    proc.wait(timeout=pause)
                    return
                except subprocess.TimeoutExpired:
                    pass
    else:
        try:
            proc.kill()
        except OSError:
            pass


def _run_subprocess(
    cmd: list[str],
    *,
    input_text: str | None = None,
    timeout_s: float | None = DEFAULT_TIMEOUT_S,
) -> tuple[int, str, str, bool]:
    eff_timeout = float(timeout_s) if (timeout_s is not None and float(timeout_s) > 0.0) else None
    popen_kwargs: dict[str, Any] = {
        "stdin": subprocess.PIPE if input_text is not None else subprocess.DEVNULL,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
    }
    if os.name != "nt":
        popen_kwargs["start_new_session"] = True
    proc = subprocess.Popen(cmd, **popen_kwargs)
    try:
        out, err = proc.communicate(input=input_text, timeout=eff_timeout)
        return proc.returncode, out or "", err or "", False
    except subprocess.TimeoutExpired:
        _kill_process_group(proc)
        try:
            out, err = proc.communicate(timeout=2.0)
        except Exception:
            out, err = "", ""
        return 124, out or "", err or "", True


def _safe_extract_tar(tar: tarfile.TarFile, dest: Path) -> None:
    """Extract tar safely across Python 3.9+ without path traversal."""
    dest_resolved = dest.resolve()
    members = tar.getmembers()
    safe_members: list[tarfile.TarInfo] = []
    for m in members:
        if m.issym() or m.islnk() or m.isdev():
            continue
        target = (dest_resolved / m.name).resolve()
        if dest_resolved == target or dest_resolved in target.parents:
            safe_members.append(m)
    tar.extractall(dest_resolved, members=safe_members)


def export_git_ref_readonly(git_repo: Path, ref: str, dest_dir: Path) -> str:
    """Read-only `git archive` export of `ref` into `dest_dir`; returns resolved SHA."""
    repo_p = git_repo.resolve()
    git_flag = "--git-dir" if (repo_p.is_dir() and (repo_p / "HEAD").is_file()) else "-C"
    sha_proc = subprocess.run(
        ["git", git_flag, str(repo_p), "rev-parse", "--verify", f"{ref}^{{commit}}"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )
    if sha_proc.returncode != 0:
        raise RuntimeError(
            f"Failed to resolve git ref {ref!r} in {repo_p}: {sha_proc.stderr.strip()}"
        )
    sha = sha_proc.stdout.strip()
    arc = subprocess.run(
        ["git", git_flag, str(repo_p), "archive", "--format=tar", sha],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    if arc.returncode != 0:
        raise RuntimeError(
            f"git archive failed for {ref!r} in {repo_p}: {arc.stderr.decode('utf-8', 'replace').strip()}"
        )
    dest_dir.mkdir(parents=True, exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(arc.stdout), mode="r:") as tf:
        _safe_extract_tar(tf, dest_dir)
    return sha


# =============================================================================
# Full Multi-Hop Include Graph Extractor (`clang++ -H -E -P`)
# =============================================================================


def parse_clang_h_edges(
    stderr_text: str,
    *,
    display_roots: Sequence[Path],
    user_root_strs: Sequence[str],
    banned_set: set[str],
) -> tuple[set[tuple[str, str]], set[str], set[str]]:
    """
    Parse `clang++ -H` include tree output into ALL direct parent->child edges:
      - project -> project (every hop across the tree!)
      - project -> direct system header (`<iostream>`, `<string>`, ...)
      - top-level stdlib -> transitively included banned stdlib (`<sstream>` -> `<ostream>`)
        while suppressing internal compiler `bits/*.h` noise.

    Returns `(edges, discovered_project_nodes, discovered_system_nodes)`.
    """
    # Stack entries: (norm_path, is_sys, node_id, is_clean_std_anchor)
    stack: list[tuple[str, bool, str, bool]] = []
    edges: set[tuple[str, str]] = set()
    proj_nodes: set[str] = set()
    sys_nodes: set[str] = set()

    for line in stderr_text.splitlines():
        m = H_LINE_RE.match(line)
        if not m:
            continue
        depth = len(m.group(1))
        inc_path = os.path.normpath(m.group(2).strip())
        while len(stack) >= depth:
            stack.pop()

        is_sys = is_system_path(inc_path, user_root_strs)
        if is_sys:
            banned_name = extract_banned_match(inc_path, banned_set)
            if banned_name is not None:
                node_id = f"<{banned_name}>"
                is_std_anchor = True
            else:
                node_id = display_system_header(inc_path)
                is_std_anchor = is_toplevel_stdlib_path(inc_path)
        else:
            node_id = rel_display(Path(inc_path), display_roots)
            is_std_anchor = False
            proj_nodes.add(node_id)

        parent = stack[-1] if stack else None
        stack.append((inc_path, is_sys, node_id, is_std_anchor))

        if parent is None:
            continue

        _p_path, p_is_sys, p_id, _p_anchor = parent
        if not p_is_sys and not is_sys:
            if p_id != node_id:
                edges.add((p_id, node_id))
        elif not p_is_sys and is_sys:
            # Project header directly includes a system header: mark it as a clean anchor too
            stack[-1] = (inc_path, True, node_id, True)
            sys_nodes.add(node_id)
            edges.add((p_id, node_id))
        elif p_is_sys and is_sys:
            # Inside system headers: record banned stdlib sinks reached from top-level stdlib anchors
            banned_name = extract_banned_match(inc_path, banned_set)
            if banned_name is not None:
                b_id = f"<{banned_name}>"
                sys_nodes.add(b_id)
                # Link from the nearest clean stdlib anchor on the stack
                for anc in reversed(stack[:-1]):
                    _ap, a_is_sys, a_id, a_anchor = anc
                    if not a_is_sys:
                        edges.add((a_id, b_id))
                        break
                    if a_anchor and a_id != b_id:
                        sys_nodes.add(a_id)
                        edges.add((a_id, b_id))
                        break

    return edges, proj_nodes, sys_nodes


def _scan_single_header_for_graph(
    header: Path,
    *,
    clang: str,
    common_flags: list[str],
    display_roots: Sequence[Path],
    user_root_strs: Sequence[str],
    banned_set: set[str],
    timeout_s: float | None,
) -> dict[str, Any]:
    rel = rel_display(header, display_roots)
    try:
        raw_text = header.read_text(encoding="utf-8", errors="replace")
        raw_loc = raw_text.count("\n") + (1 if raw_text and not raw_text.endswith("\n") else 0)
    except OSError:
        raw_loc = 0

    cmd = [clang, "-x", "c++", *common_flags, "-H", "-E", "-P", "-"]
    rc, stdout, stderr, timed_out = _run_subprocess(
        cmd,
        input_text=f'#include "{header}"\n',
        timeout_s=timeout_s,
    )
    edges, proj_nodes, sys_nodes = parse_clang_h_edges(
        stderr,
        display_roots=display_roots,
        user_root_strs=user_root_strs,
        banned_set=banned_set,
    )
    pp_loc = sum(1 for ln in stdout.splitlines() if ln.strip())
    ok = (not timed_out) and (rc == 0)
    err_msg = ""
    if not ok:
        err_lines = [ln for ln in stderr.splitlines() if not H_LINE_RE.match(ln) and ln.strip()]
        err_msg = "\n".join(err_lines[:4])

    return {
        "header": rel,
        "ok": ok,
        "timed_out": timed_out,
        "error": err_msg,
        "raw_loc": raw_loc,
        "pp_loc": pp_loc,
        "edges": edges,
        "proj_nodes": proj_nodes,
        "sys_nodes": sys_nodes,
    }


def _compute_graph_metrics(
    node_meta: dict[str, dict[str, Any]],
    edges: set[tuple[str, str]],
    banned_set: set[str],
    *,
    label: str = "",
    scanned_count: int = 0,
    preprocess_failures: int = 0,
) -> dict[str, Any]:
    """
    Compute full DAG analytics for a single snapshot graph:
      - `kind`, `group`, `in_deg`, `out_deg`, `depth` (min-hop from public entrypoints),
      - `topo_depth` (layering depth), `blast_radius` (transitive project importers),
      - `poison_sinks` (all reachable banned stdlib headers).
    """
    all_nodes: set[str] = set(node_meta.keys())
    clean_edges: set[tuple[str, str]] = set()
    for u, v in edges:
        if u == v:
            continue
        all_nodes.add(u)
        all_nodes.add(v)
        clean_edges.add((u, v))

    out_adj: dict[str, set[str]] = defaultdict(set)
    in_adj: dict[str, set[str]] = defaultdict(set)
    for u, v in clean_edges:
        out_adj[u].add(v)
        in_adj[v].add(u)

    kinds: dict[str, str] = {}
    groups: dict[str, str] = {}
    project_nodes: set[str] = set()
    banned_nodes: set[str] = set()
    stdlib_nodes: set[str] = set()

    for nid in all_nodes:
        k = classify_node_kind(nid, banned_set)
        kinds[nid] = k
        groups[nid] = classify_node_group(nid)
        if k == "banned":
            banned_nodes.add(nid)
        elif k == "stdlib":
            stdlib_nodes.add(nid)
        else:
            project_nodes.add(nid)

    # 1. Direct project importers (`in_deg`)
    in_deg: dict[str, int] = {
        nid: sum(1 for u in in_adj.get(nid, ()) if u in project_nodes)
        for nid in all_nodes
    }

    # 2. Min-hop `depth` from public entrypoints (in_deg == 0 project headers)
    entrypoints = sorted(nid for nid in project_nodes if in_deg[nid] == 0)
    if not entrypoints:
        entrypoints = sorted(nid for nid in project_nodes if kinds[nid] == "public")
    if not entrypoints:
        entrypoints = sorted(project_nodes)

    depth: dict[str, int] = {}
    q: deque[str] = deque()
    for ep in entrypoints:
        depth[ep] = 0
        q.append(ep)
    while q:
        u = q.popleft()
        du = depth[u]
        for v in out_adj.get(u, ()):
            if v in project_nodes and v not in depth:
                depth[v] = du + 1
                q.append(v)

    # Handle any isolated cycles in project headers
    for nid in sorted(project_nodes):
        if nid not in depth:
            depth[nid] = 0
            q.append(nid)
            while q:
                u = q.popleft()
                du = depth[u]
                for v in out_adj.get(u, ()):
                    if v in project_nodes and v not in depth:
                        depth[v] = du + 1
                        q.append(v)

    max_proj_depth = max((depth[n] for n in project_nodes), default=0)
    for nid in stdlib_nodes:
        depth[nid] = max_proj_depth + 1
    for nid in banned_nodes:
        depth[nid] = max_proj_depth + 2

    # 3. Transitive `blast_radius` (count of other project headers that can reach `v`)
    blast_radius: dict[str, int] = {}
    for v in all_nodes:
        visited: set[str] = {v}
        bq: deque[str] = deque([v])
        proj_count = 0
        while bq:
            cur = bq.popleft()
            for u in in_adj.get(cur, ()):
                if u not in visited:
                    visited.add(u)
                    if u in project_nodes:
                        proj_count += 1
                    bq.append(u)
        blast_radius[v] = proj_count

    # 4. Transitive `poison_sinks` (all banned stdlib headers reachable from each node)
    poison_map: dict[str, set[str]] = defaultdict(set)
    for b in banned_nodes:
        visited_b: set[str] = {b}
        pq: deque[str] = deque([b])
        poison_map[b].add(b)
        while pq:
            cur = pq.popleft()
            for u in in_adj.get(cur, ()):
                if u not in visited_b:
                    visited_b.add(u)
                    poison_map[u].add(b)
                    pq.append(u)

    nodes_out: dict[str, dict[str, Any]] = {}
    proj_pp_locs: list[int] = []
    for nid in sorted(all_nodes):
        meta = node_meta.get(nid) or {}
        pp_loc = int(meta.get("pp_loc") or 0) if nid in project_nodes else 0
        raw_loc = int(meta.get("raw_loc") or 0) if nid in project_nodes else 0
        if nid in project_nodes and pp_loc > 0:
            proj_pp_locs.append(pp_loc)
        sinks = sorted(poison_map.get(nid, ()))
        nodes_out[nid] = {
            "id": nid,
            "kind": kinds[nid],
            "group": groups[nid],
            "pp_loc": pp_loc,
            "raw_loc": raw_loc,
            "depth": depth[nid],
            "in_deg": in_deg[nid],
            "out_deg": len(out_adj.get(nid, ())),
            "blast_radius": blast_radius[nid],
            "poison_sinks": sinks,
        }

    edges_sorted = sorted(clean_edges)
    poisoned_proj = sum(
        1 for nid in project_nodes if nodes_out[nid]["poison_sinks"]
    )
    active_banned = sum(
        1 for nid in banned_nodes if nodes_out[nid]["blast_radius"] > 0
    )

    return {
        "schema_version": SCHEMA_VERSION,
        "label": label,
        "banned_list": sorted(banned_set),
        "nodes": nodes_out,
        "edges": edges_sorted,
        "stats": {
            "project_headers": len(project_nodes),
            "scanned_headers": scanned_count or len(project_nodes),
            "preprocess_failures": preprocess_failures,
            "stdlib_headers": len(stdlib_nodes),
            "banned_sinks": active_banned,
            "total_nodes": len(nodes_out),
            "total_edges": len(edges_sorted),
            "poisoned_headers": poisoned_proj,
            "max_depth": max_proj_depth,
            "median_pp_loc": int(round(statistics.median(proj_pp_locs))) if proj_pp_locs else 0,
            "max_pp_loc": max(proj_pp_locs, default=0),
        },
    }


def extract_include_graph(
    header_root: Path,
    *,
    include_dirs: Sequence[Path] | None = None,
    excludes: Sequence[str] | None = None,
    explicit_headers: Sequence[str] | None = None,
    clang: str = "clang++",
    std: str = "c++20",
    defines: Sequence[str] | None = None,
    extra_flags: Sequence[str] | None = None,
    banned_headers: Iterable[str] | None = None,
    jobs: int = 0,
    timeout_s: float | None = DEFAULT_TIMEOUT_S,
    label: str = "",
) -> dict[str, Any]:
    """
    Extract the FULL multi-hop include graph directly via parallel `clang++ -H -E -P`.
    """
    hr = header_root.resolve()
    if (hr / "include").is_dir() and not explicit_headers:
        hr = (hr / "include").resolve()

    inc_dirs: list[Path] = [hr]
    for d in include_dirs or ():
        rd = Path(d).resolve()
        if rd not in inc_dirs:
            inc_dirs.append(rd)

    display_roots = [hr]
    user_root_strs = [os.path.normpath(str(p.resolve())) for p in inc_dirs]

    banned_set = set(banned_headers) if banned_headers is not None else set(DEFAULT_BANNED_HEADERS)
    headers = collect_headers(hr, explicit_headers=explicit_headers, excludes=excludes)

    common_flags = [f"-std={std}"]
    for d in inc_dirs:
        common_flags.append(f"-I{d}")
    for df in defines or ():
        common_flags.append(f"-D{df}")
    common_flags.extend(extra_flags or ())

    max_workers = jobs if jobs > 0 else max(1, min(16, (os.cpu_count() or 4)))
    node_meta: dict[str, dict[str, Any]] = {}
    all_edges: set[tuple[str, str]] = set()
    failures = 0

    with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as pool:
        futs = [
            pool.submit(
                _scan_single_header_for_graph,
                h,
                clang=clang,
                common_flags=common_flags,
                display_roots=display_roots,
                user_root_strs=user_root_strs,
                banned_set=banned_set,
                timeout_s=timeout_s,
            )
            for h in headers
        ]
        for fut in concurrent.futures.as_completed(futs):
            res = fut.result()
            rel = res["header"]
            if not res["ok"]:
                failures += 1
            node_meta[rel] = {
                "pp_loc": res["pp_loc"],
                "raw_loc": res["raw_loc"],
                "ok": res["ok"],
            }
            all_edges.update(res["edges"])
            for pn in res["proj_nodes"]:
                if pn not in node_meta:
                    cand = hr / pn
                    raw_loc = 0
                    if cand.is_file():
                        try:
                            txt = cand.read_text(encoding="utf-8", errors="replace")
                            raw_loc = txt.count("\n") + (1 if txt and not txt.endswith("\n") else 0)
                        except OSError:
                            raw_loc = 0
                    node_meta[pn] = {"pp_loc": 0, "raw_loc": raw_loc, "ok": True}
            for sn in res["sys_nodes"]:
                if sn not in node_meta:
                    node_meta[sn] = {"pp_loc": 0, "raw_loc": 0, "ok": True}

    return _compute_graph_metrics(
        node_meta,
        all_edges,
        banned_set,
        label=label or hr.name,
        scanned_count=len(headers),
        preprocess_failures=failures,
    )


def extract_include_graph_from_git_ref(
    git_repo: Path,
    ref: str,
    *,
    include_subdir: str = "include",
    extra_include_subdirs: Sequence[str] = (),
    excludes: Sequence[str] | None = None,
    explicit_headers: Sequence[str] | None = None,
    clang: str = "clang++",
    std: str = "c++20",
    defines: Sequence[str] | None = None,
    extra_flags: Sequence[str] | None = None,
    banned_headers: Iterable[str] | None = None,
    jobs: int = 0,
    timeout_s: float | None = DEFAULT_TIMEOUT_S,
    label: str | None = None,
) -> dict[str, Any]:
    """Export `ref` read-only via `git archive` into a TemporaryDirectory and extract its graph."""
    with tempfile.TemporaryDirectory(prefix="bssan-graph-") as tmp:
        tmp_path = Path(tmp)
        sha = export_git_ref_readonly(git_repo, ref, tmp_path)
        hr = (tmp_path / include_subdir) if include_subdir else tmp_path
        if not hr.is_dir():
            hr = tmp_path
        inc_dirs: list[Path] = [hr]
        for sub in extra_include_subdirs:
            cand = tmp_path / sub
            if cand.is_dir():
                inc_dirs.append(cand)
        graph = extract_include_graph(
            hr,
            include_dirs=inc_dirs,
            excludes=excludes,
            explicit_headers=explicit_headers,
            clang=clang,
            std=std,
            defines=defines,
            extra_flags=extra_flags,
            banned_headers=banned_headers,
            jobs=jobs,
            timeout_s=timeout_s,
            label=label or ref,
        )
        graph["git_ref"] = ref
        graph["git_sha"] = sha
        return graph


def graph_from_pass1_report(
    report: dict[str, Any],
    *,
    banned_headers: Iterable[str] | None = None,
    label: str = "",
) -> dict[str, Any]:
    """
    Build a multi-hop include graph from a saved BSSan Pass 1 JSON report.

    Accepts either a full scan JSON (`{"pass1": {"results": [...]}}`) or a direct
    Pass 1 dict (`{"results": [...]}`).
    """
    p1 = report.get("pass1") if isinstance(report.get("pass1"), dict) else report
    results = (
        p1.get("headers")
        if isinstance(p1.get("headers"), list)
        else (p1.get("results") or [])
    )
    if banned_headers is not None:
        banned_set = set(banned_headers)
    elif isinstance(p1.get("banned_list"), list) and p1["banned_list"]:
        banned_set = {str(x) for x in p1["banned_list"]}
    else:
        banned_set = set(DEFAULT_BANNED_HEADERS)

    node_meta: dict[str, dict[str, Any]] = {}
    edges: set[tuple[str, str]] = set()
    failures = 0

    for row in results:
        if not isinstance(row, dict) or not row.get("header"):
            continue
        hdr = str(row["header"])
        ok = bool(row.get("ok", True))
        if not ok:
            failures += 1
        node_meta[hdr] = {
            "pp_loc": int(row.get("pp_loc") or 0),
            "raw_loc": int(row.get("raw_loc") or 0),
            "ok": ok,
        }
        for dep in row.get("direct_project_includes") or ():
            ds = str(dep)
            if ds and ds != hdr:
                edges.add((hdr, ds))
        for sdep in row.get("direct_system_includes") or ():
            ss = str(sdep)
            if ss:
                if not is_system_node_id(ss):
                    ss = f"<{ss}>"
                edges.add((hdr, ss))
        # Also recover any multi-hop banned chain edges not already in direct lists
        banned_map = row.get("banned") or {}
        if isinstance(banned_map, dict):
            for _bname, chain in banned_map.items():
                if not isinstance(chain, list) or len(chain) < 2:
                    continue
                for a, b in zip(chain, chain[1:]):
                    sa, sb = str(a), str(b)
                    if sa and sb and sa != sb:
                        edges.add((sa, sb))

    resolved_label = label or str(report.get("label") or report.get("target") or "")
    return _compute_graph_metrics(
        node_meta,
        edges,
        banned_set,
        label=resolved_label,
        scanned_count=len(results),
        preprocess_failures=failures,
    )


# =============================================================================
# Before vs After Diff Payload Builder
# =============================================================================


def build_graph_payload(
    before_graph: dict[str, Any],
    after_graph: dict[str, Any] | None = None,
    *,
    before_label: str | None = None,
    after_label: str | None = None,
    title: str | None = None,
) -> dict[str, Any]:
    """
    Build the canonical graph payload (Diff mode when `after_graph` is supplied,
    or single-snapshot mode when `after_graph is None`).

    Every node carries:
      id, kind, group, pp_loc, raw_loc, depth, in_deg, blast_radius,
      poison_sinks, status, presence, before_blast, after_blast,
      before_pp, after_pp, before_sinks, after_sinks.

    Every edge carries:
      src, dst, status, presence, cut.
    """
    is_diff = after_graph is not None
    b_nodes: dict[str, dict[str, Any]] = before_graph.get("nodes") or {}
    a_nodes: dict[str, dict[str, Any]] = (after_graph or before_graph).get("nodes") or {}
    b_edges: set[tuple[str, str]] = {(str(u), str(v)) for u, v in (before_graph.get("edges") or ())}
    a_edges: set[tuple[str, str]] = (
        {(str(u), str(v)) for u, v in (after_graph.get("edges") or ())}
        if is_diff
        else set(b_edges)
    )

    b_lbl = before_label or str(before_graph.get("label") or "Before")
    a_lbl = (
        after_label or str(after_graph.get("label") or "After")
        if is_diff
        else b_lbl
    )
    resolved_title = title or (
        f"Header Poison Graph — {b_lbl} → {a_lbl}" if is_diff else f"Header Poison Graph — {b_lbl}"
    )

    all_node_ids = sorted(set(b_nodes.keys()) | set(a_nodes.keys()))

    def _is_poisoned(node: dict[str, Any] | None) -> bool:
        if not node:
            return False
        if node.get("kind") == "banned":
            return int(node.get("blast_radius") or 0) > 0
        return bool(node.get("poison_sinks"))

    nodes_payload: list[dict[str, Any]] = []
    node_status_map: dict[str, str] = {}
    groups_counter: Counter[str] = Counter()

    for nid in all_node_ids:
        bn = b_nodes.get(nid)
        an = a_nodes.get(nid)
        in_b = bn is not None
        in_a = an is not None
        pres = (1 if in_b else 0) | (2 if in_a else 0)

        b_pois = _is_poisoned(bn)
        a_pois = _is_poisoned(an)

        if is_diff:
            if b_pois and not a_pois:
                status = STATUS_ELIMINATED
            elif a_pois and not b_pois:
                status = STATUS_ADDED
            elif b_pois and a_pois:
                status = STATUS_REMAINING
            else:
                status = STATUS_CLEAN
        else:
            status = STATUS_REMAINING if b_pois else STATUS_CLEAN

        primary = an if an is not None else bn
        assert primary is not None
        kind = str(primary["kind"])
        group = str(primary["group"])
        groups_counter[group] += 1

        b_blast = int(bn["blast_radius"]) if bn is not None else 0
        a_blast = int(an["blast_radius"]) if an is not None else 0
        b_pp = int(bn["pp_loc"]) if bn is not None else 0
        a_pp = int(an["pp_loc"]) if an is not None else 0
        b_raw = int(bn["raw_loc"]) if bn is not None else 0
        a_raw = int(an["raw_loc"]) if an is not None else 0
        b_sinks = list(bn.get("poison_sinks") or []) if bn is not None else []
        a_sinks = list(an.get("poison_sinks") or []) if an is not None else []
        b_depth = int(bn["depth"]) if bn is not None else int(an["depth"])
        a_depth = int(an["depth"]) if an is not None else b_depth
        b_indeg = int(bn["in_deg"]) if bn is not None else 0
        a_indeg = int(an["in_deg"]) if an is not None else 0

        # Active display depth prefers before/after min for stability, preserving rightmost banned column
        if kind == "banned":
            eff_depth = max(b_depth, a_depth)
        elif kind == "stdlib":
            eff_depth = max(b_depth, a_depth)
        else:
            eff_depth = a_depth if in_a else b_depth

        eff_sinks = sorted(set(a_sinks) if (is_diff and a_sinks) else set(b_sinks) | set(a_sinks))
        if is_diff and status == STATUS_CLEAN:
            eff_sinks = []

        rec = {
            "id": nid,
            "kind": kind,
            "group": group,
            "pp_loc": a_pp if in_a else b_pp,
            "raw_loc": a_raw if in_a else b_raw,
            "depth": eff_depth,
            "in_deg": a_indeg if in_a else b_indeg,
            "blast_radius": max(b_blast, a_blast) if is_diff else b_blast,
            "poison_sinks": eff_sinks,
            "status": status,
            "presence": pres,
            "before_blast": b_blast,
            "after_blast": a_blast,
            "before_pp": b_pp,
            "after_pp": a_pp,
            "before_indeg": b_indeg,
            "after_indeg": a_indeg,
            "before_sinks": b_sinks,
            "after_sinks": a_sinks,
        }
        nodes_payload.append(rec)
        node_status_map[nid] = status

    # Build diff edges
    all_edges = sorted(b_edges | a_edges)
    edges_payload: list[dict[str, Any]] = []
    for u, v in all_edges:
        in_b = (u, v) in b_edges
        in_a = (u, v) in a_edges
        pres = (1 if in_b else 0) | (2 if in_a else 0)

        v_b_pois = _is_poisoned(b_nodes.get(v))
        v_a_pois = _is_poisoned(a_nodes.get(v))

        b_carries = in_b and v_b_pois
        a_carries = in_a and v_a_pois

        if is_diff:
            if b_carries and not a_carries:
                estatus = STATUS_ELIMINATED
            elif a_carries and not b_carries:
                estatus = STATUS_ADDED
            elif b_carries and a_carries:
                estatus = STATUS_REMAINING
            else:
                estatus = STATUS_CLEAN
        else:
            estatus = STATUS_REMAINING if b_carries else STATUS_CLEAN

        edges_payload.append(
            {
                "src": u,
                "dst": v,
                "status": estatus,
                "presence": pres,
                "cut": bool(is_diff and in_b and not in_a),
            }
        )

    # Normalize stdlib / banned column depths so they always sit cleanly at rightmost columns
    max_proj_depth = max(
        (n["depth"] for n in nodes_payload if n["kind"] in ("public", "internal")),
        default=0,
    )
    for n in nodes_payload:
        if n["kind"] == "stdlib":
            n["depth"] = max_proj_depth + 1
        elif n["kind"] == "banned":
            n["depth"] = max_proj_depth + 2

    b_stats = before_graph.get("stats") or {}
    a_stats = (after_graph or before_graph).get("stats") or {}

    eliminated_nodes = sum(
        1 for n in nodes_payload
        if n["status"] == STATUS_ELIMINATED and n["kind"] in ("public", "internal")
    )
    shed_sink_headers = sum(
        1 for n in nodes_payload
        if n["kind"] in ("public", "internal")
        and bool(set(n["before_sinks"]) - set(n["after_sinks"]))
    )
    eliminated_sinks = sum(
        1 for n in nodes_payload
        if n["status"] == STATUS_ELIMINATED and n["kind"] == "banned"
    )
    remaining_proj = sum(
        1 for n in nodes_payload
        if n["status"] == STATUS_REMAINING and n["kind"] in ("public", "internal")
    )
    added_proj = sum(
        1 for n in nodes_payload
        if n["status"] == STATUS_ADDED and n["kind"] in ("public", "internal")
    )
    severed_poison_edges = sum(
        1 for e in edges_payload if e["status"] == STATUS_ELIMINATED and e["cut"]
    )

    return {
        "schema_version": SCHEMA_VERSION,
        "mode": "diff" if is_diff else "single",
        "title": resolved_title,
        "before_label": b_lbl,
        "after_label": a_lbl,
        "before_sha": before_graph.get("git_sha", ""),
        "after_sha": (after_graph or {}).get("git_sha", ""),
        "summary": {
            "before_headers": int(b_stats.get("project_headers") or 0),
            "after_headers": int(a_stats.get("project_headers") or 0),
            "before_edges": int(b_stats.get("total_edges") or len(b_edges)),
            "after_edges": int(a_stats.get("total_edges") or len(a_edges)),
            "union_nodes": len(nodes_payload),
            "union_edges": len(edges_payload),
            "before_poisoned": int(b_stats.get("poisoned_headers") or 0),
            "after_poisoned": int(a_stats.get("poisoned_headers") or 0),
            "eliminated_headers": eliminated_nodes,
            "shed_sink_headers": shed_sink_headers,
            "eliminated_sinks": eliminated_sinks,
            "remaining_poisoned": remaining_proj,
            "added_poisoned": added_proj,
            "severed_poison_edges": severed_poison_edges,
            "before_median_pp": int(b_stats.get("median_pp_loc") or 0),
            "after_median_pp": int(a_stats.get("median_pp_loc") or 0),
            "max_proj_depth": max_proj_depth,
        },
        "groups": [g for g, _cnt in groups_counter.most_common()],
        "nodes": nodes_payload,
        "edges": edges_payload,
    }


# =============================================================================
# Compact Wire Format + Self-Contained HTML5 <canvas> Explorer
# =============================================================================

_KIND_CODE: dict[str, int] = {
    "public": 0,
    "internal": 1,
    "stdlib": 2,
    "banned": 3,
}


def encode_compact_wire_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """
    Compress `build_graph_payload()` output into a lean integer-indexed JSON object
    so ~500 nodes + ~2,500 edges serialize in ~40–65 KB.
    """
    nodes = payload.get("nodes") or []
    edges = payload.get("edges") or []
    id_to_idx = {n["id"]: i for i, n in enumerate(nodes)}

    groups: list[str] = []
    grp_idx: dict[str, int] = {}
    for n in nodes:
        g = n["group"]
        if g not in grp_idx:
            grp_idx[g] = len(groups)
            groups.append(g)

    sinks_table: list[str] = []
    sink_idx: dict[str, int] = {}

    def _encode_sinks(slist: Sequence[str]) -> list[int]:
        out: list[int] = []
        for s in slist:
            si = sink_idx.get(s)
            if si is None:
                si = len(sinks_table)
                sink_idx[s] = si
                sinks_table.append(s)
            out.append(si)
        return out

    # Compact node tuples:
    # [id, kindCode, groupIdx, depth, statusCode, pres, bBlast, aBlast, bPp, aPp, rawLoc, bInDeg, aInDeg, bSinksIdx[], aSinksIdx[]]
    compact_nodes = [
        [
            n["id"],
            _KIND_CODE.get(n["kind"], 1),
            grp_idx[n["group"]],
            int(n["depth"]),
            _STATUS_CODE.get(n["status"], 0),
            int(n.get("presence", 3)),
            int(n.get("before_blast", n.get("blast_radius", 0))),
            int(n.get("after_blast", n.get("blast_radius", 0))),
            int(n.get("before_pp", n.get("pp_loc", 0))),
            int(n.get("after_pp", n.get("pp_loc", 0))),
            int(n.get("raw_loc", 0)),
            int(n.get("before_indeg", n.get("in_deg", 0))),
            int(n.get("after_indeg", n.get("in_deg", 0))),
            _encode_sinks(n.get("before_sinks") or ()),
            _encode_sinks(n.get("after_sinks") or ()),
        ]
        for n in nodes
    ]

    # Compact edge tuples: [srcIdx, dstIdx, statusCode, presMask, cutFlag]
    compact_edges = [
        [
            id_to_idx[e["src"]],
            id_to_idx[e["dst"]],
            _STATUS_CODE.get(e["status"], 0),
            int(e.get("presence", 3)),
            1 if e.get("cut") else 0,
        ]
        for e in edges
        if e["src"] in id_to_idx and e["dst"] in id_to_idx
    ]

    return {
        "v": SCHEMA_VERSION,
        "m": payload.get("mode", "diff"),
        "t": payload.get("title", "Header Poison Graph"),
        "bl": payload.get("before_label", "Before"),
        "al": payload.get("after_label", "After"),
        "bs": payload.get("before_sha", "")[:10],
        "as": payload.get("after_sha", "")[:10],
        "s": payload.get("summary") or {},
        "g": groups,
        "k": sinks_table,
        "n": compact_nodes,
        "e": compact_edges,
    }


_HTML_CSS = """\
:root {
  --mono:var(--font-mono,"SFMono-Regular",Consolas,"Liberation Mono",monospace);
  --sans:var(--font-sans,-apple-system,BlinkMacSystemFont,"Segoe UI",Arial,sans-serif);
}
* {box-sizing:border-box}
html,body {margin: 0; padding: 0; color:var(--ink); font:13px var(--sans); font-variant-numeric:tabular-nums}
[hidden] {display:none!important}
#app {background:var(--sheet); height:762px; display:grid; grid-template-rows:auto minmax(0,1fr) auto var(--detail,308px)}
button,input,select {font:inherit; color:inherit; margin:0; border:0; background:transparent; min-width:0}
button,select {cursor:pointer; padding:0}
button:hover,select:hover {color:var(--blue); background:var(--tint)}
button:focus-visible,select:focus-visible,input:focus-visible {outline:2px solid var(--blue); outline-offset:-2px}
svg {width:16px; height:16px; vertical-align:middle; fill:none; stroke:currentColor; stroke-width:1.7; stroke-linecap:round; stroke-linejoin:round; flex:none}
.flex,header,.group,.legend,.trail,.row,.search,.heading,.stats {display:flex; align-items:center; gap:8px; min-width:0}
header {position:relative; height:48px; gap:14px; padding:0 12px}
h1,h2 {font-size:14px; margin:0}
.refs,.mono,.name,.trail button,.row b,.searchItem {font:12px var(--mono)}
.refs {font-size:11px; color:var(--soft)}
.clip,.name,.refs {overflow:hidden; text-overflow:ellipsis; white-space:nowrap; min-width:0}
#scope {gap:12px; min-width:0; flex:1}
#scope button {max-width:100%; gap:10px}
#scope strong {font:600 16px var(--mono); overflow:hidden; text-overflow:ellipsis}
#scope b {font-size:14px; white-space:nowrap}
#scope .refs {margin-left:10px}
.group,select,.search,#info {height:30px; color:var(--soft); font-size:12px}
.group {gap:0}
.group button {height:100%; padding:0 10px}
.group button[aria-pressed=true] {box-shadow:inset 0 -2px var(--blue); color:var(--blue); font-weight:600}
select {padding:0 3px; background:var(--sheet)}
#filter {width:102px}
#info {width:28px; font-size:19px; line-height:1}
#theme {border:1px solid var(--line); width:54%}
.search {padding:0 7px; width:clamp(125px,18vw,235px); color:var(--soft); gap:5px; background:var(--field)}
input {width:100%; height:100%; color:var(--ink)}
input::placeholder {color:var(--soft)}
kbd {font:12px var(--mono)}
#matches,#help,#tip {position:absolute; z-index:5; border:1px solid var(--line); background:var(--sheet);
  box-shadow:0 8px 26px #14285220; color:var(--ink); font-size:12px}
#matches {right:10px; top:44px; width:min(440px,92vw); max-height:330px; overflow:auto; padding:5px}
.searchItem,.neighbor {display:flex; width:100%; align-items:center; text-align:left; padding:7px; gap:8px}
.searchItem.active {background:var(--tint); color:var(--blue)}
.good {color:var(--green)}
.bad {color:var(--red)}
.muted,small {color:var(--soft); font:11px var(--sans)}
#zoom {gap:4px}
#zoom button {min-width:32px; border:1px solid var(--line)}
#help {top:44px; right:6px; width:min(360px,96%); line-height:1.55; padding:16px; max-height:650px; overflow:auto}
#help .flex {justify-content:space-between; margin-bottom:9px}
#help h1 {overflow-wrap:anywhere}
#help .refs {white-space:normal; overflow-wrap:anywhere; margin-bottom:10px}
#help p {margin:10px 0 0}
#field {position:relative; overflow:hidden; min-height:0; background:var(--field)}
canvas {position:absolute; width:100%; height:100%; touch-action:none; cursor:default}
#tip {pointer-events:none; padding:8px 10px; max-width:min(420px,96%); overflow-wrap:anywhere; line-height:1.6}
#empty {position:absolute; inset:0; display:grid; gap:12px; place-content:center; text-align:center; color:var(--soft); padding:16px}
.legend {padding:8px 0; display:grid; grid-template-columns:repeat(3,auto); gap:6px; font-size:11px; color:var(--soft); flex-wrap:wrap}
.legend span {display:flex; align-items:center; gap:5px}
.key:before {content:""; width:9px; height:9px; background:var(--link)}
.entry:before {background:var(--blue)}
.bridge:before {background:var(--amber); transform:rotate(45deg)}
.cured:before {background:var(--green)}
.added:before {background:var(--red)}
.cut:before {height:0; width:16px; border-top:2px dashed var(--green); background:none}
.push {margin-left:auto}
.trail {min-height:37px; gap:6px; border-top:1px solid var(--line); padding:5px 10px}
#paths {overflow:auto; scrollbar-width:thin; max-height:64px; flex:1}
.path {display:flex; gap:5px; align-items:center; flex-wrap:wrap; color:var(--soft); font-size:11px}
.path button {font-size:11px; padding:3px 4px; color:var(--ink); max-width:100%; overflow-wrap:anywhere}
.path button:hover,.path button.current {background:var(--tint); color:var(--blue)}
.path button:last-child {color:var(--amber); font-weight:bold}
.path button:last-child.good {color:var(--green)}
#detail {grid-row:4; min-height:0; display:flex; flex-direction:column}
.row,.heading {display:grid; grid-template-columns: minmax(110px,1fr) minmax(175px,2fr) minmax(150px,2fr) 50px; gap:20px; padding:0 12px}
.heading {min-height:31px; font-size:11px; color:var(--soft)}
.row {min-height:var(--row,25px); position:relative; cursor:pointer}
.row:hover {background:var(--field)}
.row.selected {background:var(--tint); box-shadow:inset 3px 0 var(--blue)}
.row button {text-align:left; height:100%}
.row button:hover,.neighbor:hover {text-decoration:underline}
.heading :last-child,.row button.bridges {text-align:right}
.row b {font-weight:600}
.row.selected .name {font-weight:600; color:var(--blue)}
.row .lead {font:12px var(--mono); color:var(--soft); display:flex; align-items:center; gap:6px}
.tag {font:600 10px var(--sans); padding:2px 4px; background:var(--mint); color:var(--green)}
.tag.bad {color:var(--red); background:var(--peach)}
.metric {display:flex; align-items:center; gap:8px; font:12px var(--mono)}
.bar {flex:1; height:5px; background:color-mix(in srgb,var(--link) 10%,transparent); display:flex; overflow:hidden}
.bar i {background:var(--blue)}
.bar i.good {background:var(--green)}
.bar i.bad {background:var(--red)}
.numbers {color:var(--soft); min-width:11ch; text-align:right; white-space:pre}
.numbers.single {min-width:4ch}
.numbers b:not(.good,.bad) {font-weight:400; color:var(--ink)}
#rows,.scroll {min-height:0; overflow:auto; scrollbar-width:thin}
#detail .empty {padding:18px 5px; color:var(--soft)}
.inspect {padding:9px 12px; gap:10px}
.inspect strong {font:600 13px var(--mono); overflow-wrap:anywhere}
.action {padding:5px 8px; border:1px solid var(--line); font-size:12px; white-space:nowrap}
.stats {padding:0 12px; flex-shrink:0; overflow:auto; max-height:72px; font-size:12px; flex-wrap:wrap; gap:5px 15px; padding-bottom:8px}
.stats b {margin-left:4px}
.lists {padding:0 12px; display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:15px; min-height:0; flex:1}
.lists section {display:flex; flex-direction:column; min-height:0}
h2 {font-size:12px; letter-spacing:0; border-bottom:1px solid var(--line); padding-bottom:3px}
.neighbor {font:12px var(--mono); padding:5px 3px}
.breakdown {padding:0 6px; display:flex; flex-direction:column; min-height:0}
.changeRow {display:grid; grid-template-columns:minmax(0,1.15fr) minmax(0,1fr) 85px; width:100%; align-items:center; text-align:left; gap:14px; padding:0 6px; min-height:var(--row); font:12px var(--mono)}
.changeRow > :last-child {text-align:right}
.changeRow .exclusive {color:var(--amber)}
.breakdown > .changeRow {font:600 12px var(--sans); color:var(--soft); border-bottom:1px solid var(--line)}
.changeRow:is(:hover,:focus-visible) .clip {white-space:normal; overflow-wrap:anywhere}
.breakdown > .muted {line-height:1.55}
.split {display:flex; margin-top:5px; gap:14px; align-items:center; font-size:12px}
.split i {flex:1; height:6px; background:var(--line); display:flex; overflow:hidden}
.split i span {background:var(--blue)}
.split i span:last-child {background:var(--purple)}
.split strong {color:var(--purple)}
.breakdown .bridgeRow {display:grid; grid-template-columns:minmax(0,1fr) repeat(2, minmax(78px,17%)); text-align:right; width:100%; align-items:center; gap:5px; padding:6px}
.bridgeRow > :first-child {text-align:left}
.bridgeRow b {color:var(--amber)}
.breakdown > .bridgeRow {font-size:12px; font-weight:600; border-bottom:1px solid var(--line); margin-top:5px}
.stats .neighbor {width:auto; padding:1px}
@media(min-width:1000px) {
  .row,.heading {grid-template-columns:1fr 2fr 2fr 66px; gap:36px; padding:0 16px}
  .row .name,.row .lead,.metric,.path button {font-size:13px}
  small,.muted,.heading {font-size:12px}
}
@media(min-width:801px) {
  #app {padding-inline:clamp(12px,2vw,40px)}
}
@media(max-width:999px) {
  #scope .refs {display:none}
}
@media(max-width:650px) {
  header {gap:5px; padding:0 5px}
  #scope button {gap:4px}
  #scope strong {font-size:13px}
  #scope b {font-size:12px}
  .group button {padding:0 6px}
  .search {width:30px; background:transparent; flex:none}
  .search:not(:focus-within) :is(input,kbd) {position:absolute; width:1px; opacity:0}
  .search:focus-within {position:absolute; inset:9px 6px auto; width:auto; background:var(--sheet); z-index:2}
  #matches {width:100%; right:0; top:35px}
  .row,.heading {grid-template-columns:minmax(0,1fr) minmax(0,1.6fr) 44px; gap:7px; padding:0 7px}
  .row .lead,.heading .lead {display:none}
  .row .name,.row b,.metric {font-size:11px}
  .metric {gap:3px}
  .inspect {flex-wrap:wrap}
  .inspect strong {width:100%}
  .neighbor {font-size:11px}
}
@media(max-width:510px) {
  header {height:auto; min-height:48px; flex-wrap:wrap; padding:6px; justify-content:space-between}
  #scope:not(:empty) {flex-basis:100%; padding-left:4px}
  .search:focus-within {height:auto; bottom:6px}
  #matches {top:100%}
}
"""


_GRAPH_MODEL_JS = r"""
  // Bit 1 is Before, bit 2 is After. Preserve these bits throughout traversal:
  // a union of includes can contain paths that never existed in either revision.
  function graphModel(data) {
    const nodes = data.n.map(([id, kind, , depth, status, mask, b, a, bp, ap, , bi, ai, bs, as]) => ({
      id,
      kind,
      depth,
      status,
      mask,
      blast: [0, b, a, Math.max(b, a)],
      pp: [0, bp, ap],
      degree: [0, bi, ai],
      sinks: [[], bs, as],
      shed: bs.some((k) => !as.includes(k)),
      incoming: [],
      outgoing: [],
      short: id.split('/').pop(),
    }));
    const edges = data.e.map(([i, j, status, mask]) => {
      const e = { from: nodes[i], to: nodes[j], status, mask };
      e.from.outgoing.push(e);
      e.to.incoming.push(e);
      return e;
    });
    const sinks = nodes.filter((n) => n.kind === 3).sort((a, b) => b.blast[3] - a.blast[3]);
    const start = sinks.find((n) => n.blast[1] && !n.blast[2]) || sinks[0];
    const sides = (mode) => (mode === 3 ? [2, 1] : [mode]);
    const entry = (n, mode) => n.kind === 0 && sides(mode).some((s) => n.mask & s && !n.degree[s]);
    // A header may reach several direct includes of the same sink. Only
    // headers with exactly one such route lose the sink when that edge goes.
    // Count each project header once per edge, even through include cycles.
    const impact = new Map();
    function analyzeSink(sink) {
      for (const e of sink.incoming) impact.set(e, { reach: [0, 0, 0, 0], exclusive: [0, 0, 0, 0] });
      for (const side of [1, 2]) {
        const owner = new Map();
        for (const e of sink.incoming) {
          if (!(e.mask & side)) continue;
          const { dist } = walk(e.from, side, true, new Set([sink]));
          for (const n of dist.keys()) {
            if (n.kind >= 2) continue;
            impact.get(e).reach[side]++;
            owner.set(n, owner.has(n) ? null : e);
          }
        }
        for (const edge of owner.values()) if (edge) impact.get(edge).exclusive[side]++;
      }
      for (const e of sink.incoming) {
        for (const values of Object.values(impact.get(e))) values[3] = Math.max(values[1], values[2]);
      }
    }
    for (const sink of sinks) analyzeSink(sink);
    const rank = (e, mode) => impact.get(e)?.exclusive[mode] ?? 0;
    const reach = (e, mode) => impact.get(e)?.reach[mode] ?? e.from.blast[e.mask & mode];
    const leads = (n, mode) =>
      n.incoming
        .filter((e) => e.mask & mode)
        .sort((a, b) => rank(b, mode) - rank(a, mode) || reach(b, mode) - reach(a, mode));
    const neighbors = (n, mode, incoming) =>
      incoming ? leads(n, mode) : n.outgoing.filter((e) => e.mask & mode);

    // Shortest distances and one deterministic next step, including cycles.
    function walk(root, side, reverse, skip = new Set(), omit = null) {
      const dist = new Map(),
        prev = new Map();
      if (root && root.mask & side) {
        dist.set(root, 0);
        for (const [n, d] of dist) {
          for (const e of reverse ? n.incoming : n.outgoing) {
            const next = reverse ? e.from : e.to;
            if (e === omit || !(e.mask & side) || dist.has(next) || skip.has(next)) continue;
            dist.set(next, d + 1);
            prev.set(next, n);
          }
        }
      }
      return { dist, prev };
    }

    // For an interior cut, several paths can reach the same sink after
    // diverging upstream. Test the edge in isolation in the Before graph.
    // Count each affected project header only once across all lost sinks.
    const cutCache = new Map();
    function cutImpact(edge) {
      if (cutCache.has(edge)) return cutCache.get(edge);
      const affected = new Set(),
        lost = [];
      for (const k of edge.to.sinks[1]) {
        const sink = sinks.find((n) => n.id === data.k[k]);
        if (!sink) continue;
        const remaining = walk(sink, 1, true, new Set(), edge).dist;
        if (remaining.has(edge.from)) continue;
        lost.push(sink.id);
        for (const n of nodes) {
          if (n.kind < 2 && n.sinks[1].includes(k) && !remaining.has(n)) affected.add(n);
        }
      }
      const row = { id: edge.from.id, include: edge.to.id, exclusive: affected.size, sinks: lost };
      cutCache.set(edge, row);
      return row;
    }

    function changes(filter, visible, links) {
      if (filter === 'cuts') return links.map(cutImpact).sort((a, b) => b.exclusive - a.exclusive);
      if (filter === 'wins') {
        return [...visible]
          .map((n) => ({
            id: n.id,
            shed: n.sinks[1].filter((k) => !n.sinks[2].includes(k)).map((k) => data.k[k]),
            remaining: n.sinks[2].map((k) => data.k[k]),
            pp_delta: n.pp[1] && n.pp[2] ? n.pp[2] - n.pp[1] : null,
          }))
          .sort((a, b) => b.shed.length - a.shed.length || (a.pp_delta ?? 0) - (b.pp_delta ?? 0));
      }
      return [];
    }

    function view(mode, filter, sink) {
      const target = filter === 'sink' ? sink : null;
      const upstream = new Map(),
        dist = new Map(),
        routes = new Map();
      for (const side of sides(mode)) {
        const w = walk(target, side, true);
        routes.set(side, w);
        for (const [n, d] of w.dist) {
          upstream.set(n, (upstream.get(n) || 0) | side);
          dist.set(n, Math.min(dist.get(n) ?? Infinity, d));
        }
      }
      const cut = (e) => e.mask === 1 && e.status === 1;
      const keep = (n) => {
        if (!(n.mask & mode)) return false;
        switch (filter) {
          case 'sink':
            return upstream.has(n);
          case 'cuts':
            return n.incoming.some(cut) || n.outgoing.some(cut);
          case 'wins':
            return n.kind < 2 && n.shed;
          case 'poison':
            return sides(mode).some((s) => n.sinks[s].length);
          default:
            return true;
        }
      };
      const visible = new Set(nodes.filter(keep));
      const links = edges.filter(
        (e) =>
          e.mask & mode &&
          visible.has(e.from) &&
          visible.has(e.to) &&
          (!target || e.mask & upstream.get(e.to)) &&
          (filter !== 'cuts' || cut(e))
      );
      const bridges = new Set(
        links.filter((e) => (target ? e.to === target : e.to.kind === 3)).map((e) => e.from)
      );
      const entries = new Set([...visible].filter((n) => entry(n, target ? upstream.get(n) : mode)));
      return {
        visible,
        links,
        bridges,
        entries,
        target,
        dist,
        routes,
        changes: changes(filter, visible, links),
      };
    }

    function chain(view, node, side, avoid = []) {
      if (!node || !(node.mask & side)) return [];
      const path = [node];
      if (view.target) {
        const w = view.routes.get(side);
        if (!w.dist.has(node)) return [];
        while (w.prev.has(path.at(-1))) path.push(w.prev.get(path.at(-1)));
      } else if (node.kind !== 3) {
        const w = walk(node, side, false);
        const end = [...w.dist.keys()].find(
          (n) => n.kind === 3 && !(side === 1 && node.shed && node.sinks[2].includes(data.k.indexOf(n.id)))
        );
        if (!end) return [];
        for (let n = end; n !== node; n = w.prev.get(n)) path.splice(1, 0, n);
      }
      // When the direct include is another system header, show the project
      // bridge with the widest reach instead of an incidental nearby import.
      if (node.kind >= 2) {
        const bridge = leads(node, side).find(
          (e) => e.from.kind < 2 && !avoid.includes(e.from) && !path.includes(e.from)
        );
        if (bridge) path.unshift(bridge.from);
      }
      // Include a public example above a bridge or sink, when one exists.
      const up = walk(path[0], side, true, new Set([...path, ...avoid]));
      const origin =
        [...up.dist.keys()].find((n) => entry(n, side)) ||
        [...up.dist.keys()].find((n) => n.kind < 2 && n !== node);
      const prefix = [];
      for (let n = origin; n && n !== path[0]; n = up.prev.get(n)) prefix.push(n);
      return prefix.concat(path);
    }
    function examples(view, mode) {
      if (!view.target) return [];
      const result = [];
      for (const edge of leads(view.target, mode).slice(0, 2)) {
        const side = sides(mode).find((m) => m & edge.mask);
        const route = chain(view, edge.from, side, result.flat());
        result.push(route);
      }
      return result;
    }
    return { nodes, edges, sinks, start, sides, leads, neighbors, impact, view, chain, examples };
  }
"""


_HTML_JS = r"""
(() => {
  'use strict';

""" + _GRAPH_MODEL_JS + r"""
  const $ = (id) => document.getElementById(id);
  const data = JSON.parse($('bssan-graph-data').textContent);
  const model = graphModel(data),
    diff = data.m === 'diff',
    stats = data.s;
  const byId = new Map(model.nodes.map((n) => [n.id, n]));
  let mode = diff ? 3 : 1,
    sink = model.start,
    filter = sink ? 'sink' : 'all',
    selected = null,
    hover = null;
  let view,
    path = [],
    trails = [],
    examples = [],
    anchors = new Set(),
    labels = [],
    pending = false,
    drag = null;
  const canvas = $('graphCanvas'),
    ctx = canvas.getContext('2d');
  const camera = { x: 0, y: 0, k: 1 };
  let width = 0,
    height = 0,
    ratio = 1;
  const fmt = (n) => (n ?? 0).toLocaleString('en-US');
  const pair = (values, m = mode) => (m === 3 ? fmt(values[1]) + ' → ' + fmt(values[2]) : fmt(values[m]));
  const change = (v) => (v[2] < v[1] ? 'good' : v[2] > v[1] ? 'bad' : '');
  const compact = (n) => n.id.split('/').slice(-2).join('/');
  function el(tag, cls = '', text = '') {
    const x = document.createElement(tag);
    x.className = cls;
    x.textContent = text;
    return x;
  }
  function button(label, cls, action, title = '') {
    const b = el('button', cls, label);
    b.title = title;
    b.onclick = (e) => {
      e.stopPropagation();
      action();
    };
    return b;
  }
  function edgeTag(e) {
    return e.mask === 1 ? el('span', 'tag', 'Cut') : el('span', 'tag bad', 'New');
  }
  function pickSink(n) {
    sink = n;
    filter = 'sink';
    selected = null;
    refresh();
    copySelection();
  }
  function inspect(n, reveal = false) {
    if (!(n.mask & mode)) mode = 3;
    if (reveal && n.kind === 3) {
      pickSink(n);
      return;
    }
    if (!view.visible.has(n)) filter = 'all';
    selected = n;
    refresh(false);
    if (reveal && n.spacing * camera.k < 14) camera.k = Math.max(camera.k, Math.min(4, 20 / n.spacing));
    if ((reveal && camera.k > 1) || !onScreen(n)) center(n);
    copySelection();
  }
  function clear() {
    if (selected) {
      selected = null;
      refresh(false);
    } else {
      filter = 'all';
      refresh();
    }
  }

  function changeTable() {
    const cuts = filter === 'cuts';
    const table = el('div', 'breakdown');
    const head = el('div', 'changeRow');
    const titles = cuts
      ? ['Removed from', 'Included header', 'Exclusive']
      : ['Header', 'Sinks shed', 'Δ PP lines'];
    for (const title of titles) head.append(el('span', '', title));
    const rows = el('div', 'scroll');
    for (const item of view.changes) {
      const name = cuts ? item.include : item.shed.join(' ');
      const number = cuts ? item.exclusive : item.pp_delta;
      const value = number == null ? '—' : (!cuts && number > 0 ? '+' : '') + fmt(number);
      const source = byId.get(item.id);
      const row = button('', 'changeRow', () => inspect(source), item.id + ' → ' + name);
      row.onmouseenter = () => {
        hover = source;
        schedule();
      };
      row.onmouseleave = () => {
        hover = null;
        schedule();
      };
      row.append(
        el('span', 'clip', item.id),
        el('span', 'clip', name),
        el('b', cuts ? 'exclusive' : number < 0 ? 'good' : number > 0 ? 'bad' : '', value)
      );
      rows.append(row);
    }
    if (!view.changes.length) rows.append(el('div', 'empty', 'No matching changes.'));
    table.append(head, rows);
    $('detail').replaceChildren(table);
  }

  function table() {
    if (filter === 'cuts' || filter === 'wins') return changeTable();
    const host = $('detail');
    const head = el('div', 'heading');
    head.append(
      el('span', '', 'Sink'),
      el('span', '', 'Headers'),
      el('span', 'lead', 'Top bridge'),
      el('span', '', 'Bridges')
    );
    const rows = el('div');
    rows.id = 'rows';
    host.replaceChildren(head, rows);
    const max = Math.max(1, ...model.sinks.map((n) => n.blast[mode]));
    for (const n of model.sinks) {
      const chosen = view.target === n;
      const row = el('div', 'row' + (chosen ? ' selected' : ''));
      row.onclick = () => pickSink(n);
      const name = button(n.id, 'name', row.onclick, 'Trace all paths into ' + n.id);
      name.setAttribute('aria-pressed', chosen);
      const metric = el('div', 'metric');
      const bar = el('span', 'bar');
      const v = n.blast,
        delta = v[2] - v[1];
      const segment = (value, cls) => {
        const part = el('i', cls);
        part.style.width = (value / max) * 100 + '%';
        bar.append(part);
      };
      segment(mode === 3 ? Math.min(v[1], v[2]) : v[mode], '');
      if (mode === 3) segment(Math.abs(delta), change(v));
      const nums = el('span', 'numbers' + (mode === 3 ? '' : ' single'));
      if (mode === 3 && delta) nums.append(el('span', '', String(v[1]).padStart(3) + ' → '));
      nums.append(el('b', mode === 3 ? change(v) : '', String(v[mode === 3 ? 2 : mode]).padStart(3)));
      metric.append(bar, nums);
      metric.title =
        'Affected headers: ' +
        pair(v) +
        (mode === 3 && delta ? ' (' + (delta > 0 ? '+' : '') + delta + ')' : '');
      const incoming = model.leads(n, mode),
        first = incoming[0];
      const lead = first
        ? button(
            '',
            'lead',
            () => {
              pickSink(n);
              inspect(first.from);
            },
            first.from.id + ' → ' + n.id
          )
        : el('span', 'lead muted', '—');
      if (first) {
        const name = first.from.id;
        lead.append(
          el('span', 'clip', name.length > 27 && window.innerWidth < 900 ? first.from.short : name)
        );
        const edge = mode === 3 && first.mask !== 3 ? (first.mask === 1 ? ' · Cut' : ' · New') : '';
        lead.title +=
          edge +
          ' · ' +
          fmt(model.impact.get(first).exclusive[mode]) +
          ' exclusive headers' +
          (mode === 3 ? ' (higher of Before and After)' : '');
      }
      const all = button(
        incoming.length + ' ›',
        'bridges muted',
        () => {
          pickSink(n);
          inspect(n);
        },
        'Inspect all direct includes of ' + n.id
      );
      all.disabled = !(n.mask & mode);
      row.append(name, metric, lead, all);
      rows.append(row);
      if (chosen)
        rows.scrollTop = Math.max(0, row.offsetTop - rows.offsetTop + row.offsetHeight - rows.clientHeight);
    }
    if (!model.sinks.length)
      rows.append(el('div', 'empty', 'No banned headers found. Select a header to inspect its includes.'));
  }

  function bridgeTable(n) {
    const panel = el('div', 'breakdown');
    const head = el('div', 'bridgeRow');
    head.append(
      el('span', '', 'Direct include of ' + n.id),
      el('span', '', 'Reach'),
      el('span', '', 'Exclusive')
    );
    const rows = el('div', 'scroll');
    for (const e of model.leads(n, mode)) {
      const { reach, exclusive } = model.impact.get(e);
      const b = button('', 'bridgeRow neighbor', () => inspect(e.from), e.from.id + ' → ' + n.id);
      const name = el('span', 'flex');
      name.append(el('span', 'clip', e.from.id));
      if (mode === 3 && e.mask !== 3) name.append(edgeTag(e));
      b.append(name, el('span', '', pair(reach)), el('b', '', pair(exclusive)));
      rows.append(b);
    }
    panel.append(
      el(
        'span',
        'muted',
        'Reach counts project headers using each edge. Exclusive counts those with no alternate route.'
      )
    );
    for (const side of mode === 3 ? [1, 2] : [mode]) {
      const total = n.blast[side];
      if (!total) continue;
      const unique = n.incoming.reduce((sum, e) => sum + model.impact.get(e).exclusive[side], 0);
      const row = el('div', 'split');
      const bar = el('i');
      for (const value of [unique, total - unique]) {
        const segment = el('span');
        segment.style.width = (100 * value) / total + '%';
        bar.append(segment);
      }
      if (mode === 3) row.append(el('span', 'muted', side === 1 ? 'Before' : 'After'));
      row.append(
        el('span', '', fmt(unique) + ' exclusive'),
        bar,
        el('strong', '', fmt(total - unique) + ' shared')
      );
      panel.append(row);
    }
    panel.append(head, rows);
    return panel;
  }

  function inspector(n) {
    const head = el('div', 'inspect flex');
    head.append(
      el('strong', '', n.id),
      el('span', 'muted', ['Public', 'Internal', 'Standard library', 'Banned sink'][n.kind]),
      button(view.changes.length ? 'Changes ×' : 'All sinks ×', 'action push', clear, 'Close inspector (Esc)')
    );
    const metrics = el('div', 'stats');
    function metric(label, v) {
      const item = el('span', '', label);
      item.append(el('b', '', pair(v)));
      metrics.append(item);
    }
    metric('Upstream headers', n.blast);
    metric('Direct project importers', n.degree);
    if (n.kind < 2) metric('Preprocessed lines', n.pp);
    if (mode === 3) {
      const state =
        n.mask === 1
          ? 'Removed'
          : n.mask === 2
            ? 'New file'
            : n.status === 1
              ? 'Cured'
              : n.status === 3
                ? 'Newly exposed'
                : n.shed
                  ? 'Shed sinks'
                  : '';
      if (state) metrics.append(el('b', n.status === 1 ? 'good' : n.status === 3 ? 'bad' : '', state));
    }
    if (n.kind < 3) {
      for (const s of model.sinks) {
        const k = data.k.indexOf(s.id);
        if (!model.sides(mode).some((m) => n.sinks[m].includes(k))) continue;
        const lost = mode === 3 && !n.sinks[2].includes(k),
          gained = mode === 3 && !n.sinks[1].includes(k);
        metrics.append(
          button(
            (lost ? '− ' : gained ? '+ ' : '') + s.id,
            'mono ' + (lost ? 'good' : gained ? 'bad' : ''),
            () => {
              pickSink(s);
              inspect(n);
            },
            'Trace ' + n.id + ' → ' + s.id
          )
        );
      }
    }
    if (n.kind === 3) {
      for (const e of model.neighbors(n, mode, false)) {
        const b = button('→ ' + e.to.id, 'neighbor', () => inspect(e.to, true), 'Includes ' + e.to.id);
        if (mode === 3 && e.mask !== 3) b.append(edgeTag(e));
        metrics.append(b);
      }
      $('detail').replaceChildren(head, metrics, bridgeTable(n));
      return;
    }
    const lists = el('div', 'lists');
    for (const incoming of [true, false]) {
      const section = el('section'),
        list = el('div', 'scroll');
      const edges = model.neighbors(n, mode, incoming);
      section.append(el('h2', '', (incoming ? 'Included by' : 'Includes') + ' · ' + edges.length), list);
      for (const e of edges) {
        const other = incoming ? e.from : e.to;
        const b = button('', 'neighbor', () => inspect(other, true), other.id);
        b.append(el('span', 'clip', other.id));
        if (mode === 3 && e.mask !== 3) b.append(edgeTag(e));
        b.append(el('small', 'push', pair(other.blast)));
        list.append(b);
      }
      if (!edges.length) list.append(el('div', 'empty', 'None in this snapshot'));
      lists.append(section);
    }
    $('detail').replaceChildren(head, metrics, lists);
  }

  function showPath(node) {
    const host = $('paths');
    host.replaceChildren();
    path = [];
    trails = [];
    const first = view.target && model.leads(view.target, mode)[0];
    if (!node && first) node = first.from;
    if (node) {
      for (const side of model.sides(mode)) {
        if (!selected && first && !(first.mask & side)) continue;
        const route = model.chain(view, node, side);
        if (!route.length) continue;
        trails.push({ mode: side === 1 ? 'before' : 'after', ids: route.map((n) => n.id) });
        if (route.length === path.length && route.every((n, i) => n === path[i])) {
          host.firstChild.firstChild.textContent = 'Both';
          continue;
        }
        if (!path.length) path = route;
        const line = el('div', 'path');
        line.append(el('span', 'muted', mode === 3 ? (side === 1 ? 'Before' : 'After') : 'Path'));
        route.forEach((n, i) => {
          if (i) {
            const edge = route[i - 1].outgoing.find((e) => e.to === n);
            const cut = mode === 3 && edge.mask === 1;
            line.append(el('span', cut ? 'good' : '', cut ? '⇢' : '→'));
          }
          const duplicate = route.some((m) => m !== n && m.short === n.short);
          const bridge = n.kind === 1 && route[i + 1]?.kind >= 2;
          const label = i === 0 || duplicate || bridge ? compact(n) : n.short;
          line.append(
            button(
              label,
              (n === selected ? 'current ' : '') + (mode === 3 && n.status === 1 ? 'good' : ''),
              () => inspect(n),
              n.id
            )
          );
        });
        host.append(line);
        if (!selected) break;
      }
    }
    if (!node && filter === 'cuts') {
      host.append(
        el(
          'span',
          'muted',
          'Exclusive counts project headers that lose at least one sink if only this edge is removed from Before.'
        )
      );
    } else if (!node && filter === 'wins') {
      host.append(
        el(
          'span',
          'muted',
          'Headers ranked by number of sinks shed, then by reduction in preprocessed lines.'
        )
      );
    } else if (view.target && !first) {
      host.append(el('span', 'muted', 'Choose another sink below to follow its includes.'));
    } else if (!path.length)
      host.append(
        el(
          'span',
          'muted',
          node
            ? 'No path to a banned sink in this view.'
            : 'Select a sink below or find a header to trace its includes.'
        )
      );
  }

  // Reverse distance to the chosen sink keeps direct bridges in their own lane.
  // In the full graph use the recorded project depths and two system lanes.
  function layout() {
    const lanes = new Map(),
      target = view.target;
    // Reserve an uninterrupted lane for the selected path. Keep the endpoint
    // in the sink column so the other routes still converge on it.
    anchors = new Set();
    const tracing = selected && selected !== target && path.length && path.every((n) => view.visible.has(n));
    function anchor(route, y) {
      if (!route || route.length < 3 || route.length >= view.visible.size || width < 580 || height < 200)
        return 0;
      ctx.font = '600 ' + fontSize() + 'px ' + color('mono');
      const nodes = target ? route.slice(0, -1) : route;
      const widths = nodes.map((n) => ctx.measureText(nodeLabel(n, route)).width + 14);
      const end = target ? width - Math.min(width * 0.13, 202) - 61 : width - 10 - widths.at(-1) / 2;
      const gap = (end + widths.at(-1) / 2 - widths.reduce((a, b) => a + b, 0) - 10) / (nodes.length - 1);
      if (gap < 6 || nodes.some((n) => anchors.has(n))) return 0;
      let x = 10;
      nodes.forEach((n, i) => {
        n.labelWidth = widths[i];
        n.x = x + widths[i] / 2;
        n.y = y;
        n.spacing = 36;
        n.neighbors = [];
        anchors.add(n);
        x += widths[i] + gap;
      });
      return 42;
    }
    const top = anchor(tracing ? path : examples[0], 26);
    const bottom = top && !tracing && view.bridges.size === 2 ? anchor(examples[1], height - 26) : 0;
    const maxDepth = Math.max(0, ...view.dist.values());
    for (const n of view.visible) {
      if (anchors.has(n)) continue;
      const d = view.dist.get(n);
      const lane = target ? (d > 1 && view.entries.has(n) ? -maxDepth - 1 : -d) : n.depth;
      if (!lanes.has(lane)) lanes.set(lane, []);
      lanes.get(lane).push(n);
    }
    const cols = [...lanes].sort((a, b) => a[0] - b[0]).map((x) => x[1]);
    const roomy = target && width >= 580 && cols.length > 2;
    const left = roomy ? 61 : Math.min(width * 0.16, 53),
      right = width - left;
    const last = cols.length - 1;
    cols.forEach((col, i) => {
      let x = last ? left + ((right - left) * i) / last : width / 2;
      if (roomy && i < last) x = left + ((right - left - Math.min(width * 0.21, 202)) * i) / (last - 1);
      col.forEach((n, j) => {
        n.x = x;
        n.y = (j + 0.5) / col.length;
        n.neighbors = [];
      });
    });
    for (const { from, to } of view.links) {
      from.neighbors.push(to);
      to.neighbors.push(from);
    }
    // Alternate sorting sweeps reduce crossings without a force simulation.
    for (let pass = 0; pass < 5; pass++) {
      for (const col of pass % 2 ? cols : cols.slice().reverse()) {
        for (const n of col) {
          const near = n.neighbors.filter((m) => !anchors.has(m) && (pass % 2 ? m.x < n.x : m.x > n.x));
          n.sortKey = near.length ? near.reduce((sum, m) => sum + m.y, 0) / near.length : n.y;
        }
        col.sort((a, b) => a.sortKey - b.sortKey);
        col.forEach((n, j) => (n.y = (j + 0.5) / col.length));
      }
    }
    for (const col of cols) {
      const span = Math.max(1, height - 30 - top - bottom) * Math.min(1, 0.43 + col.length * 0.09);
      for (const n of col) {
        n.y = (height + top - bottom) / 2 + (n.y - 0.5) * span;
        n.spacing = span / col.length;
      }
    }
  }

  const fontSize = () => (width >= 1050 ? 13 : 11.5);
  function nodeLabel(n, route = []) {
    const text =
      view.entries.has(n) || route.some((m) => m !== n && m.short === n.short) ? compact(n) : n.short;
    const cap = width < 900 ? 22 : 36;
    return text.length > cap ? text.slice(0, cap - 10) + '…' + text.slice(-9) : text;
  }
  const styles = getComputedStyle(document.documentElement);
  const color = (key) => styles.getPropertyValue('--' + key).trim();
  const point = (n) => ({ x: n.x * camera.k + camera.x, y: n.y * camera.k + camera.y });
  const inside = (x, y, pad = 0) => x >= pad && x <= width - pad && y >= pad && y <= height - pad;
  const onScreen = (n) => {
    const p = point(n);
    return inside(p.x, p.y, 12);
  };
  function schedule() {
    if (!pending) {
      pending = true;
      requestAnimationFrame(draw);
    }
  }
  function draw() {
    pending = false;
    ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
    ctx.clearRect(0, 0, width, height);
    labels = [];
    if (!view.visible.size || width < 1 || height < 1) return;
    const blue = color('blue'),
      green = color('green'),
      amber = color('amber'),
      red = color('red');
    const ink = color('ink'),
      link = color('link'),
      field = color('field'),
      sheet = color('sheet');
    const active = hover || selected;
    const focus = new Set(selected ? path : [...path, ...anchors]);
    if (!active && view.changes.length) {
      for (const change of view.changes.slice(0, 4)) focus.add(byId.get(change.id));
    }
    const related = new Set(active ? [active, ...active.neighbors] : []);
    const pathNext = new Map(path.slice(1).map((n, i) => [path[i], n]));
    if (!selected) {
      for (const route of examples) {
        for (let i = 1; i < route.length; i++)
          if (anchors.has(route[i - 1])) pathNext.set(route[i - 1], route[i]);
      }
    }
    const points = new Map();
    for (const n of view.visible) points.set(n, point(n));
    const crowded = view.links.length > 300;
    function stroke(e, emphasis) {
      const a = points.get(e.from),
        b = points.get(e.to);
      const cut = mode === 3 && e.mask === 1 && (emphasis || e.status === 1);
      const added = mode === 3 && e.mask === 2 && (emphasis || e.status === 3);
      const dx = b.x - a.x,
        offset = dx === 0 ? Math.min(36, Math.abs(b.y - a.y) * 0.5) : dx * 0.48;
      ctx.beginPath();
      ctx.moveTo(a.x, a.y);
      const x1 = a.x + offset,
        x2 = dx === 0 ? b.x + offset : b.x - offset;
      ctx.bezierCurveTo(x1, a.y, x2, b.y, b.x, b.y);
      ctx.strokeStyle = cut ? green : added ? red : emphasis ? blue : link;
      ctx.lineWidth = emphasis ? 2.3 : cut || added ? 1.5 : 1;
      ctx.setLineDash(cut ? [5, 4] : []);
      const density = Math.min(1, Math.sqrt(100 / view.links.length));
      ctx.globalAlpha = emphasis ? 0.95 : (active ? 0.24 : cut || added ? 0.69 : 0.43) * density;
      ctx.stroke();
      // Tangent at t=1/2, including same-column curves and back edges.
      if (emphasis && (highlights.length <= 12 || pathNext.get(e.from) === e.to)) {
        ctx.save();
        // On the horizontal example paths, center the arrow in the visible gap.
        const betweenLabels = anchors.has(e.from) && anchors.has(e.to) && a.y === b.y;
        const arrowX = betweenLabels
          ? (a.x + b.x) / 2 + (Math.sign(dx) * (e.from.labelWidth - e.to.labelWidth)) / 4
          : (a.x + 3 * x1 + 3 * x2 + b.x) / 8;
        ctx.translate(arrowX, (a.y + b.y) / 2);
        ctx.rotate(Math.atan2(2 * (b.y - a.y), dx + x2 - x1));
        ctx.fillStyle = ctx.strokeStyle;
        ctx.beginPath();
        ctx.moveTo(5, 0);
        ctx.lineTo(-4, -4.5);
        ctx.lineTo(-4, 4.5);
        ctx.fill();
        ctx.restore();
      }
    }
    const highlights = [];
    for (const e of view.links) {
      if (
        (active && (e.from === active || e.to === active)) ||
        (!hover &&
          (pathNext.get(e.from) === e.to ||
            (!selected && e.to === view.target) ||
            (!selected && filter === 'cuts' && focus.has(e.from))))
      )
        highlights.push(e);
      else stroke(e, false);
    }
    for (const e of highlights) stroke(e, true);
    ctx.setLineDash([]);
    ctx.globalAlpha = 1;
    const candidates = [];
    function box(x, y, w, h, r, fill, border) {
      ctx.beginPath();
      ctx.roundRect(x, y, w, h, r);
      ctx.fillStyle = fill;
      ctx.fill();
      if (border) {
        ctx.strokeStyle = border;
        ctx.lineWidth = 1;
        ctx.stroke();
      }
    }
    for (const [n, { x, y }] of points) {
      if (!inside(x, y, -4)) continue;
      const entry = view.entries.has(n),
        bridge = view.bridges.has(n),
        banned = n.kind === 3;
      const resolved = mode === 3 && n.status === 1,
        added = mode === 3 && n.status === 3;
      const hot = focus.has(n) || related.has(n);
      const c = resolved ? green : added ? red : bridge || banned ? amber : entry || hot ? blue : link;
      const radius = Math.min(
        6,
        Math.max(
          0.85,
          Math.min(n.spacing * camera.k * 0.36, (hot ? 4 : 2.5) + Math.log2(1 + n.blast[mode]) * 0.26)
        )
      );
      ctx.globalAlpha = active && !hot && n !== view.target ? 0.42 : 1;
      if (bridge || banned) {
        ctx.save();
        ctx.translate(x, y);
        ctx.rotate(Math.PI / 4);
        box(-radius, -radius, 2 * radius, 2 * radius, 1, c, field);
        ctx.restore();
      } else box(x - radius, y - radius, 2 * radius, 2 * radius, radius * 0.45, c, field);
      const score =
        n === hover
          ? 10000
          : n === selected
            ? 9000
            : n === view.target
              ? 8000
              : focus.has(n)
                ? 1600
                : related.has(n)
                  ? 1300
                  : bridge && view.target
                    ? 1200
                    : anchors.has(n)
                      ? 1000
                      : banned
                        ? 750
                        : entry
                          ? 500
                          : 0;
      candidates.push({
        n,
        x,
        y,
        c,
        score: score + Math.log2(n.blast[mode] + 1),
        entry,
        bridge,
        banned,
        resolved,
        hot,
      });
    }
    ctx.globalAlpha = 1;
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    const budget = Math.floor((width * height) / (crowded ? 24500 : 21500));
    const intersects = (a, b) =>
      a.left < b.right + 4 && a.right + 4 > b.left && a.top < b.bottom + 3 && a.bottom + 3 > b.top;
    for (const item of candidates.sort((a, b) => b.score - a.score)) {
      const { n, x, y, c, entry, bridge, banned, resolved, hot, score } = item;
      if (camera.k < 1.6 && !hot && !banned && !bridge && !entry && (view.target || labels.length >= budget))
        continue;
      if (n.spacing * camera.k < 12 && score < 900 && labels.length >= 3) continue;
      const key = n === view.target || n === active || n === selected || (bridge && view.target);
      const emphasis = key || hot || banned;
      const text = nodeLabel(n, hot ? path : []);
      ctx.font = (emphasis ? '600 ' : '') + fontSize() + 'px ' + color('mono');
      const w = ctx.measureText(text).width + 14,
        h = key ? 25 : 20;
      if (w > width - 4) continue;
      const cx = Math.max(w / 2 + 3, Math.min(width - w / 2 - 3, x));
      const cy = Math.max(h / 2 + 3, Math.min(height - h / 2 - 3, y));
      const rect = { n, left: cx - w / 2, top: cy - h / 2, right: cx + w / 2, bottom: cy + h / 2 };
      if (labels.some((b) => intersects(rect, b))) continue;
      // At low magnification keep large nameplates off adjacent rows.
      if (
        !key &&
        !focus.has(n) &&
        !anchors.has(n) &&
        candidates.some((o) => o !== item && Math.abs(o.x - cx) < w / 2 + 3 && Math.abs(o.y - cy) < h / 2 + 1)
      )
        continue;
      const solid = n === view.target || n === selected || n === hover;
      const tint = resolved
        ? color('mint')
        : bridge || banned
          ? color('peach')
          : entry || hot
            ? color('tint')
            : sheet;
      box(rect.left, rect.top, w, h, 4, solid ? c : emphasis || entry ? tint : field, null);
      ctx.fillStyle = solid ? sheet : emphasis || entry ? c : ink;
      ctx.fillText(text, cx, cy + 0.5);
      labels.push(rect);
    }
  }
  function resize() {
    const w = canvas.clientWidth,
      h = canvas.clientHeight;
    const r = Math.min(window.devicePixelRatio || 1, 3);
    if (!w || !h || (width === w && height === h && ratio === r)) return false;
    if (width && height) {
      camera.x *= w / width;
      camera.y *= h / height;
    }
    width = w;
    height = h;
    ratio = r;
    canvas.width = Math.round(width * r);
    canvas.height = Math.round(height * r);
    layout();
    schedule();
    return true;
  }
  function fit() {
    Object.assign(camera, { x: 0, y: 0, k: 1 });
    schedule();
  }
  function center(n) {
    camera.x = width / 2 - n.x * camera.k;
    camera.y = height / 2 - n.y * camera.k;
    schedule();
  }
  function zoom(factor, x, y) {
    // Buttons, keys and agent steps zoom around the inspection target.
    // The mouse wheel always uses its pointer as the anchor.
    if (x === undefined) {
      if (selected && onScreen(selected)) {
        const anchor = point(selected);
        x = anchor.x;
        y = anchor.y;
      } else {
        if (selected) center(selected);
        x = width / 2;
        y = height / 2;
      }
    }
    const k = Math.max(0.5, Math.min(32, camera.k * factor));
    camera.x = x - ((x - camera.x) * k) / camera.k;
    camera.y = y - ((y - camera.y) * k) / camera.k;
    camera.k = k;
    tooltip(null);
    schedule();
  }
  function hit(x, y) {
    const label = labels.find((r) => x >= r.left && x <= r.right && y >= r.top && y <= r.bottom);
    if (label) return label.n;
    let best = null,
      nearest = 10;
    for (const n of view.visible) {
      const p = point(n),
        d = Math.hypot(x - p.x, y - p.y);
      if (d < nearest) {
        nearest = d;
        best = n;
      }
    }
    return best;
  }
  function tooltip(n, x, y) {
    const tip = $('tip');
    if (hover !== n) {
      hover = n;
      schedule();
    }
    tip.hidden = !n;
    canvas.style.cursor = drag?.moved ? 'grabbing' : n ? 'pointer' : '';
    if (!n) return;
    tip.replaceChildren(
      el('b', 'mono', n.id),
      el('div', '', pair(n.blast) + ' upstream headers · ' + pair(n.degree) + ' direct')
    );
    tip.style.left = Math.max(3, Math.min(x + 12, width - tip.offsetWidth - 5)) + 'px';
    tip.style.top =
      (y + tip.offsetHeight + 16 < height ? y + 12 : Math.max(0, y - tip.offsetHeight - 12)) + 'px';
  }
  canvas.onwheel = (e) => {
    e.preventDefault();
    zoom(
      Math.exp(-Math.max(-180, Math.min(180, e.deltaY * (e.deltaMode ? 16 : 1))) * 0.002),
      e.offsetX,
      e.offsetY
    );
  };
  canvas.onpointerdown = (e) => {
    if (drag || e.button !== 0) return;
    canvas.setPointerCapture(e.pointerId);
    drag = { id: e.pointerId, x: e.clientX, y: e.clientY, ox: camera.x, oy: camera.y, moved: false };
  };
  canvas.onpointermove = (e) => {
    if (!drag) {
      tooltip(hit(e.offsetX, e.offsetY), e.offsetX, e.offsetY);
      return;
    }
    if (drag.id !== e.pointerId) return;
    const dx = e.clientX - drag.x,
      dy = e.clientY - drag.y;
    if (!drag.moved && Math.hypot(dx, dy) < 4) return;
    drag.moved = true;
    camera.x = drag.ox + dx;
    camera.y = drag.oy + dy;
    tooltip(null);
    schedule();
  };
  canvas.onpointerup = (e) => {
    if (drag?.id !== e.pointerId) return;
    const click = !drag.moved;
    drag = null;
    const n = hit(e.offsetX, e.offsetY);
    if (click) {
      if (n) inspect(n);
      else if (selected) clear();
    }
    canvas.style.cursor = n ? 'pointer' : '';
  };
  canvas.onpointercancel = canvas.onlostpointercapture = (e) => {
    if (drag?.id !== e.pointerId) return;
    drag = null;
    tooltip(null);
  };
  canvas.onpointerleave = () => tooltip(null);

  function refresh(reset = true) {
    tooltip(null);
    view = model.view(mode, filter, sink);
    examples = model.examples(view, mode);
    if (!view.visible.has(selected)) selected = null;
    $('modes').hidden = !diff;
    for (const b of $('modes').children) b.setAttribute('aria-pressed', +b.dataset.mode === mode);
    for (const x of document.querySelectorAll('.diff')) x.hidden = mode !== 3;
    for (const option of $('filter').options) {
      option.disabled =
        option.value === 'sink' ? !sink : mode !== 3 && ['wins', 'cuts'].includes(option.value);
    }
    $('filter').value = filter;
    const scope = $('scope');
    scope.replaceChildren();
    if (view.target) {
      const n = view.target;
      const label = button(
        '',
        'flex',
        () => (selected === n ? clear() : inspect(n)),
        selected === n ? 'Close inspector' : 'Inspect all direct includes'
      );
      label.disabled = !(n.mask & mode);
      label.append(el('strong', '', n.id), el('b', mode === 3 ? change(n.blast) : '', pair(n.blast)));
      scope.append(label);
    }
    const counts = fmt(view.visible.size) + ' nodes · ' + fmt(view.links.length) + ' edges';
    $('counts').textContent = counts;
    if (!view.target) scope.append(el('span', 'muted clip', counts));
    scope.append(el('span', 'refs', $('refs').textContent));
    $('summary').textContent =
      mode === 3
        ? stats.shed_sink_headers + ' headers shed sinks · ' + stats.eliminated_headers + ' cured'
        : pair([0, stats.before_poisoned, stats.after_poisoned]) + ' poisoned headers';
    $('empty').hidden = !!view.visible.size;
    $('empty').textContent = view.target
      ? 'No includes reach ' + sink.id + ' in this snapshot.'
      : 'No headers in this view.';
    if (view.target && !view.visible.size && mode === 2 && sink.blast[1]) {
      $('empty').replaceChildren(
        el('strong', 'good', sink.id + ' cleared from ' + fmt(sink.blast[1]) + ' headers'),
        button('View removed paths', 'action', () => setMode(3))
      );
    }
    showPath(selected);
    $('paths').parentElement.hidden = !selected && !['cuts', 'wins'].includes(filter);
    if (selected) inspector(selected);
    else table();
    // Resolve breadcrumb wrapping before applying a navigation command.
    if (!resize()) layout();
    if (reset) fit();
    else schedule();
  }
  function setMode(m) {
    mode = m;
    if (mode !== 3 && ['wins', 'cuts'].includes(filter)) filter = 'all';
    refresh();
  }
  for (const b of $('modes').children) b.onclick = () => setMode(+b.dataset.mode);
  $('filter').onchange = (e) => {
    filter = e.target.value;
    selected = null;
    refresh();
  };
  $('plus').onclick = () => zoom(1.4);
  $('minus').onclick = () => zoom(1 / 1.4);
  $('fit').onclick = fit;
  function help(show) {
    $('help').hidden = !show;
    $('info').setAttribute('aria-expanded', show);
  }
  $('info').onclick = () => help($('help').hidden);
  const search = $('search'),
    matches = $('matches');
  let index = 0;
  function closeSearch() {
    search.value = '';
    search.blur();
    matches.hidden = true;
  }
  function findHeaders(query) {
    const q = query.trim().toLowerCase();
    const score = (n) => (n.short.toLowerCase() === q ? 0 : n.short.toLowerCase().startsWith(q) ? 1 : 2);
    return model.nodes
      .filter((n) => n.id.toLowerCase().includes(q))
      .sort((a, b) => score(a) - score(b) || b.blast[mode] - a.blast[mode]);
  }
  function results() {
    const hits = findHeaders(search.value);
    index = 0;
    matches.replaceChildren();
    for (const n of hits) {
      const item = button(
        '',
        'searchItem',
        () => {
          closeSearch();
          inspect(n, true);
        },
        n.id
      );
      item.append(el('span', 'clip', n.id), el('small', 'push', n.mask & mode ? pair(n.blast) : 'Diff'));
      matches.append(item);
    }
    if (!hits.length) matches.append(el('div', 'empty', 'No matching headers'));
    else matches.firstChild.classList.add('active');
    matches.hidden = false;
    matches.scrollTop = 0;
  }
  search.parentElement.onclick = (e) => {
    if (!e.target.closest('#matches')) search.focus();
  };
  search.oninput = results;
  search.onfocus = () => {
    help(false);
    results();
  };
  search.parentElement.onfocusout = (e) => {
    if (!search.parentElement.contains(e.relatedTarget)) matches.hidden = true;
  };
  search.onkeydown = (e) => {
    const items = matches.querySelectorAll('button');
    if (!items.length) return;
    if (e.key === 'Enter') items[index].click();
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      items[index].classList.remove('active');
      index = (index + (e.key === 'ArrowDown' ? 1 : -1) + items.length) % items.length;
      items[index].classList.add('active');
      items[index].scrollIntoView({ block: 'nearest' });
    }
  };
  document.addEventListener('pointerdown', (e) => {
    if (!e.target.closest('.search')) closeSearch();
    if (!e.target.closest('#info,#help')) help(false);
  });
  document.addEventListener('keydown', (e) => {
    if (e.ctrlKey || e.metaKey || e.altKey) return;
    if (e.key === 'Escape') {
      if (!matches.hidden || e.target === search) closeSearch();
      else if (!$('help').hidden) help(false);
      else clear();
    } else if (e.target !== search) {
      if (e.key === '/') {
        help(false);
        e.preventDefault();
        search.focus();
      }
      if (e.key.toLowerCase() === 'f') fit();
      if (e.key === '+' || e.key === '=') zoom(1.4);
      if (e.key === '-') zoom(1 / 1.4);
    }
  });
  function viewport() {
    const app = $('app');
    const standalone = window.self === window.top && window.innerWidth > 800;
    const h = standalone ? Math.max(660, window.innerHeight) : 762;
    app.style.height = h + 'px';
    const row = Math.min(35, Math.max(25, Math.floor(h * 0.033)));
    app.style.setProperty('--row', row + 'px');
    app.style.setProperty('--detail', Math.max(214, 33 + row * Math.min(11, model.sinks.length)) + 'px');
  }
  window.addEventListener('resize', viewport);
  function setTheme(theme) {
    document.documentElement.dataset.theme = theme;
    $('theme').value = theme;
    schedule();
  }
  $('theme').onchange = () => setTheme($('theme').value);
  viewport();
  refresh();
  resize();
  new ResizeObserver(resize).observe($('field'));

  // Semantic controls for browser agents. Project paths, never canvas positions
  // or compact wire indices, identify nodes across filters and revisions.
  const modes = ['', 'before', 'after', 'diff'];
  const presence = (mask) => (diff ? ['', 'before', 'after', 'both'][mask] : 'single');
  const snapshots = (v) => ({ before: v[1], ...(diff && { after: v[2] }) });
  function observe() {
    const focus = selected || view.target;
    const bridgeSink = view.target || (selected?.kind === 3 ? selected : null);
    const neighbors = (edges, end) => ({
      count: edges.length,
      items: edges.slice(0, 10).map((e) => ({
        id: e[end].id,
        presence: presence(e.mask),
      })),
    });
    return {
      version: 1,
      view: 'graph',
      theme: $('theme').value,
      mode: modes[mode],
      scope: filter,
      sink: view.target?.id ?? null,
      selected: selected?.id ?? null,
      nodes: view.visible.size,
      edges: view.links.length,
      camera: { ...camera },
      canvas: { width, height },
      paths: trails.map((t) => ({ mode: t.mode, ids: [...t.ids] })),
      ...(view.changes.length && { changes: structuredClone(view.changes.slice(0, 10)) }),
      ...(focus && {
        upstream: snapshots(focus.blast),
        direct_project_importers: snapshots(focus.degree),
        ...(focus.kind < 2 && { pp_loc: snapshots(focus.pp) }),
        includedBy: neighbors(model.neighbors(focus, mode, true), 'from'),
        includes: neighbors(model.neighbors(focus, mode, false), 'to'),
      }),
      ...(bridgeSink && {
        bridges: model.leads(bridgeSink, mode).map((e) => {
          const impact = model.impact.get(e);
          return {
            id: e.from.id,
            presence: presence(e.mask),
            reach: snapshots(impact.reach),
            exclusive: snapshots(impact.exclusive),
          };
        }),
      }),
      ...(!selected && {
        sinks: model.sinks.map((n) => ({
          id: n.id,
          before: n.blast[1],
          ...(diff && { after: n.blast[2] }),
        })),
      }),
    };
  }
  // Full view exports are opt-in. Coordinates use the screenshot's CSS pixel
  // space, including the toolbar offset. Zoom never discards offscreen data.
  function exportView() {
    const { left, top } = canvas.getBoundingClientRect();
    const metrics = (n, side) =>
      n.mask & side
        ? {
            upstream: n.blast[side],
            direct: n.degree[side],
            direct_project_importers: n.degree[side],
            pp_loc: n.pp[side],
            sinks: n.sinks[side].map((k) => data.k[k]),
          }
        : null;
    return {
      schema_version: 1,
      source: { before: data.bl, before_sha: data.bs, ...(diff && { after: data.al, after_sha: data.as }) },
      state: observe(),
      ...(view.changes.length && { changes: structuredClone(view.changes) }),
      canvas: { left, top, width, height },
      nodes: [...view.visible].map((n) => {
        const { x, y } = point(n);
        return {
          id: n.id,
          kind: ['public', 'internal', 'stdlib', 'banned'][n.kind],
          bridge: view.bridges.has(n),
          entry: view.entries.has(n),
          before: metrics(n, 1),
          ...(diff && { after: metrics(n, 2) }),
          x: left + x,
          y: top + y,
          on_screen: inside(x, y),
        };
      }),
      edges: view.links.map((e) => ({ src: e.from.id, dst: e.to.id, presence: presence(e.mask) })),
    };
  }
  async function step(action = {}) {
    if (!action || typeof action !== 'object' || Array.isArray(action))
      throw Error('Expected an action object');
    let restored;
    if ('restore' in action) {
      const saved = action.restore;
      if (
        Object.keys(action).length !== 1 ||
        saved?.version !== 1 ||
        !['grid', 'graph'].includes(saved.view) ||
        typeof saved.theme !== 'string'
      )
        throw Error('Expected a standalone BSSan v1 restore action');
      action = { theme: saved.theme };
      if (saved.view === 'graph') {
        const { camera: c, canvas: size } = saved;
        if (
          ![c?.x, c?.y, c?.k, size?.width, size?.height].every(Number.isFinite) ||
          c.k < 0.5 ||
          c.k > 32 ||
          size.width < 1 ||
          size.height < 1 ||
          typeof saved.scope !== 'string' ||
          typeof saved.mode !== 'string' ||
          (saved.selected !== null && typeof saved.selected !== 'string') ||
          (saved.scope === 'sink' ? typeof saved.sink !== 'string' : saved.sink !== null)
        )
          throw Error('Invalid graph state');
        restored = saved;
        action.mode = saved.mode;
        action.scope = saved.scope;
        action.select = saved.selected;
        if (saved.sink !== null) action.sink = saved.sink;
        if (saved.search !== undefined) action.search = saved.search;
      }
    }
    const allowed = ['mode', 'scope', 'sink', 'select', 'zoom', 'pan', 'fit', 'search', 'theme'];
    for (const key of Object.keys(action)) {
      if (!allowed.includes(key)) throw Error('Unknown action field: ' + key);
    }
    // Validate the entire step before changing the displayed graph.
    if (action.theme !== undefined && ![...$('theme').options].some((o) => o.value === action.theme))
      throw Error('Unknown theme: ' + action.theme);
    const m = action.mode === undefined ? mode : modes.indexOf(action.mode);
    if (m < 1 || (!diff && m !== 1)) throw Error('Unavailable mode: ' + action.mode);
    const target = action.sink === undefined ? sink : byId.get(action.sink);
    if (action.sink !== undefined && target?.kind !== 3) throw Error('Unknown sink: ' + action.sink);
    const scope = action.scope === undefined ? (action.sink !== undefined ? 'sink' : filter) : action.scope;
    if (
      !['sink', 'all', 'poison', 'cuts', 'wins'].includes(scope) ||
      (scope === 'sink' && !target) ||
      (action.sink !== undefined && scope !== 'sink') ||
      (m !== 3 && ['cuts', 'wins'].includes(scope))
    )
      throw Error('Unavailable scope: ' + scope);
    const { zoom: factor = 1, pan = [0, 0], fit: reset = false } = action;
    if (
      !Number.isFinite(factor) ||
      factor <= 0 ||
      !Array.isArray(pan) ||
      pan.length !== 2 ||
      !pan.every((v) => Number.isFinite(v) && Math.abs(v) <= 1e6) ||
      typeof reset !== 'boolean'
    )
      throw Error('Expected positive zoom, pan [dx,dy] and boolean fit');
    if (action.search !== undefined && typeof action.search !== 'string') throw Error('Expected search text');
    const changeView = m !== mode || scope !== filter || target !== sink;
    const next = action.select === undefined ? (changeView ? null : selected) : byId.get(action.select);
    if (action.select != null && !next) throw Error('Unknown header: ' + action.select);
    if (next) {
      const requested = changeView ? model.view(m, scope, target) : view;
      if (!requested.visible.has(next)) throw Error('Header outside scope: ' + next.id);
    }
    closeSearch();
    help(false);
    tooltip(null);
    if (action.theme) setTheme(action.theme);
    mode = m;
    filter = scope;
    sink = target;
    if (changeView || next !== selected) {
      selected = next ?? null;
      refresh(changeView);
    }
    if (reset) fit();
    if (factor !== 1) zoom(factor);
    if (action.select != null && !reset && !onScreen(next)) center(next);
    camera.x += pan[0];
    camera.y += pan[1];
    if (restored) {
      camera.k = restored.camera.k;
      camera.x = restored.camera.x * (width / restored.canvas.width);
      camera.y = restored.camera.y * (height / restored.canvas.height);
    }
    schedule();
    // Inspector changes can resize the canvas after the first frame.
    await new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)));
    const state = observe();
    if (action.search !== undefined) {
      state.search = action.search;
      state.matches = findHeaders(action.search).map((n) => n.id);
    }
    return state;
  }
  window.bssanView = window.bssanGraph = Object.freeze({ version: 1, observe, step, exportView });
})();
"""


def render_header_graph_html(
    payload: dict[str, Any],
    *,
    title: str | None = None,
    report_path: Path | None = None,
) -> str:
    """
    Render a self-contained HTML5 `<canvas>` Interactive Header-Poison Graph Explorer.
    Zero external scripts, stylesheets, or CDN dependencies.
    """
    wire = encode_compact_wire_payload(payload)
    resolved_title = title or str(payload.get("title") or "BSSan Header Poison Graph")
    wire["t"] = resolved_title

    b_lbl = str(payload.get("before_label") or "Before")
    a_lbl = str(payload.get("after_label") or "After")
    is_diff = payload.get("mode", "diff") == "diff"
    subtitle = f"{b_lbl} → {a_lbl}" if is_diff else b_lbl

    # Safe JSON embedding inside <script type="application/json">
    wire_json = (
        json.dumps(wire, separators=(",", ":"), ensure_ascii=True)
        .replace("</", "<\\/")
        .replace("<!--", "\\u003c!--")
    )

    esc_title = html.escape(resolved_title, quote=True)
    esc_heading = html.escape(resolved_title.removesuffix(f" — {subtitle}"), quote=True)
    esc_sub = html.escape(subtitle, quote=True)
    esc_bl = html.escape(b_lbl, quote=True)
    esc_al = html.escape(a_lbl, quote=True)

    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="color-scheme" content="dark light">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc_title}</title>
<style>
{PALETTE_CSS}
{_HTML_CSS}
{REPLAY_CSS}
</style>
</head>
<body>
<div id="app">
  <header>
    <div id="scope" class="flex" aria-live="polite"></div>
    <select id="filter" aria-label="Graph scope">
      <option value="sink">Sink paths</option><option value="all">Full graph</option>
      <option value="poison">All poisoned</option><option value="cuts">Poison cuts</option>
      <option value="wins">Shed sinks</option>
    </select>
    <div class="group" id="modes" aria-label="Snapshot" role="group">
      <button data-mode="1" title="{esc_bl}">Before</button>
      <button data-mode="2" title="{esc_al}">After</button>
      <button data-mode="3">Diff</button>
    </div>
    <div class="search">
      <svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="10" cy="10" r="7"/><path d="m15 15 6 6"/></svg>
      <input id="search" type="search" aria-label="Search all headers" placeholder="Search" autocomplete="off" spellcheck="false" aria-controls="matches">
      <kbd>/</kbd><span id="matches" hidden></span>
    </div>
    <button id="info" aria-label="Graph options and guide" aria-controls="help" aria-expanded="false" title="Graph options and guide">⋯</button>
    <div id="help" hidden>
      <h1>{esc_heading}</h1>
      <div class="refs" id="refs">{esc_sub}</div>
      <div class="flex">
        {THEME_SELECT}
        <div class="group" id="zoom">
          <button id="minus" aria-label="Zoom out" title="Zoom out (−)">−</button>
          <button id="fit" title="Fit graph (F)">Fit</button>
          <button id="plus" aria-label="Zoom in" title="Zoom in (+)">+</button>
        </div>
      </div>
      <div id="counts"></div><div id="summary"></div>
      <div class="legend">
        <span class="key entry">Public entry</span><span class="key">Header</span>
        <span class="key bridge">Bridge</span><span class="key cut diff">Cut</span>
        <span class="key cured diff">Cured</span><span class="key added diff">Added</span>
      </div>
      <p>Click a header to inspect its path and copy a CLI command. Drag to pan, scroll to zoom, press / to search, F to fit or Esc to clear.</p>
      <p>Arrows point to included headers. Dashed edges were removed. The highlighted example follows real includes in one snapshot.</p>
      <p>Bars count headers reaching each sink. The colored end shows the net change. Unchanged counts appear once.</p>
      <p>Top bridges rank by exclusive headers (higher of Before and After in Diff), then reach. Click a bridge count to compare all routes.</p>
    </div>
  </header>
  <div id="field">
    <canvas id="graphCanvas" aria-label="Include paths. Use Find header to inspect a node by keyboard."></canvas>
    <div id="empty" hidden></div><div id="tip" hidden></div>
  </div>
  <div class="trail" hidden><div id="paths"></div></div>
  <div id="detail"></div>
</div>
{replay_notice(report_path)}
<script id="bssan-graph-data" type="application/json">{wire_json}</script>
<script>
{REPLAY_JS}
{_HTML_JS}
</script>
</body>
</html>
"""


# =============================================================================
# Standalone CLI
# =============================================================================


def build_cli_parser(prog: str = "bssan graph") -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog=prog,
        description="Generate a self-contained HTML5 <canvas> Interactive Header-Poison Graph Explorer.",
    )
    ap.add_argument("--repo", type=Path, help="Git repository or bare mirror for --before-ref / --after-ref")
    ap.add_argument("--before-ref", help="Git ref for Before snapshot")
    ap.add_argument("--after-ref", help="Git ref for After snapshot")
    ap.add_argument("--before-dir", type=Path, help="Directory / header root for Before snapshot")
    ap.add_argument("--after-dir", type=Path, help="Directory / header root for After snapshot")
    ap.add_argument("--before-json", type=Path, help="Saved BSSan Pass 1 JSON for Before snapshot")
    ap.add_argument("--after-json", type=Path, help="Saved BSSan Pass 1 JSON for After snapshot")
    ap.add_argument("--include-subdir", default="include", help="Header root subdir inside exported git ref")
    ap.add_argument(
        "--extra-include-subdir",
        action="append",
        default=[],
        help="Additional -I subdir relative to repo root (repeatable)",
    )
    ap.add_argument("-I", "--include", action="append", default=[], help="Additional -I directory (repeatable)")
    ap.add_argument("--exclude", action="append", default=[], help="Glob pattern to exclude (repeatable)")
    ap.add_argument("--clang", default="clang++", help="Clang++ executable")
    ap.add_argument("--std", default="c++20", help="C++ standard (default: c++20)")
    ap.add_argument("-D", "--define", action="append", default=[], help="Preprocessor define (repeatable)")
    ap.add_argument("-j", "--jobs", type=int, default=0, help="Parallel worker threads")
    ap.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT_S, help="Per-header timeout in seconds")
    ap.add_argument("--before-label", help="Display label for Before")
    ap.add_argument("--after-label", help="Display label for After")
    ap.add_argument("--title", help="HTML document & header title")
    ap.add_argument("--json-out", type=Path, help="Optional path to also write the graph payload JSON")
    ap.add_argument("-o", "--out", type=Path, required=True, help="Output HTML file path")
    return ap


def run_graph_cli(
    argv: list[str] | None = None,
    *,
    prog: str = "bssan graph",
    default_repo: Path | None = None,
    default_excludes: list[str] | None = None,
    default_extra_include_subdirs: list[str] | None = None,
) -> int:
    ap = build_cli_parser(prog=prog)
    args = ap.parse_args(argv)
    if args.repo is None and default_repo is not None:
        args.repo = default_repo
    if not args.exclude and default_excludes:
        args.exclude = list(default_excludes)
    if not args.extra_include_subdir and default_extra_include_subdirs:
        args.extra_include_subdir = list(default_extra_include_subdirs)

    def _load_side(ref: str | None, dir_p: Path | None, json_p: Path | None, lbl: str | None) -> dict[str, Any] | None:
        if json_p is not None:
            raw = json.loads(json_p.read_text(encoding="utf-8"))
            return graph_from_pass1_report(raw, label=lbl or json_p.stem)
        if ref is not None:
            if args.repo is None:
                ap.error("--repo is required with --before-ref / --after-ref")
            return extract_include_graph_from_git_ref(
                args.repo,
                ref,
                include_subdir=args.include_subdir,
                extra_include_subdirs=args.extra_include_subdir,
                excludes=args.exclude,
                clang=args.clang,
                std=args.std,
                defines=args.define,
                jobs=args.jobs,
                timeout_s=args.timeout,
                label=lbl or ref,
            )
        if dir_p is not None:
            return extract_include_graph(
                dir_p,
                include_dirs=[Path(p) for p in args.include],
                excludes=args.exclude,
                clang=args.clang,
                std=args.std,
                defines=args.define,
                jobs=args.jobs,
                timeout_s=args.timeout,
                label=lbl or dir_p.name,
            )
        return None

    before_g = _load_side(args.before_ref, args.before_dir, args.before_json, args.before_label)
    if before_g is None:
        ap.error("Specify at least one of --before-ref, --before-dir, or --before-json")
    if args.before_json is not None and not (before_g.get("nodes") or []):
        print(
            f"error: --before-json '{args.before_json}' yielded 0 headers "
            "(expected a bssan scan --json report with pass1.headers or pass1.results)",
            file=sys.stderr,
        )
        return 2
    after_g = _load_side(args.after_ref, args.after_dir, args.after_json, args.after_label)
    if after_g is not None and args.after_json is not None and not (after_g.get("nodes") or []):
        print(
            f"error: --after-json '{args.after_json}' yielded 0 headers "
            "(expected a bssan scan --json report with pass1.headers or pass1.results)",
            file=sys.stderr,
        )
        return 2

    payload = build_graph_payload(
        before_g,
        after_g,
        before_label=args.before_label,
        after_label=args.after_label,
        title=args.title,
    )
    html_text = render_header_graph_html(payload, title=args.title, report_path=args.out)

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(html_text, encoding="utf-8")
    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    s = payload["summary"]
    print(
        f"Wrote {args.out} ({len(html_text.encode('utf-8')) / 1024:.1f} KB) — "
        f"Before: {s['before_headers']} headers / {s['before_edges']} edges ({s['before_poisoned']} poisoned) | "
        f"After: {s['after_headers']} headers / {s['after_edges']} edges ({s['after_poisoned']} poisoned) | "
        f"Eliminated wins: {s['eliminated_headers']} headers, {s['eliminated_sinks']} sinks, "
        f"{s['severed_poison_edges']} severed poison edges"
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    return run_graph_cli(argv)


if __name__ == "__main__":
    raise SystemExit(main())
