from __future__ import annotations

import ast
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

try:
    import tomllib  # type: ignore[import-not-found]
except ModuleNotFoundError:
    try:
        import tomli as tomllib  # type: ignore[import-not-found,no-redef]
    except ModuleNotFoundError:
        tomllib = None  # type: ignore[assignment]


def _parse_toml_fallback(text: str) -> dict[str, Any]:
    """Minimal TOML parser for Python 3.9/3.10 hosts without tomllib/tomli."""
    root: dict[str, Any] = {}
    current: dict[str, Any] = root
    lines = text.splitlines()
    i = 0

    def strip_comment(s: str) -> str:
        in_str = False
        esc = False
        for idx, ch in enumerate(s):
            if esc:
                esc = False
                continue
            if ch == "\\" and in_str:
                esc = True
                continue
            if ch == '"':
                in_str = not in_str
            elif ch == "#" and not in_str:
                return s[:idx]
        return s

    def split_top_level(s: str, sep: str = ",") -> list[str]:
        parts: list[str] = []
        buf: list[str] = []
        in_str = False
        esc = False
        depth = 0
        for ch in s:
            if esc:
                buf.append(ch)
                esc = False
                continue
            if ch == "\\" and in_str:
                buf.append(ch)
                esc = True
                continue
            if ch == '"':
                in_str = not in_str
                buf.append(ch)
                continue
            if not in_str:
                if ch in "[{":
                    depth += 1
                elif ch in "]}":
                    depth -= 1
                elif ch == sep and depth == 0:
                    parts.append("".join(buf).strip())
                    buf = []
                    continue
            buf.append(ch)
        tail = "".join(buf).strip()
        if tail:
            parts.append(tail)
        return parts

    def parse_val(raw_val: str) -> Any:
        v = raw_val.strip()
        if v == "true":
            return True
        if v == "false":
            return False
        if v.startswith("{") and v.endswith("}"):
            inner = v[1:-1].strip()
            out: dict[str, Any] = {}
            if not inner:
                return out
            for item in split_top_level(inner, ","):
                k, val_part = item.split("=", 1)
                out[k.strip().strip('"')] = parse_val(val_part)
            return out
        # Convert JSON/TOML booleans inside arrays before literal_eval
        v_py = v.replace("true", "True").replace("false", "False") if v.startswith("[") else v
        return ast.literal_eval(v_py)

    while i < len(lines):
        line = strip_comment(lines[i]).strip()
        i += 1
        if not line:
            continue
        if line.startswith("[") and line.endswith("]"):
            path = [p.strip().strip('"') for p in line[1:-1].split(".")]
            cur = root
            for part in path:
                cur = cur.setdefault(part, {})
            current = cur
            continue
        if "=" in line:
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip()
            # Handle multiline arrays or inline tables
            while (
                (val.startswith("[") and val.count("[") > val.count("]"))
                or (val.startswith("{") and val.count("{") > val.count("}"))
            ) and i < len(lines):
                val += " " + strip_comment(lines[i]).strip()
                i += 1
            current[key] = parse_val(val)
    return root


@dataclass
class ReflectCppConfig:
    repo: str
    upstream: str
    default_branch: str
    default_rev: str


@dataclass
class TargetConfig:
    name: str
    tier: int
    kind: str  # "local" | "reflect_cpp_self" | "git"
    platforms: list[str]
    injection: str  # "direct_subdir" | "self" | "fetchcontent" | "cpm" | "submodule_swap" | "vcpkg_overlay"
    repo: str | None = None
    rev: str | None = None
    source_dir: str | None = None
    source_subdir: str | None = None
    submodules: list[str] = field(default_factory=list)
    cmake_source_var: str | None = None
    fetchcontent_name: str | None = None
    cpm_name: str | None = None
    submodule_path: str | None = None
    docker_dir: str | None = None
    cmake_args: list[str] = field(default_factory=list)
    cmake_args_no_vcpkg: list[str] = field(default_factory=list)
    cmake_args_macos: list[str] = field(default_factory=list)
    cmake_args_linux: list[str] = field(default_factory=list)
    cmake_args_windows: list[str] = field(default_factory=list)
    reflect_cpp_install_args: list[str] = field(default_factory=list)
    build_targets: list[str] = field(default_factory=list)
    size_artifacts: list[str] = field(default_factory=list)
    surgical_tus: list[str] = field(default_factory=list)
    control_tu: str | None = None
    build_type_overrides: dict[str, str] = field(default_factory=dict)
    use_vcpkg: bool = False
    needs_citm_catalog: bool = False
    ctest_enabled: bool = True
    ctest_regex: str | None = None
    ctest_exclude_regex: str | None = None
    ctest_jobs: int | None = None
    recommended_jobs: int | None = None
    recommended_jobs_by_build_type: dict[str, int] = field(default_factory=dict)
    ram_per_job_gib: float | None = None
    ram_per_job_gib_by_build_type: dict[str, float] = field(default_factory=dict)
    est_duration_sec: float = 60.0
    resource_locks: list[str] = field(default_factory=list)
    boost_root_cache: str | None = None
    bench_command: list[str] = field(default_factory=list)
    notes: str = ""

    def platform_cmake_args(self, platform: str) -> list[str]:
        if platform == "macos":
            return list(self.cmake_args_macos)
        if platform == "linux":
            return list(self.cmake_args_linux)
        if platform == "windows":
            return list(self.cmake_args_windows)
        return []

    def effective_build_type(self, requested: str) -> str:
        return self.build_type_overrides.get(requested, requested)

    def recommended_jobs_for_build_type(self, requested_build_type: str) -> int | None:
        eff = self.effective_build_type(requested_build_type)
        if eff in self.recommended_jobs_by_build_type:
            return self.recommended_jobs_by_build_type[eff]
        return self.recommended_jobs

    def ram_per_job_for_build_type(self, requested_build_type: str) -> float | None:
        eff = self.effective_build_type(requested_build_type)
        if eff in self.ram_per_job_gib_by_build_type:
            return self.ram_per_job_gib_by_build_type[eff]
        return self.ram_per_job_gib


@dataclass
class CorpusConfig:
    root: Path
    reflect_cpp: ReflectCppConfig
    targets: dict[str, TargetConfig]


def load_corpus(root: Path, manifest_name: str = "corpus.toml") -> CorpusConfig:
    manifest = root / manifest_name
    if tomllib is not None:
        with manifest.open("rb") as f:
            raw = tomllib.load(f)
    else:
        raw = _parse_toml_fallback(manifest.read_text(encoding="utf-8"))

    rc = raw["reflect_cpp"]
    reflect_cfg = ReflectCppConfig(
        repo=rc["repo"],
        upstream=rc.get("upstream", rc["repo"]),
        default_branch=rc.get("default_branch", "main"),
        default_rev=rc["default_rev"],
    )

    targets: dict[str, TargetConfig] = {}
    for name, cfg in raw.get("targets", {}).items():
        targets[name] = TargetConfig(
            name=name,
            tier=int(cfg["tier"]),
            kind=cfg["kind"],
            platforms=list(cfg.get("platforms", ["windows", "linux", "macos"])),
            injection=cfg["injection"],
            repo=cfg.get("repo"),
            rev=cfg.get("rev"),
            source_dir=cfg.get("source_dir"),
            source_subdir=cfg.get("source_subdir"),
            submodules=list(cfg.get("submodules", [])),
            cmake_source_var=cfg.get("cmake_source_var"),
            fetchcontent_name=cfg.get("fetchcontent_name"),
            cpm_name=cfg.get("cpm_name"),
            submodule_path=cfg.get("submodule_path"),
            docker_dir=cfg.get("docker_dir"),
            cmake_args=list(cfg.get("cmake_args", [])),
            cmake_args_no_vcpkg=list(cfg.get("cmake_args_no_vcpkg", [])),
            cmake_args_macos=list(cfg.get("cmake_args_macos", [])),
            cmake_args_linux=list(cfg.get("cmake_args_linux", [])),
            cmake_args_windows=list(cfg.get("cmake_args_windows", [])),
            reflect_cpp_install_args=list(cfg.get("reflect_cpp_install_args", [])),
            build_targets=list(cfg.get("build_targets", [])),
            size_artifacts=list(cfg.get("size_artifacts", [])),
            surgical_tus=list(cfg.get("surgical_tus", [])),
            control_tu=cfg.get("control_tu"),
            build_type_overrides=dict(cfg.get("build_type_overrides", {})),
            use_vcpkg=bool(cfg.get("use_vcpkg", False)),
            needs_citm_catalog=bool(cfg.get("needs_citm_catalog", False)),
            ctest_enabled=bool(cfg.get("ctest_enabled", True)),
            ctest_regex=cfg.get("ctest_regex"),
            ctest_exclude_regex=cfg.get("ctest_exclude_regex"),
            ctest_jobs=int(cfg["ctest_jobs"]) if "ctest_jobs" in cfg else None,
            recommended_jobs=(
                int(cfg["recommended_jobs"]) if "recommended_jobs" in cfg else None
            ),
            recommended_jobs_by_build_type={
                str(k): int(v) for k, v in cfg.get("recommended_jobs_by_build_type", {}).items()
            },
            ram_per_job_gib=(
                float(cfg["ram_per_job_gib"]) if "ram_per_job_gib" in cfg else None
            ),
            ram_per_job_gib_by_build_type={
                str(k): float(v)
                for k, v in cfg.get("ram_per_job_gib_by_build_type", {}).items()
            },
            est_duration_sec=float(cfg.get("est_duration_sec", 60.0)),
            resource_locks=list(cfg.get("resource_locks", [])),
            boost_root_cache=cfg.get("boost_root_cache"),
            bench_command=list(cfg.get("bench_command", [])),
            notes=cfg.get("notes", ""),
        )

    return CorpusConfig(root=root, reflect_cpp=reflect_cfg, targets=targets)


def select_targets(
    corpus: CorpusConfig,
    platform: str,
    names: list[str] | None = None,
    max_tier: int | None = None,
    exact_tier: int | None = None,
    include_unsupported: bool = False,
) -> list[TargetConfig]:
    if names:
        unknown = [n for n in names if n not in corpus.targets]
        if unknown:
            raise ValueError(
                f"Unknown target(s): {', '.join(unknown)}. "
                f"Available: {', '.join(corpus.targets)}"
            )
        selected = [corpus.targets[n] for n in names]
    else:
        selected = list(corpus.targets.values())
        if exact_tier is not None:
            selected = [t for t in selected if t.tier == exact_tier]
        elif max_tier is not None:
            selected = [t for t in selected if t.tier <= max_tier]

    if not include_unsupported:
        selected = [t for t in selected if platform in t.platforms]
    return selected
