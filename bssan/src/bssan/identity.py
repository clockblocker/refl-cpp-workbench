"""Cross-stage family identity matching across frontend, optimizer, and ELF."""

from __future__ import annotations

import re
from collections import defaultdict
from typing import Any

# Itanium ABI / runtime prefixes that must never be stripped as return types.
_SPECIAL_SYMBOL_PREFIXES: tuple[str, ...] = (
    "vtable for ",
    "VTT for ",
    "typeinfo for ",
    "typeinfo name for ",
    "guard variable for ",
    "construction vtable for ",
    "non-virtual thunk to ",
    "virtual thunk to ",
    "covariant return thunk to ",
    "reference temporary for ",
    "transaction clone for ",
    "TLS init function for ",
    "TLS wrapper function for ",
    "global constructors keyed to ",
    "global destructors keyed to ",
    "local static guard for ",
)

# Closure markers emitted by Clang -ftime-trace (after strip_template_args or raw),
# llvm-cxxfilt, GNU c++filt, and MSVC.
_CLOSURE_MARKER_RE = re.compile(
    r"::(?:"
    r"'lambda\d*'"
    r"|\{lambda[^}]*\}"
    r"|<lambda_\d+>"
    r"|\((?:\.\.\.|lambda[^)]*|unnamed[^)]*)\)::operator\("
    r")"
)

_INLINE_STD_NS_RE = re.compile(r"\bstd::(?:__cxx11|__1)::")
_OPERATOR_CALL_EMPTY_RE = re.compile(r"((?:^|::)operator)\s*\(\)")
_TRAILING_NOEXCEPT_RE = re.compile(r"\s+noexcept(?:\([^)]*\))?$")
_TRAILING_CV_RE = re.compile(
    r"(?:\s+(?:const|volatile|restrict|__restrict|override|final))+$"
)
_TRAILING_REF_RE = re.compile(r"\s*&&?$")
_ENDS_WITH_OPERATOR_RE = re.compile(r"(?:^|::)operator$")
_PLACEHOLDER_NAMES: frozenset[str] = frozenset({"", "<...>", "(...)"})


def is_closure_family(name: str) -> bool:
    """Return True if *name* denotes a lambda/closure operator() family."""
    return bool(_CLOSURE_MARKER_RE.search(name))


def _split_top_level_tokens(text: str) -> list[str]:
    """Split *text* on whitespace outside balanced <...>, (...), [...], {...}."""
    tokens: list[str] = []
    cur: list[str] = []
    angle = 0
    paren = 0
    bracket = 0
    brace = 0
    for ch in text:
        if ch == "(":
            paren += 1
        elif ch == ")" and paren > 0:
            paren -= 1
        elif ch == "[":
            bracket += 1
        elif ch == "]" and bracket > 0:
            bracket -= 1
        elif ch == "{":
            brace += 1
        elif ch == "}" and brace > 0:
            brace -= 1
        elif paren == 0 and bracket == 0 and brace == 0:
            if ch == "<":
                angle += 1
            elif ch == ">" and angle > 0:
                angle -= 1
        if ch.isspace() and angle == 0 and paren == 0 and bracket == 0 and brace == 0:
            if cur:
                tokens.append("".join(cur))
                cur = []
        else:
            cur.append(ch)
    if cur:
        tokens.append("".join(cur))
    return tokens


def _strip_trailing_qualifiers(text: str) -> str:
    s = text.strip()
    while True:
        prev = s
        s = _TRAILING_NOEXCEPT_RE.sub("", s).strip()
        s = _TRAILING_CV_RE.sub("", s).strip()
        if not s.endswith(("operator&", "operator&&")):
            s = _TRAILING_REF_RE.sub("", s).strip()
        if s == prev:
            break
    return s


def _strip_one_trailing_paren_group(text: str) -> tuple[str, bool]:
    """Strip a single trailing parameter list `(...)`, preserving `operator(...)`."""
    s = text.strip()
    if not s.endswith(")"):
        return s, False
    depth = 0
    open_idx = -1
    for idx in range(len(s) - 1, -1, -1):
        ch = s[idx]
        if ch == ")":
            depth += 1
        elif ch == "(":
            depth -= 1
            if depth == 0:
                open_idx = idx
                break
    if open_idx <= 0:
        return s, False
    prefix = s[:open_idx].rstrip()
    if _ENDS_WITH_OPERATOR_RE.search(prefix):
        return s, False
    return prefix, True


def normalize_family_name(
    name: str, *, allow_return_type: bool | None = None
) -> str:
    """Conservatively normalize a non-closure C++ family name for comparison.

    Removes trailing function parameter lists, cv/ref/noexcept qualifiers,
    trailing return types, leading return types on function signatures, and
    standard-library ABI inline namespaces (`std::__cxx11::`, `std::__1::`),
    while preserving user/library namespaces and template argument markers.
    """
    s = name.strip()
    if not s or s in _PLACEHOLDER_NAMES or s.startswith(".") or s.startswith("DW."):
        return s
    if s.startswith(_SPECIAL_SYMBOL_PREFIXES):
        return s

    if " -> " in s:
        s = s.partition(" -> ")[0]
    s = _strip_trailing_qualifiers(s)
    s, had_params = _strip_one_trailing_paren_group(s)
    s = _OPERATOR_CALL_EMPTY_RE.sub(r"\1(...)", s)

    strip_ret = had_params if allow_return_type is None else allow_return_type
    if strip_ret:
        tokens = _split_top_level_tokens(s)
        if tokens:
            op_idx: int | None = None
            for idx, tok in enumerate(tokens):
                if (
                    tok == "operator"
                    or tok.endswith("::operator")
                    or tok == 'operator""'
                    or tok.endswith('::operator""')
                ):
                    op_idx = idx
                    break
            if op_idx is not None:
                core = " ".join(tokens[op_idx:])
                core = _OPERATOR_CALL_EMPTY_RE.sub(r"\1(...)", core)
            else:
                core = tokens[-1].lstrip("*&")
            s = core

    return _INLINE_STD_NS_RE.sub("std::", s)


def _is_normalizable(name: str) -> bool:
    s = name.strip()
    return bool(s) and s not in _PLACEHOLDER_NAMES


def _resolve_closure_parent(
    name: str,
    fe_by_norm: dict[str, list[tuple[str, str]]],
) -> str | None:
    """Return the unique frontend parent's actual full_family for a nested lambda."""
    m = _CLOSURE_MARKER_RE.search(name)
    if not m:
        return None
    prefix = name[: m.start()].strip()
    if not prefix:
        return None

    is_frontend_closure = m.group(0).startswith("::(")
    had_paren_prefix = prefix.endswith(")")
    norm_prefix = normalize_family_name(
        prefix, allow_return_type=not is_frontend_closure
    )
    if not _is_normalizable(norm_prefix):
        return None

    direct = list(fe_by_norm.get(norm_prefix, ()))
    templated = (
        list(fe_by_norm.get(f"{norm_prefix}<...>", ()))
        if (had_paren_prefix and not norm_prefix.endswith("<...>"))
        else []
    )

    if is_frontend_closure:
        # Clang -ftime-trace elides `<...>` on enclosing template functions inside
        # lambda names (`fn(...)::(...)::operator(...)`), so both `fn` and `fn<...>`
        # are equally plausible; require uniqueness across both.
        candidates = list(dict.fromkeys(direct + templated))
    else:
        # Demangled backend symbols keep `<...>` on enclosing template functions.
        # Prefer the direct match; fall back to `<...>` only if no direct match exists.
        candidates = direct if direct else templated

    if len(candidates) != 1:
        return None
    parent_name = candidates[0][1]
    if parent_name == name:
        return None
    return parent_name


def _key(name: str) -> str:
    # Keep lambda IDs intact. Only identical closures may share measurements.
    return name if is_closure_family(name) else normalize_family_name(name)


def _compatible_signatures(key: str, names: list[str]) -> bool:
    """A missing signature is fine. Two different explicit ones are evidence of a collision."""
    signatures = set()
    for name in names:
        spelling = _OPERATOR_CALL_EMPTY_RE.sub(r"\1(...)", name)
        spelling = _INLINE_STD_NS_RE.sub("std::", spelling)
        if spelling == key:
            continue
        if spelling.startswith("auto ") and " -> " in spelling:
            fn, _, result = spelling[5:].partition(" -> ")
            spelling = result + " " + fn
        spelling = _TRAILING_NOEXCEPT_RE.sub("", spelling)
        spelling = re.sub(r"\bconst (\w+)(?=[&*,)])", r"\1 const", spelling)
        signatures.add(spelling)
    if len(signatures) < 2:
        return True
    # Demanglers differ on whether they include the return type.
    if len(signatures) == 2:
        short, long = sorted(signatures, key=len)
        return short.startswith(key + "(") and long.endswith(" " + short)
    return False


def match_families(
    frontend: set[tuple[str, str]],
    optimizer: set[str],
    elf: set[str],
) -> list[dict[str, Any]]:
    """Partition identities by qualified name and require unique stage matches.

    Count candidates before pairing anything. Removing an exact match first
    could turn the last two unrelated overloads into a spurious unique match.
    """
    front = defaultdict(list)
    opt = defaultdict(list)
    symbols = defaultdict(list)
    for identity in sorted(frontend):
        front[_key(identity[1])].append(identity)
    for name in sorted(optimizer):
        opt[_key(name)].append(name)
    for name in sorted(elf):
        symbols[_key(name)].append(name)

    groups = []

    def add(fe, opt_name, symbol_name, ambiguous=False):
        names = [name for name in (fe and fe[1], opt_name, symbol_name) if name]
        if ambiguous:
            match = "ambiguous"
        elif len(names) == 1:
            match = "unmatched"
        else:
            match = "exact" if len(set(names)) == 1 else "normalized"
        groups.append({
            "frontend": fe, "optimizer": opt_name, "elf": symbol_name, "match": match,
            "related_to": _resolve_closure_parent(names[0], front),
        })

    for key in sorted(front.keys() | opt.keys() | symbols.keys()):
        fe, opts, syms = front.get(key, []), opt.get(key, []), symbols.get(key, [])
        if not opts and not syms:
            for identity in fe:
                add(identity, None, None)
            continue
        if len(opts) <= 1 and len(syms) <= 1 and _compatible_signatures(key, opts + syms):
            backend = [(opts[0] if opts else None, syms[0] if syms else None)]
        else:
            # Even in a collision, exact OptFunction/ELF pairs stand on their own.
            backend = [(name if name in optimizer else None, name if name in elf else None)
                       for name in sorted(set(opts) | set(syms))]

        if len(fe) == len(backend) == 1 and _compatible_signatures(key, [fe[0][1], *opts, *syms]):
            add(fe[0], *backend[0])
            continue
        for identity in fe:
            add(identity, None, None, ambiguous=bool(backend))
        for opt_name, symbol_name in backend:
            ambiguous = bool(fe) or bool(opts and syms and not (opt_name and symbol_name))
            add(None, opt_name, symbol_name, ambiguous)
    return groups
