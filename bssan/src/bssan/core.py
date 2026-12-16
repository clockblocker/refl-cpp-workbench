#!/usr/bin/env python3
"""
BSSan Core Engine — Pass 1 (includes + flag-matrix + what-if-drop + zero-extra-compile
Include-DAG cut-edge dominator ranking), Pass 2 (hygiene + guards + clang-tidy +
HeaderBS pitfalls including SIMD intrinsics), Pass 3 (AST/template stats + -ftime-trace +
Peak RSS + ELF symbols + smells), and `compile_commands.json` (`-p/--cdb`) ingestion.

Zero external dependencies; zero coupling to any specific C++ library or harness.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import fnmatch
import json
import os
import re
import shlex
import shutil
import sys
import tempfile
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from .cache import (
    DepHashCache,
    canonicalize_flags,
    compute_include_tree_hash,
    compute_manifest_key,
    extract_user_include_dirs,
    get_tool_signature,
    prepare_pass1_for_cache,
    prepare_pass2_for_cache,
    rehydrate_pass1_from_cache,
    rehydrate_pass2_from_cache,
    resolve_canon_roots,
)
from .trace import (
    COMPILE_PRESETS,
    DEFAULT_TIMEOUT_S,
    SCHEMA_VERSION,
    Colors,
    analyze_pass3_smells,
    detect_include_dirs_for_repo,
    extract_parse_inst_be_ms,
    find_companion_tool,
    fmt_int,
    fmt_kb,
    fmt_mb,
    fmt_ms,
    parse_time_trace,
    rel_display,
    resolve_preset_flags,
    resolve_ref_or_path_readonly,
    run_subprocess_guarded,
    run_timed_subprocess,
    shorten,
    strip_template_args,
)

# SIMD intrinsic umbrella headers cause massive PP LOC blowups under -mavx2 / -march=native.
SIMD_INTRINSIC_HEADERS: tuple[str, ...] = (
    "immintrin.h",
    "x86intrin.h",
    "emmintrin.h",
    "xmmintrin.h",
    "avxintrin.h",
    "arm_neon.h",
    "arm_sve.h",
)

# Heavy stdlib & SIMD umbrella headers that blow up compile times when dragged into public headers.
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

# Extra headers banned under --strict-banned (for ultra-thin schema/trait headers)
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

# C++23 / C++26 headers where bare __has_include(<hdr>) breaks MSVC /std:c++20 /WX (STL4038)
POST_CPP20_STD_HEADERS: set[str] = {
    "expected",
    "flat_map",
    "flat_set",
    "generator",
    "mdspan",
    "print",
    "spanstream",
    "stacktrace",
    "stdfloat",
    "debugging",
    "hazard_pointer",
    "hive",
    "inplace_vector",
    "linalg",
    "rcu",
    "text_encoding",
}

DEFAULT_TIDY_CHECKS = (
    "-*,"
    "misc-include-cleaner,"
    "misc-header-include-cycle,"
    "misc-definitions-in-headers,"
    "misc-anonymous-namespace-in-header,"
    "google-global-names-in-headers"
)

HEADER_EXTS = {".h", ".hpp", ".hh", ".hxx", ".h++"}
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
TOKEN_RE = re.compile(r"[A-Za-z0-9_]+|[^\sA-Za-z0-9_]")
H_LINE_RE = re.compile(r"^(\.+)\s+(.+)$")
STDLIB_HEADER_RE = re.compile(
    r"(?:^|/)(?:include/c\+\+/[^/]+|include/c\+\+/v\d+)/([A-Za-z0-9_]+)$"
)
DIAG_RE = re.compile(
    r"^(.+?):(\d+):(\d+):\s+(warning|error):\s+(.+?)\s+\[([^\]]+)\]\s*$"
)
CLANG_WARN_RE = re.compile(
    r"^(.+?):(\d+):(\d+):\s+(warning|error):\s+(.+?)(?:\s+\[([^\]]+)\])?\s*$"
)
DEFINE_RE = re.compile(r"^\s*#\s*define\s+([A-Za-z_][A-Za-z0-9_]*)")
UNDEF_RE = re.compile(r"^\s*#\s*undef\s+([A-Za-z_][A-Za-z0-9_]*)")
IFNDEF_RE = re.compile(
    r"^\s*#\s*(?:ifndef\s+([A-Za-z_][A-Za-z0-9_]*)|if\s+!\s*defined\s*\(?\s*([A-Za-z_][A-Za-z0-9_]*))"
)
INCLUDE_LINE_RE = re.compile(r'^\s*#\s*include\s*([<"])([^>"]+)[>"]')
SIMD_INCLUDE_RE = re.compile(
    r'^\s*#\s*include\s*[<"]((?:immintrin|x86intrin|emmintrin|xmmintrin|avxintrin|arm_neon|arm_sve)\.h)[>"]'
)
HAS_INCLUDE_RE = re.compile(r"__has_include\s*\(\s*<([A-Za-z0-9_./+-]+)>\s*\)")
CRT_UNSAFE_RE = re.compile(
    r"\b(?:std::)?(getenv|fopen|freopen|localtime|gmtime|ctime|asctime|sprintf|vsprintf|strcpy|strcat|strncpy|strncat|sscanf|tmpnam)\s*\("
)
INVOKE_RESULT_RE = re.compile(r"\bstd::invoke_result(?:_t)?\s*<")
CTYPE_CALL_RE = re.compile(
    r"\bstd::(is(?:alnum|alpha|blank|cntrl|digit|graph|lower|print|punct|space|upper|xdigit)|to(?:lower|upper))\s*\(([^)]+)\)"
)
ALWAYS_INLINE_RE = re.compile(
    r"\b(?:__forceinline|__attribute__\s*\(\s*\(\s*always_inline\s*\)\s*\)|[A-Z0-9_]*ALWAYS_INLINE)\b"
)
STRINGSTREAM_RE = re.compile(r"\bstd::(?:i|o)?stringstream\b")
BLOCK_COMMENT_RE = re.compile(r"/\*.*?\*/", re.S)


def resolve_header_root(path: Path | None) -> Path | None:
    """Resolve --header-root / --root, auto-detecting include/ subdir when present."""
    if path is None:
        return None
    rp = path.resolve()
    inc = rp / "include"
    if inc.is_dir():
        return inc.resolve()
    return rp


def is_system_path(norm_path: str, user_roots: list[str]) -> bool:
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
    m = STDLIB_HEADER_RE.search(norm_path)
    if m and m.group(1) in banned_set:
        return m.group(1)
    base = os.path.basename(norm_path)
    if base in banned_set and "/" in norm_path and "." in base:
        return base
    return None


def _display_system_header(norm_path: str) -> str:
    m = STDLIB_HEADER_RE.search(norm_path)
    if m:
        return f"<{m.group(1)}>"
    return f"<{os.path.basename(norm_path)}>"


# =============================================================================
# Compilation Database (`compile_commands.json` / `-p` / `--cdb`) Ingestion
# =============================================================================

_CDB_SKIP_NEXT = frozenset({"-o", "-MF", "-MT", "-MQ", "-MJ", "-x", "--param"})
_CDB_LAUNCHERS = frozenset({"ccache", "sccache", "distcc", "icecc", "env"})


def extract_flags_from_cdb_entry(entry: dict[str, Any]) -> dict[str, Any]:
    """Extract normalized std, include_dirs, isystem_dirs, defines, and extra_flags."""
    raw_dir = str(entry.get("directory") or ".")
    base_dir = Path(raw_dir)
    if isinstance(entry.get("arguments"), list):
        tokens = [str(t) for t in entry["arguments"]]
    else:
        cmd_str = str(entry.get("command") or "")
        tokens = shlex.split(cmd_str) if cmd_str else []

    # Strip launcher & compiler binary at index 0
    idx = 0
    while idx < len(tokens) and Path(tokens[idx]).name in _CDB_LAUNCHERS:
        idx += 1
    if idx < len(tokens):
        idx += 1  # compiler executable

    file_str = str(entry.get("file") or "")
    file_abs = (
        str((base_dir / file_str).resolve())
        if file_str and not Path(file_str).is_absolute()
        else file_str
    )

    std: str | None = None
    include_dirs: list[Path] = []
    isystem_dirs: list[Path] = []
    defines: list[str] = []
    extra_flags: list[str] = []

    def _resolve_dir(raw: str) -> Path:
        p = Path(raw)
        if not p.is_absolute():
            p = base_dir / p
        return p.resolve()

    while idx < len(tokens):
        tok = tokens[idx]
        if tok in _CDB_SKIP_NEXT:
            idx += 2
            continue
        if tok in ("-c", "-MD", "-MMD", "-MP", "-M", "-MM", "--"):
            idx += 1
            continue
        if tok == "-I" and idx + 1 < len(tokens):
            d = _resolve_dir(tokens[idx + 1])
            if d not in include_dirs:
                include_dirs.append(d)
            idx += 2
            continue
        if tok.startswith("-I") and len(tok) > 2:
            d = _resolve_dir(tok[2:])
            if d not in include_dirs:
                include_dirs.append(d)
            idx += 1
            continue
        if tok in ("-isystem", "-iquote") and idx + 1 < len(tokens):
            d = _resolve_dir(tokens[idx + 1])
            if d not in isystem_dirs:
                isystem_dirs.append(d)
            extra_flags.extend([tok, str(d)])
            idx += 2
            continue
        if tok.startswith("-isystem") and len(tok) > 8:
            d = _resolve_dir(tok[8:])
            if d not in isystem_dirs:
                isystem_dirs.append(d)
            extra_flags.extend(["-isystem", str(d)])
            idx += 1
            continue
        if tok == "-D" and idx + 1 < len(tokens):
            dval = tokens[idx + 1]
            if dval not in defines:
                defines.append(dval)
            idx += 2
            continue
        if tok.startswith("-D") and len(tok) > 2:
            dval = tok[2:]
            if dval not in defines:
                defines.append(dval)
            idx += 1
            continue
        if tok == "-U" and idx + 1 < len(tokens):
            extra_flags.extend(["-U", tokens[idx + 1]])
            idx += 2
            continue
        if tok.startswith("-U") and len(tok) > 2:
            extra_flags.append(tok)
            idx += 1
            continue
        if tok.startswith("-std="):
            std = tok.split("=", 1)[1]
            idx += 1
            continue
        if tok.startswith("-std:") and len(tok) > 5:
            std = tok.split(":", 1)[1]
            idx += 1
            continue
        # Skip the input source file itself
        if not tok.startswith("-"):
            cand_abs = (
                str((base_dir / tok).resolve())
                if not Path(tok).is_absolute()
                else str(Path(tok).resolve())
            )
            if tok == file_str or cand_abs == file_abs:
                idx += 1
                continue
        if tok.startswith(("-m", "-f")) and not tok.startswith(("-fdiagnostics-", "-ftime-trace")):
            extra_flags.append(tok)
        idx += 1

    return {
        "file": file_abs,
        "directory": str(base_dir.resolve()),
        "std": std,
        "include_dirs": include_dirs,
        "isystem_dirs": isystem_dirs,
        "defines": defines,
        "extra_flags": extra_flags,
    }


def load_compile_commands(cdb_path: Path) -> dict[str, Any]:
    """Load a `compile_commands.json` file (or build directory containing it)."""
    p = cdb_path.resolve()
    if p.is_dir():
        json_path = p / "compile_commands.json"
        cdb_dir = p
    else:
        json_path = p
        cdb_dir = p.parent
    if not json_path.is_file():
        raise ValueError(f"compile_commands.json not found at {json_path}")

    raw = json.loads(json_path.read_text(encoding="utf-8"))
    if not isinstance(raw, list):
        raise ValueError(f"Invalid compile_commands.json (expected JSON array): {json_path}")

    entries: list[dict[str, Any]] = []
    by_file: dict[str, dict[str, Any]] = {}
    for item in raw:
        if not isinstance(item, dict):
            continue
        parsed = extract_flags_from_cdb_entry(item)
        entries.append(parsed)
        if parsed["file"]:
            by_file[os.path.normpath(parsed["file"])] = parsed

    return {
        "cdb_path": json_path,
        "cdb_dir": cdb_dir,
        "entries": entries,
        "by_file": by_file,
    }


def lookup_tu_compile_flags(
    cdb: dict[str, Any], tu_path: Path
) -> dict[str, Any] | None:
    """Look up exact compile flags for a TU from a loaded compile_commands.json."""
    by_file: dict[str, dict[str, Any]] = cdb.get("by_file") or {}
    norm = os.path.normpath(str(tu_path.resolve()))
    if norm in by_file:
        return by_file[norm]
    matches = [e for fp, e in by_file.items() if os.path.basename(fp) == tu_path.name]
    if len(matches) == 1:
        return matches[0]
    return None


def aggregate_cdb_header_flags(cdb: dict[str, Any]) -> dict[str, Any]:
    """Aggregate include_dirs, isystem_dirs, defines, and majority std across CDB entries."""
    inc_dirs: list[Path] = []
    inc_seen: set[Path] = set()
    defines: list[str] = []
    def_seen: set[str] = set()
    extra_flags: list[str] = []
    isys_seen: set[str] = set()
    std_counts: Counter[str] = Counter()

    for ent in cdb.get("entries") or []:
        if ent.get("std"):
            std_counts[ent["std"]] += 1
        for d in ent.get("include_dirs") or []:
            if d not in inc_seen:
                inc_seen.add(d)
                inc_dirs.append(d)
        for d in ent.get("isystem_dirs") or []:
            ds = str(d)
            if ds not in isys_seen:
                isys_seen.add(ds)
                extra_flags.extend(["-isystem", ds])
        for df in ent.get("defines") or []:
            if df not in def_seen:
                def_seen.add(df)
                defines.append(df)

    std = std_counts.most_common(1)[0][0] if std_counts else None
    return {
        "std": std,
        "include_dirs": inc_dirs,
        "defines": defines,
        "extra_flags": extra_flags,
    }


def _walk_headers_pruned(root: Path) -> list[Path]:
    """Walk directory tree for header files, pruning VCS/build/cache/vendor directories."""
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
    header_root: Path | None,
    explicit_headers: list[str],
    excludes: list[str],
) -> list[Path]:
    found: list[Path] = []
    seen: set[Path] = set()

    def add_if_ok(p: Path) -> None:
        rp = p.resolve()
        if not rp.is_file() or rp in seen:
            return
        rel = rp.as_posix()
        if header_root is not None:
            try:
                rel = rp.relative_to(header_root.resolve()).as_posix()
            except ValueError:
                pass
        for pat in excludes:
            if fnmatch.fnmatch(rel, pat) or fnmatch.fnmatch(rp.name, pat):
                return
        seen.add(rp)
        found.append(rp)

    if header_root is not None and not explicit_headers:
        for p in _walk_headers_pruned(header_root):
            add_if_ok(p)

    cwd = Path.cwd().resolve()
    cwd_inc = cwd / "include"

    expanded_items = [
        tok.strip()
        for raw_item in explicit_headers
        for tok in str(raw_item).split(",")
        if tok.strip()
    ]

    for item in expanded_items:
        p = Path(item)
        if not p.is_absolute():
            if header_root is not None and (header_root / item).exists():
                p = header_root / item
            elif (
                header_root is not None
                and header_root.parent != header_root
                and (header_root.parent / item).exists()
            ):
                cand = (header_root.parent / item).resolve()
                try:
                    cand.relative_to(header_root.resolve())
                    p = cand
                except ValueError:
                    pass
            elif not p.exists() and header_root is None and cwd_inc.is_dir() and (cwd_inc / item).exists():
                p = cwd_inc / item
        if p.is_file():
            add_if_ok(p)
        elif p.is_dir():
            for sub in _walk_headers_pruned(p):
                add_if_ok(sub)
        else:
            bases: list[Path] = []
            if header_root and not Path(item).is_absolute():
                bases.append(header_root)
                if header_root.parent != header_root:
                    bases.append(header_root.parent)
            if cwd not in bases:
                bases.append(cwd)
            if header_root is None and cwd_inc.is_dir() and cwd_inc not in bases:
                bases.append(cwd_inc)
            for base in bases:
                matched_any = False
                for match in sorted(base.glob(item)):
                    if match.is_file():
                        add_if_ok(match)
                        matched_any = True
                if matched_any:
                    break

    return sorted(found)


def build_common_flags(
    std: str,
    include_dirs: list[Path],
    defines: list[str],
    extra_flags: list[str],
) -> list[str]:
    flags = [f"-std={std}"]
    for inc in include_dirs:
        flags.append(f"-I{inc}")
    for d in defines:
        flags.append(f"-D{d}")
    flags.extend(extra_flags)
    return flags


# =============================================================================
# PASS 1: Include-Weight, Blast Radius, Banned Headers & Cut-Edge Dominators
# =============================================================================


def _is_gcc_compiler(compiler_bin: str) -> bool:
    """Return True when `compiler_bin` resolves to GCC (`g++` / `gcc`), not Clang."""
    sig = get_tool_signature(compiler_bin)
    ver = str(sig.get("version") or "").lower()
    if "clang" in ver:
        return False
    if "free software foundation" in ver:
        return True
    base = os.path.basename(str(sig.get("realpath") or compiler_bin)).lower()
    if "clang" in base:
        return False
    return base.startswith(("g++", "gcc")) or "-g++" in base or "-gcc" in base


def _analyze_preprocessed_source(
    stdin_src: str,
    rel_label: str,
    header_norm: str | None,
    raw_loc: int,
    clang: str,
    common_flags: list[str],
    display_roots: list[Path],
    user_root_strs: list[str],
    banned_set: set[str],
    extra_clang_flags: list[str] | None = None,
    timeout_s: float | None = DEFAULT_TIMEOUT_S,
    ignore_include_paths: set[str] | None = None,
) -> dict[str, Any]:
    cmd = [
        clang,
        "-x",
        "c++",
        *common_flags,
        *(extra_clang_flags or []),
        "-H",
        "-E",
        "-P",
        "-",
    ]
    proc = run_subprocess_guarded(cmd, input_text=stdin_src, timeout_s=timeout_s)

    stack: list[str] = []
    unique_includes: set[str] = set()
    project_includes: set[str] = set()
    system_includes: set[str] = set()
    direct_project_includes: set[str] = set()
    direct_system_includes: set[str] = set()
    direct_sys_subtrees: dict[str, set[str]] = defaultdict(set)
    active_direct_sys: str | None = None
    max_depth = 0
    banned_chains: dict[str, list[str]] = {}
    banned_culprits: dict[str, str] = {}
    direct_depth = 2 if header_norm is not None else 1

    for line in proc.stderr.splitlines():
        m = H_LINE_RE.match(line)
        if not m:
            continue
        depth = len(m.group(1))
        inc_path = os.path.normpath(m.group(2).strip())
        while len(stack) >= depth:
            stack.pop()
        stack.append(inc_path)
        if ignore_include_paths and inc_path in ignore_include_paths:
            if depth <= direct_depth:
                active_direct_sys = None
            continue
        if depth > max_depth:
            max_depth = depth

        is_sys = is_system_path(inc_path, user_root_strs)
        if depth <= direct_depth:
            active_direct_sys = None
            if depth == direct_depth and (header_norm is None or inc_path != header_norm):
                if is_sys:
                    direct_system_includes.add(inc_path)
                    active_direct_sys = inc_path
                    direct_sys_subtrees[inc_path].add(inc_path)
                else:
                    direct_project_includes.add(inc_path)
        elif active_direct_sys is not None and is_sys:
            direct_sys_subtrees[active_direct_sys].add(inc_path)

        if header_norm is None or inc_path != header_norm:
            unique_includes.add(inc_path)
            if is_sys:
                system_includes.add(inc_path)
            else:
                project_includes.add(inc_path)

        banned = extract_banned_match(inc_path, banned_set)
        if banned and banned not in banned_chains:
            last_proj_idx = -1
            proj_chain: list[str] = []
            for s_idx, p in enumerate(stack[:-1]):
                if not is_system_path(p, user_root_strs):
                    proj_chain.append(rel_display(Path(p), display_roots))
                    last_proj_idx = s_idx
            if header_norm is None and (not proj_chain or proj_chain[0] != rel_label):
                proj_chain = [rel_label, *proj_chain]
            culprit = proj_chain[-1] if proj_chain else rel_label
            mid_sys: list[str] = []
            for p in stack[last_proj_idx + 1 : -1]:
                if is_system_path(p, user_root_strs):
                    first_sys = _display_system_header(p)
                    if first_sys and first_sys != f"<{banned}>":
                        mid_sys.append(first_sys)
                    break
            banned_chains[banned] = proj_chain + mid_sys + [f"<{banned}>"]
            banned_culprits[banned] = culprit

    pp_text = proc.stdout
    pp_bytes = len(pp_text.encode("utf-8", errors="ignore"))
    pp_loc = sum(1 for ln in pp_text.splitlines() if ln.strip())
    pp_tokens = len(TOKEN_RE.findall(pp_text)) if pp_text else 0

    err_msg = ""
    if proc.timed_out or proc.returncode != 0:
        err_lines = [
            ln
            for ln in proc.stderr.splitlines()
            if not H_LINE_RE.match(ln) and ln.strip()
        ]
        err_msg = "\n".join(err_lines[:6])

    return {
        "header": rel_label,
        "abs_path": header_norm or "",
        "ok": (not proc.timed_out) and (proc.returncode == 0),
        "timed_out": proc.timed_out,
        "error": err_msg,
        "raw_loc": raw_loc,
        "pp_loc": pp_loc,
        "pp_tokens": pp_tokens,
        "pp_bytes": pp_bytes,
        "bloat_ratio": round(pp_loc / max(raw_loc, 1), 1),
        "unique_includes": len(unique_includes),
        "project_includes": len(project_includes),
        "system_includes": len(system_includes),
        "max_depth": max_depth,
        "banned": banned_chains,
        "banned_culprits": banned_culprits,
        "project_include_list": sorted(
            rel_display(Path(p), display_roots) for p in project_includes
        ),
        "direct_project_includes": sorted(
            rel_display(Path(p), display_roots) for p in direct_project_includes
        ),
        "direct_system_includes": sorted(
            _display_system_header(p) for p in direct_system_includes
        ),
        # Internal fields used by Pass 1 cut-edge dominator ranking & cache (stripped before JSON output)
        "_system_include_set": system_includes,
        "_direct_sys_subtrees": dict(direct_sys_subtrees),
        "_project_include_paths": project_includes,
    }


def _bit_count(mask: int) -> int:
    """Python 3.9-compatible popcount."""
    return bin(mask).count("1")


_SRC_BLOCK_COMMENT_RE = re.compile(r"/\*.*?\*/", re.S)
_SRC_LINE_COMMENT_RE = re.compile(r"//[^\n]*")
_SRC_INCLUDE_RE = re.compile(r'^\s*#\s*include\s*([<"])([^>"]+)[>"]', re.M)


def _augment_direct_project_includes(
    row: dict[str, Any],
    by_hdr: dict[str, dict[str, Any]],
    display_roots: list[Path] | None = None,
) -> tuple[list[str], list[str]]:
    """
    Combine `-H` direct project includes with regex-parsed `#include` lines from
    the header source so include-guard-suppressed sibling edges aren't missed.

    Returns `(scanned_direct_projs, unscanned_direct_projs)`.
    """
    a = row["header"]
    scanned: set[str] = set()
    unscanned: set[str] = set()
    for p in row.get("direct_project_includes") or []:
        if p == a:
            continue
        if p in by_hdr:
            scanned.add(p)
        else:
            unscanned.add(p)

    abs_p_str = str(row.get("abs_path") or "")
    if abs_p_str:
        abs_p = Path(abs_p_str)
        if abs_p.is_file():
            try:
                raw_src = abs_p.read_text(encoding="utf-8", errors="replace")
            except OSError:
                raw_src = ""
            if raw_src:
                cleaned = _SRC_LINE_COMMENT_RE.sub("", _SRC_BLOCK_COMMENT_RE.sub("", raw_src))
                roots = list(display_roots or [])
                hdr_dir = abs_p.parent
                for delim, target in _SRC_INCLUDE_RE.findall(cleaned):
                    t_norm = target.strip().replace("\\", "/")
                    if not t_norm:
                        continue
                    resolved_rel: str | None = None
                    if t_norm in by_hdr:
                        resolved_rel = t_norm
                    else:
                        cand_paths: list[Path] = []
                        if delim == '"':
                            cand_paths.append(hdr_dir / t_norm)
                        for dr in roots:
                            cand_paths.append(dr / t_norm)
                        for cp in cand_paths:
                            if cp.is_file():
                                rdisp = rel_display(cp.resolve(), roots) if roots else t_norm
                                if rdisp in by_hdr:
                                    resolved_rel = rdisp
                                elif rdisp != a:
                                    unscanned.add(rdisp)
                                break
                    if resolved_rel and resolved_rel != a:
                        scanned.add(resolved_rel)
                        unscanned.discard(resolved_rel)

    return (sorted(scanned), sorted(unscanned))


def compute_cut_edge_ranking(
    results: list[dict[str, Any]],
    banned_set: set[str],
    top_n: int = 10,
    *,
    display_roots: list[Path] | None = None,
) -> list[dict[str, Any]]:
    """
    Zero-extra-compile Include-DAG Cut-Edge / Dominator Ranking from Pass 1 `-H` data.

    For every direct `#include` edge `A -> B` (both project-to-project AND
    project-to-system, covering non-banned heavy headers too), computes the
    exclusive transitive headers & estimated PP LOC freed from `A` when `A -> B`
    is severed, multiplied by consumer fan-in of `A`.

    Augments `-H` first-inclusion tree edges with source-parsed `#include` edges
    and intersects freed masks with `B`'s own reachable set so sibling re-inclusion
    or partial `--headers` scans never attribute unrelated headers/banned sinks to `B`.
    """
    ok_rows = [r for r in results if r.get("ok")]
    if not ok_rows:
        return []

    by_hdr = {r["header"]: r for r in ok_rows}
    hdr_idx = {r["header"]: i for i, r in enumerate(ok_rows)}

    # Build system-header index across all scanned headers
    sys_idx: dict[str, int] = {}
    sys_name_by_idx: list[str] = []
    sys_banned_by_idx: list[str | None] = []

    def _sys_bit(norm_p: str) -> int:
        idx = sys_idx.get(norm_p)
        if idx is None:
            idx = len(sys_name_by_idx)
            sys_idx[norm_p] = idx
            sys_name_by_idx.append(_display_system_header(norm_p))
            sys_banned_by_idx.append(extract_banned_match(norm_p, banned_set))
        return 1 << idx

    reach_proj: dict[str, int] = {}
    reach_sys: dict[str, int] = {}
    direct_sys_masks: dict[str, dict[str, int]] = {}
    consumers_of: Counter[str] = Counter()

    for r in ok_rows:
        h = r["header"]
        pmask = 1 << hdr_idx[h]
        for dep in r.get("project_include_list") or []:
            if dep in hdr_idx:
                pmask |= 1 << hdr_idx[dep]
            consumers_of[dep] += 1
        consumers_of[h] += 1  # self
        reach_proj[h] = pmask

        smask = 0
        for sp in r.get("_system_include_set") or ():
            smask |= _sys_bit(sp)
        reach_sys[h] = smask

        sub_masks: dict[str, int] = {}
        for d_sp, sub_set in (r.get("_direct_sys_subtrees") or {}).items():
            m = 0
            for s in sub_set:
                m |= _sys_bit(s)
            sub_masks[d_sp] = m
        direct_sys_masks[h] = sub_masks

    candidates: list[dict[str, Any]] = []
    for r in ok_rows:
        a = r["header"]
        a_pp = int(r.get("pp_loc") or 0)
        a_raw = int(r.get("raw_loc") or 0)
        a_sys_cnt = max(1, int(r.get("system_includes") or 0))
        a_net_pp = max(0, a_pp - a_raw)
        fan_in = consumers_of[a]

        d_projs, unscanned_d_projs = _augment_direct_project_includes(
            r, by_hdr, display_roots=display_roots
        )
        # All scanned project headers reachable from A (needed to catch sibling re-inclusion)
        all_a_projs = [
            p for p in (r.get("project_include_list") or []) if p in by_hdr and p != a
        ]
        for dp in d_projs:
            if dp not in all_a_projs:
                all_a_projs.append(dp)

        d_sys_map = direct_sys_masks[a]
        all_d_sys_union = 0
        for m in d_sys_map.values():
            all_d_sys_union |= m

        # 1. Project -> Project direct edges A -> B
        for b in d_projs:
            b_reach_p = reach_proj[b]
            b_reach_s = reach_sys[b]
            alt_proj = 1 << hdr_idx[a]
            alt_sys = all_d_sys_union
            for other in d_projs:
                if other != b:
                    alt_proj |= reach_proj[other]
                    alt_sys |= reach_sys[other]
            # Any scanned project header in A that is NOT reachable via B must be
            # reached through an independent path from A and therefore survives cutting A -> B.
            for other in all_a_projs:
                if other != b and not (b_reach_p & (1 << hdr_idx[other])):
                    alt_proj |= reach_proj[other]
                    alt_sys |= reach_sys[other]
            # Severing A -> B can ONLY free headers actually reachable through B!
            freed_p_mask = (reach_proj[a] & b_reach_p) & ~alt_proj
            freed_s_mask = (reach_sys[a] & b_reach_s) & ~alt_sys
            freed_p = _bit_count(freed_p_mask)
            freed_s = _bit_count(freed_s_mask)
            freed_tot = freed_p + freed_s
            if freed_tot <= 0:
                continue

            b_row = by_hdr[b]
            b_pp = int(b_row.get("pp_loc") or 0)
            b_tot_incs = max(1, int(b_row.get("unique_includes") or 0) + 1)
            est_pp = min(a_net_pp, int(round(b_pp * min(1.0, freed_tot / b_tot_incs))))
            if est_pp <= 0 and freed_tot > 0:
                est_pp = min(a_net_pp, int(b_row.get("raw_loc") or 1))

            b_banned_keys = set((b_row.get("banned") or {}).keys())
            freed_banned: list[str] = []
            if freed_s_mask:
                m_tmp = freed_s_mask
                while m_tmp:
                    lsb = m_tmp & -m_tmp
                    bidx = lsb.bit_length() - 1
                    bn = sys_banned_by_idx[bidx]
                    if bn and (not b_banned_keys or bn in b_banned_keys) and bn not in freed_banned:
                        freed_banned.append(bn)
                    m_tmp ^= lsb
            freed_banned.sort()

            leverage = est_pp * fan_in
            cand_rec: dict[str, Any] = {
                "from_header": a,
                "to_header": b,
                "is_system": False,
                "freed_project_includes": freed_p,
                "freed_system_includes": freed_s,
                "freed_includes": freed_tot,
                "est_freed_pp_loc": est_pp,
                "consumer_fan_in": fan_in,
                "leverage_score": leverage,
                "freed_banned": freed_banned,
            }
            if unscanned_d_projs:
                cand_rec["partial_scan_siblings"] = len(unscanned_d_projs)
            candidates.append(cand_rec)

        # 2. Project -> Direct System edges A -> <sys>
        # Union across ALL scanned project includes of A (including guard-suppressed siblings!)
        proj_sys_union = 0
        for p in all_a_projs:
            proj_sys_union |= reach_sys[p]

        for d_sp, sub_mask in d_sys_map.items():
            other_sys = proj_sys_union
            for o_sp, o_mask in d_sys_map.items():
                if o_sp != d_sp:
                    other_sys |= o_mask
            freed_s_mask = sub_mask & ~other_sys
            freed_s = _bit_count(freed_s_mask)
            if freed_s <= 0:
                continue
            est_pp = min(a_net_pp, int(round(a_net_pp * min(1.0, freed_s / a_sys_cnt))))
            freed_banned = []
            m_tmp = freed_s_mask
            while m_tmp:
                lsb = m_tmp & -m_tmp
                bidx = lsb.bit_length() - 1
                bn = sys_banned_by_idx[bidx]
                if bn and bn not in freed_banned:
                    freed_banned.append(bn)
                m_tmp ^= lsb
            freed_banned.sort()
            leverage = est_pp * fan_in
            sys_cand: dict[str, Any] = {
                "from_header": a,
                "to_header": _display_system_header(d_sp),
                "is_system": True,
                "freed_project_includes": 0,
                "freed_system_includes": freed_s,
                "freed_includes": freed_s,
                "est_freed_pp_loc": est_pp,
                "consumer_fan_in": fan_in,
                "leverage_score": leverage,
                "freed_banned": freed_banned,
            }
            if unscanned_d_projs:
                sys_cand["partial_scan_siblings"] = len(unscanned_d_projs)
            candidates.append(sys_cand)

    candidates.sort(
        key=lambda x: (
            -x["leverage_score"],
            -(x["freed_includes"] * x["consumer_fan_in"]),
            x["from_header"],
            x["to_header"],
        )
    )
    return candidates[:top_n]


def run_pass1_header(
    header: Path,
    clang: str,
    common_flags: list[str],
    display_roots: list[Path],
    user_root_strs: list[str],
    banned_set: set[str],
    timeout_s: float | None = DEFAULT_TIMEOUT_S,
    *,
    cache: DepHashCache | None = None,
    compiler_sig: dict[str, Any] | None = None,
    canonical_flags: list[str] | None = None,
    include_tree_hash: str | None = None,
    search_dirs: list[Path] | None = None,
    pass_opts: Any = None,
) -> dict[str, Any]:
    rel = rel_display(header, display_roots)
    cache_key: str | None = None
    if (
        cache is not None
        and cache.enabled
        and compiler_sig is not None
        and canonical_flags is not None
        and include_tree_hash is not None
    ):
        hdr_sha = cache.sha256_file(header)
        if hdr_sha is not None:
            cache_key = compute_manifest_key(
                pass_id="pass1",
                compiler_sig=compiler_sig,
                canonical_flags=canonical_flags,
                include_tree_hash=include_tree_hash,
                header_rel=rel,
                header_sha256=hdr_sha,
                pass_opts=pass_opts if pass_opts is not None else sorted(banned_set),
            )
            cached = cache.lookup(
                cache_key,
                include_tree_hash=include_tree_hash,
                search_dirs=search_dirs,
            )
            if cached is not None:
                out = rehydrate_pass1_from_cache(cached, header, rel)
                out["_cache_hit"] = True
                return out

    try:
        raw_text = header.read_text(encoding="utf-8", errors="replace")
        raw_loc = raw_text.count("\n") + (
            1 if raw_text and not raw_text.endswith("\n") else 0
        )
    except OSError:
        raw_loc = 0

    res = _analyze_preprocessed_source(
        stdin_src=f'#include "{header}"\n',
        rel_label=rel,
        header_norm=os.path.normpath(str(header)),
        raw_loc=raw_loc,
        clang=clang,
        common_flags=common_flags,
        display_roots=display_roots,
        user_root_strs=user_root_strs,
        banned_set=banned_set,
        timeout_s=timeout_s,
    )
    if (
        res.get("ok")
        and not res.get("timed_out")
        and cache is not None
        and cache.enabled
        and cache_key is not None
    ):
        cache.store(
            cache_key,
            proj_dep_paths=set(res.get("_project_include_paths") or ()),
            sys_dep_paths=set(res.get("_system_include_set") or ()),
            result=prepare_pass1_for_cache(res),
            header_path=header,
            include_tree_hash=include_tree_hash,
            search_dirs=search_dirs,
        )
    res["_cache_hit"] = False
    return res


def run_pass1(
    headers: list[Path],
    args: argparse.Namespace,
    common_flags: list[str],
    display_roots: list[Path],
    include_dirs: list[Path],
    *,
    cache: DepHashCache | None = None,
) -> dict[str, Any]:
    banned_set = set(DEFAULT_BANNED_HEADERS)
    if args.strict_banned:
        banned_set.update(STRICT_EXTRA_BANNED)
    if args.ban:
        banned_set.update(args.ban)
    if args.allow:
        banned_set.difference_update(args.allow)

    timeout_s = getattr(args, "timeout", DEFAULT_TIMEOUT_S)
    user_root_strs = [os.path.normpath(str(p.resolve())) for p in include_dirs]
    if args.header_root:
        hr = os.path.normpath(str(args.header_root.resolve()))
        if hr not in user_root_strs:
            user_root_strs.append(hr)

    cache_enabled = not getattr(args, "no_cache", False)
    if cache is None:
        hr_anchor, rr_anchor = resolve_canon_roots(args.header_root, include_dirs)
        cache = DepHashCache(
            enabled=cache_enabled,
            cache_dir=getattr(args, "cache_dir", None),
            header_root=hr_anchor,
            repo_root=rr_anchor,
        )

    compiler_sig: dict[str, Any] | None = None
    canon_flags: list[str] | None = None
    tree_hash: str | None = None
    p1_opts = sorted(banned_set)
    search_dirs: list[Path] | None = None
    if cache.enabled and headers:
        compiler_sig = get_tool_signature(args.clang)
        canon_flags = canonicalize_flags(
            common_flags, cache.header_root, cache.repo_root
        )
        tree_hash = compute_include_tree_hash(common_flags, PRUNED_WALK_DIRS)
        search_dirs = extract_user_include_dirs(common_flags)

    results: list[dict[str, Any]] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.jobs) as ex:
        futs = [
            ex.submit(
                run_pass1_header,
                h,
                args.clang,
                common_flags,
                display_roots,
                user_root_strs,
                banned_set,
                timeout_s,
                cache=cache,
                compiler_sig=compiler_sig,
                canonical_flags=canon_flags,
                include_tree_hash=tree_hash,
                search_dirs=search_dirs,
                pass_opts=p1_opts,
            )
            for h in headers
        ]
        for fut in concurrent.futures.as_completed(futs):
            results.append(fut.result())

    results.sort(key=lambda r: (-r["pp_loc"], r["header"]))

    top_cut_edges = compute_cut_edge_ranking(
        results,
        banned_set,
        top_n=min(10, max(args.top, 10)),
        display_roots=display_roots,
    )

    cache_hits = 0
    # Strip internal bitmask/cache helper fields so JSON stays clean & compact
    for r in results:
        if r.pop("_cache_hit", False):
            cache_hits += 1
        r.pop("_system_include_set", None)
        r.pop("_direct_sys_subtrees", None)
        r.pop("_project_include_paths", None)
    cache_misses = len(results) - cache_hits

    culprit_counts: Counter[tuple[str, str]] = Counter()
    fan_in: Counter[str] = Counter()
    for r in results:
        for banned_name, culprit in r["banned_culprits"].items():
            culprit_counts[(culprit, banned_name)] += 1
        for dep in r["project_include_list"]:
            fan_in[dep] += 1

    culprits = [
        {
            "culprit": c,
            "banned": b,
            "infected_headers": n,
            "is_simd": b in SIMD_INTRINSIC_HEADERS,
        }
        for (c, b), n in culprit_counts.most_common()
    ]
    top_fan_in = [
        {"header": h, "included_by": n} for h, n in fan_in.most_common(args.top)
    ]

    return {
        "banned_list": sorted(banned_set),
        "headers_scanned": len(results),
        "cache_hits": cache_hits,
        "cache_misses": cache_misses,
        "preprocess_failures": sum(1 for r in results if not r["ok"]),
        "headers_with_banned": sum(1 for r in results if r["banned"]),
        "max_pp_loc": max((r["pp_loc"] for r in results), default=0),
        "median_pp_loc": (
            sorted(r["pp_loc"] for r in results)[len(results) // 2] if results else 0
        ),
        "culprits": culprits,
        "top_fan_in": top_fan_in,
        "top_cut_edges": top_cut_edges,
        "headers": results,
    }


# =============================================================================
# PASS 1 `--flag-matrix` & Standalone `what-if-drop`
# =============================================================================


def parse_flag_matrix(spec: str) -> list[tuple[str, list[str]]]:
    """Parse `--flag-matrix default,-mavx2` into [(profile_name, extra_flags), ...]."""
    profiles: list[tuple[str, list[str]]] = []
    seen: set[str] = set()
    for raw in spec.split(","):
        tok = raw.strip()
        if not tok:
            continue
        if tok.lower() == "default":
            name, flags = "default", []
        elif "=" in tok and not tok.startswith("-"):
            name, fl = tok.split("=", 1)
            name = name.strip()
            flags = shlex.split(fl.strip())
        else:
            name = tok
            flags = shlex.split(tok)
        if name not in seen:
            seen.add(name)
            profiles.append((name, flags))
    return profiles


def run_pass1_flag_matrix(
    headers: list[Path],
    args: argparse.Namespace,
    common_flags: list[str],
    display_roots: list[Path],
    include_dirs: list[Path],
    base_pass1: dict[str, Any] | None = None,
    *,
    cache: DepHashCache | None = None,
) -> dict[str, Any]:
    """Run Pass 1 across flag profiles and compute PP LOC + banned-header deltas vs baseline."""
    profiles = parse_flag_matrix(args.flag_matrix)
    if not profiles:
        return {}

    profile_reports: dict[str, dict[str, Any]] = {}
    profile_summaries: list[dict[str, Any]] = []
    for pname, pflags in profiles:
        if pname == "default" and base_pass1 is not None:
            rep = base_pass1
        else:
            rep = run_pass1(
                headers,
                args,
                [*common_flags, *pflags],
                display_roots,
                include_dirs,
                cache=cache,
            )
        profile_reports[pname] = rep
        profile_summaries.append(
            {
                "profile": pname,
                "flags": pflags,
                "headers_scanned": rep["headers_scanned"],
                "max_pp_loc": rep["max_pp_loc"],
                "median_pp_loc": rep["median_pp_loc"],
                "headers_with_banned": rep["headers_with_banned"],
                "preprocess_failures": rep["preprocess_failures"],
            }
        )

    base_name = "default" if "default" in profile_reports else profiles[0][0]
    base_map = {h["header"]: h for h in profile_reports[base_name]["headers"]}

    deltas_by_profile: dict[str, list[dict[str, Any]]] = {}
    for pname, _ in profiles:
        if pname == base_name:
            continue
        cur_map = {h["header"]: h for h in profile_reports[pname]["headers"]}
        rows: list[dict[str, Any]] = []
        for hname, ch in cur_map.items():
            bh = base_map.get(hname)
            if not bh:
                continue
            dloc = ch["pp_loc"] - bh["pp_loc"]
            pct = round((dloc / bh["pp_loc"]) * 100.0, 2) if bh["pp_loc"] else 0.0
            new_b = {
                b: ch["banned"][b]
                for b in sorted(set(ch["banned"]) - set(bh["banned"]))
            }
            rem_b = sorted(set(bh["banned"]) - set(ch["banned"]))
            if dloc != 0 or new_b or rem_b:
                rows.append(
                    {
                        "header": hname,
                        "base_pp_loc": bh["pp_loc"],
                        "profile_pp_loc": ch["pp_loc"],
                        "delta_pp_loc": dloc,
                        "pct": pct,
                        "new_banned": new_b,
                        "removed_banned": rem_b,
                    }
                )
        rows.sort(key=lambda r: (-abs(r["delta_pp_loc"]), r["header"]))
        deltas_by_profile[pname] = rows

    return {
        "baseline_profile": base_name,
        "profiles": profile_summaries,
        "deltas": deltas_by_profile,
    }


def _match_drop_pattern(
    raw_target: str, resolved_rel: str | None, pattern: str
) -> bool:
    pat = pattern.strip().strip('"<>\'')
    if not pat:
        return False
    cands = [raw_target.replace("\\", "/")]
    if resolved_rel:
        cands.append(resolved_rel.replace("\\", "/"))
    has_glob = any(ch in pat for ch in "*?[")
    for cand in cands:
        if cand == pat:
            return True
        if cand.endswith("/" + pat):
            return True
        if has_glob and (
            fnmatch.fnmatch(cand, pat) or fnmatch.fnmatch(os.path.basename(cand), pat)
        ):
            return True
    return False


def strip_matching_includes(
    source: str,
    drop_patterns: list[str],
    *,
    header_path: Path | None = None,
    header_root: Path | None = None,
) -> tuple[str, list[dict[str, Any]]]:
    """Strip `#include` lines matching any pattern in-memory (comment-aware)."""
    no_comments = strip_comments_preserve_lines(source)
    orig_lines = source.splitlines(keepends=True)
    out_lines: list[str] = []
    dropped: list[dict[str, Any]] = []

    for idx, orig in enumerate(orig_lines):
        clean_ln = no_comments[idx] if idx < len(no_comments) else orig
        m = INCLUDE_LINE_RE.match(clean_ln)
        if m:
            delim, inc_target = m.group(1), m.group(2).strip()
            resolved_rel: str | None = None
            if delim == '"' and header_path is not None:
                cand_abs = (header_path.parent / inc_target).resolve()
                if header_root is not None:
                    try:
                        resolved_rel = cand_abs.relative_to(
                            header_root.resolve()
                        ).as_posix()
                    except ValueError:
                        resolved_rel = None
            matched_pat = None
            for pat in drop_patterns:
                if _match_drop_pattern(inc_target, resolved_rel, pat):
                    matched_pat = pat
                    break
            if matched_pat is not None:
                eol = "\n" if orig.endswith("\n") else ""
                out_lines.append(
                    f"// [bssan what-if-drop] dropped: {orig.strip()}{eol}"
                )
                dropped.append(
                    {
                        "line": idx + 1,
                        "include": inc_target,
                        "resolved": resolved_rel or inc_target,
                        "matched_pattern": matched_pat,
                        "raw_line": orig.strip(),
                    }
                )
                continue
        out_lines.append(orig)

    return "".join(out_lines), dropped


_SYS_INC_SUBPATH_RE = re.compile(
    r"/(?:include/c\+\+/[^/]+|include/c\+\+/v\d+|include/[^/]+-linux-gnu/c\+\+/[^/]+|include/[^/]+-linux-gnu|include)/(.+)$"
)


def _extract_sys_header_candidates(norm_path: str) -> list[str]:
    """Return canonical include names (stdlib name, include subpath, basename) for a system header."""
    cands: list[str] = []
    m_std = STDLIB_HEADER_RE.search(norm_path)
    if m_std:
        cands.append(m_std.group(1))
    m_sub = _SYS_INC_SUBPATH_RE.search(norm_path)
    if m_sub:
        sub = m_sub.group(1).strip("/")
        if sub and sub not in cands:
            cands.append(sub)
    base = os.path.basename(norm_path)
    if base and base not in cands:
        cands.append(base)
    return cands


def _find_matching_transitive_targets(
    before_raw: dict[str, Any],
    drop_patterns: list[str],
    *,
    hdr: Path,
    display_roots: list[Path],
) -> tuple[list[tuple[Path, str]], list[str]]:
    """
    Find project header paths and system include names from `before_raw` matching `drop_patterns`.

    Returns `(matched_project_pairs, matched_system_stub_names)` where each project pair is
    `(resolved_path, display_label)` and each system stub name is a clean relative path like
    `"chrono"` or `"sys/stat.h"`.
    """
    proj_matches: dict[Path, str] = {}
    for p_str in sorted(before_raw.get("_project_include_paths") or ()):
        p_abs = Path(p_str).resolve()
        if p_abs == hdr:
            continue
        p_rel = rel_display(p_abs, display_roots)
        for pat in drop_patterns:
            if _match_drop_pattern(p_rel, p_rel, pat) or _match_drop_pattern(
                p_abs.name, p_rel, pat
            ):
                proj_matches[p_abs] = p_rel
                break

    sys_stubs: set[str] = set()
    for sys_path in sorted(before_raw.get("_system_include_set") or ()):
        cands = _extract_sys_header_candidates(sys_path)
        for pat in drop_patterns:
            matched_cand = None
            for cand in cands:
                if _match_drop_pattern(cand, cand, pat):
                    matched_cand = cand
                    break
            if matched_cand is not None:
                parts = Path(matched_cand).parts
                if (
                    matched_cand
                    and not matched_cand.startswith("/")
                    and ".." not in parts
                ):
                    sys_stubs.add(matched_cand)
                break

    return (
        sorted(proj_matches.items(), key=lambda kv: (kv[1], str(kv[0]))),
        sorted(sys_stubs),
    )


def _remap_path_with_mirrors(
    path: Path, root_map: list[tuple[Path, Path]]
) -> Path:
    rp = path.resolve()
    for orig_root, mirror_root in root_map:
        try:
            rel = rp.relative_to(orig_root)
            return mirror_root / rel
        except ValueError:
            continue
    return path


def _remap_flags_with_mirrors(
    flags: list[str], root_map: list[tuple[Path, Path]]
) -> list[str]:
    if not root_map:
        return list(flags)
    out: list[str] = []
    i = 0
    n = len(flags)
    while i < n:
        tok = flags[i]
        if tok in ("-I", "-isystem", "-iquote") and i + 1 < n:
            out.append(tok)
            out.append(str(_remap_path_with_mirrors(Path(flags[i + 1]), root_map)))
            i += 2
            continue
        remapped = False
        for pref in ("-I", "-isystem", "-iquote"):
            if tok.startswith(pref) and len(tok) > len(pref):
                out.append(
                    pref + str(_remap_path_with_mirrors(Path(tok[len(pref) :]), root_map))
                )
                remapped = True
                break
        if not remapped:
            out.append(tok)
        i += 1
    return out


def _build_sparse_shadow_mirror(
    orig_root: Path,
    mirror_root: Path,
    *,
    shadowed_files: set[Path],
    active_files: set[Path],
    ignore_paths: set[str],
) -> None:
    """
    Create a lightweight symlink mirror of `orig_root` at `mirror_root`:
    - Expand only directories along paths to `active_files` / `shadowed_files` as real dirs
      so relative `#include "sibling.hpp"` and `#include "../other/foo.hpp"` stay inside the mirror.
    - Replace each file in `shadowed_files` with an empty `#pragma once` stub and record its
      normalized path in `ignore_paths`.
    - Symlink all other files and unexpanded sibling directories directly to `orig_root`.
    """
    expanded_dirs: set[Path] = {Path(".")}
    for fp in active_files | shadowed_files:
        try:
            rel = fp.relative_to(orig_root)
        except ValueError:
            continue
        cur = rel.parent
        while cur != Path("."):
            expanded_dirs.add(cur)
            cur = cur.parent

    def _populate(rel_dir: Path) -> None:
        src_dir = orig_root / rel_dir if rel_dir != Path(".") else orig_root
        dst_dir = mirror_root / rel_dir if rel_dir != Path(".") else mirror_root
        dst_dir.mkdir(parents=True, exist_ok=True)
        try:
            entries = sorted(src_dir.iterdir(), key=lambda p: p.name)
        except OSError:
            return
        for entry in entries:
            child_rel = (rel_dir / entry.name) if rel_dir != Path(".") else Path(entry.name)
            dst_entry = dst_dir / entry.name
            if child_rel in expanded_dirs and entry.is_dir():
                _populate(child_rel)
                continue
            try:
                entry_resolved = entry.resolve()
            except OSError:
                entry_resolved = entry
            if entry_resolved in shadowed_files and entry.is_file():
                dst_entry.write_text(
                    "#pragma once\n/* [bssan what-if-drop --transitive] shadowed */\n",
                    encoding="utf-8",
                )
                ignore_paths.add(os.path.normpath(str(dst_entry)))
                ignore_paths.add(os.path.normpath(str(dst_entry.resolve())))
                continue
            os.symlink(str(entry), str(dst_entry))

    _populate(Path("."))


def run_what_if_drop(
    header_path: Path,
    drop_patterns: list[str],
    *,
    clang: str = "clang++",
    std: str = "c++20",
    header_root: Path | None = None,
    include_dirs: list[Path] | None = None,
    defines: list[str] | None = None,
    extra_flags: list[str] | None = None,
    timeout_s: float | None = DEFAULT_TIMEOUT_S,
    transitive: bool = False,
) -> dict[str, Any]:
    """Simulate dropping matching #include lines in-memory and report exact PP deltas.

    When `transitive=True`, also shadows matching transitively included project and system
    headers via a temporary symlink/stub overlay (zero disk modifications to the repo).
    """
    hdr = header_path.resolve()
    raw_src = hdr.read_text(encoding="utf-8", errors="replace")
    raw_loc = raw_src.count("\n") + (1 if raw_src and not raw_src.endswith("\n") else 0)

    eff_root = resolve_header_root(header_root) if header_root else None
    inc_list: list[Path] = []
    if hdr.parent not in inc_list:
        inc_list.append(hdr.parent)
    if eff_root and eff_root not in inc_list:
        inc_list.append(eff_root)
    for d in include_dirs or []:
        rd = d.resolve()
        if rd not in inc_list:
            inc_list.append(rd)

    display_roots: list[Path] = []
    if eff_root:
        display_roots.append(eff_root)
    display_roots.extend(inc_list)
    display_roots.append(Path.cwd().resolve())

    rel = rel_display(hdr, display_roots)
    user_root_strs = [os.path.normpath(str(p.resolve())) for p in inc_list]

    common_flags = build_common_flags(std, inc_list, defines or [], extra_flags or [])
    extra_pp = [] if _is_gcc_compiler(clang) else ["-Wno-pragma-once-outside-header"]

    default_banned_set = set(DEFAULT_BANNED_HEADERS)
    strict_banned_set = default_banned_set | set(STRICT_EXTRA_BANNED)

    modified_src, dropped = strip_matching_includes(
        raw_src, drop_patterns, header_path=hdr, header_root=eff_root
    )

    before_raw = _analyze_preprocessed_source(
        stdin_src=raw_src,
        rel_label=rel,
        header_norm=None,
        raw_loc=raw_loc,
        clang=clang,
        common_flags=common_flags,
        display_roots=display_roots,
        user_root_strs=user_root_strs,
        banned_set=strict_banned_set,
        extra_clang_flags=extra_pp,
        timeout_s=timeout_s,
    )

    shadowed_labels: list[str] = []
    transitive_hint_matches: list[str] = []
    matched_proj_pairs, matched_sys_stubs = _find_matching_transitive_targets(
        before_raw, drop_patterns, hdr=hdr, display_roots=display_roots
    )
    if not transitive:
        if not dropped and (matched_proj_pairs or matched_sys_stubs):
            transitive_hint_matches = [lbl for _, lbl in matched_proj_pairs] + [
                f"<{s}>" for s in matched_sys_stubs
            ]
        after_raw = _analyze_preprocessed_source(
            stdin_src=modified_src,
            rel_label=rel,
            header_norm=None,
            raw_loc=raw_loc,
            clang=clang,
            common_flags=common_flags,
            display_roots=display_roots,
            user_root_strs=user_root_strs,
            banned_set=strict_banned_set,
            extra_clang_flags=extra_pp,
            timeout_s=timeout_s,
        )
    else:
        shadowed_labels = [lbl for _, lbl in matched_proj_pairs] + [
            f"<{s}>" for s in matched_sys_stubs
        ]
        if not matched_proj_pairs and not matched_sys_stubs:
            after_raw = _analyze_preprocessed_source(
                stdin_src=modified_src,
                rel_label=rel,
                header_norm=None,
                raw_loc=raw_loc,
                clang=clang,
                common_flags=common_flags,
                display_roots=display_roots,
                user_root_strs=user_root_strs,
                banned_set=strict_banned_set,
                extra_clang_flags=extra_pp,
                timeout_s=timeout_s,
            )
        else:
            with tempfile.TemporaryDirectory(prefix="bssan-shadow-") as shadow_tmp:
                shadow_base = Path(shadow_tmp).resolve()
                ignore_paths: set[str] = set()
                root_map: list[tuple[Path, Path]] = []

                shadowed_proj_set = {p for p, _ in matched_proj_pairs}
                if shadowed_proj_set:
                    # Choose maximal (non-nested) include roots covering shadowed project files.
                    cand_roots = sorted(
                        {d.resolve() for d in inc_list if d.is_dir()},
                        key=lambda p: (len(p.parts), str(p)),
                    )
                    maximal_roots: list[Path] = []
                    for r in cand_roots:
                        if any(r == m or m in r.parents for m in maximal_roots):
                            continue
                        maximal_roots.append(r)

                    active_proj_files = {
                        Path(p).resolve()
                        for p in (before_raw.get("_project_include_paths") or ())
                    }
                    active_proj_files.add(hdr)

                    for m_idx, orig_root in enumerate(maximal_roots):
                        in_root_shadowed = {
                            p
                            for p in shadowed_proj_set
                            if orig_root == p or orig_root in p.parents
                        }
                        if not in_root_shadowed:
                            continue
                        mirror_root = shadow_base / f"m{m_idx}"
                        _build_sparse_shadow_mirror(
                            orig_root,
                            mirror_root,
                            shadowed_files=in_root_shadowed,
                            active_files=active_proj_files,
                            ignore_paths=ignore_paths,
                        )
                        root_map.append((orig_root, mirror_root))

                after_inc_list: list[Path] = []
                if matched_sys_stubs:
                    sys_stub_dir = shadow_base / "sys_stubs"
                    sys_stub_dir.mkdir(parents=True, exist_ok=True)
                    for stub_rel in matched_sys_stubs:
                        stub_file = sys_stub_dir / stub_rel
                        stub_file.parent.mkdir(parents=True, exist_ok=True)
                        stub_file.write_text(
                            "#pragma once\n/* [bssan what-if-drop --transitive] shadowed */\n",
                            encoding="utf-8",
                        )
                        ignore_paths.add(os.path.normpath(str(stub_file)))
                        ignore_paths.add(os.path.normpath(str(stub_file.resolve())))
                    after_inc_list.append(sys_stub_dir)

                for d in inc_list:
                    mapped = _remap_path_with_mirrors(d, root_map)
                    if mapped not in after_inc_list:
                        after_inc_list.append(mapped)

                after_extra_flags = _remap_flags_with_mirrors(
                    list(extra_flags or []), root_map
                )
                after_common_flags = build_common_flags(
                    std, after_inc_list, defines or [], after_extra_flags
                )
                after_display_roots: list[Path] = []
                for dr in display_roots:
                    mapped_dr = _remap_path_with_mirrors(dr, root_map)
                    if mapped_dr not in after_display_roots:
                        after_display_roots.append(mapped_dr)
                for dr in display_roots:
                    if dr not in after_display_roots:
                        after_display_roots.append(dr)

                after_user_root_strs = list(
                    dict.fromkeys(
                        [os.path.normpath(str(p.resolve())) for p in after_inc_list]
                        + [os.path.normpath(str(mr.resolve())) for _, mr in root_map]
                        + user_root_strs
                    )
                )

                after_raw = _analyze_preprocessed_source(
                    stdin_src=modified_src,
                    rel_label=rel,
                    header_norm=None,
                    raw_loc=raw_loc,
                    clang=clang,
                    common_flags=after_common_flags,
                    display_roots=after_display_roots,
                    user_root_strs=after_user_root_strs,
                    banned_set=strict_banned_set,
                    extra_clang_flags=extra_pp,
                    timeout_s=timeout_s,
                    ignore_include_paths=ignore_paths,
                )

    def _split_banned(
        all_b: dict[str, list[str]]
    ) -> tuple[dict[str, list[str]], dict[str, list[str]]]:
        def_b = {k: v for k, v in all_b.items() if k in default_banned_set}
        str_b = {k: v for k, v in all_b.items() if k in strict_banned_set}
        return def_b, str_b

    b_def, b_str = _split_banned(before_raw["banned"])
    a_def, a_str = _split_banned(after_raw["banned"])

    def _delta_obj(bv: int, av: int) -> dict[str, Any]:
        d = av - bv
        pct = round((d / bv) * 100.0, 2) if bv else 0.0
        return {"before": bv, "after": av, "delta": d, "pct": pct}

    return {
        "schema_version": SCHEMA_VERSION,
        "tool": "bssan",
        "subcommand": "what-if-drop",
        "header": rel,
        "abs_path": str(hdr),
        "drop_patterns": list(drop_patterns),
        "transitive": bool(transitive),
        "dropped_includes": dropped,
        "shadowed_headers": shadowed_labels,
        "transitive_hint_matches": transitive_hint_matches,
        "before_ok": before_raw["ok"],
        "after_ok": after_raw["ok"],
        "timed_out": bool(before_raw.get("timed_out") or after_raw.get("timed_out")),
        "before_error": before_raw["error"],
        "after_error": after_raw["error"],
        "pp_loc": _delta_obj(before_raw["pp_loc"], after_raw["pp_loc"]),
        "pp_tokens": _delta_obj(before_raw["pp_tokens"], after_raw["pp_tokens"]),
        "pp_bytes": _delta_obj(before_raw["pp_bytes"], after_raw["pp_bytes"]),
        "unique_includes": _delta_obj(
            before_raw["unique_includes"], after_raw["unique_includes"]
        ),
        "project_includes": _delta_obj(
            before_raw["project_includes"], after_raw["project_includes"]
        ),
        "system_includes": _delta_obj(
            before_raw["system_includes"], after_raw["system_includes"]
        ),
        "default_banned": {
            "before": sorted(b_def.keys()),
            "after": sorted(a_def.keys()),
            "eliminated": sorted(set(b_def) - set(a_def)),
            "eliminated_chains": {
                k: b_def[k] for k in sorted(set(b_def) - set(a_def))
            },
        },
        "strict_banned": {
            "before": sorted(b_str.keys()),
            "after": sorted(a_str.keys()),
            "eliminated": sorted(set(b_str) - set(a_str)),
            "eliminated_chains": {
                k: b_str[k] for k in sorted(set(b_str) - set(a_str))
            },
        },
        "eliminated_project_includes": sorted(
            set(before_raw["project_include_list"])
            - set(after_raw["project_include_list"])
        ),
    }


def format_what_if_drop_report(
    res: dict[str, Any], *, markdown: bool = False, colors: Colors | None = None
) -> str:
    c = colors or Colors(False)
    lines: list[str] = []
    hdr = res["header"]
    dropped = res["dropped_includes"]
    is_transitive = bool(res.get("transitive"))
    shadowed = list(res.get("shadowed_headers") or [])
    hint_matches = list(res.get("transitive_hint_matches") or [])
    mode_suffix = " (transitive shadow)" if is_transitive else ""

    if markdown:
        lines.append(f"## BSSan What-If-Drop{mode_suffix}: `{hdr}`")
        lines.append("")
        if dropped:
            lines.append("**Dropped `#include` lines (in-memory only):**")
            for d in dropped:
                lines.append(
                    f"- line {d['line']}: `{d['raw_line']}` (matched `{d['matched_pattern']}`)"
                )
        if shadowed:
            lines.append(
                "**Shadowed transitive headers (temp overlay; files on disk untouched):**"
            )
            for sh in shadowed:
                lines.append(f"- `{sh}`")
        if not dropped and not shadowed:
            lines.append(
                f"> Warning: no `#include` lines in `{hdr}` matched `{res['drop_patterns']}`."
            )
            if hint_matches:
                sample_h = ", ".join(f"`{h}`" for h in hint_matches[:6])
                lines.append(
                    f"> Tip: transitive include(s) matched ({sample_h}); re-run with `--transitive` (`--shadow`)."
                )
        lines.append("")
        lines.append("| Metric | Before | After | Delta | % |")
        lines.append("| --- | ---: | ---: | ---: | ---: |")
        for lbl, key in (
            ("PP LOC", "pp_loc"),
            ("PP Tokens", "pp_tokens"),
            ("PP Bytes", "pp_bytes"),
            ("Unique Includes", "unique_includes"),
            ("Project Includes", "project_includes"),
            ("System Includes", "system_includes"),
        ):
            m = res[key]
            lines.append(
                f"| {lbl} | {m['before']:,} | {m['after']:,} | {m['delta']:+,} | {m['pct']:+.1f}% |"
            )
        lines.append("")
        db = res["default_banned"]
        sb = res["strict_banned"]
        lines.append(
            "- **Eliminated default banned headers**: "
            + (
                ", ".join(f"`<{b}>`" for b in db["eliminated"])
                if db["eliminated"]
                else "none"
            )
        )
        lines.append(
            "- **Eliminated strict banned headers**: "
            + (
                ", ".join(f"`<{b}>`" for b in sb["eliminated"])
                if sb["eliminated"]
                else "none"
            )
        )
        if res["eliminated_project_includes"]:
            sample = ", ".join(
                f"`{p}`" for p in res["eliminated_project_includes"][:10]
            )
            more = (
                f" (+{len(res['eliminated_project_includes']) - 10} more)"
                if len(res["eliminated_project_includes"]) > 10
                else ""
            )
            lines.append(f"- **Eliminated project headers**: {sample}{more}")
        lines.append("")
        return "\n".join(lines) + "\n"

    lines.append(c.bold(f"=== BSSan What-If-Drop{mode_suffix}: {hdr} ==="))
    if dropped:
        lines.append("  Dropped #include lines (in-memory; files on disk untouched):")
        for d in dropped:
            lines.append(
                f"    L{d['line']}: {c.yellow(d['raw_line'])}  (matched '{d['matched_pattern']}')"
            )
    if shadowed:
        lines.append(
            "  Shadowed transitive headers (temp overlay; files on disk untouched):"
        )
        for sh in shadowed:
            lines.append(f"    shadow: {c.yellow(sh)}")
    if not dropped and not shadowed:
        lines.append(
            c.yellow(f"  WARNING: no #include lines matched {res['drop_patterns']}")
        )
        if hint_matches:
            sample_h = ", ".join(hint_matches[:6])
            lines.append(
                c.cyan(
                    f"  Tip: transitive include(s) matched ({sample_h}); re-run with --transitive (or --shadow)."
                )
            )
    if not res["before_ok"]:
        lines.append(c.red(f"  Before preprocess error: {res['before_error']}"))
    if not res["after_ok"]:
        lines.append(c.yellow(f"  After preprocess warning/error: {res['after_error']}"))

    lines.append("")
    lines.append(f"  {'Metric':<20} {'Before':>12} {'After':>12} {'Delta':>12} {'%':>9}")
    lines.append(f"  {'-'*20} {'-'*12} {'-'*12} {'-'*12} {'-'*9}")
    for lbl, key in (
        ("PP LOC", "pp_loc"),
        ("PP Tokens", "pp_tokens"),
        ("PP Bytes", "pp_bytes"),
        ("Unique Includes", "unique_includes"),
        ("Project Includes", "project_includes"),
        ("System Includes", "system_includes"),
    ):
        m = res[key]
        d_s = f"{m['delta']:+,}"
        p_s = f"{m['pct']:+.1f}%"
        col = c.green if m["delta"] < 0 else (c.red if m["delta"] > 0 else c.dim)
        lines.append(
            f"  {lbl:<20} {m['before']:>12,} {m['after']:>12,} "
            f"{' ' * max(0, 12 - len(d_s))}{col(d_s)} {' ' * max(0, 9 - len(p_s))}{col(p_s)}"
        )

    db = res["default_banned"]
    sb = res["strict_banned"]
    lines.append("")
    lines.append(
        "  Default banned eliminated : "
        + (
            c.green(", ".join(f"<{b}>" for b in db["eliminated"]))
            if db["eliminated"]
            else c.dim("none")
        )
        + f"  (remaining: {len(db['after'])})"
    )
    lines.append(
        "  Strict banned eliminated  : "
        + (
            c.green(", ".join(f"<{b}>" for b in sb["eliminated"]))
            if sb["eliminated"]
            else c.dim("none")
        )
        + f"  (remaining: {len(sb['after'])})"
    )
    if res["eliminated_project_includes"]:
        lines.append(
            f"  Eliminated project hdrs   : {len(res['eliminated_project_includes'])} "
            f"({', '.join(res['eliminated_project_includes'][:6])}"
            + (
                f", +{len(res['eliminated_project_includes']) - 6} more"
                if len(res["eliminated_project_includes"]) > 6
                else ""
            )
            + ")"
        )
    lines.append("")
    return "\n".join(lines)


def build_whatif_parser(prog: str = "bssan what-if-drop") -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog=prog,
        description=(
            "Simulate dropping one or more #include lines from a header in-memory "
            "and measure exact before/after PP LOC, tokens, unique includes, and "
            "eliminated banned headers (default & strict)."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument("target", help="Local C++ repo/header directory or git ref")
    ap.add_argument(
        "header",
        help="Header path (relative to header root, e.g. foo/bar.hpp, or file path)",
    )
    ap.add_argument(
        "--drop",
        action="append",
        required=True,
        help="Include target, canonical relative path, or glob to drop (repeatable)",
    )
    ap.add_argument(
        "--transitive",
        "--shadow",
        dest="transitive",
        action="store_true",
        help=(
            "Shadow matching transitively included project/system headers via an "
            "ephemeral temp overlay (files on disk remain untouched)"
        ),
    )
    ap.add_argument(
        "--repo",
        type=Path,
        help="Git repo / bare mirror path for resolving git refs",
    )
    ap.add_argument(
        "-p",
        "--cdb",
        dest="cdb",
        type=Path,
        help="Build directory or compile_commands.json path for include/define flags",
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
        "--std",
        default=None,
        help="C++ standard (default: CDB -std= when -p given, else c++20)",
    )
    ap.add_argument(
        "--clang",
        "--cxx",
        "--compiler",
        dest="clang",
        default="clang++",
        help="C++ compiler executable (default: clang++; g++ also supported for Pass 1 / --flag-matrix)",
    )
    ap.add_argument(
        "--extra-flag",
        dest="extra_flags",
        action="append",
        default=[],
        help="Extra compiler flag (repeatable, e.g. --extra-flag=-mavx2)",
    )
    ap.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_TIMEOUT_S,
        help=f"Per-command process-group timeout in seconds (0 = unlimited; default: {int(DEFAULT_TIMEOUT_S)})",
    )
    ap.add_argument("--markdown", action="store_true", help="Emit Markdown table")
    ap.add_argument(
        "--json",
        dest="json_out",
        help="Write JSON report to PATH (or '-' for stdout)",
    )
    ap.add_argument("--no-color", action="store_true", help="Disable ANSI colors")
    return ap


def run_whatif_cli(
    argv: list[str],
    *,
    prog: str = "bssan what-if-drop",
    default_repo: Path | None = None,
) -> int:
    ap = build_whatif_parser(prog=prog)
    args = ap.parse_args(argv)

    if not shutil.which(args.clang):
        print(f"error: compiler '{args.clang}' not found on PATH", file=sys.stderr)
        return 2

    cdb_inc: list[Path] = []
    cdb_def: list[str] = []
    cdb_extra: list[str] = []
    std = args.std
    if args.cdb:
        try:
            agg = aggregate_cdb_header_flags(load_compile_commands(args.cdb))
        except (OSError, ValueError) as ex:
            print(f"error: {ex}", file=sys.stderr)
            return 2
        if std is None and agg.get("std"):
            std = str(agg["std"])
        cdb_inc = list(agg.get("include_dirs") or [])
        cdb_def = list(agg.get("defines") or [])
        cdb_extra = list(agg.get("extra_flags") or [])
    if std is None:
        std = "c++20"

    repo = args.repo or default_repo
    with tempfile.TemporaryDirectory(prefix="bssan-whatif-") as tmpdir:
        try:
            target_dir, rev, _ = resolve_ref_or_path_readonly(
                args.target, repo, Path(tmpdir), slug="whatif", timeout_s=args.timeout
            )
        except (ValueError, RuntimeError) as ex:
            print(f"error: {ex}", file=sys.stderr)
            return 2

        header_root = resolve_header_root(target_dir)
        inc_dirs = detect_include_dirs_for_repo(target_dir)
        for p in [*args.includes, *cdb_inc]:
            rp = Path(p).resolve()
            if rp not in inc_dirs:
                inc_dirs.append(rp)

        hdr_cand = Path(args.header)
        if not hdr_cand.is_absolute():
            if header_root and (header_root / args.header).is_file():
                hdr_cand = header_root / args.header
            elif (target_dir / args.header).is_file():
                hdr_cand = target_dir / args.header
        if not hdr_cand.is_file():
            print(
                f"error: header '{args.header}' not found under {header_root or target_dir}",
                file=sys.stderr,
            )
            return 2

        res = run_what_if_drop(
            hdr_cand,
            args.drop,
            clang=args.clang,
            std=std,
            header_root=header_root,
            include_dirs=inc_dirs,
            defines=[*cdb_def, *args.defines],
            extra_flags=[*cdb_extra, *args.extra_flags],
            timeout_s=args.timeout,
            transitive=bool(args.transitive),
        )
        res["target"] = {"spec": args.target, "rev": rev}

    if args.json_out:
        raw = json.dumps(res, indent=2) + "\n"
        if args.json_out == "-":
            sys.stdout.write(raw)
        else:
            out_p = Path(args.json_out)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text(raw, encoding="utf-8")

    if args.json_out != "-":
        c = Colors(
            enabled=(not args.no_color and not args.markdown and sys.stdout.isatty())
        )
        sys.stdout.write(
            format_what_if_drop_report(res, markdown=args.markdown, colors=c)
        )
    return 0


# =============================================================================
# PASS 2: Header Hygiene, Self-Containment, Guard Collisions, clang-tidy,
#         & Real-World HeaderBS Pitfall Scanner
# =============================================================================


def strip_comments_preserve_lines(text: str) -> list[str]:
    """Replace /* ... */ with same-line-count spaces and strip // comments."""
    no_block = BLOCK_COMMENT_RE.sub(
        lambda m: "\n" * m.group(0).count("\n"), text
    )
    out: list[str] = []
    for ln in no_block.splitlines():
        in_str = False
        esc = False
        cut = len(ln)
        for i, ch in enumerate(ln):
            if esc:
                esc = False
                continue
            if ch == "\\" and in_str:
                esc = True
                continue
            if ch == '"':
                in_str = not in_str
            elif not in_str and ch == "/" and i + 1 < len(ln) and ln[i + 1] == "/":
                cut = i
                break
        out.append(ln[:cut])
    return out


def extract_include_guard(lines: list[str]) -> tuple[str | None, str | None, int]:
    """Return (ifndef_macro, define_macro, line_no) for top-of-file include guard."""
    for idx, ln in enumerate(lines[:30]):
        s = ln.strip()
        if not s:
            continue
        if s.startswith("#pragma once"):
            return (None, None, 0)
        m = IFNDEF_RE.match(s)
        if m:
            gname = m.group(1) or m.group(2)
            for j in range(idx + 1, min(idx + 5, len(lines))):
                dm = DEFINE_RE.match(lines[j])
                if dm:
                    return (gname, dm.group(1), idx + 1)
            return (gname, None, idx + 1)
        if not s.startswith("#"):
            break
    return (None, None, 0)


def scan_headerbs_patterns(
    header: Path, rel: str
) -> tuple[list[dict[str, Any]], list[str], tuple[str | None, str | None, int], bool]:
    """Fast static scan for high-signal C++ HeaderBS pitfalls."""
    try:
        raw = header.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return [], [], (None, None, 0), False

    lines = strip_comments_preserve_lines(raw)
    guard_info = extract_include_guard(lines)
    guard_macro = guard_info[0]
    findings: list[dict[str, Any]] = []

    def add(lno: int, check: str, msg: str) -> None:
        findings.append(
            {"file": rel, "line": lno, "col": 1, "check": check, "message": msg}
        )

    if guard_info[0] and guard_info[1] and guard_info[0] != guard_info[1]:
        add(
            guard_info[2],
            "bssan:mismatched-include-guard",
            f"#ifndef {guard_info[0]} paired with different #define {guard_info[1]}",
        )

    if guard_macro:
        stem_base = re.sub(r"_v$", "", header.stem)
        stem_norm = re.sub(r"[^A-Z0-9]", "", stem_base.upper())
        guard_norm = re.sub(r"[^A-Z0-9]", "", guard_macro.upper())
        if len(stem_norm) >= 4 and stem_norm not in guard_norm:
            add(
                guard_info[2],
                "bssan:wrong-include-guard-name",
                f"include guard '{guard_macro}' does not match header filename '{header.name}' (swapped/copy-pasted guard?)",
            )

    is_umbrella = not any(
        ln.strip() and not ln.lstrip().startswith("#") for ln in lines
    )

    defined: list[str] = []
    undefd: set[str] = set()
    pp_stack: list[tuple[str, bool]] = []

    def is_excluded_on_msvc() -> bool:
        for cond, in_else in pp_stack:
            if "_MSC_VER" in cond:
                if in_else and ("ifndef" not in cond and "!defined" not in cond):
                    return True
                if not in_else and ("ifndef" in cond or "!defined" in cond):
                    return True
            if "_CRT_SECURE_NO_WARNINGS" in cond and not in_else:
                return True
        return False

    n_lines = len(lines)
    i = 0
    while i < n_lines:
        ln = lines[i]
        lno = i + 1
        joined = ln
        if ln.lstrip().startswith("#"):
            while joined.rstrip().endswith("\\") and i + 1 < n_lines:
                i += 1
                joined = joined.rstrip()[:-1] + " " + lines[i]

        stripped = joined.lstrip()
        if stripped.startswith("#"):
            if re.match(r"#\s*(?:if|ifdef|ifndef)\b", stripped):
                pp_stack.append((stripped, False))
            elif re.match(r"#\s*elif\b", stripped) and pp_stack:
                pp_stack[-1] = (stripped, False)
            elif re.match(r"#\s*else\b", stripped) and pp_stack:
                pp_stack[-1] = (pp_stack[-1][0], True)
            elif re.match(r"#\s*endif\b", stripped) and pp_stack:
                pp_stack.pop()

            sm = SIMD_INCLUDE_RE.match(joined)
            if sm:
                simd_hdr = sm.group(1)
                add(
                    lno,
                    "bssan:simd-intrinsics-in-header",
                    f"SIMD intrinsic umbrella header <{simd_hdr}> included in public header "
                    f"(massive PP LOC blowup under -mavx2/-march=native; isolate in .cpp or thin wrapper)",
                )

        dm = DEFINE_RE.match(joined)
        if dm:
            defined.append(dm.group(1))
        um = UNDEF_RE.match(joined)
        if um:
            undefd.add(um.group(1))

        if "__has_include" in joined:
            for hm in HAS_INCLUDE_RE.finditer(joined):
                inc_name = hm.group(1)
                if inc_name in POST_CPP20_STD_HEADERS:
                    has_ver_guard = bool(
                        re.search(
                            r"\b(__cplusplus|_MSVC_LANG|__cpp_lib_[A-Za-z0-9_]+)\b",
                            joined,
                        )
                    )
                    if not has_ver_guard:
                        add(
                            lno,
                            "bssan:bare-has-include",
                            f"bare __has_include(<{inc_name}>) without __cplusplus/_MSVC_LANG guard "
                            f"(breaks MSVC /std:c++20 /WX STL4038)",
                        )

        if not is_excluded_on_msvc():
            for cm in CRT_UNSAFE_RE.finditer(joined):
                fn = cm.group(1)
                add(
                    lno,
                    "bssan:msvc-crt-unsafe",
                    f"unprotected '{fn}()' in header (triggers MSVC C4996 under /WX)",
                )

        if INVOKE_RESULT_RE.search(joined):
            add(
                lno,
                "bssan:msvc-invoke-result",
                "std::invoke_result(_t) in header (MSVC C3539 hazard with deduced auto function templates; prefer decltype)",
            )

        for ctm in CTYPE_CALL_RE.finditer(joined):
            arg = ctm.group(2)
            if "unsigned char" not in arg and "uint8_t" not in arg:
                add(
                    lno,
                    "bssan:signed-char-ctype",
                    f"std::{ctm.group(1)}({arg.strip()}) without static_cast<unsigned char> (UB on negative/UTF-8 char)",
                )

        if STRINGSTREAM_RE.search(joined):
            add(
                lno,
                "bssan:stringstream-in-header",
                "std::*stringstream used directly in header (heavy <sstream> parse + per-instantiation codegen bloat)",
            )

        if ALWAYS_INLINE_RE.search(joined) and not stripped.startswith("#"):
            brace_depth = 0
            started = False
            body_lines = 0
            for k in range(i, min(n_lines, i + 80)):
                s_k = lines[k]
                if "{" in s_k:
                    started = True
                    brace_depth += s_k.count("{")
                if "}" in s_k:
                    brace_depth -= s_k.count("}")
                if started:
                    body_lines += 1
                    if brace_depth <= 0:
                        break
                elif ";" in s_k:
                    break
            if started and body_lines > 15:
                add(
                    lno,
                    "bssan:always-inline-large-fn",
                    f"always_inline on large ({body_lines}-line) header function (can blow up OptModule/CodeGen)",
                )

        i += 1

    leaked_macros: list[str] = []
    seen_m: set[str] = set()
    for name in defined:
        if name == guard_macro or name in undefd or name in seen_m:
            continue
        seen_m.add(name)
        leaked_macros.append(name)

    return findings, leaked_macros, guard_info, is_umbrella


def run_pass2_header(
    header: Path,
    clang: str,
    clang_tidy: str | None,
    tidy_checks: str,
    header_filter_re: str,
    common_flags: list[str],
    display_roots: list[Path],
    no_missing_includes: bool,
    strict_warnings: bool,
    *,
    cdb_dir: Path | None = None,
    timeout_s: float | None = DEFAULT_TIMEOUT_S,
    user_root_strs: list[str] | None = None,
    cache: DepHashCache | None = None,
    compiler_sig: dict[str, Any] | None = None,
    tidy_sig: dict[str, Any] | None = None,
    canonical_flags: list[str] | None = None,
    include_tree_hash: str | None = None,
    search_dirs: list[Path] | None = None,
    header_filter_mode: str = "all",
    cdb_sha256: str | None = None,
) -> dict[str, Any]:
    rel = rel_display(header, display_roots)
    header_norm = os.path.normpath(str(header.resolve()))
    eff_user_roots = (
        list(user_root_strs)
        if user_root_strs is not None
        else [os.path.normpath(str(p.resolve())) for p in display_roots]
    )

    cache_key: str | None = None
    if (
        cache is not None
        and cache.enabled
        and compiler_sig is not None
        and canonical_flags is not None
        and include_tree_hash is not None
    ):
        hdr_sha = cache.sha256_file(header)
        if hdr_sha is not None:
            tidy_req = bool(clang_tidy)
            dot_tidy_sha = cache.dot_clang_tidy_sha256(header) if tidy_req else None
            p2_opts = [
                bool(strict_warnings),
                bool(no_missing_includes),
                tidy_req,
                tidy_sig if tidy_req else None,
                tidy_checks if tidy_req else "",
                header_filter_mode if tidy_req else "",
                dot_tidy_sha,
                cdb_sha256 if tidy_req else None,
            ]
            cache_key = compute_manifest_key(
                pass_id="pass2",
                compiler_sig=compiler_sig,
                canonical_flags=canonical_flags,
                include_tree_hash=include_tree_hash,
                header_rel=rel,
                header_sha256=hdr_sha,
                pass_opts=p2_opts,
            )
            cached = cache.lookup(
                cache_key,
                include_tree_hash=include_tree_hash,
                search_dirs=search_dirs,
            )
            if cached is not None:
                out = rehydrate_pass2_from_cache(cached, rel)
                out["_cache_hit"] = True
                return out

    pattern_findings, leaked_macros, guard_info, is_umbrella = scan_headerbs_patterns(
        header, rel
    )

    is_gcc = _is_gcc_compiler(clang)
    warn_flags = [
        "-Wall",
        "-Wextra",
        "-Wextra-semi",
    ]
    if not is_gcc:
        warn_flags.extend(
            [
                "-Wheader-hygiene",
                "-Wheader-guard",
                "-Wno-pragma-once-outside-header",
            ]
        )
    if strict_warnings:
        warn_flags.extend(["-Wsign-conversion", "-Wshadow"])

    syntax_cmd = [
        clang,
        "-x",
        "c++",
        *common_flags,
        "-fsyntax-only",
        "-H",
        *warn_flags,
        "-",
    ]
    dbl_src = f'#include "{header}"\n#include "{header}"\n'
    p_dbl = run_subprocess_guarded(syntax_cmd, input_text=dbl_src, timeout_s=timeout_s)

    self_contained = True
    guard_ok = True
    timed_out = p_dbl.timed_out
    compile_error = ""
    clang_warnings: list[dict[str, Any]] = []
    p2_proj_deps: set[str] = set()
    p2_sys_deps: set[str] = set()

    def _clean_err_lines(raw_err: str) -> list[str]:
        return [
            ln
            for ln in raw_err.splitlines()
            if not H_LINE_RE.match(ln) and ln.strip()
        ]

    if p_dbl.timed_out:
        self_contained = False
        compile_error = "\n".join(_clean_err_lines(p_dbl.stderr)[:6]) or p_dbl.stderr
    elif p_dbl.returncode != 0:
        p_single = run_subprocess_guarded(
            syntax_cmd,
            input_text=f'#include "{header}"\n',
            timeout_s=timeout_s,
        )
        timed_out = timed_out or p_single.timed_out
        if p_single.timed_out or p_single.returncode != 0:
            self_contained = False
            compile_error = "\n".join(_clean_err_lines(p_single.stderr)[:6])
        else:
            guard_ok = False
            compile_error = "\n".join(_clean_err_lines(p_dbl.stderr)[:6])
    else:
        for line in p_dbl.stderr.splitlines():
            hm = H_LINE_RE.match(line)
            if hm:
                inc_path = os.path.normpath(hm.group(2).strip())
                if inc_path != header_norm:
                    if is_system_path(inc_path, eff_user_roots):
                        p2_sys_deps.add(inc_path)
                    else:
                        p2_proj_deps.add(inc_path)
                continue
            m = CLANG_WARN_RE.match(line)
            if not m:
                continue
            fpath, lno, col, sev, msg, flag = m.groups()
            if sev == "warning" and os.path.normpath(fpath) == header_norm:
                warn_prefix = "gcc" if is_gcc else "clang"
                clang_warnings.append(
                    {
                        "file": rel,
                        "line": int(lno),
                        "col": int(col),
                        "check": f"{warn_prefix}:{flag or 'warning'}",
                        "message": msg,
                    }
                )

    tidy_findings: list[dict[str, Any]] = []
    tidy_error = ""
    if clang_tidy and self_contained:
        tidy_cmd = [
            clang_tidy,
            f"--checks={tidy_checks}",
            f"--header-filter={header_filter_re}",
        ]
        if cdb_dir is not None:
            tidy_cmd.extend(["-p", str(cdb_dir), str(header)])
        else:
            tidy_cmd.extend([str(header), "--", "-x", "c++", *common_flags])
        p_tidy = run_subprocess_guarded(tidy_cmd, timeout_s=timeout_s)
        timed_out = timed_out or p_tidy.timed_out
        hdr_has_cpp_lib = False
        try:
            hdr_has_cpp_lib = "__cpp_lib_" in header.read_text(encoding="utf-8", errors="replace")
        except OSError:
            pass
        for line in p_tidy.stdout.splitlines():
            m = DIAG_RE.match(line)
            if not m:
                continue
            fpath, lno, col, sev, msg, check = m.groups()
            if sev != "warning":
                continue
            fnorm = os.path.normpath(fpath)
            if fnorm != header_norm and check != "misc-header-include-cycle":
                continue
            subkind = check
            if check == "misc-include-cleaner":
                if "is not used directly" in msg:
                    if is_umbrella:
                        continue
                    if hdr_has_cpp_lib and (
                        "<version>" in msg
                        or "included header version " in msg
                        or "header 'version'" in msg
                    ):
                        continue
                    subkind = "include-cleaner:unused"
                elif "no header providing" in msg:
                    if no_missing_includes:
                        continue
                    subkind = "include-cleaner:missing"
            tidy_findings.append(
                {
                    "file": rel_display(Path(fnorm), display_roots),
                    "line": int(lno),
                    "col": int(col),
                    "check": subkind,
                    "message": msg,
                }
            )
        if (p_tidy.timed_out or p_tidy.returncode != 0) and not tidy_findings:
            tidy_error = "\n".join(
                (p_tidy.stderr or p_tidy.stdout).splitlines()[:4]
            )

    res = {
        "header": rel,
        "is_umbrella": is_umbrella,
        "self_contained": self_contained,
        "guard_ok": guard_ok,
        "timed_out": timed_out,
        "guard_macro": guard_info[0],
        "guard_line": guard_info[2],
        "compile_error": compile_error,
        "clang_warnings": clang_warnings,
        "tidy_findings": tidy_findings,
        "pattern_findings": pattern_findings,
        "tidy_error": tidy_error,
        "leaked_macros": leaked_macros,
        "tidy_ran": bool(clang_tidy and self_contained),
    }

    if (
        self_contained
        and guard_ok
        and not timed_out
        and not tidy_error
        and cache is not None
        and cache.enabled
        and cache_key is not None
    ):
        cache.store(
            cache_key,
            proj_dep_paths=p2_proj_deps,
            sys_dep_paths=p2_sys_deps,
            result=prepare_pass2_for_cache(res),
            header_path=header,
            include_tree_hash=include_tree_hash,
            search_dirs=search_dirs,
        )

    res["_cache_hit"] = False
    return res


def select_tidy_subset(
    headers: list[Path],
    pass1_report: dict[str, Any] | None,
    tidy_limit: int,
) -> set[Path]:
    """Select which headers run clang-tidy (all if limit <= 0, else top-N by impact)."""
    if tidy_limit <= 0 or len(headers) <= tidy_limit:
        return set(headers)
    if not pass1_report:
        return set(headers[:tidy_limit])

    by_rel = {Path(h["abs_path"]).resolve(): h for h in pass1_report.get("headers", [])}
    fan_in_map: Counter[str] = Counter()
    for h in pass1_report.get("headers", []):
        for dep in h.get("project_include_list", []):
            fan_in_map[dep] += 1

    def impact_score(p: Path) -> tuple[int, int]:
        info = by_rel.get(p.resolve())
        if not info:
            return (0, 0)
        fi = fan_in_map.get(info["header"], 0)
        return (fi * 1000 + info["pp_loc"], info["pp_loc"])

    ranked = sorted(headers, key=impact_score, reverse=True)
    return set(ranked[:tidy_limit])


def run_pass2(
    headers: list[Path],
    args: argparse.Namespace,
    common_flags: list[str],
    display_roots: list[Path],
    pass1_report: dict[str, Any] | None = None,
    *,
    cdb_dir: Path | None = None,
    include_dirs: list[Path] | None = None,
    cache: DepHashCache | None = None,
) -> dict[str, Any]:
    clang_tidy = (
        shutil.which(args.clang_tidy)
        if (args.clang_tidy and not args.no_tidy)
        else None
    )
    tidy_set = (
        select_tidy_subset(headers, pass1_report, args.tidy_limit)
        if clang_tidy
        else set()
    )
    if args.header_root:
        header_filter_re = re.escape(str(args.header_root.resolve())) + ".*"
        header_filter_mode = "header_root"
    else:
        header_filter_re = ".*"
        header_filter_mode = "all"

    eff_inc_dirs = (
        list(include_dirs)
        if include_dirs is not None
        else [Path(p).resolve() for p in (getattr(args, "includes", None) or [])]
    )
    user_root_strs = [os.path.normpath(str(p.resolve())) for p in eff_inc_dirs]
    if args.header_root:
        hr = os.path.normpath(str(args.header_root.resolve()))
        if hr not in user_root_strs:
            user_root_strs.append(hr)

    cache_enabled = not getattr(args, "no_cache", False)
    if cache is None:
        hr_anchor, rr_anchor = resolve_canon_roots(args.header_root, eff_inc_dirs)
        cache = DepHashCache(
            enabled=cache_enabled,
            cache_dir=getattr(args, "cache_dir", None),
            header_root=hr_anchor,
            repo_root=rr_anchor,
        )

    compiler_sig: dict[str, Any] | None = None
    tidy_sig: dict[str, Any] | None = None
    canon_flags: list[str] | None = None
    tree_hash: str | None = None
    search_dirs: list[Path] | None = None
    cdb_sha256: str | None = None
    if cache.enabled and headers:
        compiler_sig = get_tool_signature(args.clang)
        if clang_tidy:
            tidy_sig = get_tool_signature(clang_tidy)
            if cdb_dir is not None:
                cdb_file = cdb_dir / "compile_commands.json"
                if cdb_file.is_file():
                    cdb_sha256 = cache.sha256_file(cdb_file)
        canon_flags = canonicalize_flags(
            common_flags, cache.header_root, cache.repo_root
        )
        tree_hash = compute_include_tree_hash(common_flags, PRUNED_WALK_DIRS)
        search_dirs = extract_user_include_dirs(common_flags)

    timeout_s = getattr(args, "timeout", DEFAULT_TIMEOUT_S)
    results: list[dict[str, Any]] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.jobs) as ex:
        futs = [
            ex.submit(
                run_pass2_header,
                h,
                args.clang,
                clang_tidy if h in tidy_set else None,
                args.tidy_checks,
                header_filter_re,
                common_flags,
                display_roots,
                args.no_missing_includes,
                args.strict_warnings,
                cdb_dir=cdb_dir,
                timeout_s=timeout_s,
                user_root_strs=user_root_strs,
                cache=cache,
                compiler_sig=compiler_sig,
                tidy_sig=tidy_sig,
                canonical_flags=canon_flags,
                include_tree_hash=tree_hash,
                search_dirs=search_dirs,
                header_filter_mode=header_filter_mode,
                cdb_sha256=cdb_sha256,
            )
            for h in headers
        ]
        for fut in concurrent.futures.as_completed(futs):
            results.append(fut.result())

    results.sort(key=lambda r: r["header"])

    cache_hits = sum(1 for r in results if r.pop("_cache_hit", False))
    cache_misses = len(results) - cache_hits

    guard_map: dict[str, list[tuple[str, int]]] = defaultdict(list)
    for r in results:
        if r["guard_macro"]:
            guard_map[r["guard_macro"]].append((r["header"], r["guard_line"]))

    guard_collision_findings: list[dict[str, Any]] = []
    for gmacro, locs in sorted(guard_map.items()):
        if len(locs) > 1:
            files_str = ", ".join(h for h, _ in locs)
            for h, lno in locs:
                guard_collision_findings.append(
                    {
                        "file": h,
                        "line": lno,
                        "col": 1,
                        "check": "bssan:duplicate-include-guard",
                        "message": f"include guard '{gmacro}' collides across headers: {files_str}",
                    }
                )

    by_check: Counter[str] = Counter()
    seen_diags: set[tuple[str, int, str, str]] = set()
    all_findings: list[dict[str, Any]] = []
    for f in guard_collision_findings:
        key = (f["file"], f["line"], f["check"], f["message"])
        if key not in seen_diags:
            seen_diags.add(key)
            all_findings.append(f)
            by_check[f["check"]] += 1

    for r in results:
        for f in r["clang_warnings"] + r["tidy_findings"] + r["pattern_findings"]:
            key = (f["file"], f["line"], f["check"], f["message"])
            if key in seen_diags:
                continue
            seen_diags.add(key)
            all_findings.append(f)
            by_check[f["check"]] += 1

    return {
        "clang_tidy_used": bool(clang_tidy),
        "clang_tidy_headers": sum(1 for r in results if r["tidy_ran"]),
        "headers_scanned": len(results),
        "cache_hits": cache_hits,
        "cache_misses": cache_misses,
        "self_containment_failures": sum(1 for r in results if not r["self_contained"]),
        "guard_failures": sum(
            1 for r in results if r["self_contained"] and not r["guard_ok"]
        ),
        "guard_collisions": len(guard_collision_findings),
        "total_findings": len(all_findings),
        "findings_by_check": dict(by_check.most_common()),
        "headers_with_leaked_macros": sum(1 for r in results if r["leaked_macros"]),
        "findings": all_findings,
        "headers": results,
    }


# =============================================================================
# PASS 3: Deterministic AST / Template Stats + `-ftime-trace` + Peak RSS +
#         Quadratic Mangled-Symbol & Section Bloat + Smells
# =============================================================================


def parse_clang_print_stats(stderr: str) -> dict[str, int]:
    """Parse deterministic counters from `clang++ -Xclang -print-stats`."""
    stats: dict[str, int] = {}
    section = ""

    def set_if(m: re.Match[str] | None, key: str) -> None:
        if m:
            stats[key] = int(m.group(1))

    for raw_line in stderr.splitlines():
        line = raw_line.strip()
        if line.startswith("*** ") and line.endswith(":"):
            section = line[4:-1]
            continue

        if section == "Semantic Analysis Stats":
            set_if(re.match(r"^Bytes allocated:\s+(\d+)$", line), "sema_bytes")
        elif section == "Analysis Based Warnings Stats":
            set_if(re.match(r"^(\d+)\s+functions analyzed", line), "functions_analyzed")
            set_if(re.match(r"^(\d+)\s+CFG blocks built", line), "cfg_blocks_built")
            set_if(
                re.match(r"^(\d+)\s+max CFG blocks per function", line),
                "max_cfg_blocks",
            )
        elif section == "AST Context Stats":
            set_if(re.match(r"^(\d+)\s+types total\.$", line), "types_total")
            set_if(
                re.match(r"^(\d+)\s+TemplateSpecialization types,", line),
                "template_spec_types",
            )
            set_if(
                re.match(r"^(\d+)\s+SubstTemplateTypeParm types,", line),
                "subst_tpl_parm_types",
            )
            set_if(
                re.match(r"^(\d+)\s+DependentName types,", line),
                "dependent_name_types",
            )
            set_if(re.match(r"^(\d+)\s+Decltype types,", line), "decltype_types")
            set_if(
                re.match(r"^(\d+)\s+PackExpansion types,", line),
                "pack_expansion_types",
            )
            set_if(re.match(r"^Total bytes = (\d+)$", line), "types_bytes")
            set_if(
                re.match(r"^(\d+)/\d+\s+implicit destructors created$", line),
                "implicit_dtors_created",
            )
        elif section == "PCH/Modules Loaded":
            set_if(re.match(r"^Bytes allocated:\s+(\d+)$", line), "ast_alloc_bytes")
        elif section == "Decl Stats":
            set_if(re.match(r"^(\d+)\s+decls total\.$", line), "decls_total")
            set_if(
                re.match(r"^(\d+)\s+ClassTemplateSpecialization decls,", line),
                "class_tpl_specs",
            )
            set_if(
                re.match(r"^(\d+)\s+ClassTemplatePartialSpecialization decls,", line),
                "class_tpl_partial_specs",
            )
            set_if(
                re.match(r"^(\d+)\s+VarTemplateSpecialization decls,", line),
                "var_tpl_specs",
            )
            set_if(
                re.match(r"^(\d+)\s+ImplicitConceptSpecialization decls,", line),
                "implicit_concept_specs",
            )
            set_if(re.match(r"^(\d+)\s+Function decls,", line), "function_decls")
            set_if(re.match(r"^(\d+)\s+CXXMethod decls,", line), "cxx_method_decls")
            set_if(re.match(r"^(\d+)\s+Binding decls,", line), "binding_decls")
            set_if(re.match(r"^Total bytes = (\d+)$", line), "decls_bytes")
        elif section == "Stmt/Expr Stats":
            set_if(re.match(r"^(\d+)\s+stmts/exprs total\.$", line), "stmts_total")
            set_if(re.match(r"^(\d+)\s+ConstantExpr,", line), "constant_exprs")
            set_if(
                re.match(r"^(\d+)\s+ConceptSpecializationExpr,", line),
                "concept_spec_exprs",
            )
            set_if(re.match(r"^(\d+)\s+CXXFoldExpr,", line), "fold_exprs")
            set_if(re.match(r"^Total bytes = (\d+)$", line), "stmts_bytes")
        elif section == "Preprocessor Stats":
            set_if(
                re.match(r"^(\d+)\s+source files entered\.$", line),
                "pp_files_entered",
            )
            set_if(
                re.match(r"^(\d+)\s+max include stack depth$", line),
                "pp_max_include_depth",
            )
            m_mac = re.match(
                r"^(\d+)/(\d+)/(\d+)\s+obj/fn/builtin macros expanded", line
            )
            if m_mac:
                stats["pp_macros_expanded"] = (
                    int(m_mac.group(1)) + int(m_mac.group(2)) + int(m_mac.group(3))
                )
        elif section == "HeaderSearch Stats":
            set_if(re.match(r"^(\d+)\s+files tracked\.$", line), "headers_tracked")
            set_if(
                re.match(r"^(\d+)\s+#import/#pragma once files\.$", line),
                "pragma_once_files",
            )
            set_if(
                re.match(r"^(\d+)\s+#include/#include_next/#import\.$", line),
                "includes_attempted",
            )
            set_if(
                re.match(
                    r"^(\d+)\s+#includes skipped due to the multi-include optimization\.$",
                    line,
                ),
                "includes_skipped_miopt",
            )
        elif section == "Identifier Table Stats":
            set_if(re.match(r"^#\s*Identifiers:\s+(\d+)$", line), "unique_identifiers")

    return stats


def inspect_elf_sections(
    obj_path: Path, clang: str, *, timeout_s: float | None = 30.0
) -> dict[str, int]:
    """Summarize ELF section sizes (.text, .rodata, .strtab, .symtab, .debug_*)."""
    readelf = find_companion_tool(clang, ("llvm-readelf", "readelf"))
    if not readelf:
        return {}
    p = run_subprocess_guarded([readelf, "-W", "-S", str(obj_path)], timeout_s=timeout_s)
    if p.timed_out or p.returncode != 0:
        return {}
    buckets: Counter[str] = Counter()
    sec_re = re.compile(
        r"^\s*\[\s*\d+\]\s+(\S+)\s+\S+\s+[0-9a-fA-F]+\s+[0-9a-fA-F]+\s+([0-9a-fA-F]+)"
    )
    for line in p.stdout.splitlines():
        m = sec_re.match(line)
        if not m:
            continue
        name, hex_sz = m.group(1), m.group(2)
        sz = int(hex_sz, 16)
        if sz == 0:
            continue
        if name.startswith(".text"):
            buckets[".text"] += sz
        elif name.startswith(".rodata"):
            buckets[".rodata"] += sz
        elif name.startswith(".debug"):
            buckets[".debug"] += sz
        elif name in (".strtab", ".symtab", ".eh_frame"):
            buckets[name] += sz
    return dict(buckets)


def inspect_object_symbols(
    obj_path: Path,
    clang: str,
    top_n: int = 8,
    *,
    all_families: bool = False,
    timeout_s: float | None = 30.0,
) -> dict[str, Any]:
    """Deterministic `.o` bloat & quadratic mangled-symbol-name analyzer."""
    if not obj_path.is_file():
        return {}
    obj_bytes = obj_path.stat().st_size
    sections = inspect_elf_sections(obj_path, clang, timeout_s=timeout_s)
    out: dict[str, Any] = {"obj_bytes": obj_bytes, "sections": sections}

    nm = find_companion_tool(clang, ("llvm-nm", "nm"))
    if not nm:
        return out

    p_raw = run_subprocess_guarded(
        [nm, "-S", "--defined-only", str(obj_path)], timeout_s=timeout_s
    )
    p_dem = run_subprocess_guarded(
        [nm, "-C", "-S", "--defined-only", str(obj_path)], timeout_s=timeout_s
    )
    if (
        p_raw.timed_out
        or p_dem.timed_out
        or p_raw.returncode != 0
        or p_dem.returncode != 0
    ):
        return out

    raw_lines = p_raw.stdout.splitlines()
    dem_lines = p_dem.stdout.splitlines()
    # Never attach a size to the wrong family if one listing was truncated
    # or the tool sorted the demangled symbols differently.
    if len(raw_lines) != len(dem_lines):
        return out

    total_mangled_bytes = 0
    max_mangled_len = 0
    max_mangled_dem = ""
    syms: list[tuple[int, str, str, int]] = []
    families: dict[str, list[int]] = {}

    for rln, dln in zip(raw_lines, dem_lines):
        rparts = rln.split(None, 3)
        dparts = dln.split(None, 3)
        if len(rparts) < 3 or len(dparts) < 3:
            continue
        if len(rparts) == 4:
            if len(dparts) != 4 or rparts[:3] != dparts[:3]:
                return out
            try:
                sz = int(rparts[1], 16)
            except ValueError:
                return out
            stype, mname = rparts[2], rparts[3]
            dname = dparts[3]
        else:
            sz = 0
            stype, mname = rparts[1], rparts[2]
            dname = dparts[2] if len(dparts) == 3 else mname

        mlen = len(mname)
        total_mangled_bytes += mlen
        if mlen > max_mangled_len:
            max_mangled_len = mlen
            max_mangled_dem = dname

        syms.append((sz, stype, dname, mlen))

        fam = strip_template_args(dname)
        if fam:
            ent = families.get(fam)
            if ent is None:
                families[fam] = [1, mlen, sz]
            else:
                ent[0] += 1
                ent[1] += mlen
                ent[2] += sz

    syms.sort(key=lambda x: -x[0])
    top_mangled_families = sorted(
        (
            (fam, vals)
            for fam, vals in families.items()
            if vals[0] >= 2 or vals[1] >= 1024
        ),
        key=lambda kv: -kv[1][1],
    )[:top_n]
    top_code_families = sorted(
        (
            (fam, vals)
            for fam, vals in families.items()
            if vals[2] > 0
        ),
        key=lambda kv: (-kv[1][2], -kv[1][0], kv[0]),
    )[: None if all_families else max(top_n, 25)]

    out.update(
        {
            "defined_symbols": len(syms),
            "total_mangled_name_bytes": total_mangled_bytes,
            "max_mangled_name_len": max_mangled_len,
            "longest_mangled_symbol": shorten(max_mangled_dem, 120),
            "top_symbols": [
                {
                    "bytes": sz,
                    "mangled_len": mlen,
                    "type": typ,
                    "name": shorten(name, 110),
                }
                for sz, typ, name, mlen in syms[:top_n]
                if sz > 0
            ],
            "top_quadratic_symbol_families": [
                {
                    "family": shorten(fam, 100),
                    "count": vals[0],
                    "total_mangled_bytes": vals[1],
                    "avg_mangled_len": vals[1] // max(vals[0], 1),
                    "total_code_bytes": vals[2],
                }
                for fam, vals in top_mangled_families
            ],
            "top_code_symbol_families": [
                {
                    "family": shorten(fam, 100),
                    "full_family": fam,
                    "count": vals[0],
                    "total_code_bytes": vals[2],
                    "avg_code_bytes": vals[2] // max(vals[0], 1),
                    "total_mangled_bytes": vals[1],
                }
                for fam, vals in top_code_families
            ],
        }
    )
    return out


def extract_elf_symbol_table(
    obj_path: Path,
    clang: str = "clang++",
    *,
    timeout_s: float | None = 30.0,
) -> dict[str, Any]:
    """Extract full defined symbol sizes & family aggregates from an ELF `.o` (Clang or GCC)."""
    if not obj_path.is_file():
        raise FileNotFoundError(f"object file not found: {obj_path}")
    obj_bytes = obj_path.stat().st_size
    sections = inspect_elf_sections(obj_path, clang, timeout_s=timeout_s)
    nm = find_companion_tool(clang, ("llvm-nm", "nm"))
    if not nm:
        raise RuntimeError("neither llvm-nm nor nm found on PATH")

    p_raw = run_subprocess_guarded(
        [nm, "-S", "--defined-only", str(obj_path)], timeout_s=timeout_s
    )
    p_dem = run_subprocess_guarded(
        [nm, "-C", "-S", "--defined-only", str(obj_path)], timeout_s=timeout_s
    )
    if (
        p_raw.timed_out
        or p_dem.timed_out
        or p_raw.returncode != 0
        or p_dem.returncode != 0
    ):
        err = (p_raw.stderr or p_dem.stderr or "nm failed").strip()
        raise RuntimeError(f"{nm} failed on {obj_path}: {err[:240]}")

    symbols: dict[str, dict[str, Any]] = {}
    families: dict[str, dict[str, int]] = {}
    total_mangled_bytes = 0
    total_code_bytes = 0
    defined_count = 0

    for rln, dln in zip(p_raw.stdout.splitlines(), p_dem.stdout.splitlines()):
        rparts = rln.split(None, 3)
        dparts = dln.split(None, 3)
        if len(rparts) < 3 or len(dparts) < 3:
            continue
        if len(rparts) == 4:
            try:
                sz = int(rparts[1], 16)
            except ValueError:
                sz = 0
            stype, mname = rparts[2], rparts[3]
            dname = dparts[3] if len(dparts) == 4 else mname
        else:
            sz = 0
            stype, mname = rparts[1], rparts[2]
            dname = dparts[2] if len(dparts) == 3 else mname

        mlen = len(mname)
        defined_count += 1
        total_mangled_bytes += mlen
        total_code_bytes += sz

        # Aggregate duplicate local symbol names cleanly
        s_ent = symbols.get(dname)
        if s_ent is None:
            symbols[dname] = {
                "name": dname,
                "type": stype,
                "bytes": sz,
                "count": 1,
                "mangled_bytes": mlen,
            }
        else:
            s_ent["bytes"] += sz
            s_ent["count"] += 1
            s_ent["mangled_bytes"] += mlen

        fam = strip_template_args(dname) or dname
        f_ent = families.get(fam)
        if f_ent is None:
            families[fam] = {
                "count": 1,
                "code_bytes": sz,
                "mangled_bytes": mlen,
            }
        else:
            f_ent["count"] += 1
            f_ent["code_bytes"] += sz
            f_ent["mangled_bytes"] += mlen

    return {
        "path": str(obj_path),
        "obj_bytes": obj_bytes,
        "sections": sections,
        "defined_symbols": defined_count,
        "total_code_bytes": total_code_bytes,
        "total_mangled_name_bytes": total_mangled_bytes,
        "symbols": symbols,
        "families": families,
    }


def compute_elf_diff(
    before_obj: Path,
    after_obj: Path,
    *,
    clang: str = "clang++",
    top_n: int = 15,
    timeout_s: float | None = 30.0,
) -> dict[str, Any]:
    """Compare two ELF `.o` files (Clang or GCC) for section, symbol, and template-family bloat."""
    def _elf_pct_delta(b_val: int, a_val: int) -> float | None:
        if b_val <= 0:
            return None
        return round(((a_val - b_val) / b_val) * 100.0, 1)

    b_info = extract_elf_symbol_table(before_obj, clang=clang, timeout_s=timeout_s)
    a_info = extract_elf_symbol_table(after_obj, clang=clang, timeout_s=timeout_s)

    all_secs = sorted(set(b_info["sections"]) | set(a_info["sections"]))
    sec_diffs: list[dict[str, Any]] = []
    for sec in all_secs:
        bv = int(b_info["sections"].get(sec, 0))
        av = int(a_info["sections"].get(sec, 0))
        sec_diffs.append(
            {
                "section": sec,
                "before_bytes": bv,
                "after_bytes": av,
                "delta_bytes": av - bv,
                "delta_pct": _elf_pct_delta(bv, av),
            }
        )

    b_syms = b_info["symbols"]
    a_syms = a_info["symbols"]
    sym_deltas: list[dict[str, Any]] = []
    for nm in set(b_syms) | set(a_syms):
        bs = b_syms.get(nm)
        as_ = a_syms.get(nm)
        bb = int(bs["bytes"]) if bs else 0
        ab = int(as_["bytes"]) if as_ else 0
        db = ab - bb
        if db == 0:
            continue
        status = "new" if bs is None else ("removed" if as_ is None else "changed")
        sym_deltas.append(
            {
                "name": nm,
                "short_name": shorten(nm, 110),
                "type": (as_ or bs or {}).get("type", "?"),
                "status": status,
                "before_bytes": bb,
                "after_bytes": ab,
                "delta_bytes": db,
                "before_count": int(bs["count"]) if bs else 0,
                "after_count": int(as_["count"]) if as_ else 0,
            }
        )

    b_fams = b_info["families"]
    a_fams = a_info["families"]
    fam_deltas: list[dict[str, Any]] = []
    for fam in set(b_fams) | set(a_fams):
        bf = b_fams.get(fam)
        af = a_fams.get(fam)
        bc = int(bf["count"]) if bf else 0
        ac = int(af["count"]) if af else 0
        bb = int(bf["code_bytes"]) if bf else 0
        ab = int(af["code_bytes"]) if af else 0
        bm = int(bf["mangled_bytes"]) if bf else 0
        am = int(af["mangled_bytes"]) if af else 0
        db = ab - bb
        dm = am - bm
        if db == 0 and dm == 0 and ac == bc:
            continue
        fam_deltas.append(
            {
                "family": fam,
                "short_family": shorten(fam, 100),
                "before_count": bc,
                "after_count": ac,
                "delta_count": ac - bc,
                "before_code_bytes": bb,
                "after_code_bytes": ab,
                "delta_code_bytes": db,
                "before_mangled_bytes": bm,
                "after_mangled_bytes": am,
                "delta_mangled_bytes": dm,
            }
        )

    grown_syms = sorted(
        (r for r in sym_deltas if r["delta_bytes"] > 0),
        key=lambda r: (-r["delta_bytes"], r["name"]),
    )[:top_n]
    shrunk_syms = sorted(
        (r for r in sym_deltas if r["delta_bytes"] < 0),
        key=lambda r: (r["delta_bytes"], r["name"]),
    )[:top_n]
    grown_fams = sorted(
        (r for r in fam_deltas if r["delta_code_bytes"] > 0),
        key=lambda r: (-r["delta_code_bytes"], -r["delta_count"], r["family"]),
    )[:top_n]
    shrunk_fams = sorted(
        (r for r in fam_deltas if r["delta_code_bytes"] < 0),
        key=lambda r: (r["delta_code_bytes"], r["delta_count"], r["family"]),
    )[:top_n]

    return {
        "schema_version": SCHEMA_VERSION,
        "tool": "bssan",
        "subcommand": "elf-diff",
        "before": {
            "path": b_info["path"],
            "obj_bytes": b_info["obj_bytes"],
            "defined_symbols": b_info["defined_symbols"],
            "total_code_bytes": b_info["total_code_bytes"],
            "total_mangled_name_bytes": b_info["total_mangled_name_bytes"],
            "sections": b_info["sections"],
        },
        "after": {
            "path": a_info["path"],
            "obj_bytes": a_info["obj_bytes"],
            "defined_symbols": a_info["defined_symbols"],
            "total_code_bytes": a_info["total_code_bytes"],
            "total_mangled_name_bytes": a_info["total_mangled_name_bytes"],
            "sections": a_info["sections"],
        },
        "delta": {
            "obj_bytes": a_info["obj_bytes"] - b_info["obj_bytes"],
            "obj_pct": _elf_pct_delta(b_info["obj_bytes"], a_info["obj_bytes"]),
            "defined_symbols": a_info["defined_symbols"] - b_info["defined_symbols"],
            "total_code_bytes": a_info["total_code_bytes"] - b_info["total_code_bytes"],
            "total_mangled_name_bytes": (
                a_info["total_mangled_name_bytes"] - b_info["total_mangled_name_bytes"]
            ),
        },
        "sections": sec_diffs,
        "grown_families": grown_fams,
        "shrunk_families": shrunk_fams,
        "grown_symbols": grown_syms,
        "shrunk_symbols": shrunk_syms,
    }


def format_elf_diff_report(
    report: dict[str, Any],
    *,
    markdown: bool = False,
    colors: Colors | None = None,
) -> str:
    c = colors or Colors(False)
    b = report["before"]
    a = report["after"]
    d = report["delta"]
    b_lbl = Path(b["path"]).name
    a_lbl = Path(a["path"]).name
    lines: list[str] = []

    def _signed_b(v: int) -> str:
        sign = "+" if v > 0 else ("-" if v < 0 else "")
        av = abs(v)
        if av >= 1024:
            return f"{sign}{av / 1024.0:.1f} KB"
        return f"{sign}{av} B"

    if markdown:
        lines.append(f"## BSSan ELF Diff: `{b_lbl}` -> `{a_lbl}`")
        lines.append("")
        dp_s = f" ({d['obj_pct']:+.1f}%)" if d.get("obj_pct") is not None else ""
        lines.append(
            f"- **.o size**: {fmt_kb(b['obj_bytes'])} -> {fmt_kb(a['obj_bytes'])} "
            f"({_signed_b(d['obj_bytes'])}{dp_s}) | "
            f"**Defined syms**: {fmt_int(b['defined_symbols'])} -> {fmt_int(a['defined_symbols'])} ({d['defined_symbols']:+d}) | "
            f"**Mangled**: {fmt_kb(b['total_mangled_name_bytes'])} -> {fmt_kb(a['total_mangled_name_bytes'])}"
        )
        lines.append("")
        if report["sections"]:
            lines.append("| Section | Before | After | Delta |")
            lines.append("| --- | ---: | ---: | ---: |")
            for s in report["sections"]:
                lines.append(
                    f"| `{s['section']}` | {fmt_kb(s['before_bytes'])} | {fmt_kb(s['after_bytes'])} | {_signed_b(s['delta_bytes'])} |"
                )
            lines.append("")
        for title_s, rows in (
            ("Top Grown Symbol Families (Code Bytes)", report["grown_families"]),
            ("Top Shrunk Symbol Families (Code Bytes)", report["shrunk_families"]),
        ):
            if not rows:
                continue
            lines.append(f"### {title_s}")
            lines.append("| Delta | Count | Before -> After | Family |")
            lines.append("| ---: | ---: | ---: | --- |")
            for r in rows:
                lines.append(
                    f"| {_signed_b(r['delta_code_bytes'])} | {r['before_count']}->{r['after_count']} | "
                    f"{fmt_kb(r['before_code_bytes'])} -> {fmt_kb(r['after_code_bytes'])} | `{r['short_family']}` |"
                )
            lines.append("")
        for title_s, rows in (
            ("Top New / Grown Symbols", report["grown_symbols"]),
            ("Top Removed / Shrunk Symbols", report["shrunk_symbols"]),
        ):
            if not rows:
                continue
            lines.append(f"### {title_s}")
            lines.append("| Delta | Status | Before -> After | Symbol |")
            lines.append("| ---: | --- | ---: | --- |")
            for r in rows:
                lines.append(
                    f"| {_signed_b(r['delta_bytes'])} | {r['status']} | "
                    f"{fmt_kb(r['before_bytes'])} -> {fmt_kb(r['after_bytes'])} | `{r['short_name']}` |"
                )
            lines.append("")
        return "\n".join(lines) + "\n"

    dp_s = f" ({d['obj_pct']:+.1f}%)" if d.get("obj_pct") is not None else ""
    lines.append(c.bold(f"=== BSSan ELF Diff: {b_lbl} -> {a_lbl} ==="))
    lines.append(
        f"  .o size   : {fmt_kb(b['obj_bytes'])} -> {c.bold(fmt_kb(a['obj_bytes']))}  "
        f"{_signed_b(d['obj_bytes'])}{dp_s}"
    )
    lines.append(
        f"  Symbols   : {fmt_int(b['defined_symbols'])} -> {fmt_int(a['defined_symbols'])} "
        f"({d['defined_symbols']:+d}) | Code={fmt_kb(b['total_code_bytes'])} -> {fmt_kb(a['total_code_bytes'])} "
        f"({_signed_b(d['total_code_bytes'])}) | Mangled={fmt_kb(b['total_mangled_name_bytes'])} -> "
        f"{fmt_kb(a['total_mangled_name_bytes'])} ({_signed_b(d['total_mangled_name_bytes'])})"
    )
    if report["sections"]:
        lines.append(c.bold(c.cyan("\nELF Sections:")))
        for s in report["sections"]:
            dp = f" ({s['delta_pct']:+.1f}%)" if s.get("delta_pct") is not None else ""
            lines.append(
                f"  {s['section']:<12} {fmt_kb(s['before_bytes']):>10} -> {fmt_kb(s['after_bytes']):>10}  "
                f"{_signed_b(s['delta_bytes']):>10}{dp}"
            )
    for heading, rows, col_fn in (
        ("\nTop Grown Symbol Families (Code Bytes):", report["grown_families"], c.red),
        ("\nTop Shrunk Symbol Families (Code Bytes):", report["shrunk_families"], c.green),
    ):
        if not rows:
            continue
        lines.append(c.bold(heading))
        for r in rows:
            db_s = _signed_b(r["delta_code_bytes"])
            lines.append(
                f"  {col_fn(f'{db_s:>10}')}  "
                f"{r['before_count']:>4}->{r['after_count']:<4}x  "
                f"({fmt_kb(r['before_code_bytes'])} -> {fmt_kb(r['after_code_bytes'])})  "
                f"{r['short_family']}"
            )
    for heading, rows, col_fn in (
        ("\nTop New / Grown Symbols:", report["grown_symbols"], c.red),
        ("\nTop Removed / Shrunk Symbols:", report["shrunk_symbols"], c.green),
    ):
        if not rows:
            continue
        lines.append(c.bold(heading))
        for r in rows:
            db_s = _signed_b(r["delta_bytes"])
            lines.append(
                f"  {col_fn(f'{db_s:>10}')}  [{r['status']:<7}]  "
                f"{r['short_name']}"
            )
    lines.append("")
    return "\n".join(lines)


def run_elf_diff_cli(argv: list[str], *, prog: str = "bssan elf-diff") -> int:
    ap = argparse.ArgumentParser(
        prog=prog,
        description=(
            "Compare two ELF .o object files (Clang or GCC) for section, symbol-size, "
            "and duplicated template-family code bloat."
        ),
    )
    ap.add_argument("before_obj", type=Path, help="Baseline .o object file")
    ap.add_argument("after_obj", type=Path, help="Candidate .o object file")
    ap.add_argument("--top", type=int, default=15, help="Rows in top-N diff tables (default: 15)")
    ap.add_argument(
        "--clang",
        "--cxx",
        "--compiler",
        dest="clang",
        default="clang++",
        help="Compiler prefix used to locate companion llvm-nm/nm/readelf (default: clang++)",
    )
    ap.add_argument("--json", dest="json_out", help="Write full JSON diff to PATH (or '-' for stdout)")
    ap.add_argument("--markdown", action="store_true", help="Emit Markdown tables")
    ap.add_argument("--no-color", action="store_true", help="Disable ANSI colors")
    args = ap.parse_args(argv)

    try:
        report = compute_elf_diff(
            args.before_obj, args.after_obj, clang=args.clang, top_n=args.top
        )
    except (OSError, RuntimeError) as ex:
        print(f"error: {ex}", file=sys.stderr)
        return 2

    if args.json_out:
        raw = json.dumps(report, indent=2) + "\n"
        if args.json_out == "-":
            sys.stdout.write(raw)
        else:
            out_p = Path(args.json_out)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text(raw, encoding="utf-8")

    if args.json_out != "-":
        c = Colors(enabled=(not args.no_color and not args.markdown and sys.stdout.isatty()))
        sys.stdout.write(format_elf_diff_report(report, markdown=args.markdown, colors=c))
    return 0


def run_pass3_tu(
    tu_label: str,
    tu_path: Path | None,
    synthetic_header: Path | None,
    args: argparse.Namespace,
    common_flags: list[str],
    display_roots: list[Path],
    *,
    cdb: dict[str, Any] | None = None,
) -> dict[str, Any]:
    preset = getattr(args, "preset", "default") or "default"
    preset_flags = resolve_preset_flags(preset, getattr(args, "opt", "-O2"))
    timeout_s = getattr(args, "timeout", DEFAULT_TIMEOUT_S)

    tu_flags = list(common_flags)
    if tu_path is not None and cdb is not None:
        ent = lookup_tu_compile_flags(cdb, tu_path)
        if ent:
            explicit_std = getattr(args, "std", None)
            eff_std = explicit_std if explicit_std is not None else (ent.get("std") or "c++20")
            merged_inc: list[Path] = []
            for p in [
                *(Path(x).resolve() for x in (getattr(args, "includes", None) or [])),
                *(ent.get("include_dirs") or []),
            ]:
                if p not in merged_inc:
                    merged_inc.append(p)
            merged_def: list[str] = []
            for df in [
                *(ent.get("defines") or []),
                *(getattr(args, "defines", None) or []),
            ]:
                if df not in merged_def:
                    merged_def.append(df)
            tu_flags = build_common_flags(
                eff_std,
                merged_inc,
                merged_def,
                [*list(ent.get("extra_flags") or []), *list(getattr(args, "extra_flags", None) or [])],
            )

    with tempfile.TemporaryDirectory(prefix="bssan-p3-") as tmpdir:
        tmp = Path(tmpdir)
        obj_path = tmp / "out.o"
        trace_path = tmp / "trace.json"
        if synthetic_header is not None:
            src_path = tmp / "synth.cpp"
            src_path.write_text(f'#include "{synthetic_header}"\n', encoding="utf-8")
        else:
            assert tu_path is not None
            src_path = tu_path

        cmd = [
            args.clang,
            *preset_flags,
            *([f"-I{tu_path.parent.resolve()}"] if tu_path is not None else []),
            *tu_flags,
            "-Xclang",
            "-print-stats",
            f"-ftime-trace={trace_path}",
            f"-ftime-trace-granularity={args.trace_granularity}",
            "-c",
            str(src_path),
            "-o",
            str(obj_path),
        ]

        proc, timing = run_timed_subprocess(cmd, timeout_s=timeout_s)
        if proc.timed_out or proc.returncode != 0:
            err_lines = [
                ln
                for ln in proc.stderr.splitlines()
                if "TimeoutError:" in ln or "error:" in ln or "fatal error:" in ln
            ]
            return {
                "tu": tu_label,
                "ok": False,
                "timed_out": proc.timed_out,
                "error": "\n".join((err_lines or proc.stderr.splitlines())[:8]),
                "timing": timing,
                "ast_stats": {},
                "trace": {},
                "object": {},
                "smells": [],
            }

        ast_stats = parse_clang_print_stats(proc.stderr)
        trace = parse_time_trace(
            trace_path, args.top, display_roots, clang=args.clang
        )
        obj = inspect_object_symbols(
            obj_path, args.clang, top_n=min(args.top, 8), timeout_s=timeout_s
        )
        smells = analyze_pass3_smells(trace=trace, obj=obj, ast_stats=ast_stats)
        return {
            "tu": tu_label,
            "ok": True,
            "timed_out": False,
            "error": "",
            "preset": preset,
            "timing": timing,
            "ast_stats": ast_stats,
            "trace": trace,
            "object": obj,
            "smells": smells,
        }


def run_pass3(
    tus: list[Path],
    synth_headers: list[Path],
    args: argparse.Namespace,
    common_flags: list[str],
    display_roots: list[Path],
    *,
    cdb: dict[str, Any] | None = None,
) -> dict[str, Any]:
    jobs: list[tuple[str, Path | None, Path | None]] = []
    for tu in tus:
        jobs.append((rel_display(tu, display_roots), tu.resolve(), None))
    for hdr in synth_headers:
        jobs.append(
            (f"[header-tu] {rel_display(hdr, display_roots)}", None, hdr.resolve())
        )

    results: list[dict[str, Any]] = []
    workers = min(args.jobs, max(1, len(jobs)))
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
        futs = [
            ex.submit(
                run_pass3_tu, lbl, tu, hdr, args, common_flags, display_roots, cdb=cdb
            )
            for lbl, tu, hdr in jobs
        ]
        for fut in concurrent.futures.as_completed(futs):
            results.append(fut.result())

    results.sort(key=lambda r: r["tu"])
    return {
        "tus_compiled": len(results),
        "compile_failures": sum(1 for r in results if not r["ok"]),
        "tus": results,
    }


# =============================================================================
# Baseline Diffing & Budget Gate
# =============================================================================


def compute_diff(current: dict[str, Any], baseline: dict[str, Any]) -> dict[str, Any]:
    diff: dict[str, Any] = {"includes": [], "hygiene": {}, "stats": []}

    cur_p1 = {h["header"]: h for h in current.get("pass1", {}).get("headers", [])}
    base_p1 = {h["header"]: h for h in baseline.get("pass1", {}).get("headers", [])}
    for name, ch in cur_p1.items():
        bh = base_p1.get(name)
        if not bh:
            continue
        delta_loc = ch["pp_loc"] - bh["pp_loc"]
        pct = (delta_loc / bh["pp_loc"] * 100.0) if bh["pp_loc"] else 0.0
        new_banned = sorted(set(ch["banned"]) - set(bh["banned"]))
        removed_banned = sorted(set(bh["banned"]) - set(ch["banned"]))
        if delta_loc != 0 or new_banned or removed_banned:
            diff["includes"].append(
                {
                    "header": name,
                    "base_pp_loc": bh["pp_loc"],
                    "cur_pp_loc": ch["pp_loc"],
                    "delta_pp_loc": delta_loc,
                    "pct": round(pct, 2),
                    "new_banned": new_banned,
                    "removed_banned": removed_banned,
                }
            )
    diff["includes"].sort(key=lambda x: -abs(x["delta_pp_loc"]))

    if "pass2" in current and "pass2" in baseline:
        cur_f = {
            (f.get("file") or f.get("header", ""), f["check"], f["message"])
            for f in current["pass2"].get("findings", [])
        }
        base_f = {
            (f.get("file") or f.get("header", ""), f["check"], f["message"])
            for f in baseline["pass2"].get("findings", [])
        }
        diff["hygiene"] = {
            "base_total": baseline["pass2"].get("total_findings", 0),
            "cur_total": current["pass2"].get("total_findings", 0),
            "new_findings": len(cur_f - base_f),
            "fixed_findings": len(base_f - cur_f),
        }

    cur_p3 = {t["tu"]: t for t in current.get("pass3", {}).get("tus", []) if t["ok"]}
    base_p3 = {t["tu"]: t for t in baseline.get("pass3", {}).get("tus", []) if t["ok"]}
    tracked = (
        ("ast_stats", "class_tpl_specs"),
        ("ast_stats", "template_spec_types"),
        ("ast_stats", "decls_total"),
        ("ast_stats", "stmts_total"),
        ("ast_stats", "ast_alloc_bytes"),
        ("ast_stats", "max_cfg_blocks"),
        ("object", "obj_bytes"),
        ("object", "total_mangled_name_bytes"),
        ("object", "max_mangled_name_len"),
        ("trace", "max_instantiation_depth"),
    )
    for tu_name, ct in cur_p3.items():
        bt = base_p3.get(tu_name)
        if not bt:
            continue
        metrics: dict[str, Any] = {}
        for grp, key in tracked:
            bv = bt.get(grp, {}).get(key)
            cv = ct.get(grp, {}).get(key)
            if isinstance(bv, (int, float)) and isinstance(cv, (int, float)):
                delta = cv - bv
                pct = (delta / bv * 100.0) if bv else 0.0
                metrics[key] = {
                    "base": bv,
                    "cur": cv,
                    "delta": delta,
                    "pct": round(pct, 2),
                }
        diff["stats"].append({"tu": tu_name, "metrics": metrics})

    return diff


def evaluate_budgets(
    report: dict[str, Any], diff: dict[str, Any] | None, args: argparse.Namespace
) -> list[str]:
    violations: list[str] = []

    p1 = report.get("pass1")
    if p1:
        if p1["preprocess_failures"] > 0:
            violations.append(
                f"Pass 1: {p1['preprocess_failures']} header(s) failed preprocessing"
            )
        if args.max_pp_loc is not None:
            over = [h for h in p1["headers"] if h["pp_loc"] > args.max_pp_loc]
            if over:
                violations.append(
                    f"Pass 1 budget: {len(over)} header(s) exceed --max-pp-loc={args.max_pp_loc:,} "
                    f"(worst: {over[0]['header']} = {over[0]['pp_loc']:,})"
                )
        if args.fail_on_banned and p1["headers_with_banned"] > 0:
            violations.append(
                f"Pass 1 banned headers: {p1['headers_with_banned']} header(s) pull in banned heavy stdlib/SIMD headers"
            )

    p2 = report.get("pass2")
    if p2 and args.fail_on_hygiene:
        if p2["self_containment_failures"] > 0:
            violations.append(
                f"Pass 2: {p2['self_containment_failures']} header(s) are not self-contained"
            )
        if p2["guard_failures"] > 0:
            violations.append(
                f"Pass 2: {p2['guard_failures']} header(s) failed double-include guard check"
            )
        if p2["guard_collisions"] > 0:
            violations.append(
                f"Pass 2: {p2['guard_collisions']} include-guard collision(s) across headers"
            )
        if p2["total_findings"] > 0:
            violations.append(f"Pass 2: {p2['total_findings']} hygiene finding(s)")

    p3 = report.get("pass3")
    if p3:
        if p3["compile_failures"] > 0:
            violations.append(f"Pass 3: {p3['compile_failures']} TU(s) failed to compile")
        for tu in p3["tus"]:
            if not tu["ok"]:
                continue
            ast = tu["ast_stats"]
            obj = tu["object"]
            if (
                args.max_tpl_specs is not None
                and ast.get("class_tpl_specs", 0) > args.max_tpl_specs
            ):
                violations.append(
                    f"Pass 3 budget: {tu['tu']} ClassTemplateSpecializations="
                    f"{ast['class_tpl_specs']:,} > {args.max_tpl_specs:,}"
                )
            if (
                args.max_ast_mb is not None
                and ast.get("ast_alloc_bytes", 0) > args.max_ast_mb * 1024 * 1024
            ):
                violations.append(
                    f"Pass 3 budget: {tu['tu']} AST alloc="
                    f"{fmt_mb(ast['ast_alloc_bytes'])} > {args.max_ast_mb:.1f} MB"
                )
            if (
                args.max_obj_kb is not None
                and obj.get("obj_bytes", 0) > args.max_obj_kb * 1024
            ):
                violations.append(
                    f"Pass 3 budget: {tu['tu']} .o size="
                    f"{fmt_kb(obj['obj_bytes'])} > {args.max_obj_kb:.1f} KB"
                )
            if (
                args.max_mangled_len is not None
                and obj.get("max_mangled_name_len", 0) > args.max_mangled_len
            ):
                violations.append(
                    f"Pass 3 budget: {tu['tu']} max mangled symbol len="
                    f"{obj['max_mangled_name_len']:,} > {args.max_mangled_len:,}"
                )

    if diff and args.max_regression_pct is not None:
        thresh = args.max_regression_pct
        for row in diff["includes"]:
            if row["pct"] > thresh:
                violations.append(
                    f"Regression (Pass 1): {row['header']} pp_loc +{row['pct']:.1f}% > {thresh:.1f}%"
                )
            if row["new_banned"]:
                violations.append(
                    f"Regression (Pass 1): {row['header']} newly pulls banned {row['new_banned']}"
                )
        for tu_row in diff["stats"]:
            for metric, md in tu_row["metrics"].items():
                if md["pct"] > thresh:
                    violations.append(
                        f"Regression (Pass 3): {tu_row['tu']} {metric} +{md['pct']:.1f}% > {thresh:.1f}%"
                    )

    return violations


# =============================================================================
# Dense, Untruncated Pretty Terminal Report
# =============================================================================


def print_report(
    report: dict[str, Any],
    diff: dict[str, Any] | None,
    violations: list[str],
    args: argparse.Namespace,
    c: Colors,
    title: str = "BSSan — C++ HeaderBS & Compile-Time Pitfall Report",
) -> None:
    print(c.bold(f"\n=== {title} ==="))

    p1 = report.get("pass1")
    if p1:
        print(
            c.bold(
                c.cyan(
                    "\n[Pass 1] Include-Weight, Blast Radius & Banned Headers (-H -E -P)"
                )
            )
        )
        print(
            f"  Headers scanned: {c.bold(str(p1['headers_scanned']))} | "
            f"Max PP LOC: {c.bold(fmt_int(p1['max_pp_loc']))} | "
            f"Median PP LOC: {fmt_int(p1['median_pp_loc'])} | "
            f"Banned hits: {c.red(str(p1['headers_with_banned'])) if p1['headers_with_banned'] else c.green('0')}"
        )
        if "cache_hits" in p1:
            bypass = " (bypassed)" if getattr(args, "no_cache", False) else ""
            print(
                c.dim(
                    f"  cache: {p1['cache_hits']}/{p1['headers_scanned']} hits{bypass}"
                )
            )

        shown_hdrs = p1["headers"][: args.top]
        hdr_w = max(24, max((len(h["header"]) for h in shown_hdrs), default=24))
        print(
            c.bold(
                f"\n  Top {len(shown_hdrs)} Heaviest Headers (by preprocessed LOC):"
            )
        )
        print(
            f"  {'Header':<{hdr_w}} {'Raw':>6} {'PP LOC':>9} {'Tokens':>10} {'Bloat':>7} {'Incs':>5} {'Dep':>4}  Banned"
        )
        print(
            f"  {'-'*hdr_w} {'-'*6} {'-'*9} {'-'*10} {'-'*7} {'-'*5} {'-'*4}  {'-'*24}"
        )
        for h in shown_hdrs:
            err_lines = [
                ln.strip()
                for ln in str(h.get("error") or "").splitlines()
                if ln.strip()
            ][:2]
            if h.get("timed_out"):
                banned_str = c.red("TIMEOUT")
                if err_lines:
                    banned_str += "  " + c.dim(err_lines[0])
            elif not h["ok"]:
                banned_str = c.red("PREPROCESS ERROR")
                if err_lines:
                    banned_str += "  " + c.dim(err_lines[0])
            elif h["banned"]:
                banned_str = c.red(", ".join(sorted(h["banned"].keys())))
            else:
                banned_str = c.green("clean")
            print(
                f"  {h['header']:<{hdr_w}} "
                f"{fmt_int(h['raw_loc']):>6} "
                f"{fmt_int(h['pp_loc']):>9} "
                f"{fmt_int(h['pp_tokens']):>10} "
                f"{h['bloat_ratio']:>6.1f}x "
                f"{h['unique_includes']:>5} "
                f"{h['max_depth']:>4}  "
                f"{banned_str}"
            )
            if not h["ok"] and len(err_lines) > 1:
                print(c.dim(f"      {err_lines[1]}"))

        if p1["culprits"]:
            print(
                c.bold(
                    "\n  Banned Heavy Stdlib / SIMD Culprits (fix these to cut transitive bloat):"
                )
            )
            has_simd = False
            for row in p1["culprits"][: args.top]:
                simd_tag = ""
                if row.get("is_simd") or row["banned"] in SIMD_INTRINSIC_HEADERS:
                    has_simd = True
                    simd_tag = c.magenta(" [SIMD umbrella: huge PP LOC under -mavx2/-march=native]")
                print(
                    f"    {c.red('<' + row['banned'] + '>'):<22} dragged in via "
                    f"{c.yellow(row['culprit'])}  "
                    f"({c.bold(str(row['infected_headers']))} scanned headers infected){simd_tag}"
                )
            if has_simd:
                print(
                    c.dim(
                        "  Note: SIMD intrinsic umbrella headers (<immintrin.h>, <x86intrin.h>, <arm_neon.h>, ...) "
                        "expand to tens of thousands of PP LOC under -mavx2/-march=native."
                    )
                )
            shown = 0
            print(c.dim("  Sample include chains:"))
            for h in p1["headers"]:
                for _, chain in h["banned"].items():
                    print(c.dim(f"    {' -> '.join(chain)}"))
                    shown += 1
                    if shown >= 5:
                        break
                if shown >= 5:
                    break

        cut_edges = p1.get("top_cut_edges") or []
        if cut_edges:
            print(
                c.bold(
                    "\n  Top-10 Highest-Leverage #include Edges to Sever (Zero-Extra-Compile Dominator Ranking):"
                )
            )
            edge_strs = [f"{e['from_header']} -> {e['to_header']}" for e in cut_edges[:10]]
            ew = max(28, max(len(s) for s in edge_strs))
            print(
                f"  {'#include Edge (A -> B)':<{ew}} {'FreedIncs':>9} {'EstFreedLOC':>11} {'FanIn':>6} {'Leverage':>12}  FreedBanned"
            )
            print(f"  {'-'*ew} {'-'*9} {'-'*11} {'-'*6} {'-'*12}  {'-'*18}")
            max_partial_sibs = 0
            for e, es in zip(cut_edges[:10], edge_strs):
                fb = (
                    c.green(", ".join(f"<{b}>" for b in e["freed_banned"]))
                    if e.get("freed_banned")
                    else c.dim("-")
                )
                p_sibs = int(e.get("partial_scan_siblings") or 0)
                if p_sibs > max_partial_sibs:
                    max_partial_sibs = p_sibs
                loc_s = (
                    f"~{e['est_freed_pp_loc']:,}"
                    if p_sibs > 0
                    else f"{e['est_freed_pp_loc']:,}"
                )
                print(
                    f"  {es:<{ew}} {e['freed_includes']:>9,} {loc_s:>11} "
                    f"{e['consumer_fan_in']:>6,} {e['leverage_score']:>12,}  {fb}"
                )
            if max_partial_sibs > 0:
                print(
                    c.dim(
                        f"  Note: ~ denotes upper-bound estimate from a partial --headers scan "
                        f"(up to {max_partial_sibs} unscanned sibling header(s) may re-include shared deps; "
                        f"verify with 'bssan what-if-drop' or run a full scan)."
                    )
                )

        if p1["top_fan_in"]:
            print(
                c.bold(
                    "\n  Highest Blast-Radius Internal Headers (included by most headers):"
                )
            )
            for row in p1["top_fan_in"][: min(10, args.top)]:
                print(f"    {row['included_by']:>4} headers include  {row['header']}")

    fm = report.get("pass1_flag_matrix")
    if fm:
        print(
            c.bold(
                c.magenta(
                    f"\n[Pass 1 Flag Matrix] Conditional Flag Deltas (vs '{fm['baseline_profile']}')"
                )
            )
        )
        for prof in fm.get("profiles", []):
            print(
                f"  Profile {c.bold(prof['profile']):<18}: "
                f"Max PP LOC={fmt_int(prof['max_pp_loc'])} | "
                f"Median={fmt_int(prof['median_pp_loc'])} | "
                f"Banned hits={prof['headers_with_banned']}"
            )
        for pname, drows in fm.get("deltas", {}).items():
            if not drows:
                print(
                    c.green(
                        f"  [{pname}] zero PP LOC or banned-header changes vs {fm['baseline_profile']}."
                    )
                )
                continue
            shown_fm = drows[: args.top]
            fm_w = max(24, max(len(r["header"]) for r in shown_fm))
            print(
                c.bold(
                    f"\n  [{pname}] Top {len(shown_fm)} header changes vs {fm['baseline_profile']}:"
                )
            )
            for row in shown_fm:
                sign = "+" if row["delta_pp_loc"] > 0 else ""
                col = c.red if row["delta_pp_loc"] > 0 else c.green
                dstr = f"{sign}{row['delta_pp_loc']:,} / {sign}{row['pct']:.1f}%"
                extra = ""
                if row["new_banned"]:
                    bnames = sorted(row["new_banned"].keys())
                    extra += c.red(f"  +banned:{bnames}")
                if row["removed_banned"]:
                    extra += c.green(f"  -banned:{row['removed_banned']}")
                print(
                    f"    {row['header']:<{fm_w}} "
                    f"{fmt_int(row['base_pp_loc']):>8} -> {fmt_int(row['profile_pp_loc']):>8} "
                    f"({col(dstr)}){extra}"
                )
                for bname, chain in row["new_banned"].items():
                    print(c.dim(f"      +<{bname}> chain: {' -> '.join(chain)}"))

    p2 = report.get("pass2")
    if p2:
        print(
            c.bold(
                c.cyan(
                    "\n[Pass 2] Header Hygiene, Guards, clang-tidy & HeaderBS Pitfalls"
                )
            )
        )
        sc_str = (
            c.red(str(p2["self_containment_failures"]))
            if p2["self_containment_failures"]
            else c.green("0")
        )
        gd_str = (
            c.red(str(p2["guard_failures"])) if p2["guard_failures"] else c.green("0")
        )
        col_str = (
            c.red(str(p2["guard_collisions"]))
            if p2["guard_collisions"]
            else c.green("0")
        )
        fn_str = (
            c.yellow(str(p2["total_findings"]))
            if p2["total_findings"]
            else c.green("0")
        )
        tidy_note = (
            f"clang-tidy: {p2['clang_tidy_headers']}/{p2['headers_scanned']}"
            if p2["clang_tidy_used"]
            else "clang-tidy: off"
        )
        print(
            f"  Headers: {c.bold(str(p2['headers_scanned']))} ({tidy_note}) | "
            f"Non-self-contained: {sc_str} | "
            f"Broken guards: {gd_str} | "
            f"Guard collisions: {col_str} | "
            f"Findings: {fn_str}"
        )
        if "cache_hits" in p2:
            bypass = " (bypassed)" if getattr(args, "no_cache", False) else ""
            print(
                c.dim(
                    f"  cache: {p2['cache_hits']}/{p2['headers_scanned']} hits{bypass}"
                )
            )

        for h in p2["headers"]:
            if not h["self_contained"]:
                print(c.red(f"  [FAIL self-contained] {h['header']}"))
                for ln in h["compile_error"].splitlines()[:2]:
                    print(c.dim(f"      {ln}"))
            elif not h["guard_ok"]:
                print(c.red(f"  [FAIL include-guard]  {h['header']}"))
                for ln in h["compile_error"].splitlines()[:2]:
                    print(c.dim(f"      {ln}"))

        if p2["findings_by_check"]:
            print(c.bold("\n  Findings by check:"))
            for chk, cnt in p2["findings_by_check"].items():
                is_hot = any(
                    k in chk
                    for k in (
                        "duplicate-include-guard",
                        "wrong-include-guard",
                        "mismatched-include-guard",
                        "bare-has-include",
                        "simd-intrinsics",
                        "definitions",
                        "cycle",
                        "anonymous",
                        "msvc-",
                        "signed-char",
                        "always-inline",
                    )
                )
                color = c.red if is_hot else c.yellow
                print(f"    {color(f'{cnt:>5}')}  {chk}")

        if p2["findings"]:
            def prio(f: dict[str, Any]) -> tuple[int, str, int]:
                chk = f["check"]
                if chk.startswith("bssan:"):
                    return (0, f["file"], f["line"])
                if chk in (
                    "misc-header-include-cycle",
                    "misc-definitions-in-headers",
                    "misc-anonymous-namespace-in-header",
                    "google-global-names-in-headers",
                ) or chk.startswith(("clang:", "gcc:")):
                    return (1, f["file"], f["line"])
                if chk == "include-cleaner:unused":
                    return (2, f["file"], f["line"])
                return (3, f["file"], f["line"])

            ordered = sorted(p2["findings"], key=prio)
            show_n = min(args.top * 2, len(ordered))
            print(
                c.bold(
                    f"\n  Top {show_n} Hygiene & Pitfall Findings (prioritizing HeaderBS/ODR/cycles/bloat):"
                )
            )
            for f in ordered[:show_n]:
                print(
                    f"    {f['file']}:{f['line']}  "
                    f"{c.yellow('[' + f['check'] + ']')} {f['message']}"
                )

    p3 = report.get("pass3")
    if p3:
        print(
            c.bold(
                c.cyan(
                    "\n[Pass 3] Dense AST / Template / ELF / Peak-RSS & Parse/Inst/BE Profile"
                )
            )
        )
        tu_w = max(20, max((len(t["tu"]) for t in p3["tus"]), default=20))
        print(
            f"  {'TU':<{tu_w}} {'Wall':>6} {'RSS':>8} {'AST':>8} {'ClsTpl':>7} {'MaxCFG':>6} "
            f"{'.o':>9} {'Parse':>7} {'Inst':>7} {'BE':>7}  Smells"
        )
        print(
            f"  {'-'*tu_w} {'-'*6} {'-'*8} {'-'*8} {'-'*7} {'-'*6} {'-'*9} {'-'*7} {'-'*7} {'-'*7}  {'-'*20}"
        )
        for tu in p3["tus"]:
            if not tu["ok"]:
                st = "TIMEOUT" if tu.get("timed_out") else "FAIL"
                err1 = shorten((tu.get("error") or "").splitlines()[0] if tu.get("error") else "", 50)
                print(f"  {tu['tu']:<{tu_w}} {c.red(st):<6}  {c.dim(err1)}")
                continue
            ast = tu["ast_stats"]
            tr = tu["trace"]
            obj = tu["object"]
            timing = tu.get("timing") or {}
            smells = tu.get("smells") or []
            parse_ms, inst_ms, be_ms = extract_parse_inst_be_ms(tr)
            w_s = f"{timing['wall_s']:.2f}s" if timing.get("wall_s") is not None else "-"
            r_s = f"{timing['rss_mb']:.0f}MB" if timing.get("rss_mb") is not None else "-"
            p_s = f"{parse_ms:.0f}ms" if parse_ms is not None else "-"
            i_s = f"{inst_ms:.0f}ms" if inst_ms is not None else "-"
            b_s = f"{be_ms:.0f}ms" if be_ms is not None else "-"
            sm_s = (
                c.red(", ".join(s["id"] for s in smells))
                if smells
                else c.green("clean")
            )
            print(
                f"  {tu['tu']:<{tu_w}} {w_s:>6} {r_s:>8} {fmt_mb(ast.get('ast_alloc_bytes')):>8} "
                f"{fmt_int(ast.get('class_tpl_specs')):>7} {fmt_int(ast.get('max_cfg_blocks')):>6} "
                f"{fmt_kb(obj.get('obj_bytes')):>9} {p_s:>7} {i_s:>7} {b_s:>7}  {sm_s}"
            )

        # Compact hot-sink detail lines per compiled TU
        for tu in p3["tus"]:
            if not tu["ok"]:
                continue
            tr = tu["trace"]
            obj = tu["object"]
            smells = tu.get("smells") or []
            self_fams = tr.get("top_families_by_self_time") or []
            opt_fams = tr.get("top_opt_function_families") or []
            run_passes = tr.get("top_run_passes") or []
            quad_fams = obj.get("top_quadratic_symbol_families") or []
            if not (self_fams or opt_fams or run_passes or quad_fams or smells):
                continue
            print(c.dim(f"\n  [{tu['tu']}] hot sinks:"))
            if self_fams:
                top_s = "; ".join(
                    f"{r['self_ms']:.0f}ms ({r['count']}x) {shorten(r['family'], 48)}"
                    for r in self_fams[:3]
                )
                print(f"    FE SELF : {top_s}")
            if opt_fams:
                top_o = "; ".join(
                    f"{r['total_ms']:.0f}ms ({r['count']}x) {shorten(r['family'], 48)}"
                    for r in opt_fams[:3]
                )
                print(f"    BE OptFn: {top_o}")
            if run_passes:
                top_p = "; ".join(
                    f"{r['total_ms']:.0f}ms ({r['count']}x) {r['name']}"
                    for r in run_passes[:3]
                )
                print(f"    RunPass : {top_p}")
            if quad_fams:
                top_q = "; ".join(
                    f"{fmt_kb(r['total_mangled_bytes'])} ({r['count']}x avg {r['avg_mangled_len']}B) {shorten(r['family'], 44)}"
                    for r in quad_fams[:2]
                )
                print(f"    SymBloat: {top_q}")
            for sm in smells:
                print(f"    {c.red('[' + sm['id'] + ']')} {sm['summary']}")

    if diff:
        print(c.bold(c.magenta("\n[Baseline Diff] Deterministic Deltas vs Baseline")))
        if diff["includes"]:
            shown_d = diff["includes"][: args.top]
            dw = max(24, max(len(r["header"]) for r in shown_d))
            print(c.bold("  Pass 1 (PP LOC & banned header changes):"))
            for row in shown_d:
                sign = "+" if row["delta_pp_loc"] > 0 else ""
                col = c.red if row["delta_pp_loc"] > 0 else c.green
                extra = ""
                if row["new_banned"]:
                    extra += c.red(f"  +banned:{row['new_banned']}")
                if row["removed_banned"]:
                    extra += c.green(f"  -banned:{row['removed_banned']}")
                delta_str = f"{sign}{row['delta_pp_loc']:,} / {sign}{row['pct']:.1f}%"
                print(
                    f"    {row['header']:<{dw}} "
                    f"{fmt_int(row['base_pp_loc']):>8} -> {fmt_int(row['cur_pp_loc']):>8} "
                    f"({col(delta_str)}){extra}"
                )
        else:
            print(c.green("  Pass 1: zero PP LOC or banned-header changes."))

        hy = diff.get("hygiene")
        if hy:
            print(
                f"  Pass 2: findings {hy['base_total']} -> {hy['cur_total']} "
                f"(+{hy['new_findings']} new, -{hy['fixed_findings']} fixed)"
            )

        if diff["stats"]:
            print(c.bold("  Pass 3 (Deterministic AST / Template / .o deltas):"))
            for tu_row in diff["stats"]:
                print(f"    TU: {tu_row['tu']}")
                for k, md in tu_row["metrics"].items():
                    sign = "+" if md["delta"] > 0 else ""
                    col = (
                        c.red
                        if md["delta"] > 0
                        else (c.green if md["delta"] < 0 else c.dim)
                    )
                    delta_str = f"{sign}{int(md['delta']):,} / {sign}{md['pct']:.1f}%"
                    print(
                        f"      {k:<26} {fmt_int(md['base']):>11} -> {fmt_int(md['cur']):>11} "
                        f"({col(delta_str)})"
                    )

    print()
    if violations:
        print(
            c.bold(
                c.red(f"VERDICT: FAILED ({len(violations)} budget/gate violation(s))")
            )
        )
        for v in violations:
            print(c.red(f"  \u2717 {v}"))
    else:
        print(c.bold(c.green("VERDICT: PASS (no configured budget violations)")))
    print()


# =============================================================================
# High-Level Orchestrator & Shared CLI Flags
# =============================================================================


def make_default_namespace(**overrides: Any) -> argparse.Namespace:
    defaults: dict[str, Any] = {
        "header_root": None,
        "headers": [],
        "exclude": [],
        "tu": [],
        "tu_from_headers": 0,
        "cdb": None,
        "includes": [],
        "defines": [],
        "std": None,
        "quick": False,
        "thorough": False,
        "no_cache": False,
        "cache_dir": None,
        "opt": "-O2",
        "preset": "default",
        "clang": "clang++",
        "clang_tidy": "clang-tidy",
        "no_tidy": False,
        "tidy_limit": 20,
        "extra_flags": [],
        "flag_matrix": None,
        "passes": "includes,hygiene,stats",
        "jobs": min(8, os.cpu_count() or 4),
        "top": 12,
        "trace_granularity": 10,
        "timeout": DEFAULT_TIMEOUT_S,
        "ban": [],
        "strict_banned": False,
        "allow": [],
        "tidy_checks": DEFAULT_TIDY_CHECKS,
        "no_missing_includes": True,
        "strict_warnings": False,
        "json": None,
        "save_baseline": None,
        "compare": None,
        "max_pp_loc": None,
        "max_tpl_specs": None,
        "max_ast_mb": None,
        "max_obj_kb": None,
        "max_mangled_len": None,
        "max_regression_pct": None,
        "fail_on_banned": False,
        "fail_on_hygiene": False,
        "no_color": False,
    }
    defaults.update(overrides)
    return argparse.Namespace(**defaults)


def run_scan(args: argparse.Namespace) -> dict[str, Any]:
    if getattr(args, "quick", False):
        args.no_tidy = True
    elif getattr(args, "thorough", False):
        args.tidy_limit = 0

    passes = {p.strip().lower() for p in args.passes.split(",") if p.strip()}
    eff_root = resolve_header_root(args.header_root) if args.header_root else None
    if eff_root is not None:
        args.header_root = eff_root

    cdb: dict[str, Any] | None = None
    cdb_dir: Path | None = None
    std = args.std
    defines = list(args.defines)
    extra_flags = list(args.extra_flags)
    include_dirs = [Path(p).resolve() for p in args.includes]

    if getattr(args, "cdb", None):
        cdb = load_compile_commands(Path(args.cdb))
        cdb_dir = cdb["cdb_dir"]
        agg = aggregate_cdb_header_flags(cdb)
        if std is None and agg.get("std"):
            std = str(agg["std"])
        for inc in agg.get("include_dirs") or []:
            if inc not in include_dirs:
                include_dirs.append(inc)
        for df in agg.get("defines") or []:
            if df not in defines:
                defines.append(df)
        extra_flags = [*list(agg.get("extra_flags") or []), *extra_flags]

    if std is None:
        std = "c++20"

    if eff_root and eff_root not in include_dirs:
        include_dirs.insert(0, eff_root)

    display_roots: list[Path] = []
    if eff_root:
        display_roots.append(eff_root)
    display_roots.extend(include_dirs)
    display_roots.append(Path.cwd().resolve())

    headers = collect_headers(eff_root, args.headers, args.exclude)
    if args.headers and not headers:
        raise ValueError(
            f"--headers matched 0 files: {args.headers!r}"
            + (f" (under {eff_root})" if eff_root else "")
        )
    tus = [Path(t).resolve() for t in args.tu]

    common_flags = build_common_flags(std, include_dirs, defines, extra_flags)
    report: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "tool": "bssan",
        "subcommand": "scan",
        "std": std,
        "passes": sorted(passes),
    }

    hr_anchor, rr_anchor = resolve_canon_roots(eff_root, include_dirs)
    scan_cache = DepHashCache(
        enabled=not getattr(args, "no_cache", False),
        cache_dir=getattr(args, "cache_dir", None),
        header_root=hr_anchor,
        repo_root=rr_anchor,
    )

    if "includes" in passes and headers:
        report["pass1"] = run_pass1(
            headers,
            args,
            common_flags,
            display_roots,
            include_dirs,
            cache=scan_cache,
        )
        if getattr(args, "flag_matrix", None):
            report["pass1_flag_matrix"] = run_pass1_flag_matrix(
                headers,
                args,
                common_flags,
                display_roots,
                include_dirs,
                base_pass1=report["pass1"],
                cache=scan_cache,
            )

    if "hygiene" in passes and headers:
        report["pass2"] = run_pass2(
            headers,
            args,
            common_flags,
            display_roots,
            pass1_report=report.get("pass1"),
            cdb_dir=cdb_dir,
            include_dirs=include_dirs,
            cache=scan_cache,
        )

    if "stats" in passes:
        synth_headers: list[Path] = []
        n_synth = args.tu_from_headers
        if not tus and n_synth == 0 and headers:
            if getattr(args, "quick", False):
                n_synth = min(1, len(headers))
            else:
                n_synth = min(2, len(headers))
        if n_synth > 0 and headers:
            if "pass1" in report:
                ranked = [
                    Path(h["abs_path"]) for h in report["pass1"]["headers"] if h["ok"]
                ]
                synth_headers = ranked[:n_synth]
            else:
                synth_headers = headers[:n_synth]
        if tus or synth_headers:
            report["pass3"] = run_pass3(
                tus, synth_headers, args, common_flags, display_roots, cdb=cdb
            )

    return report


def configure_for_repo_dir(
    repo_dir: Path,
    args: argparse.Namespace,
    *,
    quick: bool = False,
    thorough: bool = False,
) -> argparse.Namespace:
    """Generic C++ repo auto-configuration (auto-detects include/ & thirdparty/)."""
    cfg = argparse.Namespace(**vars(args))
    repo_dir = repo_dir.resolve()

    if not cfg.header_root:
        cfg.header_root = resolve_header_root(repo_dir)
    else:
        cfg.header_root = resolve_header_root(Path(cfg.header_root))

    for inc_dir in detect_include_dirs_for_repo(repo_dir):
        if str(inc_dir) not in cfg.includes:
            cfg.includes = [*cfg.includes, str(inc_dir)]
    if cfg.header_root and str(cfg.header_root) not in cfg.includes:
        cfg.includes = [str(cfg.header_root), *cfg.includes]

    if quick:
        cfg.no_tidy = True
    elif thorough:
        cfg.tidy_limit = 0

    return cfg


def add_bssan_flags(
    ap: argparse.ArgumentParser, include_target_pos: bool = True
) -> None:
    if include_target_pos:
        ap.add_argument(
            "target",
            nargs="?",
            help="C++ repo dir (or header dir). Defaults to current directory.",
        )
    ap.add_argument(
        "--quick",
        action="store_true",
        help="Fast scan: skip clang-tidy and run minimal Pass 3 checks",
    )
    ap.add_argument(
        "--thorough",
        action="store_true",
        help="Exhaustive scan: run clang-tidy on ALL headers",
    )
    ap.add_argument(
        "--header-root",
        "--root",
        dest="header_root",
        type=Path,
        help="Explicit header root or repo root (auto-detects include/ subdir)",
    )
    ap.add_argument(
        "--headers",
        action="extend",
        nargs="+",
        default=[],
        help="Explicit header files, dirs, or globs to scan (space-separated, comma-separated, or repeatable)",
    )
    ap.add_argument(
        "--exclude",
        action="append",
        default=[],
        help="Relative glob pattern(s) to exclude (repeatable)",
    )
    ap.add_argument(
        "--tu",
        action="append",
        default=[],
        help="Stress/canary .cpp TU(s) for Pass 3 (repeatable)",
    )
    ap.add_argument(
        "--tu-from-headers",
        type=int,
        default=0,
        help="Synthesize Pass 3 TUs for top-N heaviest headers (auto=2 if no --tu)",
    )
    ap.add_argument(
        "-p",
        "--cdb",
        dest="cdb",
        type=Path,
        help="Build directory or compile_commands.json path for CMake/Ninja/Meson compile flags",
    )
    ap.add_argument(
        "-I", dest="includes", action="append", default=[], help="Include dir (-I)"
    )
    ap.add_argument(
        "-D",
        dest="defines",
        action="append",
        default=[],
        help="Preprocessor define (-D)",
    )
    ap.add_argument(
        "--std",
        default=None,
        help="C++ standard (default: CDB -std= when -p given, else c++20)",
    )
    ap.add_argument(
        "--opt", default="-O2", help="Optimization flag for Pass 3 (default: -O2)"
    )
    ap.add_argument(
        "--preset",
        default="default",
        choices=list(COMPILE_PRESETS.keys()),
        help="Pass 3 compile preset: default, o3, avx2, asan-ubsan, glt-asan-ubsan",
    )
    ap.add_argument(
        "--clang",
        "--cxx",
        "--compiler",
        dest="clang",
        default="clang++",
        help="C++ compiler executable (default: clang++; g++ also supported for Pass 1 / --flag-matrix)",
    )
    ap.add_argument("--clang-tidy", default="clang-tidy", help="clang-tidy executable")
    ap.add_argument(
        "--no-tidy", action="store_true", help="Skip clang-tidy in Pass 2"
    )
    ap.add_argument(
        "--tidy-limit",
        type=int,
        default=20,
        help="Run clang-tidy on top-N highest-impact headers (0 = all; default: 20)",
    )
    ap.add_argument(
        "--extra-flag",
        dest="extra_flags",
        action="append",
        default=[],
        help="Extra clang flag (repeatable, e.g. --extra-flag=-mavx2)",
    )
    ap.add_argument(
        "--flag-matrix",
        help="Pass 1 conditional flag matrix (e.g. default,-mavx2) to detect conditional PP LOC / SIMD blowups",
    )
    ap.add_argument(
        "--passes",
        default="includes,hygiene,stats",
        help="Comma-separated passes: includes,hygiene,stats (default: all)",
    )
    ap.add_argument(
        "-j",
        "--jobs",
        type=int,
        default=min(8, os.cpu_count() or 4),
        help="Parallel worker threads",
    )
    ap.add_argument(
        "--top", type=int, default=12, help="Rows in top-N tables (default: 12)"
    )
    ap.add_argument(
        "--trace-granularity",
        "--granularity",
        dest="trace_granularity",
        type=int,
        default=10,
        help="-ftime-trace-granularity in microseconds (default: 10)",
    )
    ap.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_TIMEOUT_S,
        help=f"Per-command process-group timeout in seconds (0 = unlimited; default: {int(DEFAULT_TIMEOUT_S)})",
    )
    ap.add_argument(
        "--ban", action="append", default=[], help="Add banned header name (repeatable)"
    )
    ap.add_argument(
        "--strict-banned",
        action="store_true",
        help="Also ban <functional>,<algorithm>,<chrono>,<tuple>,<stdexcept>,<map>,<set>,...",
    )
    ap.add_argument(
        "--allow",
        action="append",
        default=[],
        help="Allow a default-banned header (repeatable)",
    )
    ap.add_argument(
        "--tidy-checks", default=DEFAULT_TIDY_CHECKS, help="clang-tidy --checks string"
    )
    ap.add_argument(
        "--show-missing-includes",
        action="store_true",
        help="Also show misc-include-cleaner missing-direct-include warnings (off by default)",
    )
    ap.add_argument(
        "--strict-warnings",
        action="store_true",
        help="Add -Wsign-conversion -Wshadow to Pass 2 standalone header compiles",
    )
    ap.add_argument(
        "--json", type=Path, help="Write full JSON report to PATH (or '-' for stdout)"
    )
    ap.add_argument(
        "--save-baseline", type=Path, help="Save baseline JSON to PATH"
    )
    ap.add_argument("--compare", type=Path, help="Compare against saved baseline JSON")
    ap.add_argument(
        "--max-pp-loc", type=int, help="Budget: fail if any header exceeds N PP LOC"
    )
    ap.add_argument(
        "--max-tpl-specs",
        type=int,
        help="Budget: fail if any TU exceeds N ClassTemplateSpecializations",
    )
    ap.add_argument(
        "--max-ast-mb", type=float, help="Budget: fail if any TU exceeds F MB AST memory"
    )
    ap.add_argument(
        "--max-obj-kb", type=float, help="Budget: fail if any TU exceeds F KB .o size"
    )
    ap.add_argument(
        "--max-mangled-len",
        type=int,
        help="Budget: fail if any TU has a single mangled symbol > N bytes",
    )
    ap.add_argument(
        "--max-regression-pct",
        type=float,
        help="With --compare / --vs: fail if any deterministic metric regresses > F%%",
    )
    ap.add_argument(
        "--fail-on-banned",
        action="store_true",
        help="Exit non-zero if banned headers are found",
    )
    ap.add_argument(
        "--fail-on-hygiene",
        action="store_true",
        help="Exit non-zero if hygiene findings occur",
    )
    ap.add_argument(
        "--no-cache",
        action="store_true",
        help="Bypass Pass 1 & Pass 2 content-addressed dep-hash cache",
    )
    ap.add_argument(
        "--cache-dir",
        type=Path,
        default=None,
        help="Override Pass 1 & Pass 2 cache directory (default: $BSSAN_CACHE_DIR or ~/.cache/bssan)",
    )
    ap.add_argument("--no-color", action="store_true", help="Disable ANSI colors")
