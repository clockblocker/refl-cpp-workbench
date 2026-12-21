"""Cross-platform qualification runner (`refl-wb qualify`) for reflect-cpp PRs & releases.

Runs a layered, OS-aware verification matrix on Linux, macOS, or Windows:
  1. static-audit    : prod-only test gate, NOMINMAX/placement-new/CUDA/CMake checks,
                       description-vs-diff truth checks, git merge-tree conflict check,
                       and optional PR C++ snippet compile checks.
  2. hostile-headers : multi-compiler x C++20/C++23 syntax & strict-warning torture with
                       synthetic/real `<windows.h>` min/max macros, Qt macros, `-fno-char8_t`,
                       `-D__CUDACC__` (+ real `nvcc` if installed), and touched-header checks.
  3. cmake-abi       : `add_subdirectory` static-PIC hidden DSO `nm`/`dumpbin` symbol-leak
                       check, `reflectcpp::headers` OBJECT-lib check, external `yyjson` +
                       bundled `ctre`/`enchantum` check, `cmake --install` + `find_package`,
                       and `BUILD_SHARED_LIBS=ON`.
  4. queue-tests     : auto-discovers installed format libs (YAML/XML/BSON/Cap'n Proto/CBOR/
                       UBJSON/FlexBuffers/Avro) and builds+runs `queue-tests/` (optional ASan/UBSan).
  5. self-tests      : builds+runs upstream `reflect-cpp` tests with all detected formats ON.
  6. perf-check      : isolated per-PR `.o` size, symbol count, and compile-time delta vs `--vs`
                       across every detected primary compiler (catches single-compiler regressions).
  7. consumers       : platform-appropriate OSS consumers from `corpus.toml` (+ `cuda_quantum_canary`).

Each run emits a portable `qualify.json` + `qualify.md` receipt under `results/`.
Run `refl-wb qualify --merge linux.json macos.json windows.json` to combine cross-machine receipts.
"""

from __future__ import annotations

import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .build import run_target_variant
from .config import load_corpus, select_targets
from .env import (
    build_subprocess_env,
    check_target_host_compatibility,
    compiler_version,
    default_jobs,
    detect_host_resources,
    detect_toolchain,
    discover_macos_prefix_paths,
    find_vcpkg_toolchain,
    host_platform,
    resolve_target_jobs,
)
from .git_ops import (
    ensure_target_checkout,
    resolve_reflect_cpp_variant,
)
from .inject import prepare_injection
from .pr_audit import (
    AuditFinding,
    audit_git_pr,
    compile_check_description_snippets,
    format_audit_findings,
)

QUALIFY_SCHEMA_VERSION = 1

ALL_STAGES: tuple[str, ...] = (
    "static-audit",
    "hostile-headers",
    "cmake-abi",
    "queue-tests",
    "self-tests",
    "perf-check",
    "consumers",
)

PROFILE_STAGES: dict[str, tuple[str, ...]] = {
    "fast": ("static-audit", "hostile-headers", "cmake-abi", "queue-tests", "perf-check"),
    "standard": (
        "static-audit",
        "hostile-headers",
        "cmake-abi",
        "queue-tests",
        "self-tests",
        "perf-check",
        "consumers",
    ),
    "full": (
        "static-audit",
        "hostile-headers",
        "cmake-abi",
        "queue-tests",
        "self-tests",
        "perf-check",
        "consumers",
    ),
}

# Mapping from canonical format key -> (queue-tests CMake var, reflect-cpp CMake var, probe markers)
FORMAT_SPEC: dict[str, tuple[str | None, str, tuple[str, ...]]] = {
    "yaml": (
        "QUEUE_TESTS_YAML",
        "REFLECTCPP_YAML",
        ("share/yaml-cpp", "lib/cmake/yaml-cpp", "include/yaml-cpp/yaml.h"),
    ),
    "xml": (
        "QUEUE_TESTS_XML",
        "REFLECTCPP_XML",
        ("share/pugixml", "lib/cmake/pugixml", "include/pugixml.hpp"),
    ),
    "bson": (
        "QUEUE_TESTS_BSON",
        "REFLECTCPP_BSON",
        ("share/libbson", "share/bson", "lib/cmake/bson", "include/bson/bson.h", "include/libbson-1.0/bson/bson.h"),
    ),
    "capnproto": (
        "QUEUE_TESTS_CAPNPROTO",
        "REFLECTCPP_CAPNPROTO",
        ("share/capnproto", "lib/cmake/CapnProto", "include/capnp/schema.h"),
    ),
    "cbor": (
        "QUEUE_TESTS_CBOR",
        "REFLECTCPP_CBOR",
        ("share/jsoncons", "lib/cmake/jsoncons", "include/jsoncons/json.hpp"),
    ),
    "ubjson": (
        "QUEUE_TESTS_UBJSON",
        "REFLECTCPP_UBJSON",
        ("share/jsoncons", "lib/cmake/jsoncons", "include/jsoncons/json.hpp"),
    ),
    "flexbuffers": (
        "QUEUE_TESTS_FLEXBUFFERS",
        "REFLECTCPP_FLEXBUFFERS",
        ("share/flatbuffers", "lib/cmake/flatbuffers", "include/flatbuffers/flexbuffers.h"),
    ),
    "avro": (
        "QUEUE_TESTS_AVRO",
        "REFLECTCPP_AVRO",
        ("share/avro-c", "lib/cmake/avro-c", "include/avro.h"),
    ),
    "toml": (
        None,
        "REFLECTCPP_TOML",
        ("share/tomlplusplus", "lib/cmake/tomlplusplus", "include/toml++/toml.hpp"),
    ),
}

_EXTERNAL_HEADER_SUBDIRS: dict[str, str] = {
    "avro": "avro",
    "bson": "bson",
    "capnproto": "capnproto",
    "cbor": "cbor",
    "flexbuf": "flexbuffers",
    "toml": "toml",
    "ubjson": "ubjson",
    "xml": "xml",
    "yaml": "yaml",
    "boost_serialization": "boost_serialization",
    "cereal": "cereal",
    "csv": "csv",
    "msgpack": "msgpack",
    "parquet": "parquet",
    "yas": "yas",
}


@dataclass(frozen=True)
class CompilerSpec:
    name: str
    cxx: str
    cc: str | None
    kind: str  # "clang" | "gcc" | "msvc" | "clang-cl" | "nvcc"
    version: str
    is_msvc: bool = False
    is_legacy: bool = False
    env_overrides: dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "cxx": self.cxx,
            "cc": self.cc,
            "kind": self.kind,
            "version": self.version,
            "is_msvc": self.is_msvc,
            "is_legacy": self.is_legacy,
        }


@dataclass(frozen=True)
class FormatDiscovery:
    found: dict[str, str | None]  # format_name -> matched prefix or "system"
    missing: list[str]
    prefix_paths: list[Path]
    gtest_found: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "found": dict(self.found),
            "missing": list(self.missing),
            "prefix_paths": [str(p) for p in self.prefix_paths],
            "gtest_found": self.gtest_found,
        }


@dataclass
class CheckResult:
    stage: str
    name: str
    status: str  # "PASS" | "FAIL" | "WARN" | "SKIP"
    duration_sec: float = 0.0
    detail: str = ""
    metrics: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "stage": self.stage,
            "name": self.name,
            "status": self.status,
            "duration_sec": round(self.duration_sec, 3),
            "detail": self.detail,
            "metrics": self.metrics,
        }


def _wrap_nice(cmd: list[str], nice_level: int | None, plat: str) -> list[str]:
    if nice_level is None or plat == "windows" or nice_level <= 0:
        return cmd
    nice_bin = shutil.which("nice")
    if not nice_bin:
        return cmd
    return [nice_bin, "-n", str(nice_level), *cmd]


def _run_cmd(
    cmd: list[str],
    *,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
    timeout: int = 300,
    nice_level: int | None = None,
    plat: str | None = None,
) -> tuple[int, float, str]:
    eff_plat = plat or host_platform()
    exec_cmd = _wrap_nice(cmd, nice_level, eff_plat)
    t0 = time.perf_counter()
    try:
        proc = subprocess.run(
            exec_cmd,
            cwd=str(cwd) if cwd else None,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
        return proc.returncode, time.perf_counter() - t0, proc.stdout
    except subprocess.TimeoutExpired as ex:
        out = (ex.stdout or "") if isinstance(ex.stdout, str) else ""
        return 124, time.perf_counter() - t0, f"TIMEOUT after {timeout}s\n{out}"
    except OSError as ex:
        return 127, time.perf_counter() - t0, f"OSError launching {cmd[0]}: {ex}"


def _tail_lines(output: str, max_lines: int = 12) -> str:
    lines = [ln for ln in output.splitlines() if ln.strip()]
    if not lines:
        return ""
    errs = [
        ln
        for ln in lines
        if any(tok in ln.lower() for tok in ("error:", "fatal error", "cmake error", "failed", "undefined"))
    ]
    chosen = errs[-max_lines:] if errs else lines[-max_lines:]
    return "\n".join(chosen)


def _pair_c_for_cxx(cxx: str) -> str | None:
    p = Path(cxx)
    name = p.name.lower()
    if name in ("cl", "cl.exe", "clang-cl", "clang-cl.exe"):
        return cxx
    if "clang++" in name:
        c_name = p.name.replace("clang++", "clang")
    elif "g++" in name:
        c_name = p.name.replace("g++", "gcc")
    elif name == "c++":
        c_name = "cc"
    else:
        return None
    sibling = p.with_name(c_name)
    if sibling.exists():
        return str(sibling)
    return shutil.which(c_name)


def _classify_compiler(cxx: str, ver_line: str) -> tuple[str, bool, bool]:
    """Return (kind, is_msvc, is_legacy)."""
    name = Path(cxx).name.lower()
    vl = ver_line.lower()
    if name in ("cl", "cl.exe") or "microsoft" in vl:
        return "msvc", True, False
    if name in ("clang-cl", "clang-cl.exe"):
        return "clang-cl", True, False
    if name in ("nvcc", "nvcc.exe"):
        return "nvcc", False, False
    if "clang" in name or "clang" in vl:
        m = re.search(r"version\s+(\d+)\.", vl)
        major = int(m.group(1)) if m else 99
        is_apple = "apple clang" in vl
        return "clang", False, (not is_apple and major <= 15)
    if "g++" in name or "gcc" in vl or "free software foundation" in vl:
        m = re.search(r"\b(\d+)\.\d+\.\d+\b", vl)
        major = int(m.group(1)) if m else 99
        return "gcc", False, (major <= 11)
    return "cxx", False, False


def _discover_llvm_opt_clangs() -> list[str]:
    opt = Path("/opt")
    if not opt.is_dir():
        return []
    found: list[tuple[tuple[int, ...], str]] = []
    for entry in opt.iterdir():
        if not entry.is_dir() or not entry.name.startswith("llvm"):
            continue
        cand = entry / "bin" / "clang++"
        if cand.is_file() and os.access(cand, os.X_OK):
            nums = tuple(int(x) for x in re.findall(r"\d+", entry.name)) or (0,)
            found.append((nums, str(cand)))
    found.sort(reverse=True)
    return [p for _, p in found]


def discover_qualify_compilers(
    plat: str,
    env: dict[str, str],
    *,
    explicit_compilers: list[str] | None = None,
    include_legacy: bool = True,
) -> tuple[list[CompilerSpec], str | None]:
    """Discover all relevant C++ compilers for this OS, plus optional `nvcc` path."""
    search_path = env.get("PATH") or env.get("Path") or os.environ.get("PATH", "")

    def which(name: str) -> str | None:
        p = Path(name)
        if p.is_file():
            # Preserve symlink path (e.g. `clang++ -> clang-23`) because LLVM/GCC
            # inspect argv[0] to choose C++ driver mode and libstdc++ linkage!
            return str(p.absolute())
        return shutil.which(name, path=search_path)

    nvcc_path = which("nvcc")
    candidates: list[tuple[str, dict[str, str]]] = []

    if explicit_compilers:
        for spec in explicit_compilers:
            s = spec.strip()
            if not s:
                continue
            extra_env: dict[str, str] = {}
            if plat == "windows" and Path(s).name.lower() in ("cl", "cl.exe", "clang-cl", "clang-cl.exe"):
                tc = detect_toolchain(cxx_override=s, use_msvc_env=True)
                extra_env = dict(tc.env_overrides)
                resolved = tc.cxx or s
            else:
                resolved = which(s) or s
            candidates.append((resolved, extra_env))
    elif plat == "windows":
        tc_msvc = detect_toolchain(cxx_override="cl", use_msvc_env=True)
        if tc_msvc.cxx:
            candidates.append((tc_msvc.cxx, dict(tc_msvc.env_overrides)))
        for alt in ("clang-cl", "clang++", "g++"):
            found = which(alt)
            if found:
                extra = dict(tc_msvc.env_overrides) if "clang-cl" in alt else {}
                candidates.append((found, extra))
    elif plat == "macos":
        for cand in ("/usr/bin/clang++", "clang++"):
            found = which(cand)
            if found:
                candidates.append((found, {}))
                break
        # Homebrew GCC catches macOS GCC `-std=c++20` issues (e.g. `<xlocale.h>`).
        for prefix in ("/opt/homebrew/bin", "/usr/local/bin"):
            for ver in ("15", "14", "13", "12"):
                p = Path(prefix) / f"g++-{ver}"
                if p.is_file() and os.access(p, os.X_OK):
                    candidates.append((str(p), {}))
                    break
            else:
                continue
            break
    else:
        # Linux: newest Clang (incl. /opt/llvm-*), newest GCC, plus optional older Clang (14/15).
        opt_clangs = _discover_llvm_opt_clangs()
        for c in (*opt_clangs, "clang++", "clang++-20", "clang++-19", "clang++-18"):
            found = which(c)
            if found:
                candidates.append((found, {}))
                break
        for g in ("g++-14", "g++-13", "g++-12", "g++"):
            found = which(g)
            if found:
                candidates.append((found, {}))
                break
        if include_legacy:
            for old_c in ("clang++-15", "clang++-14"):
                found = which(old_c)
                if found:
                    candidates.append((found, {}))
                    break

    specs: list[CompilerSpec] = []
    seen_keys: set[tuple[str, str]] = set()
    for cxx_path, extra_env in candidates:
        run_env = dict(env)
        run_env.update(extra_env)
        ver = compiler_version(cxx_path, run_env)
        kind, is_msvc, is_legacy = _classify_compiler(cxx_path, ver)
        try:
            real_cxx = str(Path(cxx_path).resolve())
        except OSError:
            real_cxx = cxx_path
        dedup_key = (real_cxx, ver)
        if dedup_key in seen_keys:
            continue
        seen_keys.add(dedup_key)
        # Skip duplicate major-version compiler of the same kind unless explicitly requested.
        if not explicit_compilers:
            short_name = Path(cxx_path).name
        else:
            short_name = Path(cxx_path).name
        if is_legacy and not include_legacy and not explicit_compilers:
            continue
        specs.append(
            CompilerSpec(
                name=short_name,
                cxx=cxx_path,
                cc=_pair_c_for_cxx(cxx_path),
                kind=kind,
                version=ver,
                is_msvc=is_msvc,
                is_legacy=is_legacy,
                env_overrides=extra_env,
            )
        )
    return specs, nvcc_path


def _prefix_has_marker(prefix: Path, marker: str) -> bool:
    """Return True if `prefix / marker` exists (supporting simple globbing & multiarch lib dirs)."""
    if (prefix / marker).exists():
        return True
    # Check glob patterns like `share/bson-*` or Debian multiarch `lib/x86_64-linux-gnu/cmake/...`.
    if marker.startswith("share/"):
        pkg = marker.split("/", 1)[1]
        share_dir = prefix / "share"
        if share_dir.is_dir():
            for child in share_dir.iterdir():
                if child.name == pkg or child.name.startswith(f"{pkg}-") or child.name.lower() == pkg.lower():
                    return True
    elif marker.startswith("lib/cmake/"):
        pkg = marker.split("/", 2)[2]
        for lib_glob in ("lib/cmake", "lib64/cmake", "lib/*/cmake"):
            for base in prefix.glob(lib_glob):
                if not base.is_dir():
                    continue
                for child in base.iterdir():
                    if child.name == pkg or child.name.startswith(f"{pkg}-") or child.name.lower() == pkg.lower():
                        return True
    return False


def discover_installed_formats(
    plat: str,
    work_dir: Path,
    corpus_root: Path,
    env: dict[str, str],
    *,
    extra_prefixes: list[Path] | None = None,
) -> FormatDiscovery:
    """Probe local prefixes (system, Homebrew, vcpkg, .work caches) for optional reflect-cpp format libs."""
    candidates: list[Path] = []
    if extra_prefixes:
        candidates.extend(extra_prefixes)

    raw_cmake_prefix = env.get("CMAKE_PREFIX_PATH", "")
    if raw_cmake_prefix:
        for tok in re.split(r"[:;]" if plat != "windows" else r";", raw_cmake_prefix):
            if tok.strip():
                candidates.append(Path(tok.strip()))

    if plat == "macos":
        candidates.extend(discover_macos_prefix_paths(work_dir, corpus_root=corpus_root, env=env))
    elif plat == "windows":
        vcpkg_tc = find_vcpkg_toolchain(env)
        if vcpkg_tc is not None:
            vroot = vcpkg_tc.parents[2]
            for trip in ("x64-windows", "x64-windows-static", "arm64-windows"):
                candidates.append(vroot / "installed" / trip)
    else:
        candidates.extend([Path("/usr"), Path("/usr/local")])
        vcpkg_tc = find_vcpkg_toolchain(env)
        if vcpkg_tc is not None:
            vroot = vcpkg_tc.parents[2]
            for trip in ("x64-linux", "arm64-linux"):
                candidates.append(vroot / "installed" / trip)

    # Also scan pre-populated vcpkg trees under `.work/builds/*/installed/*` and `vcpkg_installed/*`.
    builds_dir = work_dir / "builds"
    if builds_dir.is_dir():
        for pattern in ("*/installed/*", "*/vcpkg_installed/*"):
            for p in sorted(builds_dir.glob(pattern)):
                if p.is_dir() and p.name != "vcpkg":
                    candidates.append(p)

    # Deduplicate existing prefix directories.
    prefixes: list[Path] = []
    seen: set[str] = set()
    for p in candidates:
        if not p.is_dir():
            continue
        key = str(p.resolve())
        if key not in seen:
            seen.add(key)
            prefixes.append(p.resolve())

    found: dict[str, str | None] = {}
    missing: list[str] = []
    matched_prefixes: list[Path] = []
    matched_prefix_seen: set[str] = set()

    for fmt, (_, _, markers) in FORMAT_SPEC.items():
        matched: str | None = None
        for pref in prefixes:
            if any(_prefix_has_marker(pref, m) for m in markers):
                matched = str(pref)
                pk = str(pref)
                if pk not in matched_prefix_seen and pk not in ("/usr", "/usr/local"):
                    matched_prefix_seen.add(pk)
                    matched_prefixes.append(pref)
                break
        if matched is not None:
            found[fmt] = matched
        else:
            missing.append(fmt)

    gtest_markers = ("share/gtest", "lib/cmake/GTest", "include/gtest/gtest.h")
    gtest_found = False
    for pref in prefixes:
        if any(_prefix_has_marker(pref, m) for m in gtest_markers):
            gtest_found = True
            pk = str(pref)
            if pk not in matched_prefix_seen and pk not in ("/usr", "/usr/local"):
                matched_prefix_seen.add(pk)
                matched_prefixes.append(pref)
            break

    return FormatDiscovery(
        found=found,
        missing=missing,
        prefix_paths=matched_prefixes,
        gtest_found=gtest_found,
    )


def _list_touched_headers(git_dir: Path, base_ref: str, head_ref: str) -> list[str]:
    """Return list of non-thirdparty modified/added header paths under `include/rfl/`."""
    proc = subprocess.run(
        ["git", f"--git-dir={git_dir}", "diff", "--name-status", f"{base_ref}...{head_ref}"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if proc.returncode != 0:
        return []
    out: list[str] = []
    for line in proc.stdout.splitlines():
        parts = line.split("\t")
        if len(parts) < 2:
            continue
        status, path = parts[0], parts[-1]
        if status.startswith("D"):
            continue
        if (
            path.startswith("include/rfl/")
            and "/thirdparty/" not in path
            and path.lower().endswith((".hpp", ".h"))
        ):
            out.append(path)
    return sorted(set(out))


def _header_required_format(rel_header: str) -> str | None:
    """If `include/rfl/<fmt>/...` requires an external format library, return canonical format name."""
    parts = rel_header.split("/")
    if len(parts) >= 3 and parts[0] == "include" and parts[1] == "rfl":
        top = parts[2]
        if top.endswith(".hpp"):
            top = top[:-4]
        return _EXTERNAL_HEADER_SUBDIRS.get(top)
    return None


def _run_hostile_headers_stage(
    repo_dir: Path,
    compilers: list[CompilerSpec],
    nvcc_path: str | None,
    formats: FormatDiscovery,
    touched_headers: list[str],
    *,
    plat: str,
    env: dict[str, str],
    nice_level: int | None,
    base_dir: Path | None = None,
) -> list[CheckResult]:
    """Run multi-compiler C++20/C++23 hostile-macro, -fno-char8_t, CUDA, and touched-header checks."""
    results: list[CheckResult] = []
    inc_rfl = repo_dir / "include"
    inc_tp = repo_dir / "include" / "rfl" / "thirdparty"
    base_inc_rfl = (base_dir / "include") if base_dir is not None else None
    base_inc_tp = (base_dir / "include" / "rfl" / "thirdparty") if base_dir is not None else None

    def _classify_failure(cmd: list[str], run_env: dict[str, str], fail_out: str) -> tuple[str, str]:
        """Downgrade umbrella failures that already fail identically on `base_dir` to WARN."""
        if base_inc_rfl is None or base_inc_tp is None:
            return "FAIL", _tail_lines(fail_out)
        base_cmd = [
            tok.replace(str(inc_tp), str(base_inc_tp)).replace(str(inc_rfl), str(base_inc_rfl))
            for tok in cmd
        ]
        rc_base, _, _ = _run_cmd(base_cmd, env=run_env, timeout=120, nice_level=nice_level, plat=plat)
        if rc_base != 0:
            return "WARN", f"[pre-existing on baseline] {_tail_lines(fail_out, max_lines=6)}"
        return "FAIL", _tail_lines(fail_out)

    # Build a hostile-macro torture TU exercising core + JSON + validators + combinators + Variant.
    win_macro_preamble = (
        "#include <windows.h>\n"
        if plat == "windows"
        else (
            "#define min(a, b) (((a) < (b)) ? (a) : (b))\n"
            "#define max(a, b) (((a) > (b)) ? (a) : (b))\n"
        )
    )
    qt_macro_preamble = "#define signals public\n#define slots\n#define emit\n"

    # Collect touched headers whose external deps are available on this host.
    includable_touched: list[str] = []
    skipped_touched: list[str] = []
    for h in touched_headers:
        req_fmt = _header_required_format(h)
        if req_fmt is not None and req_fmt not in formats.found:
            skipped_touched.append(f"{h} (needs {req_fmt})")
            continue
        if (repo_dir / h).is_file():
            includable_touched.append(h)

    touched_includes = "\n".join(
        f'#include <{h[len("include/"):]}>' for h in includable_touched
    )

    torture_src = f"""\
{win_macro_preamble}
{qt_macro_preamble}
#include <rfl.hpp>
#include <rfl/json.hpp>
#include <rfl/AllOf.hpp>
#include <rfl/AnyOf.hpp>
#include <rfl/OneOf.hpp>
{touched_includes}

struct QualifySmoke {{
  int a = 1;
  std::string b = "ok";
  rfl::Validator<int, rfl::AllOf<rfl::Minimum<0>, rfl::Maximum<100>>> v = 42;
  rfl::Variant<int, std::string> var = 7;
}};

int qualify_smoke_fn() {{
  QualifySmoke s{{}};
  auto j = rfl::json::write(s);
  auto r = rfl::json::read<QualifySmoke>(j);
  return r.has_value() ? r->a : -1;
}}
"""

    prefix_inc_flags: list[str] = []
    for pref in formats.prefix_paths:
        inc_d = pref / "include"
        if inc_d.is_dir():
            prefix_inc_flags.append(str(inc_d))

    with tempfile.TemporaryDirectory(prefix="rfl-qualify-hdr-") as tmp:
        tmp_dir = Path(tmp)
        torture_cpp = tmp_dir / "hostile_torture.cpp"
        torture_cpp.write_text(torture_src, encoding="utf-8")

        for comp in compilers:
            run_env = dict(env)
            run_env.update(comp.env_overrides)
            stds = ["c++20"] if comp.is_legacy else ["c++20", "c++23"]

            for std in stds:
                if comp.is_msvc:
                    std_flag = "/std:c++latest" if std == "c++23" else "/std:c++20"
                    inc_args = [
                        f"/I{inc_rfl}",
                        "/external:W0",
                        f"/external:I{inc_tp}",
                        *(f"/external:I{d}" for d in prefix_inc_flags),
                    ]
                    cmd = [comp.cxx, "/nologo", "/Zs", "/W4", "/WX", "/permissive-", "/EHsc", std_flag, *inc_args, str(torture_cpp)]
                else:
                    inc_args = [
                        f"-I{inc_rfl}",
                        "-isystem",
                        str(inc_tp),
                        *(arg for d in prefix_inc_flags for arg in ("-isystem", d)),
                    ]
                    cmd = [
                        comp.cxx,
                        f"-std={std}",
                        "-fsyntax-only",
                        "-Wall",
                        "-Wextra",
                        "-Werror",
                        *inc_args,
                        str(torture_cpp),
                    ]
                rc, sec, out = _run_cmd(cmd, env=run_env, timeout=120, nice_level=nice_level, plat=plat)
                st, det = ("PASS", "") if rc == 0 else _classify_failure(cmd, run_env, out)
                results.append(
                    CheckResult(
                        stage="hostile-headers",
                        name=f"{comp.name} {std} (NOMINMAX+Qt+strict)",
                        status=st,
                        duration_sec=sec,
                        detail=det,
                    )
                )

            # Non-MSVC extra flag traps: `-fno-char8_t` and `-D__CUDACC__`
            if not comp.is_msvc and not comp.is_legacy:
                inc_args = [
                    f"-I{inc_rfl}",
                    "-isystem",
                    str(inc_tp),
                    *(arg for d in prefix_inc_flags for arg in ("-isystem", d)),
                ]
                # 1. -fno-char8_t
                cmd_u8 = [
                    comp.cxx,
                    "-std=c++20",
                    "-fno-char8_t",
                    "-fsyntax-only",
                    "-Wall",
                    "-Wextra",
                    "-Werror",
                    *inc_args,
                    str(torture_cpp),
                ]
                rc_u8, sec_u8, out_u8 = _run_cmd(
                    cmd_u8,
                    env=run_env,
                    timeout=120,
                    nice_level=nice_level,
                    plat=plat,
                )
                st_u8, det_u8 = ("PASS", "") if rc_u8 == 0 else _classify_failure(cmd_u8, run_env, out_u8)
                results.append(
                    CheckResult(
                        stage="hostile-headers",
                        name=f"{comp.name} c++20 -fno-char8_t",
                        status=st_u8,
                        duration_sec=sec_u8,
                        detail=det_u8,
                    )
                )

                # 2. -D__CUDACC__ preprocessor check (guards against `#258`-style CUDA breakage)
                cuda_probe = tmp_dir / "cuda_macro_probe.cpp"
                cuda_probe.write_text("#include <rfl/json.hpp>\nint cuda_probe_ok() { return 0; }\n", encoding="utf-8")
                cmd_cu = [comp.cxx, "-std=c++20", "-D__CUDACC__", "-fsyntax-only", *inc_args, str(cuda_probe)]
                rc_cu, sec_cu, out_cu = _run_cmd(
                    cmd_cu,
                    env=run_env,
                    timeout=90,
                    nice_level=nice_level,
                    plat=plat,
                )
                st_cu, det_cu = ("PASS", "") if rc_cu == 0 else _classify_failure(cmd_cu, run_env, out_cu)
                results.append(
                    CheckResult(
                        stage="hostile-headers",
                        name=f"{comp.name} -D__CUDACC__ probe",
                        status=st_cu,
                        duration_sec=sec_cu,
                        detail=det_cu,
                    )
                )

        # Real `nvcc` syntax smoke if CUDA toolkit is installed on this host.
        if nvcc_path:
            cu_file = tmp_dir / "nvcc_smoke.cu"
            cu_file.write_text("#include <rfl/json.hpp>\nint nvcc_ok() { return 0; }\n", encoding="utf-8")
            rc_nv, sec_nv, out_nv = _run_cmd(
                [nvcc_path, "-std=c++20", "-c", f"-I{inc_rfl}", f"-I{inc_tp}", str(cu_file), "-o", str(tmp_dir / "nvcc_smoke.o")],
                env=env,
                timeout=120,
                nice_level=nice_level,
                plat=plat,
            )
            results.append(
                CheckResult(
                    stage="hostile-headers",
                    name="nvcc CUDA compile smoke",
                    status="PASS" if rc_nv == 0 else "FAIL",
                    duration_sec=sec_nv,
                    detail="" if rc_nv == 0 else _tail_lines(out_nv),
                )
            )

        # Standalone self-containment check for every touched header across all discovered compilers
        # (including legacy support-floor compilers like clang++-15 and -fno-char8_t on primary).
        if includable_touched and compilers:
            for idx, rel_h in enumerate(includable_touched):
                hdr_path = repo_dir / rel_h
                hdr_txt = hdr_path.read_text(encoding="utf-8", errors="replace")
                has_rfl_api = "RFL_API" in hdr_txt
                tu = tmp_dir / f"standalone_{idx}.cpp"
                tu.write_text(f"{win_macro_preamble}{qt_macro_preamble}#include <{rel_h[len('include/'):]}>\n", encoding="utf-8")
                for c_idx, comp in enumerate(compilers):
                    run_env = dict(env)
                    run_env.update(comp.env_overrides)
                    if comp.is_msvc:
                        inc_args = [
                            f"/I{inc_rfl}",
                            "/external:W0",
                            f"/external:I{inc_tp}",
                            *(f"/external:I{d}" for d in prefix_inc_flags),
                        ]
                        extra = ["/DRFL_BUILD_SHARED"] if has_rfl_api else []
                        cmd = [comp.cxx, "/nologo", "/Zs", "/W4", "/WX", "/permissive-", "/EHsc", "/std:c++20", *extra, *inc_args, str(tu)]
                    else:
                        inc_args = [
                            f"-I{inc_rfl}",
                            "-isystem",
                            str(inc_tp),
                            *(arg for d in prefix_inc_flags for arg in ("-isystem", d)),
                        ]
                        extra = ["-fvisibility=hidden", "-DRFL_BUILD_SHARED"] if has_rfl_api else []
                        if c_idx == 0:
                            extra.append("-fno-char8_t")
                        cmd = [comp.cxx, "-std=c++20", "-fsyntax-only", "-Wall", "-Wextra", "-Werror", *extra, *inc_args, str(tu)]
                    rc_s, sec_s, out_s = _run_cmd(cmd, env=run_env, timeout=90, nice_level=nice_level, plat=plat)
                    st_s, det_s = ("PASS", "") if rc_s == 0 else _classify_failure(cmd, run_env, out_s)
                    results.append(
                        CheckResult(
                            stage="hostile-headers",
                            name=f"standalone {rel_h[len('include/'):]} ({comp.name})",
                            status=st_s,
                            duration_sec=sec_s,
                            detail=det_s,
                        )
                    )

        if skipped_touched:
            results.append(
                CheckResult(
                    stage="hostile-headers",
                    name="touched external-format headers",
                    status="SKIP",
                    detail="Skipped (format lib not installed): " + ", ".join(skipped_touched),
                )
            )

    return results


def _inspect_leaked_yyjson_symbols(dso_path: Path, plat: str, env: dict[str, str]) -> tuple[list[str], str]:
    """Inspect exported dynamic symbols of a DSO for leaked `yyjson_*` C symbols."""
    if plat == "windows":
        dumpbin = shutil.which("dumpbin", path=env.get("PATH") or env.get("Path"))
        if not dumpbin:
            return [], "dumpbin not found"
        rc, _, out = _run_cmd([dumpbin, "/EXPORTS", str(dso_path)], env=env, timeout=30, plat=plat)
        if rc != 0:
            return [], f"dumpbin failed (exit {rc})"
        leaked = sorted(set(re.findall(r"\byyjson_[A-Za-z0-9_]+\b", out)))
        return leaked, ""
    nm = shutil.which("nm")
    if not nm:
        return [], "nm not found"
    cmd = [nm, "-gU", str(dso_path)] if plat == "macos" else [nm, "-D", "--defined-only", str(dso_path)]
    rc, _, out = _run_cmd(cmd, env=env, timeout=30, plat=plat)
    if rc != 0:
        return [], f"nm failed (exit {rc})"
    leaked_set: set[str] = set()
    for line in out.splitlines():
        parts = line.split()
        if not parts:
            continue
        sym = parts[-1].lstrip("_")
        if sym.startswith("yyjson_"):
            leaked_set.add(sym)
    return sorted(leaked_set), ""


def _cmake_generator_args(plat: str, env: dict[str, str]) -> list[str]:
    if shutil.which("ninja", path=env.get("PATH") or env.get("Path")):
        return ["-G", "Ninja"]
    return []


def _cmake_compiler_args(comp: CompilerSpec) -> list[str]:
    args = [f"-DCMAKE_CXX_COMPILER={comp.cxx}"]
    if comp.cc:
        args.append(f"-DCMAKE_C_COMPILER={comp.cc}")
    return args


def _find_polluted_install_cmake_files(install_prefix: Path) -> list[str]:
    """Return exported CMake filenames whose INTERFACE_*_INCLUDE_DIRECTORIES leaks `thirdparty`."""
    polluted: list[str] = []
    pat = re.compile(r"INTERFACE_(?:SYSTEM_)?INCLUDE_DIRECTORIES\s+\"[^\"]*thirdparty[^\"]*\"")
    for cm_file in sorted(install_prefix.rglob("*.cmake")):
        txt = cm_file.read_text(encoding="utf-8", errors="replace")
        if pat.search(txt):
            polluted.append(cm_file.name)
    return polluted


def _run_cmake_abi_stage(
    repo_dir: Path,
    primary: CompilerSpec,
    *,
    plat: str,
    env: dict[str, str],
    jobs: int,
    nice_level: int | None,
) -> list[CheckResult]:
    """Verify add_subdirectory DSO symbol hygiene, reflectcpp::headers, external yyjson, install, and shared lib."""
    results: list[CheckResult] = []
    cmake = shutil.which("cmake", path=env.get("PATH") or env.get("Path"))
    if not cmake:
        return [CheckResult(stage="cmake-abi", name="cmake", status="FAIL", detail="cmake not found on PATH")]

    run_env = dict(env)
    run_env.update(primary.env_overrides)
    gen_args = _cmake_generator_args(plat, run_env)
    comp_args = _cmake_compiler_args(primary)
    cmakelists_txt = (repo_dir / "CMakeLists.txt").read_text(encoding="utf-8", errors="replace")
    supports_hide_yyjson = (
        "REFLECTCPP_USE_BUNDLED_YYJSON" in cmakelists_txt
        or "yyjson_api" in cmakelists_txt
        or "REFLECTCPP_HIDDEN_VISIBILITY" in cmakelists_txt
    )
    supports_headers_target = "reflectcpp::headers" in cmakelists_txt
    supports_ext_yyjson = "REFLECTCPP_USE_BUNDLED_YYJSON" in cmakelists_txt

    with tempfile.TemporaryDirectory(prefix="rfl-qualify-cmake-") as tmp:
        tmp_dir = Path(tmp)

        # 1. Subdirectory static-PIC -> consumer SHARED DSO + optional reflectcpp::headers OBJECT lib
        sub_src = tmp_dir / "sub_consumer"
        sub_src.mkdir()
        (sub_src / "plugin.cpp").write_text(
            """\
#include <rfl/json.hpp>
#include <string>
struct PluginMsg { int id = 7; std::string tag = "ok"; };
#if defined(_WIN32)
__declspec(dllexport)
#else
__attribute__((visibility("default")))
#endif
int plugin_roundtrip() {
  auto s = rfl::json::write(PluginMsg{});
  auto r = rfl::json::read<PluginMsg>(s);
  return r.has_value() ? r->id : -1;
}
""",
            encoding="utf-8",
        )
        obj_cmake = ""
        if supports_headers_target:
            (sub_src / "obj_hdr.cpp").write_text(
                "#include <rfl.hpp>\nstruct ObjOnly { int x = 1; };\nint obj_only_fn() { return static_cast<int>(rfl::fields<ObjOnly>().size()); }\n",
                encoding="utf-8",
            )
            obj_cmake = (
                "add_library(hdr_obj OBJECT obj_hdr.cpp)\n"
                "target_link_libraries(hdr_obj PUBLIC reflectcpp::headers)\n"
            )

        (sub_src / "CMakeLists.txt").write_text(
            f"""\
cmake_minimum_required(VERSION 3.20)
project(qualify_sub LANGUAGES C CXX)
set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_POSITION_INDEPENDENT_CODE ON)
set(REFLECTCPP_USE_VCPKG OFF CACHE BOOL "" FORCE)
set(REFLECTCPP_USE_BUNDLED_DEPENDENCIES ON CACHE BOOL "" FORCE)
set(REFLECTCPP_BUILD_TESTS OFF CACHE BOOL "" FORCE)
set(REFLECTCPP_BUILD_BENCHMARKS OFF CACHE BOOL "" FORCE)
set(REFLECTCPP_JSON ON CACHE BOOL "" FORCE)
add_subdirectory("{repo_dir.as_posix()}" reflectcpp_sub)
add_library(consumer_plugin SHARED plugin.cpp)
target_link_libraries(consumer_plugin PRIVATE reflectcpp)
{obj_cmake}
""",
            encoding="utf-8",
        )
        sub_bld = tmp_dir / "sub_bld"
        rc_c, sec_c, out_c = _run_cmd(
            [cmake, "-S", str(sub_src), "-B", str(sub_bld), *gen_args, *comp_args, "-DCMAKE_BUILD_TYPE=Release"],
            env=run_env,
            timeout=120,
            nice_level=nice_level,
            plat=plat,
        )
        rc_b, sec_b, out_b = (1, 0.0, out_c)
        if rc_c == 0:
            rc_b, sec_b, out_b = _run_cmd(
                [cmake, "--build", str(sub_bld), "--parallel", str(jobs)],
                env=run_env,
                timeout=180,
                nice_level=nice_level,
                plat=plat,
            )
        results.append(
            CheckResult(
                stage="cmake-abi",
                name="add_subdirectory DSO + PIC" + (" + reflectcpp::headers" if supports_headers_target else ""),
                status="PASS" if (rc_c == 0 and rc_b == 0) else "FAIL",
                duration_sec=sec_c + sec_b,
                detail="" if (rc_c == 0 and rc_b == 0) else _tail_lines(out_b),
            )
        )

        # Symbol leak check on consumer_plugin DSO
        if rc_c == 0 and rc_b == 0:
            dso_globs = ("*consumer_plugin*.dll",) if plat == "windows" else ("*consumer_plugin*.dylib",) if plat == "macos" else ("*consumer_plugin*.so*",)
            dso_files: list[Path] = []
            for g in dso_globs:
                dso_files.extend(p for p in sub_bld.rglob(g) if p.is_file() and not p.is_symlink())
            if dso_files:
                leaked, err_msg = _inspect_leaked_yyjson_symbols(dso_files[0], plat, run_env)
                if err_msg:
                    results.append(
                        CheckResult(stage="cmake-abi", name="DSO yyjson symbol leak check", status="SKIP", detail=err_msg)
                    )
                elif not leaked:
                    results.append(
                        CheckResult(
                            stage="cmake-abi",
                            name="DSO yyjson symbol leak check",
                            status="PASS",
                            detail="0 leaked yyjson_* symbols",
                            metrics={"leaked_yyjson_symbols": 0},
                        )
                    )
                else:
                    # Hard-fail when branch implements yyjson symbol hiding; warn on legacy pre-#258 bases.
                    st = "FAIL" if supports_hide_yyjson else "WARN"
                    results.append(
                        CheckResult(
                            stage="cmake-abi",
                            name="DSO yyjson symbol leak check",
                            status=st,
                            detail=f"{len(leaked)} leaked yyjson_* symbol(s) in {dso_files[0].name}: {', '.join(leaked[:5])}",
                            metrics={"leaked_yyjson_symbols": len(leaked)},
                        )
                    )

        # 2. External yyjson + bundled ctre/enchantum check (only when branch supports REFLECTCPP_USE_BUNDLED_YYJSON)
        if supports_ext_yyjson and (repo_dir / "src" / "yyjson.c").is_file():
            ext_src = tmp_dir / "ext_yyjson"
            ext_src.mkdir()
            ext_inc = ext_src / "ext_inc"
            ext_inc.mkdir()
            shutil.copy2(repo_dir / "include" / "rfl" / "thirdparty" / "yyjson.h", ext_inc / "yyjson.h")
            shutil.copy2(repo_dir / "src" / "yyjson.c", ext_src / "yyjson.c")
            (ext_src / "main.cpp").write_text(
                '#include <rfl/json.hpp>\n#include <rfl/Pattern.hpp>\nstruct M { rfl::Pattern<"^[a-z]+$", "lower"> k = "abc"; };\nint main() { return rfl::json::write(M{}).empty() ? 1 : 0; }\n',
                encoding="utf-8",
            )
            (ext_src / "CMakeLists.txt").write_text(
                f"""\
cmake_minimum_required(VERSION 3.20)
project(qualify_ext_yyjson LANGUAGES C CXX)
set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
add_library(my_yyjson STATIC yyjson.c)
target_include_directories(my_yyjson PUBLIC "${{CMAKE_CURRENT_SOURCE_DIR}}/ext_inc")
add_library(my::yyjson ALIAS my_yyjson)
set(REFLECTCPP_USE_VCPKG OFF CACHE BOOL "" FORCE)
set(REFLECTCPP_USE_BUNDLED_DEPENDENCIES ON CACHE BOOL "" FORCE)
set(REFLECTCPP_USE_BUNDLED_YYJSON OFF CACHE BOOL "" FORCE)
set(REFLECTCPP_YYJSON_TARGET my::yyjson CACHE STRING "" FORCE)
set(REFLECTCPP_BUILD_TESTS OFF CACHE BOOL "" FORCE)
set(REFLECTCPP_BUILD_BENCHMARKS OFF CACHE BOOL "" FORCE)
set(REFLECTCPP_JSON ON CACHE BOOL "" FORCE)
add_subdirectory("{repo_dir.as_posix()}" reflectcpp_ext)
add_executable(ext_smoke main.cpp)
target_link_libraries(ext_smoke PRIVATE reflectcpp)
""",
                encoding="utf-8",
            )
            ext_bld = tmp_dir / "ext_bld"
            rc1, s1, o1 = _run_cmd(
                [cmake, "-S", str(ext_src), "-B", str(ext_bld), *gen_args, *comp_args, "-DCMAKE_BUILD_TYPE=Release"],
                env=run_env,
                timeout=120,
                nice_level=nice_level,
                plat=plat,
            )
            rc2, s2, o2 = (1, 0.0, o1)
            if rc1 == 0:
                rc2, s2, o2 = _run_cmd(
                    [cmake, "--build", str(ext_bld), "--parallel", str(jobs)],
                    env=run_env,
                    timeout=180,
                    nice_level=nice_level,
                    plat=plat,
                )
            results.append(
                CheckResult(
                    stage="cmake-abi",
                    name="external yyjson + bundled ctre/enchantum",
                    status="PASS" if (rc1 == 0 and rc2 == 0) else "FAIL",
                    duration_sec=s1 + s2,
                    detail="" if (rc1 == 0 and rc2 == 0) else _tail_lines(o2),
                )
            )

        # 3. Install + find_package(reflectcpp CONFIG REQUIRED) + clean INSTALL_INTERFACE
        inst_bld = tmp_dir / "inst_bld"
        inst_pfx = tmp_dir / "inst_pfx"
        rc_ic, s_ic, o_ic = _run_cmd(
            [
                cmake,
                "-S",
                str(repo_dir),
                "-B",
                str(inst_bld),
                *gen_args,
                *comp_args,
                "-DCMAKE_BUILD_TYPE=Release",
                f"-DCMAKE_INSTALL_PREFIX={inst_pfx}",
                "-DREFLECTCPP_USE_VCPKG=OFF",
                "-DREFLECTCPP_USE_BUNDLED_DEPENDENCIES=ON",
                "-DREFLECTCPP_BUILD_TESTS=OFF",
                "-DREFLECTCPP_BUILD_BENCHMARKS=OFF",
                "-DREFLECTCPP_INSTALL=ON",
                "-DREFLECTCPP_JSON=ON",
            ],
            env=run_env,
            timeout=120,
            nice_level=nice_level,
            plat=plat,
        )
        rc_ib, s_ib, o_ib = (1, 0.0, o_ic)
        rc_ii, s_ii, o_ii = (1, 0.0, o_ic)
        if rc_ic == 0:
            rc_ib, s_ib, o_ib = _run_cmd(
                [cmake, "--build", str(inst_bld), "--parallel", str(jobs)],
                env=run_env,
                timeout=180,
                nice_level=nice_level,
                plat=plat,
            )
        if rc_ic == 0 and rc_ib == 0:
            rc_ii, s_ii, o_ii = _run_cmd(
                [cmake, "--install", str(inst_bld)],
                env=run_env,
                timeout=60,
                nice_level=nice_level,
                plat=plat,
            )

        if rc_ic == 0 and rc_ib == 0 and rc_ii == 0:
            # Verify exported targets cmake has no thirdparty include-directory pollution.
            polluted = _find_polluted_install_cmake_files(inst_pfx)

            fp_src = tmp_dir / "fp_consumer"
            fp_src.mkdir()
            (fp_src / "main.cpp").write_text(
                '#include <rfl/json.hpp>\nstruct S { int x = 42; };\nint main() { return rfl::json::read<S>(rfl::json::write(S{})).value().x == 42 ? 0 : 1; }\n',
                encoding="utf-8",
            )
            (fp_src / "CMakeLists.txt").write_text(
                """\
cmake_minimum_required(VERSION 3.20)
project(qualify_fp LANGUAGES CXX)
set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
find_package(reflectcpp CONFIG REQUIRED)
add_executable(fp_smoke main.cpp)
target_link_libraries(fp_smoke PRIVATE reflectcpp::reflectcpp)
""",
                encoding="utf-8",
            )
            fp_bld = tmp_dir / "fp_bld"
            rc_fc, s_fc, o_fc = _run_cmd(
                [cmake, "-S", str(fp_src), "-B", str(fp_bld), *gen_args, *comp_args, "-DCMAKE_BUILD_TYPE=Release", f"-DCMAKE_PREFIX_PATH={inst_pfx}"],
                env=run_env,
                timeout=90,
                nice_level=nice_level,
                plat=plat,
            )
            rc_fb, s_fb, o_fb = (1, 0.0, o_fc)
            if rc_fc == 0:
                rc_fb, s_fb, o_fb = _run_cmd(
                    [cmake, "--build", str(fp_bld), "--parallel", str(jobs)],
                    env=run_env,
                    timeout=120,
                    nice_level=nice_level,
                    plat=plat,
                )
            build_ok = rc_fc == 0 and rc_fb == 0
            if not build_ok:
                st_fp, detail = "FAIL", _tail_lines(o_fb)
            elif polluted:
                st_fp = "FAIL" if supports_ext_yyjson else "WARN"
                detail = f"INSTALL_INTERFACE pollutes thirdparty in: {', '.join(polluted)}"
            else:
                st_fp, detail = "PASS", ""
            results.append(
                CheckResult(
                    stage="cmake-abi",
                    name="cmake --install + find_package(reflectcpp)",
                    status=st_fp,
                    duration_sec=s_ic + s_ib + s_ii + s_fc + s_fb,
                    detail=detail,
                )
            )
        else:
            results.append(
                CheckResult(
                    stage="cmake-abi",
                    name="cmake --install + find_package(reflectcpp)",
                    status="FAIL",
                    duration_sec=s_ic + s_ib + s_ii,
                    detail=_tail_lines(o_ii if rc_ib == 0 else o_ib),
                )
            )

        # 4. BUILD_SHARED_LIBS=ON smoke (RFL_API / DLL exports / hidden visibility)
        sh_bld = tmp_dir / "shared_bld"
        rc_sc, s_sc, o_sc = _run_cmd(
            [
                cmake,
                "-S",
                str(repo_dir),
                "-B",
                str(sh_bld),
                *gen_args,
                *comp_args,
                "-DCMAKE_BUILD_TYPE=Release",
                "-DBUILD_SHARED_LIBS=ON",
                "-DREFLECTCPP_USE_VCPKG=OFF",
                "-DREFLECTCPP_USE_BUNDLED_DEPENDENCIES=ON",
                "-DREFLECTCPP_BUILD_TESTS=OFF",
                "-DREFLECTCPP_BUILD_BENCHMARKS=OFF",
                "-DREFLECTCPP_JSON=ON",
            ],
            env=run_env,
            timeout=120,
            nice_level=nice_level,
            plat=plat,
        )
        rc_sb, s_sb, o_sb = (1, 0.0, o_sc)
        if rc_sc == 0:
            rc_sb, s_sb, o_sb = _run_cmd(
                [cmake, "--build", str(sh_bld), "--parallel", str(jobs)],
                env=run_env,
                timeout=180,
                nice_level=nice_level,
                plat=plat,
            )
        results.append(
            CheckResult(
                stage="cmake-abi",
                name="BUILD_SHARED_LIBS=ON",
                status="PASS" if (rc_sc == 0 and rc_sb == 0) else "FAIL",
                duration_sec=s_sc + s_sb,
                detail="" if (rc_sc == 0 and rc_sb == 0) else _tail_lines(o_sb),
            )
        )

    return results


def _run_queue_tests_stage(
    repo_dir: Path,
    queue_tests_dir: Path,
    primary: CompilerSpec,
    formats: FormatDiscovery,
    *,
    plat: str,
    env: dict[str, str],
    jobs: int,
    nice_level: int | None,
    sanitizers: bool,
    selected_formats: list[str] | None,
) -> list[CheckResult]:
    """Configure, build, and run `queue-tests/` with all auto-detected (or requested) format libs."""
    if not (queue_tests_dir / "CMakeLists.txt").is_file():
        return [CheckResult(stage="queue-tests", name="queue-tests", status="SKIP", detail="queue-tests/ not found")]
    if not formats.gtest_found:
        return [
            CheckResult(
                stage="queue-tests",
                name="queue-tests",
                status="SKIP",
                detail="GTest not detected in system/Homebrew/vcpkg prefixes (pass --prefix-path if installed elsewhere)",
            )
        ]

    cmake = shutil.which("cmake", path=env.get("PATH") or env.get("Path"))
    ctest = shutil.which("ctest", path=env.get("PATH") or env.get("Path"))
    if not cmake or not ctest:
        return [CheckResult(stage="queue-tests", name="queue-tests", status="FAIL", detail="cmake/ctest not found")]

    run_env = dict(env)
    run_env.update(primary.env_overrides)
    gen_args = _cmake_generator_args(plat, run_env)
    comp_args = _cmake_compiler_args(primary)

    enabled_fmts: list[str] = []
    fmt_cmake_args: list[str] = []
    for fmt, (qt_var, _, _) in FORMAT_SPEC.items():
        if not qt_var:
            continue
        if selected_formats is not None:
            on = fmt in selected_formats and fmt in formats.found
        else:
            on = fmt in formats.found
        fmt_cmake_args.append(f"-D{qt_var}={'ON' if on else 'OFF'}")
        if on:
            enabled_fmts.append(fmt)

    prefix_arg: list[str] = []
    if formats.prefix_paths:
        prefix_arg = [f"-DCMAKE_PREFIX_PATH={';'.join(str(p) for p in formats.prefix_paths)}"]

    san_args: list[str] = []
    if sanitizers and not primary.is_msvc:
        san_flags = "-fsanitize=address,undefined -fno-omit-frame-pointer"
        san_args = [
            f"-DCMAKE_CXX_FLAGS={san_flags}",
            f"-DCMAKE_EXE_LINKER_FLAGS={san_flags}",
        ]

    with tempfile.TemporaryDirectory(prefix="rfl-qualify-qtests-") as tmp:
        bld = Path(tmp) / "bld"
        rc_c, s_c, o_c = _run_cmd(
            [
                cmake,
                "-S",
                str(queue_tests_dir),
                "-B",
                str(bld),
                *gen_args,
                *comp_args,
                "-DCMAKE_BUILD_TYPE=RelWithDebInfo" if sanitizers else "-DCMAKE_BUILD_TYPE=Release",
                f"-DREFLECTCPP_SOURCE_DIR={repo_dir}",
                *prefix_arg,
                *fmt_cmake_args,
                *san_args,
            ],
            env=run_env,
            timeout=180,
            nice_level=nice_level,
            plat=plat,
        )
        if rc_c != 0:
            return [
                CheckResult(
                    stage="queue-tests",
                    name=f"queue-tests ({primary.name}, fmts={','.join(enabled_fmts) or 'json'})",
                    status="FAIL",
                    duration_sec=s_c,
                    detail=_tail_lines(o_c),
                )
            ]

        rc_b, s_b, o_b = _run_cmd(
            [cmake, "--build", str(bld), "--parallel", str(jobs)],
            env=run_env,
            timeout=600,
            nice_level=nice_level,
            plat=plat,
        )
        if rc_b != 0:
            return [
                CheckResult(
                    stage="queue-tests",
                    name=f"queue-tests ({primary.name}, fmts={','.join(enabled_fmts) or 'json'})",
                    status="FAIL",
                    duration_sec=s_c + s_b,
                    detail=_tail_lines(o_b),
                )
            ]

        rc_t, s_t, o_t = _run_cmd(
            [ctest, "--test-dir", str(bld), "--output-on-failure", "-j", str(jobs)],
            env=run_env,
            timeout=300,
            nice_level=nice_level,
            plat=plat,
        )
        summary_m = re.search(r"(\d+% tests passed.*)", o_t)
        detail = summary_m.group(1) if (rc_t == 0 and summary_m) else ("" if rc_t == 0 else _tail_lines(o_t))
        san_tag = "+ASan/UBSan" if (sanitizers and not primary.is_msvc) else ""
        return [
            CheckResult(
                stage="queue-tests",
                name=f"queue-tests ({primary.name}{san_tag}, fmts={','.join(['json', *enabled_fmts])})",
                status="PASS" if rc_t == 0 else "FAIL",
                duration_sec=s_c + s_b + s_t,
                detail=detail,
                metrics={"enabled_formats": ["json", *enabled_fmts], "sanitizers": bool(sanitizers and not primary.is_msvc)},
            )
        ]


def _run_self_tests_stage(
    repo_dir: Path,
    primary: CompilerSpec,
    formats: FormatDiscovery,
    *,
    plat: str,
    env: dict[str, str],
    jobs: int,
    nice_level: int | None,
    selected_formats: list[str] | None,
) -> list[CheckResult]:
    """Build and run upstream `reflect-cpp` tests with all auto-detected formats + CHECK_HEADERS."""
    if not formats.gtest_found:
        return [
            CheckResult(
                stage="self-tests",
                name="reflect-cpp self-tests",
                status="SKIP",
                detail="GTest not detected (required for REFLECTCPP_BUILD_TESTS=ON without vcpkg)",
            )
        ]
    cmake = shutil.which("cmake", path=env.get("PATH") or env.get("Path"))
    ctest = shutil.which("ctest", path=env.get("PATH") or env.get("Path"))
    if not cmake or not ctest:
        return [CheckResult(stage="self-tests", name="reflect-cpp self-tests", status="FAIL", detail="cmake/ctest not found")]

    run_env = dict(env)
    run_env.update(primary.env_overrides)
    gen_args = _cmake_generator_args(plat, run_env)
    comp_args = _cmake_compiler_args(primary)

    enabled_fmts: list[str] = []
    fmt_args: list[str] = []
    for fmt, (_, rfl_var, _) in FORMAT_SPEC.items():
        on = (fmt in selected_formats and fmt in formats.found) if selected_formats is not None else (fmt in formats.found)
        fmt_args.append(f"-D{rfl_var}={'ON' if on else 'OFF'}")
        if on:
            enabled_fmts.append(fmt)

    prefix_arg = [f"-DCMAKE_PREFIX_PATH={';'.join(str(p) for p in formats.prefix_paths)}"] if formats.prefix_paths else []

    with tempfile.TemporaryDirectory(prefix="rfl-qualify-self-") as tmp:
        bld = Path(tmp) / "bld"
        rc_c, s_c, o_c = _run_cmd(
            [
                cmake,
                "-S",
                str(repo_dir),
                "-B",
                str(bld),
                *gen_args,
                *comp_args,
                "-DCMAKE_BUILD_TYPE=Release",
                "-DREFLECTCPP_USE_VCPKG=OFF",
                "-DREFLECTCPP_USE_BUNDLED_DEPENDENCIES=ON",
                "-DREFLECTCPP_BUILD_TESTS=ON",
                "-DREFLECTCPP_CHECK_HEADERS=ON",
                "-DREFLECTCPP_JSON=ON",
                *prefix_arg,
                *fmt_args,
            ],
            env=run_env,
            timeout=180,
            nice_level=nice_level,
            plat=plat,
        )
        if rc_c != 0:
            return [
                CheckResult(
                    stage="self-tests",
                    name=f"reflect-cpp self-tests ({primary.name})",
                    status="FAIL",
                    duration_sec=s_c,
                    detail=_tail_lines(o_c),
                )
            ]
        rc_b, s_b, o_b = _run_cmd(
            [cmake, "--build", str(bld), "--parallel", str(jobs)],
            env=run_env,
            timeout=900,
            nice_level=nice_level,
            plat=plat,
        )
        if rc_b != 0:
            return [
                CheckResult(
                    stage="self-tests",
                    name=f"reflect-cpp self-tests ({primary.name})",
                    status="FAIL",
                    duration_sec=s_c + s_b,
                    detail=_tail_lines(o_b),
                )
            ]
        rc_t, s_t, o_t = _run_cmd(
            [ctest, "--test-dir", str(bld), "--output-on-failure", "-j", str(jobs)],
            env=run_env,
            timeout=300,
            nice_level=nice_level,
            plat=plat,
        )
        summary_m = re.search(r"(\d+% tests passed.*)", o_t)
        detail = summary_m.group(1) if (rc_t == 0 and summary_m) else ("" if rc_t == 0 else _tail_lines(o_t))
        return [
            CheckResult(
                stage="self-tests",
                name=f"reflect-cpp self-tests ({primary.name}, fmts={','.join(['json', *enabled_fmts])})",
                status="PASS" if rc_t == 0 else "FAIL",
                duration_sec=s_c + s_b + s_t,
                detail=detail,
                metrics={"enabled_formats": ["json", *enabled_fmts]},
            )
        ]


def _count_obj_symbols(obj_path: Path, plat: str, env: dict[str, str]) -> int | None:
    if plat == "windows":
        return None
    nm = shutil.which("nm")
    if not nm:
        return None
    rc, _, out = _run_cmd([nm, "--defined-only", str(obj_path)], env=env, timeout=20, plat=plat)
    if rc != 0:
        return None
    return sum(1 for ln in out.splitlines() if ln.strip())


def _run_perf_check_stage(
    base_dir: Path,
    cand_dir: Path,
    compilers: list[CompilerSpec],
    *,
    plat: str,
    env: dict[str, str],
    nice_level: int | None,
    max_obj_growth_pct: float = 15.0,
) -> list[CheckResult]:
    """Isolated per-PR `.o` size, symbol count, and compile-time delta check across every primary compiler."""
    probe_cpp_src = """\
#include <rfl.hpp>
#include <rfl/json.hpp>
#include <rfl/AllOf.hpp>
#include <rfl/AnyOf.hpp>
#include <rfl/OneOf.hpp>
#include <optional>
#include <string>
#include <vector>

struct Wide24 {
  int f01 = 1, f02 = 2, f03 = 3, f04 = 4, f05 = 5, f06 = 6;
  int f07 = 7, f08 = 8, f09 = 9, f10 = 10, f11 = 11, f12 = 12;
  std::string s01 = "a", s02 = "b", s03 = "c", s04 = "d";
  std::optional<int> o01 = 1, o02 = std::nullopt;
  std::vector<int> v01 = {1, 2, 3};
  rfl::Validator<int, rfl::AllOf<rfl::Minimum<0>, rfl::Maximum<100>, rfl::ExclusiveMinimum<-1>, rfl::ExclusiveMaximum<101>>> c1 = 10;
  rfl::Validator<int, rfl::AnyOf<rfl::EqualTo<1>, rfl::EqualTo<2>, rfl::EqualTo<3>>> c2 = 2;
  rfl::Validator<int, rfl::OneOf<rfl::Minimum<10>, rfl::Maximum<5>>> c3 = 12;
  rfl::Variant<int, std::string, double> var = 3.14;
  std::string tail = "end";
};

std::string perf_probe_write(const Wide24& w) { return rfl::json::write(w); }
rfl::Result<Wide24> perf_probe_read(const std::string& s) { return rfl::json::read<Wide24>(s); }
"""
    results: list[CheckResult] = []
    primary_comps = [c for c in compilers if not c.is_legacy] or compilers[:1]

    with tempfile.TemporaryDirectory(prefix="rfl-qualify-perf-") as tmp:
        tmp_dir = Path(tmp)
        src_file = tmp_dir / "perf_probe.cpp"
        src_file.write_text(probe_cpp_src, encoding="utf-8")

        for comp in primary_comps:
            run_env = dict(env)
            run_env.update(comp.env_overrides)
            measurements: dict[str, tuple[int, int | None, float]] = {}
            failed_msg = ""
            for label, rdir in (("base", base_dir), ("cand", cand_dir)):
                obj = tmp_dir / f"{comp.name}_{label}.o"
                inc1 = rdir / "include"
                inc2 = rdir / "include" / "rfl" / "thirdparty"
                if comp.is_msvc:
                    cmd = [comp.cxx, "/nologo", "/O2", "/std:c++20", "/EHsc", "/c", f"/I{inc1}", f"/I{inc2}", f"/Fo{obj}", str(src_file)]
                else:
                    cmd = [comp.cxx, "-O2", "-std=c++20", "-c", f"-I{inc1}", f"-I{inc2}", "-o", str(obj), str(src_file)]
                rc, sec, out = _run_cmd(cmd, env=run_env, timeout=180, nice_level=nice_level, plat=plat)
                if rc != 0 or not obj.is_file():
                    failed_msg = f"{label} compile failed: {_tail_lines(out)}"
                    break
                measurements[label] = (obj.stat().st_size, _count_obj_symbols(obj, plat, run_env), sec)

            if failed_msg:
                results.append(CheckResult(stage="perf-check", name=f"perf-probe ({comp.name})", status="FAIL", detail=failed_msg))
                continue

            b_sz, b_sym, b_sec = measurements["base"]
            c_sz, c_sym, c_sec = measurements["cand"]
            sz_delta_pct = ((c_sz - b_sz) / b_sz * 100.0) if b_sz > 0 else 0.0
            sz_delta_bytes = c_sz - b_sz
            sym_note = ""
            if b_sym is not None and c_sym is not None:
                sym_note = f", syms {b_sym}->{c_sym} ({c_sym - b_sym:+d})"
            regressed = sz_delta_pct > max_obj_growth_pct and sz_delta_bytes > 4096
            results.append(
                CheckResult(
                    stage="perf-check",
                    name=f"perf-probe ({comp.name} -O2)",
                    status="FAIL" if regressed else "PASS",
                    duration_sec=b_sec + c_sec,
                    detail=(
                        f".o {b_sz}->{c_sz} B ({sz_delta_pct:+.1f}%){sym_note}; "
                        f"compile {b_sec:.2f}->{c_sec:.2f}s (directional)"
                    ),
                    metrics={
                        "base_obj_bytes": b_sz,
                        "cand_obj_bytes": c_sz,
                        "obj_delta_pct": round(sz_delta_pct, 2),
                        "base_symbols": b_sym,
                        "cand_symbols": c_sym,
                        "base_compile_sec": round(b_sec, 3),
                        "cand_compile_sec": round(c_sec, 3),
                    },
                )
            )
    return results


def _select_qualify_consumers(
    corpus: Any,
    plat: str,
    profile: str,
    explicit_consumers: list[str] | None,
    env: dict[str, str],
) -> tuple[list[Any], list[tuple[str, str]]]:
    """Return (selected_targets, [(skipped_name, reason), ...]) for the host OS & profile."""
    if explicit_consumers:
        names = explicit_consumers
    elif profile == "full":
        names = [t.name for t in select_targets(corpus, platform=plat, max_tier=2) if t.name != "reflect-cpp-self"]
    else:
        # `standard`: Tier 0-1 fast consumers (excluding reflect-cpp-self which has its own all-format stage)
        names = [
            t.name
            for t in select_targets(corpus, platform=plat, max_tier=1)
            if t.name not in ("reflect-cpp-self", "reflect-cpp-bench-json")
        ]

    selected: list[Any] = []
    skipped: list[tuple[str, str]] = []
    no_vcpkg = find_vcpkg_toolchain(env) is None
    for t in select_targets(corpus, platform=plat, names=names, include_unsupported=True):
        reason = check_target_host_compatibility(t, plat, env=env, no_vcpkg=no_vcpkg)
        if reason:
            skipped.append((t.name, reason))
        else:
            selected.append(t)
    return selected, skipped


def _run_consumers_stage(
    corpus_root: Path,
    work_dir: Path,
    logs_root: Path,
    cand_var: Any,
    primary: CompilerSpec,
    profile: str,
    explicit_consumers: list[str] | None,
    formats: FormatDiscovery,
    *,
    plat: str,
    env: dict[str, str],
    requested_jobs: int | None,
    nice_level: int | None,
) -> list[CheckResult]:
    """Run platform-appropriate OSS consumers from corpus.toml (+ cuda_quantum_canary when YAML is available)."""
    results: list[CheckResult] = []
    corpus = load_corpus(corpus_root)
    tc = detect_toolchain(cxx_override=primary.cxx, use_msvc_env=primary.is_msvc)
    run_env = build_subprocess_env(tc, work_dir)
    host = detect_host_resources(work_dir)
    no_vcpkg = find_vcpkg_toolchain(run_env) is None

    selected, skipped = _select_qualify_consumers(corpus, plat, profile, explicit_consumers, run_env)
    for name, reason in skipped:
        results.append(CheckResult(stage="consumers", name=name, status="SKIP", detail=reason))

    # Optional lightweight CUDA-Q YAML-only hidden-visibility canary (if yaml-cpp is installed locally).
    canary_dir = corpus_root / "benchmarks" / "canaries" / "cuda_quantum_canary"
    if plat != "windows" and canary_dir.is_dir() and "yaml" in formats.found and not explicit_consumers:
        cmake = tc.cmake
        ctest = tc.ctest
        if cmake and ctest:
            with tempfile.TemporaryDirectory(prefix="rfl-qualify-cudaq-") as tmp:
                bld = Path(tmp) / "bld"
                pfx_args = [f"-DCMAKE_PREFIX_PATH={';'.join(str(p) for p in formats.prefix_paths)}"] if formats.prefix_paths else []
                eff_j = requested_jobs or max(1, min(2, host.cpu_count))
                rc_c, s_c, o_c = _run_cmd(
                    [
                        cmake,
                        "-S",
                        str(canary_dir),
                        "-B",
                        str(bld),
                        *_cmake_generator_args(plat, run_env),
                        *_cmake_compiler_args(primary),
                        "-DCMAKE_BUILD_TYPE=Release",
                        f"-DWORKBENCH_REFLECTCPP_DIR={cand_var.path}",
                        *pfx_args,
                    ],
                    env=run_env,
                    timeout=120,
                    nice_level=nice_level,
                    plat=plat,
                )
                rc_b, s_b, o_b = (1, 0.0, o_c)
                rc_t, s_t, o_t = (1, 0.0, o_c)
                if rc_c == 0:
                    rc_b, s_b, o_b = _run_cmd(
                        [cmake, "--build", str(bld), "--parallel", str(eff_j)],
                        env=run_env,
                        timeout=300,
                        nice_level=nice_level,
                        plat=plat,
                    )
                if rc_c == 0 and rc_b == 0:
                    rc_t, s_t, o_t = _run_cmd(
                        [ctest, "--test-dir", str(bld), "--output-on-failure"],
                        env=run_env,
                        timeout=120,
                        nice_level=nice_level,
                        plat=plat,
                    )
                ok = rc_c == 0 and rc_b == 0 and rc_t == 0
                results.append(
                    CheckResult(
                        stage="consumers",
                        name="cuda_quantum_canary (YAML-only hidden DSO)",
                        status="PASS" if ok else "FAIL",
                        duration_sec=s_c + s_b + s_t,
                        detail="" if ok else _tail_lines(o_t if rc_b == 0 else o_b),
                    )
                )

    for t in selected:
        eff_jobs = resolve_target_jobs(
            t, requested_jobs, "Release", cpus=host.cpu_count, mem_gib=host.available_ram_gib
        )
        try:
            base_checkout = ensure_target_checkout(t, corpus_root, work_dir, run_env)
            plan = prepare_injection(
                target=t,
                base_checkout=base_checkout,
                variant=cand_var,
                tc=tc,
                work_dir=work_dir,
                build_type="Release",
                jobs=eff_jobs,
                env=run_env,
                no_vcpkg=no_vcpkg,
                corpus_root=corpus_root,
                clean=True,
            )
            res = run_target_variant(
                target=t,
                variant=cand_var,
                plan=plan,
                tc=tc,
                work_dir=work_dir,
                logs_root=logs_root,
                env=run_env,
                build_type="Release",
                jobs=eff_jobs,
                clean=True,
                use_ccache=True,
                time_trace=False,
                skip_tests=False,
                extra_cmake_args=[],
            )
            ok = res.configure_ok and res.build_ok and (res.test_ok is not False)
            results.append(
                CheckResult(
                    stage="consumers",
                    name=t.name,
                    status="PASS" if ok else "FAIL",
                    duration_sec=res.configure_sec + res.build_sec + res.test_sec,
                    detail=(
                        f"tests={res.tests_passed}/{res.tests_total}"
                        if ok and res.tests_total
                        else (res.error_summary if not ok else "build ok")
                    ),
                    metrics={
                        "configure_sec": round(res.configure_sec, 2),
                        "build_sec": round(res.build_sec, 2),
                        "test_sec": round(res.test_sec, 2),
                        "tests_passed": res.tests_passed,
                        "tests_total": res.tests_total,
                    },
                )
            )
        except Exception as ex:
            results.append(
                CheckResult(stage="consumers", name=t.name, status="FAIL", detail=str(ex))
            )
        finally:
            # Keep disk lean between consumers.
            bdir = work_dir / "builds" / f"{t.name}-{cand_var.label}-{tc.compiler_slug}-Release"
            if bdir.is_dir():
                shutil.rmtree(bdir, ignore_errors=True)

    return results


def render_qualify_markdown(report: dict[str, Any]) -> str:
    """Render a `qualify.json` receipt dictionary into concise, GitHub-ready Markdown."""
    host = report["host"]
    cand = report["candidate"]
    base = report.get("baseline")
    summary = report["summary"]
    overall = report["overall"]

    lines = [
        f"# reflect-cpp Qualification Report — `{overall}`",
        "",
        f"- **Candidate:** `{cand['spec']}` (`{cand['rev']}`)",
    ]
    if base:
        lines.append(f"- **Baseline:** `{base['spec']}` (`{base['rev']}`)")
    lines.extend(
        [
            f"- **Host:** `{host['platform']}` / `{host['arch']}` ({host['os_release']})",
            f"- **Profile:** `{report['profile']}` | **Checks:** {summary['passed']} PASS, {summary['failed']} FAIL, {summary['warned']} WARN, {summary['skipped']} SKIP",
            f"- **Compilers:** " + (", ".join(f"`{c['name']}`" for c in report["compilers"]) or "_none_"),
            f"- **Detected Formats:** "
            + (", ".join(f"`{f}`" for f in sorted(report["formats"]["found"])) or "_json only_")
            + (
                " | **Missing:** " + ", ".join(f"`{f}`" for f in report["formats"]["missing"])
                if report["formats"]["missing"]
                else ""
            ),
            "",
            "| Stage | Check | Status | Time | Detail |",
            "| :--- | :--- | :---: | ---: | :--- |",
        ]
    )
    for chk in report["checks"]:
        detail_one = " ".join(str(chk.get("detail", "")).splitlines())[:180].replace("|", "\\|")
        sec = f"{chk.get('duration_sec', 0.0):.1f}s" if chk.get("duration_sec") else "-"
        lines.append(f"| `{chk['stage']}` | {chk['name']} | **{chk['status']}** | {sec} | {detail_one or '-'} |")

    failures = [c for c in report["checks"] if c["status"] == "FAIL" and c.get("detail")]
    if failures:
        lines.extend(["", "## Failure Details", ""])
        for f in failures:
            lines.append(f"### `{f['stage']}` — {f['name']}")
            lines.append("```text")
            lines.append(str(f["detail"]).rstrip())
            lines.append("```")
            lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def merge_qualify_receipts(paths: list[Path]) -> tuple[dict[str, Any], str]:
    """Combine multiple cross-machine `qualify.json` receipts into a single OS-by-OS matrix."""
    receipts: list[dict[str, Any]] = []
    for p in paths:
        jpath = (p / "qualify.json") if p.is_dir() else p
        if not jpath.is_file():
            raise FileNotFoundError(f"Qualification receipt not found: {jpath}")
        receipts.append(json.loads(jpath.read_text(encoding="utf-8")))

    if not receipts:
        raise ValueError("Provide at least one qualify.json receipt or run directory to --merge.")

    columns: list[str] = []
    by_col: dict[str, dict[str, str]] = {}
    all_rows: list[tuple[str, str]] = []
    seen_rows: set[tuple[str, str]] = set()

    for idx, rec in enumerate(receipts):
        host = rec.get("host", {})
        col = f"{host.get('platform', 'os')}/{host.get('arch', '?')}"
        if col in by_col:
            col = f"{col}#{idx + 1}"
        columns.append(col)
        col_map: dict[str, str] = {}
        for chk in rec.get("checks", []):
            key = (str(chk["stage"]), str(chk["name"]))
            if key not in seen_rows:
                seen_rows.add(key)
                all_rows.append(key)
            col_map[f"{key[0]}::{key[1]}"] = str(chk["status"])
        by_col[col] = col_map

    overall = "FAIL" if any(r.get("overall") == "FAIL" for r in receipts) else "PASS"
    cand_revs = sorted({str(r.get("candidate", {}).get("rev", "?")) for r in receipts})

    md_lines = [
        f"# Cross-Platform Qualification Matrix — `{overall}`",
        "",
        f"- **Candidate Rev(s):** " + ", ".join(f"`{r}`" for r in cand_revs),
        f"- **Machines ({len(receipts)}):** " + ", ".join(f"`{c}`" for c in columns),
        "",
        "| Stage | Check | " + " | ".join(columns) + " |",
        "| :--- | :--- | " + " | ".join(":---:" for _ in columns) + " |",
    ]
    for stage, name in all_rows:
        cells = [f"**{by_col[c].get(f'{stage}::{name}', '-')}**" for c in columns]
        md_lines.append(f"| `{stage}` | {name} | " + " | ".join(cells) + " |")

    merged = {
        "schema_version": QUALIFY_SCHEMA_VERSION,
        "overall": overall,
        "candidate_revs": cand_revs,
        "columns": columns,
        "receipts": [
            {
                "host": r.get("host"),
                "candidate": r.get("candidate"),
                "overall": r.get("overall"),
                "summary": r.get("summary"),
            }
            for r in receipts
        ],
    }
    return merged, "\n".join(md_lines) + "\n"


def run_qualify(
    *,
    corpus_root: Path,
    work_dir: Path,
    results_dir: Path,
    candidate_spec: str,
    baseline_spec: str | None = None,
    profile: str = "fast",
    stages: list[str] | None = None,
    explicit_compilers: list[str] | None = None,
    include_legacy: bool = True,
    selected_formats: list[str] | None = None,
    extra_prefixes: list[Path] | None = None,
    explicit_consumers: list[str] | None = None,
    sanitizers: bool | None = None,
    jobs: int | None = None,
    nice_level: int | None = None,
    pr_number: int | None = None,
    description_path: Path | None = None,
    check_snippets: bool = True,
    max_obj_growth_pct: float = 15.0,
    refresh: bool = False,
    dry_run: bool = False,
    output_dir: Path | None = None,
) -> tuple[int, dict[str, Any], Path | None]:
    """Execute the cross-platform qualification pipeline and write receipts."""
    plat = host_platform()
    arch = platform.machine() or "unknown"
    os_release = f"{platform.system()} {platform.release()}"
    corpus = load_corpus(corpus_root)
    tc_base = detect_toolchain(use_msvc_env=(plat == "windows"))
    env = build_subprocess_env(tc_base, work_dir)
    host_res = detect_host_resources(work_dir)
    eff_jobs = jobs if jobs is not None else default_jobs(cpus=host_res.cpu_count, mem_gib=host_res.available_ram_gib)

    eff_stages = list(stages) if stages else list(PROFILE_STAGES[profile])
    eff_sanitizers = sanitizers if sanitizers is not None else (profile in ("standard", "full") and plat != "windows")

    compilers, nvcc_path = discover_qualify_compilers(
        plat, env, explicit_compilers=explicit_compilers, include_legacy=include_legacy
    )
    formats = discover_installed_formats(
        plat, work_dir, corpus_root, env, extra_prefixes=extra_prefixes
    )

    if dry_run:
        plan_consumers, skipped_consumers = (
            _select_qualify_consumers(corpus, plat, profile, explicit_consumers, env)
            if "consumers" in eff_stages
            else ([], [])
        )
        plan = {
            "dry_run": True,
            "host": {"platform": plat, "arch": arch, "os_release": os_release},
            "profile": profile,
            "stages": eff_stages,
            "candidate": candidate_spec,
            "baseline": baseline_spec,
            "jobs": eff_jobs,
            "nice": nice_level,
            "sanitizers": eff_sanitizers,
            "compilers": [c.to_dict() for c in compilers],
            "nvcc": nvcc_path,
            "formats": formats.to_dict(),
            "consumers": [t.name for t in plan_consumers],
            "skipped_consumers": [{"target": n, "reason": r} for n, r in skipped_consumers],
        }
        print(json.dumps(plan, indent=2))
        return 0, plan, None

    if not compilers:
        print("ERROR: No C++ compiler detected on PATH.", file=sys.stderr)
        return 2, {"overall": "FAIL", "error": "no C++ compiler found"}, None

    cand_var = resolve_reflect_cpp_variant(
        label="qualify-cand",
        spec=candidate_spec,
        rc=corpus.reflect_cpp,
        work_dir=work_dir,
        env=env,
        refresh=refresh,
    )
    base_var = (
        resolve_reflect_cpp_variant(
            label="qualify-base",
            spec=baseline_spec,
            rc=corpus.reflect_cpp,
            work_dir=work_dir,
            env=env,
            refresh=refresh,
        )
        if baseline_spec
        else None
    )

    mirror_git = work_dir / "reflect-cpp" / "mirror.git"
    touched_headers: list[str] = []
    if base_var is not None and mirror_git.exists() and not cand_var.is_local and not base_var.is_local:
        touched_headers = _list_touched_headers(mirror_git, base_var.rev, cand_var.rev)

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    rev8 = cand_var.rev[:8]
    out_dir = output_dir or (results_dir / f"qualify-{stamp}-{plat}-{arch}-{rev8}")
    out_dir.mkdir(parents=True, exist_ok=True)
    logs_root = out_dir / "logs"

    all_checks: list[CheckResult] = []
    primary = compilers[0]

    # 1. Static diff / description / snippet audit
    if "static-audit" in eff_stages:
        desc_text: str | None = None
        pr_label = f"#{pr_number}" if pr_number is not None else cand_var.spec
        if description_path is not None and description_path.is_file():
            desc_text = description_path.read_text(encoding="utf-8")
        elif pr_number is not None:
            cand_desc = corpus_root / "queue" / "descriptions" / f"pr-{pr_number}.md"
            if cand_desc.is_file():
                desc_text = cand_desc.read_text(encoding="utf-8")

        if base_var is not None and mirror_git.exists() and not cand_var.is_local and not base_var.is_local:
            t0 = time.perf_counter()
            findings = audit_git_pr(
                mirror_git,
                base_var.rev,
                cand_var.rev,
                pr_label=pr_label,
                desc_text=desc_text,
            )
            errs = [f for f in findings if f.severity == "error"]
            warns = [f for f in findings if f.severity != "error"]
            st = "FAIL" if errs else ("WARN" if warns else "PASS")
            all_checks.append(
                CheckResult(
                    stage="static-audit",
                    name=f"diff + description audit ({pr_label})",
                    status=st,
                    duration_sec=time.perf_counter() - t0,
                    detail=format_audit_findings(findings) if findings else "0 findings",
                    metrics={"errors": len(errs), "warnings": len(warns)},
                )
            )
        else:
            all_checks.append(
                CheckResult(
                    stage="static-audit",
                    name="diff + description audit",
                    status="SKIP",
                    detail="Pass --vs <base> (against git mirror refs) to run git diff & merge-tree audit",
                )
            )

        if check_snippets and desc_text is not None:
            t0 = time.perf_counter()
            snip_env = dict(env)
            snip_env.update(primary.env_overrides)
            snip_findings, n_snips = compile_check_description_snippets(
                desc_text,
                cand_var.path,
                primary.cxx,
                pr_label=pr_label,
                env=snip_env,
                is_msvc=primary.is_msvc,
            )
            all_checks.append(
                CheckResult(
                    stage="static-audit",
                    name=f"PR snippet compile-check ({n_snips} snippet(s))",
                    status="FAIL" if snip_findings else ("PASS" if n_snips > 0 else "SKIP"),
                    duration_sec=time.perf_counter() - t0,
                    detail=format_audit_findings(snip_findings) if snip_findings else (f"{n_snips} compiled clean" if n_snips else "no standalone compilable snippets"),
                )
            )

    # 2. Hostile headers (multi-compiler x C++20/23 x NOMINMAX + Qt + -fno-char8_t + __CUDACC__)
    if "hostile-headers" in eff_stages:
        all_checks.extend(
            _run_hostile_headers_stage(
                cand_var.path,
                compilers,
                nvcc_path,
                formats,
                touched_headers,
                plat=plat,
                env=env,
                nice_level=nice_level,
                base_dir=base_var.path if base_var is not None else None,
            )
        )

    # 3. CMake & ABI integration smoke
    if "cmake-abi" in eff_stages:
        all_checks.extend(
            _run_cmake_abi_stage(
                cand_var.path,
                primary,
                plat=plat,
                env=env,
                jobs=eff_jobs,
                nice_level=nice_level,
            )
        )

    # 4. queue-tests (all auto-detected formats)
    if "queue-tests" in eff_stages:
        all_checks.extend(
            _run_queue_tests_stage(
                cand_var.path,
                corpus_root / "queue-tests",
                primary,
                formats,
                plat=plat,
                env=env,
                jobs=eff_jobs,
                nice_level=nice_level,
                sanitizers=eff_sanitizers,
                selected_formats=selected_formats,
            )
        )

    # 5. Upstream reflect-cpp self-tests (all auto-detected formats + CHECK_HEADERS)
    if "self-tests" in eff_stages:
        all_checks.extend(
            _run_self_tests_stage(
                cand_var.path,
                primary,
                formats,
                plat=plat,
                env=env,
                jobs=eff_jobs,
                nice_level=nice_level,
                selected_formats=selected_formats,
            )
        )

    # 6. Per-PR isolated perf / `.o` size / symbol count check
    if "perf-check" in eff_stages:
        if base_var is not None:
            all_checks.extend(
                _run_perf_check_stage(
                    base_var.path,
                    cand_var.path,
                    compilers,
                    plat=plat,
                    env=env,
                    nice_level=nice_level,
                    max_obj_growth_pct=max_obj_growth_pct,
                )
            )
        else:
            all_checks.append(
                CheckResult(
                    stage="perf-check",
                    name="per-PR .o/symbol delta",
                    status="SKIP",
                    detail="Pass --vs <base> to compare .o size, symbol count, and compile time",
                )
            )

    # 7. Platform-appropriate OSS consumers
    if "consumers" in eff_stages:
        all_checks.extend(
            _run_consumers_stage(
                corpus_root,
                work_dir,
                logs_root,
                cand_var,
                primary,
                profile,
                explicit_consumers,
                formats,
                plat=plat,
                env=env,
                requested_jobs=jobs,
                nice_level=nice_level,
            )
        )

    passed = sum(1 for c in all_checks if c.status == "PASS")
    failed = sum(1 for c in all_checks if c.status == "FAIL")
    warned = sum(1 for c in all_checks if c.status == "WARN")
    skipped = sum(1 for c in all_checks if c.status == "SKIP")
    overall = "FAIL" if failed > 0 else "PASS"

    report: dict[str, Any] = {
        "schema_version": QUALIFY_SCHEMA_VERSION,
        "timestamp": stamp,
        "overall": overall,
        "profile": profile,
        "host": {
            "platform": plat,
            "arch": arch,
            "os_release": os_release,
            "cpus": host_res.cpu_count,
            "ram_gib": round(host_res.total_ram_gib, 1),
        },
        "candidate": {"spec": cand_var.spec, "rev": cand_var.rev, "path": str(cand_var.path)},
        "baseline": (
            {"spec": base_var.spec, "rev": base_var.rev, "path": str(base_var.path)}
            if base_var is not None
            else None
        ),
        "compilers": [c.to_dict() for c in compilers],
        "nvcc": nvcc_path,
        "formats": formats.to_dict(),
        "summary": {
            "total": len(all_checks),
            "passed": passed,
            "failed": failed,
            "warned": warned,
            "skipped": skipped,
        },
        "checks": [c.to_dict() for c in all_checks],
    }

    md = render_qualify_markdown(report)
    (out_dir / "qualify.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    (out_dir / "qualify.md").write_text(md, encoding="utf-8")
    print(md)
    print(f"Receipts written to:\n  {out_dir / 'qualify.md'}\n  {out_dir / 'qualify.json'}")
    return (1 if failed > 0 else 0), report, out_dir
