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
    """Minimal TOML parser for Python 3.10 hosts without tomllib/tomli."""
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

    def parse_val(raw_val: str) -> Any:
        v = raw_val.strip()
        if v == "true":
            return True
        if v == "false":
            return False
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
            # Handle multiline arrays
            while val.startswith("[") and val.count("[") > val.count("]") and i < len(lines):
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
    reflect_cpp_install_args: list[str] = field(default_factory=list)
    build_targets: list[str] = field(default_factory=list)
    ctest_enabled: bool = True
    ctest_regex: str | None = None
    ctest_jobs: int | None = None
    bench_command: list[str] = field(default_factory=list)
    notes: str = ""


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
            reflect_cpp_install_args=list(cfg.get("reflect_cpp_install_args", [])),
            build_targets=list(cfg.get("build_targets", [])),
            ctest_enabled=bool(cfg.get("ctest_enabled", True)),
            ctest_regex=cfg.get("ctest_regex"),
            ctest_jobs=int(cfg["ctest_jobs"]) if "ctest_jobs" in cfg else None,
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
