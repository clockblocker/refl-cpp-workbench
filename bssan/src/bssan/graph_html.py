#!/usr/bin/env python3
"""
Standalone Interactive HTML5 <canvas> Header-Poison Graph Explorer for BSSan.

Zero external dependencies; zero imports from workbench/harness code.
Extracts the full multi-hop `#include` DAG via parallel `clang++ -H -E -P`
(or ingests saved BSSan Pass 1 JSON), builds Before vs After diff payloads
with blast-radius & poison-sink analytics, and renders a self-contained
60fps HTML5 `<canvas>` explorer (Depth Columns, Clustered Force, Radial Poison).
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
    results = p1.get("results") or []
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
# Compact Wire Format + Self-Contained 60fps HTML5 <canvas> Explorer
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
html, body {
  margin: 0;
  padding: 0;
  background: #0d1117;
  color: #e6edf3;
  font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif;
  -webkit-font-smoothing: antialiased;
}
* { box-sizing: border-box; }
.app {
  display: flex;
  flex-direction: column;
  width: 100%;
  height: 700px;
  min-height: 700px;
  background: #0d1117;
  border: 1px solid #30363d;
  border-radius: 8px;
  overflow: hidden;
  position: relative;
}
.app.full {
  border: none;
  border-radius: 0;
}
.topbar {
  background: #161b22;
  border-bottom: 1px solid #30363d;
  padding: 5px 8px 4px;
  display: flex;
  flex-direction: column;
  gap: 4px;
  flex-shrink: 0;
  z-index: 5;
}
.row {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: nowrap;
  min-height: 26px;
}
.brand {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
  flex: 1 1 auto;
}
.logo {
  font-size: 10px;
  font-weight: 700;
  letter-spacing: .04em;
  color: #58a6ff;
  background: #122238;
  border: 1px solid #1f6feb66;
  border-radius: 4px;
  padding: 2px 5px;
  flex-shrink: 0;
}
.title {
  font-size: 12px;
  font-weight: 700;
  color: #e6edf3;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.subtitle {
  font-size: 10.5px;
  color: #8b949e;
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.seg {
  display: inline-flex;
  background: #0d1117;
  border: 1px solid #30363d;
  border-radius: 6px;
  padding: 1px;
  flex-shrink: 0;
}
.seg button {
  background: transparent;
  border: none;
  color: #8b949e;
  font-size: 10.5px;
  font-weight: 600;
  padding: 3px 7px;
  border-radius: 4px;
  cursor: pointer;
  white-space: nowrap;
  transition: background .12s, color .12s;
}
.seg button:hover { color: #e6edf3; }
.seg button.active {
  background: #1f6feb;
  color: #ffffff;
}
.seg.mode button.active[data-mode="diff"] { background: #238636; }
.seg.mode button.active[data-mode="before"] { background: #9e6a03; }
.seg.mode button.active[data-mode="after"] { background: #1f6feb; }
.chips {
  display: flex;
  align-items: center;
  gap: 4px;
  flex-shrink: 0;
  overflow-x: auto;
  scrollbar-width: none;
}
.chips::-webkit-scrollbar { display: none; }
.chip {
  background: #0d1117;
  border: 1px solid #30363d;
  color: #8b949e;
  font-size: 10.5px;
  font-weight: 600;
  padding: 2.5px 7px;
  border-radius: 12px;
  cursor: pointer;
  white-space: nowrap;
  transition: all .12s;
}
.chip:hover { color: #e6edf3; border-color: #6e7681; }
.chip.active {
  background: #1f6feb28;
  border-color: #58a6ff;
  color: #e6edf3;
}
.chip.active[data-filter="wins"] {
  background: #23863630;
  border-color: #3fb950;
  color: #3fb950;
}
.chip.active[data-filter="sinks"] {
  background: #f8514925;
  border-color: #f85149;
  color: #ff7b72;
}
.search-wrap {
  position: relative;
  flex: 1 1 120px;
  min-width: 105px;
  max-width: 240px;
}
.search-wrap input {
  width: 100%;
  background: #0d1117;
  border: 1px solid #30363d;
  border-radius: 6px;
  color: #e6edf3;
  font-size: 11px;
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  padding: 3px 20px 3px 7px;
  outline: none;
}
.search-wrap input:focus { border-color: #58a6ff; }
.search-clear {
  position: absolute;
  right: 4px;
  top: 50%;
  transform: translateY(-50%);
  background: none;
  border: none;
  color: #8b949e;
  cursor: pointer;
  font-size: 12px;
  line-height: 1;
  padding: 0 3px;
  display: none;
}
.search-clear.show { display: block; }
.search-dd {
  position: absolute;
  left: 0;
  right: 0;
  top: 26px;
  background: #161b22;
  border: 1px solid #30363d;
  border-radius: 6px;
  box-shadow: 0 8px 24px rgba(0,0,0,.55);
  max-height: 220px;
  overflow-y: auto;
  z-index: 40;
  display: none;
}
.search-dd.open { display: block; }
.search-item {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 5px 8px;
  font-size: 11px;
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  cursor: pointer;
  border-bottom: 1px solid #21262d;
}
.search-item:last-child { border-bottom: none; }
.search-item:hover, .search-item.hi { background: #1f6feb2e; }
.search-item .sn {
  flex: 1;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.search-item .sb { color: #8b949e; font-size: 10px; flex-shrink: 0; }
.dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  flex-shrink: 0;
}
.slider-wrap {
  display: flex;
  align-items: center;
  gap: 5px;
  flex-shrink: 0;
  font-size: 10.5px;
  color: #8b949e;
  white-space: nowrap;
}
.slider-wrap input[type="range"] {
  width: 68px;
  accent-color: #58a6ff;
  cursor: pointer;
  margin: 0;
}
.slider-val {
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  color: #e6edf3;
  min-width: 24px;
  text-align: right;
  font-weight: 600;
}
.kpi-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 3px 8px;
  background: #12171e;
  border-bottom: 1px solid #21262d;
  font-size: 10.5px;
  flex-shrink: 0;
  overflow-x: auto;
  scrollbar-width: none;
}
.kpi-bar::-webkit-scrollbar { display: none; }
.kpis {
  display: flex;
  align-items: center;
  gap: 10px;
  white-space: nowrap;
}
.kpi { display: inline-flex; align-items: baseline; gap: 4px; color: #8b949e; }
.kpi b {
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  color: #e6edf3;
  font-weight: 700;
}
.kpi.good b { color: #3fb950; }
.kpi.warn b { color: #d29922; }
.kpi.bad b { color: #f85149; }
.kpi-hint {
  color: #6e7681;
  font-size: 10px;
  white-space: nowrap;
}
@media (max-width: 840px) {
  .kpi-hint { display: none; }
}
.stage {
  position: relative;
  flex: 1 1 auto;
  min-height: 0;
  background: #0d1117;
  overflow: hidden;
  user-select: none;
}
#graphCanvas {
  display: block;
  width: 100%;
  height: 100%;
  cursor: grab;
}
#graphCanvas.dragging { cursor: grabbing; }
#graphCanvas.hovering { cursor: pointer; }
.zoom-box {
  position: absolute;
  left: 10px;
  top: 10px;
  display: flex;
  gap: 3px;
  background: rgba(22, 27, 34, 0.88);
  border: 1px solid #30363d;
  border-radius: 6px;
  padding: 2px;
  backdrop-filter: blur(6px);
  z-index: 10;
}
.zoom-box button {
  background: transparent;
  border: none;
  color: #c9d1d9;
  font-size: 11px;
  font-weight: 600;
  padding: 3px 7px;
  border-radius: 4px;
  cursor: pointer;
}
.zoom-box button:hover { background: #30363d; color: #fff; }
.zoom-box button.active { background: #1f6feb44; color: #58a6ff; }
.legend {
  position: absolute;
  left: 10px;
  bottom: 10px;
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  background: rgba(22, 27, 34, 0.88);
  border: 1px solid #30363d;
  border-radius: 6px;
  padding: 4px 8px;
  font-size: 10px;
  color: #8b949e;
  backdrop-filter: blur(6px);
  pointer-events: none;
  max-width: calc(100% - 20px);
  z-index: 8;
}
.lg { display: inline-flex; align-items: center; gap: 4px; white-space: nowrap; }
.lg-dot { width: 8px; height: 8px; border-radius: 50%; display: inline-block; }
.lg-dia {
  width: 7px;
  height: 7px;
  transform: rotate(45deg);
  display: inline-block;
  border: 1.5px solid #f85149;
  background: #f8514955;
}
.lg-dash {
  width: 14px;
  height: 0;
  border-top: 2px dashed #3fb950;
  display: inline-block;
}
.tooltip {
  position: absolute;
  pointer-events: none;
  background: rgba(22, 27, 34, 0.96);
  border: 1px solid #30363d;
  border-radius: 6px;
  padding: 6px 8px;
  font-size: 11px;
  box-shadow: 0 8px 24px rgba(0,0,0,.55);
  z-index: 25;
  max-width: 280px;
  display: none;
}
.tooltip .tt-id {
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  font-weight: 700;
  color: #e6edf3;
  word-break: break-all;
  margin-bottom: 3px;
}
.tooltip .tt-meta {
  color: #8b949e;
  font-size: 10.5px;
  line-height: 1.4;
}
.inspector {
  position: absolute;
  top: 10px;
  right: 10px;
  width: 288px;
  max-width: calc(100% - 20px);
  max-height: calc(100% - 20px);
  background: rgba(22, 27, 34, 0.95);
  border: 1px solid #30363d;
  border-radius: 8px;
  box-shadow: 0 12px 32px rgba(0,0,0,.6);
  backdrop-filter: blur(8px);
  display: none;
  flex-direction: column;
  z-index: 20;
  overflow: hidden;
}
@media (min-width: 1100px) {
  .inspector { width: 332px; }
}
.inspector.open { display: flex; }
.insp-head {
  padding: 8px 10px;
  border-bottom: 1px solid #21262d;
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px;
  flex-shrink: 0;
}
.insp-title {
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  font-size: 11.5px;
  font-weight: 700;
  color: #e6edf3;
  word-break: break-all;
  line-height: 1.3;
}
.insp-close {
  background: none;
  border: none;
  color: #8b949e;
  font-size: 15px;
  line-height: 1;
  cursor: pointer;
  padding: 0 2px;
  flex-shrink: 0;
}
.insp-close:hover { color: #e6edf3; }
.insp-body {
  padding: 8px 10px;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 8px;
  font-size: 11px;
}
.badges { display: flex; flex-wrap: wrap; gap: 4px; }
.badge {
  font-size: 10px;
  font-weight: 600;
  padding: 1.5px 6px;
  border-radius: 10px;
  border: 1px solid #30363d;
  background: #21262d;
  color: #c9d1d9;
}
.badge.elim { background: #12261e; border-color: #3fb95066; color: #3fb950; }
.badge.rem { background: #2b2111; border-color: #d2992266; color: #e3b341; }
.badge.add { background: #2f1619; border-color: #f8514966; color: #ff7b72; }
.badge.clean { background: #122238; border-color: #58a6ff55; color: #58a6ff; }
.mgrid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 5px;
}
.mbox {
  background: #0d1117;
  border: 1px solid #21262d;
  border-radius: 6px;
  padding: 5px 7px;
}
.mbox .ml { font-size: 9.5px; color: #8b949e; text-transform: uppercase; letter-spacing: .03em; }
.mbox .mv {
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  font-size: 11.5px;
  font-weight: 700;
  color: #e6edf3;
  margin-top: 2px;
}
.mbox .mv .good { color: #3fb950; }
.mbox .mv .bad { color: #f85149; }
.mbox .mv .warn { color: #d29922; }
.sec-lbl {
  font-size: 10px;
  font-weight: 700;
  color: #8b949e;
  text-transform: uppercase;
  letter-spacing: .04em;
  margin-bottom: 3px;
}
.chain {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 3px;
  background: #0d1117;
  border: 1px solid #21262d;
  border-radius: 6px;
  padding: 5px 6px;
}
.chain-arr { color: #6e7681; font-size: 10px; }
.nchip {
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  font-size: 10px;
  padding: 2px 5px;
  border-radius: 4px;
  border: 1px solid #30363d;
  background: #1c2128;
  color: #c9d1d9;
  cursor: pointer;
  max-width: 100%;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  transition: border-color .1s, background .1s;
}
.nchip:hover { border-color: #58a6ff; background: #1f6feb2a; color: #fff; }
.nchip.elim { border-color: #3fb95066; color: #3fb950; background: #12261e; }
.nchip.rem { border-color: #d2992266; color: #e3b341; background: #2b2111; }
.nchip.add { border-color: #f8514966; color: #ff7b72; background: #2f1619; }
.nchip.up { border-color: #58a6ff55; color: #79c0ff; background: #122238; }
.chiplist {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}
.more-btn {
  background: transparent;
  border: 1px dashed #30363d;
  color: #8b949e;
  font-size: 10px;
  padding: 2px 6px;
  border-radius: 4px;
  cursor: pointer;
}
.more-btn:hover { color: #e6edf3; border-color: #6e7681; }
"""

_HTML_JS = r"""
(() => {
  'use strict';

  const RAW = JSON.parse(document.getElementById('bssan-graph-data').textContent);
  const KIND_NAMES = ['public', 'internal', 'stdlib', 'banned'];
  const STATUS_NAMES = ['clean', 'eliminated', 'remaining', 'added'];
  const COLORS = {
    bg: '#0d1117',
    clean: '#6e7681',
    cleanPub: '#58a6ff',
    cleanStd: '#484f58',
    eliminated: '#3fb950',
    remaining: '#d29922',
    added: '#f85149',
    banned: '#f85149',
    up: '#58a6ff',
    downClean: '#39c5cf',
    text: '#e6edf3',
    muted: '#8b949e',
    grid: '#21262d'
  };

  const IS_DIFF = RAW.m === 'diff';
  const GROUPS = RAW.g || [];
  const SINKS_TBL = RAW.k || [];

  // Unpack compact nodes
  const NODES = RAW.n.map((r, idx) => ({
    idx,
    id: r[0],
    short: shortName(r[0]),
    kind: KIND_NAMES[r[1]] || 'internal',
    group: GROUPS[r[2]] || 'root',
    groupIdx: r[2],
    depth: r[3],
    status: STATUS_NAMES[r[4]] || 'clean',
    statusCode: r[4],
    pres: r[5],
    bBlast: r[6],
    aBlast: r[7],
    bPp: r[8],
    aPp: r[9],
    rawLoc: r[10],
    bInDeg: r[11],
    aInDeg: r[12],
    bSinks: r[13].map(i => SINKS_TBL[i]),
    aSinks: r[14].map(i => SINKS_TBL[i]),
    lostSinks: [],
    x: 0, y: 0, sx: 0, sy: 0, tx: 0, ty: 0, r: 5
  }));
  for (const n of NODES) {
    if (n.bSinks.length) {
      const aSet = new Set(n.aSinks);
      n.lostSinks = n.bSinks.filter(s => !aSet.has(s));
    }
  }

  const ID_TO_IDX = new Map();
  NODES.forEach(n => ID_TO_IDX.set(n.id, n.idx));

  const EDGES = RAW.e.map((r, idx) => ({
    idx,
    u: r[0],
    v: r[1],
    status: STATUS_NAMES[r[2]] || 'clean',
    statusCode: r[2],
    pres: r[3],
    cut: r[4] === 1
  }));

  // Build adjacency for before, after, and diff (union)
  const ADJ = {
    diff: { out: NODES.map(() => []), inn: NODES.map(() => []) },
    before: { out: NODES.map(() => []), inn: NODES.map(() => []) },
    after: { out: NODES.map(() => []), inn: NODES.map(() => []) }
  };
  for (const e of EDGES) {
    ADJ.diff.out[e.u].push(e);
    ADJ.diff.inn[e.v].push(e);
    if (e.pres & 1) {
      ADJ.before.out[e.u].push(e);
      ADJ.before.inn[e.v].push(e);
    }
    if (e.pres & 2) {
      ADJ.after.out[e.u].push(e);
      ADJ.after.inn[e.v].push(e);
    }
  }

  // Detect Core entrypoint set (rfl.hpp / rfl/json.hpp if present, else top public entrypoints)
  const CORE_SEEDS = new Set();
  for (const n of NODES) {
    if (n.id === 'rfl.hpp' || n.id === 'rfl/json.hpp') CORE_SEEDS.add(n.idx);
  }
  if (CORE_SEEDS.size === 0) {
    const eps = NODES.filter(n => n.kind === 'public' && Math.max(n.bInDeg, n.aInDeg) === 0);
    eps.slice(0, 6).forEach(n => CORE_SEEDS.add(n.idx));
  }
  const CORE_REACH = new Set(CORE_SEEDS);
  {
    const q = Array.from(CORE_SEEDS);
    let head = 0;
    while (head < q.length) {
      const cur = q[head++];
      for (const e of ADJ.diff.out[cur]) {
        if (!CORE_REACH.has(e.v)) {
          CORE_REACH.add(e.v);
          q.push(e.v);
        }
      }
    }
  }

  // State
  const state = {
    mode: IS_DIFF ? 'diff' : 'before',
    layout: 'columns',
    filter: hasAnyNonClean() ? 'poison' : 'all',
    minBlast: 0,
    search: '',
    selected: -1,
    hovered: -1,
    showLabels: true,
    cam: { x: 0, y: 0, k: 1 },
    targetCam: null,
    animT: 1,
    animStart: 0,
    visibleNodes: new Set(),
    visibleEdges: [],
    visList: [],
    focus: null, // { root, upDist: Map, downDist: Map, directUp: Set, directDown: Set }
    layoutMeta: null,
    dirty: true,
    rafId: 0
  };

  function hasAnyNonClean() {
    for (const n of NODES) if (n.statusCode !== 0) return true;
    return false;
  }

  function shortName(id) {
    if (id.startsWith('<')) return id;
    const parts = id.split('/');
    return parts.length <= 2 ? id : parts[parts.length - 2] + '/' + parts[parts.length - 1];
  }

  function fmtNum(v) {
    if (v == null || !isFinite(v)) return '-';
    if (Math.abs(v) >= 1000000) return (v / 1000000).toFixed(2) + 'M';
    if (Math.abs(v) >= 10000) return (v / 1000).toFixed(1) + 'K';
    return Math.round(v).toLocaleString();
  }

  function fmtPct(before, after) {
    if (!before) return '';
    const p = ((after - before) / before) * 100;
    if (Math.abs(p) < 0.05) return '0%';
    return (p < 0 ? '\u2212' : '+') + Math.abs(p).toFixed(1) + '%';
  }

  function escHtml(s) {
    return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  }

  function nodeActiveInMode(n, mode) {
    if (mode === 'before') return (n.pres & 1) !== 0;
    if (mode === 'after') return (n.pres & 2) !== 0;
    return true;
  }

  function edgeActiveInMode(e, mode) {
    if (mode === 'before') return (e.pres & 1) !== 0;
    if (mode === 'after') return (e.pres & 2) !== 0;
    return true;
  }

  function nodeBlast(n, mode) {
    if (mode === 'before') return n.bBlast;
    if (mode === 'after') return n.aBlast;
    return Math.max(n.bBlast, n.aBlast);
  }

  function nodeSinks(n, mode) {
    if (mode === 'before') return n.bSinks;
    if (mode === 'after') return n.aSinks;
    return n.aSinks.length ? n.aSinks : n.bSinks;
  }

  function nodeIsPoisonedInMode(n, mode) {
    if (n.kind === 'banned') return nodeBlast(n, mode) > 0;
    return nodeSinks(n, mode).length > 0;
  }

  function nodeDisplayStatus(n, mode) {
    if (mode === 'diff') return n.status;
    return nodeIsPoisonedInMode(n, mode) ? 'remaining' : 'clean';
  }

  function edgeDisplayStatus(e, mode) {
    if (mode === 'diff') return e.status;
    const dst = NODES[e.v];
    return nodeIsPoisonedInMode(dst, mode) ? 'remaining' : 'clean';
  }

  function nodeColor(n, mode) {
    const st = nodeDisplayStatus(n, mode);
    if (n.kind === 'banned') {
      if (mode === 'diff' && st === 'eliminated') return COLORS.eliminated;
      if (mode === 'diff' && st === 'added') return COLORS.added;
      return COLORS.banned;
    }
    if (st === 'eliminated') return COLORS.eliminated;
    if (st === 'remaining') return COLORS.remaining;
    if (st === 'added') return COLORS.added;
    if (n.kind === 'public') return COLORS.cleanPub;
    if (n.kind === 'stdlib') return COLORS.cleanStd;
    return COLORS.clean;
  }

  function computeNodeRadii() {
    for (const n of NODES) {
      const b = nodeBlast(n, state.mode);
      if (n.kind === 'banned') {
        n.r = Math.max(7.5, Math.min(16, 6.5 + Math.sqrt(b) * 0.72));
      } else if (n.kind === 'public') {
        n.r = Math.max(4.6, Math.min(14, 4.2 + Math.sqrt(b) * 0.62));
      } else if (n.kind === 'stdlib') {
        n.r = Math.max(4.0, Math.min(11, 3.6 + Math.sqrt(b) * 0.45));
      } else {
        n.r = Math.max(3.6, Math.min(13, 3.3 + Math.sqrt(b) * 0.58));
      }
    }
  }

  function recomputeVisible() {
    const mode = state.mode;
    const filt = state.filter;
    const minB = state.minBlast;
    const vis = new Set();

    // Precompute direct culprits for banned sinks filter
    const sinkNeighbors = new Set();
    if (filt === 'sinks') {
      for (const e of EDGES) {
        if (!edgeActiveInMode(e, mode)) continue;
        if (NODES[e.v].kind === 'banned') {
          sinkNeighbors.add(e.v);
          sinkNeighbors.add(e.u);
        }
      }
      for (const n of NODES) {
        if (n.kind === 'banned' && nodeActiveInMode(n, mode)) sinkNeighbors.add(n.idx);
      }
    }

    // Precompute severed poison-edge endpoints for Wins filter
    const winCutEndpoints = new Set();
    if (filt === 'wins' && mode === 'diff') {
      for (const e of EDGES) {
        if (e.cut && e.status === 'eliminated') {
          winCutEndpoints.add(e.u);
          winCutEndpoints.add(e.v);
        }
      }
    }

    for (const n of NODES) {
      if (!nodeActiveInMode(n, mode)) continue;
      const b = nodeBlast(n, mode);
      let keep = true;
      if (filt === 'poison') {
        keep = nodeDisplayStatus(n, mode) !== 'clean' || n.kind === 'banned';
      } else if (filt === 'wins') {
        if (mode === 'diff') {
          keep = n.status === 'eliminated'
            || n.lostSinks.length > 0
            || winCutEndpoints.has(n.idx)
            || (n.kind === 'banned' && n.bBlast > n.aBlast);
        } else {
          keep = n.status === 'eliminated' || n.lostSinks.length > 0;
        }
      } else if (filt === 'sinks') {
        keep = sinkNeighbors.has(n.idx);
      } else if (filt === 'core') {
        keep = CORE_REACH.has(n.idx);
      }
      if (keep && minB > 0 && n.kind !== 'banned' && b < minB) {
        keep = false;
      }
      if (keep) vis.add(n.idx);
    }

    // If 'wins' has eliminated nodes, also include the banned sinks they used to reach
    if (filt === 'wins' && vis.size > 0) {
      for (const e of EDGES) {
        if (!edgeActiveInMode(e, mode)) continue;
        if (vis.has(e.u) && NODES[e.v].kind === 'banned' && nodeActiveInMode(NODES[e.v], mode)) {
          vis.add(e.v);
        }
      }
    }

    // Always keep selected node visible if active in mode
    if (state.selected >= 0 && nodeActiveInMode(NODES[state.selected], mode)) {
      vis.add(state.selected);
    }

    // Fallback: if filter produces 0 nodes (e.g. Wins on a regression-only graph), stay empty cleanly
    const vEdges = [];
    for (const e of EDGES) {
      if (!edgeActiveInMode(e, mode)) continue;
      if (vis.has(e.u) && vis.has(e.v)) vEdges.push(e);
    }

    state.visibleNodes = vis;
    state.visList = Array.from(vis).map(i => NODES[i]);
    state.visibleEdges = vEdges;
    computeNodeRadii();
    updateKPIs();
  }

  // =========================================================================
  // 3 Layouts: Depth Columns, Clustered Force, Radial Poison
  // =========================================================================

  function computeLayout(animate) {
    const nodes = state.visList;
    for (const n of nodes) {
      n.sx = n.x;
      n.sy = n.y;
    }

    if (nodes.length === 0) {
      state.layoutMeta = null;
      return;
    }

    if (state.layout === 'columns') {
      layoutColumns(nodes);
    } else if (state.layout === 'clusters') {
      layoutClusters(nodes);
    } else {
      layoutRadial(nodes);
    }

    if (!animate) {
      for (const n of nodes) {
        n.x = n.tx;
        n.y = n.ty;
      }
      state.animT = 1;
    } else {
      state.animT = 0;
      state.animStart = performance.now();
    }
    requestDraw();
  }

  function layoutColumns(nodes) {
    // Group visible nodes by column depth; compact sparse deep tail (>=7) into a single Hop 7+ column
    const rawCols = new Map();
    const maxProjD = Math.max(0, ...nodes.filter(n => n.kind === 'public' || n.kind === 'internal').map(n => n.depth));
    const tailCap = maxProjD > 7 ? 7 : maxProjD;
    for (const n of nodes) {
      let c = n.depth;
      if (n.kind === 'public' || n.kind === 'internal') {
        c = Math.min(n.depth, tailCap);
      } else if (n.kind === 'stdlib') {
        c = tailCap + 1;
      } else {
        c = tailCap + 2;
      }
      if (!rawCols.has(c)) rawCols.set(c, []);
      rawCols.get(c).push(n);
    }
    const sortedDepths = Array.from(rawCols.keys()).sort((a, b) => a - b);
    const numCols = sortedDepths.length;
    const colGap = numCols <= 6 ? 210 : numCols <= 9 ? 172 : 152;
    const totalW = Math.max(0, (numCols - 1) * colGap);
    const colLabels = [];

    sortedDepths.forEach((d, ci) => {
      const col = rawCols.get(d);
      const isBannedCol = col.every(n => n.kind === 'banned');
      const isStdCol = col.every(n => n.kind === 'stdlib');
      col.sort((a, b) => {
        if (a.group !== b.group) return a.group < b.group ? -1 : 1;
        const db = nodeBlast(b, state.mode) - nodeBlast(a, state.mode);
        if (db !== 0) return db;
        return a.id < b.id ? -1 : 1;
      });

      const baseX = -totalW / 2 + ci * colGap;
      // Adaptive vertical spacing & gentle 2-lane stagger for dense columns
      const stagger = !isBannedCol && col.length > 42;
      const stepY = isBannedCol ? 40 : col.length > 90 ? 11.5 : col.length > 45 ? 14 : col.length > 20 ? 19.5 : 28;
      const totalH = (col.length - 1) * stepY;

      col.forEach((n, idx) => {
        const laneOffset = stagger ? ((idx % 2 === 0 ? -1 : 1) * 19) : 0;
        n.tx = baseX + laneOffset;
        n.ty = -totalH / 2 + idx * stepY;
      });

      let lbl = isBannedCol ? 'Banned Sinks'
        : isStdCol ? 'Stdlib'
        : (d === 0 ? 'Entrypoints' : (d === tailCap && maxProjD > tailCap ? 'Hop ' + tailCap + '+' : 'Hop ' + d));
      colLabels.push({
        x: baseX,
        topY: -totalH / 2 - 26,
        bottomY: totalH / 2 + 20,
        label: lbl + ' (' + col.length + ')',
        isBanned: isBannedCol
      });
    });

    state.layoutMeta = { type: 'columns', colLabels };
  }

  function layoutClusters(nodes) {
    // Cluster by folder group; put Banned Sinks in their own highlighted cluster
    const byCluster = new Map();
    for (const n of nodes) {
      const cname = n.kind === 'banned' ? 'Banned Sinks' : n.group;
      if (!byCluster.has(cname)) byCluster.set(cname, []);
      byCluster.get(cname).push(n);
    }

    const clusters = Array.from(byCluster.entries()).sort((a, b) => {
      if (a[0] === 'Banned Sinks') return -1;
      if (b[0] === 'Banned Sinks') return 1;
      return b[1].length - a[1].length;
    });

    // Place cluster centers in non-overlapping layout
    const centers = new Map();
    const radii = new Map();
    clusters.forEach(([cname, list]) => {
      list.sort((a, b) => nodeBlast(b, state.mode) - nodeBlast(a, state.mode));
      const rad = Math.max(44, Math.sqrt(list.length) * 19 + 22);
      radii.set(cname, rad);
    });

    const ringClusters = clusters.filter(([c]) => c !== 'Banned Sinks');
    const bannedRad = radii.get('Banned Sinks') || 0;
    if (bannedRad > 0) {
      centers.set('Banned Sinks', { x: 0, y: 0 });
    }

    const nRing = ringClusters.length;
    const sumPerim = ringClusters.reduce((acc, [c]) => acc + radii.get(c) * 2 + 46, 0);
    const orbitR = Math.max(bannedRad + 165, sumPerim / (2 * Math.PI) + 40);

    let angle = -Math.PI / 2;
    ringClusters.forEach(([cname], i) => {
      const r = radii.get(cname);
      const frac = (r * 2 + 46) / Math.max(1, sumPerim);
      const midA = angle + frac * Math.PI;
      const rx = nRing <= 1 ? (bannedRad > 0 ? orbitR : 0) : Math.cos(midA) * orbitR * 1.18;
      const ry = nRing <= 1 ? 0 : Math.sin(midA) * orbitR * 0.92;
      centers.set(cname, { x: rx, y: ry });
      angle += frac * Math.PI * 2;
    });

    // Initialize golden-angle phyllotaxis spiral per cluster
    const golden = Math.PI * (3 - Math.sqrt(5));
    const nodeCluster = new Map();
    for (const [cname, list] of clusters) {
      const c = centers.get(cname);
      const maxR = radii.get(cname) - 12;
      list.forEach((n, i) => {
        nodeCluster.set(n.idx, cname);
        if (list.length === 1) {
          n.tx = c.x;
          n.ty = c.y;
        } else {
          const frac = Math.sqrt((i + 0.5) / list.length);
          const a = i * golden;
          n.tx = c.x + Math.cos(a) * frac * maxR;
          n.ty = c.y + Math.sin(a) * frac * maxR;
        }
      });
    }

    // Fast bounded deterministic settlement (28 steps): pull along edges + cluster gravity + collision
    const visSet = state.visibleNodes;
    const vEdges = state.visibleEdges;
    const fx = new Float64Array(NODES.length);
    const fy = new Float64Array(NODES.length);
    for (let iter = 0; iter < 28; iter++) {
      fx.fill(0);
      fy.fill(0);
      const cooling = 1 - iter / 32;
      // Gentle edge attraction (capped)
      for (const e of vEdges) {
        const a = NODES[e.u], b = NODES[e.v];
        const dx = b.tx - a.tx, dy = b.ty - a.ty;
        const d = Math.hypot(dx, dy) || 1;
        const w = e.statusCode !== 0 ? 0.018 : 0.006;
        const f = Math.min(8, d * w);
        const gx = (dx / d) * f, gy = (dy / d) * f;
        fx[a.idx] += gx; fy[a.idx] += gy;
        fx[b.idx] -= gx; fy[b.idx] -= gy;
      }
      // Cluster gravity + intra-cluster pairwise collision
      for (const [cname, list] of clusters) {
        const c = centers.get(cname);
        const maxR = radii.get(cname) - 6;
        for (let i = 0; i < list.length; i++) {
          const a = list[i];
          fx[a.idx] += (c.x - a.tx) * 0.09;
          fy[a.idx] += (c.y - a.ty) * 0.09;
          // Local repulsion within same cluster
          const limit = Math.min(list.length, i + 26);
          for (let j = i + 1; j < limit; j++) {
            const b = list[j];
            let dx = a.tx - b.tx, dy = a.ty - b.ty;
            let d2 = dx * dx + dy * dy;
            const minD = a.r + b.r + 7;
            if (d2 < minD * minD) {
              const d = Math.sqrt(d2) || 0.5;
              const push = (minD - d) * 0.42;
              const px = (dx / d) * push, py = (dy / d) * push;
              fx[a.idx] += px; fy[a.idx] += py;
              fx[b.idx] -= px; fy[b.idx] -= py;
            }
          }
        }
        for (const n of list) {
          n.tx += Math.max(-14, Math.min(14, fx[n.idx])) * cooling;
          n.ty += Math.max(-14, Math.min(14, fy[n.idx])) * cooling;
          const dx = n.tx - c.x, dy = n.ty - c.y;
          const dist = Math.hypot(dx, dy);
          if (dist > maxR) {
            n.tx = c.x + (dx / dist) * maxR;
            n.ty = c.y + (dy / dist) * maxR;
          }
        }
      }
    }

    const halos = clusters.map(([cname, list]) => {
      const c = centers.get(cname);
      return {
        x: c.x,
        y: c.y,
        r: radii.get(cname) + 12,
        label: cname + ' (' + list.length + ')',
        isBanned: cname === 'Banned Sinks'
      };
    });
    state.layoutMeta = { type: 'clusters', halos };
  }

  function layoutRadial(nodes) {
    // Reverse-BFS hop distance from banned sinks
    const vis = state.visibleNodes;
    const adjIn = ADJ[state.mode].inn;
    const hop = new Map();
    const srcSink = new Map();
    const q = [];

    const bannedList = nodes.filter(n => n.kind === 'banned').sort((a, b) => nodeBlast(b, state.mode) - nodeBlast(a, state.mode));
    bannedList.forEach(b => {
      hop.set(b.idx, 0);
      srcSink.set(b.idx, b.idx);
      q.push(b.idx);
    });

    let head = 0;
    while (head < q.length) {
      const cur = q[head++];
      const h = hop.get(cur);
      const s = srcSink.get(cur);
      for (const e of adjIn[cur]) {
        if (!vis.has(e.u)) continue;
        if (!hop.has(e.u)) {
          hop.set(e.u, h + 1);
          srcSink.set(e.u, s);
          q.push(e.u);
        }
      }
    }

    // Group into concentric rings: 0=banned, 1..4=poison hops, 5=clean outer halo
    const rings = new Map();
    const MAX_POISON_RING = 4;
    for (const n of nodes) {
      const h = hop.has(n.idx) ? Math.min(hop.get(n.idx), MAX_POISON_RING) : MAX_POISON_RING + 1;
      if (!rings.has(h)) rings.set(h, []);
      rings.get(h).push(n);
    }

    // Assign angular order to banned sinks first
    const sinkAngles = new Map();
    const bCount = bannedList.length;
    const r0 = bCount <= 1 ? 0 : Math.max(46, bCount * 10);
    bannedList.forEach((b, i) => {
      const a = -Math.PI / 2 + (i / Math.max(1, bCount)) * Math.PI * 2;
      sinkAngles.set(b.idx, a);
      b.tx = Math.cos(a) * r0;
      b.ty = Math.sin(a) * r0;
    });

    const ringGuides = [];
    if (bCount > 0) ringGuides.push({ r: r0 + 24, label: 'Banned Sinks' });

    let prevR = r0 + 26;
    for (let h = 1; h <= MAX_POISON_RING + 1; h++) {
      const list = rings.get(h);
      if (!list || list.length === 0) continue;
      list.sort((a, b) => {
        const sa = sinkAngles.get(srcSink.get(a.idx)) ?? 99;
        const sb = sinkAngles.get(srcSink.get(b.idx)) ?? 99;
        if (Math.abs(sa - sb) > 1e-6) return sa - sb;
        if (a.group !== b.group) return a.group < b.group ? -1 : 1;
        return nodeBlast(b, state.mode) - nodeBlast(a, state.mode);
      });

      const neededCircum = list.length * 15;
      const ringR = Math.max(prevR + 82, neededCircum / (2 * Math.PI));
      const useSubRing = list.length > 75;
      list.forEach((n, i) => {
        const a = -Math.PI / 2 + (i / list.length) * Math.PI * 2;
        const dr = useSubRing ? ((i % 2 === 0 ? -1 : 1) * 16) : 0;
        n.tx = Math.cos(a) * (ringR + dr);
        n.ty = Math.sin(a) * (ringR + dr);
      });

      const lbl = h === 1 ? '1 hop · Direct Culprits'
        : h <= MAX_POISON_RING ? (h === MAX_POISON_RING ? h + '+ hops' : h + ' hops')
        : 'Clean / Uninfected';
      ringGuides.push({ r: ringR, label: lbl + ' (' + list.length + ')' });
      prevR = ringR + (useSubRing ? 22 : 10);
    }

    state.layoutMeta = { type: 'radial', ringGuides };
  }

  // =========================================================================
  // Focus / Transitive Highlight & Shortest Poison Chain BFS
  // =========================================================================

  function computeFocus(rootIdx) {
    if (rootIdx < 0) return null;
    const vis = state.visibleNodes;
    const adj = ADJ[state.mode];

    const upDist = new Map();
    const downDist = new Map();
    const directUp = new Set();
    const directDown = new Set();

    // Upstream BFS (importers)
    const uq = [rootIdx];
    upDist.set(rootIdx, 0);
    let h = 0;
    while (h < uq.length) {
      const cur = uq[h++];
      const d = upDist.get(cur);
      for (const e of adj.inn[cur]) {
        if (!vis.has(e.u)) continue;
        if (cur === rootIdx) directUp.add(e.u);
        if (!upDist.has(e.u)) {
          upDist.set(e.u, d + 1);
          uq.push(e.u);
        }
      }
    }

    // Downstream BFS (includes)
    const dq = [rootIdx];
    downDist.set(rootIdx, 0);
    h = 0;
    while (h < dq.length) {
      const cur = dq[h++];
      const d = downDist.get(cur);
      for (const e of adj.out[cur]) {
        if (!vis.has(e.v)) continue;
        if (cur === rootIdx) directDown.add(e.v);
        if (!downDist.has(e.v)) {
          downDist.set(e.v, d + 1);
          dq.push(e.v);
        }
      }
    }

    return { root: rootIdx, upDist, downDist, directUp, directDown };
  }

  function findShortestPoisonChain(startIdx, whichMode) {
    const adj = ADJ[whichMode].out;
    if (NODES[startIdx].kind === 'banned') return [startIdx];
    const parent = new Map();
    parent.set(startIdx, -1);
    const q = [startIdx];
    let h = 0;
    while (h < q.length) {
      const cur = q[h++];
      for (const e of adj[cur]) {
        if (parent.has(e.v)) continue;
        parent.set(e.v, cur);
        if (NODES[e.v].kind === 'banned') {
          const chain = [];
          let x = e.v;
          while (x !== -1) {
            chain.push(x);
            x = parent.get(x);
          }
          chain.reverse();
          return chain;
        }
        q.push(e.v);
      }
    }
    return [];
  }

  // =========================================================================
  // Canvas Rendering Engine (HiDPI 60fps)
  // =========================================================================

  const canvas = document.getElementById('graphCanvas');
  const ctx = canvas.getContext('2d');
  let cw = 720, ch = 540, dpr = 1;

  function resizeCanvas() {
    const rect = canvas.parentElement.getBoundingClientRect();
    cw = Math.max(100, Math.floor(rect.width));
    ch = Math.max(100, Math.floor(rect.height));
    dpr = Math.min(2.5, window.devicePixelRatio || 1);
    canvas.width = Math.round(cw * dpr);
    canvas.height = Math.round(ch * dpr);
    requestDraw();
  }

  function worldToScreen(wx, wy) {
    return [wx * state.cam.k + state.cam.x, wy * state.cam.k + state.cam.y];
  }

  function screenToWorld(sx, sy) {
    return [(sx - state.cam.x) / state.cam.k, (sy - state.cam.y) / state.cam.k];
  }

  function fitView(animate) {
    const nodes = state.visList;
    if (nodes.length === 0) return;
    let minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity;
    for (const n of nodes) {
      const x = animate ? n.tx : n.x;
      const y = animate ? n.ty : n.y;
      if (x - n.r < minX) minX = x - n.r;
      if (x + n.r > maxX) maxX = x + n.r;
      if (y - n.r < minY) minY = y - n.r;
      if (y + n.r > maxY) maxY = y + n.r;
    }
    const padX = 56, padY = 52;
    const spanX = Math.max(80, maxX - minX);
    const spanY = Math.max(80, maxY - minY);
    const k = Math.max(0.14, Math.min(2.4, Math.min((cw - padX * 2) / spanX, (ch - padY * 2) / spanY)));
    const cx = (minX + maxX) / 2;
    const cy = (minY + maxY) / 2;
    const target = { x: cw / 2 - cx * k, y: ch / 2 - cy * k, k };
    if (animate) {
      state.targetCam = target;
    } else {
      state.cam = target;
      state.targetCam = null;
    }
    requestDraw();
  }

  function panToNode(idx) {
    const n = NODES[idx];
    if (!n) return;
    const k = Math.max(state.cam.k, 1.15);
    // Offset slightly left if inspector drawer is open
    const shiftX = state.selected >= 0 ? -Math.min(130, cw * 0.16) : 0;
    state.targetCam = { x: cw / 2 + shiftX - n.tx * k, y: ch / 2 - n.ty * k, k };
    requestDraw();
  }

  function requestDraw() {
    state.dirty = true;
    if (!state.rafId) {
      state.rafId = requestAnimationFrame(tick);
    }
  }

  function tick(now) {
    state.rafId = 0;
    let keepGoing = false;

    if (state.animT < 1) {
      const elapsed = now - state.animStart;
      const raw = Math.min(1, elapsed / 420);
      const ease = 1 - Math.pow(1 - raw, 3);
      for (const n of state.visList) {
        n.x = n.sx + (n.tx - n.sx) * ease;
        n.y = n.sy + (n.ty - n.sy) * ease;
      }
      state.animT = raw;
      if (raw < 1) keepGoing = true;
    }

    if (state.targetCam) {
      const c = state.cam, t = state.targetCam;
      c.x += (t.x - c.x) * 0.2;
      c.y += (t.y - c.y) * 0.2;
      c.k += (t.k - c.k) * 0.2;
      if (Math.abs(t.x - c.x) < 0.4 && Math.abs(t.y - c.y) < 0.4 && Math.abs(t.k - c.k) < 0.002) {
        state.cam = { ...t };
        state.targetCam = null;
      } else {
        keepGoing = true;
      }
    }

    draw();
    state.dirty = false;
    if (keepGoing) {
      state.rafId = requestAnimationFrame(tick);
    }
  }

  function drawEdgeCurve(a, b, layout) {
    const x1 = a.x, y1 = a.y, x2 = b.x, y2 = b.y;
    const dx = x2 - x1, dy = y2 - y1;
    let cpx, cpy;
    if (layout === 'columns') {
      if (Math.abs(dx) < 35) {
        cpx = x1 + Math.max(26, Math.abs(dy) * 0.22);
        cpy = (y1 + y2) * 0.5;
      } else {
        cpx = (x1 + x2) * 0.5;
        cpy = y1 * 0.65 + y2 * 0.35;
      }
    } else {
      // Gentle bundling bow toward origin
      cpx = (x1 + x2) * 0.42;
      cpy = (y1 + y2) * 0.42;
    }
    ctx.moveTo(x1, y1);
    ctx.quadraticCurveTo(cpx, cpy, x2, y2);
    return [cpx, cpy];
  }

  function drawArrowHead(cpx, cpy, bx, by, r, color, lw) {
    const ang = Math.atan2(by - cpy, bx - cpx);
    const tipX = bx - Math.cos(ang) * (r + 2.5);
    const tipY = by - Math.sin(ang) * (r + 2.5);
    const sz = Math.max(4.5, 3.5 + lw * 1.4);
    ctx.beginPath();
    ctx.moveTo(tipX, tipY);
    ctx.lineTo(tipX - Math.cos(ang - 0.42) * sz, tipY - Math.sin(ang - 0.42) * sz);
    ctx.lineTo(tipX - Math.cos(ang + 0.42) * sz, tipY - Math.sin(ang + 0.42) * sz);
    ctx.closePath();
    ctx.fillStyle = color;
    ctx.fill();
  }

  function draw() {
    ctx.save();
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.fillStyle = COLORS.bg;
    ctx.fillRect(0, 0, cw, ch);

    if (state.visList.length === 0) {
      ctx.fillStyle = COLORS.muted;
      ctx.font = '600 13px -apple-system, BlinkMacSystemFont, sans-serif';
      ctx.textAlign = 'center';
      ctx.fillText('No headers match the current filter / blast threshold.', cw / 2, ch / 2);
      ctx.restore();
      return;
    }

    const cam = state.cam;
    const focus = state.focus;
    const searchQ = state.search.trim().toLowerCase();
    const layout = state.layout;

    // World space transform
    ctx.translate(cam.x, cam.y);
    ctx.scale(cam.k, cam.k);

    // 1. Layout background guides
    drawLayoutGuides();

    // 2. Edges
    const edges = state.visibleEdges;
    const invK = 1 / Math.max(0.35, cam.k);

    if (!focus) {
      // Fast batched default rendering (zero hairball!)
      ctx.lineCap = 'round';
      // Pass A: Clean edges (very subtle)
      ctx.beginPath();
      let cleanCount = 0;
      for (const e of edges) {
        if (edgeDisplayStatus(e, state.mode) === 'clean') {
          drawEdgeCurve(NODES[e.u], NODES[e.v], layout);
          cleanCount++;
        }
      }
      if (cleanCount > 0) {
        ctx.strokeStyle = 'rgba(110, 118, 129, 0.11)';
        ctx.lineWidth = Math.min(1.4, 0.75 * invK);
        ctx.stroke();
      }

      // Pass B: Poison-critical edges grouped by status
      const buckets = {
        remaining: [],
        eliminatedSolid: [],
        eliminatedCut: [],
        added: []
      };
      for (const e of edges) {
        const st = edgeDisplayStatus(e, state.mode);
        if (st === 'remaining') buckets.remaining.push(e);
        else if (st === 'eliminated') {
          if (e.cut) buckets.eliminatedCut.push(e);
          else buckets.eliminatedSolid.push(e);
        } else if (st === 'added') buckets.added.push(e);
      }

      const strokeBucket = (list, color, alpha, lw, dashed) => {
        if (!list.length) return;
        ctx.save();
        ctx.globalAlpha = alpha;
        ctx.strokeStyle = color;
        ctx.lineWidth = Math.min(2.6, lw * invK);
        if (dashed) ctx.setLineDash([5 * invK, 3.5 * invK]);
        ctx.beginPath();
        for (const e of list) drawEdgeCurve(NODES[e.u], NODES[e.v], layout);
        ctx.stroke();
        ctx.restore();
      };

      const remAlpha = Math.max(0.11, Math.min(0.45, 3.6 / Math.sqrt(Math.max(1, buckets.remaining.length))));
      const elimAlpha = Math.max(0.32, Math.min(0.62, 4.5 / Math.sqrt(Math.max(1, buckets.eliminatedSolid.length))));
      strokeBucket(buckets.remaining, COLORS.remaining, remAlpha, 1.1, false);
      strokeBucket(buckets.eliminatedSolid, COLORS.eliminated, elimAlpha, 1.35, false);
      strokeBucket(buckets.eliminatedCut, COLORS.eliminated, 0.86, 1.85, true);
      strokeBucket(buckets.added, COLORS.added, 0.72, 1.5, false);
    } else {
      // Focused rendering: dim unrelated edges to 2.5%, crisp-highlight upstream & downstream!
      const { root, upDist, downDist } = focus;
      ctx.beginPath();
      for (const e of edges) {
        const isUp = upDist.has(e.u) && upDist.has(e.v) && e.u !== root;
        const isDown = downDist.has(e.u) && downDist.has(e.v) && e.v !== root;
        if (!isUp && !isDown) {
          drawEdgeCurve(NODES[e.u], NODES[e.v], layout);
        }
      }
      ctx.strokeStyle = 'rgba(110, 118, 129, 0.025)';
      ctx.lineWidth = Math.min(1.2, 0.7 * invK);
      ctx.stroke();

      // Highlighted edges (transitive first, then direct on top)
      const hiEdges = [];
      for (const e of edges) {
        const isUp = upDist.has(e.u) && upDist.has(e.v) && e.u !== root;
        const isDown = downDist.has(e.u) && downDist.has(e.v) && e.v !== root;
        if (!isUp && !isDown) continue;
        const isDirect = (e.u === root || e.v === root);
        hiEdges.push({ e, isUp, isDown, isDirect });
      }
      hiEdges.sort((a, b) => (a.isDirect ? 1 : 0) - (b.isDirect ? 1 : 0));

      for (const item of hiEdges) {
        const { e, isUp, isDown, isDirect } = item;
        const st = edgeDisplayStatus(e, state.mode);
        let color = COLORS.up;
        if (isDown) {
          if (st === 'eliminated') color = COLORS.eliminated;
          else if (st === 'remaining') color = COLORS.remaining;
          else if (st === 'added') color = COLORS.added;
          else color = COLORS.downClean;
        }
        const lw = Math.min(3.2, (isDirect ? 2.1 : 1.25) * invK);
        ctx.save();
        ctx.globalAlpha = isDirect ? 0.94 : 0.56;
        ctx.strokeStyle = color;
        ctx.lineWidth = lw;
        if (state.mode === 'diff' && e.cut) ctx.setLineDash([5 * invK, 3 * invK]);
        ctx.beginPath();
        const [cpx, cpy] = drawEdgeCurve(NODES[e.u], NODES[e.v], layout);
        ctx.stroke();
        ctx.setLineDash([]);
        if (isDirect || cam.k >= 0.65 || hiEdges.length < 90) {
          drawArrowHead(cpx, cpy, NODES[e.v].x, NODES[e.v].y, NODES[e.v].r, color, lw);
        }
        ctx.restore();
      }
    }

    // 3. Nodes
    for (const n of state.visList) {
      let alpha = 1.0;
      let isFocusNode = false;
      if (focus) {
        const inF = focus.upDist.has(n.idx) || focus.downDist.has(n.idx);
        alpha = inF ? 1.0 : 0.10;
        isFocusNode = inF;
      } else if (searchQ && !n.id.toLowerCase().includes(searchQ)) {
        alpha = 0.16;
      }

      const col = nodeColor(n, state.mode);
      const isSel = n.idx === state.selected;
      const isHov = n.idx === state.hovered;
      const r = n.r;

      ctx.save();
      ctx.globalAlpha = alpha;

      if (isSel || isHov) {
        ctx.beginPath();
        ctx.arc(n.x, n.y, r + 5 * invK, 0, Math.PI * 2);
        ctx.fillStyle = isSel ? 'rgba(88, 166, 255, 0.24)' : 'rgba(230, 237, 243, 0.16)';
        ctx.fill();
      }

      if (n.kind === 'banned') {
        // Diamond badge for banned sinks
        ctx.beginPath();
        ctx.moveTo(n.x, n.y - r * 1.15);
        ctx.lineTo(n.x + r * 1.15, n.y);
        ctx.lineTo(n.x, n.y + r * 1.15);
        ctx.lineTo(n.x - r * 1.15, n.y);
        ctx.closePath();
        ctx.fillStyle = (state.mode === 'diff' && n.status === 'eliminated') ? '#12261e' : '#2f1619';
        ctx.fill();
        ctx.strokeStyle = col;
        ctx.lineWidth = Math.max(1.5, 2.0 * invK);
        if (state.mode === 'diff' && n.status === 'eliminated') ctx.setLineDash([3 * invK, 2 * invK]);
        ctx.stroke();
        ctx.setLineDash([]);
      } else if (n.kind === 'stdlib') {
        // Rounded square for non-banned stdlib
        const s = r * 1.65;
        ctx.beginPath();
        ctx.rect(n.x - s / 2, n.y - s / 2, s, s);
        ctx.fillStyle = col;
        ctx.fill();
        ctx.strokeStyle = '#0d1117';
        ctx.lineWidth = 0.9 * invK;
        ctx.stroke();
      } else {
        // Circle for project headers (public gets crisp rim; partial-win shed-sink headers get emerald ring!)
        const isPartialWin = state.mode === 'diff' && n.status === 'remaining' && n.lostSinks.length > 0;
        ctx.beginPath();
        ctx.arc(n.x, n.y, r, 0, Math.PI * 2);
        ctx.fillStyle = col;
        ctx.fill();
        if (isPartialWin || n.kind === 'public' || isSel || isHov || isFocusNode) {
          ctx.strokeStyle = isSel ? '#ffffff'
            : isHov ? '#e6edf3'
            : isPartialWin ? COLORS.eliminated
            : (n.kind === 'public' ? '#e6edf3aa' : '#0d1117');
          ctx.lineWidth = (isSel ? 2.2 : isPartialWin ? 1.85 : n.kind === 'public' ? 1.3 : 0.9) * invK;
          ctx.stroke();
        }
      }
      ctx.restore();
    }

    ctx.restore();

    // 4. Screen-space crisp labels + hop badges (collision-culled!)
    if (state.showLabels || focus) {
      drawScreenLabels();
    }
  }

  function drawLayoutGuides() {
    const meta = state.layoutMeta;
    if (!meta) return;
    const invK = 1 / Math.max(0.4, state.cam.k);
    ctx.save();

    if (meta.type === 'columns') {
      ctx.font = `700 ${Math.min(13, 10.5 * invK)}px -apple-system, BlinkMacSystemFont, sans-serif`;
      ctx.textAlign = 'center';
      for (const c of meta.colLabels) {
        ctx.strokeStyle = c.isBanned ? 'rgba(248, 81, 73, 0.18)' : 'rgba(48, 54, 61, 0.45)';
        ctx.lineWidth = 1 * invK;
        ctx.setLineDash([4 * invK, 4 * invK]);
        ctx.beginPath();
        ctx.moveTo(c.x, c.topY + 8);
        ctx.lineTo(c.x, c.bottomY);
        ctx.stroke();
        ctx.setLineDash([]);
        ctx.fillStyle = c.isBanned ? '#ff7b72' : '#8b949e';
        ctx.fillText(c.label, c.x, c.topY);
      }
    } else if (meta.type === 'clusters') {
      ctx.font = `700 ${Math.min(14, 11 * invK)}px -apple-system, BlinkMacSystemFont, sans-serif`;
      ctx.textAlign = 'center';
      for (const h of meta.halos) {
        ctx.beginPath();
        ctx.arc(h.x, h.y, h.r, 0, Math.PI * 2);
        ctx.fillStyle = h.isBanned ? 'rgba(248, 81, 73, 0.06)' : 'rgba(88, 166, 255, 0.035)';
        ctx.fill();
        ctx.strokeStyle = h.isBanned ? 'rgba(248, 81, 73, 0.30)' : 'rgba(48, 54, 61, 0.65)';
        ctx.lineWidth = 1.1 * invK;
        ctx.stroke();
        ctx.fillStyle = h.isBanned ? '#ff7b72' : '#8b949e';
        ctx.fillText(h.label, h.x, h.y - h.r - 6 * invK);
      }
    } else if (meta.type === 'radial') {
      ctx.font = `600 ${Math.min(12.5, 10 * invK)}px -apple-system, BlinkMacSystemFont, sans-serif`;
      ctx.textAlign = 'center';
      for (const g of meta.ringGuides) {
        ctx.beginPath();
        ctx.arc(0, 0, g.r, 0, Math.PI * 2);
        ctx.strokeStyle = 'rgba(48, 54, 61, 0.55)';
        ctx.lineWidth = 1 * invK;
        ctx.setLineDash([4 * invK, 4 * invK]);
        ctx.stroke();
        ctx.setLineDash([]);
        ctx.fillStyle = '#8b949e';
        ctx.fillText(g.label, 0, -g.r - 5 * invK);
      }
    }

    ctx.restore();
  }

  function drawScreenLabels() {
    const focus = state.focus;
    const cam = state.cam;
    const searchQ = state.search.trim().toLowerCase();
    const candidates = [];

    for (const n of state.visList) {
      const [sx, sy] = worldToScreen(n.x, n.y);
      if (sx < -80 || sx > cw + 80 || sy < -30 || sy > ch + 30) continue;

      let prio = 0;
      let hopBadge = null;
      if (n.idx === state.selected) prio = 10000;
      else if (n.idx === state.hovered) prio = 9000;
      else if (focus) {
        const upD = focus.upDist.get(n.idx);
        const dnD = focus.downDist.get(n.idx);
        if (upD == null && dnD == null) continue;
        if (n.kind === 'banned') prio = 5000 + nodeBlast(n, state.mode);
        else if (focus.directDown.has(n.idx)) prio = 4000 + nodeBlast(n, state.mode);
        else if (focus.directUp.has(n.idx)) prio = 3500 + nodeBlast(n, state.mode);
        else prio = 1000 + nodeBlast(n, state.mode);
        if (dnD != null && dnD > 0) hopBadge = { txt: '+' + dnD, col: nodeColor(n, state.mode) };
        else if (upD != null && upD > 0) hopBadge = { txt: '\u2212' + upD, col: COLORS.up };
      } else {
        if (searchQ && n.id.toLowerCase().includes(searchQ)) prio = 6000 + nodeBlast(n, state.mode);
        else if (n.kind === 'banned') prio = 5000 + nodeBlast(n, state.mode);
        else if (n.id === 'rfl.hpp' || n.id === 'rfl/json.hpp') prio = 4500;
        else if (cam.k >= 1.35) prio = 200 + nodeBlast(n, state.mode);
        else if (nodeBlast(n, state.mode) >= 12 || n.statusCode !== 0) prio = 100 + nodeBlast(n, state.mode);
        else continue;
      }
      candidates.push({ n, sx, sy, prio, hopBadge });
    }

    candidates.sort((a, b) => b.prio - a.prio);

    ctx.save();
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.font = '600 10px ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace';
    ctx.textBaseline = 'middle';

    const boxes = [];
    const maxLabels = focus ? 48 : (cam.k > 1.6 ? 95 : 46);
    let drawn = 0;

    for (const c of candidates) {
      if (drawn >= maxLabels && c.prio < 5000) break;
      const lbl = (c.n.idx === state.selected || c.n.idx === state.hovered) ? c.n.id : c.n.short;
      const textW = ctx.measureText(lbl).width;
      const badgeW = c.hopBadge ? ctx.measureText(c.hopBadge.txt).width + 8 : 0;
      const sr = c.n.r * cam.k;
      const lx = c.sx + sr + 5;
      const ly = c.sy;
      const bx1 = lx - 2, by1 = ly - 7.5, bx2 = lx + textW + badgeW + 6, by2 = ly + 7.5;

      // Skip if overlapping a higher-priority label (unless selected/hovered)
      if (c.prio < 8000) {
        let hit = false;
        for (const b of boxes) {
          if (!(bx2 < b[0] || bx1 > b[2] || by2 < b[1] || by1 > b[3])) {
            hit = true;
            break;
          }
        }
        if (hit) continue;
      }
      boxes.push([bx1, by1, bx2, by2]);
      drawn++;

      // Pill background for contrast
      ctx.fillStyle = 'rgba(13, 17, 23, 0.84)';
      ctx.fillRect(bx1, by1, bx2 - bx1, by2 - by1);

      if (c.hopBadge) {
        ctx.fillStyle = c.hopBadge.col;
        ctx.fillRect(lx, ly - 6, badgeW - 2, 12);
        ctx.fillStyle = '#0d1117';
        ctx.fillText(c.hopBadge.txt, lx + 3, ly + 0.5);
      }

      ctx.fillStyle = c.n.kind === 'banned' ? '#ff7b72'
        : (c.n.idx === state.selected ? '#ffffff' : '#e6edf3');
      ctx.fillText(lbl, lx + badgeW, ly + 0.5);
    }

    ctx.restore();
  }

  // =========================================================================
  // Pointer Interaction (Pan, Zoom, Hover, Select)
  // =========================================================================

  let dragging = false, moved = false, dragX = 0, dragY = 0;

  function hitTest(sx, sy) {
    const [wx, wy] = screenToWorld(sx, sy);
    let best = -1, bestD2 = Infinity;
    const hitPad = 5 / Math.max(0.3, state.cam.k);
    for (const n of state.visList) {
      const dx = n.x - wx, dy = n.y - wy;
      const d2 = dx * dx + dy * dy;
      const lim = n.r + hitPad;
      if (d2 <= lim * lim && d2 < bestD2) {
        best = n.idx;
        bestD2 = d2;
      }
    }
    return best;
  }

  canvas.addEventListener('mousedown', e => {
    if (e.button !== 0) return;
    dragging = true;
    moved = false;
    dragX = e.clientX;
    dragY = e.clientY;
    state.targetCam = null;
    canvas.classList.add('dragging');
  });

  window.addEventListener('mousemove', e => {
    const rect = canvas.getBoundingClientRect();
    const sx = e.clientX - rect.left;
    const sy = e.clientY - rect.top;

    if (dragging) {
      const dx = e.clientX - dragX;
      const dy = e.clientY - dragY;
      if (Math.abs(dx) > 2 || Math.abs(dy) > 2) moved = true;
      dragX = e.clientX;
      dragY = e.clientY;
      state.cam.x += dx;
      state.cam.y += dy;
      hideTooltip();
      requestDraw();
      return;
    }

    if (sx < 0 || sy < 0 || sx > cw || sy > ch) {
      if (state.hovered !== -1) {
        state.hovered = -1;
        state.focus = state.selected >= 0 ? computeFocus(state.selected) : null;
        canvas.classList.remove('hovering');
        hideTooltip();
        requestDraw();
      }
      return;
    }

    const hit = hitTest(sx, sy);
    if (hit !== state.hovered) {
      state.hovered = hit;
      canvas.classList.toggle('hovering', hit >= 0);
      if (state.selected < 0) {
        state.focus = hit >= 0 ? computeFocus(hit) : null;
      }
      requestDraw();
    }
    if (hit >= 0) {
      showTooltip(NODES[hit], sx, sy);
    } else {
      hideTooltip();
    }
  });

  window.addEventListener('mouseup', e => {
    if (!dragging) return;
    dragging = false;
    canvas.classList.remove('dragging');
    if (!moved) {
      const rect = canvas.getBoundingClientRect();
      const hit = hitTest(e.clientX - rect.left, e.clientY - rect.top);
      selectNode(hit, false);
    }
  });

  canvas.addEventListener('dblclick', e => {
    const rect = canvas.getBoundingClientRect();
    const hit = hitTest(e.clientX - rect.left, e.clientY - rect.top);
    if (hit >= 0) {
      selectNode(hit, true);
    } else {
      fitView(true);
    }
  });

  canvas.addEventListener('wheel', e => {
    e.preventDefault();
    state.targetCam = null;
    const rect = canvas.getBoundingClientRect();
    const sx = e.clientX - rect.left;
    const sy = e.clientY - rect.top;
    const factor = e.deltaY < 0 ? 1.15 : 1 / 1.15;
    zoomAt(sx, sy, factor);
  }, { passive: false });

  function zoomAt(sx, sy, factor) {
    const nk = Math.max(0.12, Math.min(8, state.cam.k * factor));
    const ratio = nk / state.cam.k;
    state.cam.x = sx - (sx - state.cam.x) * ratio;
    state.cam.y = sy - (sy - state.cam.y) * ratio;
    state.cam.k = nk;
    requestDraw();
  }

  // =========================================================================
  // Tooltip & Collapsible Inspector Panel
  // =========================================================================

  const tooltipEl = document.getElementById('tooltip');
  const inspEl = document.getElementById('inspector');
  const inspTitleEl = document.getElementById('inspTitle');
  const inspBodyEl = document.getElementById('inspBody');

  function showTooltip(n, sx, sy) {
    const b = nodeBlast(n, state.mode);
    const st = nodeDisplayStatus(n, state.mode);
    let ppLine = '';
    if (n.kind === 'public' || n.kind === 'internal') {
      if (state.mode === 'diff' && IS_DIFF) {
        const pct = fmtPct(n.bPp, n.aPp);
        ppLine = `PP LOC: <b>${fmtNum(n.bPp)} \u2192 ${fmtNum(n.aPp)}</b>${pct ? ' (' + pct + ')' : ''}<br>`;
      } else {
        const pp = state.mode === 'after' ? n.aPp : n.bPp;
        ppLine = `PP LOC: <b>${fmtNum(pp)}</b><br>`;
      }
    }
    const blastLine = (state.mode === 'diff' && IS_DIFF)
      ? `Blast: <b>${n.bBlast} \u2192 ${n.aBlast}</b> headers`
      : `Blast: <b>${b}</b> headers`;
    const sinks = nodeSinks(n, state.mode);
    const sinkLine = sinks.length ? `<br>Banned: ${escHtml(sinks.slice(0, 4).join(', '))}${sinks.length > 4 ? ' +' + (sinks.length - 4) : ''}` : '';
    tooltipEl.innerHTML =
      `<div class="tt-id">${escHtml(n.id)}</div>` +
      `<div class="tt-meta">${escHtml(n.kind)} \u00b7 ${escHtml(st)} \u00b7 ${escHtml(n.group)}<br>${ppLine}${blastLine}${sinkLine}</div>`;
    tooltipEl.style.display = 'block';
    const tx = Math.min(cw - 240, Math.max(8, sx + 14));
    const ty = Math.min(ch - 95, Math.max(8, sy + 14));
    tooltipEl.style.left = tx + 'px';
    tooltipEl.style.top = ty + 'px';
  }

  function hideTooltip() {
    tooltipEl.style.display = 'none';
  }

  function selectNode(idx, shouldPan) {
    if (idx < 0) {
      state.selected = -1;
      state.focus = state.hovered >= 0 ? computeFocus(state.hovered) : null;
      inspEl.classList.remove('open');
      requestDraw();
      return;
    }

    // Ensure node is visible if jumped via search or inspector chip
    if (!state.visibleNodes.has(idx)) {
      if (!nodeActiveInMode(NODES[idx], state.mode)) {
        setMode('diff');
      }
      if (!state.visibleNodes.has(idx)) {
        state.filter = 'all';
        state.minBlast = 0;
        syncControlsUI();
        recomputeVisible();
        computeLayout(true);
      }
    }

    state.selected = idx;
    state.focus = computeFocus(idx);
    renderInspector(NODES[idx]);
    inspEl.classList.add('open');
    if (shouldPan) {
      panToNode(idx);
    } else {
      // Gently glide node out from behind right-hand Inspector drawer if overlapped
      const [sx] = worldToScreen(NODES[idx].x, NODES[idx].y);
      const inspW = cw >= 1100 ? 348 : 304;
      if (sx > cw - inspW) {
        const shift = (cw - inspW - 26) - sx;
        state.targetCam = { x: state.cam.x + shift, y: state.cam.y, k: state.cam.k };
      }
    }
    requestDraw();
  }

  function statusBadgeHtml(st) {
    if (st === 'eliminated') return '<span class="badge elim">ELIMINATED \u2713</span>';
    if (st === 'remaining') return '<span class="badge rem">POISONED</span>';
    if (st === 'added') return '<span class="badge add">ADDED</span>';
    return '<span class="badge clean">CLEAN</span>';
  }

  function renderInspector(n) {
    inspTitleEl.textContent = n.id;
    const mode = state.mode;
    const st = nodeDisplayStatus(n, mode);
    const focus = state.focus;
    const upCnt = focus ? Math.max(0, focus.upDist.size - 1) : 0;
    const dnCnt = focus ? Math.max(0, focus.downDist.size - 1) : 0;

    // Metric boxes
    let ppHtml = 'n/a';
    if (n.kind === 'public' || n.kind === 'internal') {
      if (IS_DIFF && mode === 'diff') {
        const cls = n.aPp < n.bPp ? 'good' : n.aPp > n.bPp ? 'bad' : '';
        const pct = fmtPct(n.bPp, n.aPp);
        ppHtml = `${fmtNum(n.bPp)} \u2192 <span class="${cls}">${fmtNum(n.aPp)}</span>${pct ? ` <span class="${cls}" style="font-size:10px">(${pct})</span>` : ''}`;
      } else {
        ppHtml = fmtNum(mode === 'after' ? n.aPp : n.bPp);
      }
    }

    let blastHtml = '';
    if (IS_DIFF && mode === 'diff') {
      const cls = n.aBlast < n.bBlast ? 'good' : n.aBlast > n.bBlast ? 'bad' : '';
      blastHtml = `${n.bBlast} \u2192 <span class="${cls}">${n.aBlast}</span>`;
    } else {
      blastHtml = String(nodeBlast(n, mode));
    }

    const inDeg = mode === 'after' ? n.aInDeg : (mode === 'before' ? n.bInDeg : Math.max(n.bInDeg, n.aInDeg));

    // Reaches Banned Sinks (show cured vs remaining vs added in Diff)
    const allSinks = Array.from(new Set([...n.bSinks, ...n.aSinks])).sort();
    let sinksHtml = '';
    if (allSinks.length) {
      const pills = allSinks.map(s => {
        const inB = n.bSinks.includes(s), inA = n.aSinks.includes(s);
        let cls = 'rem', tag = '';
        if (IS_DIFF && mode === 'diff') {
          if (inB && !inA) { cls = 'elim'; tag = ' \u2713'; }
          else if (!inB && inA) { cls = 'add'; tag = ' +'; }
        } else if ((mode === 'before' && !inB) || (mode === 'after' && !inA)) {
          return '';
        }
        const sidx = ID_TO_IDX.get(s);
        return `<button class="nchip ${cls}" data-jump="${sidx ?? -1}">${escHtml(s)}${tag}</button>`;
      }).filter(Boolean).join('');
      if (pills) {
        sinksHtml = `<div><div class="sec-lbl">Reaches Banned Sinks</div><div class="chiplist">${pills}</div></div>`;
      }
    }

    // Shortest Poison Chain(s)
    let chainHtml = '';
    if (n.kind !== 'banned') {
      const blocks = [];
      if (IS_DIFF && mode === 'diff') {
        const aChain = n.aSinks.length ? findShortestPoisonChain(n.idx, 'after') : [];
        const bChain = n.bSinks.length ? findShortestPoisonChain(n.idx, 'before') : [];
        if (bChain.length > 1 && (!aChain.length || bChain.join(',') !== aChain.join(','))) {
          blocks.push({ lbl: aChain.length ? 'Before Poison Chain' : 'Eliminated Poison Chain \u2713', chain: bChain, cls: aChain.length ? '' : 'elim' });
        }
        if (aChain.length > 1) {
          blocks.push({ lbl: 'Active Poison Chain', chain: aChain, cls: 'rem' });
        }
      } else {
        const ch = findShortestPoisonChain(n.idx, mode);
        if (ch.length > 1) blocks.push({ lbl: 'Shortest Poison Chain', chain: ch, cls: 'rem' });
      }
      for (const blk of blocks) {
        const items = blk.chain.map((idx, i) => {
          const nd = NODES[idx];
          const c = nd.kind === 'banned' ? (blk.cls === 'elim' ? 'elim' : 'add') : blk.cls;
          return (i > 0 ? '<span class="chain-arr">\u2192</span>' : '') +
            `<button class="nchip ${c}" data-jump="${idx}">${escHtml(nd.short)}</button>`;
        }).join('');
        chainHtml += `<div><div class="sec-lbl">${escHtml(blk.lbl)}</div><div class="chain">${items}</div></div>`;
      }
    }

    // Direct Included By (importers) & Direct Includes
    const adj = ADJ[mode];
    const importers = adj.inn[n.idx]
      .map(e => ({ idx: e.u, e }))
      .sort((a, b) => nodeBlast(NODES[b.idx], mode) - nodeBlast(NODES[a.idx], mode));
    const includes = adj.out[n.idx]
      .map(e => ({ idx: e.v, e }))
      .sort((a, b) => {
        const pa = NODES[a.idx].kind === 'banned' ? 2 : (nodeDisplayStatus(NODES[a.idx], mode) !== 'clean' ? 1 : 0);
        const pb = NODES[b.idx].kind === 'banned' ? 2 : (nodeDisplayStatus(NODES[b.idx], mode) !== 'clean' ? 1 : 0);
        if (pb !== pa) return pb - pa;
        return nodeBlast(NODES[b.idx], mode) - nodeBlast(NODES[a.idx], mode);
      });

    const renderNeighborList = (label, list, isUp) => {
      if (!list.length) return '';
      const limit = 18;
      const shown = list.slice(0, limit);
      const chips = shown.map(({ idx, e }) => {
        const nd = NODES[idx];
        const est = edgeDisplayStatus(e, mode);
        const cls = isUp ? 'up' : (est === 'eliminated' ? 'elim' : est === 'remaining' ? 'rem' : est === 'added' ? 'add' : '');
        const cutTag = (mode === 'diff' && e.cut) ? ' \u2702' : '';
        return `<button class="nchip ${cls}" data-jump="${idx}" title="${escHtml(nd.id)}">${escHtml(nd.short)}${cutTag}</button>`;
      }).join('');
      const more = list.length > limit
        ? `<button class="more-btn" data-expand="${isUp ? 'up' : 'dn'}">+${list.length - limit} more</button>`
        : '';
      return `<div><div class="sec-lbl">${escHtml(label)} (${list.length})</div><div class="chiplist" data-list="${isUp ? 'up' : 'dn'}">${chips}${more}</div></div>`;
    };

    const shedBadge = (IS_DIFF && mode === 'diff' && n.status === 'remaining' && n.lostSinks.length > 0)
      ? `<span class="badge elim">\u2212${n.lostSinks.length} sink${n.lostSinks.length > 1 ? 's' : ''} \u2713</span>`
      : '';

    inspBodyEl.innerHTML =
      `<div class="badges">${statusBadgeHtml(st)}${shedBadge}<span class="badge">${escHtml(n.kind)}</span><span class="badge">${escHtml(n.group)}</span><span class="badge">depth ${n.depth}</span></div>` +
      `<div class="mgrid">` +
        `<div class="mbox"><div class="ml">PP LOC</div><div class="mv">${ppHtml}</div></div>` +
        `<div class="mbox"><div class="ml">Blast Radius</div><div class="mv">${blastHtml}</div></div>` +
        `<div class="mbox"><div class="ml">Direct Importers</div><div class="mv">${inDeg}</div></div>` +
        `<div class="mbox"><div class="ml">Visible Graph</div><div class="mv">\u2191${upCnt} \u00b7 \u2193${dnCnt}</div></div>` +
      `</div>` +
      sinksHtml +
      chainHtml +
      renderNeighborList('Includes', includes, false) +
      renderNeighborList('Included By', importers, true);

    inspBodyEl.querySelectorAll('[data-jump]').forEach(btn => {
      btn.addEventListener('click', () => {
        const j = parseInt(btn.getAttribute('data-jump'), 10);
        if (j >= 0) selectNode(j, true);
      });
    });

    inspBodyEl.querySelectorAll('[data-expand]').forEach(btn => {
      btn.addEventListener('click', () => {
        const kind = btn.getAttribute('data-expand');
        const fullList = kind === 'up' ? importers : includes;
        const wrap = btn.parentElement;
        wrap.innerHTML = fullList.map(({ idx, e }) => {
          const nd = NODES[idx];
          const est = edgeDisplayStatus(e, mode);
          const cls = kind === 'up' ? 'up' : (est === 'eliminated' ? 'elim' : est === 'remaining' ? 'rem' : est === 'added' ? 'add' : '');
          const cutTag = (mode === 'diff' && e.cut) ? ' \u2702' : '';
          return `<button class="nchip ${cls}" data-jump="${idx}" title="${escHtml(nd.id)}">${escHtml(nd.short)}${cutTag}</button>`;
        }).join('');
        wrap.querySelectorAll('[data-jump]').forEach(b2 => {
          b2.addEventListener('click', () => selectNode(parseInt(b2.getAttribute('data-jump'), 10), true));
        });
      });
    });
  }

  // =========================================================================
  // KPI Bar & Controls Wiring
  // =========================================================================

  function updateKPIs() {
    const mode = state.mode;
    const S = RAW.s || {};
    let projShown = 0, projTotal = 0, poisonedShown = 0, fullWins = 0, shedWins = 0;
    const pps = [];

    for (const n of NODES) {
      if (!nodeActiveInMode(n, mode)) continue;
      if (n.kind === 'public' || n.kind === 'internal') {
        projTotal++;
        if (state.visibleNodes.has(n.idx)) {
          projShown++;
          if (nodeIsPoisonedInMode(n, mode)) poisonedShown++;
          const pp = mode === 'after' ? n.aPp : n.bPp;
          if (pp > 0) pps.push(pp);
        }
        if (n.status === 'eliminated') fullWins++;
        if (n.lostSinks.length > 0) shedWins++;
      }
    }

    let medStr = '-';
    if (IS_DIFF && mode === 'diff') {
      const bp = S.before_median_pp || 0, ap = S.after_median_pp || 0;
      medStr = `${fmtNum(bp)} \u2192 ${fmtNum(ap)}`;
    } else if (pps.length) {
      pps.sort((a, b) => a - b);
      medStr = fmtNum(pps[Math.floor(pps.length / 2)]);
    }

    const totalPoison = mode === 'before' ? (S.before_poisoned ?? poisonedShown)
      : mode === 'after' ? (S.after_poisoned ?? poisonedShown)
      : (S.after_poisoned ?? poisonedShown);

    document.getElementById('kpiHeaders').textContent = `${projShown}/${projTotal}`;
    document.getElementById('kpiEdges').textContent = fmtNum(state.visibleEdges.length);
    document.getElementById('kpiPoison').textContent = (IS_DIFF && mode === 'diff')
      ? `${S.before_poisoned ?? 0} \u2192 ${S.after_poisoned ?? 0}`
      : String(totalPoison);
    const winsEl = document.getElementById('kpiWins');
    winsEl.textContent = shedWins > fullWins ? `${fullWins} cured \u00b7 ${shedWins} shed` : String(fullWins);
    winsEl.parentElement.title = `${fullWins} fully cured headers, ${shedWins} headers shed >=1 banned sink, ${S.eliminated_sinks || 0} banned sink(s) eradicated, ${S.severed_poison_edges || 0} poison edges severed`;
    document.getElementById('kpiMedian').textContent = medStr;
  }

  function setMode(m) {
    if (!IS_DIFF && m !== 'before') return;
    state.mode = m;
    syncControlsUI();
    recomputeVisible();
    if (state.selected >= 0) {
      if (nodeActiveInMode(NODES[state.selected], m)) {
        state.focus = computeFocus(state.selected);
        renderInspector(NODES[state.selected]);
      } else {
        selectNode(-1, false);
      }
    }
    computeLayout(true);
    fitView(true);
  }

  function setLayout(l) {
    state.layout = l;
    syncControlsUI();
    computeLayout(true);
    fitView(true);
  }

  function setFilter(f) {
    state.filter = f;
    syncControlsUI();
    recomputeVisible();
    if (state.selected >= 0) state.focus = computeFocus(state.selected);
    computeLayout(true);
    fitView(true);
  }

  function syncControlsUI() {
    document.querySelectorAll('[data-mode]').forEach(b => b.classList.toggle('active', b.getAttribute('data-mode') === state.mode));
    document.querySelectorAll('[data-layout]').forEach(b => b.classList.toggle('active', b.getAttribute('data-layout') === state.layout));
    document.querySelectorAll('[data-filter]').forEach(b => b.classList.toggle('active', b.getAttribute('data-filter') === state.filter));
    const sl = document.getElementById('blastSlider');
    sl.value = String(state.minBlast);
    document.getElementById('blastVal').textContent = String(state.minBlast);
  }

  // Bind segmented buttons & filter chips
  document.querySelectorAll('[data-mode]').forEach(b => b.addEventListener('click', () => setMode(b.getAttribute('data-mode'))));
  document.querySelectorAll('[data-layout]').forEach(b => b.addEventListener('click', () => setLayout(b.getAttribute('data-layout'))));
  document.querySelectorAll('[data-filter]').forEach(b => b.addEventListener('click', () => setFilter(b.getAttribute('data-filter'))));

  if (!IS_DIFF) {
    document.getElementById('modeSeg').style.display = 'none';
    const winsBtn = document.querySelector('[data-filter="wins"]');
    if (winsBtn) winsBtn.style.display = 'none';
  }

  // Blast slider
  const maxBlastVal = Math.min(250, Math.max(20, ...NODES.filter(n => n.kind !== 'banned').map(n => Math.max(n.bBlast, n.aBlast))));
  const blastSlider = document.getElementById('blastSlider');
  blastSlider.max = String(maxBlastVal);
  blastSlider.addEventListener('input', () => {
    state.minBlast = parseInt(blastSlider.value, 10) || 0;
    document.getElementById('blastVal').textContent = String(state.minBlast);
    recomputeVisible();
    if (state.selected >= 0) state.focus = computeFocus(state.selected);
    computeLayout(false);
    requestDraw();
  });

  // Search box & autocomplete dropdown
  const searchInput = document.getElementById('searchInput');
  const searchClear = document.getElementById('searchClear');
  const searchDd = document.getElementById('searchDd');

  function updateSearchDropdown() {
    const q = searchInput.value.trim().toLowerCase();
    state.search = q;
    searchClear.classList.toggle('show', q.length > 0);
    if (!q) {
      searchDd.classList.remove('open');
      searchDd.innerHTML = '';
      requestDraw();
      return;
    }
    const matches = NODES
      .filter(n => nodeActiveInMode(n, state.mode) && n.id.toLowerCase().includes(q))
      .sort((a, b) => {
        const ae = a.id.toLowerCase() === q ? 2 : a.short.toLowerCase().startsWith(q) ? 1 : 0;
        const be = b.id.toLowerCase() === q ? 2 : b.short.toLowerCase().startsWith(q) ? 1 : 0;
        if (be !== ae) return be - ae;
        return nodeBlast(b, state.mode) - nodeBlast(a, state.mode);
      })
      .slice(0, 12);

    if (!matches.length) {
      searchDd.innerHTML = '<div class="search-item"><span class="sn" style="color:#8b949e">No matching headers</span></div>';
    } else {
      searchDd.innerHTML = matches.map(n => {
        const col = nodeColor(n, state.mode);
        const b = nodeBlast(n, state.mode);
        return `<div class="search-item" data-pick="${n.idx}"><span class="dot" style="background:${col}"></span><span class="sn">${escHtml(n.id)}</span><span class="sb">${b}</span></div>`;
      }).join('');
      searchDd.querySelectorAll('[data-pick]').forEach(el => {
        el.addEventListener('mousedown', e => {
          e.preventDefault();
          const idx = parseInt(el.getAttribute('data-pick'), 10);
          searchDd.classList.remove('open');
          selectNode(idx, true);
        });
      });
    }
    searchDd.classList.add('open');
    requestDraw();
  }

  searchInput.addEventListener('input', updateSearchDropdown);
  searchInput.addEventListener('focus', () => { if (searchInput.value.trim()) updateSearchDropdown(); });
  searchInput.addEventListener('blur', () => setTimeout(() => searchDd.classList.remove('open'), 150));
  searchInput.addEventListener('keydown', e => {
    if (e.key === 'Enter') {
      const first = searchDd.querySelector('[data-pick]');
      if (first) {
        const idx = parseInt(first.getAttribute('data-pick'), 10);
        searchDd.classList.remove('open');
        selectNode(idx, true);
      }
    } else if (e.key === 'Escape') {
      searchInput.value = '';
      updateSearchDropdown();
      searchInput.blur();
    }
  });
  searchClear.addEventListener('click', () => {
    searchInput.value = '';
    updateSearchDropdown();
    searchInput.focus();
  });

  // Zoom / Labels / Close Inspector buttons
  document.getElementById('btnZoomIn').addEventListener('click', () => zoomAt(cw / 2, ch / 2, 1.25));
  document.getElementById('btnZoomOut').addEventListener('click', () => zoomAt(cw / 2, ch / 2, 1 / 1.25));
  document.getElementById('btnFit').addEventListener('click', () => fitView(true));
  const btnLabels = document.getElementById('btnLabels');
  btnLabels.addEventListener('click', () => {
    state.showLabels = !state.showLabels;
    btnLabels.classList.toggle('active', state.showLabels);
    requestDraw();
  });
  document.getElementById('inspClose').addEventListener('click', () => selectNode(-1, false));

  // Keyboard shortcuts
  window.addEventListener('keydown', e => {
    if (document.activeElement === searchInput) return;
    if (e.key === 'Escape') selectNode(-1, false);
    else if (e.key === 'f' || e.key === 'F') fitView(true);
    else if (e.key === '/') { e.preventDefault(); searchInput.focus(); }
    else if (e.key === '1') setLayout('columns');
    else if (e.key === '2') setLayout('clusters');
    else if (e.key === '3') setLayout('radial');
  });

  // Full-browser height expansion ONLY when opened directly (never inside iframes / html_render!)
  const appEl = document.getElementById('app');
  function adaptStandaloneViewport() {
    try {
      if (window.self === window.top && window.innerHeight > 720) {
        appEl.classList.add('full');
        appEl.style.height = Math.max(700, window.innerHeight) + 'px';
      }
    } catch (_e) { /* sandboxed iframe: keep fixed 700px */ }
  }

  const ro = typeof ResizeObserver !== 'undefined'
    ? new ResizeObserver(() => resizeCanvas())
    : null;
  if (ro) ro.observe(canvas.parentElement);
  window.addEventListener('resize', () => {
    adaptStandaloneViewport();
    resizeCanvas();
  });

  // Boot
  adaptStandaloneViewport();
  syncControlsUI();
  recomputeVisible();
  resizeCanvas();
  computeLayout(false);
  fitView(false);
})();
"""


def render_header_graph_html(
    payload: dict[str, Any],
    *,
    title: str | None = None,
) -> str:
    """
    Render a self-contained, 60fps HTML5 `<canvas>` Interactive Header-Poison Graph Explorer.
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
        .replace("<!--", "<\\!--")
    )

    esc_title = html.escape(resolved_title, quote=True)
    esc_sub = html.escape(subtitle, quote=True)
    esc_bl = html.escape(b_lbl, quote=True)
    esc_al = html.escape(a_lbl, quote=True)

    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc_title}</title>
<style>
{_HTML_CSS}
</style>
</head>
<body>
<div class="app" id="app">
  <div class="topbar">
    <div class="row">
      <div class="brand">
        <span class="logo">BSSan</span>
        <span class="title">Header Poison Graph</span>
        <span class="subtitle" title="{esc_sub}">{esc_sub}</span>
      </div>
      <div class="seg mode" id="modeSeg" role="group" aria-label="Diff Mode">
        <button type="button" data-mode="diff" title="Before → After Diff">Diff</button>
        <button type="button" data-mode="before" title="{esc_bl}">Before</button>
        <button type="button" data-mode="after" title="{esc_al}">After</button>
      </div>
      <div class="seg" role="group" aria-label="Graph Layout">
        <button type="button" data-layout="columns" title="Multi-hop topological depth columns (1)">Columns</button>
        <button type="button" data-layout="clusters" title="Folder-clustered force galaxy (2)">Clusters</button>
        <button type="button" data-layout="radial" title="Radial poison hop rings (3)">Radial</button>
      </div>
    </div>
    <div class="row">
      <div class="chips" role="group" aria-label="Filter Headers">
        <button type="button" class="chip" data-filter="all">All</button>
        <button type="button" class="chip" data-filter="poison" title="Poisoned + eliminated headers">Poison+Fix</button>
        <button type="button" class="chip" data-filter="wins" title="Eliminated poison wins">Wins &#x2713;</button>
        <button type="button" class="chip" data-filter="sinks" title="Banned stdlib sinks + direct culprits">Sinks</button>
        <button type="button" class="chip" data-filter="core" title="Core umbrella headers (rfl.hpp / json.hpp)">Core</button>
      </div>
      <div class="search-wrap">
        <input id="searchInput" type="text" placeholder="Search header / &lt;sink&gt;..." autocomplete="off" spellcheck="false">
        <button type="button" class="search-clear" id="searchClear" aria-label="Clear search">&times;</button>
        <div class="search-dd" id="searchDd"></div>
      </div>
      <label class="slider-wrap" title="Minimum transitive blast radius (project headers)">
        <span>Blast &ge;</span>
        <input id="blastSlider" type="range" min="0" max="150" value="0" step="1">
        <span class="slider-val" id="blastVal">0</span>
      </label>
    </div>
  </div>
  <div class="kpi-bar">
    <div class="kpis">
      <span class="kpi">Headers <b id="kpiHeaders">-</b></span>
      <span class="kpi">Edges <b id="kpiEdges">-</b></span>
      <span class="kpi warn">Poisoned <b id="kpiPoison">-</b></span>
      <span class="kpi good">Wins <b id="kpiWins">-</b></span>
      <span class="kpi">Median PP <b id="kpiMedian">-</b></span>
    </div>
    <span class="kpi-hint">Scroll zoom &middot; Drag pan &middot; Click node to inspect</span>
  </div>
  <div class="stage">
    <canvas id="graphCanvas"></canvas>
    <div class="zoom-box">
      <button type="button" id="btnFit" title="Fit graph to view (F)">Fit</button>
      <button type="button" id="btnZoomIn" title="Zoom in">+</button>
      <button type="button" id="btnZoomOut" title="Zoom out">&minus;</button>
      <button type="button" id="btnLabels" class="active" title="Toggle labels">Labels</button>
    </div>
    <div class="legend">
      <span class="lg"><span class="lg-dot" style="background:#3fb950"></span>Cured</span>
      <span class="lg"><span class="lg-dot" style="background:#d29922;box-shadow:0 0 0 1.5px #3fb950"></span>Shed Sink</span>
      <span class="lg"><span class="lg-dash"></span>Cut Edge</span>
      <span class="lg"><span class="lg-dot" style="background:#d29922"></span>Remaining</span>
      <span class="lg"><span class="lg-dot" style="background:#f85149"></span>Added</span>
      <span class="lg"><span class="lg-dot" style="background:#58a6ff"></span>Public</span>
      <span class="lg"><span class="lg-dot" style="background:#6e7681"></span>Internal</span>
      <span class="lg"><span class="lg-dia"></span>Banned Sink</span>
    </div>
    <div class="tooltip" id="tooltip"></div>
    <aside class="inspector" id="inspector" aria-label="Node Inspector">
      <div class="insp-head">
        <div class="insp-title" id="inspTitle"></div>
        <button type="button" class="insp-close" id="inspClose" aria-label="Close inspector">&times;</button>
      </div>
      <div class="insp-body" id="inspBody"></div>
    </aside>
  </div>
</div>
<script id="bssan-graph-data" type="application/json">{wire_json}</script>
<script>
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
    after_g = _load_side(args.after_ref, args.after_dir, args.after_json, args.after_label)

    payload = build_graph_payload(
        before_g,
        after_g,
        before_label=args.before_label,
        after_label=args.after_label,
        title=args.title,
    )
    html_text = render_header_graph_html(payload, title=args.title)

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
