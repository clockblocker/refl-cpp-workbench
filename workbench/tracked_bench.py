from __future__ import annotations

import copy
import json
import os
import platform
import re
import shlex
import shutil
import subprocess
import tempfile
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .build import RunResult, run_target_variant
from .config import CorpusConfig, TargetConfig, select_targets
from .env import (
    HostResources,
    Toolchain,
    check_target_host_compatibility,
    compiler_version,
    detect_host_resources,
    find_vcpkg_toolchain,
    resolve_target_jobs,
)
from .git_ops import ResolvedVariant, ensure_target_checkout, resolve_reflect_cpp_variant
from .inject import prepare_injection
from .interleaved import VariantSpec, format_pct, pct_delta, run_interleaved
from .queue_manifest import (
    DEFAULT_MANIFEST_REL,
    load_manifest,
    render_agent_comment,
    render_pr_body,
    save_manifest,
    sync_comment,
    validate_manifest,
)
from .report import (
    GITHUB_COMMENT_MAX_CHARS,
    _compute_per_test_diff,
    _fmt_bytes,
    _fmt_mib_from_kb,
    _pct,
    _status_badge,
)

TRACKED_BENCH_SCHEMA_VERSION = 1
DEFAULT_ISSUE_REPO = "clockblocker/refl-cpp-workbench"
DEFAULT_CANDIDATE_REF = "origin/upstream-queue"

HISTORY_START_MARKER = "<!-- tracked-bench-history:start -->"
HISTORY_END_MARKER = "<!-- tracked-bench-history:end -->"
HISTORY_TABLE_HEADER = (
    "| Date | Platform & Compiler | Candidate → Base | Build Δ | Peak RSS Δ | Total `.o` Δ | Tests | Receipt |\n"
    "| :--- | :--- | :--- | ---: | ---: | ---: | :--- | :--- |"
)

HEAVY_TARGET_RAM_THRESHOLD_GIB = 3.5
HEAVY_TARGET_LOW_RAM_HOST_GIB = 16.5
HEAVY_TARGET_LOW_RAM_JOB_CAP = 3

# Golden hashes that track schema text rather than wire-format data equivalence;
# cross-variant diffs are reported as informational notes rather than hard regressions
# (e.g. intentional JSON Schema improvements such as TaggedUnion oneOf).
INFORMATIONAL_GOLDEN_KEYS = frozenset({"schema_fnv1a"})

_HEX_SHA_PREFIX_RE = re.compile(r"^([0-9a-fA-F]{7,40})")


def consumer_issue_marker(target_name: str) -> str:
    return f"<!-- tracked-bench-consumer: {target_name} -->"


def pr_header_markers(platform_id: str) -> tuple[str, str]:
    slug = re.sub(r"[^a-z0-9._-]+", "-", platform_id.lower()).strip("-") or "host"
    return (
        f"<!-- tracked-bench:{slug}:start -->",
        f"<!-- tracked-bench:{slug}:end -->",
    )


def parse_target_list(raw_targets: list[str] | None) -> list[str]:
    """Parse repeatable and/or comma-separated target names preserving order and uniqueness."""
    if not raw_targets:
        return []
    out: list[str] = []
    seen: set[str] = set()
    for item in raw_targets:
        for tok in item.split(","):
            name = tok.strip()
            if name and name not in seen:
                seen.add(name)
                out.append(name)
    return out


def resolve_tracked_jobs(
    target: TargetConfig,
    requested_jobs: int | None,
    build_type: str,
    host: HostResources,
    *,
    cap_heavy_targets: bool = True,
) -> int:
    """Resolve safe per-target jobs, capping heavy targets (e.g. slang-server) on <=16 GiB RAM."""
    eff_jobs = resolve_target_jobs(
        target,
        requested_jobs,
        build_type,
        cpus=host.cpu_count,
        mem_gib=host.available_ram_gib,
    )
    ram_per_job = target.ram_per_job_for_build_type(build_type) or 0.0
    if (
        cap_heavy_targets
        and host.total_ram_gib <= HEAVY_TARGET_LOW_RAM_HOST_GIB
        and ram_per_job >= HEAVY_TARGET_RAM_THRESHOLD_GIB
    ):
        eff_jobs = min(eff_jobs, HEAVY_TARGET_LOW_RAM_JOB_CAP)
    return max(1, eff_jobs)


def _tool_version_line(exe: str | None, args: list[str], env: dict[str, str]) -> str:
    if not exe:
        return "unavailable"
    try:
        proc = subprocess.run(
            [exe, *args],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            timeout=10,
        )
        for line in proc.stdout.splitlines():
            line = line.strip()
            if line:
                return line
    except Exception:
        pass
    return "unavailable"


def _git_output(args: list[str], cwd: Path, env: dict[str, str]) -> str:
    try:
        proc = subprocess.run(
            ["git", *args],
            cwd=str(cwd),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
        )
        if proc.returncode == 0:
            return proc.stdout.strip()
    except Exception:
        pass
    return ""


def _resolve_full_sha(var: ResolvedVariant, env: dict[str, str]) -> str:
    if var.path.exists():
        sha = _git_output(["rev-parse", "--verify", "HEAD^{commit}"], var.path, env)
        if sha:
            return sha.lower()
    m = _HEX_SHA_PREFIX_RE.match(var.rev.strip())
    return m.group(1).lower() if m else var.rev.strip()


def _normalize_hex_sha(raw: str, length: int = 8) -> str:
    m = _HEX_SHA_PREFIX_RE.match(raw.strip())
    if m:
        return m.group(1).lower()[:length]
    return "00000000"[:length]


def short_compiler_label(compiler_full: str, compiler_slug: str = "") -> str:
    """Distill a full compiler --version line into a compact human label (e.g. AppleClang 17.0.0)."""
    text = compiler_full.strip()
    m = re.search(r"Apple\s+clang\s+version\s+([0-9]+(?:\.[0-9]+)*)", text, re.IGNORECASE)
    if m:
        return f"AppleClang {m.group(1)}"
    m = re.search(r"\bclang\s+version\s+([0-9]+(?:\.[0-9]+)*)", text, re.IGNORECASE)
    if m:
        return f"Clang {m.group(1)}"
    m = re.search(r"\bg\+\+.*?\b([0-9]+\.[0-9]+(?:\.[0-9]+)?)\b", text, re.IGNORECASE)
    if m:
        return f"GCC {m.group(1)}"
    m = re.search(r"Version\s+([0-9]+\.[0-9]+(?:\.[0-9]+)?)\s+for", text, re.IGNORECASE)
    if m:
        return f"MSVC {m.group(1)}"
    return compiler_slug or text or "unknown"


def _detect_machine_info(tc: Toolchain, host: HostResources) -> dict[str, Any]:
    plat = tc.platform
    arch = platform.machine() or "unknown"
    ram_rounded = max(1, int(round(host.total_ram_gib)))
    os_name = platform.system() or plat
    os_version = platform.release()
    os_build = ""
    cpu_brand = platform.processor() or arch

    if plat == "macos":
        os_name = "macOS"
        try:
            os_version = subprocess.check_output(
                ["sw_vers", "-productVersion"], text=True, timeout=5
            ).strip()
        except Exception:
            os_version = platform.mac_ver()[0] or os_version
        try:
            os_build = subprocess.check_output(
                ["sw_vers", "-buildVersion"], text=True, timeout=5
            ).strip()
        except Exception:
            os_build = ""
        try:
            brand = subprocess.check_output(
                ["sysctl", "-n", "machdep.cpu.brand_string"], text=True, timeout=5
            ).strip()
            if brand:
                cpu_brand = brand
        except Exception:
            pass
        build_part = f" ({os_build})" if os_build else ""
        summary = (
            f"{cpu_brand} ({host.cpu_count} cores, {ram_rounded} GiB RAM), "
            f"macOS {os_version}{build_part} {arch}"
        )
        platform_id = f"macos-{arch.lower()}"
        platform_label = f"macOS {arch}"
    elif plat == "linux":
        os_name = "Linux"
        os_build = platform.release()
        try:
            for line in Path("/etc/os-release").read_text(encoding="utf-8").splitlines():
                if line.startswith("PRETTY_NAME="):
                    os_version = line.split("=", 1)[1].strip().strip('"')
                    break
        except Exception:
            pass
        try:
            for line in Path("/proc/cpuinfo").read_text(encoding="utf-8").splitlines():
                if line.lower().startswith("model name"):
                    cpu_brand = line.split(":", 1)[1].strip()
                    break
        except Exception:
            pass
        summary = (
            f"{cpu_brand} ({host.cpu_count} cores, {ram_rounded} GiB RAM), "
            f"{os_version} (kernel {os_build}) {arch}"
        )
        platform_id = f"linux-{arch.lower()}"
        platform_label = f"Linux {arch}"
    else:
        os_name = "Windows"
        os_version = platform.version()
        summary = (
            f"{cpu_brand} ({host.cpu_count} cores, {ram_rounded} GiB RAM), "
            f"Windows {os_version} {arch}"
        )
        platform_id = f"windows-{arch.lower()}"
        platform_label = f"Windows {arch}"

    return {
        "platform": plat,
        "platform_id": platform_id,
        "platform_label": platform_label,
        "os_name": os_name,
        "os_version": os_version,
        "os_build": os_build,
        "arch": arch,
        "cpu_brand": cpu_brand,
        "logical_cores": host.cpu_count,
        "total_ram_gib": round(host.total_ram_gib, 2),
        "available_ram_gib": round(host.available_ram_gib, 2),
        "usable_ram_gib": round(host.usable_ram_gib, 2),
        "free_disk_gib": round(host.free_disk_gib, 2) if host.free_disk_gib is not None else None,
        "summary": summary,
    }


def _collect_queue_provenance(
    root: Path,
    work_dir: Path,
    base_sha: str,
    candidate_sha: str,
    env: dict[str, str],
    manifest_path: Path | None = None,
) -> dict[str, Any] | None:
    mpath = manifest_path if manifest_path is not None else (root / DEFAULT_MANIFEST_REL)
    if not mpath.is_file():
        return None
    try:
        data = load_manifest(mpath)
    except Exception:
        return None

    pr = data.get("pr", {})
    items = data.get("items", [])
    merged = data.get("merged", [])
    commit_count: int | None = None
    mirror = work_dir / "reflect-cpp" / "mirror.git"
    if mirror.exists() and base_sha and candidate_sha:
        raw_cnt = _git_output(
            ["rev-list", "--count", f"{base_sha}..{candidate_sha}"], mirror, env
        )
        if raw_cnt.isdigit():
            commit_count = int(raw_cnt)
    if commit_count is None:
        total = 0
        for bucket in (items, merged):
            for it in bucket:
                commits = it.get("commits")
                total += len(commits) if isinstance(commits, list) and commits else 1
        commit_count = total

    try:
        rel_manifest = mpath.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        rel_manifest = mpath.as_posix()

    return {
        "manifest_path": rel_manifest,
        "pr_repo": pr.get("repo", "clockblocker/reflect-cpp"),
        "pr_number": pr.get("number"),
        "branch": pr.get("branch", DEFAULT_CANDIDATE_REF),
        "base": pr.get("base", "origin/main"),
        "active_items": len(items),
        "merged_items": len(merged),
        "commit_count": commit_count,
    }


def collect_provenance(
    *,
    root: Path,
    work_dir: Path,
    tc: Toolchain,
    host: HostResources,
    env: dict[str, str],
    var_a: ResolvedVariant,
    var_b: ResolvedVariant,
    build_type: str,
    requested_jobs: int | None,
    no_ccache: bool,
    no_vcpkg: bool,
    manifest_path: Path | None = None,
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    """Capture full run provenance: dates, pinned SHAs, queue state, machine, and toolchain."""
    dt = now_utc or datetime.now(timezone.utc)
    stamp = dt.strftime("%Y%m%dT%H%M%SZ")
    date_str = dt.strftime("%Y-%m-%d")
    iso_str = dt.strftime("%Y-%m-%dT%H:%M:%SZ")

    base_sha = _resolve_full_sha(var_a, env)
    cand_sha = _resolve_full_sha(var_b, env)
    base_short = base_sha[:12] if len(base_sha) >= 12 else var_a.rev
    cand_short = cand_sha[:12] if len(cand_sha) >= 12 else var_b.rev

    comp_full = compiler_version(tc.cxx, env)
    cmake_ver = _tool_version_line(tc.cmake, ["--version"], env)
    ninja_ver = _tool_version_line(tc.ninja, ["--version"], env) if tc.ninja else "unavailable"
    if no_ccache:
        ccache_state = "off"
    elif tc.compiler_launcher:
        ccache_state = _tool_version_line(tc.compiler_launcher, ["--version"], env)
    else:
        ccache_state = "off (unavailable)"

    vcpkg_tc = find_vcpkg_toolchain(env)
    if no_vcpkg:
        vcpkg_state = "off (--no-vcpkg)"
    elif vcpkg_tc is not None:
        vcpkg_exe = shutil.which("vcpkg", path=env.get("PATH") or env.get("Path"))
        vcpkg_state = (
            _tool_version_line(vcpkg_exe, ["--version"], env)
            if vcpkg_exe
            else str(vcpkg_tc.parents[2])
        )
    else:
        vcpkg_state = "off (not found)"

    wb_sha = _git_output(["rev-parse", "--short=12", "HEAD"], root, env) or "unknown"
    queue_info = _collect_queue_provenance(
        root, work_dir, base_sha, cand_sha, env, manifest_path=manifest_path
    )
    machine = _detect_machine_info(tc, host)

    return {
        "run_id": f"{stamp}-{tc.compiler_slug}-{build_type}",
        "date": date_str,
        "timestamp": stamp,
        "timestamp_iso": iso_str,
        "base_ref": var_a.spec,
        "base_sha": base_sha,
        "base_short_sha": base_short,
        "candidate_ref": var_b.spec,
        "candidate_sha": cand_sha,
        "candidate_short_sha": cand_short,
        "queue": queue_info,
        "machine": machine,
        "toolchain": {
            "compiler": comp_full,
            "compiler_short": short_compiler_label(comp_full, tc.compiler_slug),
            "compiler_slug": tc.compiler_slug,
            "cxx": tc.cxx or "unknown",
            "cmake": cmake_ver,
            "ninja": ninja_ver,
            "generator": tc.generator,
            "ccache": ccache_state,
            "vcpkg": vcpkg_state,
            "build_type": build_type,
            "jobs": str(requested_jobs) if requested_jobs is not None else "adaptive",
            "workbench_sha": wb_sha,
        },
    }


def build_repro_command(
    provenance: dict[str, Any],
    targets: list[str],
    *,
    interleaved_runs: int,
    no_vcpkg: bool,
    no_ccache: bool,
    clean_between_targets: bool,
    cmake_args: list[str] | None = None,
) -> str:
    tc = provenance.get("toolchain", {})
    parts = [
        "refl-wb",
        "tracked-bench",
        provenance.get("candidate_sha") or provenance.get("candidate_ref", DEFAULT_CANDIDATE_REF),
        "--base",
        provenance.get("base_sha") or provenance.get("base_ref", "origin/main"),
    ]
    if targets:
        parts.extend(["--targets", ",".join(targets)])
    cxx = tc.get("cxx")
    if cxx and cxx != "unknown":
        parts.extend(["--compiler", cxx])
    parts.extend(["--build-type", str(tc.get("build_type", "Release"))])
    jobs = tc.get("jobs")
    if jobs and jobs != "adaptive":
        parts.extend(["--jobs", str(jobs)])
    parts.extend(["--interleaved-runs", str(interleaved_runs)])
    if no_vcpkg:
        parts.append("--no-vcpkg")
    if not no_ccache:
        parts.append("--ccache")
    if not clean_between_targets:
        parts.append("--no-clean-between-targets")
    for ca in cmake_args or []:
        parts.extend(["--cmake-arg", ca])
    return " ".join(shlex.quote(p) for p in parts)


def _is_informational_golden_key(key: str) -> bool:
    leaf = key.rsplit(".", 1)[-1]
    return leaf in INFORMATIONAL_GOLDEN_KEYS


def _format_ref_with_sha(ref: str, short_sha: str, full_sha: str) -> str:
    ref_clean = ref.strip()
    if ref_clean.lower() in (full_sha.lower(), short_sha.lower()):
        return f"`{short_sha}` (full `{full_sha}`)"
    return f"`{ref_clean}` (`{short_sha}`, full `{full_sha}`)"


def summarize_consumer_ab(
    target: TargetConfig,
    ra: RunResult,
    rb: RunResult,
    *,
    jobs: int,
    interleaved: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compute structured A/B metrics, regressions, and deltas for one consumer target."""
    tdiff = _compute_per_test_diff(ra, rb)
    golden_mismatches: list[str] = []
    golden_notes: list[str] = []
    for k in sorted(set(ra.golden_hashes) | set(rb.golden_hashes)):
        va = ra.golden_hashes.get(k)
        vb = rb.golden_hashes.get(k)
        if va != vb:
            entry = f"`{target.name}.{k}`: A=`{va}` vs B=`{vb}`"
            if _is_informational_golden_key(k):
                golden_notes.append(entry)
            else:
                golden_mismatches.append(entry)

    has_regression = False
    if ra.configure_ok and not rb.configure_ok:
        has_regression = True
    if ra.build_ok and not rb.build_ok:
        has_regression = True
    if ra.test_ok is True and rb.test_ok is False:
        has_regression = True
    if tdiff["newly_failing"] or tdiff["vanished_passing"]:
        has_regression = True
    if ra.test_ok is not None and rb.test_ok is not None and rb.tests_total < ra.tests_total:
        has_regression = True
    if golden_mismatches:
        has_regression = True

    has_failure = (
        not ra.configure_ok
        or not ra.build_ok
        or not rb.configure_ok
        or not rb.build_ok
        or ra.test_ok is False
        or rb.test_ok is False
        or has_regression
    )

    binary_deltas: dict[str, float | None] = {}
    for k in sorted(set(ra.binary_sizes) & set(rb.binary_sizes)):
        binary_deltas[k] = pct_delta(float(ra.binary_sizes[k]), float(rb.binary_sizes[k]))

    bench_deltas: dict[str, float | None] = {}
    for k in sorted(set(ra.bench_metrics) & set(rb.bench_metrics)):
        bench_deltas[k] = pct_delta(float(ra.bench_metrics[k]), float(rb.bench_metrics[k]))

    return {
        "target": target.name,
        "tier": target.tier,
        "kind": target.kind,
        "repo": target.repo,
        "rev": target.rev,
        "injection": target.injection,
        "notes": target.notes,
        "jobs": jobs,
        "status_a": _status_badge(ra),
        "status_b": _status_badge(rb),
        "has_regression": has_regression,
        "has_failure": has_failure,
        "per_test_diff": tdiff,
        "golden_mismatches": golden_mismatches,
        "golden_notes": golden_notes,
        "a": asdict(ra),
        "b": asdict(rb),
        "deltas": {
            "build_sec_pct": pct_delta(ra.build_sec, rb.build_sec),
            "peak_rss_pct": (
                pct_delta(float(ra.build_peak_rss_kb), float(rb.build_peak_rss_kb))
                if (ra.build_peak_rss_kb > 0 and rb.build_peak_rss_kb > 0)
                else None
            ),
            "object_total_bytes_pct": (
                pct_delta(float(ra.object_total_bytes), float(rb.object_total_bytes))
                if (ra.object_total_bytes > 0 and rb.object_total_bytes > 0)
                else None
            ),
            "object_max_bytes_pct": (
                pct_delta(float(ra.object_max_bytes), float(rb.object_max_bytes))
                if (ra.object_max_bytes > 0 and rb.object_max_bytes > 0)
                else None
            ),
            "binary_sizes_pct": binary_deltas,
            "bench_metrics_pct": bench_deltas,
        },
        "interleaved": interleaved,
        "published": {},
    }


def _clean_target_build_dirs(
    work_dir: Path, target: TargetConfig
) -> float:
    """Delete target build directories to reclaim disk space; return reclaimed MiB."""
    targets_to_remove = [work_dir / "builds" / target.name]
    if target.injection == "vcpkg_overlay":
        targets_to_remove.append(work_dir / "install-build")
    reclaimed_bytes = 0
    for path in targets_to_remove:
        if not path.exists():
            continue
        for f in path.rglob("*"):
            if f.is_file() and not f.is_symlink():
                try:
                    reclaimed_bytes += f.stat().st_size
                except OSError:
                    pass
        shutil.rmtree(path, ignore_errors=True)
    return reclaimed_bytes / (1024.0 * 1024.0)


def _fmt_delta_short(val: float | None) -> str:
    if val is None:
        return "n/a"
    sign = "+" if val >= 0.0 else ""
    return f"{sign}{val:.1f}%"


def _pick_key_binary(consumer: dict[str, Any]) -> tuple[str, int, int, float | None] | None:
    """Choose the most representative binary/library artifact for compact summary tables."""
    a_bins: dict[str, int] = consumer.get("a", {}).get("binary_sizes", {}) or {}
    b_bins: dict[str, int] = consumer.get("b", {}).get("binary_sizes", {}) or {}
    common = [k for k in a_bins if k in b_bins and a_bins[k] > 0 and b_bins[k] > 0]
    if not common:
        return None
    target = consumer["target"]
    preferred_order = [
        f"{target}-sqlite-tests",
        f"{target}-json-tests",
        "reflect-cpp-json-tests",
        "wb_compile_stress_wide",
        target,
        "rmi",
        "moqx_config_test",
        "wolftests",
    ]
    for pref in preferred_order:
        if pref in common:
            sa, sb = a_bins[pref], b_bins[pref]
            return pref, sa, sb, pct_delta(float(sa), float(sb))
    non_rfl = [k for k in common if k != "reflectcpp"]
    pick = max(non_rfl or common, key=lambda k: a_bins[k])
    sa, sb = a_bins[pick], b_bins[pick]
    return pick, sa, sb, pct_delta(float(sa), float(sb))


def consumer_issue_title(target_name: str, kind: str) -> str:
    if kind == "git":
        return f"Tracked Benchmarks: {target_name} (real consumer receipts)"
    return f"Tracked Benchmarks: {target_name} (suite receipts)"


def _short_cmake_version(raw: str) -> str:
    m = re.search(r"([0-9]+\.[0-9]+(?:\.[0-9]+)?)", raw)
    return m.group(1) if m else raw


def _format_repo_permalink(repo: str | None, rev: str | None) -> str:
    if not repo:
        return "local workbench target"
    clean = repo[:-4] if repo.endswith(".git") else repo
    if rev:
        return f"[`{clean.replace('https://github.com/', '')}` @ `{rev[:12]}`]({clean}/tree/{rev})"
    return f"[{clean}]({clean})"


def render_consumer_issue_body(
    consumer: dict[str, Any],
    *,
    history_rows: list[str] | None = None,
) -> str:
    """Render the canonical body for a per-consumer GitHub tracking issue."""
    target = consumer["target"]
    rows = history_rows or []
    history_block = "\n".join([HISTORY_TABLE_HEADER, *rows])
    lines = [
        "> *AI-authored below this line.*",
        "",
        consumer_issue_marker(target),
        "",
        f"Dedicated tracked benchmark receipt history for **`{target}`** against "
        "[`clockblocker/reflect-cpp`](https://github.com/clockblocker/reflect-cpp).",
        "",
        "## Consumer Metadata",
        "",
        f"- **Target**: `{target}` (Tier `{consumer.get('tier', 0)}`, `{consumer.get('kind', 'unknown')}`)",
        f"- **Source**: {_format_repo_permalink(consumer.get('repo'), consumer.get('rev'))}",
        f"- **Injection**: `{consumer.get('injection', 'unknown')}`",
    ]
    if consumer.get("notes"):
        lines.append(f"- **Notes**: {consumer['notes']}")
    lines.extend(
        [
            "",
            "## Run History",
            "",
            HISTORY_START_MARKER,
            history_block,
            HISTORY_END_MARKER,
        ]
    )
    return "\n".join(lines) + "\n"


def format_history_row(
    payload: dict[str, Any],
    target_name: str,
    comment_url: str,
) -> str:
    prov = payload["provenance"]
    consumer = payload["consumers"][target_name]
    deltas = consumer["deltas"]
    machine = prov["machine"]
    tc = prov["toolchain"]
    run_id = prov["run_id"]
    cand_short = prov["candidate_short_sha"][:8]
    base_short = prov["base_short_sha"][:8]
    plat_comp = f"{machine['platform_label']} · {tc['compiler_short']} ({tc['build_type']})"
    tests = consumer["status_b"]
    return (
        f"| {prov['date']} <!-- run:{run_id} --> | {plat_comp} | "
        f"`{cand_short}` vs `{base_short}` | {_fmt_delta_short(deltas.get('build_sec_pct'))} | "
        f"{_fmt_delta_short(deltas.get('peak_rss_pct'))} | "
        f"{_fmt_delta_short(deltas.get('object_total_bytes_pct'))} | "
        f"{tests} | [receipt]({comment_url}) |"
    )


def upsert_consumer_history_row(
    existing_body: str,
    *,
    run_id: str,
    row_markdown: str,
    consumer: dict[str, Any],
) -> str:
    """Idempotently prepend or replace a run row inside the issue body's Run History table."""
    if HISTORY_START_MARKER not in existing_body or HISTORY_END_MARKER not in existing_body:
        base = existing_body.rstrip("\n")
        if consumer_issue_marker(consumer["target"]) not in base:
            return render_consumer_issue_body(consumer, history_rows=[row_markdown])
        addition = "\n".join(
            [
                "",
                "## Run History",
                "",
                HISTORY_START_MARKER,
                HISTORY_TABLE_HEADER,
                row_markdown,
                HISTORY_END_MARKER,
            ]
        )
        return base + "\n" + addition + "\n"

    before, rest = existing_body.split(HISTORY_START_MARKER, 1)
    middle, after = rest.split(HISTORY_END_MARKER, 1)

    existing_rows: list[str] = []
    run_tag = f"<!-- run:{run_id} -->"
    replaced = False
    for line in middle.splitlines():
        stripped = line.strip()
        if not stripped.startswith("| "):
            continue
        if stripped.startswith("| Date ") or stripped.startswith("| :---"):
            continue
        if run_tag in stripped:
            existing_rows.append(row_markdown)
            replaced = True
        else:
            existing_rows.append(stripped)

    if not replaced:
        existing_rows.insert(0, row_markdown)

    new_middle = "\n" + "\n".join([HISTORY_TABLE_HEADER, *existing_rows]) + "\n"
    return f"{before}{HISTORY_START_MARKER}{new_middle}{HISTORY_END_MARKER}{after}"


def _truncate_github_comment(markdown: str) -> str:
    if len(markdown) <= GITHUB_COMMENT_MAX_CHARS:
        return markdown
    footer = (
        "\n\n---\n"
        f"> _Truncated to fit GitHub's {GITHUB_COMMENT_MAX_CHARS:,}-character limit. "
        "See local `tracked-bench.json` for full details._\n"
    )
    budget = GITHUB_COMMENT_MAX_CHARS - len(footer)
    cut = markdown[:budget]
    last_nl = cut.rfind("\n")
    if last_nl > 0:
        cut = cut[:last_nl]
    return cut + footer


def render_consumer_receipt_comment(payload: dict[str, Any], target_name: str) -> str:
    """Render a self-contained GitHub issue receipt comment for a single consumer target."""
    prov = payload["provenance"]
    consumer = payload["consumers"][target_name]
    ra = consumer["a"]
    rb = consumer["b"]
    deltas = consumer["deltas"]
    machine = prov["machine"]
    tc = prov["toolchain"]
    q = prov.get("queue")
    run_id = prov["run_id"]

    cand_line = _format_ref_with_sha(
        prov["candidate_ref"], prov["candidate_short_sha"], prov["candidate_sha"]
    )
    if q and q.get("pr_number"):
        pr_repo = q["pr_repo"]
        pr_num = q["pr_number"]
        pr_url = f"https://github.com/{pr_repo}/pull/{pr_num}"
        cand_line += (
            f" — [{pr_repo} PR {pr_num}]({pr_url}), "
            f"`{q.get('commit_count', '?')}` commits (`{q.get('active_items', '?')}` active, "
            f"`{q.get('merged_items', '?')}` merged)"
        )

    base_line = _format_ref_with_sha(
        prov["base_ref"], prov["base_short_sha"], prov["base_sha"]
    )

    lines = [
        "> *AI-authored below this line.*",
        "",
        f"<!-- tracked-bench-run: {run_id} target={target_name} -->",
        "",
        f"## Run Receipt — {prov['date']} ({machine['platform_label']}, {tc['compiler_short']}, {tc['build_type']})",
        "",
        "### Provenance",
        "",
        f"- **Date (UTC)**: `{prov['timestamp_iso']}`",
        f"- **Baseline (`A`)**: {base_line}",
        f"- **Candidate (`B`)**: {cand_line}",
        f"- **Machine**: {machine['summary']}",
        f"- **Compiler**: `{tc['compiler']}`",
        f"- **Build tools**: `{tc['cmake']}` | Ninja `{tc['ninja']}` | Generator `{tc['generator']}`",
        f"- **Environment**: `build_type={tc['build_type']}` | `jobs={consumer['jobs']}` | `ccache={tc['ccache']}` | `vcpkg={tc['vcpkg']}` | workbench `{tc['workbench_sha']}`",
        "",
        "### Cold Clean A/B Summary",
        "",
        "| Metric | Baseline (`A`) | Candidate (`B`) | Delta |",
        "| :--- | ---: | ---: | ---: |",
        f"| Status | {consumer['status_a']} | {consumer['status_b']} | {'REGRESSION' if consumer['has_regression'] else 'OK'} |",
        f"| Configure wall (s) | {ra['configure_sec']:.2f} | {rb['configure_sec']:.2f} | {_pct(ra['configure_sec'], rb['configure_sec'])} |",
        f"| Build wall (s) | {ra['build_sec']:.2f} | {rb['build_sec']:.2f} | {_fmt_delta_short(deltas.get('build_sec_pct'))} |",
        f"| Peak RSS (MiB) | {_fmt_mib_from_kb(ra['build_peak_rss_kb'])} | {_fmt_mib_from_kb(rb['build_peak_rss_kb'])} | {_fmt_delta_short(deltas.get('peak_rss_pct'))} |",
        f"| Total `.o` size | {_fmt_bytes(ra['object_total_bytes'])} ({ra['object_count']}) | {_fmt_bytes(rb['object_total_bytes'])} ({rb['object_count']}) | {_fmt_delta_short(deltas.get('object_total_bytes_pct'))} |",
        f"| Max `.o` size | {_fmt_bytes(ra['object_max_bytes'])} | {_fmt_bytes(rb['object_max_bytes'])} | {_fmt_delta_short(deltas.get('object_max_bytes_pct'))} |",
        f"| CTest wall (s) | {ra['test_sec']:.2f} | {rb['test_sec']:.2f} | {_pct(ra['test_sec'], rb['test_sec'])} |",
    ]

    # Artifact sizes
    a_bins = ra.get("binary_sizes") or {}
    b_bins = rb.get("binary_sizes") or {}
    common_bins = sorted(set(a_bins) & set(b_bins))
    if common_bins:
        lines.extend(
            [
                "",
                "### Artifact Sizes (bytes)",
                "",
                "| Artifact | Baseline (`A`) | Candidate (`B`) | Delta |",
                "| :--- | ---: | ---: | ---: |",
            ]
        )
        for art in common_bins:
            sa, sb = int(a_bins[art]), int(b_bins[art])
            lines.append(f"| `{art}` | {sa:,} | {sb:,} | {_pct(float(sa), float(sb))} |")

    # Interleaved surgical TUs and runtime benchmarks
    inter = consumer.get("interleaved")
    if isinstance(inter, dict):
        nf = inter.get("noise_floor")
        surgical = inter.get("surgical_tus") or []
        if surgical:
            reps = inter.get("meta", {}).get("repeats") or inter.get("repeats") or "?"
            nf_note = (
                f", control TU `{nf['tu']}` noise floor `±{float(nf['noise_floor_pct']):.2f}%`"
                if isinstance(nf, dict) and nf.get("tu")
                else ""
            )
            lines.extend(
                [
                    "",
                    f"### Interleaved Surgical Single-TU Compiles (`N={reps}`{nf_note})",
                    "",
                    "| TU | Median A (s) | Median B (s) | Wall Δ | Peak RSS A → B (MiB) | RSS Δ | `.o` A → B (B) | `.o` Δ |",
                    "| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
                ]
            )
            for entry in surgical:
                tu = entry.get("tu", "")
                va = (entry.get("variants") or {}).get("A", {})
                vb = (entry.get("variants") or {}).get("B", {})
                if not va.get("ok") or not vb.get("ok"):
                    lines.append(f"| `{tu}` | FAIL | FAIL | — | — | — | — | — |")
                    continue
                wa = va["wall_sec"]["median"]
                wb_s = vb["wall_sec"]["median"]
                rss_a = va["peak_rss_kb"]["median"]
                rss_b = vb["peak_rss_kb"]["median"]
                rss_cell = (
                    f"{rss_a / 1024.0:.1f} → {rss_b / 1024.0:.1f}"
                    if (rss_a > 0 and rss_b > 0)
                    else "n/a"
                )
                obj_a = va["object_bytes"]["median"]
                obj_b = vb["object_bytes"]["median"]
                obj_cell = f"{obj_a:,} → {obj_b:,}" if (obj_a > 0 and obj_b > 0) else "n/a"
                lines.append(
                    f"| `{tu}` | {wa:.3f} | {wb_s:.3f} | {format_pct(vb.get('wall_delta_vs_first_pct'))} | "
                    f"{rss_cell} | {format_pct(vb.get('rss_delta_vs_first_pct'))} | "
                    f"{obj_cell} | {format_pct(vb.get('object_delta_vs_first_pct'))} |"
                )

        rt_all = (inter.get("runtime_benchmarks") or {}).get(target_name, {})
        if rt_all:
            reps = inter.get("meta", {}).get("repeats") or inter.get("repeats") or "?"
            lines.extend(
                [
                    "",
                    f"### Interleaved Runtime Benchmarks (`N={reps}`)",
                    "",
                    "| Metric | Median A | Median B | Spread A / B | Delta |",
                    "| :--- | ---: | ---: | ---: | ---: |",
                ]
            )
            for metric_name, per_var in sorted(rt_all.items()):
                va = per_var.get("A")
                vb = per_var.get("B")
                if not va or not vb:
                    continue
                lines.append(
                    f"| `{metric_name}` | {va['median']:.3f} | {vb['median']:.3f} | "
                    f"{va['spread_pct']:.2f}% / {vb['spread_pct']:.2f}% | "
                    f"{format_pct(vb.get('delta_vs_first_pct'))} |"
                )
            gh_map = inter.get("golden_hashes") or {}
            gh_bad_raw = inter.get("golden_mismatches") or []
            gh_strict_bad: list[str] = []
            gh_info_notes: list[str] = []
            for msg in gh_bad_raw:
                m_key = re.match(r"^`([^`]+)`\s+mismatch across variants:", msg.strip())
                if m_key and _is_informational_golden_key(m_key.group(1)):
                    gh_info_notes.append(msg)
                else:
                    gh_strict_bad.append(msg)
            strict_keys = [k for k in gh_map if not _is_informational_golden_key(k)]
            if gh_strict_bad:
                lines.extend(["", "**Golden hash mismatches:**", *[f"- {m}" for m in gh_strict_bad]])
            elif strict_keys:
                lines.append(
                    f"\nWire-format golden hashes: all `{len(strict_keys)}` key(s) matched identically across every variant and repeat."
                )
            elif gh_map:
                lines.append(
                    f"\nGolden hashes: all `{len(gh_map)}` key(s) matched identically across every variant and repeat."
                )
            if gh_info_notes:
                lines.extend(
                    [
                        "",
                        "**Schema golden notes (informational — expected for JSON Schema PRs):**",
                        *[f"- {m}" for m in gh_info_notes],
                    ]
                )

    # Single-run runtime metrics fallback if no interleaved runtime table
    elif (ra.get("bench_metrics") or {}) and (rb.get("bench_metrics") or {}):
        common_m = sorted(set(ra["bench_metrics"]) & set(rb["bench_metrics"]))
        if common_m:
            lines.extend(
                [
                    "",
                    "### Runtime Benchmark Metrics (Cold Run)",
                    "",
                    "| Metric | Baseline (`A`) | Candidate (`B`) | Delta |",
                    "| :--- | ---: | ---: | ---: |",
                ]
            )
            for m in common_m:
                va_m, vb_m = float(ra["bench_metrics"][m]), float(rb["bench_metrics"][m])
                lines.append(f"| `{m}` | {va_m:.3f} | {vb_m:.3f} | {_pct(va_m, vb_m)} |")

    # Per-test diffs or errors
    tdiff = consumer.get("per_test_diff") or {}
    diff_notes: list[str] = []
    for key, label in (
        ("newly_failing", "NEWLY FAILING"),
        ("vanished_passing", "VANISHED PASSING"),
        ("newly_passing", "Newly passing"),
        ("added_passing", "Added passing"),
    ):
        items = tdiff.get(key) or []
        if items:
            diff_notes.append(
                f"- **{label} ({len(items)})**: " + ", ".join(f"`{x}`" for x in items[:20])
            )
    if diff_notes:
        lines.extend(["", "### Per-Test Diff", "", *diff_notes])

    repro = payload.get("repro_command", "")
    if repro:
        lines.extend(
            [
                "",
                "### Reproduction",
                "",
                "```bash",
                repro,
                "```",
            ]
        )

    return _truncate_github_comment("\n".join(lines) + "\n")


def _consumer_receipt_link(consumer: dict[str, Any]) -> str:
    pub = consumer.get("published") or {}
    if pub.get("comment_url"):
        return f"[receipt]({pub['comment_url']})"
    if pub.get("issue_url"):
        return f"[issue]({pub['issue_url']})"
    return f"`receipt-{consumer['target']}.md`"


def render_rollup_summary_comment(payload: dict[str, Any]) -> str:
    """Render a rollup summary comment suitable for posting to a parent issue (e.g. #34)."""
    prov = payload["provenance"]
    machine = prov["machine"]
    tc = prov["toolchain"]
    q = prov.get("queue")
    run_id = prov["run_id"]

    cand_desc = f"`{prov['candidate_ref']}` (`{prov['candidate_short_sha']}`)"
    if q and q.get("pr_number"):
        pr_repo = q["pr_repo"]
        pr_num = q["pr_number"]
        pr_url = f"https://github.com/{pr_repo}/pull/{pr_num}"
        cand_desc += f" ([{pr_repo} PR {pr_num}]({pr_url}), {q.get('commit_count', '?')} commits)"

    base_range = (
        f"`{prov['base_short_sha']}`"
        if prov["base_ref"].strip().lower()
        in (prov["base_sha"].lower(), prov["base_short_sha"].lower())
        else f"`{prov['base_short_sha']}` (`{prov['base_ref']}`)"
    )

    lines = [
        "> *AI-authored below this line.*",
        "",
        f"<!-- tracked-bench-rollup: {run_id} -->",
        "",
        f"## Tracked Benchmark Rollup — {prov['date']} ({machine['platform_label']}, {tc['compiler_short']}, {tc['build_type']})",
        "",
        f"- **Range**: {base_range} → {cand_desc}",
        f"- **Machine**: {machine['summary']}",
        f"- **Toolchain**: `{tc['compiler']}` | `{tc['cmake']}` | Ninja `{tc['ninja']}` | `ccache={tc['ccache']}` | `vcpkg={tc['vcpkg']}` | workbench `{tc['workbench_sha']}`",
        "",
        "### Per-Consumer Cold Clean A/B Summary",
        "",
        "| Consumer | Build A → B (Δ) | Peak RSS A → B (Δ) | Total `.o` Δ | Key Artifact Δ | Tests | Receipt |",
        "| :--- | :--- | :--- | ---: | :--- | :--- | :--- |",
    ]

    surgical_rows: list[str] = []
    runtime_rows: list[str] = []

    for name, c in payload.get("consumers", {}).items():
        ra = c["a"]
        rb = c["b"]
        d = c["deltas"]
        build_cell = f"{ra['build_sec']:.1f} → {rb['build_sec']:.1f} s ({_fmt_delta_short(d.get('build_sec_pct'))})"
        if ra["build_peak_rss_kb"] > 0 and rb["build_peak_rss_kb"] > 0:
            rss_cell = (
                f"{ra['build_peak_rss_kb'] / 1024.0:.0f} → {rb['build_peak_rss_kb'] / 1024.0:.0f} MiB "
                f"({_fmt_delta_short(d.get('peak_rss_pct'))})"
            )
        else:
            rss_cell = "n/a"
        obj_cell = _fmt_delta_short(d.get("object_total_bytes_pct"))
        kb = _pick_key_binary(c)
        bin_cell = f"`{kb[0]}` {_fmt_delta_short(kb[3])}" if kb else "n/a"
        lines.append(
            f"| `{name}` | {build_cell} | {rss_cell} | {obj_cell} | {bin_cell} | "
            f"{c['status_b']} | {_consumer_receipt_link(c)} |"
        )

        inter = c.get("interleaved")
        if isinstance(inter, dict):
            for entry in inter.get("surgical_tus") or []:
                va = (entry.get("variants") or {}).get("A", {})
                vb = (entry.get("variants") or {}).get("B", {})
                if va.get("ok") and vb.get("ok"):
                    surgical_rows.append(
                        f"| `{name}` | `{entry.get('tu', '')}` | "
                        f"{va['wall_sec']['median']:.3f} → {vb['wall_sec']['median']:.3f} s "
                        f"({format_pct(vb.get('wall_delta_vs_first_pct'))}) | "
                        f"{format_pct(vb.get('rss_delta_vs_first_pct'))} | "
                        f"{format_pct(vb.get('object_delta_vs_first_pct'))} |"
                    )
            rt_map = (inter.get("runtime_benchmarks") or {}).get(name, {})
            for metric_name, per_var in sorted(rt_map.items()):
                va = per_var.get("A")
                vb = per_var.get("B")
                if va and vb:
                    runtime_rows.append(
                        f"| `{name}.{metric_name}` | {va['median']:.3f} | {vb['median']:.3f} | "
                        f"{format_pct(vb.get('delta_vs_first_pct'))} |"
                    )

    if surgical_rows:
        lines.extend(
            [
                "",
                "### Interleaved Surgical Single-TU Highlights",
                "",
                "| Consumer | TU | Median Wall A → B (Δ) | RSS Δ | `.o` Δ |",
                "| :--- | :--- | :--- | ---: | ---: |",
                *surgical_rows,
            ]
        )

    if runtime_rows:
        lines.extend(
            [
                "",
                "### Interleaved Runtime Benchmark Highlights",
                "",
                "| Metric | Median A | Median B | Delta |",
                "| :--- | ---: | ---: | ---: |",
                *runtime_rows,
            ]
        )

    skipped = payload.get("skipped") or {}
    if skipped:
        lines.extend(
            [
                "",
                "### Skipped Host-Incompatible Targets",
                "",
                "| Target | Reason |",
                "| :--- | :--- |",
            ]
        )
        for tname, info in skipped.items():
            lines.append(f"| `{tname}` | {info.get('reason', 'incompatible')} |")

    repro = payload.get("repro_command", "")
    if repro:
        lines.extend(["", "### Reproduction", "", "```bash", repro, "```"])

    return _truncate_github_comment("\n".join(lines) + "\n")


def render_pr_header_section(payload: dict[str, Any]) -> str:
    """Render the delimited platform verification block for queue/pr-header.md (zero bare #N)."""
    prov = payload["provenance"]
    machine = prov["machine"]
    tc = prov["toolchain"]
    start_marker, end_marker = pr_header_markers(machine["platform_id"])

    summary_pub = (payload.get("published") or {}).get("summary_issue") or {}
    rollup_link = ""
    if summary_pub.get("comment_url"):
        rollup_link = f" — [rollup receipt]({summary_pub['comment_url']})"
    elif summary_pub.get("issue_url"):
        rollup_link = f" — [tracking issue]({summary_pub['issue_url']})"

    lines = [
        start_marker,
        f"#### {machine['platform_label']} verification (`{prov['base_short_sha']}` → `{prov['candidate_short_sha']}`, {prov['date']})",
        "",
        (
            f"Measured on **{machine['summary']}** with `{tc['compiler']}`, CMake `{_short_cmake_version(tc['cmake'])}`, "
            f"Ninja `{tc['ninja']}`, `{tc['build_type']}`, cold clean builds (`ccache={tc['ccache']}`)"
            f"{rollup_link}:"
        ),
        "",
        "| Consumer | Build A → B (Δ) | Peak RSS A → B (Δ) | Total `.o` Δ | Key Binary Δ | Tests | Receipt |",
        "| :--- | :--- | :--- | ---: | :--- | :--- | :--- |",
    ]
    for name, c in payload.get("consumers", {}).items():
        ra = c["a"]
        rb = c["b"]
        d = c["deltas"]
        build_cell = f"{ra['build_sec']:.1f} → {rb['build_sec']:.1f} s ({_fmt_delta_short(d.get('build_sec_pct'))})"
        if ra["build_peak_rss_kb"] > 0 and rb["build_peak_rss_kb"] > 0:
            rss_cell = (
                f"{ra['build_peak_rss_kb'] / 1024.0:.0f} → {rb['build_peak_rss_kb'] / 1024.0:.0f} MiB "
                f"({_fmt_delta_short(d.get('peak_rss_pct'))})"
            )
        else:
            rss_cell = "n/a"
        obj_cell = _fmt_delta_short(d.get("object_total_bytes_pct"))
        kb = _pick_key_binary(c)
        bin_cell = f"`{kb[0]}` {_fmt_delta_short(kb[3])}" if kb else "n/a"
        lines.append(
            f"| `{name}` | {build_cell} | {rss_cell} | {obj_cell} | {bin_cell} | "
            f"{c['status_b']} | {_consumer_receipt_link(c)} |"
        )

    skipped = payload.get("skipped") or {}
    if skipped:
        skip_bits = ", ".join(
            f"`{t}` ({info.get('reason', 'host-incompatible')})" for t, info in skipped.items()
        )
        lines.extend(["", f"*Skipped on {machine['platform_label']}:* {skip_bits}."])

    lines.append(end_marker)
    return "\n".join(lines)


def upsert_pr_header_block(header_text: str, platform_id: str, block_md: str) -> str:
    """Idempotently replace or insert a platform's tracked-bench block in queue/pr-header.md."""
    start_marker, end_marker = pr_header_markers(platform_id)
    clean_block = block_md.strip()
    if start_marker in header_text and end_marker in header_text:
        before, rest = header_text.split(start_marker, 1)
        _, after = rest.split(end_marker, 1)
        return f"{before}{clean_block}{after}"

    anchor = "\n### New features & ergonomics"
    idx = header_text.find(anchor)
    if idx != -1:
        before = header_text[:idx].rstrip("\n")
        after = header_text[idx:].lstrip("\n")
        return f"{before}\n\n{clean_block}\n\n{after}"

    return header_text.rstrip("\n") + "\n\n" + clean_block + "\n"


def _build_verification_check(payload: dict[str, Any]) -> dict[str, str]:
    """Build a schema-strict verification check dict ({label, context, details}, zero bare #N)."""
    prov = payload["provenance"]
    machine = prov["machine"]
    tc = prov["toolchain"]

    label = f"Tracked A/B ({machine['platform_label']}, {tc['compiler_short']}, {tc['build_type']})"
    context = (
        f"{prov['date']}, {machine['summary']}, "
        f"`{prov['base_short_sha'][:8]}` → `{prov['candidate_short_sha'][:8]}`, "
        f"ccache={tc['ccache']}, jobs={tc['jobs']}"
    )

    parts: list[str] = []
    for name, c in payload.get("consumers", {}).items():
        d = c["deltas"]
        metrics = [f"`{_fmt_delta_short(d.get('build_sec_pct'))}` build"]
        if d.get("peak_rss_pct") is not None:
            metrics.append(f"`{_fmt_delta_short(d['peak_rss_pct'])}` RSS")
        if d.get("object_total_bytes_pct") is not None:
            metrics.append(f"`{_fmt_delta_short(d['object_total_bytes_pct'])}` `.o`")
        pub = c.get("published") or {}
        url = pub.get("comment_url") or pub.get("issue_url")
        name_tok = f"[`{name}`]({url})" if url else f"`{name}`"
        parts.append(f"{name_tok} ({c['status_b']}: {', '.join(metrics)})")

    details = "; ".join(parts) if parts else "No consumers executed."
    summary_pub = (payload.get("published") or {}).get("summary_issue") or {}
    rollup_url = summary_pub.get("comment_url") or summary_pub.get("issue_url")
    if rollup_url:
        details += f". Full rollup receipt: [summary comment]({rollup_url})."
    else:
        details += "."

    return {"label": label, "context": context, "details": details}


def upsert_manifest_verification(
    data: dict[str, Any], payload: dict[str, Any]
) -> dict[str, Any]:
    """Idempotently upsert a tracked-bench verification check into queue/upstream-queue.json."""
    updated = copy.deepcopy(data)
    pr = updated.get("pr", {})
    raw_branch = str(pr.get("branch", "upstream-queue"))
    queue_target = re.sub(r"^(?:origin|upstream)/", "", raw_branch) or "upstream-queue"

    prov = payload["provenance"]
    sha8 = _normalize_hex_sha(prov.get("candidate_sha") or prov.get("candidate_short_sha", ""), 8)
    check = _build_verification_check(payload)

    verification = updated.setdefault("verification", [])
    matched_group: dict[str, Any] | None = None
    for entry in verification:
        if entry.get("target") == queue_target and (
            entry.get("sha") == sha8
            or str(entry.get("sha", "")).startswith(sha8)
            or sha8.startswith(str(entry.get("sha", "")))
        ):
            matched_group = entry
            break

    if matched_group is not None:
        checks = matched_group.setdefault("checks", [])
        replaced = False
        for idx, existing in enumerate(checks):
            if existing.get("label") == check["label"]:
                checks[idx] = check
                replaced = True
                break
        if not replaced:
            checks.append(check)
    else:
        verification.insert(
            0,
            {
                "target": queue_target,
                "sha": sha8,
                "note": f"Tracked A/B verification on {prov['date']} ({prov['machine']['summary']})",
                "checks": [check],
            },
        )

    return updated


def write_tracked_bench_artifacts(report_dir: Path, payload: dict[str, Any]) -> Path:
    """Persist tracked-bench.json, summary.md, and per-consumer receipt-<target>.md files."""
    report_dir.mkdir(parents=True, exist_ok=True)
    json_path = report_dir / "tracked-bench.json"
    json_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

    summary_md = render_rollup_summary_comment(payload)
    (report_dir / "summary.md").write_text(summary_md, encoding="utf-8")

    for target_name in payload.get("consumers", {}):
        receipt_md = render_consumer_receipt_comment(payload, target_name)
        (report_dir / f"receipt-{target_name}.md").write_text(receipt_md, encoding="utf-8")

    return json_path


def load_tracked_bench_results(path: Path | str) -> tuple[dict[str, Any], Path]:
    """Load an existing tracked-bench.json from a run directory or explicit JSON file path."""
    p = Path(path).resolve()
    json_path = p / "tracked-bench.json" if p.is_dir() else p
    if not json_path.is_file():
        raise FileNotFoundError(f"tracked-bench.json not found at {json_path}")
    data = json.loads(json_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or "provenance" not in data or "consumers" not in data:
        raise ValueError(f"Invalid tracked-bench JSON payload in {json_path}")
    return data, json_path


def run_tracked_bench(
    *,
    corpus: CorpusConfig,
    root: Path,
    work_dir: Path,
    tc: Toolchain,
    env: dict[str, str],
    base_ref: str | None = None,
    candidate_ref: str | None = None,
    target_names: list[str] | None = None,
    build_type: str = "Release",
    requested_jobs: int | None = None,
    interleaved_runs: int = 3,
    no_vcpkg: bool = False,
    no_ccache: bool = True,
    clean_between_targets: bool = True,
    cmake_args: list[str] | None = None,
    refresh: bool = False,
    skip_tests: bool = False,
    skip_incompatible: bool = True,
    keep_going: bool = False,
    results_dir: Path | None = None,
    output_dir: Path | None = None,
    manifest_path: Path | None = None,
    dry_run: bool = False,
) -> tuple[dict[str, Any], Path, bool]:
    """Execute a full tracked A/B benchmark run across consumers and persist structured receipts."""
    eff_base = base_ref or corpus.reflect_cpp.default_rev
    eff_cand = candidate_ref or DEFAULT_CANDIDATE_REF
    parsed_names = parse_target_list(target_names)

    if parsed_names:
        selected = select_targets(
            corpus,
            platform=tc.platform,
            names=parsed_names,
            include_unsupported=True,
        )
    else:
        selected = select_targets(
            corpus,
            platform=tc.platform,
            max_tier=2,
            include_unsupported=False,
        )

    if not selected:
        raise ValueError(f"No matching targets selected for platform '{tc.platform}'.")

    host = detect_host_resources(work_dir)
    runnable: list[TargetConfig] = []
    skipped: dict[str, dict[str, str]] = {}
    for t in selected:
        reason = check_target_host_compatibility(t, tc.platform, env, no_vcpkg=no_vcpkg)
        if reason is not None and skip_incompatible:
            skipped[t.name] = {"target": t.name, "reason": reason}
        else:
            runnable.append(t)

    if dry_run:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        base_results = results_dir.resolve() if results_dir is not None else (root / "results")
        report_dir = (
            output_dir.resolve()
            if output_dir is not None
            else (base_results / f"tracked-bench-{stamp}-{tc.compiler_slug}-{build_type}")
        )
        print(f"=== Tracked Bench Plan (dry-run) ===")
        print(f"  Machine    : {_detect_machine_info(tc, host)['summary']}")
        print(f"  Compiler   : {compiler_version(tc.cxx, env)} | {build_type}")
        print(f"  Baseline A : {eff_base}")
        print(f"  Candidate B: {eff_cand}")
        print(
            f"  Runnable   : {', '.join(f'{t.name}(j={resolve_tracked_jobs(t, requested_jobs, build_type, host)})' for t in runnable) or 'none'}"
        )
        if skipped:
            print("  Skipped    :")
            for tname, info in skipped.items():
                print(f"    - {tname}: {info['reason']}")
        print(
            f"  Settings   : interleaved_runs={interleaved_runs} | no_ccache={no_ccache} | "
            f"no_vcpkg={no_vcpkg} | clean_between_targets={clean_between_targets}"
        )
        print(f"  Output Dir : {report_dir}")
        dry_payload = {
            "schema_version": TRACKED_BENCH_SCHEMA_VERSION,
            "kind": "tracked-bench",
            "dry_run": True,
            "provenance": {
                "run_id": f"{stamp}-{tc.compiler_slug}-{build_type}",
                "date": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
                "timestamp": stamp,
                "base_ref": eff_base,
                "candidate_ref": eff_cand,
                "machine": _detect_machine_info(tc, host),
            },
            "targets_requested": [t.name for t in selected],
            "consumers": {},
            "skipped": skipped,
            "published": {},
            "has_failure": False,
            "has_regression": False,
        }
        return dry_payload, report_dir, False

    if not runnable:
        raise ValueError(
            "All selected targets were skipped as host-incompatible: "
            + ", ".join(f"{k} ({v['reason']})" for k, v in skipped.items())
        )

    var_a = resolve_reflect_cpp_variant(
        "A", eff_base, corpus.reflect_cpp, work_dir, env, refresh=refresh
    )
    var_b = resolve_reflect_cpp_variant(
        "B", eff_cand, corpus.reflect_cpp, work_dir, env, refresh=refresh
    )

    provenance = collect_provenance(
        root=root,
        work_dir=work_dir,
        tc=tc,
        host=host,
        env=env,
        var_a=var_a,
        var_b=var_b,
        build_type=build_type,
        requested_jobs=requested_jobs,
        no_ccache=no_ccache,
        no_vcpkg=no_vcpkg,
        manifest_path=manifest_path,
    )

    base_results = results_dir.resolve() if results_dir is not None else (root / "results")
    report_dir = (
        output_dir.resolve()
        if output_dir is not None
        else (base_results / f"tracked-bench-{provenance['run_id']}")
    )
    logs_root = report_dir / "logs"

    repro_cmd = build_repro_command(
        provenance,
        [t.name for t in runnable],
        interleaved_runs=interleaved_runs,
        no_vcpkg=no_vcpkg,
        no_ccache=no_ccache,
        clean_between_targets=clean_between_targets,
        cmake_args=cmake_args,
    )

    print(f"=== refl-cpp-workbench Tracked Bench ({provenance['run_id']}) ===")
    print(f"  Machine    : {provenance['machine']['summary']}")
    print(f"  Baseline A : {var_a.spec} ({provenance['base_short_sha']})")
    print(f"  Candidate B: {var_b.spec} ({provenance['candidate_short_sha']})")
    print(f"  Compiler   : {provenance['toolchain']['compiler']} | {build_type}")
    print(f"  Targets    : {', '.join(t.name for t in runnable)}")
    if skipped:
        for tname, info in skipped.items():
            print(f"  [skip] {tname}: {info['reason']}")
    print("")

    payload: dict[str, Any] = {
        "schema_version": TRACKED_BENCH_SCHEMA_VERSION,
        "kind": "tracked-bench",
        "provenance": provenance,
        "repro_command": repro_cmd,
        "targets_requested": [t.name for t in selected],
        "consumers": {},
        "skipped": skipped,
        "published": {},
        "has_failure": False,
        "has_regression": False,
    }

    has_any_failure = False
    has_any_regression = False

    for target in runnable:
        eff_jobs = resolve_tracked_jobs(target, requested_jobs, build_type, host)
        print(f"\n--- [{target.name}] cold clean A/B (jobs={eff_jobs}) ---")
        base_checkout = ensure_target_checkout(target, root, work_dir, env, no_vcpkg=no_vcpkg)

        pair: dict[str, RunResult] = {}
        for var in (var_a, var_b):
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
                clean=True,
            )
            pair[var.label] = run_target_variant(
                target=target,
                variant=var,
                plan=plan,
                tc=tc,
                work_dir=work_dir,
                logs_root=logs_root,
                env=env,
                build_type=build_type,
                jobs=eff_jobs,
                clean=True,
                use_ccache=not no_ccache,
                time_trace=False,
                skip_tests=skip_tests,
                extra_cmake_args=cmake_args,
            )

        ra, rb = pair["A"], pair["B"]

        interleaved_data: dict[str, Any] | None = None
        has_tus = bool(target.surgical_tus)
        has_rt = bool(target.bench_command)
        if interleaved_runs > 0 and ra.build_ok and rb.build_ok and (has_tus or has_rt):
            inter_mode = "both" if (has_tus and has_rt) else ("tu" if has_tus else "runtime")
            print(
                f"--- [{target.name}] interleaved {inter_mode} (N={interleaved_runs}, reusing cold build dirs) ---"
            )
            try:
                _, inter_json_path, _ = run_interleaved(
                    corpus=corpus,
                    root=root,
                    work_dir=work_dir,
                    tc=tc,
                    env=env,
                    variant_specs=[
                        VariantSpec("A", str(var_a.path)),
                        VariantSpec("B", str(var_b.path)),
                    ],
                    target_names=[target.name],
                    mode=inter_mode,
                    repeats=interleaved_runs,
                    warmup=0,
                    tu_patterns=list(target.surgical_tus),
                    control_tu=target.control_tu,
                    build_type=build_type,
                    requested_jobs=eff_jobs,
                    clean=False,
                    use_ccache=False,
                    no_vcpkg=no_vcpkg,
                    refresh=False,
                    skip_build=True,
                    extra_cmake_args=cmake_args or [],
                    extra_bench_args=[],
                    output_dir=report_dir / "interleaved" / target.name,
                    run_prefix=f"tracked-{target.name}",
                )
                interleaved_data = json.loads(inter_json_path.read_text(encoding="utf-8"))
            except Exception as ex:
                print(f"  [warn] interleaved measurement failed for {target.name}: {ex}")
                interleaved_data = {"errors": [str(ex)], "has_failure": True}

        consumer_summary = summarize_consumer_ab(
            target, ra, rb, jobs=eff_jobs, interleaved=interleaved_data
        )
        payload["consumers"][target.name] = consumer_summary

        if consumer_summary["has_failure"]:
            has_any_failure = True
        if consumer_summary["has_regression"]:
            has_any_regression = True

        if clean_between_targets:
            freed_mib = _clean_target_build_dirs(work_dir, target)
            post_host = detect_host_resources(work_dir)
            disk_txt = (
                f", disk free {post_host.free_disk_gib:.1f} GiB"
                if post_host.free_disk_gib is not None
                else ""
            )
            print(f"  [clean] reclaimed {freed_mib:.1f} MiB for {target.name}{disk_txt}")

        payload["has_failure"] = has_any_failure
        payload["has_regression"] = has_any_regression
        write_tracked_bench_artifacts(report_dir, payload)

        if (consumer_summary["has_failure"] or consumer_summary["has_regression"]) and not keep_going:
            print(
                f"ERROR: target '{target.name}' failed or regressed; stopping early "
                "(pass --keep-going to continue remaining targets)."
            )
            break

    write_tracked_bench_artifacts(report_dir, payload)
    return payload, report_dir, (has_any_failure or has_any_regression)


# ---------------------------------------------------------------------------
# GitHub Issue Receipt Publishing
# ---------------------------------------------------------------------------


def _run_gh(args: list[str], *, input_json: dict[str, Any] | None = None) -> str:
    cmd = ["gh", *args]
    stdin_text = json.dumps(input_json) if input_json is not None else None
    proc = subprocess.run(
        cmd,
        input=stdin_text,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"gh command failed (exit {proc.returncode}): {' '.join(cmd)}\n{proc.stderr.strip()}"
        )
    return proc.stdout


def _list_repo_issues(repo: str) -> list[dict[str, Any]]:
    raw = _run_gh(
        [
            "issue",
            "list",
            "-R",
            repo,
            "--state",
            "all",
            "--limit",
            "200",
            "--json",
            "number,title,url,body",
        ]
    )
    parsed = json.loads(raw)
    return parsed if isinstance(parsed, list) else []


def _find_consumer_issue_in_list(
    issues: list[dict[str, Any]], target_name: str
) -> dict[str, Any] | None:
    marker = consumer_issue_marker(target_name)
    for iss in issues:
        if marker in str(iss.get("body") or ""):
            return iss
    return None


def _list_issue_comments(repo: str, issue_number: int) -> list[dict[str, Any]]:
    raw = _run_gh(["api", f"repos/{repo}/issues/{issue_number}/comments?per_page=100"])
    parsed = json.loads(raw)
    return parsed if isinstance(parsed, list) else []


def _upsert_issue_comment(
    repo: str,
    issue_number: int,
    *,
    marker: str,
    body: str,
) -> dict[str, Any]:
    existing = _list_issue_comments(repo, issue_number)
    for c in existing:
        if marker in str(c.get("body") or ""):
            cid = c["id"]
            updated = json.loads(
                _run_gh(
                    ["api", "-X", "PATCH", f"repos/{repo}/issues/comments/{cid}", "--input", "-"],
                    input_json={"body": body},
                )
            )
            return {
                "id": updated.get("id", cid),
                "url": updated.get("html_url", c.get("html_url", "")),
                "action": "updated",
            }
    created = json.loads(
        _run_gh(
            ["api", "-X", "POST", f"repos/{repo}/issues/{issue_number}/comments", "--input", "-"],
            input_json={"body": body},
        )
    )
    return {
        "id": created.get("id"),
        "url": created.get("html_url", ""),
        "action": "created",
    }


def publish_tracked_bench(
    payload: dict[str, Any],
    *,
    issue_repo: str = DEFAULT_ISSUE_REPO,
    summary_issue: int | None = None,
    dry_run: bool = False,
    json_path: Path | None = None,
) -> dict[str, Any]:
    """Publish per-consumer receipt issues/comments + optional rollup comment on summary_issue."""
    run_id = payload["provenance"]["run_id"]
    consumers = payload.get("consumers", {})
    actions: list[dict[str, Any]] = []

    issues: list[dict[str, Any]] = []
    if consumers:
        if dry_run:
            try:
                issues = _list_repo_issues(issue_repo)
            except Exception:
                issues = []
        else:
            issues = _list_repo_issues(issue_repo)

    for target_name, consumer in consumers.items():
        existing = _find_consumer_issue_in_list(issues, target_name)
        receipt_body = render_consumer_receipt_comment(payload, target_name)
        run_marker = f"<!-- tracked-bench-run: {run_id} target={target_name} -->"

        if dry_run:
            if existing:
                num = existing["number"]
                url = existing.get("url", f"https://github.com/{issue_repo}/issues/{num}")
                print(
                    f"[dry-run] {target_name}: reuse issue {issue_repo}#{num} ({url}), "
                    f"post receipt comment ({len(receipt_body)} chars), update Run History table"
                )
                actions.append(
                    {
                        "target": target_name,
                        "action": "reuse_and_comment",
                        "issue_number": num,
                        "issue_url": url,
                    }
                )
            else:
                title = consumer_issue_title(target_name, consumer.get("kind", "git"))
                print(
                    f"[dry-run] {target_name}: create issue in {issue_repo} titled {title!r}, "
                    f"post receipt comment ({len(receipt_body)} chars), update Run History table"
                )
                actions.append(
                    {
                        "target": target_name,
                        "action": "create_and_comment",
                        "title": title,
                    }
                )
            continue

        if existing is None:
            title = consumer_issue_title(target_name, consumer.get("kind", "git"))
            init_body = render_consumer_issue_body(consumer, history_rows=[])
            created_issue = json.loads(
                _run_gh(
                    ["api", "-X", "POST", f"repos/{issue_repo}/issues", "--input", "-"],
                    input_json={"title": title, "body": init_body},
                )
            )
            issue_number = int(created_issue["number"])
            issue_url = str(
                created_issue.get("html_url")
                or f"https://github.com/{issue_repo}/issues/{issue_number}"
            )
            current_body = str(created_issue.get("body") or init_body)
            print(f"[publish] created consumer issue {issue_repo}#{issue_number} ({issue_url})")
        else:
            issue_number = int(existing["number"])
            issue_url = str(
                existing.get("url") or f"https://github.com/{issue_repo}/issues/{issue_number}"
            )
            current_body = str(existing.get("body") or "")
            print(f"[publish] reusing consumer issue {issue_repo}#{issue_number} ({issue_url})")

        comment_res = _upsert_issue_comment(
            issue_repo,
            issue_number,
            marker=run_marker,
            body=receipt_body,
        )
        comment_url = comment_res["url"]
        print(
            f"[publish] {comment_res['action']} receipt comment for {target_name}: {comment_url}"
        )

        history_row = format_history_row(payload, target_name, comment_url)
        new_body = upsert_consumer_history_row(
            current_body,
            run_id=run_id,
            row_markdown=history_row,
            consumer=consumer,
        )
        if new_body != current_body:
            _run_gh(
                ["api", "-X", "PATCH", f"repos/{issue_repo}/issues/{issue_number}", "--input", "-"],
                input_json={"body": new_body},
            )

        consumer["published"] = {
            "repo": issue_repo,
            "issue_number": issue_number,
            "issue_url": issue_url,
            "comment_url": comment_url,
        }
        actions.append(
            {
                "target": target_name,
                "action": comment_res["action"],
                "issue_number": issue_number,
                "issue_url": issue_url,
                "comment_url": comment_url,
            }
        )

    if summary_issue is not None:
        rollup_body = render_rollup_summary_comment(payload)
        rollup_marker = f"<!-- tracked-bench-rollup: {run_id} -->"
        if dry_run:
            print(
                f"[dry-run] summary issue {issue_repo}#{summary_issue}: "
                f"post rollup comment ({len(rollup_body)} chars)"
            )
            actions.append(
                {
                    "target": "summary",
                    "action": "rollup_comment",
                    "issue_number": summary_issue,
                }
            )
        else:
            res = _upsert_issue_comment(
                issue_repo,
                summary_issue,
                marker=rollup_marker,
                body=rollup_body,
            )
            issue_url = f"https://github.com/{issue_repo}/issues/{summary_issue}"
            payload.setdefault("published", {})["summary_issue"] = {
                "repo": issue_repo,
                "issue_number": summary_issue,
                "issue_url": issue_url,
                "comment_url": res["url"],
            }
            print(
                f"[publish] {res['action']} rollup comment on {issue_repo}#{summary_issue}: {res['url']}"
            )
            actions.append(
                {
                    "target": "summary",
                    "action": res["action"],
                    "issue_number": summary_issue,
                    "issue_url": issue_url,
                    "comment_url": res["url"],
                }
            )

    if not dry_run and json_path is not None:
        write_tracked_bench_artifacts(json_path.parent, payload)

    return {"issue_repo": issue_repo, "dry_run": dry_run, "actions": actions}


# ---------------------------------------------------------------------------
# Queue Manifest & pr-header.md Update
# ---------------------------------------------------------------------------


def update_queue_from_tracked_bench(
    payload: dict[str, Any],
    *,
    root: Path,
    manifest_path: Path | None = None,
    git_dir: Path | None = None,
    sync_queue: bool = False,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Update queue/upstream-queue.json verification + queue/pr-header.md block and validate."""
    mpath = manifest_path if manifest_path is not None else (root / DEFAULT_MANIFEST_REL)
    qdir = mpath.parent
    header_path = qdir / "pr-header.md"

    data = load_manifest(mpath)
    orig_header = header_path.read_text(encoding="utf-8")

    updated_data = upsert_manifest_verification(data, payload)
    platform_id = payload["provenance"]["machine"]["platform_id"]
    header_block = render_pr_header_section(payload)
    updated_header = upsert_pr_header_block(orig_header, platform_id, header_block)

    # Validate against schema invariants and render check BEFORE mutating files on disk.
    with tempfile.TemporaryDirectory() as tmp:
        stage_dir = Path(tmp) / "queue"
        stage_dir.mkdir(parents=True)
        (stage_dir / "pr-header.md").write_text(updated_header, encoding="utf-8")
        desc_dir = qdir / "descriptions"
        if desc_dir.is_dir():
            shutil.copytree(desc_dir, stage_dir / "descriptions")

        errors = validate_manifest(updated_data, git_dir=git_dir, queue_dir=stage_dir)
        if errors:
            joined = "\n  - ".join(errors)
            raise ValueError(f"Queue manifest validation failed after tracked-bench update:\n  - {joined}")
        # Ensure rendered PR body and For Agents comment stay clean and under GitHub char limits.
        render_pr_body(updated_data, stage_dir)
        render_agent_comment(updated_data)

    try:
        source_label = mpath.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        source_label = mpath.as_posix()

    if dry_run:
        print(f"[dry-run] queue update validated OK ({source_label} + {header_path.name})")
        print(f"[dry-run] pr-header.md block ({platform_id}):\n{header_block}")
        if sync_queue:
            print("[dry-run] would invoke `queue sync --target all` on GitHub PR")
        return {
            "dry_run": True,
            "manifest_path": str(mpath),
            "header_path": str(header_path),
            "platform_id": platform_id,
            "synced": False,
        }

    header_path.write_text(updated_header, encoding="utf-8")
    save_manifest(mpath, updated_data)
    print(f"[queue] updated {source_label} verification and {header_path.name} ({platform_id})")

    synced = False
    if sync_queue:
        rc = sync_comment(
            updated_data,
            check_only=False,
            dry_run=False,
            source_label=source_label,
            target="all",
            queue_dir=qdir,
            manifest_path=mpath,
        )
        if rc != 0:
            raise RuntimeError(f"queue sync returned non-zero exit code ({rc})")
        synced = True

    return {
        "dry_run": False,
        "manifest_path": str(mpath),
        "header_path": str(header_path),
        "platform_id": platform_id,
        "synced": synced,
    }
