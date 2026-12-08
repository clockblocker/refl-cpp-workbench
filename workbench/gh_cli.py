"""Shared GitHub CLI discovery and `bgh` (better-gh) / `gh` transport helpers.

Prefers `bgh` (`better-gh`) when available on PATH, probes optional newer `bgh`
capabilities (`sync`, `auth`, `api`, `issue list --all/--marker`) with a
per-executable cache, and falls back cleanly to `gh` when `bgh` is absent.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

_CAPABILITY_CACHE: dict[tuple[str, str], bool] = {}
_VERSION_CACHE: dict[str, str | None] = {}


def clear_capability_cache() -> None:
    """Reset cached `bgh` capability and version probes (intended for tests)."""
    _CAPABILITY_CACHE.clear()
    _VERSION_CACHE.clear()


def _search_path(env: dict[str, str] | None = None) -> str | None:
    if env is None:
        return None
    return env.get("PATH") or env.get("Path")


def find_bgh(env: dict[str, str] | None = None) -> str | None:
    """Return the path to `bgh` (or `better-gh`) on PATH, or None."""
    path = _search_path(env)
    return shutil.which("bgh", path=path) or shutil.which("better-gh", path=path)


def find_gh(env: dict[str, str] | None = None) -> str | None:
    """Return the path to `gh` on PATH, or None."""
    return shutil.which("gh", path=_search_path(env))


def preferred_gh_cli(env: dict[str, str] | None = None) -> tuple[str, str] | None:
    """Return `('bgh', path)` if `bgh` is installed, else `('gh', path)`, else None."""
    bgh = find_bgh(env)
    if bgh:
        return ("bgh", bgh)
    gh = find_gh(env)
    if gh:
        return ("gh", gh)
    return None


def probe_cli_version(exe: str, env: dict[str, str] | None = None) -> str | None:
    """Return the first line of `<exe> --version`, cached per executable path."""
    if exe in _VERSION_CACHE:
        return _VERSION_CACHE[exe]
    try:
        out = subprocess.check_output(
            [exe, "--version"],
            text=True,
            encoding="utf-8",
            errors="replace",
            stderr=subprocess.STDOUT,
            env=env,
            timeout=5,
        )
        first = next((ln.strip() for ln in out.splitlines() if ln.strip()), None)
    except Exception:
        first = None
    _VERSION_CACHE[exe] = first
    return first


def _probe_help(exe: str, subargs: list[str], env: dict[str, str] | None = None) -> str:
    try:
        proc = subprocess.run(
            [exe, *subargs, "--help"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            timeout=5,
            check=False,
        )
        return (proc.stdout or "") + "\n" + (proc.stderr or "")
    except Exception:
        return ""


def bgh_supports(
    feature: str,
    *,
    exe: str | None = None,
    env: dict[str, str] | None = None,
) -> bool:
    """Return True if the installed `bgh` supports an optional feature.

    Supported feature keys:
      - ``"sync"``: top-level `bgh sync` subcommand
      - ``"auth"``: top-level `bgh auth` subcommand (`token` / `status`)
      - ``"api"``: top-level `bgh api` subcommand (`graphql`)
      - ``"issue-list-all"``: `bgh issue list --all` pagination
      - ``"issue-list-marker"``: `bgh issue list --marker` body filter
    """
    resolved = exe or find_bgh(env)
    if not resolved:
        return False
    cache_key = (resolved, feature)
    if cache_key in _CAPABILITY_CACHE:
        return _CAPABILITY_CACHE[cache_key]

    supported = False
    if feature in ("sync", "auth", "api"):
        help_txt = _probe_help(resolved, [], env=env)
        supported = bool(re.search(rf"(?m)^\s+{re.escape(feature)}\b", help_txt))
    elif feature == "issue-list-all":
        help_txt = _probe_help(resolved, ["issue", "list"], env=env)
        supported = "--all" in help_txt
    elif feature == "issue-list-marker":
        help_txt = _probe_help(resolved, ["issue", "list"], env=env)
        supported = "--marker" in help_txt

    _CAPABILITY_CACHE[cache_key] = supported
    return supported


def _format_bgh_error(cmd: list[str], returncode: int, stdout: str, stderr: str) -> str:
    raw = (stderr or stdout or "").strip()
    if raw.startswith("{"):
        try:
            payload = json.loads(raw)
            if isinstance(payload, dict) and payload.get("message"):
                err = payload.get("error") or "Error"
                msg = str(payload["message"])
                hint = payload.get("hint")
                detail = f"{err}: {msg}" + (f" ({hint})" if hint else "")
                return f"bgh command failed (exit {returncode}): {' '.join(cmd)}\n{detail}"
        except Exception:
            pass
    return f"bgh command failed (exit {returncode}): {' '.join(cmd)}\n{raw}"


def run_bgh(
    args: list[str],
    *,
    input_text: str | None = None,
    env: dict[str, str] | None = None,
    exe: str | None = None,
) -> str:
    """Run `bgh` with UTF-8 I/O and raise RuntimeError with structured detail on failure."""
    bgh = exe or find_bgh(env) or "bgh"
    cmd = [bgh, *args]
    proc = subprocess.run(
        cmd,
        input=input_text,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(_format_bgh_error(cmd, proc.returncode, proc.stdout, proc.stderr))
    return proc.stdout


def run_bgh_json(
    args: list[str],
    *,
    input_text: str | None = None,
    env: dict[str, str] | None = None,
    exe: str | None = None,
) -> Any:
    """Run `bgh ... --format json` and parse stdout as JSON."""
    full_args = list(args)
    if "--format" not in full_args and "-f" not in full_args:
        full_args.extend(["--format", "json"])
    raw = run_bgh(full_args, input_text=input_text, env=env, exe=exe)
    return json.loads(raw)


def _has_gh_hosts_token(env: dict[str, str] | None = None) -> bool:
    src = env if env is not None else os.environ
    cfg_dir = src.get("GH_CONFIG_DIR") or str(Path.home() / ".config" / "gh")
    hosts = Path(cfg_dir) / "hosts.yml"
    if not hosts.is_file():
        return False
    try:
        text = hosts.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    return bool(re.search(r"^\s+oauth_token\s*:\s*\S+", text, re.MULTILINE))


def detect_auth_token(env: dict[str, str] | None = None) -> str | None:
    """Resolve a GitHub token via `bgh auth token` (preferred) or `gh auth token`.

    Returns None immediately if GH_TOKEN or GITHUB_TOKEN is already set in `env`.
    """
    src = env if env is not None else os.environ
    if src.get("GH_TOKEN") or src.get("GITHUB_TOKEN"):
        return None
    if src.get("BETTER_GH_TOKEN"):
        return src["BETTER_GH_TOKEN"].strip() or None

    bgh = find_bgh(env)
    if bgh and bgh_supports("auth", exe=bgh, env=env):
        try:
            tok = subprocess.check_output(
                [bgh, "auth", "token"],
                text=True,
                encoding="utf-8",
                errors="replace",
                stderr=subprocess.DEVNULL,
                env=env,
                timeout=5,
            ).strip()
            if tok:
                return tok
        except Exception:
            pass

    gh = find_gh(env)
    if gh:
        try:
            tok = subprocess.check_output(
                [gh, "auth", "token"],
                text=True,
                encoding="utf-8",
                errors="replace",
                stderr=subprocess.DEVNULL,
                env=env,
                timeout=5,
            ).strip()
            if tok:
                return tok
        except Exception:
            pass

    return None


def detect_github_cli_status(env: dict[str, str] | None = None) -> dict[str, Any]:
    """Inspect `bgh` / `gh` availability, versions, capabilities, and auth for `refl-wb doctor`."""
    src = env if env is not None else os.environ
    bgh = find_bgh(env)
    gh = find_gh(env)
    bgh_ver = probe_cli_version(bgh, env=env) if bgh else None
    gh_ver = probe_cli_version(gh, env=env) if gh else None

    preferred = "bgh" if bgh else ("gh" if gh else None)
    auth_status = "unauthenticated"
    auth_detail = "set GH_TOKEN / GITHUB_TOKEN or run `gh auth login`"

    if bgh and bgh_supports("auth", exe=bgh, env=env):
        try:
            payload = run_bgh_json(["auth", "status"], env=env, exe=bgh)
            if isinstance(payload, dict) and payload.get("authenticated"):
                auth_status = "authenticated"
                login = payload.get("login") or "?"
                source = payload.get("source") or "bgh"
                rl = payload.get("rateLimit") or {}
                rl_txt = (
                    f", rate {rl['remaining']}/{rl['limit']}"
                    if isinstance(rl, dict) and rl.get("remaining") is not None and rl.get("limit") is not None
                    else ""
                )
                auth_detail = f"@{login} via {source}{rl_txt}"
            elif isinstance(payload, dict):
                auth_status = "unauthenticated"
        except Exception:
            pass

    if auth_status == "unauthenticated":
        for var in ("BETTER_GH_TOKEN", "GH_TOKEN", "GITHUB_TOKEN"):
            if (src.get(var) or "").strip():
                auth_status = "authenticated"
                auth_detail = f"token via env:{var}"
                break

    if auth_status == "unauthenticated" and _has_gh_hosts_token(env):
        auth_status = "authenticated"
        auth_detail = "token via ~/.config/gh/hosts.yml"

    if auth_status == "unauthenticated" and gh:
        try:
            tok = subprocess.check_output(
                [gh, "auth", "token"],
                text=True,
                encoding="utf-8",
                errors="replace",
                stderr=subprocess.DEVNULL,
                env=env,
                timeout=5,
            ).strip()
            if tok:
                auth_status = "authenticated"
                auth_detail = "token via gh auth"
        except Exception:
            pass

    return {
        "bgh_path": bgh,
        "bgh_version": bgh_ver,
        "gh_path": gh,
        "gh_version": gh_ver,
        "preferred": preferred,
        "auth_status": auth_status,
        "auth_detail": auth_detail,
    }
