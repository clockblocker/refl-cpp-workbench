from __future__ import annotations

import os
import platform
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path


def host_platform() -> str:
    sys_name = platform.system().lower()
    if sys_name == "windows":
        return "windows"
    if sys_name == "darwin":
        return "macos"
    return "linux"


def exe_ext() -> str:
    return ".exe" if host_platform() == "windows" else ""


@dataclass
class Toolchain:
    platform: str
    git: str | None
    cmake: str | None
    ctest: str | None
    ninja: str | None
    ccache: str | None
    sccache: str | None
    cxx: str | None = None
    cc: str | None = None
    generator: str = "Ninja"
    env_overrides: dict[str, str] = field(default_factory=dict)

    @property
    def compiler_launcher(self) -> str | None:
        return self.sccache or self.ccache


def _find_vs_install() -> Path | None:
    if host_platform() != "windows":
        return None
    vswhere = Path(
        os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
    ) / "Microsoft Visual Studio" / "Installer" / "vswhere.exe"
    if not vswhere.exists():
        return None
    queries = [
        [str(vswhere), "-latest", "-products", "*", "-requires", "Microsoft.VisualStudio.Component.VC.Tools.x86.x64", "-property", "installationPath"],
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
        # Pass a single string so Python on Windows does not double-escape quotes for cmd.exe.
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


def detect_toolchain(
    cxx_override: str | None = None,
    generator_override: str | None = None,
    use_msvc_env: bool = True,
) -> Toolchain:
    plat = host_platform()
    env_overrides: dict[str, str] = {}
    wants_msvc = (
        cxx_override is None
        or Path(cxx_override).name.lower() in ("cl", "cl.exe", "clang-cl", "clang-cl.exe")
    )
    if plat == "windows" and use_msvc_env and wants_msvc:
        msvc_env = _load_msvc_env()
        if msvc_env:
            env_overrides = msvc_env

    search_path = env_overrides.get("PATH") or env_overrides.get("Path") or os.environ.get("PATH", "")

    def which(name: str) -> str | None:
        return shutil.which(name, path=search_path)

    git = which("git")
    cmake = which("cmake")
    ctest = which("ctest")
    ninja = which("ninja")
    sccache = which("sccache")
    ccache = which("ccache")

    cxx: str | None = None
    if cxx_override:
        cxx = which(cxx_override) or (cxx_override if Path(cxx_override).exists() else cxx_override)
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
        cxx=cxx,
        cc=cc,
        generator=generator,
        env_overrides=env_overrides,
    )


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
    (cache_dir / "cpm").mkdir(parents=True, exist_ok=True)
    (cache_dir / "vcpkg-binary").mkdir(parents=True, exist_ok=True)
    (cache_dir / "vcpkg-downloads").mkdir(parents=True, exist_ok=True)
    if extra:
        env.update(extra)
    return env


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
