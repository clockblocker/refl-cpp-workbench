from __future__ import annotations

import ctypes
import math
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
RAM_SAFETY_FACTOR = 0.80
DEFAULT_RAM_PER_JOB_GIB = 3.0


@dataclass(frozen=True)
class HostResources:
    cpu_count: int
    total_ram_gib: float
    available_ram_gib: float
    usable_ram_gib: float
    free_disk_gib: float | None = None


def host_platform() -> str:
    sys_name = platform.system().lower()
    if sys_name == "windows":
        return "windows"
    if sys_name == "darwin":
        return "macos"
    return "linux"


def exe_ext() -> str:
    return ".exe" if host_platform() == "windows" else ""


def _read_linux_meminfo() -> tuple[float | None, float | None]:
    total_gib: float | None = None
    avail_gib: float | None = None
    try:
        for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
            if line.startswith("MemTotal:"):
                total_gib = int(line.split()[1]) / (1024.0 * 1024.0)
            elif line.startswith("MemAvailable:"):
                avail_gib = int(line.split()[1]) / (1024.0 * 1024.0)
    except Exception:
        return None, None
    # Respect Linux cgroup v2 memory limits inside containers if tighter than host RAM.
    try:
        max_raw = Path("/sys/fs/cgroup/memory.max").read_text(encoding="utf-8").strip()
        if max_raw.isdigit():
            cg_max_gib = int(max_raw) / (1024.0**3)
            if total_gib is None or cg_max_gib < total_gib:
                total_gib = cg_max_gib
            cur_raw = Path("/sys/fs/cgroup/memory.current").read_text(encoding="utf-8").strip()
            if cur_raw.isdigit():
                cg_avail_gib = max(0.25, cg_max_gib - (int(cur_raw) / (1024.0**3)))
                if avail_gib is None or cg_avail_gib < avail_gib:
                    avail_gib = cg_avail_gib
    except Exception:
        pass
    return total_gib, avail_gib


def _parse_macos_vm_stat(vm: str, total_gib: float) -> float | None:
    """Parse macOS `vm_stat` output into reclaimable/available RAM in GiB."""
    page_m = re.search(r"page size of (\d+) bytes", vm)
    page_size = int(page_m.group(1)) if page_m else 4096
    avail_pages = 0
    for key in ("Pages free", "Pages inactive", "Pages speculative", "Pages purgeable"):
        m = re.search(rf"{re.escape(key)}:\s+(\d+)\.", vm)
        if m:
            avail_pages += int(m.group(1))
    if avail_pages <= 0:
        return None
    return min(total_gib, (avail_pages * page_size) / (1024.0**3))


def _parse_macos_memory_pressure(out: str, total_gib: float) -> float | None:
    """Parse macOS `memory_pressure -Q` free percentage into available RAM in GiB."""
    m = re.search(r"System-wide memory free percentage:\s*(\d+)%", out)
    if not m:
        return None
    pct = max(0, min(100, int(m.group(1))))
    if pct <= 0:
        return None
    return min(total_gib, total_gib * (pct / 100.0))


def _read_macos_mem() -> tuple[float | None, float | None]:
    total_gib: float | None = None
    try:
        out = subprocess.check_output(["sysctl", "-n", "hw.memsize"], text=True, timeout=5).strip()
        total_gib = int(out) / (1024.0**3)
    except Exception:
        return None, None
    # Estimate available headroom from both `vm_stat` (free + inactive + speculative + purgeable)
    # and `memory_pressure -Q` (kernel-reported free percentage accounting for compressed/file cache),
    # taking the higher signal so 16 GiB Apple Silicon Macs aren't over-clamped to -j 1.
    candidates: list[float] = []
    try:
        vm = subprocess.check_output(["vm_stat"], text=True, timeout=5)
        vm_avail = _parse_macos_vm_stat(vm, total_gib)
        if vm_avail is not None:
            candidates.append(vm_avail)
    except Exception:
        pass
    try:
        mp = subprocess.check_output(
            ["memory_pressure", "-Q"],
            text=True,
            stderr=subprocess.DEVNULL,
            timeout=5,
        )
        mp_avail = _parse_macos_memory_pressure(mp, total_gib)
        if mp_avail is not None:
            candidates.append(mp_avail)
    except Exception:
        pass
    if candidates:
        return total_gib, min(total_gib, max(candidates))
    return total_gib, total_gib * 0.75


def _read_windows_mem() -> tuple[float | None, float | None]:
    try:
        class _MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]

        stat = _MEMORYSTATUSEX()
        stat.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):  # type: ignore[attr-defined]
            return (
                stat.ullTotalPhys / (1024.0**3),
                stat.ullAvailPhys / (1024.0**3),
            )
    except Exception:
        pass
    return None, None


def _detect_mem_gib() -> float | None:
    """Return detected host available RAM in GiB (falling back to total RAM)."""
    plat = host_platform()
    if plat == "linux":
        total, avail = _read_linux_meminfo()
    elif plat == "macos":
        total, avail = _read_macos_mem()
    elif plat == "windows":
        total, avail = _read_windows_mem()
    else:
        total, avail = None, None
    return avail if avail is not None else total


def detect_host_resources(
    disk_path: Path | None = None,
    *,
    cpus: int | None = None,
    mem_gib: float | None = None,
    ram_safety_factor: float = RAM_SAFETY_FACTOR,
) -> HostResources:
    """Detect host CPU slots, total/available RAM (GiB), usable RAM budget, and free disk."""
    eff_cpus = max(1, cpus if cpus is not None else (os.cpu_count() or 2))
    if mem_gib is not None:
        total_gib = float(mem_gib)
        avail_gib = float(mem_gib)
    else:
        plat = host_platform()
        if plat == "linux":
            total_opt, avail_opt = _read_linux_meminfo()
        elif plat == "macos":
            total_opt, avail_opt = _read_macos_mem()
        elif plat == "windows":
            total_opt, avail_opt = _read_windows_mem()
        else:
            total_opt, avail_opt = None, None
        total_gib = total_opt if total_opt is not None else 16.0
        avail_gib = avail_opt if avail_opt is not None else total_gib

    usable_gib = max(1.0, avail_gib * ram_safety_factor)
    free_disk: float | None = None
    if disk_path is not None:
        try:
            probe = disk_path if disk_path.exists() else disk_path.parent
            free_disk = shutil.disk_usage(probe).free / (1024.0**3)
        except Exception:
            free_disk = None
    return HostResources(
        cpu_count=eff_cpus,
        total_ram_gib=total_gib,
        available_ram_gib=avail_gib,
        usable_ram_gib=usable_gib,
        free_disk_gib=free_disk,
    )


def default_jobs(*, cpus: int | None = None, mem_gib: float | None = None) -> int:
    """Return a RAM-safe default parallel job count (avoids OOM on WSL/low-RAM hosts)."""
    eff_cpus = cpus if cpus is not None else (os.cpu_count() or 2)
    eff_mem = mem_gib if mem_gib is not None else _detect_mem_gib()
    if eff_mem is not None:
        usable = max(1.0, eff_mem * RAM_SAFETY_FACTOR)
        ram_cap = max(1, int(math.floor(usable / DEFAULT_RAM_PER_JOB_GIB)))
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

    Explicit `--jobs N` always overrides automatic sizing. When omitted:
    1. If the target defines `ram_per_job_gib` (or a build-type override) and host RAM is
       known, dynamically size to `clamp(min(cpus, floor(usable_ram / ram_per_job)), 1, cpus)`
       so runs auto-scale from 16 GiB laptops up to 64–128 GiB workstations.
    2. Otherwise fall back to static `recommended_jobs` (capped by host CPUs & low-RAM guard)
       or `default_jobs()`.
    """
    if requested_jobs is not None:
        return max(1, int(requested_jobs))

    eff_cpus = max(1, cpus if cpus is not None else (os.cpu_count() or 2))
    eff_mem = mem_gib if mem_gib is not None else _detect_mem_gib()

    ram_per_job = (
        target.ram_per_job_for_build_type(build_type)
        if hasattr(target, "ram_per_job_for_build_type")
        else getattr(target, "ram_per_job_gib", None)
    )
    if ram_per_job is not None and ram_per_job > 0 and eff_mem is not None:
        usable_mem = max(1.0, eff_mem * RAM_SAFETY_FACTOR)
        ram_jobs = max(1, int(math.floor(usable_mem / float(ram_per_job))))
        return max(1, min(eff_cpus, ram_jobs))

    rec = (
        target.recommended_jobs_for_build_type(build_type)
        if hasattr(target, "recommended_jobs_for_build_type")
        else getattr(target, "recommended_jobs", None)
    )
    if rec is None:
        return default_jobs(cpus=eff_cpus, mem_gib=eff_mem)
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


_MSVC_ENV_CACHE: dict[str, str] | None = None
_VS_INSTALL_CACHE: tuple[bool, Path | None] = (False, None)


def _find_vs_install() -> Path | None:
    global _VS_INSTALL_CACHE
    if host_platform() != "windows":
        return None
    if _VS_INSTALL_CACHE[0]:
        return _VS_INSTALL_CACHE[1]
    vswhere = (
        Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"))
        / "Microsoft Visual Studio"
        / "Installer"
        / "vswhere.exe"
    )
    if not vswhere.exists():
        _VS_INSTALL_CACHE = (True, None)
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
            out = subprocess.check_output(
                q, text=True, encoding="utf-8", errors="replace", stderr=subprocess.DEVNULL
            ).strip()
            if out:
                first = Path(out.splitlines()[0].strip())
                if (first / "VC" / "Auxiliary" / "Build" / "vcvars64.bat").exists():
                    _VS_INSTALL_CACHE = (True, first)
                    return first
        except Exception:
            continue
    _VS_INSTALL_CACHE = (True, None)
    return None


def _default_windows_vs_generator() -> str:
    vs_root = _find_vs_install()
    if vs_root is not None:
        s = str(vs_root)
        if "2026" in s or "\\18\\" in s:
            return "Visual Studio 18 2026"
        if "2022" in s:
            return "Visual Studio 17 2022"
        if "2019" in s:
            return "Visual Studio 16 2019"
    return "Visual Studio 17 2022"


def _parse_windows_set_output(out: str) -> dict[str, str]:
    """Parse `cmd.exe /c set` output into uppercase keys, skipping pseudo-vars like `=C:`."""
    env: dict[str, str] = {}
    for line in out.splitlines():
        if "=" not in line or line.startswith("="):
            continue
        k, v = line.split("=", 1)
        if k:
            env[k.upper()] = v
    return env


def _load_msvc_env() -> dict[str, str]:
    """Capture environment variables from vcvars64.bat if cl.exe isn't already on PATH."""
    global _MSVC_ENV_CACHE
    if host_platform() != "windows" or shutil.which("cl"):
        return {}
    if _MSVC_ENV_CACHE is not None:
        return dict(_MSVC_ENV_CACHE)
    vs_root = _find_vs_install()
    if not vs_root:
        _MSVC_ENV_CACHE = {}
        return {}
    vcvars = vs_root / "VC" / "Auxiliary" / "Build" / "vcvars64.bat"
    if not vcvars.exists():
        _MSVC_ENV_CACHE = {}
        return {}
    try:
        cmd_str = f'cmd.exe /c "call "{vcvars}" >nul 2>&1 && set"'
        out = subprocess.check_output(
            cmd_str,
            text=True,
            encoding="utf-8",
            errors="replace",
            stderr=subprocess.DEVNULL,
        )
    except Exception:
        _MSVC_ENV_CACHE = {}
        return {}
    _MSVC_ENV_CACHE = _parse_windows_set_output(out)
    return dict(_MSVC_ENV_CACHE)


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
        generator = _default_windows_vs_generator()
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
    """Return path to vcpkg.cmake if VCPKG_ROOT, vcpkg on PATH, or a standard install is found."""
    roots: list[Path] = []
    if env and env.get("VCPKG_ROOT"):
        roots.append(Path(env["VCPKG_ROOT"]))
    elif os.environ.get("VCPKG_ROOT"):
        roots.append(Path(os.environ["VCPKG_ROOT"]))

    search_path = (env.get("PATH") or env.get("Path")) if env else os.environ.get("PATH")
    vcpkg_exe = shutil.which("vcpkg", path=search_path)
    if vcpkg_exe:
        roots.append(Path(vcpkg_exe).resolve().parent)

    if host_platform() == "windows":
        roots.append(Path(r"C:\vcpkg"))
        userprofile = (env.get("USERPROFILE") if env else None) or os.environ.get("USERPROFILE")
        if userprofile:
            roots.append(Path(userprofile) / "vcpkg")
        vs_root = _find_vs_install()
        if vs_root is not None:
            roots.append(vs_root / "VC" / "vcpkg")
    else:
        roots.append(Path("/opt/vcpkg"))

    seen: set[str] = set()
    for root in roots:
        key = str(root).lower()
        if key in seen:
            continue
        seen.add(key)
        tc_file = root / "scripts" / "buildsystems" / "vcpkg.cmake"
        if tc_file.is_file():
            return tc_file
    return None


def _detect_gh_token(env: dict[str, str]) -> str | None:
    if env.get("GH_TOKEN") or env.get("GITHUB_TOKEN"):
        return None
    gh = shutil.which("gh", path=env.get("PATH") or env.get("Path"))
    if not gh:
        return None
    try:
        tok = subprocess.check_output(
            [gh, "auth", "token"],
            text=True,
            encoding="utf-8",
            errors="replace",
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
    if host_platform() == "windows":
        for k, v in tc.env_overrides.items():
            if k:
                env[k.upper()] = v
    else:
        env.update(tc.env_overrides)
    cache_dir = work_dir / "caches"
    env.setdefault("CPM_SOURCE_CACHE", str(cache_dir / "cpm"))
    env.setdefault("VCPKG_DEFAULT_BINARY_CACHE", str(cache_dir / "vcpkg-binary"))
    env.setdefault("VCPKG_DOWNLOADS", str(cache_dir / "vcpkg-downloads"))
    env.setdefault("VCPKG_MAX_CONCURRENCY", "2")
    env.setdefault("MOQX_DEPS_CACHE", str(cache_dir / "moqx-deps"))
    if "VCPKG_ROOT" not in env:
        vcpkg_tc = find_vcpkg_toolchain(env)
        if vcpkg_tc is not None:
            env["VCPKG_ROOT"] = str(vcpkg_tc.parents[2])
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
    return cxx


def discover_macos_prefix_paths(
    work_dir: Path,
    corpus_root: Path | None = None,
    env: dict[str, str] | None = None,
) -> list[Path]:
    """Return ordered, existing CMake prefix paths useful for macOS consumers (SQLite3, GTest, Homebrew)."""
    candidates: list[Path] = []
    raw_env = (env or {}).get("CMAKE_PREFIX_PATH", "")
    if raw_env:
        for tok in re.split(r"[:;]", raw_env):
            tok = tok.strip()
            if tok:
                candidates.append(Path(tok))

    candidates.append(work_dir / "caches" / "macos-cmake")
    candidates.append(Path("/opt/homebrew"))
    candidates.append(Path("/opt/homebrew/opt/sqlite"))
    if (Path("/usr/local") / "lib" / "cmake").is_dir():
        candidates.append(Path("/usr/local"))
    if corpus_root is not None:
        candidates.append(corpus_root.resolve().parent / "deps" / "gtest-install")
    candidates.append(work_dir / "caches" / "gtest-install")

    result: list[Path] = []
    seen: set[str] = set()
    for p in candidates:
        if not p.is_dir():
            continue
        key = str(p.resolve())
        if key in seen:
            continue
        seen.add(key)
        result.append(p.resolve())
    return result


def discover_macos_homebrew_include(env: dict[str, str] | None = None) -> Path | None:
    """Return Homebrew include directory on macOS if installed (e.g. /opt/homebrew/include)."""
    prefix = (env or {}).get("HOMEBREW_PREFIX")
    candidates: list[Path] = []
    if prefix:
        candidates.append(Path(prefix) / "include")
    candidates.append(Path("/opt/homebrew/include"))
    if (Path("/usr/local/Cellar")).is_dir():
        candidates.append(Path("/usr/local/include"))
    for p in candidates:
        if p.is_dir():
            return p
    return None


def check_target_host_compatibility(
    target: Any,
    platform_name: str,
    env: dict[str, str] | None = None,
    *,
    no_vcpkg: bool = False,
) -> str | None:
    """Return a skip reason if target is known-incompatible with this host environment, else None."""
    platforms = getattr(target, "platforms", [])
    if platforms and platform_name not in platforms:
        return (
            f"target '{target.name}' is not configured for platform '{platform_name}' "
            f"(supported: {', '.join(platforms)})"
        )
    if platform_name == "macos":
        cmake_args = list(getattr(target, "cmake_args", []))
        if target.name == "moqx" and "-DMOQX_MOXYGEN_PREBUILT=ON" in cmake_args:
            return (
                "moqx prebuilt moxygen tarball is Linux-only (unavailable on macOS arm64)"
            )
        if target.name == "reflect-cpp-bench-json" and (
            no_vcpkg or find_vcpkg_toolchain(env) is None
        ):
            return (
                "reflect-cpp-bench-json requires newer RapidJSON via vcpkg "
                "(Homebrew rapidjson 1.1.0 is incompatible and vcpkg is not installed)"
            )
    return None
