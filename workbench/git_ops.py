from __future__ import annotations

import os
import re
import shutil
import stat
import subprocess
from dataclasses import dataclass
from pathlib import Path

from .config import ReflectCppConfig, TargetConfig
from .env import find_vcpkg_toolchain, host_platform


@dataclass
class ResolvedVariant:
    label: str  # "A" or "B"
    spec: str   # user-supplied ref or path
    path: Path  # concrete reflect-cpp source directory
    rev: str    # resolved git SHA (or "local-dirty")
    is_local: bool


@dataclass(frozen=True)
class ParsedRemoteSpec:
    remote_url: str
    remote_ref: str
    local_pin_ref: str | None = None


_GITHUB_PR_URL_RE = re.compile(
    r"^https?://github\.com/([^/\s]+)/([^/\s#?]+)/pull/(\d+)(?:[/?#].*)?$",
    re.IGNORECASE,
)
_GITHUB_TREE_URL_RE = re.compile(
    r"^https?://github\.com/([^/\s]+)/([^/\s#?]+)/tree/([^#?\s]+?)/?(?:[?#].*)?$",
    re.IGNORECASE,
)
_GITHUB_COMMIT_URL_RE = re.compile(
    r"^https?://github\.com/([^/\s]+)/([^/\s#?]+)/commit/([0-9a-fA-F]{7,40})(?:[/?#].*)?$",
    re.IGNORECASE,
)
_UPSTREAM_PR_SHORTHAND_RE = re.compile(
    r"^(?:pr[#/]|#|upstream(?:/pr/|#))(\d+)$",
    re.IGNORECASE,
)
_ORIGIN_PR_SHORTHAND_RE = re.compile(
    r"^(?:origin|fork)(?:/pr/|#)(\d+)$",
    re.IGNORECASE,
)
_REPO_PR_SHORTHAND_RE = re.compile(
    r"^([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)#(\d+)$",
)
_REPO_REF_SHORTHAND_RE = re.compile(
    r"^([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)@([^\s]+)$",
)
_HEX_SHA_RE = re.compile(r"^[0-9a-fA-F]{7,40}$")


def parse_remote_spec(spec: str, rc: ReflectCppConfig) -> ParsedRemoteSpec | None:
    """Parse GitHub PR/branch/commit URLs and PR/cross-repo shorthands into fetch specs."""
    s = spec.strip()
    if not s:
        return None

    m = _GITHUB_PR_URL_RE.match(s)
    if m:
        owner, repo, num = m.group(1), m.group(2), m.group(3)
        repo_clean = repo[:-4] if repo.endswith(".git") else repo
        return ParsedRemoteSpec(
            remote_url=f"https://github.com/{owner}/{repo_clean}.git",
            remote_ref=f"refs/pull/{num}/head",
            local_pin_ref=f"refs/wb/pr/{owner}/{repo_clean}/{num}",
        )

    m = _GITHUB_TREE_URL_RE.match(s)
    if m:
        owner, repo, branch = m.group(1), m.group(2), m.group(3)
        repo_clean = repo[:-4] if repo.endswith(".git") else repo
        return ParsedRemoteSpec(
            remote_url=f"https://github.com/{owner}/{repo_clean}.git",
            remote_ref=branch,
        )

    m = _GITHUB_COMMIT_URL_RE.match(s)
    if m:
        owner, repo, sha = m.group(1), m.group(2), m.group(3)
        repo_clean = repo[:-4] if repo.endswith(".git") else repo
        return ParsedRemoteSpec(
            remote_url=f"https://github.com/{owner}/{repo_clean}.git",
            remote_ref=sha,
        )

    m = _UPSTREAM_PR_SHORTHAND_RE.match(s)
    if m:
        num = m.group(1)
        return ParsedRemoteSpec(
            remote_url=rc.upstream or rc.repo,
            remote_ref=f"refs/pull/{num}/head",
            local_pin_ref=f"refs/wb/pr/upstream/{num}",
        )

    m = _ORIGIN_PR_SHORTHAND_RE.match(s)
    if m:
        num = m.group(1)
        return ParsedRemoteSpec(
            remote_url=rc.repo,
            remote_ref=f"refs/pull/{num}/head",
            local_pin_ref=f"refs/wb/pr/origin/{num}",
        )

    m = _REPO_PR_SHORTHAND_RE.match(s)
    if m:
        owner, repo, num = m.group(1), m.group(2), m.group(3)
        repo_clean = repo[:-4] if repo.endswith(".git") else repo
        return ParsedRemoteSpec(
            remote_url=f"https://github.com/{owner}/{repo_clean}.git",
            remote_ref=f"refs/pull/{num}/head",
            local_pin_ref=f"refs/wb/pr/{owner}/{repo_clean}/{num}",
        )

    m = _REPO_REF_SHORTHAND_RE.match(s)
    if m:
        owner, repo, ref = m.group(1), m.group(2), m.group(3)
        repo_clean = repo[:-4] if repo.endswith(".git") else repo
        return ParsedRemoteSpec(
            remote_url=f"https://github.com/{owner}/{repo_clean}.git",
            remote_ref=ref,
        )

    return None


def _run_git(
    args: list[str],
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
    capture: bool = False,
) -> subprocess.CompletedProcess[str]:
    cmd = ["git", "-c", "core.longpaths=true", *args] if os.name == "nt" else ["git", *args]
    return subprocess.run(
        cmd,
        cwd=str(cwd) if cwd else None,
        env=env,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=True,
        stdout=subprocess.PIPE if capture else None,
        stderr=subprocess.PIPE if capture else None,
    )


def _git_config_get(mirror: Path, key: str, env: dict[str, str]) -> str | None:
    proc = subprocess.run(
        ["git", "config", "--get", key],
        cwd=str(mirror),
        env=env,
        text=True,
        encoding="utf-8",
        errors="replace",
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    )
    return proc.stdout.strip() if proc.returncode == 0 else None


def _git_config_get_all(mirror: Path, key: str, env: dict[str, str]) -> list[str]:
    proc = subprocess.run(
        ["git", "config", "--get-all", key],
        cwd=str(mirror),
        env=env,
        text=True,
        encoding="utf-8",
        errors="replace",
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    )
    if proc.returncode != 0:
        return []
    return [line.strip() for line in proc.stdout.splitlines() if line.strip()]


def _configure_named_remote(mirror: Path, name: str, url: str, env: dict[str, str]) -> None:
    """Configure a bare-repo remote with namespaced branch refs (never mirror=true)."""
    subprocess.run(
        ["git", "config", "--unset-all", f"remote.{name}.mirror"],
        cwd=str(mirror),
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    _run_git(["config", f"remote.{name}.url", url], cwd=mirror, env=env)
    _run_git(
        ["config", "--replace-all", f"remote.{name}.fetch", f"+refs/heads/*:refs/remotes/{name}/*"],
        cwd=mirror,
        env=env,
    )
    _run_git(
        ["config", "--add", f"remote.{name}.fetch", "+refs/tags/*:refs/tags/*"],
        cwd=mirror,
        env=env,
    )


def _migrate_legacy_mirror_if_needed(mirror: Path, rc: ReflectCppConfig, env: dict[str, str]) -> bool:
    """Convert legacy `git clone --mirror` (`+refs/*:refs/*`) into a multi-remote bare cache."""
    is_mirror = (_git_config_get(mirror, "remote.origin.mirror", env) or "").lower() == "true"
    fetches = _git_config_get_all(mirror, "remote.origin.fetch", env)
    has_wildcard = "+refs/*:refs/*" in fetches or "refs/*:refs/*" in fetches
    if not (is_mirror or has_wildcard):
        return False

    # Preserve existing heads under refs/remotes/origin/* so offline resolution keeps working,
    # then drop top-level refs/heads/* so stale heads never shadow updated remote refs.
    heads_out = _run_git(
        ["for-each-ref", "--format=%(refname) %(objectname)", "refs/heads"],
        cwd=mirror,
        env=env,
        capture=True,
    ).stdout
    for line in heads_out.splitlines():
        parts = line.strip().split()
        if len(parts) != 2:
            continue
        refname, sha = parts
        branch = refname[len("refs/heads/"):]
        remote_ref = f"refs/remotes/origin/{branch}"
        exists = subprocess.run(
            ["git", "show-ref", "--verify", "--quiet", remote_ref],
            cwd=str(mirror),
            env=env,
        )
        if exists.returncode != 0:
            _run_git(["update-ref", remote_ref, sha], cwd=mirror, env=env)
        _run_git(["update-ref", "-d", refname], cwd=mirror, env=env)

    _configure_named_remote(mirror, "origin", rc.repo, env)
    return True


def _configured_remotes(rc: ReflectCppConfig) -> list[tuple[str, str]]:
    remotes: list[tuple[str, str]] = [("origin", rc.repo)]
    if rc.upstream and rc.upstream != rc.repo:
        remotes.append(("upstream", rc.upstream))
    return remotes


def _fetch_remotes(mirror: Path, remotes: list[str], env: dict[str, str]) -> None:
    for name in remotes:
        _run_git(["fetch", "--prune", name], cwd=mirror, env=env)


def ensure_reflect_cpp_mirror(
    rc: ReflectCppConfig,
    work_dir: Path,
    env: dict[str, str],
    refresh: bool = False,
) -> Path:
    """Ensure the bare multi-remote reflect-cpp cache (origin + upstream) exists."""
    mirror = work_dir / "reflect-cpp" / "mirror.git"
    mirror.parent.mkdir(parents=True, exist_ok=True)
    remotes = _configured_remotes(rc)

    if not mirror.exists():
        print(f"[git] initializing bare reflect-cpp cache -> {mirror}")
        _run_git(["init", "--bare", str(mirror)], env=env)
        for name, url in remotes:
            print(f"[git] adding remote {name} -> {url}")
            _configure_named_remote(mirror, name, url, env)
        _fetch_remotes(mirror, [name for name, _ in remotes], env)
        return mirror

    _migrate_legacy_mirror_if_needed(mirror, rc, env)

    newly_configured: list[str] = []
    for name, url in remotes:
        cur_url = _git_config_get(mirror, f"remote.{name}.url", env)
        cur_fetches = _git_config_get_all(mirror, f"remote.{name}.fetch", env)
        expected_head_fetch = f"+refs/heads/*:refs/remotes/{name}/*"
        if cur_url != url or expected_head_fetch not in cur_fetches:
            _configure_named_remote(mirror, name, url, env)
            newly_configured.append(name)

    if refresh:
        print(f"[git] fetching updates into {mirror}")
        _fetch_remotes(mirror, [name for name, _ in remotes], env)
    elif newly_configured:
        print(f"[git] fetching new remote(s) {', '.join(newly_configured)} into {mirror}")
        _fetch_remotes(mirror, newly_configured, env)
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


def _try_resolve_local_ref(
    mirror: Path,
    spec: str,
    rc: ReflectCppConfig,
    env: dict[str, str],
) -> str | None:
    """Resolve a git ref against cached origin/upstream branches, tags, or commits."""
    candidates: list[str] = []
    if spec.startswith("upstream/"):
        branch = spec[len("upstream/"):]
        if rc.upstream and rc.upstream != rc.repo:
            candidates.append(f"refs/remotes/upstream/{branch}")
        else:
            candidates.append(f"refs/remotes/origin/{branch}")
    elif spec.startswith("origin/"):
        branch = spec[len("origin/"):]
        candidates.append(f"refs/remotes/origin/{branch}")
    elif spec.startswith("fork/"):
        branch = spec[len("fork/"):]
        candidates.append(f"refs/remotes/origin/{branch}")
    else:
        candidates.append(f"refs/remotes/origin/{spec}")
        if rc.upstream and rc.upstream != rc.repo:
            candidates.append(f"refs/remotes/upstream/{spec}")
        candidates.append(f"refs/tags/{spec}")
        candidates.append(spec)

    for cand in candidates:
        proc = subprocess.run(
            ["git", "rev-parse", "--verify", f"{cand}^{{commit}}"],
            cwd=str(mirror),
            env=env,
            text=True,
            encoding="utf-8",
            errors="replace",
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
        if proc.returncode == 0:
            sha = proc.stdout.strip()
            if sha:
                return sha
    return None


def resolve_reflect_cpp_variant(
    label: str,
    spec: str,
    rc: ReflectCppConfig,
    work_dir: Path,
    env: dict[str, str],
    refresh: bool = False,
) -> ResolvedVariant:
    """Resolve a variant spec (local dir, GitHub PR/branch/commit URL, PR shorthand, or git ref)."""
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
    remote_spec = parse_remote_spec(spec, rc)
    if remote_spec is not None:
        print(f"[git] fetching {remote_spec.remote_ref} from {remote_spec.remote_url}")
        _run_git(
            ["fetch", "--no-tags", remote_spec.remote_url, remote_spec.remote_ref],
            cwd=mirror,
            env=env,
        )
        full_sha = _run_git(
            ["rev-parse", "--verify", "FETCH_HEAD^{commit}"],
            cwd=mirror,
            env=env,
            capture=True,
        ).stdout.strip()
        if remote_spec.local_pin_ref:
            _run_git(["update-ref", remote_spec.local_pin_ref, full_sha], cwd=mirror, env=env)
    else:
        full_sha = _try_resolve_local_ref(mirror, spec, rc, env)
        if full_sha is None:
            remotes = [name for name, _ in _configured_remotes(rc)]
            _fetch_remotes(mirror, remotes, env)
            full_sha = _try_resolve_local_ref(mirror, spec, rc, env)
        if full_sha is None and _HEX_SHA_RE.match(spec.strip()):
            for _name, url in _configured_remotes(rc):
                proc = subprocess.run(
                    ["git", "fetch", "--no-tags", url, spec.strip()],
                    cwd=str(mirror),
                    env=env,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                if proc.returncode == 0:
                    full_sha = _try_resolve_local_ref(mirror, "FETCH_HEAD", rc, env)
                    if full_sha:
                        break
        if full_sha is None:
            raise RuntimeError(
                f"Could not resolve reflect-cpp ref '{spec}' in {mirror} "
                f"(checked origin={rc.repo}, upstream={rc.upstream}). "
                "Supported specs: local path, branch/tag/SHA, upstream/<branch>, "
                "pr/<N>, #<N>, owner/repo#<N>, owner/repo@<ref>, or GitHub PR/tree/commit URL."
            )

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
    *,
    no_vcpkg: bool = False,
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
    skip_vcpkg_sub = (
        no_vcpkg
        or find_vcpkg_toolchain(env) is not None
        or (host_platform() == "macos" and target.injection == "vcpkg_overlay")
    )
    if "vcpkg" in submodules and skip_vcpkg_sub:
        reason = "no-vcpkg / macOS fallback" if (no_vcpkg or find_vcpkg_toolchain(env) is None) else "using system vcpkg"
        print(f"[git] skipping vcpkg submodule for {target.name} ({reason})")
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


def _is_junction(path: Path) -> bool:
    """Return True if path is a Windows NTFS directory junction (Python 3.9+ safe)."""
    if os.name != "nt":
        return False
    is_junc = getattr(path, "is_junction", None)
    if callable(is_junc):
        try:
            return bool(is_junc())
        except OSError:
            return False
    try:
        st = os.lstat(path)
    except OSError:
        return False
    reparse_tag = getattr(st, "st_reparse_tag", 0)
    io_mount_point = getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", 0xA0000003)
    if reparse_tag:
        return reparse_tag == io_mount_point
    reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x0400)
    return bool(getattr(st, "st_file_attributes", 0) & reparse_flag) and not path.is_symlink()


def _replace_with_link(src: Path, dst: Path) -> None:
    is_junc = _is_junction(dst)
    if dst.is_symlink() or is_junc:
        try:
            if dst.resolve() == src.resolve():
                return
        except OSError:
            pass
        if is_junc:
            dst.rmdir()
        else:
            try:
                dst.unlink()
            except OSError:
                dst.rmdir()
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
