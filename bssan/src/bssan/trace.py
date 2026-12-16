#!/usr/bin/env python3
"""
BSSan Trace & Pass 3 Profiling Engine (`bssan trace`).

Zero-dependency standalone module with no workbench coupling:
  - Process-group `--timeout` watchdog (`start_new_session=True` + `os.killpg`).
  - Interval-stack `-ftime-trace` analysis (exclusive self-time & non-recursive
    inclusive time across InstantiateClass, InstantiateFunction,
    EvaluateAsConstantExpr, EvaluateAsRValue, EvaluateAsBooleanCondition).
  - Full Clang Frontend + LLVM Backend phase breakdown, batch-demangled
    `OptFunction` symbols & families, `RunPass` LLVM passes, `CodeGen Function`,
    and `Source` parsed headers.
  - `/usr/bin/time -v` (Linux) / `gtime -v` / `/usr/bin/time -l` (macOS) Peak RSS
    & timing capture with clean fallback.
  - Compile presets (`default`, `o3`, `avx2`, `asan-ubsan`, `glt-asan-ubsan`)
    and `--ladder` decomposition (`-O2` -> `+san` -> `+gline+san` -> `+g+san`).
  - Automated Pass 3 smell detectors (`dual-path-instantiation`,
    `std-tuple-recursive-blowup`, `backend-dominated-codegen`,
    `max-cfg-cliff`, `lambda-pack-explosion`).
  - Read-only `git archive` ref export helpers shared across subcommands.
  - Standalone `bssan trace <tu_or_trace_json|->` CLI with `--vs`, `--ladder`,
    `-p/--cdb`, `--timeout`, and `--svg`.
"""

from __future__ import annotations

import argparse
import io
import json
import math
import os
import platform
import re
import shutil
import signal
import subprocess
import sys
import tarfile
import tempfile
import time
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .attribution import attribute_families
from .attribution_report import format_attribution_section
from .families import METRICS, family_values, has_symbol_sizes

SCHEMA_VERSION = 1
DEFAULT_TIMEOUT_S = 120.0

COMPILE_PRESETS: dict[str, list[str]] = {
    "default": [],
    "o3": ["-O3", "-DNDEBUG"],
    "avx2": ["-O2", "-DNDEBUG", "-mavx2"],
    "asan-ubsan": [
        "-O2",
        "-g",
        "-fno-omit-frame-pointer",
        "-fsanitize=address,undefined",
        "-fno-sanitize-recover=all",
    ],
    "glt-asan-ubsan": [
        "-O2",
        "-gline-tables-only",
        "-fno-omit-frame-pointer",
        "-fsanitize=address,undefined",
        "-fno-sanitize-recover=all",
    ],
}

TRACE_LADDER_RUNGS: tuple[tuple[str, list[str]], ...] = (
    ("O2", ["-O2"]),
    (
        "O2+san (no -g)",
        [
            "-O2",
            "-fno-omit-frame-pointer",
            "-fsanitize=address,undefined",
            "-fno-sanitize-recover=all",
        ],
    ),
    (
        "O2+gline+san",
        [
            "-O2",
            "-gline-tables-only",
            "-fno-omit-frame-pointer",
            "-fsanitize=address,undefined",
            "-fno-sanitize-recover=all",
        ],
    ),
    (
        "O2+g+san",
        [
            "-O2",
            "-g",
            "-fno-omit-frame-pointer",
            "-fsanitize=address,undefined",
            "-fno-sanitize-recover=all",
        ],
    ),
)

TRACKED_TRACE_PHASES: tuple[str, ...] = (
    "ExecuteCompiler",
    "Frontend",
    "Backend",
    "Total Source",
    "Total ParseTemplate",
    "Total InstantiateClass",
    "Total InstantiateFunction",
    "Total PerformPendingInstantiations",
    "Total EvaluateAsConstantExpr",
    "Total EvaluateAsRValue",
    "Total EvaluateAsBooleanCondition",
    "Total CodeGen Function",
    "Total DebugType",
    "Total OptModule",
    "OptModule",
    "CodeGenPasses",
    "Total RunPass",
    "Total OptFunction",
)

INTERVAL_STACK_EVENTS: frozenset[str] = frozenset(
    {
        "InstantiateClass",
        "InstantiateFunction",
        "EvaluateAsConstantExpr",
        "EvaluateAsRValue",
        "EvaluateAsBooleanCondition",
    }
)

_FAST_PATH_RE = re.compile(
    r"\b(?:DirectJsonReader|DirectJsonWriter|DirectJsonFastWriter(?:s)?)\b"
)
_FALLBACK_PATH_RE = re.compile(
    r"\b(?:read_yyjson_fallback|write_dom_[A-Za-z0-9_]*fallback|NamedTupleParser|ViewReader)\b"
)
_STD_TUPLE_RE = re.compile(
    r"\bstd::(?:__1::)?(?:_Nth_type|_Tuple_impl|tuple_element|__tuple_impl|__tuple_leaf)\b"
)
_LAMBDA_OP_RE = re.compile(r"::operator\((?:\.\.\.)?\)")
_LAMBDA_HINT_RE = re.compile(r"(?:lambda|unnamed|\(\.\.\.\)::operator\()")


@dataclass
class SubprocessOutcome:
    returncode: int
    stdout: str
    stderr: str
    timed_out: bool = False
    timeout_s: float | None = None
    stdout_bytes: bytes = b""
    stderr_bytes: bytes = b""


def _kill_process_group(proc: subprocess.Popen[Any]) -> None:
    """Terminate an entire process group cleanly so compiler children never orphan."""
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


def run_subprocess_guarded(
    cmd: list[str],
    *,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
    input_text: str | None = None,
    timeout_s: float | None = DEFAULT_TIMEOUT_S,
    binary: bool = False,
) -> SubprocessOutcome:
    """
    Shared process-group-guarded subprocess runner (`start_new_session=True` +
    `os.killpg` on timeout). `timeout_s=0` or `None` disables the timeout.
    """
    eff_timeout = (
        float(timeout_s)
        if (timeout_s is not None and float(timeout_s) > 0.0)
        else None
    )
    popen_kwargs: dict[str, Any] = {
        "cwd": str(cwd) if cwd else None,
        "env": env,
        "stdin": subprocess.PIPE if input_text is not None else subprocess.DEVNULL,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
    }
    if os.name != "nt":
        popen_kwargs["start_new_session"] = True

    proc: subprocess.Popen[bytes] = subprocess.Popen(cmd, **popen_kwargs)
    in_bytes = input_text.encode("utf-8") if input_text is not None else None
    try:
        out_b, err_b = proc.communicate(input=in_bytes, timeout=eff_timeout)
        rc = proc.returncode if proc.returncode is not None else 0
        if binary:
            return SubprocessOutcome(
                returncode=rc,
                stdout="",
                stderr=err_b.decode("utf-8", errors="replace"),
                timed_out=False,
                timeout_s=eff_timeout,
                stdout_bytes=out_b,
                stderr_bytes=err_b,
            )
        return SubprocessOutcome(
            returncode=rc,
            stdout=out_b.decode("utf-8", errors="replace"),
            stderr=err_b.decode("utf-8", errors="replace"),
            timed_out=False,
            timeout_s=eff_timeout,
        )
    except subprocess.TimeoutExpired:
        _kill_process_group(proc)
        try:
            out_b, err_b = proc.communicate(timeout=2.0)
        except subprocess.TimeoutExpired:
            out_b, err_b = b"", b""
        msg = f"TimeoutError: command timed out after {eff_timeout:.1f}s"
        err_txt = err_b.decode("utf-8", errors="replace")
        err_combined = f"{msg}\n{err_txt}".strip() if err_txt.strip() else msg
        return SubprocessOutcome(
            returncode=-1,
            stdout="" if binary else out_b.decode("utf-8", errors="replace"),
            stderr=err_combined,
            timed_out=True,
            timeout_s=eff_timeout,
            stdout_bytes=out_b if binary else b"",
            stderr_bytes=err_b if binary else b"",
        )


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
    """Prefer higher-priority LLVM binutils (e.g. llvm-nm/llvm-cxxfilt) over GNU fallbacks."""
    clang_dir: Path | None = None
    clang_path = shutil.which(clang)
    if clang_path:
        clang_dir = Path(clang_path).resolve().parent
    # Respect `names` priority first so `--cxx g++` still picks llvm-nm / llvm-cxxfilt
    # when available (GNU nm fails to demangle GCC 13 C++20 generic lambda parameter lists).
    for name in names:
        if clang_dir is not None:
            cand = clang_dir / name
            if cand.is_file() and os.access(cand, os.X_OK):
                return str(cand)
        found = shutil.which(name)
        if found:
            return found
    return None


def resolve_preset_flags(preset: str | None, opt: str = "-O2") -> list[str]:
    """Resolve compile preset + optimization flag without duplicate -O flags."""
    key = (preset or "default").strip().lower()
    if key not in COMPILE_PRESETS:
        raise ValueError(
            f"Unknown preset {preset!r}; expected one of: {', '.join(COMPILE_PRESETS)}"
        )
    if key == "default":
        return [opt] if opt else []
    flags = list(COMPILE_PRESETS[key])
    if opt and opt != "-O2":
        flags = [f for f in flags if not f.startswith("-O")]
        flags.insert(0, opt)
    return flags


def normalize_opt_argv(argv: list[str]) -> list[str]:
    """Rewrite `--opt -O3` / `--opt O3` so argparse accepts leading-dash opt flags cleanly."""
    out: list[str] = []
    i = 0
    n = len(argv)
    while i < n:
        tok = argv[i]
        if tok == "--opt" and i + 1 < n:
            val = argv[i + 1]
            if val and not val.startswith("-") and val[0] in ("O", "0", "1", "2", "3", "s", "z", "g"):
                val = f"-{val}" if val.startswith("O") else f"-O{val}"
            out.append(f"--opt={val}")
            i += 2
            continue
        if tok.startswith("--opt=") and len(tok) > 6:
            val = tok[6:]
            if val and not val.startswith("-") and val[0] in ("O", "0", "1", "2", "3", "s", "z", "g"):
                val = f"-{val}" if val.startswith("O") else f"-O{val}"
            out.append(f"--opt={val}")
            i += 1
            continue
        out.append(tok)
        i += 1
    return out


def extract_parse_inst_be_ms(
    trace: dict[str, Any] | None,
) -> tuple[float | None, float | None, float | None]:
    """Return (parse_ms, inst_ms, be_ms) from a parsed trace dict."""
    t_ms = (trace or {}).get("totals_ms") or {}
    parse_ms = t_ms.get("Total Source")
    ic = t_ms.get("Total InstantiateClass")
    ifn = t_ms.get("Total InstantiateFunction")
    inst_ms: float | None = None
    if ic is not None or ifn is not None:
        inst_ms = round(float(ic or 0.0) + float(ifn or 0.0), 1)
    be_ms = t_ms.get("Backend")
    return (
        round(float(parse_ms), 1) if parse_ms is not None else None,
        inst_ms,
        round(float(be_ms), 1) if be_ms is not None else None,
    )


# =============================================================================
# Peak RSS & Subprocess Timing (`/usr/bin/time -v` / macOS `-l`)
# =============================================================================


def find_time_tool() -> tuple[str, str] | None:
    """Return (executable, 'gnu'|'bsd') for Peak RSS measurement, or None."""
    sys_name = platform.system().lower()
    if sys_name == "darwin":
        gtime = shutil.which("gtime")
        if gtime:
            return (gtime, "gnu")
        bsd_time = "/usr/bin/time"
        if os.path.isfile(bsd_time) and os.access(bsd_time, os.X_OK):
            return (bsd_time, "bsd")
        return None
    if os.path.isfile("/usr/bin/time") and os.access("/usr/bin/time", os.X_OK):
        return ("/usr/bin/time", "gnu")
    gtime = shutil.which("gtime")
    if gtime:
        return (gtime, "gnu")
    return None


def _parse_elapsed_hms(raw: str) -> float | None:
    s = raw.strip()
    parts = s.split(":")
    try:
        if len(parts) == 2:
            return int(parts[0]) * 60.0 + float(parts[1])
        if len(parts) == 3:
            return int(parts[0]) * 3600.0 + int(parts[1]) * 60.0 + float(parts[2])
        return float(s)
    except ValueError:
        return None


def parse_time_output(text: str, kind: str = "auto") -> dict[str, float | None]:
    """Parse GNU `/usr/bin/time -v` or BSD `/usr/bin/time -l` metrics."""
    rss_mb: float | None = None
    wall_s: float | None = None
    user_s: float | None = None
    sys_s: float | None = None

    if kind in ("auto", "gnu"):
        m_rss = re.search(r"Maximum resident set size \(kbytes\):\s*(\d+)", text)
        if m_rss:
            rss_mb = round(int(m_rss.group(1)) / 1024.0, 2)
        m_usr = re.search(r"User time \(seconds\):\s*([0-9.]+)", text)
        if m_usr:
            user_s = round(float(m_usr.group(1)), 4)
        m_sys = re.search(r"System time \(seconds\):\s*([0-9.]+)", text)
        if m_sys:
            sys_s = round(float(m_sys.group(1)), 4)
        m_wall = re.search(
            r"Elapsed \(wall clock\) time \([^)]*\):\s*([0-9:.]+)", text
        )
        if m_wall:
            parsed = _parse_elapsed_hms(m_wall.group(1))
            if parsed is not None:
                wall_s = round(parsed, 4)

    if kind in ("auto", "bsd") and rss_mb is None:
        m_bsd_rss = re.search(r"(\d+)\s+maximum resident set size", text)
        if m_bsd_rss:
            rss_mb = round(int(m_bsd_rss.group(1)) / (1024.0 * 1024.0), 2)
        m_bsd_t = re.search(
            r"([0-9.]+)\s+real\s+([0-9.]+)\s+user\s+([0-9.]+)\s+sys", text
        )
        if m_bsd_t:
            wall_s = round(float(m_bsd_t.group(1)), 4)
            user_s = round(float(m_bsd_t.group(2)), 4)
            sys_s = round(float(m_bsd_t.group(3)), 4)

    return {
        "rss_mb": rss_mb,
        "wall_s": wall_s,
        "user_s": user_s,
        "sys_s": sys_s,
    }


def _strip_bsd_time_stderr(stderr: str) -> str:
    """Remove trailing BSD `/usr/bin/time -l` block from stderr so compiler stats stay clean."""
    m = re.search(
        r"\n?\s*[0-9.]+\s+real\s+[0-9.]+\s+user\s+[0-9.]+\s+sys\b.*$",
        stderr,
        re.S,
    )
    return stderr[: m.start()] if m else stderr


def run_timed_subprocess(
    cmd: list[str],
    *,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
    input_text: str | None = None,
    timeout_s: float | None = DEFAULT_TIMEOUT_S,
) -> tuple[SubprocessOutcome, dict[str, Any]]:
    """Run a command capturing wall/user/sys seconds, Peak RSS (MB), and timeout state."""
    time_info = find_time_tool()
    if time_info is None:
        t0 = time.perf_counter()
        proc = run_subprocess_guarded(
            cmd, cwd=cwd, env=env, input_text=input_text, timeout_s=timeout_s
        )
        wall_s = round(time.perf_counter() - t0, 4)
        return proc, {
            "rss_mb": None,
            "wall_s": wall_s,
            "user_s": None,
            "sys_s": None,
            "timed_out": proc.timed_out,
        }

    time_bin, kind = time_info
    if kind == "gnu":
        with tempfile.TemporaryDirectory(prefix="bssan-time-") as tdir:
            stats_file = Path(tdir) / "time.txt"
            wrapped = [time_bin, "-v", "-o", str(stats_file), *cmd]
            t0 = time.perf_counter()
            proc = run_subprocess_guarded(
                wrapped, cwd=cwd, env=env, input_text=input_text, timeout_s=timeout_s
            )
            wall_s = round(time.perf_counter() - t0, 4)
            parsed: dict[str, Any] = {
                "rss_mb": None,
                "wall_s": wall_s,
                "user_s": None,
                "sys_s": None,
                "timed_out": proc.timed_out,
            }
            if stats_file.is_file():
                p_stats = parse_time_output(
                    stats_file.read_text(encoding="utf-8", errors="replace"), kind="gnu"
                )
                parsed.update(p_stats)
                parsed["wall_s"] = wall_s
                parsed["timed_out"] = proc.timed_out
            return proc, parsed

    wrapped = [time_bin, "-l", *cmd]
    t0 = time.perf_counter()
    proc = run_subprocess_guarded(
        wrapped, cwd=cwd, env=env, input_text=input_text, timeout_s=timeout_s
    )
    wall_s = round(time.perf_counter() - t0, 4)
    parsed = dict(parse_time_output(proc.stderr, kind="bsd"))
    parsed["wall_s"] = wall_s
    parsed["timed_out"] = proc.timed_out
    clean_proc = SubprocessOutcome(
        returncode=proc.returncode,
        stdout=proc.stdout,
        stderr=_strip_bsd_time_stderr(proc.stderr),
        timed_out=proc.timed_out,
        timeout_s=proc.timeout_s,
    )
    return clean_proc, parsed


# =============================================================================
# Batch Demangling (`llvm-cxxfilt` / `c++filt`)
# =============================================================================


def demangle_symbols(
    names: list[str], clang: str = "clang++", *, timeout_s: float | None = 15.0
) -> dict[str, str]:
    """Batch-demangle C++ symbols via llvm-cxxfilt or c++filt with graceful fallback."""
    if not names:
        return {}
    unique = list(dict.fromkeys(names))
    tool = find_companion_tool(clang, ("llvm-cxxfilt", "c++filt"))
    if not tool:
        return {n: n for n in unique}

    result: dict[str, str] = {}
    chunk_size = 1000
    for idx in range(0, len(unique), chunk_size):
        chunk = unique[idx : idx + chunk_size]
        sanitized = [n.replace("\n", " ").replace("\r", " ") for n in chunk]
        try:
            proc = run_subprocess_guarded(
                [tool],
                input_text="\n".join(sanitized) + "\n",
                timeout_s=timeout_s,
            )
            if proc.returncode == 0 and not proc.timed_out:
                lines = proc.stdout.splitlines()
                if len(lines) == len(chunk):
                    for orig, dem in zip(chunk, lines):
                        result[orig] = dem
                    continue
        except OSError:
            pass
        for orig in chunk:
            result[orig] = orig
    return result


# =============================================================================
# Upgraded `-ftime-trace` Parser (Interval-Stack + Backend OptFunction/RunPass)
# =============================================================================


def parse_time_trace(
    trace_path: Path,
    top_n: int = 12,
    display_roots: list[Path] | None = None,
    clang: str = "clang++",
    all_families: bool = False,
) -> dict[str, Any]:
    """Parse Clang `-ftime-trace` JSON with interval-stack self/inclusive + LLVM backend profiling."""
    if not trace_path.is_file():
        return {}
    roots = list(display_roots or [])
    data = json.loads(trace_path.read_text(encoding="utf-8", errors="replace"))
    events = data.get("traceEvents") if isinstance(data, dict) else None
    if not isinstance(events, list) or not events:
        return {}

    def _valid_ts_num(v: Any) -> float | None:
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            return None
        try:
            fv = float(v)
        except OverflowError:
            return None
        return fv if math.isfinite(fv) else None

    tracked_set = set(TRACKED_TRACE_PHASES)
    totals_us: dict[str, float] = defaultdict(float)

    tpl_agg: dict[tuple[str, str], list[float]] = {}
    stack_events: list[tuple[float, float, str, str]] = []
    inst_intervals: list[tuple[float, float, str]] = []

    src_spans: list[tuple[float, float, str]] = []
    open_src: dict[tuple[Any, Any, Any], list[tuple[float, str]]] = defaultdict(list)
    src_no_ts: dict[str, list[float]] = {}
    optfn_agg: dict[str, list[float]] = {}
    runpass_agg: dict[str, list[float]] = {}
    codegen_agg: dict[str, list[float]] = {}
    # Track which (kind, family) keys came from raw lambda/closure details
    lambda_fam_keys: set[tuple[str, str]] = set()
    fe_spans: list[tuple[float, float]] = []
    be_spans: list[tuple[float, float]] = []

    def _norm_src_disp(raw_detail: str) -> str:
        return (
            rel_display(Path(raw_detail), roots)
            if os.path.isabs(raw_detail)
            else raw_detail
        )

    for ev in events:
        if not isinstance(ev, dict):
            continue
        ph = ev.get("ph")
        name = ev.get("name")
        if not isinstance(name, str):
            continue

        # Clang 16+/23 emits `Source` header parse spans as async begin/end pairs
        # ("ph": "b" / "ph": "e", and occasionally "B"/"E") instead of "ph": "X".
        if name == "Source" and ph in ("b", "B", "e", "E"):
            ts_f_s = _valid_ts_num(ev.get("ts"))
            if ts_f_s is None:
                continue
            src_key = (ev.get("pid", 0), ev.get("tid", 0), ev.get("id", 0))
            if ph in ("b", "B"):
                ev_args_s = ev.get("args")
                det_s = ev_args_s.get("detail") if isinstance(ev_args_s, dict) else None
                if isinstance(det_s, str) and det_s:
                    open_src[src_key].append((ts_f_s, _norm_src_disp(det_s)))
            else:
                stk = open_src.get(src_key)
                if stk:
                    st_f_s, disp_s = stk.pop()
                    if ts_f_s >= st_f_s:
                        src_spans.append((st_f_s, ts_f_s, disp_s))
            continue

        if ph is not None and ph != "X":
            continue
        dur = ev.get("dur")
        if isinstance(dur, bool) or not isinstance(dur, (int, float)):
            continue
        try:
            dur_f = float(dur)
        except OverflowError:
            continue
        if not math.isfinite(dur_f) or dur_f < 0.0:
            continue

        if name in tracked_set:
            totals_us[name] += dur_f
        if name == "Frontend" and dur_f > 0.0:
            ts_f_p = _valid_ts_num(ev.get("ts"))
            if ts_f_p is not None:
                fe_spans.append((ts_f_p, ts_f_p + dur_f))
        elif name == "Backend" and dur_f > 0.0:
            ts_f_p = _valid_ts_num(ev.get("ts"))
            if ts_f_p is not None:
                be_spans.append((ts_f_p, ts_f_p + dur_f))

        ev_args = ev.get("args")
        detail = ev_args.get("detail") if isinstance(ev_args, dict) else None
        detail_str = detail if isinstance(detail, str) else ""

        if name in INTERVAL_STACK_EVENTS:
            ts_f = _valid_ts_num(ev.get("ts"))
            if ts_f is not None:
                stack_events.append((ts_f, ts_f + dur_f, name, detail_str))
            else:
                stack_events.append((0.0, dur_f, name, detail_str))

            if detail_str and "::operator(" in detail_str and (
                "lambda" in detail_str.lower() or "unnamed" in detail_str.lower()
            ):
                fam_k = strip_template_args(detail_str) or name
                lambda_fam_keys.add((name, fam_k))

            if name in ("InstantiateClass", "InstantiateFunction"):
                label = f"{name}: {detail_str}" if detail_str else name
                if ts_f is not None:
                    inst_intervals.append((ts_f, ts_f + dur_f, label))
                if detail_str:
                    key = (name, detail_str)
                    ent = tpl_agg.get(key)
                    if ent is None:
                        tpl_agg[key] = [1.0, dur_f, dur_f]
                    else:
                        ent[0] += 1.0
                        ent[1] += dur_f
                        if dur_f > ent[2]:
                            ent[2] = dur_f
        elif name == "Source" and detail_str:
            disp = _norm_src_disp(detail_str)
            ts_f_x = _valid_ts_num(ev.get("ts"))
            if ts_f_x is not None:
                src_spans.append((ts_f_x, ts_f_x + dur_f, disp))
            else:
                ent = src_no_ts.get(disp)
                if ent is None:
                    src_no_ts[disp] = [1.0, dur_f, dur_f]
                else:
                    ent[0] += 1.0
                    ent[1] += dur_f
                    ent[2] += dur_f
        elif name == "OptFunction" and detail_str:
            ent = optfn_agg.get(detail_str)
            if ent is None:
                optfn_agg[detail_str] = [1.0, dur_f, dur_f]
            else:
                ent[0] += 1.0
                ent[1] += dur_f
                if dur_f > ent[2]:
                    ent[2] = dur_f
        elif name == "RunPass" and detail_str:
            ent = runpass_agg.get(detail_str)
            if ent is None:
                runpass_agg[detail_str] = [1.0, dur_f, dur_f]
            else:
                ent[0] += 1.0
                ent[1] += dur_f
                if dur_f > ent[2]:
                    ent[2] = dur_f
        elif name == "CodeGen Function" and detail_str:
            ent = codegen_agg.get(detail_str)
            if ent is None:
                codegen_agg[detail_str] = [1.0, dur_f, dur_f]
            else:
                ent[0] += 1.0
                ent[1] += dur_f
                if dur_f > ent[2]:
                    ent[2] = dur_f

    # 1. Exact instantiation nesting depth
    inst_intervals.sort(key=lambda x: (x[0], -x[1]))
    depth_stack: list[tuple[float, str]] = []
    max_depth = 0
    deepest_chain: list[str] = []
    for ts, end, label in inst_intervals:
        while depth_stack and depth_stack[-1][0] <= ts:
            depth_stack.pop()
        depth_stack.append((end, label))
        if len(depth_stack) > max_depth:
            max_depth = len(depth_stack)
            deepest_chain = [lbl for _, lbl in depth_stack]

    # 2. Interval-stack exclusive (self) time + non-recursive inclusive time
    stack_events.sort(key=lambda x: (x[0], -x[1]))
    self_by_fam: dict[tuple[str, str], list[float]] = defaultdict(lambda: [0.0, 0.0])
    outer_by_fam: dict[tuple[str, str], list[float]] = defaultdict(lambda: [0.0, 0.0])
    active_fams: dict[tuple[str, str], int] = defaultdict(int)
    ev_stack: list[list[Any]] = []

    def _pop_frame() -> None:
        pst, pen, pnm, pfam, pcd = ev_stack.pop()
        pdur = max(0.0, pen - pst)
        self_us = max(0.0, pdur - pcd)
        s_ent = self_by_fam[(pnm, pfam)]
        s_ent[0] += 1.0
        s_ent[1] += self_us
        active_fams[(pnm, pfam)] -= 1
        if ev_stack:
            parent_span = max(0.0, ev_stack[-1][1] - ev_stack[-1][0])
            ev_stack[-1][4] = min(parent_span, ev_stack[-1][4] + pdur)

    for st, en, nm, det in stack_events:
        while ev_stack and ev_stack[-1][1] <= st:
            _pop_frame()
        fam = strip_template_args(det) if det else nm
        if not fam:
            fam = nm
        key = (nm, fam)
        if active_fams[key] == 0:
            o_ent = outer_by_fam[key]
            o_ent[0] += 1.0
            o_ent[1] += max(0.0, en - st)
        active_fams[key] += 1
        ev_stack.append([st, en, nm, fam, 0.0])

    while ev_stack:
        _pop_frame()

    # 2b. Interval-stack inclusive + exclusive (self) time for parsed headers (`Source`)
    src_spans.sort(key=lambda x: (x[0], -x[1]))
    src_self: dict[str, list[float]] = defaultdict(lambda: [0.0, 0.0])  # [count, self_us]
    src_incl: dict[str, list[float]] = defaultdict(lambda: [0.0, 0.0])  # [outer_cnt, incl_us]
    active_srcs: dict[str, int] = defaultdict(int)
    src_stack: list[list[Any]] = []

    def _pop_src_frame() -> None:
        pst, pen, pfile, pcd = src_stack.pop()
        pdur = max(0.0, pen - pst)
        self_us = max(0.0, pdur - pcd)
        s_ent = src_self[pfile]
        s_ent[0] += 1.0
        s_ent[1] += self_us
        active_srcs[pfile] -= 1
        if src_stack:
            parent_span = max(0.0, src_stack[-1][1] - src_stack[-1][0])
            src_stack[-1][3] = min(parent_span, src_stack[-1][3] + pdur)

    for st_s, en_s, fdisp in src_spans:
        while src_stack and src_stack[-1][1] <= st_s:
            _pop_src_frame()
        if active_srcs[fdisp] == 0:
            i_ent = src_incl[fdisp]
            i_ent[0] += 1.0
            i_ent[1] += max(0.0, en_s - st_s)
        active_srcs[fdisp] += 1
        src_stack.append([st_s, en_s, fdisp, 0.0])

    while src_stack:
        _pop_src_frame()

    for fdisp, (cnt_nt, incl_nt, self_nt) in src_no_ts.items():
        src_self[fdisp][0] += cnt_nt
        src_self[fdisp][1] += self_nt
        src_incl[fdisp][0] += cnt_nt
        src_incl[fdisp][1] += incl_nt

    src_agg: dict[str, tuple[int, float, float]] = {
        fdisp: (int(src_self[fdisp][0]), src_incl[fdisp][1], src_self[fdisp][1])
        for fdisp in src_self
    }

    # Detect overlapping Frontend/Backend (or nested duplicate phase) spans
    fe_be_overlap = False
    for fs, fe in fe_spans:
        for bs, be in be_spans:
            if min(fe, be) - max(fs, bs) > 1e-3:
                fe_be_overlap = True
                break
        if fe_be_overlap:
            break
    if not fe_be_overlap:
        for span_list in (fe_spans, be_spans):
            if len(span_list) > 1:
                ordered = sorted(span_list)
                for (_, e1), (s2, _) in zip(ordered, ordered[1:]):
                    if e1 - s2 > 1e-3:
                        fe_be_overlap = True
                        break
            if fe_be_overlap:
                break

    def _us_to_ms(us: float) -> float:
        ms = us / 1000.0
        rounded = round(ms, 2)
        if rounded == 0.0 and ms > 0.0:
            r6 = round(ms, 6)
            return r6 if r6 > 0.0 else ms
        return rounded

    totals_ms = {k: _us_to_ms(v) for k, v in totals_us.items()}
    exec_ms = totals_ms.get("ExecuteCompiler", 0.0)
    if exec_ms <= 0.0:
        exec_ms = round(
            totals_ms.get("Frontend", 0.0) + totals_ms.get("Backend", 0.0), 2
        )
    denom_ms = exec_ms if exec_ms > 0.0 else 1.0

    def _pct(ms: float) -> float:
        return round((ms / denom_ms) * 100.0, 2) if exec_ms > 0.0 else 0.0

    phase_breakdown = [
        {"phase": k, "ms": totals_ms[k], "pct": _pct(totals_ms[k])}
        for k in TRACKED_TRACE_PHASES
        if k in totals_ms
    ]

    top_by_time = sorted(tpl_agg.items(), key=lambda kv: kv[1][1], reverse=True)[:top_n]
    top_by_count = sorted(tpl_agg.items(), key=lambda kv: (-kv[1][0], -kv[1][1]))[:top_n]
    top_sources = sorted(src_agg.items(), key=lambda kv: (-kv[1][1], -kv[1][2], kv[0]))[:top_n]
    top_sources_self = sorted(src_agg.items(), key=lambda kv: (-kv[1][2], -kv[1][1], kv[0]))[:top_n]

    # For comparisons and grids, rank after matching both traces. A top-N
    # cutoff on either side would turn a rank change into a missing measurement.
    family_limit = None if all_families else top_n
    top_fam_self = sorted(self_by_fam.items(), key=lambda kv: -kv[1][1])[:family_limit]
    top_fam_incl = sorted(outer_by_fam.items(), key=lambda kv: -kv[1][1])[:family_limit]
    top_fam_count = sorted(
        self_by_fam.items(), key=lambda kv: (-kv[1][0], -kv[1][1])
    )[:top_n]

    # 3. LLVM Backend OptFunction (group symbols after demangling)
    optfn_sorted = sorted(optfn_agg.items(), key=lambda kv: -kv[1][1])
    demangle_pool_n = None if all_families else max(250, top_n)
    optfn_pool = optfn_sorted[:demangle_pool_n]
    dem_map = demangle_symbols([sym for sym, _ in optfn_pool], clang=clang)

    top_opt_functions = []
    for sym, (cnt, tot_us, mx_us) in optfn_sorted[:top_n]:
        ms = round(tot_us / 1000.0, 2)
        dname = dem_map.get(sym, sym)
        top_opt_functions.append(
            {
                "symbol": shorten(sym, 140),
                "demangled": shorten(dname, 140),
                "full_demangled": dname,
                "count": int(cnt),
                "total_ms": ms,
                "max_ms": round(mx_us / 1000.0, 2),
                "pct": _pct(ms),
            }
        )

    optfn_fam_agg: dict[str, list[float]] = defaultdict(lambda: [0.0, 0.0])
    for sym, (cnt, tot_us, _) in optfn_pool:
        dname = dem_map.get(sym, sym)
        fam = strip_template_args(dname) or dname
        optfn_fam_agg[fam][0] += cnt
        optfn_fam_agg[fam][1] += tot_us

    top_opt_function_families = [
        {
            "family": shorten(fam, 130),
            "full_family": fam,
            "count": int(vals[0]),
            "total_ms": _us_to_ms(vals[1]),
            "pct": _pct(vals[1] / 1000.0),
        }
        for fam, vals in sorted(optfn_fam_agg.items(), key=lambda kv: -kv[1][1])[:family_limit]
    ]

    top_run_passes = [
        {
            "name": shorten(pname, 110),
            "full_name": pname,
            "count": int(vals[0]),
            "total_ms": round(vals[1] / 1000.0, 2),
            "max_ms": round(vals[2] / 1000.0, 2),
            "pct": _pct(vals[1] / 1000.0),
        }
        for pname, vals in sorted(runpass_agg.items(), key=lambda kv: -kv[1][1])[:top_n]
    ]

    codegen_sorted = sorted(codegen_agg.items(), key=lambda kv: -kv[1][1])[:top_n]
    cg_mangled = [
        nm for nm, _ in codegen_sorted if nm.startswith("_Z") or nm.startswith("?")
    ]
    cg_dem = demangle_symbols(cg_mangled, clang=clang) if cg_mangled else {}
    top_codegen_functions = [
        {
            "name": shorten(cg_dem.get(nm, nm), 130),
            "count": int(vals[0]),
            "total_ms": round(vals[1] / 1000.0, 2),
            "max_ms": round(vals[2] / 1000.0, 2),
            "pct": _pct(vals[1] / 1000.0),
        }
        for nm, vals in codegen_sorted
    ]

    # 4. Compact smell evidence across ALL families
    fast_ev: list[dict[str, Any]] = []
    fallback_ev: list[dict[str, Any]] = []
    tuple_ev: list[dict[str, Any]] = []
    lambda_ev: list[dict[str, Any]] = []
    for (kind, fam), (cnt, self_us) in self_by_fam.items():
        incl_us = outer_by_fam[(kind, fam)][1]
        entry = {
            "kind": kind,
            "family": shorten(fam, 120),
            "count": int(cnt),
            "self_ms": round(self_us / 1000.0, 2),
            "inclusive_ms": round(incl_us / 1000.0, 2),
        }
        if _FAST_PATH_RE.search(fam):
            fast_ev.append(entry)
        if _FALLBACK_PATH_RE.search(fam):
            fallback_ev.append(entry)
        if _STD_TUPLE_RE.search(fam):
            tuple_ev.append(entry)
        if (kind, fam) in lambda_fam_keys or (
            _LAMBDA_OP_RE.search(fam) and _LAMBDA_HINT_RE.search(fam)
        ):
            lambda_ev.append(entry)

    fast_ev.sort(key=lambda r: -r["self_ms"])
    fallback_ev.sort(key=lambda r: -r["self_ms"])
    tuple_ev.sort(key=lambda r: (-r["count"], -r["self_ms"]))
    lambda_ev.sort(key=lambda r: (-r["count"], -r["self_ms"]))

    return {
        "totals_ms": totals_ms,
        "frontend_backend_overlap": fe_be_overlap,
        "phase_breakdown": phase_breakdown,
        "trace_instantiation_events": len(inst_intervals),
        "max_instantiation_depth": max_depth,
        "deepest_chain": [shorten(x, 120) for x in deepest_chain[:12]],
        "top_templates_by_time": [
            {
                "kind": k,
                "name": shorten(d, 120),
                "full_name": d,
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
        "top_families_by_self_time": [
            {
                "kind": k,
                "family": shorten(f, 120),
                "full_family": f,
                "count": int(v[0]),
                "self_ms": _us_to_ms(v[1]),
                "pct": _pct(v[1] / 1000.0),
            }
            for (k, f), v in top_fam_self
        ],
        "top_families_by_inclusive_time": [
            {
                "kind": k,
                "family": shorten(f, 120),
                "full_family": f,
                "outer_count": int(v[0]),
                "total_count": int(self_by_fam[(k, f)][0]),
                "inclusive_ms": _us_to_ms(v[1]),
                "pct": _pct(v[1] / 1000.0),
            }
            for (k, f), v in top_fam_incl
        ],
        "top_families_by_count": [
            {
                "kind": k,
                "family": shorten(f, 120),
                "count": int(v[0]),
                "self_ms": round(v[1] / 1000.0, 2),
                "inclusive_ms": round(outer_by_fam[(k, f)][1] / 1000.0, 2),
            }
            for (k, f), v in top_fam_count
        ],
        "top_opt_functions": top_opt_functions,
        "top_opt_function_families": top_opt_function_families,
        "top_run_passes": top_run_passes,
        "top_codegen_functions": top_codegen_functions,
        "top_parsed_headers": [
            {
                "file": f,
                "count": int(v[0]),
                "total_ms": _us_to_ms(v[1]),
                "self_ms": _us_to_ms(v[2]),
                "pct": _pct(v[1] / 1000.0),
            }
            for f, v in top_sources
        ],
        "top_parsed_headers_by_self_time": [
            {
                "file": f,
                "count": int(v[0]),
                "self_ms": _us_to_ms(v[2]),
                "total_ms": _us_to_ms(v[1]),
                "pct": _pct(v[2] / 1000.0),
            }
            for f, v in top_sources_self
        ],
        "smell_evidence": {
            "fast_path": fast_ev[:20],
            "fallback_path": fallback_ev[:20],
            "std_tuple": tuple_ev[:20],
            "lambda_closures": lambda_ev[:20],
        },
    }


# =============================================================================
# Pass 3 Automated Smell Detectors
# =============================================================================


def _gather_family_records(trace: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    ev = trace.get("smell_evidence")
    if isinstance(ev, dict) and any(
        ev.get(k)
        for k in ("fast_path", "fallback_path", "std_tuple", "lambda_closures")
    ):
        return {
            "fast_path": list(ev.get("fast_path") or []),
            "fallback_path": list(ev.get("fallback_path") or []),
            "std_tuple": list(ev.get("std_tuple") or []),
            "lambda_closures": list(ev.get("lambda_closures") or []),
        }

    merged: dict[tuple[str, str], dict[str, Any]] = {}

    def _ingest(rows: list[dict[str, Any]], name_key: str) -> None:
        for r in rows:
            kind = str(r.get("kind") or "Instantiate")
            fam = str(r.get(name_key) or "")
            if not fam:
                continue
            k = (kind, fam)
            cur = merged.get(k)
            cnt = int(
                r.get("count") or r.get("total_count") or r.get("outer_count") or 0
            )
            self_ms = float(r.get("self_ms") or 0.0)
            incl_ms = float(r.get("inclusive_ms") or r.get("total_ms") or 0.0)
            if cur is None:
                merged[k] = {
                    "kind": kind,
                    "family": fam,
                    "count": cnt,
                    "self_ms": self_ms,
                    "inclusive_ms": incl_ms,
                }
            else:
                cur["count"] = max(cur["count"], cnt)
                cur["self_ms"] = max(cur["self_ms"], self_ms)
                cur["inclusive_ms"] = max(cur["inclusive_ms"], incl_ms)

    _ingest(trace.get("top_families_by_self_time") or [], "family")
    _ingest(trace.get("top_families_by_inclusive_time") or [], "family")
    _ingest(trace.get("top_families_by_count") or [], "family")
    _ingest(trace.get("top_templates_by_time") or [], "name")
    _ingest(trace.get("top_templates_by_count") or [], "name")

    out: dict[str, list[dict[str, Any]]] = {
        "fast_path": [],
        "fallback_path": [],
        "std_tuple": [],
        "lambda_closures": [],
    }
    for row in merged.values():
        fam = row["family"]
        if _FAST_PATH_RE.search(fam):
            out["fast_path"].append(row)
        if _FALLBACK_PATH_RE.search(fam):
            out["fallback_path"].append(row)
        if _STD_TUPLE_RE.search(fam):
            out["std_tuple"].append(row)
        if _LAMBDA_OP_RE.search(fam):
            out["lambda_closures"].append(row)
    return out


def analyze_pass3_smells(
    trace: dict[str, Any] | None = None,
    obj: dict[str, Any] | None = None,
    ast_stats: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """
    Detect high-signal Pass 3 compile-time smells:
      1. `dual-path-instantiation`
      2. `std-tuple-recursive-blowup`
      3. `backend-dominated-codegen`
      4. `max-cfg-cliff` (`MaxCFG > 500` Sema AST block count, before folding)
      5. `lambda-pack-explosion` (`::operator()` closure family instantiated >50x)
    """
    tr = trace or {}
    ob = obj or {}
    ast = ast_stats or {}
    smells: list[dict[str, Any]] = []

    evidence = _gather_family_records(tr)

    # 1. dual-path-instantiation
    fast_rows = evidence["fast_path"]
    fb_rows = evidence["fallback_path"]
    if fast_rows and fb_rows:
        fb_count = sum(int(r.get("count", 0)) for r in fb_rows)
        fb_self_ms = round(sum(float(r.get("self_ms", 0.0)) for r in fb_rows), 2)
        fb_incl_ms = round(sum(float(r.get("inclusive_ms", 0.0)) for r in fb_rows), 2)
        fast_names = list(dict.fromkeys(r["family"] for r in fast_rows))[:4]
        fb_names = list(dict.fromkeys(r["family"] for r in fb_rows))[:4]
        tax_ms = fb_self_ms if fb_self_ms > 0 else fb_incl_ms
        smells.append(
            {
                "id": "dual-path-instantiation",
                "severity": "warning",
                "summary": (
                    f"TU instantiates both fast-path ({shorten(fast_names[0], 45)}) and "
                    f"DOM fallback ({shorten(fb_names[0], 45)}): {fb_count:,} fallback "
                    f"instantiations ({fb_self_ms:.1f} ms self / {fb_incl_ms:.1f} ms incl)"
                ),
                "details": {
                    "fast_path_families": fast_names,
                    "fallback_families": fb_names,
                    "fallback_count": fb_count,
                    "fallback_self_ms": fb_self_ms,
                    "fallback_inclusive_ms": fb_incl_ms,
                    "fallback_tax_ms": tax_ms,
                },
            }
        )

    # 2. std-tuple-recursive-blowup
    tup_rows = evidence["std_tuple"]
    if tup_rows:
        tup_count = sum(int(r.get("count", 0)) for r in tup_rows)
        tup_self_ms = round(sum(float(r.get("self_ms", 0.0)) for r in tup_rows), 2)
        tup_incl_ms = round(sum(float(r.get("inclusive_ms", 0.0)) for r in tup_rows), 2)
        if tup_count >= 200 or tup_self_ms >= 50.0 or tup_incl_ms >= 100.0:
            top_fams = [r["family"] for r in tup_rows[:4]]
            smells.append(
                {
                    "id": "std-tuple-recursive-blowup",
                    "severity": "warning",
                    "summary": (
                        f"O(N^2) libstdc++ std::tuple recursive instantiation blowup: "
                        f"{tup_count:,} events ({tup_self_ms:.1f} ms self / {tup_incl_ms:.1f} ms incl) "
                        f"across {', '.join(shorten(f, 36) for f in top_fams[:2])}"
                    ),
                    "details": {
                        "count": tup_count,
                        "self_ms": tup_self_ms,
                        "inclusive_ms": tup_incl_ms,
                        "families": top_fams,
                    },
                }
            )

    # 3. backend-dominated-codegen
    totals_ms = tr.get("totals_ms") or {}
    exec_ms = float(totals_ms.get("ExecuteCompiler") or 0.0)
    backend_ms = float(totals_ms.get("Backend") or 0.0)
    backend_pct = round((backend_ms / exec_ms) * 100.0, 1) if exec_ms > 0 else 0.0

    obj_bytes = int(ob.get("obj_bytes") or 0)
    secs = ob.get("sections") or {}
    debug_bytes = int(secs.get(".debug") or 0)
    debug_pct = round((debug_bytes / obj_bytes) * 100.0, 1) if obj_bytes > 0 else 0.0

    reasons: list[str] = []
    if exec_ms > 0 and backend_pct > 60.0:
        reasons.append(
            f"Backend is {backend_pct:.1f}% of ExecuteCompiler ({backend_ms:.1f}/{exec_ms:.1f} ms)"
        )
    if obj_bytes > 10 * 1024 * 1024:
        reasons.append(f".o size is {obj_bytes / (1024 * 1024):.1f} MB (> 10 MB)")
    if debug_bytes >= 1024 * 1024 and debug_pct > 60.0:
        reasons.append(
            f".debug is {debug_pct:.1f}% of .o ({debug_bytes / (1024 * 1024):.1f} MB)"
        )

    if reasons:
        top_opt_fams = tr.get("top_opt_function_families") or []
        top_opt_fns = tr.get("top_opt_functions") or []
        top_passes = tr.get("top_run_passes") or []
        culprit_bits: list[str] = []
        if top_opt_fams:
            f0 = top_opt_fams[0]
            culprit_bits.append(
                f"top OptFunction={shorten(f0['family'], 50)} ({f0['total_ms']:.1f} ms)"
            )
        elif top_opt_fns:
            f0 = top_opt_fns[0]
            culprit_bits.append(
                f"top OptFunction={shorten(f0['demangled'], 50)} ({f0['total_ms']:.1f} ms)"
            )
        if top_passes:
            p0 = top_passes[0]
            culprit_bits.append(f"top RunPass={p0['name']} ({p0['total_ms']:.1f} ms)")
        culprit_note = f"; {', '.join(culprit_bits)}" if culprit_bits else ""
        smells.append(
            {
                "id": "backend-dominated-codegen",
                "severity": "warning",
                "summary": "; ".join(reasons) + culprit_note,
                "details": {
                    "backend_pct": backend_pct,
                    "backend_ms": round(backend_ms, 2),
                    "execute_compiler_ms": round(exec_ms, 2),
                    "obj_bytes": obj_bytes,
                    "debug_bytes": debug_bytes,
                    "debug_pct": debug_pct,
                    "top_opt_functions": top_opt_fns[:5],
                    "top_opt_function_families": top_opt_fams[:5],
                    "top_run_passes": top_passes[:5],
                },
            }
        )

    # 4. max-cfg-cliff (MaxCFG > 500 blocks -> Sema AST CFG upper bound; check BE share to distinguish consteval folds)
    max_cfg = int(ast.get("max_cfg_blocks") or 0)
    if max_cfg > 500:
        be_ctx_bits: list[str] = []
        if exec_ms > 0.0:
            be_ctx_bits.append(f"BE={backend_pct:.0f}%")
        cfg_opt_fns = tr.get("top_opt_functions") or []
        if cfg_opt_fns:
            be_ctx_bits.append(
                f"top OptFn={shorten(cfg_opt_fns[0]['demangled'], 48)} ({cfg_opt_fns[0]['total_ms']:.0f} ms)"
            )
        be_ctx = f"; {', '.join(be_ctx_bits)}" if be_ctx_bits else ""
        smells.append(
            {
                "id": "max-cfg-cliff",
                "severity": "warning",
                "summary": (
                    f"MaxCFG={max_cfg:,} Sema AST blocks (> 500 threshold; includes consteval/if-constexpr "
                    f"folds that may emit 0 IR — verify against BE/OptFunction{be_ctx})"
                ),
                "details": {
                    "max_cfg_blocks": max_cfg,
                    "threshold": 500,
                    "backend_pct": backend_pct if exec_ms > 0.0 else None,
                    "note": "Clang -print-stats reports Sema AST CFG blocks before consteval/constexpr folding",
                },
            }
        )

    # 5. lambda-pack-explosion (::operator() closure family instantiated >50x)
    lam_hot = [r for r in evidence["lambda_closures"] if int(r.get("count", 0)) > 50]
    if lam_hot:
        lam_hot.sort(key=lambda r: (-int(r.get("count", 0)), -float(r.get("self_ms", 0.0))))
        top_lam = lam_hot[0]
        total_lam_cnt = sum(int(r.get("count", 0)) for r in lam_hot)
        total_lam_self = round(sum(float(r.get("self_ms", 0.0)) for r in lam_hot), 2)
        smells.append(
            {
                "id": "lambda-pack-explosion",
                "severity": "warning",
                "summary": (
                    f"Closure ::operator() pack explosion: {len(lam_hot)} family(s) >50x "
                    f"({total_lam_cnt:,}x total, {total_lam_self:.1f} ms self; "
                    f"worst: {top_lam['count']:,}x {shorten(top_lam['family'], 55)})"
                ),
                "details": {
                    "families_over_threshold": len(lam_hot),
                    "total_count": total_lam_cnt,
                    "total_self_ms": total_lam_self,
                    "threshold": 50,
                    "top_families": lam_hot[:5],
                },
            }
        )

    return smells


# =============================================================================
# Generic Read-Only Git Archive Resolution (zero hardcoded repo paths)
# =============================================================================


def find_git_repo_from_cwd(cwd: Path | None = None) -> Path | None:
    """Return the enclosing git repo root from cwd (if any), read-only."""
    start = cwd or Path.cwd()
    try:
        proc = run_subprocess_guarded(
            ["git", "-C", str(start), "rev-parse", "--git-dir"], timeout_s=5.0
        )
        if proc.returncode == 0 and not proc.timed_out and proc.stdout.strip():
            gd = Path(proc.stdout.strip())
            if not gd.is_absolute():
                gd = (start / gd).resolve()
            return gd
    except OSError:
        pass
    return None


def resolve_git_commit(
    ref: str, repo_path: Path, *, timeout_s: float | None = 30.0
) -> str:
    """Resolve a git ref/SHA in a bare or normal repo read-only, returning full SHA."""
    tried = [ref]
    if "/" not in ref:
        tried.extend([f"origin/{ref}", f"upstream/{ref}"])
    git_flag = (
        ["--git-dir", str(repo_path)]
        if (repo_path / "HEAD").is_file() and not (repo_path / ".git").exists()
        else ["-C", str(repo_path)]
    )
    for cand in tried:
        proc = run_subprocess_guarded(
            ["git", *git_flag, "rev-parse", "--verify", f"{cand}^{{commit}}"],
            timeout_s=timeout_s,
        )
        if proc.returncode == 0 and not proc.timed_out and proc.stdout.strip():
            return proc.stdout.strip()
    raise ValueError(f"Could not resolve git ref {ref!r} in {repo_path}")


def export_git_ref_readonly(
    ref: str, repo_path: Path, dest_dir: Path, *, timeout_s: float | None = DEFAULT_TIMEOUT_S
) -> tuple[Path, str]:
    """Export a git ref via `git archive` into dest_dir without touching any worktree."""
    sha = resolve_git_commit(ref, repo_path, timeout_s=min(30.0, timeout_s or 30.0))
    git_flag = (
        ["--git-dir", str(repo_path)]
        if (repo_path / "HEAD").is_file() and not (repo_path / ".git").exists()
        else ["-C", str(repo_path)]
    )
    proc = run_subprocess_guarded(
        ["git", *git_flag, "archive", "--format=tar", sha],
        timeout_s=timeout_s,
        binary=True,
    )
    if proc.timed_out:
        raise RuntimeError(f"git archive timed out for {ref!r} ({sha[:8]}): {proc.stderr}")
    if proc.returncode != 0:
        raise RuntimeError(f"git archive failed for {ref!r} ({sha[:8]}): {proc.stderr.strip()}")
    dest_dir.mkdir(parents=True, exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(proc.stdout_bytes), mode="r:") as tf:
        try:
            tf.extractall(dest_dir, filter="data")
        except TypeError:
            tf.extractall(dest_dir)
    return dest_dir, sha[:12]


def resolve_ref_or_path_readonly(
    spec: str,
    repo_path: Path | None,
    temp_parent: Path,
    slug: str = "ref",
    *,
    timeout_s: float | None = DEFAULT_TIMEOUT_S,
) -> tuple[Path, str, bool]:
    """Resolve a local directory OR git ref (exported read-only via `git archive`)."""
    p = Path(spec)
    if p.exists():
        return p.resolve(), "local", False
    repo = repo_path or find_git_repo_from_cwd()
    if repo is None or not repo.exists():
        raise ValueError(
            f"Path {spec!r} does not exist locally and no git repository found "
            "(pass --repo PATH pointing to a git repository or bare mirror)"
        )
    safe_slug = re.sub(r"[^A-Za-z0-9._-]+", "_", slug)[:32] or "ref"
    dest = temp_parent / f"export-{safe_slug}"
    out_dir, short_sha = export_git_ref_readonly(spec, repo, dest, timeout_s=timeout_s)
    return out_dir, short_sha, True


def detect_include_dirs_for_repo(repo_dir: Path) -> list[Path]:
    """Return standard include directories for a C++ repo (include/ + optional thirdparty)."""
    inc = repo_dir / "include"
    dirs: list[Path] = []
    if inc.is_dir():
        dirs.append(inc.resolve())
        for sub in ("thirdparty", "third_party"):
            cand = inc / sub
            if cand.is_dir():
                dirs.append(cand.resolve())
        try:
            for child in sorted(inc.iterdir()):
                if child.is_dir():
                    tp = child / "thirdparty"
                    if tp.is_dir():
                        dirs.append(tp.resolve())
        except OSError:
            pass
    else:
        dirs.append(repo_dir.resolve())
    return dirs


# =============================================================================
# Standalone `bssan trace` (+ `--ladder`, `trace -`, `-p/--cdb`, `--timeout`)
# =============================================================================


def compile_and_trace_tu(
    tu_path: Path,
    *,
    clang: str = "clang++",
    std: str = "c++20",
    opt: str = "-O2",
    preset: str = "default",
    include_dirs: list[Path] | None = None,
    defines: list[str] | None = None,
    extra_flags: list[str] | None = None,
    granularity: int = 10,
    top_n: int = 15,
    save_trace: Path | None = None,
    display_roots: list[Path] | None = None,
    timeout_s: float | None = DEFAULT_TIMEOUT_S,
    label_override: str | None = None,
    all_families: bool = False,
) -> dict[str, Any]:
    """Compile a single TU with -print-stats, -ftime-trace, Peak RSS, and ELF inspection."""
    from .core import inspect_object_symbols, parse_clang_print_stats

    tu_abs = tu_path.resolve()
    roots = list(display_roots or [])
    if tu_abs.parent not in roots:
        roots.append(tu_abs.parent)
    roots.append(Path.cwd().resolve())

    preset_flags = resolve_preset_flags(preset, opt)
    inc_flags = [f"-I{tu_abs.parent}"]
    for inc in include_dirs or []:
        rinc = inc.resolve()
        if rinc != tu_abs.parent:
            inc_flags.append(f"-I{rinc}")
    def_flags = [f"-D{d}" for d in (defines or [])]

    with tempfile.TemporaryDirectory(prefix="bssan-trace-") as tdir:
        tmp = Path(tdir)
        obj_path = tmp / "out.o"
        trace_path = save_trace.resolve() if save_trace else (tmp / "trace.json")
        if save_trace:
            trace_path.parent.mkdir(parents=True, exist_ok=True)

        cmd = [
            clang,
            *preset_flags,
            f"-std={std}",
            *inc_flags,
            *def_flags,
            *(extra_flags or []),
            "-Xclang",
            "-print-stats",
            f"-ftime-trace={trace_path}",
            f"-ftime-trace-granularity={granularity}",
            "-c",
            str(tu_abs),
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
                "schema_version": SCHEMA_VERSION,
                "tool": "bssan",
                "subcommand": "trace",
                "mode": "tu",
                "input": label_override or str(tu_abs),
                "label": label_override or tu_abs.name,
                "ok": False,
                "timed_out": proc.timed_out,
                "error": "\n".join((err_lines or proc.stderr.splitlines())[:12]),
                "cmd": cmd,
                "timing": timing,
                "ast_stats": {},
                "trace": {},
                "object": {},
                "smells": [],
            }

        ast_stats = parse_clang_print_stats(proc.stderr)
        trace = parse_time_trace(
            trace_path, top_n=top_n, display_roots=roots, clang=clang, all_families=all_families
        )
        obj = inspect_object_symbols(
            obj_path, clang, top_n=min(top_n, 10), timeout_s=timeout_s, all_families=all_families
        )
        smells = analyze_pass3_smells(trace=trace, obj=obj, ast_stats=ast_stats)
        return {
            "schema_version": SCHEMA_VERSION,
            "tool": "bssan",
            "subcommand": "trace",
            "mode": "tu",
            "input": label_override or str(tu_abs),
            "label": label_override or rel_display(tu_abs, roots),
            "ok": True,
            "timed_out": False,
            "error": "",
            "saved_trace": str(trace_path) if save_trace else None,
            "preset": preset,
            "granularity_us": granularity,
            "timing": timing,
            "ast_stats": ast_stats,
            "trace": trace,
            "object": obj,
            "smells": smells,
        }


def run_trace_ladder(
    tu_path: Path,
    *,
    clang: str = "clang++",
    std: str = "c++20",
    include_dirs: list[Path] | None = None,
    defines: list[str] | None = None,
    extra_flags: list[str] | None = None,
    granularity: int = 25,
    top_n: int = 10,
    display_roots: list[Path] | None = None,
    timeout_s: float | None = DEFAULT_TIMEOUT_S,
    label_override: str | None = None,
) -> dict[str, Any]:
    """
    Run the 4-rung compile decomposition ladder:
      -O2 -> -O2 + ASan/UBSan (no -g) -> -O2 + -gline-tables-only + ASan/UBSan -> -O2 + -g + ASan/UBSan
    """
    rungs_out: list[dict[str, Any]] = []
    base_wall: float | None = None
    base_rss: float | None = None
    base_obj: int | None = None

    for rung_name, rung_flags in TRACE_LADDER_RUNGS:
        res = compile_and_trace_tu(
            tu_path,
            clang=clang,
            std=std,
            opt="",
            preset="default",
            include_dirs=include_dirs,
            defines=defines,
            extra_flags=[*rung_flags, *(extra_flags or [])],
            granularity=granularity,
            top_n=top_n,
            display_roots=display_roots,
            timeout_s=timeout_s,
            label_override=label_override,
        )
        timing = res.get("timing") or {}
        obj = res.get("object") or {}
        secs = obj.get("sections") or {}
        tr = res.get("trace") or {}
        totals = tr.get("totals_ms") or {}
        parse_ms, inst_ms, be_ms = extract_parse_inst_be_ms(tr)

        wall_s = timing.get("wall_s")
        rss_mb = timing.get("rss_mb")
        obj_b = obj.get("obj_bytes")
        if base_wall is None and res.get("ok"):
            base_wall = wall_s
            base_rss = rss_mb
            base_obj = obj_b

        rungs_out.append(
            {
                "rung": rung_name,
                "flags": list(rung_flags),
                "ok": bool(res.get("ok")),
                "timed_out": bool(res.get("timed_out")),
                "error": res.get("error", ""),
                "wall_s": wall_s,
                "delta_wall_pct": _pct_delta(base_wall, wall_s) if base_wall else None,
                "rss_mb": rss_mb,
                "delta_rss_pct": _pct_delta(base_rss, rss_mb) if base_rss else None,
                "obj_bytes": obj_b,
                "delta_obj_pct": _pct_delta(base_obj, obj_b) if base_obj else None,
                "text_bytes": secs.get(".text"),
                "debug_bytes": secs.get(".debug"),
                "fe_ms": totals.get("Frontend"),
                "be_ms": be_ms,
                "parse_ms": parse_ms,
                "inst_ms": inst_ms,
                "smells": [s["id"] for s in (res.get("smells") or [])],
            }
        )

    return {
        "schema_version": SCHEMA_VERSION,
        "tool": "bssan",
        "subcommand": "trace",
        "mode": "ladder",
        "input": label_override or str(tu_path.resolve()),
        "label": label_override or tu_path.name,
        "ok": all(r["ok"] for r in rungs_out),
        "rungs": rungs_out,
    }


def format_trace_ladder_report(
    ladder: dict[str, Any],
    *,
    markdown: bool = False,
    colors: Colors | None = None,
) -> str:
    c = colors or Colors(False)
    rungs = ladder.get("rungs") or []
    lines: list[str] = []

    ladder_note = (
        "*Inst sums Total InstantiateClass + Total InstantiateFunction (overlapping when nested, "
        "may exceed FE ms); Wall/RSS include -ftime-trace overhead."
    )
    if markdown:
        lines = [
            f"## BSSan Trace Ladder: `{ladder.get('label', 'tu')}`",
            "",
            "| Rung | Wall | Δ Wall | Peak RSS | .o | .debug | Parse ms | Inst ms* | FE ms | BE ms |",
            "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
        for idx, r in enumerate(rungs):
            if not r["ok"]:
                st = "TIMEOUT" if r.get("timed_out") else "FAIL"
                lines.append(f"| `{r['rung']}` | {st} | - | - | - | - | - | - | - | - |")
                continue
            dw = "base" if idx == 0 else (f"{r['delta_wall_pct']:+.1f}%" if r.get("delta_wall_pct") is not None else "-")
            rss_s = f"{r['rss_mb']:.0f} MB" if r.get("rss_mb") is not None else "-"
            p_s = f"{r['parse_ms']:.0f}" if r.get("parse_ms") is not None else "-"
            i_s = f"{r['inst_ms']:.0f}" if r.get("inst_ms") is not None else "-"
            fe_s = f"{r['fe_ms']:.0f}" if r.get("fe_ms") is not None else "-"
            be_s = f"{r['be_ms']:.0f}" if r.get("be_ms") is not None else "-"
            lines.append(
                f"| `{r['rung']}` | {r['wall_s']:.2f}s | {dw} | {rss_s} | "
                f"{fmt_kb(r.get('obj_bytes'))} | {fmt_kb(r.get('debug_bytes'))} | "
                f"{p_s} | {i_s} | {fe_s} | {be_s} |"
            )
        lines.append("")
        lines.append(f"_{ladder_note}_")
        lines.append("")
        return "\n".join(lines) + "\n"

    lines.append(c.bold(f"=== BSSan Trace Ladder: {ladder.get('label', 'tu')} ==="))
    lines.append(
        f"  {'Rung':<18} {'Wall':>7} {'ΔWall':>8} {'RSS':>9} {'.o':>10} {'.debug':>10} "
        f"{'Parse':>8} {'Inst*':>8} {'FE ms':>8} {'BE ms':>8}"
    )
    lines.append(
        f"  {'-'*18} {'-'*7} {'-'*8} {'-'*9} {'-'*10} {'-'*10} {'-'*8} {'-'*8} {'-'*8} {'-'*8}"
    )
    for idx, r in enumerate(rungs):
        if not r["ok"]:
            st = "TIMEOUT" if r.get("timed_out") else "FAIL"
            lines.append(f"  {r['rung']:<18} {c.red(st)}  {c.dim(shorten(r.get('error', ''), 65))}")
            continue
        dw_raw = "base" if idx == 0 else (f"{r['delta_wall_pct']:+.1f}%" if r.get("delta_wall_pct") is not None else "-")
        dw_col = c.dim(dw_raw) if idx == 0 else (c.red(dw_raw) if (r.get("delta_wall_pct") or 0) > 5 else c.yellow(dw_raw))
        rss_s = f"{r['rss_mb']:.0f} MB" if r.get("rss_mb") is not None else "-"
        p_s = f"{r['parse_ms']:.0f}" if r.get("parse_ms") is not None else "-"
        i_s = f"{r['inst_ms']:.0f}" if r.get("inst_ms") is not None else "-"
        fe_s = f"{r['fe_ms']:.0f}" if r.get("fe_ms") is not None else "-"
        be_s = f"{r['be_ms']:.0f}" if r.get("be_ms") is not None else "-"
        lines.append(
            f"  {r['rung']:<18} {r['wall_s']:>6.2f}s {' ' * max(0, 8 - len(dw_raw))}{dw_col} "
            f"{rss_s:>9} {fmt_kb(r.get('obj_bytes')):>10} {fmt_kb(r.get('debug_bytes')):>10} "
            f"{p_s:>8} {i_s:>8} {fe_s:>8} {be_s:>8}"
        )
    lines.append(f"  {c.dim(ladder_note)}")
    lines.append("")
    return "\n".join(lines)


def analyze_trace_json(
    trace_path: Path,
    *,
    clang: str = "clang++",
    top_n: int = 15,
    display_roots: list[Path] | None = None,
    all_families: bool = False,
) -> dict[str, Any]:
    """Directly analyze an existing Clang `-ftime-trace` JSON file."""
    tp = trace_path.resolve()
    trace = parse_time_trace(
        tp, top_n=top_n, display_roots=display_roots, clang=clang, all_families=all_families
    )
    smells = analyze_pass3_smells(trace=trace)
    return {
        "schema_version": SCHEMA_VERSION,
        "tool": "bssan",
        "subcommand": "trace",
        "mode": "trace_json",
        "input": str(tp),
        "label": tp.name,
        "ok": bool(trace),
        "timed_out": False,
        "error": "" if trace else f"Expected a Clang JSON trace with non-empty traceEvents: {tp}",
        "timing": {},
        "ast_stats": {},
        "trace": trace,
        "object": {},
        "smells": smells,
    }


def _pct_delta(before: float | None, after: float | None) -> float | None:
    if before is None or after is None or before == 0:
        return None
    return round(((after - before) / before) * 100.0, 1)


def _fmt_delta_str(before: float | None, after: float | None) -> str:
    dp = _pct_delta(before, after)
    if dp is None:
        return ""
    sign = "+" if dp > 0 else ""
    return f" ({sign}{dp:.1f}%)"


def compare_trace_families(
    before: dict[str, Any], after: dict[str, Any]
) -> dict[str, list[dict[str, Any]]]:
    """Compare recorded values only. A missing event has no measurable delta."""
    def rank(row: dict[str, Any]) -> tuple[bool, float, str, str]:
        delta = row["delta"]
        magnitude = abs(delta) if delta is not None else row["before"] or row["after"] or 0
        return delta is None, -magnitude, row["kind"], row["family"]

    diffs = {}
    for mode in METRICS:
        if mode == "elf" and not has_symbol_sizes(before, after):
            continue
        left, right = family_values(before, mode), family_values(after, mode)
        rows = []
        for key in left.keys() | right.keys():
            bc, b = left.get(key, (None, None))
            ac, a = right.get(key, (None, None))
            if a == b and ac == bc:
                continue
            delta = round(a - b, 6) if b is not None and a is not None else None
            rows.append({
                "kind": key[0], "family": key[1],
                "unit": "bytes" if mode == "elf" else "ms",
                "before": b, "after": a, "before_cnt": bc, "after_cnt": ac,
                "delta": delta, "pct": _pct_delta(b, a),
            })
        diffs[mode] = sorted(rows, key=rank)
    return diffs


def format_trace_report(
    result: dict[str, Any],
    *,
    before: dict[str, Any] | None = None,
    top_n: int = 15,
    markdown: bool = False,
    colors: Colors | None = None,
) -> str:
    """Format rich trace report for terminal or Markdown (supports optional --vs before)."""
    c = colors or Colors(False)
    lines: list[str] = []

    label = result.get("label") or result.get("input") or "trace"
    if not result.get("ok", False):
        return f"ERROR: trace failed for {label}:\n{result.get('error', '')}\n"

    tr = result.get("trace") or {}
    ast = result.get("ast_stats") or {}
    obj = result.get("object") or {}
    timing = result.get("timing") or {}
    smells = result.get("smells") or []

    b_tr = (before or {}).get("trace") or {}
    b_ast = (before or {}).get("ast_stats") or {}
    b_obj = (before or {}).get("object") or {}
    b_timing = (before or {}).get("timing") or {}

    totals = tr.get("totals_ms") or {}
    b_totals = b_tr.get("totals_ms") or {}
    exec_ms = totals.get("ExecuteCompiler")
    b_exec_ms = b_totals.get("ExecuteCompiler")
    parse_ms, inst_ms, be_ms = extract_parse_inst_be_ms(tr)
    b_parse_ms, b_inst_ms, b_be_ms = extract_parse_inst_be_ms(b_tr) if before else (None, None, None)

    diffs = result.get("family_diffs") or (compare_trace_families(before, result) if before else {})
    attribution = result.get("family_attribution")
    if attribution is None:
        attribution = attribute_families(result, before)
    diff_cap = min(top_n, 8)
    one_sided = []

    def changes(mode: str, threshold: float) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        regs, wins = [], []
        # Cap each metric independently so template rows cannot hide symbol bloat.
        shown = 0
        for r in diffs.get(mode, []):
            delta = r["delta"]
            name = r["family"]
            if len(name) > 160:
                name = name[:80] + "..." + name[-77:]
            label = f"[{r['kind']}] {name}" if r["kind"] else name
            if delta is None:
                side = "after" if r["before"] is None else "before"
                value = r[side]
                if value >= threshold and shown < diff_cap:
                    amount = f"{value:,} B" if mode == "elf" else f"{value:.2f} ms"
                    one_sided.append((mode, side.title(), label, amount, r[side + "_cnt"]))
                    shown += 1
            elif abs(delta) >= threshold:
                group = regs if delta > 0 else wins
                if len(group) < diff_cap:
                    group.append(dict(r, label=label))
        return regs, wins

    fe_regs, fe_wins = changes("self", 2.0)
    opt_regs, opt_wins = changes("optimizer", 2.0)
    elf_regs, elf_wins = changes("elf", 64)

    if markdown:
        title = f"## BSSan Trace: `{label}`"
        if before:
            title += f" (vs `{before.get('label', 'before')}`)"
        lines.append(title)
        lines.append("")
        summary_bits: list[str] = []
        if timing.get("wall_s") is not None:
            summary_bits.append(
                f"**Wall**: {timing['wall_s']:.2f}s{_fmt_delta_str(b_timing.get('wall_s'), timing.get('wall_s'))}"
            )
        if timing.get("rss_mb") is not None:
            summary_bits.append(
                f"**Peak RSS**: {timing['rss_mb']:.1f} MB{_fmt_delta_str(b_timing.get('rss_mb'), timing.get('rss_mb'))}"
            )
        if parse_ms is not None or inst_ms is not None or be_ms is not None:
            summary_bits.append(
                f"**Parse / Inst / BE**: {fmt_ms(parse_ms)} / {fmt_ms(inst_ms)} / {fmt_ms(be_ms)}"
            )
        if ast.get("ast_alloc_bytes") is not None:
            summary_bits.append(
                f"**AST**: {fmt_mb(ast.get('ast_alloc_bytes'))}{_fmt_delta_str(b_ast.get('ast_alloc_bytes'), ast.get('ast_alloc_bytes'))}"
            )
        if obj.get("obj_bytes") is not None:
            summary_bits.append(
                f"**.o**: {fmt_kb(obj.get('obj_bytes'))}{_fmt_delta_str(b_obj.get('obj_bytes'), obj.get('obj_bytes'))}"
            )
        if summary_bits:
            lines.append(" | ".join(summary_bits))
            lines.append("")

        phases = tr.get("phase_breakdown") or []
        if phases:
            lines.append("### Phase Breakdown")
            if before:
                lines.append("| Phase | Before (ms) | After (ms) | Delta | Share |")
                lines.append("| --- | ---: | ---: | ---: | ---: |")
                for row in phases:
                    ph = row["phase"]
                    bv = b_totals.get(ph)
                    dp = _pct_delta(bv, row["ms"])
                    dp_s = f"{dp:+.1f}%" if dp is not None else "-"
                    bv_s = f"{bv:.1f}" if bv is not None else "-"
                    lines.append(
                        f"| `{ph}` | {bv_s} | {row['ms']:.1f} | {dp_s} | {row['pct']:.1f}% |"
                    )
            else:
                lines.append("| Phase | Time (ms) | Share |")
                lines.append("| --- | ---: | ---: |")
                for row in phases:
                    lines.append(
                        f"| `{row['phase']}` | {row['ms']:.1f} | {row['pct']:.1f}% |"
                    )
            lines.append("")

        attr_md = format_attribution_section(
            attribution, is_vs=before is not None, top_n=top_n, markdown=True
        )
        if attr_md:
            lines.append(attr_md)

        def _md_table(heading: str, cols: list[str], rows: list[list[str]], *, limit: int | None = top_n) -> None:
            if not rows:
                return
            lines.append(f"### {heading}")
            lines.append("| " + " | ".join(cols) + " |")
            lines.append(
                "| "
                + " | ".join("---:" if idx > 0 else "---" for idx in range(len(cols)))
                + " |"
            )
            for r in rows[:limit]:
                lines.append("| " + " | ".join(r) + " |")
            lines.append("")

        _md_table(
            "Top Template Families (SELF / Exclusive Time)",
            ["Family", "Kind", "Count", "Self (ms)", "Share"],
            [
                [
                    f"`{r['family']}`",
                    r["kind"],
                    fmt_int(r["count"]),
                    f"{r['self_ms']:.1f}",
                    f"{r['pct']:.1f}%",
                ]
                for r in (tr.get("top_families_by_self_time") or [])[:top_n]
            ],
        )
        _md_table(
            "Top Template Families (Non-Recursive Inclusive Time)",
            ["Family", "Kind", "Outer", "Total", "Incl (ms)", "Share"],
            [
                [
                    f"`{r['family']}`",
                    r["kind"],
                    fmt_int(r["outer_count"]),
                    fmt_int(r["total_count"]),
                    f"{r['inclusive_ms']:.1f}",
                    f"{r['pct']:.1f}%",
                ]
                for r in (tr.get("top_families_by_inclusive_time") or [])[:top_n]
            ],
        )
        _md_table(
            "Top Backend OptFunction Families (Demangled)",
            ["Family", "Count", "Total (ms)", "Share"],
            [
                [
                    f"`{r['family']}`",
                    fmt_int(r["count"]),
                    f"{r['total_ms']:.1f}",
                    f"{r['pct']:.1f}%",
                ]
                for r in (tr.get("top_opt_function_families") or [])[:top_n]
            ],
        )
        _md_table(
            "Top LLVM Optimization Passes (RunPass)",
            ["Pass", "Count", "Total (ms)", "Max (ms)", "Share"],
            [
                [
                    f"`{r['name']}`",
                    fmt_int(r["count"]),
                    f"{r['total_ms']:.1f}",
                    f"{r['max_ms']:.1f}",
                    f"{r['pct']:.1f}%",
                ]
                for r in (tr.get("top_run_passes") or [])
            ],
        )
        _md_table(
            "Top Parsed Headers (Source)",
            ["Header", "Count", "Incl (ms)", "Self (ms)"],
            [
                [
                    f"`{r['file']}`",
                    fmt_int(r["count"]),
                    f"{r['total_ms']:.1f}",
                    f"{r['self_ms']:.1f}" if r.get("self_ms") is not None else "-",
                ]
                for r in (tr.get("top_parsed_headers") or [])
            ],
        )
        _md_table(
            "Top Parsed Headers (SELF / Exclusive Parse Time)",
            ["Header", "Count", "Self (ms)", "Incl (ms)"],
            [
                [
                    f"`{r['file']}`",
                    fmt_int(r["count"]),
                    f"{r['self_ms']:.1f}",
                    f"{r['total_ms']:.1f}",
                ]
                for r in (tr.get("top_parsed_headers_by_self_time") or [])
            ],
        )
        if before:
            for heading, rows, unit in (
                ("Biggest Frontend Template Regressions (SELF ms)", fe_regs, "ms"),
                ("Biggest Frontend Template Wins (SELF ms)", fe_wins, "ms"),
                ("Biggest Backend OptFunction Regressions (ms)", opt_regs, "ms"),
                ("Biggest Backend OptFunction Wins (ms)", opt_wins, "ms"),
                ("Biggest ELF Symbol Family Code Regressions", elf_regs, "B"),
                ("Biggest ELF Symbol Family Code Wins", elf_wins, "B"),
            ):
                if not rows:
                    continue
                if unit == "ms":
                    _md_table(
                        heading,
                        ["Family", "Count", "Before", "After", "Delta"],
                        [
                            [
                                f"`{r['label']}`",
                                f"{fmt_int(r['before_cnt'])}->{fmt_int(r['after_cnt'])}",
                                f"{r['before']:.1f} ms",
                                f"{r['after']:.1f} ms",
                                f"{r['delta']:+.1f} ms"
                                + (f" ({r['pct']:+.1f}%)" if r["pct"] is not None else ""),
                            ]
                            for r in rows
                        ],
                    )
                else:
                    _md_table(
                        heading,
                        ["Family", "Count", "Before", "After", "Delta"],
                        [
                            [
                                f"`{r['label']}`",
                                f"{fmt_int(r['before_cnt'])}->{fmt_int(r['after_cnt'])}",
                                fmt_kb(int(r["before"])),
                                fmt_kb(int(r["after"])),
                                f"{r['delta']:+.0f} B",
                            ]
                            for r in rows
                        ],
                    )
            if one_sided:
                _md_table(
                    "Observed on one side only (delta unknown)",
                    ["Metric", "Observed in", "Family", "Value", "Count"],
                    [[mode, side, f"`{label}`", value, fmt_int(count)]
                     for mode, side, label, value, count in one_sided],
                    limit=None,
                )
        if smells:
            lines.append("### Detected Pass 3 Smells")
            for sm in smells:
                lines.append(f"- **`{sm['id']}`**: {sm['summary']}")
            lines.append("")
        return "\n".join(lines) + "\n"

    # Terminal output
    hdr = f"=== BSSan Trace: {label}"
    if exec_ms is not None:
        hdr += f" (ExecuteCompiler = {exec_ms:.1f} ms"
        if b_exec_ms is not None:
            hdr += f", vs {b_exec_ms:.1f} ms{_fmt_delta_str(b_exec_ms, exec_ms)}"
        hdr += ")"
    hdr += " ==="
    lines.append(c.bold(hdr))

    if parse_ms is not None or inst_ms is not None or be_ms is not None:
        lines.append(
            f"  Parse / Inst / BE : "
            f"Parse={c.bold(fmt_ms(parse_ms))}{_fmt_delta_str(b_parse_ms, parse_ms)} | "
            f"Inst={c.bold(fmt_ms(inst_ms))}{_fmt_delta_str(b_inst_ms, inst_ms)} | "
            f"BE={c.bold(fmt_ms(be_ms))}{_fmt_delta_str(b_be_ms, be_ms)}"
        )

    if timing:
        t_parts = []
        if timing.get("wall_s") is not None:
            ws_txt = f"{timing['wall_s']:.2f}s"
            t_parts.append(
                f"Wall={c.bold(ws_txt)}{_fmt_delta_str(b_timing.get('wall_s'), timing.get('wall_s'))}"
            )
        if timing.get("user_s") is not None:
            t_parts.append(f"User={timing['user_s']:.2f}s")
        if timing.get("sys_s") is not None:
            t_parts.append(f"Sys={timing['sys_s']:.2f}s")
        if timing.get("rss_mb") is not None:
            rss_txt = f"{timing['rss_mb']:.1f} MB"
            t_parts.append(
                f"PeakRSS={c.bold(rss_txt)}{_fmt_delta_str(b_timing.get('rss_mb'), timing.get('rss_mb'))}"
            )
        if t_parts:
            lines.append("  Timing / RSS      : " + " | ".join(t_parts))

    if ast:
        lines.append(
            f"  Deterministic AST : "
            f"AST mem={c.bold(fmt_mb(ast.get('ast_alloc_bytes')))}{_fmt_delta_str(b_ast.get('ast_alloc_bytes'), ast.get('ast_alloc_bytes'))} | "
            f"ClsTpl={c.bold(fmt_int(ast.get('class_tpl_specs')))}{_fmt_delta_str(b_ast.get('class_tpl_specs'), ast.get('class_tpl_specs'))} | "
            f"TplTyp={fmt_int(ast.get('template_spec_types'))}{_fmt_delta_str(b_ast.get('template_spec_types'), ast.get('template_spec_types'))} | "
            f"Subst={fmt_int(ast.get('subst_tpl_parm_types'))}{_fmt_delta_str(b_ast.get('subst_tpl_parm_types'), ast.get('subst_tpl_parm_types'))} | "
            f"Decls={fmt_int(ast.get('decls_total'))}{_fmt_delta_str(b_ast.get('decls_total'), ast.get('decls_total'))} | "
            f"Stmts={fmt_int(ast.get('stmts_total'))}{_fmt_delta_str(b_ast.get('stmts_total'), ast.get('stmts_total'))} | "
            f"MaxCFG={c.bold(fmt_int(ast.get('max_cfg_blocks')))}{_fmt_delta_str(b_ast.get('max_cfg_blocks'), ast.get('max_cfg_blocks'))}"
        )

    if obj:
        secs = obj.get("sections") or {}
        b_secs = b_obj.get("sections") or {}
        sec_str = " ".join(
            f"{k}={fmt_kb(v)}{_fmt_delta_str(b_secs.get(k), v)}"
            for k, v in sorted(secs.items())
        )
        lines.append(
            f"  Object & Symbols  : "
            f".o={c.bold(fmt_kb(obj.get('obj_bytes')))}{_fmt_delta_str(b_obj.get('obj_bytes'), obj.get('obj_bytes'))} "
            f"({fmt_int(obj.get('defined_symbols'))}{_fmt_delta_str(b_obj.get('defined_symbols'), obj.get('defined_symbols'))} syms) | "
            f"Mangled={fmt_kb(obj.get('total_mangled_name_bytes'))}{_fmt_delta_str(b_obj.get('total_mangled_name_bytes'), obj.get('total_mangled_name_bytes'))} | "
            f"MaxSym={fmt_int(obj.get('max_mangled_name_len'))}B{_fmt_delta_str(b_obj.get('max_mangled_name_len'), obj.get('max_mangled_name_len'))}"
            + (f" | {c.dim(sec_str)}" if sec_str else "")
        )

    if result.get("saved_trace"):
        lines.append(f"  Saved Trace       : {result['saved_trace']}")

    phases = tr.get("phase_breakdown") or []
    if phases:
        lines.append(c.bold(c.cyan("\nPhase Breakdown:")))
        for row in phases:
            ph = row["phase"]
            delta_txt = ""
            if before and ph in b_totals:
                bv = b_totals[ph]
                delta_txt = f"  [was {bv:8.1f} ms{_fmt_delta_str(bv, row['ms'])}]"
            lines.append(
                f"  {ph:<36} {row['ms']:9.1f} ms ({row['pct']:5.1f}%){delta_txt}"
            )

    attr_txt = format_attribution_section(
        attribution, is_vs=before is not None, top_n=top_n, markdown=False, colors=c
    )
    if attr_txt:
        lines.append(attr_txt)

    self_fams = tr.get("top_families_by_self_time") or []
    if self_fams:
        lines.append(
            c.bold(
                f"\nTop {min(top_n, len(self_fams))} Template Families (SELF/exclusive time, avoids double-counting):"
            )
        )
        for r in self_fams[:top_n]:
            lines.append(
                f"  {r['self_ms']:8.1f} ms ({r['pct']:4.1f}%)  {r['count']:6d}x  [{r['kind']}] {shorten(r['family'], 100)}"
            )

    incl_fams = tr.get("top_families_by_inclusive_time") or []
    if incl_fams:
        lines.append(
            c.bold(
                f"\nTop {min(top_n, len(incl_fams))} Template Families (NON-RECURSIVE inclusive time):"
            )
        )
        for r in incl_fams[:top_n]:
            lines.append(
                f"  {r['inclusive_ms']:8.1f} ms ({r['pct']:4.1f}%)  "
                f"{r['outer_count']:5d}x outer ({r['total_count']}x tot)  [{r['kind']}] {shorten(r['family'], 92)}"
            )

    cnt_fams = tr.get("top_families_by_count") or []
    if cnt_fams:
        lines.append(
            c.bold(
                f"\nTop {min(top_n, len(cnt_fams))} Template Families by COUNT (repeated-instantiation detector):"
            )
        )
        for r in cnt_fams[:top_n]:
            lines.append(
                f"  {r['count']:6d}x  self={r['self_ms']:7.1f} ms  incl={r['inclusive_ms']:7.1f} ms  [{r['kind']}] {shorten(r['family'], 92)}"
            )

    opt_fns = tr.get("top_opt_functions") or []
    if opt_fns:
        lines.append(
            c.bold(
                f"\nTop {min(top_n, len(opt_fns))} Backend OptFunction (specific symbol, demangled):"
            )
        )
        for r in opt_fns[:top_n]:
            lines.append(
                f"  {r['total_ms']:8.1f} ms ({r['pct']:4.1f}%)  {r['count']:3d}x  {shorten(r['demangled'], 110)}"
            )

    opt_fams = tr.get("top_opt_function_families") or []
    if opt_fams:
        lines.append(
            c.bold(
                f"\nTop {min(top_n, len(opt_fams))} Backend OptFunction (by demangled family):"
            )
        )
        for r in opt_fams[:top_n]:
            lines.append(
                f"  {r['total_ms']:8.1f} ms ({r['pct']:4.1f}%)  {r['count']:5d}x  {shorten(r['family'], 105)}"
            )

    passes = tr.get("top_run_passes") or []
    if passes:
        lines.append(
            c.bold(
                f"\nTop {min(top_n, len(passes))} LLVM Optimization Passes (RunPass):"
            )
        )
        for r in passes[:top_n]:
            lines.append(
                f"  {r['total_ms']:8.1f} ms ({r['pct']:4.1f}%)  {r['count']:6d}x  max={r['max_ms']:6.1f} ms  {r['name']}"
            )

    cg_fns = tr.get("top_codegen_functions") or []
    if cg_fns:
        lines.append(
            c.bold(f"\nTop {min(top_n, len(cg_fns))} CodeGen Functions:")
        )
        for r in cg_fns[:top_n]:
            lines.append(
                f"  {r['total_ms']:8.1f} ms ({r['pct']:4.1f}%)  {r['count']:4d}x  {shorten(r['name'], 105)}"
            )

    srcs = tr.get("top_parsed_headers") or []
    if srcs:
        lines.append(c.bold(f"\nTop {min(top_n, len(srcs))} Parsed Headers (Source, inclusive):"))
        for r in srcs[:top_n]:
            self_bit = f"  self={r['self_ms']:7.1f} ms" if r.get("self_ms") is not None else ""
            lines.append(f"  {r['total_ms']:8.1f} ms{self_bit}  ({r['count']:3d}x)  {r['file']}")

    srcs_self = tr.get("top_parsed_headers_by_self_time") or []
    if srcs_self:
        lines.append(c.bold(f"\nTop {min(top_n, len(srcs_self))} Parsed Headers (SELF / exclusive parse time):"))
        for r in srcs_self[:top_n]:
            lines.append(
                f"  {r['self_ms']:8.1f} ms self  incl={r['total_ms']:7.1f} ms  ({r['count']:3d}x)  {r['file']}"
            )

    if before:
        for heading, rows, col_fn in (
            ("\nBiggest Frontend Template Regressions (SELF ms, Before -> After):", fe_regs, c.red),
            ("\nBiggest Frontend Template Wins (SELF ms, Before -> After):", fe_wins, c.green),
            ("\nBiggest Backend OptFunction Regressions (ms, Before -> After):", opt_regs, c.red),
            ("\nBiggest Backend OptFunction Wins (ms, Before -> After):", opt_wins, c.green),
        ):
            if not rows:
                continue
            lines.append(c.bold(heading))
            for r in rows:
                dp_s = f" ({r['pct']:+.1f}%)" if r["pct"] is not None else ""
                d_ms_s = f"{r['delta']:+8.1f} ms"
                lines.append(
                    f"  {col_fn(d_ms_s)}  {fmt_int(r['before_cnt']):>4}->{fmt_int(r['after_cnt']):<4}x  "
                    f"({r['before']:7.1f} -> {r['after']:7.1f} ms{dp_s})  {r['label']}"
                )
        for heading, rows, col_fn in (
            ("\nBiggest ELF Symbol Family Code Regressions (Before -> After):", elf_regs, c.red),
            ("\nBiggest ELF Symbol Family Code Wins (Before -> After):", elf_wins, c.green),
        ):
            if not rows:
                continue
            lines.append(c.bold(heading))
            for r in rows:
                db_s = (
                    f"{r['delta'] / 1024.0:+.1f} KB"
                    if abs(r["delta"]) >= 1024.0
                    else f"{r['delta']:+.0f} B"
                )
                lines.append(
                    f"  {col_fn(f'{db_s:>10}')}  {fmt_int(r['before_cnt']):>4}->{fmt_int(r['after_cnt']):<4}x  "
                    f"({fmt_kb(int(r['before']))} -> {fmt_kb(int(r['after']))})  {r['label']}"
                )

        if one_sided:
            lines.append(c.bold("\nObserved on one side only (delta unknown):"))
            for mode, side, name, amount, count in one_sided:
                lines.append(f"  {mode:>9}  {side:>6}  {amount:>12}  {fmt_int(count):>5}x  {name}")

    if smells:
        lines.append(c.bold(c.red("\nDetected Pass 3 Smells:")))
        for sm in smells:
            lines.append(f"  {c.red('[' + sm['id'] + ']')} {sm['summary']}")
    else:
        lines.append(c.green("\nPass 3 Smells: none detected."))

    return "\n".join(lines) + "\n"


def build_trace_parser(prog: str = "bssan trace") -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog=prog,
        description=(
            "Analyze a Clang -ftime-trace JSON or compile & deeply profile a C++ TU "
            "(or '-' for stdin): interval-stack self/inclusive templates, LLVM backend "
            "OptFunction/RunPass, AST counters, ELF sections, Peak RSS, smells, --vs, --ladder, --svg."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument(
        "path",
        help="Path to a .json trace file, .cpp/.cc/.cxx TU, or '-' to read C++ TU from stdin",
    )
    ap.add_argument(
        "--vs",
        help="Optional baseline .json trace, local repo path, or git ref for Before/After comparison",
    )
    ap.add_argument(
        "--ladder",
        action="store_true",
        help="Run 4-rung decomposition: -O2 -> +ASan/UBSan -> +gline+ASan/UBSan -> +g+ASan/UBSan",
    )
    ap.add_argument(
        "-p",
        "--cdb",
        dest="cdb",
        type=Path,
        help="Build directory or compile_commands.json path for exact TU compile flags",
    )
    ap.add_argument(
        "--target",
        help="Optional C++ repo path or git ref to auto-add -I include dirs when compiling a TU",
    )
    ap.add_argument(
        "--repo",
        type=Path,
        help="Git repo or bare mirror path for resolving git refs (default: enclosing git repo)",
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
        "--opt",
        default="-O2",
        help="Optimization flag (default: -O2; supports --opt -O3, --opt=-O3, or --opt O3)",
    )
    ap.add_argument(
        "--preset",
        default="default",
        choices=list(COMPILE_PRESETS.keys()),
        help="Compile flag preset (default: default)",
    )
    ap.add_argument(
        "--extra-flag",
        dest="extra_flags",
        action="append",
        default=[],
        help="Extra compiler flag (repeatable, e.g. --extra-flag=-mavx2)",
    )
    ap.add_argument(
        "--granularity",
        "--trace-granularity",
        dest="granularity",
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
        "--clang", default="clang++", help="clang++ executable (default: clang++)"
    )
    ap.add_argument("--top", type=int, default=15, help="Rows per table (default: 15, up to 8 per change list or attribution section and 5 related lambdas). Matches all recorded families.")
    ap.add_argument(
        "--save-trace",
        type=Path,
        help="Keep generated -ftime-trace JSON at PATH (otherwise cleaned up automatically)",
    )
    ap.add_argument(
        "--markdown", action="store_true", help="Emit GitHub-flavored Markdown tables"
    )
    ap.add_argument(
        "--json",
        dest="json_out",
        help="Write full JSON report to PATH (or '-' for stdout)",
    )
    ap.add_argument(
        "--svg", type=Path, help="Write SVG phase-split & top-10 sinks card to PATH"
    )
    ap.add_argument(
        "--grid-html",
        type=Path,
        help="Write interactive HTML5 <canvas> Before/After template square-grid to PATH",
    )
    ap.add_argument(
        "--theme",
        default="dark",
        choices=["dark", "light", "both"],
        help="SVG theme: dark, light, or both (<stem>-dark.svg + <stem>-light.svg; default: dark)",
    )
    ap.add_argument("--no-color", action="store_true", help="Disable ANSI colors")
    return ap


def run_trace_cli(
    argv: list[str],
    *,
    prog: str = "bssan trace",
    default_repo: Path | None = None,
    default_target: str | None = None,
    auto_target_predicate: Any = None,
) -> int:
    from .core import (
        aggregate_cdb_header_flags,
        load_compile_commands,
        lookup_tu_compile_flags,
    )

    ap = build_trace_parser(prog=prog)
    args = ap.parse_args(normalize_opt_argv(argv))

    if args.ladder and args.svg:
        print(
            "error: --svg is not supported with --ladder "
            "(omit --svg for a ladder run, or run without --ladder for the trace SVG)",
            file=sys.stderr,
        )
        return 2
    if args.ladder and args.grid_html:
        print(
            "error: --grid-html is not supported with --ladder "
            "(omit --grid-html for a ladder run, or run without --ladder for the template grid)",
            file=sys.stderr,
        )
        return 2

    from_stdin = args.path == "-"
    if not from_stdin:
        input_path = Path(args.path)
        if not input_path.is_file():
            print(f"error: file not found: {input_path}", file=sys.stderr)
            return 2
        is_json = input_path.suffix.lower() == ".json"
    else:
        input_path = None
        is_json = False

    if is_json and args.ladder:
        print("error: --ladder requires a C++ TU (not a .json trace)", file=sys.stderr)
        return 2
    if not is_json and not shutil.which(args.clang):
        print(f"error: compiler '{args.clang}' not found on PATH", file=sys.stderr)
        return 2

    repo = args.repo or default_repo
    user_includes = [Path(p).resolve() for p in args.includes]
    defines = list(args.defines)
    extra_flags = list(args.extra_flags)
    std = args.std

    # Optional compile_commands.json flag ingestion
    if args.cdb and not is_json:
        try:
            cdb = load_compile_commands(args.cdb)
        except (OSError, ValueError) as ex:
            print(f"error: {ex}", file=sys.stderr)
            return 2
        cdb_flags = (
            lookup_tu_compile_flags(cdb, input_path)
            if input_path is not None
            else None
        )
        if cdb_flags is None:
            cdb_flags = aggregate_cdb_header_flags(cdb)
            target_desc = "<stdin>" if from_stdin else str(input_path)
            print(
                f"[bssan trace] note: {target_desc} not found in {cdb['cdb_path']}; "
                "using aggregated compile_commands.json flags",
                file=sys.stderr,
            )
        if cdb_flags:
            if std is None and cdb_flags.get("std"):
                std = str(cdb_flags["std"])
            for inc in cdb_flags.get("include_dirs", []):
                if inc not in user_includes:
                    user_includes.append(inc)
            for d in cdb_flags.get("defines", []):
                if d not in defines:
                    defines.append(d)
            extra_flags = [*cdb_flags.get("extra_flags", []), *extra_flags]

    if std is None:
        std = "c++20"

    before_res: dict[str, Any] | None = None

    with tempfile.TemporaryDirectory(prefix="bssan-trace-refs-") as tmpdir:
        tmp_parent = Path(tmpdir)
        label_override: str | None = None
        if from_stdin:
            stdin_tu = tmp_parent / "stdin.cpp"
            stdin_tu.write_text(sys.stdin.read(), encoding="utf-8")
            input_path = stdin_tu
            label_override = "<stdin>"

        assert input_path is not None

        parse_top = max(args.top, 60) if (args.vs or args.svg) else args.top
        # Match all recorded families before applying any display limits.

        if is_json:
            result = analyze_trace_json(
                input_path,
                clang=args.clang,
                top_n=parse_top,
                all_families=True,
                display_roots=[Path.cwd().resolve()],
            )
            if args.vs:
                vs_path = Path(args.vs)
                if not vs_path.is_file():
                    print(
                        f"error: --vs trace file not found: {vs_path}", file=sys.stderr
                    )
                    return 2
                before_res = analyze_trace_json(
                    vs_path,
                    clang=args.clang,
                    top_n=parse_top,
                    all_families=True,
                    display_roots=[Path.cwd().resolve()],
                )
        else:
            cand_includes = list(user_includes)
            target_spec = args.target
            if (
                not target_spec
                and default_target
                and callable(auto_target_predicate)
                and auto_target_predicate(input_path, user_includes)
            ):
                target_spec = default_target
            target_label_suffix = ""
            if target_spec:
                try:
                    tdir, trev, _ = resolve_ref_or_path_readonly(
                        target_spec, repo, tmp_parent, slug="target", timeout_s=args.timeout
                    )
                except (ValueError, RuntimeError) as ex:
                    print(f"error: {ex}", file=sys.stderr)
                    return 2
                for d in detect_include_dirs_for_repo(tdir):
                    if d not in cand_includes:
                        cand_includes.insert(0, d)
                target_label_suffix = f" [{target_spec} ({trev})]"

            if args.ladder:
                ladder = run_trace_ladder(
                    input_path,
                    clang=args.clang,
                    std=std,
                    include_dirs=cand_includes,
                    defines=defines,
                    extra_flags=extra_flags,
                    granularity=args.granularity,
                    top_n=args.top,
                    display_roots=[*cand_includes, Path.cwd().resolve()],
                    timeout_s=args.timeout,
                    label_override=(
                        f"{label_override or input_path.name}{target_label_suffix}"
                    ),
                )
                if args.json_out:
                    raw = json.dumps(ladder, indent=2) + "\n"
                    if args.json_out == "-":
                        sys.stdout.write(raw)
                    else:
                        out_p = Path(args.json_out)
                        out_p.parent.mkdir(parents=True, exist_ok=True)
                        out_p.write_text(raw, encoding="utf-8")
                if args.json_out != "-":
                    c = Colors(
                        enabled=(
                            not args.no_color and not args.markdown and sys.stdout.isatty()
                        )
                    )
                    sys.stdout.write(
                        format_trace_ladder_report(
                            ladder, markdown=args.markdown, colors=c
                        )
                    )
                return 0 if ladder.get("ok") else 1

            result = compile_and_trace_tu(
                input_path,
                clang=args.clang,
                std=std,
                opt=args.opt,
                preset=args.preset,
                include_dirs=cand_includes,
                defines=defines,
                extra_flags=extra_flags,
                granularity=args.granularity,
                top_n=parse_top,
                all_families=True,
                save_trace=args.save_trace,
                display_roots=[*cand_includes, Path.cwd().resolve()],
                timeout_s=args.timeout,
                label_override=label_override,
            )
            if target_label_suffix:
                result["variant_label"] = target_spec
                result["label"] = f"{result['label']}{target_label_suffix}"

            if args.vs:
                vs_p = Path(args.vs)
                if vs_p.is_file() and vs_p.suffix.lower() == ".json":
                    before_res = analyze_trace_json(
                        vs_p,
                        clang=args.clang,
                        top_n=parse_top,
                        all_families=True,
                        display_roots=[Path.cwd().resolve()],
                    )
                else:
                    try:
                        bdir, brev, _ = resolve_ref_or_path_readonly(
                            args.vs, repo, tmp_parent, slug="vs", timeout_s=args.timeout
                        )
                    except (ValueError, RuntimeError) as ex:
                        print(f"error: --vs {ex}", file=sys.stderr)
                        return 2
                    base_includes = list(user_includes)
                    for d in detect_include_dirs_for_repo(bdir):
                        if d not in base_includes:
                            base_includes.insert(0, d)
                    before_res = compile_and_trace_tu(
                        input_path,
                        clang=args.clang,
                        std=std,
                        opt=args.opt,
                        preset=args.preset,
                        include_dirs=base_includes,
                        defines=defines,
                        extra_flags=extra_flags,
                        granularity=args.granularity,
                        top_n=parse_top,
                        all_families=True,
                        save_trace=None,
                        display_roots=[*base_includes, Path.cwd().resolve()],
                        timeout_s=args.timeout,
                        label_override=label_override,
                    )
                    before_res["variant_label"] = args.vs
                    before_res["label"] = (
                        f"{before_res['label']} [{args.vs} ({brev})]"
                    )

    payload: dict[str, Any] = dict(result)
    if before_res is not None:
        payload["before"] = before_res
        if not before_res.get("ok"):
            payload.update(ok=False, error=f"Baseline failed: {before_res.get('error', '')}")
        elif result.get("ok"):
            payload["family_diffs"] = compare_trace_families(before_res, result)

    if payload.get("ok"):
        payload["family_attribution"] = attribute_families(result, before_res)

    if args.json_out:
        raw_json = json.dumps(payload, indent=2) + "\n"
        if args.json_out == "-":
            sys.stdout.write(raw_json)
        else:
            out_p = Path(args.json_out)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text(raw_json, encoding="utf-8")

    if before_res is not None and not before_res.get("ok"):
        print(f"error: baseline --vs failed:\n{before_res.get('error', '')}", file=sys.stderr)
        return 1

    if args.svg and result.get("ok"):
        from .svg import render_trace_svg, write_svg_outputs

        written = write_svg_outputs(
            args.svg,
            args.theme,
            lambda th: render_trace_svg(result, before=before_res, theme=th),
        )
        for wp in written:
            print(f"[bssan trace] wrote SVG: {wp}", file=sys.stderr)

    if args.grid_html and result.get("ok"):
        from .grid_html import render_template_grid_html

        args.grid_html.parent.mkdir(parents=True, exist_ok=True)
        args.grid_html.write_text(
            render_template_grid_html(result, before_res, report_path=args.grid_html), encoding="utf-8"
        )
        print(f"[bssan trace] wrote grid HTML: {args.grid_html}", file=sys.stderr)

    if args.json_out != "-":
        c = Colors(
            enabled=(not args.no_color and not args.markdown and sys.stdout.isatty())
        )
        sys.stdout.write(
            format_trace_report(
                payload,
                before=before_res,
                top_n=args.top,
                markdown=args.markdown,
                colors=c,
            )
        )

    if not result.get("ok"):
        return 1
    return 0
