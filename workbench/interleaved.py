from __future__ import annotations

import copy
import json
import os
import re
import shlex
import statistics
import subprocess
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .build import (
    _extract_error_tail,
    _parse_gbench_json,
    resolve_bench_command,
    run_target_variant,
)
from .config import CorpusConfig, TargetConfig, select_targets
from .env import (
    Toolchain,
    compiler_version,
    ensure_citm_catalog,
    resolve_target_jobs,
)
from .git_ops import ResolvedVariant, ensure_target_checkout, resolve_reflect_cpp_variant
from .inject import prepare_injection
from .report import REPORT_SCHEMA_VERSION, write_issue_comment

_LABEL_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_CCACHE_NAMES = {"ccache", "ccache.exe", "sccache", "sccache.exe"}


@dataclass
class VariantSpec:
    label: str
    spec: str


@dataclass
class SampleStats:
    n: int
    median: float
    min_val: float
    max_val: float
    spread_pct: float
    samples: list[float] = field(default_factory=list)


@dataclass
class SurgicalTUSample:
    repeat: int
    variant: str
    wall_sec: float
    user_sec: float = 0.0
    sys_sec: float = 0.0
    peak_rss_kb: int = 0
    object_bytes: int = 0
    ok: bool = True
    error: str = ""


@dataclass
class ControlNoiseFloor:
    tu: str
    max_variant_spread_pct: float
    max_cross_variant_drift_pct: float
    noise_floor_pct: float
    rss_deterministic_all: bool
    object_deterministic_all: bool


def parse_variant_specs(raw_specs: list[str]) -> list[VariantSpec]:
    """Parse NAME=SPEC variant specifications (or bare SPEC with auto labels A, B, C...)."""
    if len(raw_specs) < 2:
        raise ValueError("Interleaved benchmarking requires at least 2 variants (e.g. A=main B=branch).")
    parsed: list[VariantSpec] = []
    seen: set[str] = set()
    for idx, item in enumerate(raw_specs):
        token = item.strip()
        if not token:
            raise ValueError("Empty variant specification.")
        if "=" in token and not token.startswith(("http://", "https://")):
            label, spec = token.split("=", 1)
            label = label.strip()
            spec = spec.strip()
        else:
            label = chr(ord("A") + idx) if idx < 26 else f"V{idx + 1}"
            spec = token
        if not label or not spec:
            raise ValueError(f"Invalid variant specification '{item}'; expected NAME=REF_OR_PATH.")
        if not _LABEL_RE.match(label):
            raise ValueError(
                f"Invalid variant label '{label}'; use only letters, digits, '.', '_', '-'."
            )
        if label in seen:
            raise ValueError(f"Duplicate variant label '{label}'.")
        seen.add(label)
        parsed.append(VariantSpec(label=label, spec=spec))
    return parsed


def build_interleaved_schedule(labels: list[str], repeats: int) -> list[tuple[int, str]]:
    """Return strictly interleaved (repeat_index, variant_label) execution order: A,B,C,A,B,C,..."""
    if repeats < 1:
        raise ValueError(f"repeats must be >= 1, got {repeats}")
    if not labels:
        raise ValueError("labels must be non-empty")
    schedule: list[tuple[int, str]] = []
    for rep in range(repeats):
        for label in labels:
            schedule.append((rep, label))
    return schedule


def compute_stats(samples: list[float]) -> SampleStats:
    """Compute exact median, min, max, and peak-to-peak spread % around median."""
    if not samples:
        raise ValueError("Cannot compute stats for empty sample list.")
    vals = [float(x) for x in samples]
    med = float(statistics.median(vals))
    lo = min(vals)
    hi = max(vals)
    spread = ((hi - lo) / abs(med)) * 100.0 if med != 0.0 else 0.0
    return SampleStats(
        n=len(vals),
        median=med,
        min_val=lo,
        max_val=hi,
        spread_pct=spread,
        samples=vals,
    )


def pct_delta(base: float, cur: float) -> float | None:
    if base == 0.0:
        return None
    return ((cur - base) / base) * 100.0


def format_pct(delta: float | None) -> str:
    if delta is None:
        return "—"
    sign = "+" if delta >= 0.0 else ""
    return f"{sign}{delta:.2f}%"


def parse_gnu_time_stats(text: str) -> dict[str, float | int]:
    """Parse GNU `/usr/bin/time -v` or macOS BSD `/usr/bin/time -l` output into peak_rss_kb, user_sec, and sys_sec."""
    out: dict[str, float | int] = {"peak_rss_kb": 0, "user_sec": 0.0, "sys_sec": 0.0}
    m_rss = re.search(r"Maximum resident set size \(kbytes\):\s*(\d+)", text)
    if m_rss:
        out["peak_rss_kb"] = int(m_rss.group(1))
    else:
        m_bsd_rss = re.search(r"(\d+)\s+maximum resident set size", text)
        if m_bsd_rss:
            out["peak_rss_kb"] = int(m_bsd_rss.group(1)) // 1024
    m_usr = re.search(r"User time \(seconds\):\s*([0-9]+(?:\.[0-9]+)?)", text)
    if m_usr:
        out["user_sec"] = float(m_usr.group(1))
    else:
        m_bsd_usr = re.search(r"([0-9]+(?:\.[0-9]+)?)\s+user\b", text)
        if m_bsd_usr:
            out["user_sec"] = float(m_bsd_usr.group(1))
    m_sys = re.search(r"System time \(seconds\):\s*([0-9]+(?:\.[0-9]+)?)", text)
    if m_sys:
        out["sys_sec"] = float(m_sys.group(1))
    else:
        m_bsd_sys = re.search(r"([0-9]+(?:\.[0-9]+)?)\s+sys\b", text)
        if m_bsd_sys:
            out["sys_sec"] = float(m_bsd_sys.group(1))
    return out


def _exe_basename(token: str) -> str:
    """Return lowercase executable basename regardless of POSIX or Windows path separators."""
    return re.split(r"[/\\]", token)[-1].lower()


def _is_msvc_cl(token: str) -> bool:
    return _exe_basename(token) in ("cl", "cl.exe")


def _split_windows_command(cmd: str) -> list[str]:
    """Tokenize a Windows compile_commands.json command line per CommandLineToArgvW rules.

    Unlike POSIX shlex.split(), backslashes in Windows paths (e.g. C:\\dir\\clang++.EXE)
    are preserved verbatim unless immediately preceding a double quote.
    """
    args: list[str] = []
    n = len(cmd)
    i = 0
    while i < n:
        while i < n and cmd[i] in (" ", "\t", "\r", "\n"):
            i += 1
        if i >= n:
            break
        buf: list[str] = []
        in_quotes = False
        while i < n:
            ch = cmd[i]
            if not in_quotes and ch in (" ", "\t", "\r", "\n"):
                break
            if ch == "\\":
                bs = 0
                while i < n and cmd[i] == "\\":
                    bs += 1
                    i += 1
                if i < n and cmd[i] == '"':
                    buf.append("\\" * (bs // 2))
                    if bs % 2 == 1:
                        buf.append('"')
                    else:
                        in_quotes = not in_quotes
                    i += 1
                else:
                    buf.append("\\" * bs)
            elif ch == '"':
                if in_quotes and i + 1 < n and cmd[i + 1] == '"':
                    buf.append('"')
                    i += 2
                else:
                    in_quotes = not in_quotes
                    i += 1
            else:
                buf.append(ch)
                i += 1
        args.append("".join(buf))
    return args


def _split_compile_command(cmd: str, *, windows: bool | None = None) -> list[str]:
    use_win = (os.name == "nt") if windows is None else windows
    return _split_windows_command(cmd) if use_win else shlex.split(cmd)


def strip_ccache_and_retarget(
    argv: list[str],
    output_path: Path,
    depfile_path: Path | None = None,
) -> list[str]:
    """Strip ccache/sccache compiler wrapper and retarget -o / /Fo (and -MF / /Fd) to isolated paths."""
    if not argv:
        raise ValueError("Empty compile command.")
    tokens = list(argv)

    # Strip leading ccache/sccache executable (including full POSIX or Windows paths)
    while tokens and _exe_basename(tokens[0]) in _CCACHE_NAMES:
        tokens.pop(0)

    if not tokens:
        raise ValueError("Compile command contained only compiler cache wrapper.")

    is_cl = _is_msvc_cl(tokens[0])
    out_str = output_path.as_posix()
    pdb_str = output_path.with_suffix(".pdb").as_posix()
    dep_str = depfile_path.as_posix() if depfile_path is not None else None
    result: list[str] = []
    replaced_output = False
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if tok == "-o" and i + 1 < len(tokens):
            result.extend(["-o", out_str])
            replaced_output = True
            i += 2
            continue
        if tok.startswith("-o") and len(tok) > 2:
            result.append(f"-o{out_str}")
            replaced_output = True
            i += 1
            continue
        if tok in ("/Fo", "-Fo") and i + 1 < len(tokens):
            result.append(f"{tok}{out_str}")
            replaced_output = True
            i += 2
            continue
        if (tok.startswith("/Fo") or tok.startswith("-Fo")) and len(tok) > 3:
            prefix = tok[:4] if tok[3:4] == ":" else tok[:3]
            result.append(f"{prefix}{out_str}")
            replaced_output = True
            i += 1
            continue
        if tok in ("/Fd", "-Fd") and i + 1 < len(tokens):
            result.append(f"{tok}{pdb_str}")
            i += 2
            continue
        if (tok.startswith("/Fd") or tok.startswith("-Fd")) and len(tok) > 3:
            prefix = tok[:4] if tok[3:4] == ":" else tok[:3]
            result.append(f"{prefix}{pdb_str}")
            i += 1
            continue
        if tok == "-MF" and i + 1 < len(tokens):
            if dep_str is not None:
                result.extend(["-MF", dep_str])
            i += 2
            continue
        if tok.startswith("-MF") and len(tok) > 3:
            if dep_str is not None:
                result.append(f"-MF{dep_str}")
            i += 1
            continue
        if tok in ("-MD", "-MMD") and dep_str is None:
            i += 1
            continue
        result.append(tok)
        i += 1

    if not replaced_output:
        if is_cl:
            result.append(f"/Fo{out_str}")
        else:
            result.extend(["-o", out_str])

    return result


def load_compile_commands(build_dir: Path, generator: str | None = None) -> list[dict[str, Any]]:
    cc_path = build_dir / "compile_commands.json"
    if not cc_path.is_file():
        hint = "Configure with -DCMAKE_EXPORT_COMPILE_COMMANDS=ON (automatic in wb.py)."
        if generator and "visual studio" in generator.lower():
            hint = (
                f"CMake's '{generator}' generator does not emit compile_commands.json. "
                "Install Ninja (or pass --generator Ninja) for surgical TU benchmarks on Windows."
            )
        raise FileNotFoundError(f"compile_commands.json not found at {cc_path}. {hint}")
    data = json.loads(cc_path.read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise ValueError(f"Expected JSON array in {cc_path}")
    return data


def _entry_argv(entry: dict[str, Any], *, windows: bool | None = None) -> list[str]:
    if isinstance(entry.get("arguments"), list):
        return [str(x) for x in entry["arguments"]]
    cmd = entry.get("command")
    if isinstance(cmd, str) and cmd.strip():
        return _split_compile_command(cmd, windows=windows)
    raise ValueError(f"compile_commands.json entry missing command/arguments: {entry.get('file')}")


def filter_tu_patterns_for_target(
    patterns: list[str], target_name: str, known_targets: set[str]
) -> list[str]:
    """Filter TU patterns for a target, supporting optional '<target>:<pattern>' scoping."""
    matched: list[str] = []
    for raw in patterns:
        if ":" in raw:
            prefix, rest = raw.split(":", 1)
            if prefix in known_targets:
                if prefix == target_name and rest:
                    matched.append(rest)
                continue
        matched.append(raw)
    return matched


def resolve_control_tu_for_target(
    control_tu: str | None, target_name: str, known_targets: set[str]
) -> str | None:
    """Resolve optional '<target>:<pattern>' scoping for --control-tu."""
    if not control_tu:
        return None
    if ":" in control_tu:
        prefix, rest = control_tu.split(":", 1)
        if prefix in known_targets:
            return rest if (prefix == target_name and rest) else None
    return control_tu


def select_compile_entry(entries: list[dict[str, Any]], pattern: str) -> dict[str, Any]:
    """Match a TU in compile_commands.json by exact basename, substring, or regex."""
    pat = pattern.strip()
    if not pat:
        raise ValueError("TU filter pattern must be non-empty.")

    # 1. Exact basename match on file or output
    exact = [
        e
        for e in entries
        if Path(str(e.get("file", ""))).name == pat
        or Path(str(e.get("output", ""))).name == pat
    ]
    if len(exact) == 1:
        return exact[0]
    if len(exact) > 1:
        return exact[0]

    # 2. Substring match on normalized POSIX path (file or output)
    sub = [
        e
        for e in entries
        if pat in str(e.get("file", "")).replace("\\", "/")
        or pat in str(e.get("output", "")).replace("\\", "/")
    ]
    if sub:
        return sub[0]

    # 3. Regex match fallback
    try:
        rx = re.compile(pat)
    except re.error as ex:
        raise ValueError(f"No TU matched '{pat}' and pattern is not valid regex: {ex}") from ex
    rx_matches = [
        e
        for e in entries
        if rx.search(str(e.get("file", ""))) or rx.search(str(e.get("output", "")))
    ]
    if rx_matches:
        return rx_matches[0]

    sample_files = [Path(str(e.get("file", ""))).name for e in entries[:8]]
    raise ValueError(
        f"No compile_commands.json entry matched '{pat}'. "
        f"Sample available files: {', '.join(sample_files)}"
    )


def parse_runtime_bench_output(output: str) -> tuple[dict[str, float], dict[str, str], list[str]]:
    """Parse either WB_JSON: lines (synthetic/citm) or Google Benchmark JSON output."""
    metrics: dict[str, float] = {}
    golden: dict[str, str] = {}
    errors: list[str] = []
    parsed_wb = False
    for line in output.splitlines():
        line = line.strip()
        if line.startswith("WB_JSON:"):
            payload = json.loads(line[len("WB_JSON:") :])
            for k, v in payload.get("metrics", {}).items():
                if isinstance(v, (int, float)):
                    metrics[str(k)] = float(v)
            for k, v in payload.get("golden", {}).items():
                golden[str(k)] = str(v)
            parsed_wb = True
    if not parsed_wb:
        gb_metrics, gb_errors = _parse_gbench_json(output)
        metrics.update(gb_metrics)
        errors.extend(gb_errors)
    return metrics, golden, errors


def summarize_surgical_tu(
    tu_name: str,
    variant_order: list[str],
    per_variant_samples: dict[str, list[SurgicalTUSample]],
) -> dict[str, Any]:
    """Aggregate surgical TU samples across ordered variants with deltas vs first & previous."""
    variants_out: dict[str, Any] = {}
    first_wall: float | None = None
    prev_wall: float | None = None
    first_rss: float | None = None
    prev_rss: float | None = None
    first_obj: float | None = None
    prev_obj: float | None = None

    for idx, label in enumerate(variant_order):
        samples = [s for s in per_variant_samples.get(label, []) if s.ok]
        if not samples:
            variants_out[label] = {"ok": False, "n": 0}
            continue
        wall_stats = compute_stats([s.wall_sec for s in samples])
        user_vals = [s.user_sec for s in samples if s.user_sec > 0.0]
        sys_vals = [s.sys_sec for s in samples if s.sys_sec > 0.0]
        rss_vals = [s.peak_rss_kb for s in samples]
        obj_vals = [s.object_bytes for s in samples]

        rss_med = int(round(statistics.median(rss_vals))) if any(rss_vals) else 0
        rss_min = min(rss_vals) if any(rss_vals) else 0
        rss_max = max(rss_vals) if any(rss_vals) else 0
        obj_med = int(round(statistics.median(obj_vals))) if any(obj_vals) else 0
        obj_min = min(obj_vals) if any(obj_vals) else 0
        obj_max = max(obj_vals) if any(obj_vals) else 0

        if idx == 0:
            first_wall = wall_stats.median
            first_rss = float(rss_med) if rss_med > 0 else None
            first_obj = float(obj_med) if obj_med > 0 else None

        wall_d_first = pct_delta(first_wall, wall_stats.median) if (idx > 0 and first_wall is not None) else None
        wall_d_prev = pct_delta(prev_wall, wall_stats.median) if (idx > 0 and prev_wall is not None) else None
        rss_d_first = pct_delta(first_rss, float(rss_med)) if (idx > 0 and first_rss and rss_med > 0) else None
        rss_d_prev = pct_delta(prev_rss, float(rss_med)) if (idx > 0 and prev_rss and rss_med > 0) else None
        obj_d_first = pct_delta(first_obj, float(obj_med)) if (idx > 0 and first_obj and obj_med > 0) else None
        obj_d_prev = pct_delta(prev_obj, float(obj_med)) if (idx > 0 and prev_obj and obj_med > 0) else None

        variants_out[label] = {
            "ok": True,
            "n": wall_stats.n,
            "wall_sec": asdict(wall_stats),
            "user_sec": asdict(compute_stats(user_vals)) if user_vals else None,
            "sys_sec": asdict(compute_stats(sys_vals)) if sys_vals else None,
            "peak_rss_kb": {
                "median": rss_med,
                "min": rss_min,
                "max": rss_max,
                "deterministic": rss_min == rss_max,
                "samples": rss_vals,
            },
            "object_bytes": {
                "median": obj_med,
                "min": obj_min,
                "max": obj_max,
                "deterministic": obj_min == obj_max,
                "samples": obj_vals,
            },
            "wall_delta_vs_first_pct": wall_d_first,
            "wall_delta_vs_prev_pct": wall_d_prev,
            "rss_delta_vs_first_pct": rss_d_first,
            "rss_delta_vs_prev_pct": rss_d_prev,
            "object_delta_vs_first_pct": obj_d_first,
            "object_delta_vs_prev_pct": obj_d_prev,
        }

        prev_wall = wall_stats.median
        prev_rss = float(rss_med) if rss_med > 0 else prev_rss
        prev_obj = float(obj_med) if obj_med > 0 else prev_obj

    return {"tu": tu_name, "variants": variants_out}


def compute_control_noise_floor(
    control_summary: dict[str, Any],
    variant_order: list[str],
) -> ControlNoiseFloor:
    """Compute host noise floor from a no-op / reflect-cpp-independent control TU."""
    max_spread = 0.0
    max_drift = 0.0
    rss_det = True
    obj_det = True
    variants_map = control_summary.get("variants", {})
    for idx, label in enumerate(variant_order):
        v = variants_map.get(label)
        if not v or not v.get("ok"):
            continue
        spread = float(v["wall_sec"]["spread_pct"])
        if spread > max_spread:
            max_spread = spread
        if idx > 0 and v.get("wall_delta_vs_first_pct") is not None:
            drift = abs(float(v["wall_delta_vs_first_pct"]))
            if drift > max_drift:
                max_drift = drift
        if not v["peak_rss_kb"]["deterministic"]:
            rss_det = False
        if not v["object_bytes"]["deterministic"]:
            obj_det = False

    return ControlNoiseFloor(
        tu=str(control_summary.get("tu", "")),
        max_variant_spread_pct=max_spread,
        max_cross_variant_drift_pct=max_drift,
        noise_floor_pct=max(max_spread, max_drift),
        rss_deterministic_all=rss_det,
        object_deterministic_all=obj_det,
    )


def summarize_runtime_metrics(
    variant_order: list[str],
    per_variant_runs: dict[str, list[dict[str, float]]],
) -> dict[str, dict[str, Any]]:
    """Aggregate repeated runtime benchmark dicts into median/min/max/spread/deltas per metric."""
    metric_names: set[str] = set()
    for runs in per_variant_runs.values():
        for run in runs:
            metric_names.update(run.keys())

    summary: dict[str, dict[str, Any]] = {}
    for metric in sorted(metric_names):
        variants_out: dict[str, Any] = {}
        first_med: float | None = None
        prev_med: float | None = None
        for idx, label in enumerate(variant_order):
            vals = [
                float(run[metric])
                for run in per_variant_runs.get(label, [])
                if metric in run
            ]
            if not vals:
                continue
            stats = compute_stats(vals)
            if idx == 0:
                first_med = stats.median
            d_first = pct_delta(first_med, stats.median) if (idx > 0 and first_med is not None) else None
            d_prev = pct_delta(prev_med, stats.median) if (idx > 0 and prev_med is not None) else None
            variants_out[label] = {
                **asdict(stats),
                "delta_vs_first_pct": d_first,
                "delta_vs_prev_pct": d_prev,
            }
            prev_med = stats.median
        summary[metric] = variants_out
    return summary


def format_interleaved_markdown(report: dict[str, Any]) -> str:
    """Render a clean, rigorous Markdown summary from an interleaved report payload."""
    meta = report.get("meta", {})
    variants = report.get("variants", [])
    variant_order = [v["label"] for v in variants]
    first_label = variant_order[0] if variant_order else "A"
    repeats = meta.get("repeats", 0)
    cycle_str = " -> ".join(variant_order)

    lines: list[str] = [
        (
            "# reflect-cpp Candidate-Only Benchmark & Surgical-TU Report (Reused Baseline)"
            if meta.get("non_interleaved")
            else "# reflect-cpp Interleaved Benchmark & Surgical-TU Report"
        ),
        "",
        f"- **Platform**: `{meta.get('platform', 'unknown')}`",
        f"- **Compiler**: `{meta.get('compiler', 'unknown')}` (`{meta.get('compiler_slug', '')}`)",
        f"- **Build Type**: `{meta.get('build_type', '')}` | **Mode**: `{meta.get('mode', '')}`",
        (
            f"- **Repeats (`N`)**: `{repeats}` | **Mode**: candidate-only vs reused baseline (`non-interleaved`)"
            if meta.get("non_interleaved")
            else f"- **Repeats (`N`)**: `{repeats}` | **Interleaved Cycle**: `{cycle_str}` × {repeats}"
        ),
        "",
        "## Variants",
        "",
        "| Label | Spec | Resolved Rev |",
        "| :--- | :--- | :--- |",
    ]
    for v in variants:
        lines.append(f"| `{v['label']}` | `{v['spec']}` | `{v.get('rev', '')}` |")

    # Control-TU noise floor section
    noise_floor = report.get("noise_floor")
    control_tu = report.get("control_tu")
    if noise_floor and control_tu:
        nf_pct = float(noise_floor["noise_floor_pct"])
        spread_pct = float(noise_floor["max_variant_spread_pct"])
        drift_pct = float(noise_floor["max_cross_variant_drift_pct"])
        lines.extend([
            "",
            "## Control-TU Noise Floor",
            "",
            f"- **Control TU**: `{noise_floor['tu']}`",
            f"- **Estimated Host Noise Floor**: `±{nf_pct:.2f}%` "
            f"(within-variant max spread `{spread_pct:.2f}%`, cross-variant drift `{drift_pct:.2f}%`)",
            f"- **Determinism**: Peak RSS `{'deterministic' if noise_floor['rss_deterministic_all'] else 'varied'}` | "
            f"`.o` Size `{'deterministic' if noise_floor['object_deterministic_all'] else 'varied'}`",
            "",
            f"| Variant | Median (s) | Min (s) | Max (s) | Spread % | Δ vs `{first_label}` | Δ vs Prev | Peak RSS (MiB) | `.o` Size (B) |",
            "| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        ])
        for label in variant_order:
            vd = control_tu.get("variants", {}).get(label)
            if vd is None:
                lines.append(f"| `{label}` | n/a | — | — | — | — | — | — | — |")
                continue
            if not vd.get("ok"):
                lines.append(f"| `{label}` | FAIL | — | — | — | — | — | — | — |")
                continue
            ws = vd["wall_sec"]
            rss_kb = vd["peak_rss_kb"]["median"]
            rss_str = f"{rss_kb / 1024.0:.1f}" if rss_kb > 0 else "n/a"
            obj_b = vd["object_bytes"]["median"]
            obj_str = f"{obj_b:,}" if obj_b > 0 else "n/a"
            lines.append(
                f"| `{label}` | {ws['median']:.3f} | {ws['min_val']:.3f} | {ws['max_val']:.3f} | "
                f"{ws['spread_pct']:.2f}% | {format_pct(vd.get('wall_delta_vs_first_pct'))} | "
                f"{format_pct(vd.get('wall_delta_vs_prev_pct'))} | {rss_str} | {obj_str} |"
            )

    # Surgical single-TU results
    surgical_tus: list[dict[str, Any]] = report.get("surgical_tus", [])
    if surgical_tus:
        lines.extend([
            "",
            "## Surgical Single-TU Compiles (`ccache`-stripped)",
            "",
            f"| Target | TU | Variant | Median (s) | Min (s) | Max (s) | Spread % | Δ vs `{first_label}` | Δ vs Prev | Peak RSS (MiB) | RSS Δ vs `{first_label}` | `.o` Size (B) | `.o` Δ vs `{first_label}` |",
            "| :--- | :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        ])
        for entry in surgical_tus:
            tname = entry.get("target", "")
            tu_name = entry.get("tu", "")
            for label in variant_order:
                vd = entry.get("variants", {}).get(label)
                if vd is None:
                    lines.append(
                        f"| `{tname}` | `{tu_name}` | `{label}` | n/a | — | — | — | — | — | — | — | — | — |"
                    )
                    continue
                if not vd.get("ok"):
                    lines.append(
                        f"| `{tname}` | `{tu_name}` | `{label}` | FAIL | — | — | — | — | — | — | — | — | — |"
                    )
                    continue
                ws = vd["wall_sec"]
                rss_kb = vd["peak_rss_kb"]["median"]
                rss_str = f"{rss_kb / 1024.0:.1f}" if rss_kb > 0 else "n/a"
                if rss_kb > 0 and not vd["peak_rss_kb"]["deterministic"]:
                    rss_str += "*"
                obj_b = vd["object_bytes"]["median"]
                obj_str = f"{obj_b:,}" if obj_b > 0 else "n/a"
                if obj_b > 0 and not vd["object_bytes"]["deterministic"]:
                    obj_str += "*"
                lines.append(
                    f"| `{tname}` | `{tu_name}` | `{label}` | "
                    f"{ws['median']:.3f} | {ws['min_val']:.3f} | {ws['max_val']:.3f} | "
                    f"{ws['spread_pct']:.2f}% | "
                    f"{format_pct(vd.get('wall_delta_vs_first_pct'))} | "
                    f"{format_pct(vd.get('wall_delta_vs_prev_pct'))} | "
                    f"{rss_str} | {format_pct(vd.get('rss_delta_vs_first_pct'))} | "
                    f"{obj_str} | {format_pct(vd.get('object_delta_vs_first_pct'))} |"
                )

    # Runtime benchmark results
    runtime_benches: dict[str, dict[str, dict[str, Any]]] = report.get("runtime_benchmarks", {})
    if runtime_benches:
        rt_heading = (
            "## Runtime Benchmarks (Candidate-Only vs Reused Baseline)"
            if meta.get("non_interleaved")
            else "## Runtime Benchmarks (Strictly Interleaved)"
        )
        lines.extend([
            "",
            rt_heading,
            "",
            f"| Metric | Variant | Median | Min | Max | Spread % | Δ vs `{first_label}` | Δ vs Prev |",
            "| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: |",
        ])
        for target_name, metrics_map in runtime_benches.items():
            for metric_name, per_var in metrics_map.items():
                full_metric = f"{target_name}.{metric_name}"
                for label in variant_order:
                    vd = per_var.get(label)
                    if not vd:
                        continue
                    lines.append(
                        f"| `{full_metric}` | `{label}` | "
                        f"{vd['median']:.3f} | {vd['min_val']:.3f} | {vd['max_val']:.3f} | "
                        f"{vd['spread_pct']:.2f}% | "
                        f"{format_pct(vd.get('delta_vs_first_pct'))} | "
                        f"{format_pct(vd.get('delta_vs_prev_pct'))} |"
                    )

    # Golden equivalence
    golden_mismatches: list[str] = report.get("golden_mismatches", [])
    golden_hashes: dict[str, Any] = report.get("golden_hashes", {})
    if golden_mismatches:
        lines.extend(["", "## Golden Hash Mismatches (REGRESSION)", ""])
        for m in golden_mismatches:
            lines.append(f"- {m}")
    elif golden_hashes:
        lines.extend([
            "",
            "## Golden Hash Equivalence",
            "",
            f"All `{len(golden_hashes)}` golden hash key(s) matched identically across every variant and repeat.",
        ])

    errors: list[str] = report.get("errors", [])
    if errors:
        lines.extend(["", "## Errors", ""])
        for err in errors:
            lines.append(f"- {err}")

    return "\n".join(lines) + "\n"


def write_interleaved_report(report_dir: Path, report: dict[str, Any]) -> tuple[Path, Path]:
    report_dir.mkdir(parents=True, exist_ok=True)
    md_text = format_interleaved_markdown(report)
    md_path = report_dir / "report.md"
    json_path = report_dir / "report.json"
    md_path.write_text(md_text, encoding="utf-8")
    write_issue_comment(report_dir, md_text)
    payload = {
        "schema_version": REPORT_SCHEMA_VERSION,
        "kind": "interleaved",
        "issue": report.get("meta", {}).get("issue"),
        **report,
    }
    json_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return md_path, json_path


def _execute_surgical_tu_compile(
    entry: dict[str, Any],
    *,
    repeat: int,
    variant_label: str,
    tmp_dir: Path,
    tc: Toolchain,
    env: dict[str, str],
    keep_obj: bool = False,
) -> SurgicalTUSample:
    src_file = Path(str(entry.get("file", "tu.cpp")))
    cwd = Path(str(entry.get("directory", ".")))
    tmp_dir.mkdir(parents=True, exist_ok=True)
    safe_stem = re.sub(r"[^A-Za-z0-9._-]+", "_", src_file.name)
    raw_argv = _entry_argv(entry)
    is_cl = any(_is_msvc_cl(tok) for tok in raw_argv[:2])
    obj_ext = ".obj" if is_cl else ".o"
    obj_path = tmp_dir / f"{variant_label}_r{repeat}_{safe_stem}{obj_ext}"
    pdb_path = obj_path.with_suffix(".pdb")
    time_stats_path = tmp_dir / f"{variant_label}_r{repeat}_{safe_stem}.time.txt"
    for stale in (obj_path, pdb_path, time_stats_path):
        if stale.exists():
            stale.unlink()

    cmd = strip_ccache_and_retarget(raw_argv, output_path=obj_path, depfile_path=None)
    if tc.gnu_time:
        time_flag = "-l" if (tc.platform == "macos" and Path(tc.gnu_time).name == "time") else "-v"
        exec_cmd = [tc.gnu_time, time_flag, "-o", str(time_stats_path), *cmd]
    else:
        exec_cmd = cmd

    run_env = env.copy()
    run_env["CCACHE_DISABLE"] = "1"

    t0 = time.perf_counter()
    proc = subprocess.run(
        exec_cmd,
        cwd=str(cwd),
        env=run_env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    wall_sec = time.perf_counter() - t0
    time_info = (
        parse_gnu_time_stats(time_stats_path.read_text(encoding="utf-8", errors="replace"))
        if (tc.gnu_time and time_stats_path.is_file())
        else {"peak_rss_kb": 0, "user_sec": 0.0, "sys_sec": 0.0}
    )
    obj_bytes = obj_path.stat().st_size if obj_path.is_file() else 0
    if not keep_obj:
        for artifact in (obj_path, pdb_path):
            if artifact.is_file():
                try:
                    artifact.unlink()
                except OSError:
                    pass

    ok = proc.returncode == 0
    err = "" if ok else _extract_error_tail(proc.stdout)
    return SurgicalTUSample(
        repeat=repeat,
        variant=variant_label,
        wall_sec=wall_sec,
        user_sec=float(time_info["user_sec"]),
        sys_sec=float(time_info["sys_sec"]),
        peak_rss_kb=int(time_info["peak_rss_kb"]),
        object_bytes=obj_bytes,
        ok=ok,
        error=err,
    )


def _run_runtime_bench_once(
    *,
    target: TargetConfig,
    build_dir: Path,
    eff_build_type: str,
    citm_path: Path | None,
    bench_env: dict[str, str],
    logs_root: Path,
    label: str,
    tag: str,
    extra_bench_args: list[str],
) -> tuple[bool, dict[str, float], dict[str, str], str]:
    bcmd = resolve_bench_command(
        target.bench_command, build_dir, eff_build_type, citm_path=citm_path
    )
    bcmd.extend(extra_bench_args)
    proc = subprocess.run(
        bcmd,
        cwd=str(build_dir),
        env=bench_env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    log_file = logs_root / f"bench_{target.name}_{label}_{tag}.log"
    log_file.parent.mkdir(parents=True, exist_ok=True)
    log_file.write_text(proc.stdout, encoding="utf-8")
    if proc.returncode != 0:
        return False, {}, {}, _extract_error_tail(proc.stdout)
    m, g, errs = parse_runtime_bench_output(proc.stdout)
    if errs:
        return False, m, g, "; ".join(errs)
    return True, m, g, ""


def _clear_variant_tu_deltas(stats: dict[str, Any]) -> dict[str, Any]:
    cleaned = copy.deepcopy(stats)
    for key in (
        "wall_delta_vs_first_pct",
        "wall_delta_vs_prev_pct",
        "rss_delta_vs_first_pct",
        "rss_delta_vs_prev_pct",
        "object_delta_vs_first_pct",
        "object_delta_vs_prev_pct",
    ):
        cleaned[key] = None
    return cleaned


def _merge_surgical_tu_with_cached_baseline(
    tu_name: str,
    b_samples: list[SurgicalTUSample],
    cached_a_stats: dict[str, Any] | None,
) -> dict[str, Any]:
    """Summarize candidate-only surgical TU samples and compute deltas against cached baseline A."""
    b_summary = summarize_surgical_tu(tu_name, ["B"], {"B": b_samples})
    vb = copy.deepcopy(b_summary["variants"]["B"])
    variants_out: dict[str, Any] = {}
    if isinstance(cached_a_stats, dict) and cached_a_stats.get("ok"):
        va = _clear_variant_tu_deltas(cached_a_stats)
        variants_out["A"] = va
        if vb.get("ok"):
            wa = float((va.get("wall_sec") or {}).get("median", 0.0))
            wb = float((vb.get("wall_sec") or {}).get("median", 0.0))
            wd = pct_delta(wa, wb) if wa > 0.0 else None
            vb["wall_delta_vs_first_pct"] = wd
            vb["wall_delta_vs_prev_pct"] = wd

            ra_kb = int((va.get("peak_rss_kb") or {}).get("median", 0))
            rb_kb = int((vb.get("peak_rss_kb") or {}).get("median", 0))
            rd = pct_delta(float(ra_kb), float(rb_kb)) if (ra_kb > 0 and rb_kb > 0) else None
            vb["rss_delta_vs_first_pct"] = rd
            vb["rss_delta_vs_prev_pct"] = rd

            oa = int((va.get("object_bytes") or {}).get("median", 0))
            ob = int((vb.get("object_bytes") or {}).get("median", 0))
            od = pct_delta(float(oa), float(ob)) if (oa > 0 and ob > 0) else None
            vb["object_delta_vs_first_pct"] = od
            vb["object_delta_vs_prev_pct"] = od
    variants_out["B"] = vb
    return {"tu": tu_name, "variants": variants_out}


def run_candidate_only_measurements(
    *,
    target: TargetConfig,
    variant_b: ResolvedVariant,
    tc: Toolchain,
    work_dir: Path,
    env: dict[str, str],
    mode: str,
    repeats: int,
    tu_patterns: list[str],
    control_tu: str | None,
    build_type: str,
    output_dir: Path,
    extra_bench_args: list[str] | None = None,
    cached_a_ref: str = "",
    cached_a_rev: str = "",
    cached_a_surgical_tus: dict[str, dict[str, Any]] | None = None,
    cached_a_control_tu: dict[str, Any] | None = None,
    cached_a_runtime_benchmarks: dict[str, dict[str, Any]] | None = None,
    cached_a_golden_hashes: dict[str, str] | None = None,
) -> tuple[Path, Path, bool]:
    """Run N-repeat surgical TU compiles and/or runtime benchmarks on B alone against cached A."""
    if repeats < 1:
        raise ValueError(f"repeats must be >= 1, got {repeats}")

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    report_dir = output_dir.resolve()
    logs_root = report_dir / "logs"
    surgical_tmp = report_dir / "surgical_tmp"
    eff_build_type = target.effective_build_type(build_type)
    build_dir_b = work_dir / "builds" / target.name / f"{variant_b.label}-{tc.compiler_slug}-{eff_build_type}"

    has_failure = False
    errors: list[str] = []
    runtime_benchmarks: dict[str, dict[str, dict[str, Any]]] = {}
    surgical_tus_report: list[dict[str, Any]] = []
    control_summary: dict[str, Any] | None = None
    noise_floor: ControlNoiseFloor | None = None
    golden_hashes: dict[str, dict[str, str]] = {}
    golden_mismatches: list[str] = []

    cached_tus = cached_a_surgical_tus or {}
    cached_rt = cached_a_runtime_benchmarks or {}
    cached_golden = cached_a_golden_hashes or {}
    bench_extra = list(extra_bench_args or [])

    # 1. Runtime benchmarks on B alone
    if mode in ("runtime", "both") and target.bench_command:
        citm_path = ensure_citm_catalog(work_dir) if target.needs_citm_catalog else None
        bench_env = env.copy()
        if citm_path is not None:
            bench_env["WB_CITM_CATALOG_PATH"] = str(citm_path)

        b_runs: list[dict[str, float]] = []
        for rep in range(repeats):
            print(f"[candidate-only][{target.name}] runtime rep {rep + 1}/{repeats} variant B...")
            ok, metrics, golden, err = _run_runtime_bench_once(
                target=target,
                build_dir=build_dir_b,
                eff_build_type=eff_build_type,
                citm_path=citm_path,
                bench_env=bench_env,
                logs_root=logs_root,
                label="B",
                tag=f"rep{rep}",
                extra_bench_args=bench_extra,
            )
            if not ok:
                has_failure = True
                errors.append(f"[{target.name}][B] runtime rep {rep + 1} failed: {err}")
                continue
            b_runs.append(metrics)
            for gk, gv in golden.items():
                full_gk = f"{target.name}.{gk}"
                golden_hashes.setdefault(full_gk, {})
                prev_v = golden_hashes[full_gk].get("B")
                if prev_v is not None and prev_v != gv:
                    has_failure = True
                    golden_mismatches.append(
                        f"`{full_gk}` non-deterministic within variant `B`: `{prev_v}` vs `{gv}`"
                    )
                golden_hashes[full_gk]["B"] = gv

        b_rt_summary = summarize_runtime_metrics(["B"], {"B": b_runs})
        merged_rt: dict[str, dict[str, Any]] = {}
        for metric_name, per_var_b in sorted(b_rt_summary.items()):
            vb = copy.deepcopy(per_var_b["B"])
            va_raw = cached_rt.get(metric_name)
            if isinstance(va_raw, dict) and "median" in va_raw:
                va = copy.deepcopy(va_raw)
                va["delta_vs_first_pct"] = None
                va["delta_vs_prev_pct"] = None
                d = pct_delta(float(va["median"]), float(vb["median"]))
                vb["delta_vs_first_pct"] = d
                vb["delta_vs_prev_pct"] = d
                merged_rt[metric_name] = {"A": va, "B": vb}
            else:
                merged_rt[metric_name] = {"B": vb}
        if merged_rt:
            runtime_benchmarks[target.name] = merged_rt

        # Merge cached A golden hashes for cross-variant verification
        for full_gk, val_a in sorted(cached_golden.items()):
            if full_gk in golden_hashes:
                golden_hashes[full_gk]["A"] = str(val_a)

    # 2. Surgical single-TU compiles on B alone
    if mode in ("tu", "both") and not has_failure:
        known_target_names = {target.name}
        active_tus = filter_tu_patterns_for_target(
            list(tu_patterns), target.name, known_target_names
        )
        target_control_tu = resolve_control_tu_for_target(
            control_tu, target.name, known_target_names
        )
        if active_tus or target_control_tu:
            cc_b = load_compile_commands(build_dir_b, generator=tc.generator)

            if target_control_tu:
                ctrl_entry = select_compile_entry(cc_b, target_control_tu)
                ctrl_name = Path(str(ctrl_entry.get("file", target_control_tu))).name
                ctrl_samples_b: list[SurgicalTUSample] = []
                for rep in range(repeats):
                    print(
                        f"[candidate-only][control:{ctrl_name}] compile rep {rep + 1}/{repeats} variant B..."
                    )
                    s = _execute_surgical_tu_compile(
                        ctrl_entry,
                        repeat=rep,
                        variant_label="B",
                        tmp_dir=surgical_tmp / "control",
                        tc=tc,
                        env=env,
                    )
                    ctrl_samples_b.append(s)
                    if not s.ok:
                        has_failure = True
                        errors.append(f"[control:{ctrl_name}][B] rep {rep + 1} failed: {s.error}")

                cached_ctrl_stats: dict[str, Any] | None = None
                if isinstance(cached_a_control_tu, dict):
                    if cached_a_control_tu.get("tu") == ctrl_name and isinstance(
                        cached_a_control_tu.get("stats"), dict
                    ):
                        cached_ctrl_stats = cached_a_control_tu["stats"]
                control_summary = _merge_surgical_tu_with_cached_baseline(
                    ctrl_name, ctrl_samples_b, cached_ctrl_stats
                )
                ctrl_order = (
                    ["A", "B"] if "A" in control_summary.get("variants", {}) else ["B"]
                )
                noise_floor = compute_control_noise_floor(control_summary, ctrl_order)

            for tu_pat in active_tus:
                tu_entry = select_compile_entry(cc_b, tu_pat)
                tu_name = Path(str(tu_entry.get("file", tu_pat))).name
                tu_samples_b: list[SurgicalTUSample] = []
                for rep in range(repeats):
                    print(
                        f"[candidate-only][{target.name}:{tu_name}] compile rep {rep + 1}/{repeats} variant B..."
                    )
                    s = _execute_surgical_tu_compile(
                        tu_entry,
                        repeat=rep,
                        variant_label="B",
                        tmp_dir=surgical_tmp / target.name,
                        tc=tc,
                        env=env,
                    )
                    tu_samples_b.append(s)
                    if not s.ok:
                        has_failure = True
                        errors.append(
                            f"[{target.name}:{tu_name}][B] rep {rep + 1} failed: {s.error}"
                        )
                summary = _merge_surgical_tu_with_cached_baseline(
                    tu_name, tu_samples_b, cached_tus.get(tu_name)
                )
                summary["target"] = target.name
                surgical_tus_report.append(summary)

    # Cross-variant golden hash comparison
    for gk, by_var in sorted(golden_hashes.items()):
        unique_vals = set(by_var.values())
        if len(unique_vals) > 1:
            has_failure = True
            ordered_items = [(lbl, by_var[lbl]) for lbl in ("A", "B") if lbl in by_var]
            detail = ", ".join(f"{lbl}=`{val}`" for lbl, val in ordered_items)
            golden_mismatches.append(f"`{gk}` mismatch across variants: {detail}")

    variants_list: list[dict[str, Any]] = [
        {
            "label": "A",
            "spec": cached_a_ref or "reused-baseline",
            "rev": cached_a_rev,
            "path": "",
            "is_local": False,
            "reused": True,
        },
        {
            "label": "B",
            "spec": variant_b.spec,
            "rev": variant_b.rev,
            "path": str(variant_b.path),
            "is_local": variant_b.is_local,
        },
    ]

    report_payload: dict[str, Any] = {
        "meta": {
            "timestamp": stamp,
            "platform": tc.platform,
            "compiler": compiler_version(tc.cxx, env),
            "compiler_slug": tc.compiler_slug,
            "generator": tc.generator,
            "build_type": build_type,
            "mode": mode,
            "repeats": repeats,
            "warmup": 0,
            "targets": [target.name],
            "skip_build": True,
            "issue": None,
            "preset": None,
            "non_interleaved": True,
            "baseline_source": "reused",
        },
        "non_interleaved": True,
        "variants": variants_list,
        "schedule": [{"repeat": rep, "variant": "B"} for rep in range(repeats)],
        "control_tu": control_summary,
        "noise_floor": asdict(noise_floor) if noise_floor is not None else None,
        "surgical_tus": surgical_tus_report,
        "runtime_benchmarks": runtime_benchmarks,
        "golden_hashes": golden_hashes,
        "golden_mismatches": golden_mismatches,
        "errors": errors,
        "has_failure": has_failure,
    }
    md_path, json_path = write_interleaved_report(report_dir, report_payload)
    return md_path, json_path, has_failure


def run_interleaved(
    *,
    corpus: CorpusConfig,
    root: Path,
    work_dir: Path,
    tc: Toolchain,
    env: dict[str, str],
    variant_specs: list[VariantSpec],
    target_names: list[str],
    mode: str,
    repeats: int,
    warmup: int,
    tu_patterns: list[str],
    control_tu: str | None,
    build_type: str,
    requested_jobs: int | None,
    clean: bool,
    use_ccache: bool,
    no_vcpkg: bool,
    refresh: bool,
    skip_build: bool,
    extra_cmake_args: list[str],
    extra_bench_args: list[str],
    results_dir: Path | None = None,
    output_dir: Path | None = None,
    issue: str | None = None,
    run_prefix: str = "interleaved",
    preset: str | None = None,
) -> tuple[Path, Path, bool]:
    """Run strictly interleaved N-repeat runtime benchmarks and/or surgical TU compiles."""
    targets = select_targets(
        corpus,
        platform=tc.platform,
        names=target_names or ["synthetic"],
        include_unsupported=False,
    )
    if not targets:
        raise ValueError("No matching targets selected for interleaved run.")

    resolved_variants: list[ResolvedVariant] = [
        resolve_reflect_cpp_variant(
            vs.label, vs.spec, corpus.reflect_cpp, work_dir, env, refresh=refresh
        )
        for vs in variant_specs
    ]
    variant_order = [v.label for v in resolved_variants]
    variant_by_label = {v.label: v for v in resolved_variants}

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    base_results_dir = results_dir.resolve() if results_dir is not None else (root / "results")
    report_dir = (
        output_dir.resolve()
        if output_dir is not None
        else (base_results_dir / f"{run_prefix}-{stamp}-{tc.compiler_slug}-{build_type}")
    )
    logs_root = report_dir / "logs"
    surgical_tmp = report_dir / "surgical_tmp"

    print(f"=== refl-cpp-workbench Interleaved Run ({stamp}) ===")
    for v in resolved_variants:
        print(f"  Variant {v.label:<6}: {v.spec} -> {v.path} ({v.rev})")
    print(f"  Targets       : {', '.join(t.name for t in targets)}")
    print(
        f"  Mode/Repeats  : mode={mode} | N={repeats} | warmup={warmup} | "
        f"schedule={' -> '.join(variant_order)}"
    )
    print(f"  Compiler      : {compiler_version(tc.cxx, env)} | {build_type}\n")

    if repeats < 3:
        print(f"WARNING: --repeats={repeats} (< 3). Use N >= 3 for statistically rigorous medians.")

    has_failure = False
    errors: list[str] = []
    runtime_benchmarks: dict[str, dict[str, dict[str, Any]]] = {}
    surgical_tus_report: list[dict[str, Any]] = []
    control_summary: dict[str, Any] | None = None
    noise_floor: ControlNoiseFloor | None = None
    golden_hashes: dict[str, dict[str, str]] = {}
    golden_mismatches: list[str] = []

    schedule = build_interleaved_schedule(variant_order, repeats)

    for target in targets:
        eff_build_type = target.effective_build_type(build_type)
        eff_jobs = resolve_target_jobs(target, requested_jobs, build_type)
        build_dirs: dict[str, Path] = {}

        base_checkout = ensure_target_checkout(target, root, work_dir, env) if not skip_build else None
        for var in resolved_variants:
            bdir = work_dir / "builds" / target.name / f"{var.label}-{tc.compiler_slug}-{eff_build_type}"
            build_dirs[var.label] = bdir
            if not skip_build:
                plan = prepare_injection(
                    target=target,
                    base_checkout=base_checkout,
                    variant=var,
                    tc=tc,
                    work_dir=work_dir,
                    build_type=build_type,
                    jobs=eff_jobs,
                    env=env,
                    no_vcpkg=no_vcpkg,
                    corpus_root=root,
                    clean=clean,
                )
                # Build once per variant (skipping ctest; benchmarks/surgical TUs run interleaved below)
                res = run_target_variant(
                    target=target,
                    variant=var,
                    plan=plan,
                    tc=tc,
                    work_dir=work_dir,
                    logs_root=logs_root,
                    env=env,
                    build_type=build_type,
                    jobs=eff_jobs,
                    clean=clean,
                    use_ccache=use_ccache,
                    time_trace=False,
                    skip_tests=True,
                    extra_cmake_args=extra_cmake_args,
                )
                if not res.configure_ok or not res.build_ok:
                    has_failure = True
                    errors.append(f"[{target.name}][{var.label}] build prep failed: {res.error_summary}")

        # 1. Runtime benchmarks (strictly interleaved A, B, C, A, B, C, ...)
        if mode in ("runtime", "both") and target.bench_command and not has_failure:
            citm_path = ensure_citm_catalog(work_dir) if target.needs_citm_catalog else None
            bench_env = env.copy()
            if citm_path is not None:
                bench_env["WB_CITM_CATALOG_PATH"] = str(citm_path)

            def _run_bench_once(label: str, tag: str) -> tuple[bool, dict[str, float], dict[str, str], str]:
                return _run_runtime_bench_once(
                    target=target,
                    build_dir=build_dirs[label],
                    eff_build_type=eff_build_type,
                    citm_path=citm_path,
                    bench_env=bench_env,
                    logs_root=logs_root,
                    label=label,
                    tag=tag,
                    extra_bench_args=extra_bench_args,
                )

            for w in range(warmup):
                for label in variant_order:
                    print(f"[interleaved][{target.name}] warmup {w + 1}/{warmup} variant {label}...")
                    _run_bench_once(label, f"warmup{w}")

            per_var_runs: dict[str, list[dict[str, float]]] = {lbl: [] for lbl in variant_order}
            for rep, label in schedule:
                print(f"[interleaved][{target.name}] runtime rep {rep + 1}/{repeats} variant {label}...")
                ok, metrics, golden, err = _run_bench_once(label, f"rep{rep}")
                if not ok:
                    has_failure = True
                    errors.append(f"[{target.name}][{label}] runtime rep {rep + 1} failed: {err}")
                    continue
                per_var_runs[label].append(metrics)
                for gk, gv in golden.items():
                    full_gk = f"{target.name}.{gk}"
                    golden_hashes.setdefault(full_gk, {})
                    prev_v = golden_hashes[full_gk].get(label)
                    if prev_v is not None and prev_v != gv:
                        has_failure = True
                        golden_mismatches.append(
                            f"`{full_gk}` non-deterministic within variant `{label}`: `{prev_v}` vs `{gv}`"
                        )
                    golden_hashes[full_gk][label] = gv

            runtime_benchmarks[target.name] = summarize_runtime_metrics(variant_order, per_var_runs)

        # 2. Surgical single-TU compiles (strictly interleaved A, B, C, A, B, C, ...)
        if mode in ("tu", "both") and not has_failure:
            known_target_names = {t.name for t in targets}
            active_tus = filter_tu_patterns_for_target(
                list(tu_patterns), target.name, known_target_names
            )
            target_control_tu = resolve_control_tu_for_target(
                control_tu, target.name, known_target_names
            )
            if not active_tus and not target_control_tu:
                if mode == "tu" and not tu_patterns:
                    raise ValueError(
                        "Surgical TU mode requires at least one --tu <pattern> matching compile_commands.json."
                    )
                continue

            cc_by_variant: dict[str, list[dict[str, Any]]] = {}
            for label in variant_order:
                cc_by_variant[label] = load_compile_commands(build_dirs[label], generator=tc.generator)

            # Optional control TU runs in the exact same interleaved cycle pattern
            if target_control_tu and control_summary is None:
                ctrl_entries = {
                    label: select_compile_entry(cc_by_variant[label], target_control_tu)
                    for label in variant_order
                }
                ctrl_name = Path(
                    str(ctrl_entries[variant_order[0]].get("file", target_control_tu))
                ).name
                ctrl_samples: dict[str, list[SurgicalTUSample]] = {lbl: [] for lbl in variant_order}
                for w in range(warmup):
                    for label in variant_order:
                        print(f"[interleaved][control:{ctrl_name}] warmup {w + 1}/{warmup} variant {label}...")
                        _execute_surgical_tu_compile(
                            ctrl_entries[label],
                            repeat=-1 - w,
                            variant_label=label,
                            tmp_dir=surgical_tmp / "control",
                            tc=tc,
                            env=env,
                        )
                for rep, label in schedule:
                    print(
                        f"[interleaved][control:{ctrl_name}] compile rep {rep + 1}/{repeats} variant {label}..."
                    )
                    s = _execute_surgical_tu_compile(
                        ctrl_entries[label],
                        repeat=rep,
                        variant_label=label,
                        tmp_dir=surgical_tmp / "control",
                        tc=tc,
                        env=env,
                    )
                    ctrl_samples[label].append(s)
                    if not s.ok:
                        has_failure = True
                        errors.append(f"[control:{ctrl_name}][{label}] rep {rep + 1} failed: {s.error}")
                control_summary = summarize_surgical_tu(ctrl_name, variant_order, ctrl_samples)
                noise_floor = compute_control_noise_floor(control_summary, variant_order)

            for tu_pat in active_tus:
                tu_entries = {
                    label: select_compile_entry(cc_by_variant[label], tu_pat)
                    for label in variant_order
                }
                tu_name = Path(str(tu_entries[variant_order[0]].get("file", tu_pat))).name
                tu_samples: dict[str, list[SurgicalTUSample]] = {lbl: [] for lbl in variant_order}
                for w in range(warmup):
                    for label in variant_order:
                        print(f"[interleaved][{target.name}:{tu_name}] warmup {w + 1}/{warmup} variant {label}...")
                        _execute_surgical_tu_compile(
                            tu_entries[label],
                            repeat=-1 - w,
                            variant_label=label,
                            tmp_dir=surgical_tmp / target.name,
                            tc=tc,
                            env=env,
                        )
                for rep, label in schedule:
                    print(
                        f"[interleaved][{target.name}:{tu_name}] compile rep {rep + 1}/{repeats} variant {label}..."
                    )
                    s = _execute_surgical_tu_compile(
                        tu_entries[label],
                        repeat=rep,
                        variant_label=label,
                        tmp_dir=surgical_tmp / target.name,
                        tc=tc,
                        env=env,
                    )
                    tu_samples[label].append(s)
                    if not s.ok:
                        has_failure = True
                        errors.append(
                            f"[{target.name}:{tu_name}][{label}] rep {rep + 1} failed: {s.error}"
                        )
                summary = summarize_surgical_tu(tu_name, variant_order, tu_samples)
                summary["target"] = target.name
                surgical_tus_report.append(summary)

    # Cross-variant golden hash comparison
    for gk, by_var in sorted(golden_hashes.items()):
        unique_vals = set(by_var.values())
        if len(unique_vals) > 1:
            has_failure = True
            detail = ", ".join(f"{lbl}=`{val}`" for lbl, val in by_var.items())
            golden_mismatches.append(f"`{gk}` mismatch across variants: {detail}")

    report_payload: dict[str, Any] = {
        "meta": {
            "timestamp": stamp,
            "platform": tc.platform,
            "compiler": compiler_version(tc.cxx, env),
            "compiler_slug": tc.compiler_slug,
            "generator": tc.generator,
            "build_type": build_type,
            "mode": mode,
            "repeats": repeats,
            "warmup": warmup,
            "targets": [t.name for t in targets],
            "skip_build": skip_build,
            "issue": issue,
            "preset": preset,
        },
        "variants": [
            {
                "label": v.label,
                "spec": v.spec,
                "rev": v.rev,
                "path": str(v.path),
                "is_local": v.is_local,
            }
            for v in resolved_variants
        ],
        "schedule": [{"repeat": rep, "variant": lbl} for rep, lbl in schedule],
        "control_tu": control_summary,
        "noise_floor": asdict(noise_floor) if noise_floor is not None else None,
        "surgical_tus": surgical_tus_report,
        "runtime_benchmarks": runtime_benchmarks,
        "golden_hashes": golden_hashes,
        "golden_mismatches": golden_mismatches,
        "errors": errors,
        "has_failure": has_failure,
    }
    md_path, json_path = write_interleaved_report(report_dir, report_payload)
    return md_path, json_path, has_failure
