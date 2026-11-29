from __future__ import annotations

import os
import platform
import re
import shutil
import subprocess
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

CITM_CATALOG_URL = (
    "https://raw.githubusercontent.com/miloyip/nativejson-benchmark/master/data/citm_catalog.json"
)


def host_platform() -> str:
    sys_name = platform.system().lower()
    if sys_name == "windows":
        return "windows"
    if sys_name == "darwin":
        return "macos"
    return "linux"


def exe_ext() -> str:
    return ".exe" if host_platform() == "windows" else ""


def _detect_mem_gib() -> float | None:
    if host_platform() != "linux":
        return None
    try:
        for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
            if line.startswith("MemTotal:"):
                kb = int(line.split()[1])
                return kb / (1024.0 * 1024.0)
    except Exception:
        return None
    return None


def default_jobs(*, cpus: int | None = None, mem_gib: float | None = None) -> int:
    """Return a RAM-safe default parallel job count (avoids OOM on WSL/low-RAM hosts)."""
    eff_cpus = cpus if cpus is not None else (os.cpu_count() or 2)
    eff_mem = mem_gib if mem_gib is not None else _detect_mem_gib()
    if eff_mem is not None:
        # Reserve ~8 GiB per concurrent heavy C++20 compiler job when no target hint is given.
        ram_cap = max(1, int(eff_mem // 8))
        return max(1, min(eff_cpus, ram_cap))
    return max(1, min(eff_cpus, 4))


def resolve_target_jobs(
    target: Any,
    requested_jobs: int | None,
    build_type: str = "Release",
    *,
    cpus: int | None = None,
    mem_gib: float | None = None,
) -> int:
    """Resolve effective parallel jobs for a target.

    Explicit `--jobs N` always overrides `recommended_jobs`. When omitted, uses the
    target's `recommended_jobs` (or build-type-specific override) capped to host CPUs
    and a low-RAM safety ceiling, falling back to `default_jobs()`.
    """
    if requested_jobs is not None:
        return max(1, int(requested_jobs))
    rec = (
        target.recommended_jobs_for_build_type(build_type)
        if hasattr(target, "recommended_jobs_for_build_type")
        else getattr(target, "recommended_jobs", None)
    )
    if rec is None:
        return default_jobs(cpus=cpus, mem_gib=mem_gib)
    eff_cpus = cpus if cpus is not None else (os.cpu_count() or 2)
    eff_mem = mem_gib if mem_gib is not None else _detect_mem_gib()
    cap = eff_cpus
    if eff_mem is not None and eff_mem < 12.0:
        cap = min(cap, max(1, int(eff_mem // 2)))
    return max(1, min(int(rec), cap))


@dataclass
class Toolchain:
    platform: str
    git: str | None
    cmake: str | None
    ctest: str | None
    ninja: str | None
    ccache: str | None
    sccache: str | None
    gnu_time: str | None = None
    cxx: str | None = None
    cc: str | None = None
    generator: str = "Ninja"
    env_overrides: dict[str, str] = field(default_factory=dict)

    @property
    def compiler_launcher(self) -> str | None:
        return self.sccache or self.ccache

    @property
    def compiler_slug(self) -> str:
        if not self.cxx:
            return "default"
        name = Path(self.cxx).name.lower()
        if name.endswith(".exe"):
            name = name[:-4]
        if name == "cl":
            return "msvc"
        name = name.replace("++", "pp")
        slug = re.sub(r"[^a-z0-9._-]+", "_", name).strip("_")
        return slug or "default"


def _find_vs_install() -> Path | None:
    if host_platform() != "windows":
        return None
    vswhere = (
        Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"))
        / "Microsoft Visual Studio"
        / "Installer"
        / "vswhere.exe"
    )
    if not vswhere.exists():
        return None
    queries = [
        [
            str(vswhere),
            "-latest",
            "-products",
            "*",
            "-requires",
            "Microsoft.VisualStudio.Component.VC.Tools.x86.x64",
            "-property",
            "installationPath",
        ],
        [str(vswhere), "-latest", "-products", "*", "-property", "installationPath"],
        [str(vswhere), "-all", "-products", "*", "-property", "installationPath"],
    ]
    for q in queries:
        try:
            out = subprocess.check_output(q, text=True, stderr=subprocess.DEVNULL).strip()
            if out:
                first = Path(out.splitlines()[0].strip())
                if (first / "VC" / "Auxiliary" / "Build" / "vcvars64.bat").exists():
                    return first
        except Exception:
            continue
    return None


def _load_msvc_env() -> dict[str, str]:
    """Capture environment variables from vcvars64.bat if cl.exe isn't already on PATH."""
    if host_platform() != "windows" or shutil.which("cl"):
        return {}
    vs_root = _find_vs_install()
    if not vs_root:
        return {}
    vcvars = vs_root / "VC" / "Auxiliary" / "Build" / "vcvars64.bat"
    if not vcvars.exists():
        return {}
    try:
        cmd_str = f'cmd.exe /c "call "{vcvars}" >nul 2>&1 && set"'
        out = subprocess.check_output(
            cmd_str,
            text=True,
            stderr=subprocess.DEVNULL,
        )
    except Exception:
        return {}
    env: dict[str, str] = {}
    for line in out.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            env[k] = v
    return env


def _pair_c_compiler(cxx: str | None) -> str | None:
    if not cxx:
        return None
    name = Path(cxx).name.lower()
    parent = Path(cxx).parent if str(Path(cxx).parent) not in ("", ".") else None

    def sibling(target: str) -> str | None:
        if parent:
            cand = parent / target
            if cand.exists():
                return str(cand)
        return shutil.which(target)

    if "clang-cl" in name:
        return cxx
    if "clang++" in name:
        return sibling(name.replace("clang++", "clang"))
    if "g++" in name:
        return sibling(name.replace("g++", "gcc"))
    if name in ("cl", "cl.exe"):
        return cxx
    return None


def _detect_gnu_time(plat: str) -> str | None:
    if plat == "windows":
        return None
    cand = Path("/usr/bin/time")
    if cand.is_file() and os.access(str(cand), os.X_OK):
        return str(cand)
    return None


def detect_toolchain(
    cxx_override: str | None = None,
    generator_override: str | None = None,
    use_msvc_env: bool = True,
) -> Toolchain:
    plat = host_platform()
    env_overrides: dict[str, str] = {}
    wants_msvc = cxx_override is None or Path(cxx_override).name.lower() in (
        "cl",
        "cl.exe",
        "clang-cl",
        "clang-cl.exe",
    )
    if plat == "windows" and use_msvc_env and wants_msvc:
        msvc_env = _load_msvc_env()
        if msvc_env:
            env_overrides = msvc_env

    search_path = (
        env_overrides.get("PATH") or env_overrides.get("Path") or os.environ.get("PATH", "")
    )

    def which(name: str) -> str | None:
        return shutil.which(name, path=search_path)

    git = which("git")
    cmake = which("cmake")
    ctest = which("ctest")
    ninja = which("ninja")
    sccache = which("sccache")
    ccache = which("ccache")
    gnu_time = _detect_gnu_time(plat)

    cxx: str | None = None
    if cxx_override:
        cxx = which(cxx_override) or (
            cxx_override if Path(cxx_override).exists() else cxx_override
        )
    else:
        candidates = (
            ["cl", "clang-cl", "clang++", "g++"]
            if plat == "windows"
            else ["clang++", "g++", "c++"]
        )
        for cand in candidates:
            found = which(cand)
            if found:
                cxx = found
                break

    cc = _pair_c_compiler(cxx)
    if generator_override:
        generator = generator_override
    elif ninja:
        generator = "Ninja"
    elif plat == "windows":
        generator = "Visual Studio 17 2022"
    else:
        generator = "Unix Makefiles"

    return Toolchain(
        platform=plat,
        git=git,
        cmake=cmake,
        ctest=ctest,
        ninja=ninja,
        ccache=ccache,
        sccache=sccache,
        gnu_time=gnu_time,
        cxx=cxx,
        cc=cc,
        generator=generator,
        env_overrides=env_overrides,
    )


def find_vcpkg_toolchain(env: dict[str, str] | None = None) -> Path | None:
    """Return path to vcpkg.cmake if VCPKG_ROOT or /opt/vcpkg is available."""
    roots: list[Path] = []
    if env and env.get("VCPKG_ROOT"):
        roots.append(Path(env["VCPKG_ROOT"]))
    elif os.environ.get("VCPKG_ROOT"):
        roots.append(Path(os.environ["VCPKG_ROOT"]))
    roots.append(Path("/opt/vcpkg"))
    for root in roots:
        tc_file = root / "scripts" / "buildsystems" / "vcpkg.cmake"
        if tc_file.is_file():
            return tc_file
    return None


def _detect_gh_token(env: dict[str, str]) -> str | None:
    if env.get("GH_TOKEN") or env.get("GITHUB_TOKEN"):
        return None
    gh = shutil.which("gh", path=env.get("PATH"))
    if not gh:
        return None
    try:
        tok = subprocess.check_output(
            [gh, "auth", "token"],
            text=True,
            stderr=subprocess.DEVNULL,
            timeout=5,
        ).strip()
        return tok or None
    except Exception:
        return None


def build_subprocess_env(
    tc: Toolchain,
    work_dir: Path,
    extra: dict[str, str] | None = None,
) -> dict[str, str]:
    env = os.environ.copy()
    env.update(tc.env_overrides)
    cache_dir = work_dir / "caches"
    env.setdefault("CPM_SOURCE_CACHE", str(cache_dir / "cpm"))
    env.setdefault("VCPKG_DEFAULT_BINARY_CACHE", str(cache_dir / "vcpkg-binary"))
    env.setdefault("VCPKG_DOWNLOADS", str(cache_dir / "vcpkg-downloads"))
    env.setdefault("VCPKG_MAX_CONCURRENCY", "2")
    env.setdefault("MOQX_DEPS_CACHE", str(cache_dir / "moqx-deps"))
    if "VCPKG_ROOT" not in env and Path("/opt/vcpkg/vcpkg").is_file():
        env["VCPKG_ROOT"] = "/opt/vcpkg"
    gh_tok = _detect_gh_token(env)
    if gh_tok:
        env["GH_TOKEN"] = gh_tok
    for sub in ("cpm", "fetchcontent", "vcpkg-binary", "vcpkg-downloads", "moqx-deps", "datasets"):
        (cache_dir / sub).mkdir(parents=True, exist_ok=True)
    if extra:
        env.update(extra)
    return env


def ensure_citm_catalog(work_dir: Path) -> Path | None:
    """Download and cache citm_catalog.json under <work_dir>/caches/datasets/."""
    dst = work_dir / "caches" / "datasets" / "citm_catalog.json"
    if dst.is_file() and dst.stat().st_size > 100_000:
        return dst
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_suffix(".json.tmp")
    try:
        print(f"[dataset] downloading citm_catalog.json -> {dst}")
        with urllib.request.urlopen(CITM_CATALOG_URL, timeout=30) as resp:
            data = resp.read()
        tmp.write_bytes(data)
        tmp.replace(dst)
        return dst
    except Exception as ex:
        print(f"[dataset] warning: failed to fetch citm_catalog.json: {ex}")
        if tmp.exists():
            tmp.unlink()
        return None


def compiler_version(cxx: str | None, env: dict[str, str]) -> str:
    if not cxx:
        return "unknown"
    try:
        name = Path(cxx).name.lower()
        cmd = [cxx] if name in ("cl", "cl.exe") else [cxx, "--version"]
        proc = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            env=env,
            timeout=10,
        )
        for line in proc.stdout.splitlines():
            line = line.strip()
            if line:
                return line
    except Exception:
        pass
    return cxx
