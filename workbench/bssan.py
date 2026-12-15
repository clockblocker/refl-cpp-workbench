#!/usr/bin/env python3
"""
BSSan — C++ HeaderBS & Compile-Time Pitfall Sanitizer

Combines all 3 compile-time hygiene & regression detection approaches in one
zero-dependency module built on Clang & clang-tidy, plus real-world header &
template pitfall checks harvested from reflect-cpp's rewrite & optimization PRs:

  Pass 1 (includes) : Include-weight, blast radius & banned heavy stdlib header
                      detection with exact transitive culprit attribution
                      (`clang++ -H -E -P`).
  Pass 2 (hygiene)  : Self-containment + double-include guard verification,
                      cross-file include-guard collision & swapped-guard checks,
                      consumer -Werror warnings (-Wall -Wextra -Wextra-semi
                      -Wheader-hygiene -Wheader-guard), `clang-tidy` header
                      checks (`misc-include-cleaner`, `misc-header-include-cycle`,
                      `misc-definitions-in-headers`,
                      `misc-anonymous-namespace-in-header`,
                      `google-global-names-in-headers`), plus static HeaderBS
                      pitfall checks (bare `__has_include`, MSVC CRT `getenv`,
                      `std::invoke_result`, signed-char `<cctype>`, large
                      `always_inline`, `std::stringstream` in headers).
  Pass 3 (stats)    : Deterministic AST / template-instantiation / CFG / header
                      counters (`clang++ -Xclang -print-stats`), `-ftime-trace`
                      hottest templates & exact instantiation nesting depth,
                      plus deterministic `.o` size, ELF sections, and quadratic
                      mangled-symbol-name bloat analysis (`llvm-nm`/`llvm-readelf`).
"""

from __future__ import annotations

import argparse
import concurrent.futures
import fnmatch
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

# Heavy stdlib headers that blow up compile times when dragged into public headers
# (cf. reflect-cpp #135, #265, #266, #302, #303).
DEFAULT_BANNED_HEADERS = (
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
)

# Extra headers banned under --strict-banned (for ultra-thin schema/trait headers)
STRICT_EXTRA_BANNED = (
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

# Optional external-dependency reflect-cpp format subdirs/shims excluded by default
REFLECT_CPP_EXTERNAL_FORMATS = (
    "avro",
    "boost_serialization",
    "bson",
    "capnproto",
    "cbor",
    "cereal",
    "csv",
    "flexbuf",
    "msgpack",
    "parquet",
    "toml",
    "ubjson",
    "xml",
    "yaml",
    "yas",
)

# C++23 / C++26 headers where bare __has_include(<hdr>) breaks MSVC /std:c++20 /WX (STL4038, #213)
POST_CPP20_STD_HEADERS = {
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


class Colors:
    def __init__(self, enabled: bool) -> None:
        self.enabled = enabled

    def _w(self, code: str, text: str) -> str:
        return f"\033[{code}m{text}\033[0m" if self.enabled else text

    def bold(self, s: str) -> str:
        return self._w("1", s)

    def dim(self, s: str) -> str:
        return self._w("2", s)

    def red(self, s: str) -> str:
        return self._w("31", s)

    def green(self, s: str) -> str:
        return self._w("32", s)

    def yellow(self, s: str) -> str:
        return self._w("33", s)

    def cyan(self, s: str) -> str:
        return self._w("36", s)

    def magenta(self, s: str) -> str:
        return self._w("35", s)


def fmt_int(n: int | float | None) -> str:
    if n is None:
        return "-"
    return f"{int(n):,}"


def fmt_mb(n_bytes: int | float | None) -> str:
    if n_bytes is None:
        return "-"
    return f"{n_bytes / (1024 * 1024):.1f} MB"


def fmt_kb(n_bytes: int | float | None) -> str:
    if n_bytes is None:
        return "-"
    return f"{n_bytes / 1024:.1f} KB"


def fmt_ms(ms: float | None) -> str:
    if ms is None:
        return "-"
    return f"{ms:.1f} ms"


def shorten(s: str, max_len: int = 88) -> str:
    if len(s) <= max_len:
        return s
    return s[: max_len - 3] + "..."


def rel_display(path: Path, roots: list[Path]) -> str:
    rp = path.resolve()
    for root in roots:
        try:
            return rp.relative_to(root.resolve()).as_posix()
        except ValueError:
            continue
    try:
        return rp.relative_to(Path.cwd().resolve()).as_posix()
    except ValueError:
        return rp.as_posix()


def is_system_path(norm_path: str, user_roots: list[str]) -> bool:
    for root in user_roots:
        if norm_path.startswith(root + "/") or norm_path == root:
            return False
    return (
        norm_path.startswith("/usr/")
        or norm_path.startswith("/opt/")
        or norm_path.startswith("/lib/")
        or "/include/c++/" in norm_path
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
        for p in sorted(header_root.rglob("*")):
            if p.is_file() and p.suffix.lower() in HEADER_EXTS:
                add_if_ok(p)

    for item in explicit_headers:
        p = Path(item)
        if not p.is_absolute() and header_root is not None and (header_root / item).exists():
            p = header_root / item
        if p.is_file():
            add_if_ok(p)
        elif p.is_dir():
            for sub in sorted(p.rglob("*")):
                if sub.is_file() and sub.suffix.lower() in HEADER_EXTS:
                    add_if_ok(sub)
        else:
            base = (
                header_root
                if (header_root and not Path(item).is_absolute())
                else Path.cwd()
            )
            for match in sorted(base.glob(item)):
                if match.is_file():
                    add_if_ok(match)

    return sorted(found)


def is_reflect_cpp_repo(repo_dir: Path) -> bool:
    return (repo_dir / "include" / "rfl.hpp").is_file()


def default_reflect_cpp_excludes(std: str, all_formats: bool = False) -> list[str]:
    excludes = ["rfl/thirdparty/*"]
    if std.lower() not in ("c++26", "c++2c", "gnu++26", "gnu++2c"):
        excludes.append("rfl/internal/cpp26/*")
    if not all_formats:
        excludes.append("rfl/parsing/tabular/*")
        for fmt in REFLECT_CPP_EXTERNAL_FORMATS:
            excludes.append(f"rfl/{fmt}/*")
            excludes.append(f"rfl/{fmt}.hpp")
    return excludes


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
# PASS 1: Include-Weight, Blast Radius & Banned Heavy Headers (`-H -E -P`)
# =============================================================================


def run_pass1_header(
    header: Path,
    clang: str,
    common_flags: list[str],
    display_roots: list[Path],
    user_root_strs: list[str],
    banned_set: set[str],
) -> dict[str, Any]:
    rel = rel_display(header, display_roots)
    try:
        raw_text = header.read_text(encoding="utf-8", errors="replace")
        raw_loc = raw_text.count("\n") + (
            1 if raw_text and not raw_text.endswith("\n") else 0
        )
    except OSError:
        raw_loc = 0

    cmd = [clang, "-x", "c++", *common_flags, "-H", "-E", "-P", "-"]
    stdin_src = f'#include "{header}"\n'
    proc = subprocess.run(cmd, input=stdin_src, text=True, capture_output=True)

    stack: list[str] = []
    unique_includes: set[str] = set()
    project_includes: set[str] = set()
    system_includes: set[str] = set()
    max_depth = 0
    banned_chains: dict[str, list[str]] = {}
    banned_culprits: dict[str, str] = {}

    header_norm = os.path.normpath(str(header))
    for line in proc.stderr.splitlines():
        m = H_LINE_RE.match(line)
        if not m:
            continue
        depth = len(m.group(1))
        inc_path = os.path.normpath(m.group(2).strip())
        if depth > max_depth:
            max_depth = depth
        while len(stack) >= depth:
            stack.pop()
        stack.append(inc_path)

        if inc_path != header_norm:
            unique_includes.add(inc_path)
            if is_system_path(inc_path, user_root_strs):
                system_includes.add(inc_path)
            else:
                project_includes.add(inc_path)

        banned = extract_banned_match(inc_path, banned_set)
        if banned and banned not in banned_chains:
            proj_chain = [
                rel_display(Path(p), display_roots)
                for p in stack[:-1]
                if not is_system_path(p, user_root_strs)
            ]
            culprit = proj_chain[-1] if proj_chain else rel
            banned_chains[banned] = proj_chain + [f"<{banned}>"]
            banned_culprits[banned] = culprit

    pp_text = proc.stdout
    pp_bytes = len(pp_text.encode("utf-8", errors="ignore"))
    pp_loc = sum(1 for ln in pp_text.splitlines() if ln.strip())
    pp_tokens = len(TOKEN_RE.findall(pp_text)) if pp_text else 0

    err_msg = ""
    if proc.returncode != 0:
        err_lines = [
            ln
            for ln in proc.stderr.splitlines()
            if not H_LINE_RE.match(ln) and ln.strip()
        ]
        err_msg = "\n".join(err_lines[:6])

    return {
        "header": rel,
        "abs_path": str(header),
        "ok": proc.returncode == 0,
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
    }


def run_pass1(
    headers: list[Path],
    args: argparse.Namespace,
    common_flags: list[str],
    display_roots: list[Path],
    include_dirs: list[Path],
) -> dict[str, Any]:
    banned_set = set(DEFAULT_BANNED_HEADERS)
    if args.strict_banned:
        banned_set.update(STRICT_EXTRA_BANNED)
    if args.ban:
        banned_set.update(args.ban)
    if args.allow:
        banned_set.difference_update(args.allow)

    user_root_strs = [os.path.normpath(str(p.resolve())) for p in include_dirs]
    if args.header_root:
        hr = os.path.normpath(str(args.header_root.resolve()))
        if hr not in user_root_strs:
            user_root_strs.append(hr)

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
            )
            for h in headers
        ]
        for fut in concurrent.futures.as_completed(futs):
            results.append(fut.result())

    results.sort(key=lambda r: (-r["pp_loc"], r["header"]))

    culprit_counts: Counter[tuple[str, str]] = Counter()
    fan_in: Counter[str] = Counter()
    for r in results:
        for banned_name, culprit in r["banned_culprits"].items():
            culprit_counts[(culprit, banned_name)] += 1
        for dep in r["project_include_list"]:
            fan_in[dep] += 1

    culprits = [
        {"culprit": c, "banned": b, "infected_headers": n}
        for (c, b), n in culprit_counts.most_common()
    ]
    top_fan_in = [
        {"header": h, "included_by": n} for h, n in fan_in.most_common(args.top)
    ]

    return {
        "banned_list": sorted(banned_set),
        "headers_scanned": len(results),
        "preprocess_failures": sum(1 for r in results if not r["ok"]),
        "headers_with_banned": sum(1 for r in results if r["banned"]),
        "max_pp_loc": max((r["pp_loc"] for r in results), default=0),
        "median_pp_loc": (
            sorted(r["pp_loc"] for r in results)[len(results) // 2] if results else 0
        ),
        "culprits": culprits,
        "top_fan_in": top_fan_in,
        "headers": results,
    }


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
    """
    Fast static scan for high-signal C++ HeaderBS pitfalls harvested from
    reflect-cpp PRs (#210, #213, #218, #242, #267, #291, #303, #323).
    """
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
) -> dict[str, Any]:
    rel = rel_display(header, display_roots)
    header_norm = os.path.normpath(str(header.resolve()))

    pattern_findings, leaked_macros, guard_info, is_umbrella = scan_headerbs_patterns(
        header, rel
    )

    warn_flags = [
        "-Wall",
        "-Wextra",
        "-Wextra-semi",
        "-Wheader-hygiene",
        "-Wheader-guard",
        "-Wno-pragma-once-outside-header",
    ]
    if strict_warnings:
        warn_flags.extend(["-Wsign-conversion", "-Wshadow"])

    syntax_cmd = [
        clang,
        "-x",
        "c++",
        *common_flags,
        "-fsyntax-only",
        *warn_flags,
        "-",
    ]
    dbl_src = f'#include "{header}"\n#include "{header}"\n'
    p_dbl = subprocess.run(syntax_cmd, input=dbl_src, text=True, capture_output=True)

    self_contained = True
    guard_ok = True
    compile_error = ""
    clang_warnings: list[dict[str, Any]] = []

    if p_dbl.returncode != 0:
        p_single = subprocess.run(
            syntax_cmd,
            input=f'#include "{header}"\n',
            text=True,
            capture_output=True,
        )
        if p_single.returncode != 0:
            self_contained = False
            compile_error = "\n".join(p_single.stderr.splitlines()[:6])
        else:
            guard_ok = False
            compile_error = "\n".join(p_dbl.stderr.splitlines()[:6])
    else:
        for line in p_dbl.stderr.splitlines():
            m = CLANG_WARN_RE.match(line)
            if not m:
                continue
            fpath, lno, col, sev, msg, flag = m.groups()
            if sev == "warning" and os.path.normpath(fpath) == header_norm:
                clang_warnings.append(
                    {
                        "file": rel,
                        "line": int(lno),
                        "col": int(col),
                        "check": f"clang:{flag or 'warning'}",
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
            str(header),
            "--",
            "-x",
            "c++",
            *common_flags,
        ]
        p_tidy = subprocess.run(tidy_cmd, text=True, capture_output=True)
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
        if p_tidy.returncode != 0 and not tidy_findings:
            tidy_error = "\n".join(
                (p_tidy.stderr or p_tidy.stdout).splitlines()[:4]
            )

    return {
        "header": rel,
        "is_umbrella": is_umbrella,
        "self_contained": self_contained,
        "guard_ok": guard_ok,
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

    # Prioritize highest blast-radius (fan-in) + heaviest PP LOC non-trivial headers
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
    else:
        header_filter_re = ".*"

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
            )
            for h in headers
        ]
        for fut in concurrent.futures.as_completed(futs):
            results.append(fut.result())

    results.sort(key=lambda r: r["header"])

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
# PASS 3: Deterministic AST / Template Stats + `-ftime-trace` + Quadratic
#         Mangled-Symbol & Section Bloat Analyzer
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


def parse_time_trace(
    trace_path: Path, top_n: int, display_roots: list[Path]
) -> dict[str, Any]:
    if not trace_path.is_file():
        return {}
    data = json.loads(trace_path.read_text(encoding="utf-8", errors="replace"))
    events = data.get("traceEvents", [])

    totals_ms: dict[str, float] = {}
    tpl_agg: dict[tuple[str, str], list[float]] = {}
    src_agg: dict[str, list[float]] = {}
    inst_intervals: list[tuple[float, float, str]] = []

    tracked_totals = {
        "ExecuteCompiler",
        "Frontend",
        "Backend",
        "Total Source",
        "Total ParseTemplate",
        "Total InstantiateClass",
        "Total InstantiateFunction",
        "Total PerformPendingInstantiations",
        "Total EvaluateAsRValue",
        "Total EvaluateAsBooleanCondition",
        "Total OptModule",
        "Total CodeGen Function",
    }

    for ev in events:
        if not isinstance(ev, dict):
            continue
        name = ev.get("name")
        dur = ev.get("dur")
        if not isinstance(name, str) or not isinstance(dur, (int, float)):
            continue
        dur_f = float(dur)
        if name in tracked_totals:
            totals_ms[name] = round(totals_ms.get(name, 0.0) + dur_f / 1000.0, 2)

        args = ev.get("args")
        detail = args.get("detail") if isinstance(args, dict) else None

        if name in ("InstantiateClass", "InstantiateFunction"):
            ts = ev.get("ts")
            label = f"{name}: {detail}" if isinstance(detail, str) else name
            if isinstance(ts, (int, float)):
                inst_intervals.append((float(ts), float(ts) + dur_f, label))
            if isinstance(detail, str) and detail:
                key = (name, detail)
                ent = tpl_agg.get(key)
                if ent is None:
                    tpl_agg[key] = [1.0, dur_f, dur_f]
                else:
                    ent[0] += 1.0
                    ent[1] += dur_f
                    if dur_f > ent[2]:
                        ent[2] = dur_f
        elif name == "Source" and isinstance(detail, str) and detail:
            disp = (
                rel_display(Path(detail), display_roots)
                if os.path.isabs(detail)
                else detail
            )
            ent = src_agg.get(disp)
            if ent is None:
                src_agg[disp] = [1.0, dur_f]
            else:
                ent[0] += 1.0
                ent[1] += dur_f

    inst_intervals.sort(key=lambda x: (x[0], -x[1]))
    stack: list[tuple[float, str]] = []
    max_depth = 0
    deepest_chain: list[str] = []
    for ts, end, label in inst_intervals:
        while stack and stack[-1][0] <= ts:
            stack.pop()
        stack.append((end, label))
        if len(stack) > max_depth:
            max_depth = len(stack)
            deepest_chain = [lbl for _, lbl in stack]

    top_by_time = sorted(tpl_agg.items(), key=lambda kv: kv[1][1], reverse=True)[
        :top_n
    ]
    top_by_count = sorted(tpl_agg.items(), key=lambda kv: (-kv[1][0], -kv[1][1]))[
        :top_n
    ]
    top_sources = sorted(src_agg.items(), key=lambda kv: kv[1][1], reverse=True)[
        :top_n
    ]

    return {
        "totals_ms": totals_ms,
        "trace_instantiation_events": len(inst_intervals),
        "max_instantiation_depth": max_depth,
        "deepest_chain": [shorten(x, 120) for x in deepest_chain[:12]],
        "top_templates_by_time": [
            {
                "kind": k,
                "name": shorten(d, 120),
                "count": int(v[0]),
                "total_ms": round(v[1] / 1000.0, 2),
                "max_ms": round(v[2] / 1000.0, 2),
            }
            for (k, d), v in top_by_time
        ],
        "top_templates_by_count": [
            {
                "kind": k,
                "name": shorten(d, 120),
                "count": int(v[0]),
                "total_ms": round(v[1] / 1000.0, 2),
            }
            for (k, d), v in top_by_count
        ],
        "top_parsed_headers": [
            {"file": f, "count": int(v[0]), "total_ms": round(v[1] / 1000.0, 2)}
            for f, v in top_sources
        ],
    }


def strip_template_args(demangled: str) -> str:
    """Collapse nested <...> and (...) to group template symbol families."""
    out: list[str] = []
    angle = 0
    paren = 0
    for ch in demangled:
        if ch == "<":
            if angle == 0 and paren == 0:
                out.append("<...>")
            angle += 1
        elif ch == ">":
            if angle > 0:
                angle -= 1
        elif ch == "(":
            if angle == 0 and paren == 0:
                out.append("(...)")
            paren += 1
        elif ch == ")":
            if paren > 0:
                paren -= 1
        elif angle == 0 and paren == 0:
            out.append(ch)
    return "".join(out).strip()


def find_companion_tool(clang: str, names: tuple[str, ...]) -> str | None:
    """Prefer LLVM binutils co-located with clang++ (handles C++20 NTTP demangling)."""
    clang_path = shutil.which(clang)
    if clang_path:
        clang_dir = Path(clang_path).resolve().parent
        for name in names:
            cand = clang_dir / name
            if cand.is_file() and os.access(cand, os.X_OK):
                return str(cand)
    for name in names:
        found = shutil.which(name)
        if found:
            return found
    return None


def inspect_elf_sections(obj_path: Path, clang: str) -> dict[str, int]:
    """Summarize ELF section sizes (.text, .rodata, .strtab, .symtab, .debug_*)."""
    readelf = find_companion_tool(clang, ("llvm-readelf", "readelf"))
    if not readelf:
        return {}
    p = subprocess.run([readelf, "-W", "-S", str(obj_path)], text=True, capture_output=True)
    if p.returncode != 0:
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


def inspect_object_symbols(obj_path: Path, clang: str, top_n: int = 8) -> dict[str, Any]:
    """
    Deterministic `.o` bloat & quadratic mangled-symbol-name analyzer
    (directly catches #228, #234, #250, #261, #299).
    """
    if not obj_path.is_file():
        return {}
    obj_bytes = obj_path.stat().st_size
    sections = inspect_elf_sections(obj_path, clang)
    out: dict[str, Any] = {"obj_bytes": obj_bytes, "sections": sections}

    nm = find_companion_tool(clang, ("llvm-nm", "nm"))
    if not nm:
        return out

    p_raw = subprocess.run(
        [nm, "-S", "--defined-only", str(obj_path)], text=True, capture_output=True
    )
    p_dem = subprocess.run(
        [nm, "-C", "-S", "--defined-only", str(obj_path)],
        text=True,
        capture_output=True,
    )
    if p_raw.returncode != 0 or p_dem.returncode != 0:
        return out

    raw_lines = p_raw.stdout.splitlines()
    dem_lines = p_dem.stdout.splitlines()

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
        ((fam, vals) for fam, vals in families.items() if vals[0] >= 2 or vals[1] >= 1024),
        key=lambda kv: -kv[1][1],
    )[:top_n]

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
        }
    )
    return out


def run_pass3_tu(
    tu_label: str,
    tu_path: Path | None,
    synthetic_header: Path | None,
    args: argparse.Namespace,
    common_flags: list[str],
    display_roots: list[Path],
) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="bssan_") as tmpdir:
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
            args.opt,
            *common_flags,
            "-Xclang",
            "-print-stats",
            f"-ftime-trace={trace_path}",
            f"-ftime-trace-granularity={args.trace_granularity}",
            "-c",
            str(src_path),
            "-o",
            str(obj_path),
        ]
        if tu_path is not None:
            cmd.insert(2, f"-I{tu_path.parent.resolve()}")

        proc = subprocess.run(cmd, text=True, capture_output=True)
        if proc.returncode != 0:
            err_lines = [
                ln
                for ln in proc.stderr.splitlines()
                if "error:" in ln or "fatal error:" in ln
            ]
            return {
                "tu": tu_label,
                "ok": False,
                "error": "\n".join((err_lines or proc.stderr.splitlines())[:8]),
                "ast_stats": {},
                "trace": {},
                "object": {},
            }

        ast_stats = parse_clang_print_stats(proc.stderr)
        trace = parse_time_trace(trace_path, args.top, display_roots)
        obj = inspect_object_symbols(obj_path, args.clang, top_n=min(args.top, 8))
        return {
            "tu": tu_label,
            "ok": True,
            "error": "",
            "ast_stats": ast_stats,
            "trace": trace,
            "object": obj,
        }


def run_pass3(
    tus: list[Path],
    synth_headers: list[Path],
    args: argparse.Namespace,
    common_flags: list[str],
    display_roots: list[Path],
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
            ex.submit(run_pass3_tu, lbl, tu, hdr, args, common_flags, display_roots)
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
            (f["file"], f["check"], f["message"])
            for f in current["pass2"].get("findings", [])
        }
        base_f = {
            (f["file"], f["check"], f["message"])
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
                f"Pass 1 banned headers: {p1['headers_with_banned']} header(s) pull in banned heavy stdlib headers"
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
# Pretty Terminal Report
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

        print(
            c.bold(
                f"\n  Top {min(args.top, len(p1['headers']))} Heaviest Headers (by preprocessed LOC):"
            )
        )
        print(
            f"  {'Header':<44} {'Raw':>6} {'PP LOC':>9} {'Tokens':>10} {'Bloat':>7} {'Incs':>5} {'Dep':>4}  Banned"
        )
        print(
            f"  {'-'*44} {'-'*6} {'-'*9} {'-'*10} {'-'*7} {'-'*5} {'-'*4}  {'-'*24}"
        )
        for h in p1["headers"][: args.top]:
            banned_str = ", ".join(sorted(h["banned"].keys()))
            if banned_str:
                banned_str = c.red(shorten(banned_str, 36))
            elif not h["ok"]:
                banned_str = c.red("PREPROCESS ERROR")
            else:
                banned_str = c.green("clean")
            print(
                f"  {shorten(h['header'], 44):<44} "
                f"{fmt_int(h['raw_loc']):>6} "
                f"{fmt_int(h['pp_loc']):>9} "
                f"{fmt_int(h['pp_tokens']):>10} "
                f"{h['bloat_ratio']:>6.1f}x "
                f"{h['unique_includes']:>5} "
                f"{h['max_depth']:>4}  "
                f"{banned_str}"
            )

        if p1["culprits"]:
            print(
                c.bold(
                    "\n  Banned Heavy Stdlib Culprits (fix these to cut transitive bloat):"
                )
            )
            for row in p1["culprits"][: args.top]:
                print(
                    f"    {c.red('<' + row['banned'] + '>'):<22} dragged in via "
                    f"{c.yellow(row['culprit'])}  "
                    f"({c.bold(str(row['infected_headers']))} scanned headers infected)"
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

        if p1["top_fan_in"]:
            print(
                c.bold(
                    "\n  Highest Blast-Radius Internal Headers (included by most headers):"
                )
            )
            for row in p1["top_fan_in"][: min(10, args.top)]:
                print(f"    {row['included_by']:>4} headers include  {row['header']}")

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
                ) or chk.startswith("clang:"):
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
                    "\n[Pass 3] Deterministic AST / Template / Symbol-Bloat & -ftime-trace Profile"
                )
            )
        )
        for tu in p3["tus"]:
            print(c.bold(f"\n  TU: {tu['tu']}"))
            if not tu["ok"]:
                print(c.red(f"    COMPILE FAILED:\n    {tu['error']}"))
                continue
            ast = tu["ast_stats"]
            tr = tu["trace"]
            obj = tu["object"]
            t_ms = tr.get("totals_ms", {})
            print(
                f"    Deterministic AST : "
                f"AST mem={c.bold(fmt_mb(ast.get('ast_alloc_bytes')))} | "
                f"Types={fmt_int(ast.get('types_total'))} | "
                f"Decls={fmt_int(ast.get('decls_total'))} | "
                f"Stmts={fmt_int(ast.get('stmts_total'))} | "
                f"MaxCFG={c.bold(fmt_int(ast.get('max_cfg_blocks')))}"
            )
            print(
                f"    Template Pressure : "
                f"ClassTplSpecs={c.bold(fmt_int(ast.get('class_tpl_specs')))} | "
                f"TplSpecTypes={c.bold(fmt_int(ast.get('template_spec_types')))} | "
                f"SubstParmTypes={fmt_int(ast.get('subst_tpl_parm_types'))} | "
                f"ConceptSpecs={fmt_int(ast.get('implicit_concept_specs'))} | "
                f"ConstExprs={fmt_int(ast.get('constant_exprs'))}"
            )
            secs = obj.get("sections", {})
            sec_str = " ".join(f"{k}={fmt_kb(v)}" for k, v in sorted(secs.items()))
            print(
                f"    Object & Symbols  : "
                f".o={c.bold(fmt_kb(obj.get('obj_bytes')))} "
                f"({fmt_int(obj.get('defined_symbols'))} syms) | "
                f"MangledNameBytes={c.bold(fmt_kb(obj.get('total_mangled_name_bytes')))} | "
                f"MaxSymLen={c.bold(fmt_int(obj.get('max_mangled_name_len')))}B"
            )
            if sec_str:
                print(f"    ELF Sections      : {c.dim(sec_str)}")
            if t_ms:
                print(
                    f"    Time-Trace (indic): "
                    f"Total={fmt_ms(t_ms.get('ExecuteCompiler'))} "
                    f"(FE={fmt_ms(t_ms.get('Frontend'))}, BE={fmt_ms(t_ms.get('Backend'))}, "
                    f"InstClass={fmt_ms(t_ms.get('Total InstantiateClass'))}, "
                    f"InstFn={fmt_ms(t_ms.get('Total InstantiateFunction'))}, "
                    f"Opt={fmt_ms(t_ms.get('Total OptModule'))}) | "
                    f"MaxInstDepth={c.bold(str(tr.get('max_instantiation_depth', 0)))}"
                )

            top_t = tr.get("top_templates_by_time", [])
            if top_t:
                print(
                    c.bold(
                        f"    Hottest Templates (by time, >= {args.trace_granularity}us):"
                    )
                )
                for row in top_t[: min(6, args.top)]:
                    print(
                        f"      {row['total_ms']:>7.1f} ms  ({row['count']:>4}x)  "
                        f"{c.dim(row['kind'])} {row['name']}"
                    )

            quad_fams = obj.get("top_quadratic_symbol_families", [])
            if quad_fams:
                print(
                    c.bold(
                        "    Top Symbol-Name Bloat Families (O(N^2) pack-carrying helper detector):"
                    )
                )
                for fam in quad_fams[: min(6, args.top)]:
                    print(
                        f"      {fmt_kb(fam['total_mangled_bytes']):>9}  "
                        f"({fam['count']:>4}x avg {fam['avg_mangled_len']:>4}B, code {fmt_kb(fam['total_code_bytes']):>8})  "
                        f"{fam['family']}"
                    )

            deep = tr.get("deepest_chain", [])
            if tr.get("max_instantiation_depth", 0) >= 6 and deep:
                print(
                    c.bold(
                        f"    Deepest Instantiation Stack (depth={tr['max_instantiation_depth']}):"
                    )
                )
                for idx, item in enumerate(deep[:8]):
                    print(c.dim(f"      {'  ' * idx}↳ {item}"))

    if diff:
        print(c.bold(c.magenta("\n[Baseline Diff] Deterministic Deltas vs Baseline")))
        if diff["includes"]:
            print(c.bold("  Pass 1 (PP LOC & banned header changes):"))
            for row in diff["includes"][: args.top]:
                sign = "+" if row["delta_pp_loc"] > 0 else ""
                col = c.red if row["delta_pp_loc"] > 0 else c.green
                extra = ""
                if row["new_banned"]:
                    extra += c.red(f"  +banned:{row['new_banned']}")
                if row["removed_banned"]:
                    extra += c.green(f"  -banned:{row['removed_banned']}")
                delta_str = f"{sign}{row['delta_pp_loc']:,} / {sign}{row['pct']:.1f}%"
                print(
                    f"    {shorten(row['header'], 44):<44} "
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
            print(c.red(f"  ✗ {v}"))
    else:
        print(c.bold(c.green("VERDICT: PASS (no configured budget violations)")))
    print()


# =============================================================================
# High-Level One-Command Orchestrator
# =============================================================================


def make_default_namespace(**overrides: Any) -> argparse.Namespace:
    defaults: dict[str, Any] = {
        "header_root": None,
        "headers": [],
        "exclude": [],
        "tu": [],
        "tu_from_headers": 0,
        "includes": [],
        "defines": [],
        "std": "c++20",
        "opt": "-O2",
        "clang": "clang++",
        "clang_tidy": "clang-tidy",
        "no_tidy": False,
        "tidy_limit": 20,
        "extra_flags": [],
        "passes": "includes,hygiene,stats",
        "jobs": min(8, os.cpu_count() or 4),
        "top": 12,
        "trace_granularity": 10,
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
    passes = {p.strip().lower() for p in args.passes.split(",") if p.strip()}
    include_dirs = [Path(p).resolve() for p in args.includes]
    if args.header_root and args.header_root.resolve() not in include_dirs:
        include_dirs.insert(0, args.header_root.resolve())

    display_roots: list[Path] = []
    if args.header_root:
        display_roots.append(args.header_root.resolve())
    display_roots.extend(include_dirs)
    display_roots.append(Path.cwd().resolve())

    headers = collect_headers(args.header_root, args.headers, args.exclude)
    tus = [Path(t).resolve() for t in args.tu]

    common_flags = build_common_flags(
        args.std, include_dirs, args.defines, args.extra_flags
    )
    report: dict[str, Any] = {
        "schema_version": 1,
        "tool": "bssan",
        "std": args.std,
        "passes": sorted(passes),
    }

    if "includes" in passes and headers:
        report["pass1"] = run_pass1(
            headers, args, common_flags, display_roots, include_dirs
        )

    if "hygiene" in passes and headers:
        report["pass2"] = run_pass2(
            headers,
            args,
            common_flags,
            display_roots,
            pass1_report=report.get("pass1"),
        )

    if "stats" in passes:
        synth_headers: list[Path] = []
        n_synth = args.tu_from_headers
        if not tus and n_synth == 0 and headers:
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
                tus, synth_headers, args, common_flags, display_roots
            )

    return report


def configure_for_repo_dir(
    repo_dir: Path,
    args: argparse.Namespace,
    workbench_root: Path | None = None,
    all_formats: bool = False,
    quick: bool = False,
    thorough: bool = False,
) -> argparse.Namespace:
    """Auto-configure header_root, -I, excludes, and stress TUs for a C++ repo."""
    cfg = argparse.Namespace(**vars(args))
    repo_dir = repo_dir.resolve()

    if is_reflect_cpp_repo(repo_dir):
        inc = repo_dir / "include"
        if not cfg.header_root:
            cfg.header_root = inc
        if str(inc) not in cfg.includes:
            cfg.includes = [str(inc), *cfg.includes]
        tp = inc / "rfl" / "thirdparty"
        if tp.is_dir() and str(tp) not in cfg.includes:
            cfg.includes = [*cfg.includes, str(tp)]
        if not cfg.headers:
            cfg.exclude = [
                *default_reflect_cpp_excludes(cfg.std, all_formats=all_formats),
                *cfg.exclude,
            ]
        # Attach canonical reflect-cpp compile-stress TUs from workbench if available
        if not cfg.tu and workbench_root is not None:
            src_dir = workbench_root / "benchmarks" / "src"
            cand_tus = ["compile_stress_small.cpp"]
            if not quick:
                cand_tus.append("compile_stress_wide.cpp")
            if thorough:
                cand_tus.append("compile_stress_large.cpp")
            cfg.tu = [
                str(src_dir / name)
                for name in cand_tus
                if (src_dir / name).is_file()
            ]
    else:
        if not cfg.header_root:
            inc = repo_dir / "include"
            cfg.header_root = inc if inc.is_dir() else repo_dir
        if str(cfg.header_root) not in cfg.includes:
            cfg.includes = [str(cfg.header_root), *cfg.includes]

    if quick:
        cfg.no_tidy = True
    elif thorough:
        cfg.tidy_limit = 0

    return cfg


def add_bssan_flags(ap: argparse.ArgumentParser, include_target_pos: bool = True) -> None:
    if include_target_pos:
        ap.add_argument(
            "target",
            nargs="?",
            help="C++ repo dir (or header dir). Defaults to current directory.",
        )
    ap.add_argument(
        "--quick",
        action="store_true",
        help="Fast scan (~8s): skip clang-tidy and run only the small stress TU",
    )
    ap.add_argument(
        "--thorough",
        action="store_true",
        help="Exhaustive scan: run clang-tidy on ALL headers + large stress TU",
    )
    ap.add_argument(
        "--all-formats",
        action="store_true",
        help="For reflect-cpp: include external-dependency format headers (avro/yaml/xml/...)",
    )
    ap.add_argument(
        "--header-root", type=Path, help="Explicit header root directory"
    )
    ap.add_argument(
        "--headers",
        nargs="+",
        default=[],
        help="Explicit header files, dirs, or globs to scan",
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
        "-I", dest="includes", action="append", default=[], help="Include dir (-I)"
    )
    ap.add_argument(
        "-D",
        dest="defines",
        action="append",
        default=[],
        help="Preprocessor define (-D)",
    )
    ap.add_argument("--std", default="c++20", help="C++ standard (default: c++20)")
    ap.add_argument(
        "--opt", default="-O2", help="Optimization flag for Pass 3 (default: -O2)"
    )
    ap.add_argument(
        "--clang", default="clang++", help="clang++ executable (default: clang++)"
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
        help="Extra clang flag",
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
        type=int,
        default=10,
        help="-ftime-trace-granularity in microseconds (default: 10)",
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
    ap.add_argument("--json", type=Path, help="Write full JSON report to PATH")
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
    ap.add_argument("--no-color", action="store_true", help="Disable ANSI colors")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="bssan",
        description="BSSan — C++ HeaderBS & Compile-Time Pitfall Sanitizer",
        epilog=(
            "Examples:\n"
            "  bssan /path/to/cpp-repo\n"
            "  bssan /path/to/cpp-repo --quick\n"
            "  bssan /path/to/cpp-repo --save-baseline base.json\n"
            "  bssan /path/to/cpp-repo --compare base.json --max-regression-pct 5"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    add_bssan_flags(ap, include_target_pos=True)
    args = ap.parse_args(argv)
    args.no_missing_includes = not args.show_missing_includes

    if not shutil.which(args.clang):
        print(f"error: compiler '{args.clang}' not found on PATH", file=sys.stderr)
        return 2

    passes = {p.strip().lower() for p in args.passes.split(",") if p.strip()}
    unknown = passes - {"includes", "hygiene", "stats"}
    if unknown:
        print(f"error: unknown pass(es): {sorted(unknown)}", file=sys.stderr)
        return 2

    target_dir = Path(args.target).resolve() if args.target else None
    if target_dir is None and not args.header_root and not args.headers and not args.tu:
        target_dir = Path.cwd().resolve()

    if target_dir is not None:
        if not target_dir.exists():
            print(f"error: target path does not exist: {target_dir}", file=sys.stderr)
            return 2
        # Detect workbench root if we're running inside refl-cpp-workbench
        here = Path(__file__).resolve().parent.parent
        wb_root = here if (here / "benchmarks" / "src").is_dir() else None
        args = configure_for_repo_dir(
            target_dir,
            args,
            workbench_root=wb_root,
            all_formats=args.all_formats,
            quick=args.quick,
            thorough=args.thorough,
        )

    report = run_scan(args)

    diff = None
    if args.compare:
        base_data = json.loads(args.compare.read_text(encoding="utf-8"))
        diff = compute_diff(report, base_data)
        report["diff"] = diff

    violations = evaluate_budgets(report, diff, args)
    report["violations"] = violations

    if args.save_baseline:
        args.save_baseline.write_text(
            json.dumps(report, indent=2) + "\n", encoding="utf-8"
        )
    if args.json:
        args.json.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    c = Colors(enabled=(not args.no_color and sys.stdout.isatty()))
    print_report(report, diff, violations, args, c)
    return 1 if violations else 0


if __name__ == "__main__":
    sys.exit(main())
