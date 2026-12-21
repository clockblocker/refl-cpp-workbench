"""Static PR diff, description truth, and snippet-compile audit gates for reflect-cpp queues.

Designed to catch the concrete failure modes surfaced across the upstream-queue audit:
  - Prod-only policy violations (new `tests/` files added to upstream PR branches)
  - C++ portability / ABI / CMake hazards (`NOMINMAX` unparenthesized `min`/`max`,
    unqualified placement-`new`, CUDA-hostile `PUBLIC __attribute__`,
    `INSTALL_INTERFACE` `thirdparty` pollution, misplaced `processors.md` headings)
  - Description-vs-diff hallucinations (fake `tests/...` claims on prod-only diffs,
    fork-internal `#N` / repo / workbench leaks, comment-only fake code blocks,
    stale repo path references, `rfl::type_name_t<T>()` call typos, manifest LOC drift)
  - Upstream base drift / merge conflicts (`git merge-tree`)
  - Optional compile-checking of fenced C++ snippets in PR descriptions
"""

from __future__ import annotations

import os
import re
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable


@dataclass(frozen=True)
class AuditFinding:
    severity: str  # "error" | "warning"
    pr_label: str
    code: str
    message: str
    location: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "severity": self.severity,
            "pr": self.pr_label,
            "code": self.code,
            "message": self.message,
            "location": self.location,
        }


_FENCE_OPEN_RE = re.compile(r"^\s*(`{3,})([^\s`]*).*$")
_DETAILS_BLOCK_RE = re.compile(r"<details\b[^>]*>.*?</details>", re.IGNORECASE | re.DOTALL)
_UPSTREAM_MD_LINK_RE = re.compile(
    r"\[[^\]]*\]\(https://github\.com/{repo}/[^\s)]+\)".format(
        repo=r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+"
    )
)
_BACKTICK_CODE_RE = re.compile(r"`([^`\n]+)`")
_TEST_FILE_CLAIM_RE = re.compile(r"\btests/[A-Za-z0-9_./-]+\.(?:cpp|cc|cxx|hpp|h|cmake|txt)\b")
_TEST_PROSE_CLAIM_RE = re.compile(
    r"\b(?:adds?|added|includes?|included|ships?|shipped)\s+"
    r"(?:a\s+|new\s+|dedicated\s+|standalone\s+)?"
    r"(?:unit\s+|regression\s+|integration\s+)?"
    r"tests?\b",
    re.IGNORECASE,
)
_BARE_PR_REF_RE = re.compile(r"(?<![A-Za-z0-9_/\[`#&])#(\d{1,5})\b")
_TYPE_NAME_T_CALL_RE = re.compile(r"\brfl::type_name_t\s*<[^>\n]+>\s*\(\s*\)(?!\s*\.)")
_ANY_MD_LINK_RE = re.compile(r"\[(?:`[^`\n]*`|[^\[\]\n])*\]\((?:https?://[^\s)]+)\)")
_ANY_REF_LINK_RE = re.compile(r"\[(?:`[^`\n]*`|[^\[\]\n])*\]\[[^\]\n]+\]")
_REPO_PATH_RE = re.compile(
    r"^((?:include|src|docs|cmake)/[A-Za-z0-9_./-]+\.(?:hpp|h|cpp|cc|cxx|c|md|cmake))$"
)
_UNVERIFIED_BENCH_RE = re.compile(
    r"(?:\b\d+(?:\.\d+)?%\s*(?:faster|slower|reduction|smaller|speedup|improvement)\b"
    r"|\b\d+(?:\.\d+)?\s*[x×]\s*faster\b)",
    re.IGNORECASE,
)
_HTTPS_URL_RE = re.compile(r"https://[^\s)>]+")
_RFL_INTERNAL_SYM_RE = re.compile(r"\brfl::internal::([A-Za-z_][A-Za-z0-9_]*)")

# C++ static diff hazard regexes (evaluated on comment/string-stripped added lines).
_UNPAREN_NUMERIC_LIMITS_MINMAX_RE = re.compile(
    r"(?<!\()\bstd::numeric_limits\s*<[^>;\n]+>\s*::\s*(?:min|max)\s*\("
)
_UNPAREN_STD_MINMAX_RE = re.compile(r"(?<!\()\bstd::(?:min|max)\s*\(")
_UNQUAL_PLACEMENT_NEW_RE = re.compile(
    r"(?<![A-Za-z0-9_:])\bnew\s*\(\s*(?!std::nothrow\b)(?:[^()\n]|\([^()\n]*\))+\)"
)
_OPERATOR_NEW_RE = re.compile(r"\boperator\s+new\s*\(")
_INSTALL_INTERFACE_THIRDPARTY_RE = re.compile(
    r"\$<INSTALL_INTERFACE:[^>]*thirdparty[^>]*>", re.IGNORECASE
)
_CUDA_ATTR_RE = re.compile(r"__attribute__\s*\(")

_SNIPPET_CPP_LANGS = {"cpp", "c++", "cc", "cxx", "hpp", "h"}
_SNIPPET_CODE_LANGS = _SNIPPET_CPP_LANGS | {"c", "cmake"}
_DIAGRAM_HINT_RE = re.compile(r"(?:->|→|├──|└──|│)")


def _iter_fenced_blocks(text: str) -> list[tuple[int, str, str]]:
    """Return (1-based start line, language_lower, body_text) for each Markdown fenced block."""
    blocks: list[tuple[int, str, str]] = []
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        m = _FENCE_OPEN_RE.match(lines[i])
        if not m:
            i += 1
            continue
        fence = m.group(1)
        lang = m.group(2).strip().lower()
        start_line = i + 1
        body_lines: list[str] = []
        i += 1
        close_re = re.compile(rf"^\s*{re.escape(fence[0])}{{{len(fence)},}}\s*$")
        while i < len(lines) and not close_re.match(lines[i]):
            body_lines.append(lines[i])
            i += 1
        blocks.append((start_line, lang, "\n".join(body_lines)))
        i += 1
    return blocks


def _strip_fenced_blocks(text: str) -> str:
    """Replace Markdown fenced code blocks with empty lines (preserving line counts)."""
    out: list[str] = []
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        m = _FENCE_OPEN_RE.match(lines[i])
        if not m:
            out.append(lines[i])
            i += 1
            continue
        fence = m.group(1)
        close_re = re.compile(rf"^\s*{re.escape(fence[0])}{{{len(fence)},}}\s*$")
        out.append("")
        i += 1
        while i < len(lines) and not close_re.match(lines[i]):
            out.append("")
            i += 1
        if i < len(lines):
            out.append("")
            i += 1
    return "\n".join(out)


def _strip_cpp_comments_and_strings(line: str) -> str:
    """Strip C++ string/char literals and // or inline /* ... */ comments from one line."""
    out: list[str] = []
    i = 0
    n = len(line)
    while i < n:
        ch = line[i]
        nxt = line[i + 1] if i + 1 < n else ""
        if ch == "/" and nxt == "/":
            break
        if ch == "/" and nxt == "*":
            end = line.find("*/", i + 2)
            if end == -1:
                break
            out.append(" ")
            i = end + 2
            continue
        if ch in ('"', "'"):
            quote = ch
            out.append(quote)
            i += 1
            while i < n:
                if line[i] == "\\" and i + 1 < n:
                    i += 2
                    continue
                if line[i] == quote:
                    out.append(quote)
                    i += 1
                    break
                i += 1
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _is_comment_line(line: str, lang: str) -> bool:
    s = line.strip()
    if not s:
        return True
    if lang == "cmake":
        return s.startswith("#")
    return s.startswith("//") or s.startswith("/*") or s.startswith("*") or s.endswith("*/")


def audit_description_text(
    desc_text: str,
    *,
    pr_label: str,
    diff_files: list[str] | None = None,
    known_repo_files: set[str] | None = None,
    known_symbols_blob: str | None = None,
    fork_repo: str = "clockblocker/reflect-cpp",
    upstream_repo: str = "munich-data-engineering/reflect-cpp",
    workbench_repo: str = "clockblocker/refl-cpp-workbench",
) -> list[AuditFinding]:
    """Audit a PR description Markdown file for hallucinations, fork leaks, and stale claims."""
    findings: list[AuditFinding] = []
    human_only = _DETAILS_BLOCK_RE.sub("", desc_text)
    prose_only = _strip_fenced_blocks(human_only)
    # Strip markdown links `[label](https://...)` and `[label][ref]` when scanning for local repo
    # paths / test claims so external OSS consumer citations (e.g. moqx's `tests/...` or
    # `include/Config.h`) in Real-world motivation tables do not false-hit.
    prose_no_links = _ANY_REF_LINK_RE.sub("", _ANY_MD_LINK_RE.sub("", prose_only))

    # 1. Fake test claims when the diff is prod-only (touches zero tests/ files).
    if diff_files is not None:
        has_test_changes = any(p.startswith("tests/") for p in diff_files)
        if not has_test_changes:
            for m in _TEST_FILE_CLAIM_RE.finditer(prose_no_links):
                # Ignore explicit `queue-tests/` references here (caught by FORK_LEAK below).
                start = max(0, m.start() - 6)
                if "queue-" in prose_no_links[start : m.start()]:
                    continue
                findings.append(
                    AuditFinding(
                        severity="error",
                        pr_label=pr_label,
                        code="FAKE_TEST_CLAIM",
                        message=(
                            f"Description references `{m.group(0)}` but the PR diff touches zero "
                            f"files under `tests/` (prod-only branch)."
                        ),
                    )
                )
            if _TEST_PROSE_CLAIM_RE.search(prose_no_links):
                findings.append(
                    AuditFinding(
                        severity="error",
                        pr_label=pr_label,
                        code="FAKE_TEST_CLAIM",
                        message=(
                            "Description prose claims unit/regression tests are added, but the PR "
                            "diff touches zero files under `tests/`."
                        ),
                    )
                )

    # 2. Fork-internal repo / workbench / PR-number leaks in human-facing text.
    fork_patterns = [
        (re.compile(rf"\b{re.escape(fork_repo)}(?:#\d+|/(?:pull|issues|commit|tree|blob)/[^\s)]+)"), "fork repo link"),
        (re.compile(rf"\b{re.escape(workbench_repo)}\b|refl-cpp-workbench#\d+"), "workbench repo reference"),
        (re.compile(r"\bqueue-tests/"), "workbench queue-tests/ path"),
    ]
    for pat, label in fork_patterns:
        for m in pat.finditer(prose_only):
            findings.append(
                AuditFinding(
                    severity="error",
                    pr_label=pr_label,
                    code="FORK_LEAK",
                    message=f"Human description leaks {label}: `{m.group(0)}`.",
                )
            )

    # Check bare `#N` references that are NOT inside markdown links pointing to upstream_repo.
    upstream_link_re = re.compile(
        rf"\[[^\]]*\]\(https://github\.com/{re.escape(upstream_repo)}/[^\s)]+\)"
    )
    prose_no_upstream_links = upstream_link_re.sub("", prose_only)
    # Also ignore markdown reference-style links `[PR #808][ref]` whose ref defs point to upstream.
    upstream_ref_ids = set(
        re.findall(
            rf"^\[([^\]]+)\]:\s+https://github\.com/{re.escape(upstream_repo)}/\S+",
            desc_text,
            flags=re.MULTILINE,
        )
    )
    if upstream_ref_ids:
        ref_id_alt = "|".join(re.escape(r) for r in sorted(upstream_ref_ids, key=len, reverse=True))
        prose_no_upstream_links = re.sub(
            rf"\[[^\]]*\]\[(?:{ref_id_alt})\]", "", prose_no_upstream_links
        )
    # Strip inline code spans before scanning bare `#N` so `#include` / `#1` in code doesn't false-hit.
    prose_plain = _BACKTICK_CODE_RE.sub("", prose_no_upstream_links)
    for m in _BARE_PR_REF_RE.finditer(prose_plain):
        # Ignore headings or markdown anchor fragments.
        findings.append(
            AuditFinding(
                severity="error",
                pr_label=pr_label,
                code="FORK_LEAK",
                message=(
                    f"Bare `#{m.group(1)}` reference outside an explicit upstream link "
                    f"(use a full `{upstream_repo}` URL or plain text so it cannot mislink)."
                ),
            )
        )

    # 3. Comment-only fake code blocks in fenced code snippets.
    for start_line, lang, body in _iter_fenced_blocks(human_only):
        if lang not in _SNIPPET_CODE_LANGS:
            continue
        non_empty = [ln for ln in body.splitlines() if ln.strip()]
        if not non_empty:
            continue
        if all(_is_comment_line(ln, lang) for ln in non_empty):
            is_diagram = bool(_DIAGRAM_HINT_RE.search(body))
            findings.append(
                AuditFinding(
                    severity="warning" if is_diagram else "error",
                    pr_label=pr_label,
                    code="COMMENT_ONLY_SNIPPET",
                    location=f"line {start_line}",
                    message=(
                        f"Fenced `{lang}` block contains only comments"
                        + (" (looks like an ASCII diagram; consider ```text or real code)." if is_diagram else " and zero actual code.")
                    ),
                )
            )

    # 4. Known description syntax typos (`rfl::type_name_t<T>()` called as a function).
    if _TYPE_NAME_T_CALL_RE.search(human_only):
        findings.append(
            AuditFinding(
                severity="error",
                pr_label=pr_label,
                code="TYPE_ALIAS_CALLED_AS_FUNC",
                message="`rfl::type_name_t<T>()` calls a type alias as a function; use `rfl::type_name_t<T>` or `rfl::type_name_t<T>().str()` only when constructing the StringLiteral.",
            )
        )

    # 5. Stale backticked repo file paths (`include/...`, `src/...`, `docs/...`, `cmake/...`).
    if known_repo_files is not None:
        diff_set = set(diff_files or [])
        seen_stale: set[str] = set()
        for m in _BACKTICK_CODE_RE.finditer(prose_no_links):
            tok = m.group(1).strip()
            # Strip optional `#L10-L20` or `:123` line suffixes.
            clean_tok = re.split(r"[#:@]", tok, maxsplit=1)[0]
            pm = _REPO_PATH_RE.match(clean_tok)
            if not pm:
                continue
            rel_path = pm.group(1)
            if rel_path not in known_repo_files and rel_path not in diff_set and rel_path not in seen_stale:
                seen_stale.add(rel_path)
                findings.append(
                    AuditFinding(
                        severity="error",
                        pr_label=pr_label,
                        code="STALE_PATH_REF",
                        message=f"Description cites `{rel_path}`, which does not exist in the branch tree.",
                    )
                )

    # 6. Missing `rfl::internal::<symbol>` references against repo/diff corpus (if supplied).
    if known_symbols_blob is not None:
        seen_syms: set[str] = set()
        for m in _BACKTICK_CODE_RE.finditer(prose_only):
            tok = m.group(1)
            for sm in _RFL_INTERNAL_SYM_RE.finditer(tok):
                ident = sm.group(1)
                if ident in seen_syms:
                    continue
                seen_syms.add(ident)
                if not re.search(rf"\b{re.escape(ident)}\b", known_symbols_blob):
                    findings.append(
                        AuditFinding(
                            severity="error",
                            pr_label=pr_label,
                            code="MISSING_SYMBOL_REF",
                            message=f"Description cites `rfl::internal::{ident}`, which was not found in the branch diff or headers.",
                        )
                    )

    # 7. Unverified quantitative benchmark claims outside `<details>` without any link.
    if _UNVERIFIED_BENCH_RE.search(prose_only) and not _HTTPS_URL_RE.search(human_only):
        findings.append(
            AuditFinding(
                severity="warning",
                pr_label=pr_label,
                code="UNVERIFIED_BENCHMARK",
                message=(
                    "Human description contains quantitative speedup/reduction claims without a "
                    "measurement link; verify numbers and link methodology or keep raw metrics "
                    "in a `<details>` block."
                ),
            )
        )

    return findings


def _parse_unified_diff_added_lines(diff_text: str) -> dict[str, list[tuple[int, str]]]:
    """Return {repo_rel_path: [(new_line_no, line_content), ...]} for added lines in a unified diff."""
    added: dict[str, list[tuple[int, str]]] = {}
    cur_file: str | None = None
    cur_line = 0
    for raw in diff_text.splitlines():
        if raw.startswith("+++ "):
            target = raw[4:].strip()
            if target == "/dev/null":
                cur_file = None
            else:
                cur_file = target[2:] if target.startswith("b/") else target
                added.setdefault(cur_file, [])
            continue
        if raw.startswith("@@ "):
            m = re.search(r"\+(\d+)(?:,\d+)?", raw)
            if m:
                cur_line = int(m.group(1))
            continue
        if cur_file is None:
            continue
        if raw.startswith("+") and not raw.startswith("+++"):
            added[cur_file].append((cur_line, raw[1:]))
            cur_line += 1
        elif raw.startswith(" "):
            cur_line += 1
    return added


def _check_processors_md_placement(
    full_content: str, added_lines: list[tuple[int, str]], pr_label: str
) -> list[AuditFinding]:
    """Ensure newly added `### ...` processor headings live under `## Supported processors`."""
    added_h3 = {
        line.strip()
        for _, line in added_lines
        if line.lstrip().startswith("### ")
    }
    if not added_h3:
        return []

    findings: list[AuditFinding] = []
    cur_h2 = ""
    for lineno, raw in enumerate(full_content.splitlines(), 1):
        stripped = raw.strip()
        if stripped.startswith("## ") and not stripped.startswith("### "):
            cur_h2 = stripped[3:].strip().lower()
            continue
        if stripped in added_h3 and "combining" in cur_h2:
            findings.append(
                AuditFinding(
                    severity="error",
                    pr_label=pr_label,
                    code="PROCESSORS_DOC_PLACEMENT",
                    location=f"docs/content/processors.md:{lineno}",
                    message=(
                        f"Added heading `{stripped}` sits under `## {cur_h2}` instead of "
                        "`## Supported processors`."
                    ),
                )
            )
    return findings


def audit_diff_static(
    diff_text: str,
    name_status: list[tuple[str, str]],
    *,
    pr_label: str,
    allow_modified_tests: bool = True,
    read_head_file: Callable[[str], str | None] | None = None,
) -> list[AuditFinding]:
    """Run static C++ portability, CMake/CUDA, ABI, doc, and prod-only test checks on a diff."""
    findings: list[AuditFinding] = []

    # 1. Prod-only test file policy: hard-reject any ADDED file under tests/.
    for status, path in name_status:
        if not path.startswith("tests/"):
            continue
        st = status.upper()
        if st.startswith("A") or st.startswith("C"):
            findings.append(
                AuditFinding(
                    severity="error",
                    pr_label=pr_label,
                    code="NEW_TEST_FILE",
                    location=path,
                    message=(
                        f"Prod-only policy violation: PR adds new test file `{path}` "
                        "(move new tests into `refl-cpp-workbench/queue-tests/`)."
                    ),
                )
            )
        elif st.startswith("M") and not allow_modified_tests:
            findings.append(
                AuditFinding(
                    severity="error",
                    pr_label=pr_label,
                    code="MODIFIED_TEST_FILE",
                    location=path,
                    message=f"PR modifies existing test file `{path}`.",
                )
            )
        elif st.startswith("M"):
            findings.append(
                AuditFinding(
                    severity="warning",
                    pr_label=pr_label,
                    code="MODIFIED_TEST_FILE",
                    location=path,
                    message=(
                        f"PR modifies existing upstream test file `{path}` "
                        "(verify this edit is strictly required for upstream CI parity)."
                    ),
                )
            )

    added_by_file = _parse_unified_diff_added_lines(diff_text)

    for rel_path, lines in added_by_file.items():
        lower = rel_path.lower()
        is_cpp_prod = (
            (rel_path.startswith("include/") or rel_path.startswith("src/"))
            and lower.endswith((".hpp", ".h", ".cpp", ".cc", ".cxx", ".ipp"))
            and "/thirdparty/" not in rel_path
        )
        is_header = rel_path.startswith("include/") and lower.endswith((".hpp", ".h", ".ipp")) and "/thirdparty/" not in rel_path
        is_cmake = lower.endswith("cmakelists.txt") or lower.endswith(".cmake")

        if is_cpp_prod:
            for lineno, raw in lines:
                code = _strip_cpp_comments_and_strings(raw)
                if not code.strip():
                    continue
                if _UNPAREN_NUMERIC_LIMITS_MINMAX_RE.search(code) or _UNPAREN_STD_MINMAX_RE.search(code):
                    findings.append(
                        AuditFinding(
                            severity="error",
                            pr_label=pr_label,
                            code="NOMINMAX_HAZARD",
                            location=f"{rel_path}:{lineno}",
                            message=(
                                "Unparenthesized `min`/`max` call breaks `<windows.h>` builds "
                                "without `NOMINMAX`; wrap as `(std::min)(...)` or "
                                "`(std::numeric_limits<T>::max)()`."
                            ),
                        )
                    )
                if is_header and _UNQUAL_PLACEMENT_NEW_RE.search(code) and not _OPERATOR_NEW_RE.search(code):
                    findings.append(
                        AuditFinding(
                            severity="error",
                            pr_label=pr_label,
                            code="UNQUALIFIED_PLACEMENT_NEW",
                            location=f"{rel_path}:{lineno}",
                            message=(
                                "Unqualified placement-`new` breaks user types defining class "
                                "`operator new`; qualify with `::new (static_cast<void*>(...))` "
                                "or use `std::construct_at`."
                            ),
                        )
                    )

        if is_cmake:
            # Track multi-line `target_compile_definitions(... PUBLIC|INTERFACE ...)` blocks as well.
            full_cmake = read_head_file(rel_path) if read_head_file else None
            in_public_defs_lines: set[int] = set()
            if full_cmake is not None:
                in_tcd = False
                is_pub = False
                for idx, cm_raw in enumerate(full_cmake.splitlines(), 1):
                    cm = cm_raw.split("#", 1)[0]
                    if re.search(r"\btarget_compile_definitions\s*\(", cm, re.IGNORECASE):
                        in_tcd = True
                        is_pub = False
                    if in_tcd:
                        if re.search(r"\b(?:PUBLIC|INTERFACE)\b", cm):
                            is_pub = True
                        elif re.search(r"\bPRIVATE\b", cm):
                            is_pub = False
                        if is_pub:
                            in_public_defs_lines.add(idx)
                        if ")" in cm:
                            in_tcd = False
                            is_pub = False

            for lineno, raw in lines:
                cm = raw.split("#", 1)[0]
                if not cm.strip():
                    continue
                if _INSTALL_INTERFACE_THIRDPARTY_RE.search(cm):
                    findings.append(
                        AuditFinding(
                            severity="error",
                            pr_label=pr_label,
                            code="INSTALL_INTERFACE_THIRDPARTY",
                            location=f"{rel_path}:{lineno}",
                            message=(
                                "`$<INSTALL_INTERFACE:...thirdparty...>` pollutes installed "
                                "consumer include paths with vendored headers."
                            ),
                        )
                    )
                if _CUDA_ATTR_RE.search(cm) and (
                    re.search(r"\b(?:PUBLIC|INTERFACE)\b", cm) or lineno in in_public_defs_lines
                ):
                    findings.append(
                        AuditFinding(
                            severity="error",
                            pr_label=pr_label,
                            code="CUDA_HOSTILE_PUBLIC_DEF",
                            location=f"{rel_path}:{lineno}",
                            message=(
                                "Raw `__attribute__(...)` in PUBLIC/INTERFACE CMake compile "
                                "definitions breaks `nvcc`/CUDA consumers; guard with "
                                "`!defined(__CUDACC__)` in a header or apply PRIVATE `-fvisibility=hidden`."
                            ),
                        )
                    )

        if rel_path == "docs/content/processors.md" and read_head_file is not None:
            content = read_head_file(rel_path)
            if content is not None:
                findings.extend(_check_processors_md_placement(content, lines, pr_label))

    return findings


def _run_git_ro(git_dir: Path, args: list[str]) -> subprocess.CompletedProcess[str]:
    eff_git_dir = (git_dir / ".git") if (git_dir / ".git").exists() else git_dir
    return subprocess.run(
        ["git", f"--git-dir={eff_git_dir}", *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


def _compute_prod_numstat(numstat_out: str) -> tuple[int, int, int]:
    """Return (added, deleted, prod_files) excluding `tests/` files."""
    added = 0
    deleted = 0
    files = 0
    for line in numstat_out.splitlines():
        parts = line.split("\t")
        if len(parts) < 3:
            continue
        a_str, d_str, path = parts[0], parts[1], parts[2]
        if path.startswith("tests/"):
            continue
        files += 1
        if a_str.isdigit():
            added += int(a_str)
        if d_str.isdigit():
            deleted += int(d_str)
    return added, deleted, files


def _check_merge_tree_conflict(git_dir: Path, base_ref: str, head_ref: str) -> str | None:
    """Return conflict detail if merging `head_ref` into `base_ref` conflicts, else None.

    Uses modern `git merge-tree --write-tree` (Git >= 2.38) and falls back cleanly to
    classic 3-way `git merge-tree <merge-base> <base> <head>` on older Git (e.g. Ubuntu 22.04).
    """
    proc = _run_git_ro(git_dir, ["merge-tree", "--write-tree", base_ref, head_ref])
    if proc.returncode == 0:
        return None
    combined = (proc.stdout + "\n" + proc.stderr).strip()
    lower = combined.lower()
    if "unknown rev --write-tree" in lower or "unknown option" in lower or "usage:" in lower:
        mb_proc = _run_git_ro(git_dir, ["merge-base", base_ref, head_ref])
        if mb_proc.returncode != 0 or not mb_proc.stdout.strip():
            return None
        mb = mb_proc.stdout.strip()
        mt3 = _run_git_ro(git_dir, ["merge-tree", mb, base_ref, head_ref])
        if mt3.returncode != 0:
            return None
        out3 = mt3.stdout
        if "<<<<<<<" in out3:
            # Extract conflicting filenames from classic 3-way merge-tree output.
            files = re.findall(r"^\s+our\s+\d+\s+[0-9a-f]+\s+(.+)$", out3, flags=re.MULTILINE)
            if files:
                return "CONFLICT in " + ", ".join(dict.fromkeys(files[:5]))
            return "CONFLICT (classic 3-way merge-tree)"
        return None
    conflict_lines = [ln.strip() for ln in combined.splitlines() if "CONFLICT" in ln]
    if conflict_lines:
        return "; ".join(conflict_lines[:5])
    return combined.splitlines()[0] if combined else "merge conflict"


def audit_git_pr(
    git_dir: Path | str,
    base_ref: str,
    head_ref: str,
    *,
    pr_label: str,
    desc_text: str | None = None,
    expected_prod_loc: str | None = None,
    expected_files: int | None = None,
    check_merge_conflict: bool = True,
    allow_modified_tests: bool = True,
    fork_repo: str = "clockblocker/reflect-cpp",
    upstream_repo: str = "munich-data-engineering/reflect-cpp",
) -> list[AuditFinding]:
    """Run all static diff, merge-conflict, manifest-LOC, and description audits on a git PR range."""
    gdir = Path(git_dir)
    findings: list[AuditFinding] = []
    if not gdir.exists():
        return [
            AuditFinding(
                severity="error",
                pr_label=pr_label,
                code="MISSING_GIT_DIR",
                message=f"Git repo does not exist: {gdir}",
            )
        ]

    # Resolve three-dot range so branch-vs-base diffs reflect only PR commits.
    ns_proc = _run_git_ro(gdir, ["diff", "--name-status", f"{base_ref}...{head_ref}"])
    if ns_proc.returncode != 0:
        detail = (ns_proc.stderr or ns_proc.stdout).strip()
        return [
            AuditFinding(
                severity="error",
                pr_label=pr_label,
                code="GIT_DIFF_FAILED",
                message=f"`git diff {base_ref}...{head_ref}` failed: {detail}",
            )
        ]

    name_status: list[tuple[str, str]] = []
    diff_files: list[str] = []
    for line in ns_proc.stdout.splitlines():
        if not line.strip():
            continue
        parts = line.split("\t")
        status = parts[0]
        path = parts[-1]  # handles R100 old new -> new
        name_status.append((status, path))
        diff_files.append(path)

    diff_proc = _run_git_ro(gdir, ["diff", "-U0", f"{base_ref}...{head_ref}"])
    diff_text = diff_proc.stdout if diff_proc.returncode == 0 else ""

    def _read_head_file(rel_path: str) -> str | None:
        p = _run_git_ro(gdir, ["show", f"{head_ref}:{rel_path}"])
        return p.stdout if p.returncode == 0 else None

    findings.extend(
        audit_diff_static(
            diff_text,
            name_status,
            pr_label=pr_label,
            allow_modified_tests=allow_modified_tests,
            read_head_file=_read_head_file,
        )
    )

    # Check manifest prod_loc & files count accuracy.
    if expected_prod_loc is not None or expected_files is not None:
        num_proc = _run_git_ro(gdir, ["diff", "--numstat", f"{base_ref}...{head_ref}"])
        if num_proc.returncode == 0:
            add_n, del_n, f_n = _compute_prod_numstat(num_proc.stdout)
            actual_loc = f"+{add_n}/-{del_n}"
            if expected_prod_loc is not None and actual_loc != expected_prod_loc:
                findings.append(
                    AuditFinding(
                        severity="warning",
                        pr_label=pr_label,
                        code="MANIFEST_LOC_DRIFT",
                        message=(
                            f"Manifest `prod_loc` is `{expected_prod_loc}` but actual diff "
                            f"`{base_ref}...{head_ref}` is `{actual_loc}`."
                        ),
                    )
                )
            if expected_files is not None and f_n != expected_files:
                findings.append(
                    AuditFinding(
                        severity="warning",
                        pr_label=pr_label,
                        code="MANIFEST_FILES_DRIFT",
                        message=(
                            f"Manifest `files` is `{expected_files}` but actual prod diff "
                            f"touches `{f_n}` file(s)."
                        ),
                    )
                )

    # Check merge conflicts against base_ref.
    if check_merge_conflict:
        conflict = _check_merge_tree_conflict(gdir, base_ref, head_ref)
        if conflict is not None:
            findings.append(
                AuditFinding(
                    severity="error",
                    pr_label=pr_label,
                    code="MERGE_CONFLICT",
                    message=f"Branch `{head_ref}` conflicts with `{base_ref}`: {conflict}",
                )
            )

    # Description truth checks against actual repo tree & diff.
    if desc_text is not None:
        ls_proc = _run_git_ro(gdir, ["ls-tree", "-r", "--name-only", head_ref])
        known_files = (
            {ln.strip() for ln in ls_proc.stdout.splitlines() if ln.strip()}
            if ls_proc.returncode == 0
            else None
        )
        # Collect symbol corpus from diff + touched headers + `include/rfl/internal` filenames.
        sym_chunks = [diff_text]
        for p in diff_files:
            if p.startswith(("include/", "src/")):
                body = _read_head_file(p)
                if body:
                    sym_chunks.append(body)
        if known_files:
            # Include any internal headers explicitly referenced in the description.
            for m in _BACKTICK_CODE_RE.finditer(desc_text):
                for sm in _RFL_INTERNAL_SYM_RE.finditer(m.group(1)):
                    ident = sm.group(1)
                    cand = f"include/rfl/internal/{ident}.hpp"
                    if cand in known_files:
                        body = _read_head_file(cand)
                        if body:
                            sym_chunks.append(body)
        # Only run symbol check when the PR diff is non-empty and we can grep the whole repo tree
        # via `git grep` to prevent false positives on untouched helper headers.
        findings.extend(
            audit_description_text(
                desc_text,
                pr_label=pr_label,
                diff_files=diff_files,
                known_repo_files=known_files,
                known_symbols_blob=None,
                fork_repo=fork_repo,
                upstream_repo=upstream_repo,
            )
        )
        # Accurate repo-wide `git grep` check for `rfl::internal::<ident>` cited in description.
        prose_only = _strip_fenced_blocks(_DETAILS_BLOCK_RE.sub("", desc_text))
        seen_syms: set[str] = set()
        for m in _BACKTICK_CODE_RE.finditer(prose_only):
            for sm in _RFL_INTERNAL_SYM_RE.finditer(m.group(1)):
                ident = sm.group(1)
                if ident in seen_syms:
                    continue
                seen_syms.add(ident)
                gp = _run_git_ro(gdir, ["grep", "-q", "-w", ident, head_ref, "--", "include/", "src/"])
                if gp.returncode != 0:
                    findings.append(
                        AuditFinding(
                            severity="error",
                            pr_label=pr_label,
                            code="MISSING_SYMBOL_REF",
                            message=(
                                f"Description cites `rfl::internal::{ident}`, which does not exist "
                                f"under `include/` or `src/` at `{head_ref}`."
                            ),
                        )
                    )

    return findings


def extract_compilable_cpp_snippets(desc_text: str) -> list[tuple[int, str]]:
    """Extract fenced C++ blocks from a PR description that look like real code (not pseudocode).

    A block is selected for compile-checking if:
      - language is cpp/c++/cc/cxx, AND
      - it is NOT comment-only, AND
      - it contains either `// compile-check` OR `#include` OR (`int main` / complete struct/func).
    Blocks containing `...` ellipsis placeholders (not C++ variadic packs like `Ts...` or `catch (...)`)
    are skipped unless explicitly tagged `// compile-check`.
    """
    selected: list[tuple[int, str]] = []
    human_only = _DETAILS_BLOCK_RE.sub("", desc_text)
    for start_line, lang, body in _iter_fenced_blocks(human_only):
        if lang not in _SNIPPET_CPP_LANGS:
            continue
        non_empty = [ln for ln in body.splitlines() if ln.strip()]
        if not non_empty or all(_is_comment_line(ln, lang) for ln in non_empty):
            continue
        explicit = "// compile-check" in body
        if not explicit:
            # Skip illustrative pseudo-snippets with `// ...` or bare `...;`
            if re.search(r"(?://\s*\.\.\.|^\s*\.\.\.\s*$|\{\s*\.\.\.\s*\})", body, re.MULTILINE):
                continue
            has_include = "#include" in body
            has_main = bool(re.search(r"\bint\s+main\s*\(", body))
            if not (has_include or has_main):
                continue
        selected.append((start_line, body))
    return selected


def compile_check_description_snippets(
    desc_text: str,
    repo_dir: Path,
    cxx: str,
    *,
    pr_label: str,
    std: str = "c++20",
    env: dict[str, str] | None = None,
    is_msvc: bool = False,
) -> tuple[list[AuditFinding], int]:
    """Syntax-check compilable fenced C++ snippets from a PR description against `repo_dir`.

    Returns `(findings, checked_snippet_count)`.
    """
    snippets = extract_compilable_cpp_snippets(desc_text)
    if not snippets:
        return [], 0

    inc_rfl = repo_dir / "include"
    inc_tp = repo_dir / "include" / "rfl" / "thirdparty"
    findings: list[AuditFinding] = []

    with tempfile.TemporaryDirectory(prefix="rfl-snippet-chk-") as tmp:
        tmp_dir = Path(tmp)
        for idx, (start_line, body) in enumerate(snippets):
            src_lines: list[str] = []
            if "#include" not in body:
                src_lines.append("#include <rfl.hpp>")
                src_lines.append("#include <rfl/json.hpp>")
            has_top_level_decl = bool(
                re.search(
                    r"^\s*(?:struct|class|enum|template|using|namespace|int\s+main|void\s+\w+|auto\s+\w+\s*\()",
                    body,
                    re.MULTILINE,
                )
            )
            if has_top_level_decl:
                src_lines.append(body)
            else:
                src_lines.append("void __rfl_snippet_check__() {")
                src_lines.append(body)
                src_lines.append("}")
            tu_path = tmp_dir / f"snippet_{idx}.cpp"
            tu_path.write_text("\n".join(src_lines) + "\n", encoding="utf-8")

            if is_msvc:
                std_flag = "/std:c++latest" if std == "c++23" else "/std:c++20"
                cmd = [
                    cxx,
                    "/nologo",
                    "/Zs",
                    "/EHsc",
                    std_flag,
                    f"/I{inc_rfl}",
                    f"/I{inc_tp}",
                    str(tu_path),
                ]
            else:
                cmd = [
                    cxx,
                    f"-std={std}",
                    "-fsyntax-only",
                    f"-I{inc_rfl}",
                    f"-I{inc_tp}",
                    str(tu_path),
                ]
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=env,
                timeout=60,
                check=False,
            )
            if proc.returncode != 0:
                tail = "\n".join((proc.stderr or proc.stdout).strip().splitlines()[:8])
                findings.append(
                    AuditFinding(
                        severity="error",
                        pr_label=pr_label,
                        code="SNIPPET_COMPILE_FAILED",
                        location=f"line {start_line}",
                        message=f"Fenced C++ snippet failed syntax check (`{cxx} -std={std}`):\n{tail}",
                    )
                )

    return findings, len(snippets)


def audit_queue_manifest(
    data: dict[str, Any],
    git_dir: Path | str,
    queue_dir: Path | str,
    *,
    pr_numbers: list[int] | None = None,
    check_merge_conflicts: bool = True,
) -> list[AuditFinding]:
    """Run `audit_git_pr` across queued items in `queue/upstream-queue.json`."""
    pr_meta = data.get("pr") or {}
    base_ref = str(pr_meta.get("base") or "origin/main")
    fork_repo = str(pr_meta.get("repo") or "clockblocker/reflect-cpp")
    upstream_repo = str(pr_meta.get("upstream_repo") or "munich-data-engineering/reflect-cpp")
    qdir = Path(queue_dir)
    gdir = Path(git_dir)

    pr_filter = set(pr_numbers) if pr_numbers else None
    items = data.get("items") or []
    by_fork_pr = {
        it["fork_pr"]: it for it in items if isinstance(it, dict) and isinstance(it.get("fork_pr"), int)
    }

    findings: list[AuditFinding] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        fork_pr = item.get("fork_pr")
        if pr_filter is not None and fork_pr not in pr_filter:
            continue
        label = f"#{fork_pr}" if isinstance(fork_pr, int) else str(item.get("commit", "?"))
        branch = item.get("branch")
        if isinstance(branch, str) and branch.strip():
            # Prefer origin/<branch> if present, else <branch>.
            head_ref = f"origin/{branch}"
            if _run_git_ro(gdir, ["rev-parse", "--verify", "--quiet", head_ref]).returncode != 0:
                head_ref = branch
        else:
            head_ref = str(item.get("full_sha") or item.get("commit") or "")
        if not head_ref:
            continue

        # Stacked PRs diff against their parent branch (if any), while merge-tree still checks base.
        item_base = base_ref
        parent_pr = item.get("parent")
        if isinstance(parent_pr, int) and parent_pr in by_fork_pr:
            par_branch = by_fork_pr[parent_pr].get("branch")
            if isinstance(par_branch, str) and par_branch.strip():
                cand_base = f"origin/{par_branch}"
                if _run_git_ro(gdir, ["rev-parse", "--verify", "--quiet", cand_base]).returncode == 0:
                    item_base = cand_base
                elif _run_git_ro(gdir, ["rev-parse", "--verify", "--quiet", par_branch]).returncode == 0:
                    item_base = par_branch

        desc_path = (
            qdir / "descriptions" / f"pr-{fork_pr}.md"
            if isinstance(fork_pr, int)
            else qdir / "descriptions" / f"{item.get('commit', '')}.md"
        )
        desc_text = desc_path.read_text(encoding="utf-8") if desc_path.is_file() else None

        findings.extend(
            audit_git_pr(
                gdir,
                item_base,
                head_ref,
                pr_label=label,
                desc_text=desc_text,
                expected_prod_loc=item.get("prod_loc") if isinstance(item.get("prod_loc"), str) else None,
                expected_files=item.get("files") if isinstance(item.get("files"), int) else None,
                check_merge_conflict=check_merge_conflicts,
                fork_repo=fork_repo,
                upstream_repo=upstream_repo,
            )
        )
    return findings


def format_audit_findings(findings: list[AuditFinding]) -> str:
    """Format audit findings as a concise, grouped terminal summary."""
    if not findings:
        return "OK: 0 audit findings."
    errors = [f for f in findings if f.severity == "error"]
    warnings = [f for f in findings if f.severity != "error"]
    lines = [f"Audit findings: {len(errors)} error(s), {len(warnings)} warning(s)"]
    for f in findings:
        loc = f" ({f.location})" if f.location else ""
        tag = "ERR " if f.severity == "error" else "WARN"
        lines.append(f"  [{tag}] {f.pr_label} {f.code}{loc}: {f.message}")
    return "\n".join(lines)
