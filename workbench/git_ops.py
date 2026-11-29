from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from .config import ReflectCppConfig, TargetConfig
from .env import find_vcpkg_toolchain


@dataclass
class ResolvedVariant:
    label: str  # "A" or "B"
    spec: str   # user-supplied ref or path
    path: Path  # concrete reflect-cpp source directory
    rev: str    # resolved git SHA (or "local-dirty")
    is_local: bool


def _run_git(
    args: list[str],
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
    capture: bool = False,
) -> subprocess.CompletedProcess[str]:
    cmd = ["git", *args]
    return subprocess.run(
        cmd,
        cwd=str(cwd) if cwd else None,
        env=env,
        text=True,
        check=True,
        stdout=subprocess.PIPE if capture else None,
        stderr=subprocess.PIPE if capture else None,
    )


def ensure_reflect_cpp_mirror(
    rc: ReflectCppConfig,
    work_dir: Path,
    env: dict[str, str],
    refresh: bool = False,
) -> Path:
    mirror = work_dir / "reflect-cpp" / "mirror.git"
    mirror.parent.mkdir(parents=True, exist_ok=True)
    if not mirror.exists():
        print(f"[git] cloning bare mirror of {rc.repo} -> {mirror}")
        _run_git(["clone", "--mirror", rc.repo, str(mirror)], env=env)
    elif refresh:
        print(f"[git] fetching updates into {mirror}")
        _run_git(["fetch", "--all", "--tags", "--prune"], cwd=mirror, env=env)
    return mirror


def _git_describe_path(path: Path, env: dict[str, str]) -> str:
    try:
        sha = _run_git(
            ["rev-parse", "--short=12", "HEAD"], cwd=path, env=env, capture=True
        ).stdout.strip()
        dirty = _run_git(
            ["status", "--porcelain"], cwd=path, env=env, capture=True
        ).stdout.strip()
        return f"{sha}-dirty" if dirty else sha
    except Exception:
        return "local"


def resolve_reflect_cpp_variant(
    label: str,
    spec: str,
    rc: ReflectCppConfig,
    work_dir: Path,
    env: dict[str, str],
    refresh: bool = False,
) -> ResolvedVariant:
    """Resolve a variant spec (either an existing local directory or a git ref)."""
    cand = Path(spec).expanduser()
    if cand.exists() and cand.is_dir():
        resolved = cand.resolve()
        return ResolvedVariant(
            label=label,
            spec=spec,
            path=resolved,
            rev=_git_describe_path(resolved, env),
            is_local=True,
        )

    mirror = ensure_reflect_cpp_mirror(rc, work_dir, env, refresh=refresh)
    # Try resolving the ref; if missing, fetch once and retry.
    try:
        full_sha = _run_git(
            ["rev-parse", "--verify", f"{spec}^{{commit}}"], cwd=mirror, env=env, capture=True
        ).stdout.strip()
    except subprocess.CalledProcessError:
        _run_git(["fetch", "--all", "--tags", "--prune"], cwd=mirror, env=env)
        full_sha = _run_git(
            ["rev-parse", "--verify", f"{spec}^{{commit}}"], cwd=mirror, env=env, capture=True
        ).stdout.strip()

    wt_dir = work_dir / "reflect-cpp" / f"wt-{label}"
    if wt_dir.exists():
        try:
            _run_git(["checkout", "--detach", "--force", full_sha], cwd=wt_dir, env=env)
            _run_git(["clean", "-fdx", "-e", ".work"], cwd=wt_dir, env=env)
        except subprocess.CalledProcessError:
            shutil.rmtree(wt_dir, ignore_errors=True)
            _run_git(["worktree", "prune"], cwd=mirror, env=env)
            _run_git(
                ["worktree", "add", "--detach", "--force", str(wt_dir), full_sha],
                cwd=mirror,
                env=env,
            )
    else:
        _run_git(["worktree", "prune"], cwd=mirror, env=env)
        _run_git(
            ["worktree", "add", "--detach", "--force", str(wt_dir), full_sha],
            cwd=mirror,
            env=env,
        )

    return ResolvedVariant(
        label=label,
        spec=spec,
        path=wt_dir.resolve(),
        rev=full_sha[:12],
        is_local=False,
    )


def apply_target_patches(
    target: TargetConfig,
    corpus_root: Path | None,
    repo_dir: Path,
    env: dict[str, str],
) -> None:
    """Apply any workbench patches stored in targets/<name>/patches/*.patch."""
    if corpus_root is None:
        return
    patches_dir = corpus_root / "targets" / target.name / "patches"
    if not patches_dir.exists():
        return
    for patch in sorted(patches_dir.glob("*.patch")):
        check = subprocess.run(
            ["git", "apply", "--reverse", "--check", str(patch)],
            cwd=str(repo_dir),
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        if check.returncode != 0:
            print(f"[patch] applying {patch.name} to {target.name} ({repo_dir.name})")
            _run_git(["apply", str(patch)], cwd=repo_dir, env=env)


def ensure_target_checkout(
    target: TargetConfig,
    corpus_root: Path,
    work_dir: Path,
    env: dict[str, str],
) -> Path | None:
    """Fetch & pin a target's git repository (and required submodules) into .work/repos/<name>."""
    if target.kind == "local":
        assert target.source_dir is not None
        return (corpus_root / target.source_dir).resolve()
    if target.kind == "reflect_cpp_self":
        return None

    assert target.repo and target.rev
    repo_dir = work_dir / "repos" / target.name
    repo_dir.parent.mkdir(parents=True, exist_ok=True)

    just_cloned = False
    if not repo_dir.exists():
        print(f"[git] cloning {target.repo} -> {repo_dir}")
        _run_git(["clone", "--no-checkout", target.repo, str(repo_dir)], env=env)
        just_cloned = True

    try:
        current = _run_git(["rev-parse", "HEAD"], cwd=repo_dir, env=env, capture=True).stdout.strip()
    except subprocess.CalledProcessError:
        current = ""

    has_worktree = any(p.name != ".git" for p in repo_dir.iterdir())
    if just_cloned or not has_worktree or current != target.rev:
        try:
            _run_git(["cat-file", "-e", f"{target.rev}^{{commit}}"], cwd=repo_dir, env=env, capture=True)
        except subprocess.CalledProcessError:
            _run_git(["fetch", "--all", "--tags"], cwd=repo_dir, env=env)
        _run_git(["checkout", "--detach", "--force", target.rev], cwd=repo_dir, env=env)

    apply_target_patches(target, corpus_root, repo_dir, env)

    submodules = list(target.submodules)
    if "vcpkg" in submodules and find_vcpkg_toolchain(env) is not None:
        print(f"[git] skipping vcpkg submodule for {target.name} (using system vcpkg)")
        submodules = [s for s in submodules if s != "vcpkg"]

    if submodules:
        print(f"[git] updating submodules for {target.name}: {', '.join(submodules)}")
        _run_git(
            ["submodule", "update", "--init", "--recursive", *submodules],
            cwd=repo_dir,
            env=env,
        )

    return repo_dir.resolve()


def prepare_submodule_swap_worktree(
    target: TargetConfig,
    base_repo: Path,
    variant: ResolvedVariant,
    work_dir: Path,
    env: dict[str, str],
    corpus_root: Path | None = None,
) -> Path:
    """Create a per-variant worktree of a submodule_swap target with reflect-cpp swapped in."""
    assert target.submodule_path and target.rev
    wt_dir = work_dir / "repos" / f"{target.name}-{variant.label}"
    if not wt_dir.exists():
        _run_git(["worktree", "prune"], cwd=base_repo, env=env)
        _run_git(
            ["worktree", "add", "--detach", "--force", str(wt_dir), target.rev],
            cwd=base_repo,
            env=env,
        )
    else:
        _run_git(["checkout", "--detach", "--force", target.rev], cwd=wt_dir, env=env)

    apply_target_patches(target, corpus_root, wt_dir, env)

    # Reuse the non-reflect-cpp submodules (e.g. external/slang) via symlink/junction when possible.
    for sub in target.submodules:
        src_sub = base_repo / sub
        dst_sub = wt_dir / sub
        if src_sub.exists():
            _replace_with_link(src_sub, dst_sub)

    # Point the reflect-cpp submodule path directly at variant.path.
    reflect_dst = wt_dir / target.submodule_path
    _replace_with_link(variant.path, reflect_dst)
    return wt_dir.resolve()


def _replace_with_link(src: Path, dst: Path) -> None:
    if dst.is_symlink():
        if dst.resolve() == src.resolve():
            return
        dst.unlink()
    elif dst.exists():
        # Empty placeholder directory created by git checkout for an uninitialized submodule
        if dst.is_dir() and not any(dst.iterdir()):
            dst.rmdir()
        else:
            shutil.rmtree(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.symlink(src, dst, target_is_directory=True)
    except OSError:
        # Windows without Developer Mode: try directory junction via mklink /J
        if os.name == "nt":
            subprocess.run(
                ["cmd", "/c", "mklink", "/J", str(dst), str(src)],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        else:
            raise
