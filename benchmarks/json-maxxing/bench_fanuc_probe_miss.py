#!/usr/bin/env python3
"""Dedicated 30-round cyclic-interleaved benchmark for fanuc_rmi_probe_miss.

Compares default `rfl::json::read<T>`, `rfl::NoExtraFields`, and
`rfl::NoExtraFields, rfl::FailFast` across `V0_main`, `V1_uq`, `V_json_max`,
and `Glaze_strict` on the exact 20 non-instruction FANUC RMI packet probes
(3,130 bytes), producing a reproducible JSON receipt.
"""

from __future__ import annotations

import argparse
import ctypes
import datetime as dt
import json
import os
import platform
import statistics
import subprocess
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
WORKBENCH_ROOT = Path("/root/refl-cpp-workbench")
FANUC_INC = WORKBENCH_ROOT / ".work" / "repos" / "fanuc-libs" / "fanuc_libs" / "rmi" / "include"

RFL_SO_SRC = r"""
#include <array>
#include <cstdint>
#include <optional>
#include <stdexcept>
#include <string>
#include <vector>
#include <rfl.hpp>
#include <rfl/json.hpp>
#include "rmi/packets.hpp"
#include "rmi/struct.hpp"

namespace {
struct Fix {
  std::string f_st, f_ja, f_ext, f_err;
  std::size_t probe_bytes = 0;
  bool ready = false;
};
Fix g_fix;

void ensure_init() {
  if (g_fix.ready) return;
  rmi::StatusRequestPacket::Response st{};
  st.ErrorID = 0; st.ServoReady = 1; st.TPMode = 0; st.RMIMotionStatus = 1;
  st.ProgramStatus = 1; st.SingleStepMode = 0; st.NumberUTool = 1;
  st.NextSequenceID = 43; st.NumberUFrame = 2; st.Override = 100;

  rmi::ReadJointAnglesPacket::Response ja{};
  ja.ErrorID = 0; ja.TimeTag = 123456;
  ja.JointAngle = rmi::JointAngleData{
      .J1 = 10.5f, .J2 = -20.25f, .J3 = 35.0f, .J4 = 0.0f, .J5 = -45.5f, .J6 = 90.0f};
  ja.Group = 1;

  rmi::GetExtendedStatusPacket::Response ext{};
  ext.ErrorID = 0; ext.ErrorCode = "NONE"; ext.InMotion = 1;
  ext.ControlMode = "AUTO"; ext.DrivesPowered = 1; ext.GenOverride = 100;
  ext.SpeedClampLimit = 250.0f;

  rmi::ReadErrorPacket::Response err{};
  err.ErrorID = 0; err.Count = 2; err.ErrorData = "SYST-000 OK";
  err.ErrorData2 = "MOTN-000 READY";

  g_fix.f_st = rfl::json::write(st);
  g_fix.f_ja = rfl::json::write(ja);
  g_fix.f_ext = rfl::json::write(ext);
  g_fix.f_err = rfl::json::write(err);
  g_fix.probe_bytes = 5U * (g_fix.f_st.size() + g_fix.f_ja.size() +
                            g_fix.f_ext.size() + g_fix.f_err.size());
  g_fix.ready = true;
}

template <class... Ps>
std::uint64_t run_probes(int iters) {
  ensure_init();
  const std::array<const std::string*, 4> msgs = {
      &g_fix.f_st, &g_fix.f_ja, &g_fix.f_ext, &g_fix.f_err};
  std::uint64_t sink = 0;
  for (int i = 0; i < iters; ++i) {
    std::uint64_t misses = 0;
    for (const std::string* msg : msgs) {
      misses +=
          static_cast<std::uint64_t>(!rfl::json::read<rmi::InstructionResponse, Ps...>(*msg)) +
          static_cast<std::uint64_t>(!rfl::json::read<rmi::LinearMotionPacket::Response, Ps...>(*msg)) +
          static_cast<std::uint64_t>(!rfl::json::read<rmi::CommunicationPacket, Ps...>(*msg)) +
          static_cast<std::uint64_t>(!rfl::json::read<rmi::SystemFaultPacket, Ps...>(*msg)) +
          static_cast<std::uint64_t>(!rfl::json::read<rmi::GetCartesianPositionPacket::Response, Ps...>(*msg));
    }
    sink += misses;
  }
  return sink;
}
}  // namespace

extern "C" {
std::size_t probe_bytes() { ensure_init(); return g_fix.probe_bytes; }
std::uint64_t run_default(int iters) { return run_probes<>(iters); }
std::uint64_t run_no_extra(int iters) { return run_probes<rfl::NoExtraFields>(iters); }
std::uint64_t run_no_extra_ff(int iters) { return run_probes<rfl::NoExtraFields, rfl::FailFast>(iters); }
}
"""

GLAZE_SO_SRC = r"""
#include <array>
#include <cstdint>
#include <optional>
#include <string>
#include <vector>
#include <glaze/glaze.hpp>
#include "rmi/packets.hpp"
#include "rmi/struct.hpp"

namespace {
struct Fix {
  std::string f_st, f_ja, f_ext, f_err;
  std::size_t probe_bytes = 0;
  bool ready = false;
};
Fix g_fix;
inline constexpr glz::opts kStrictOpts{.skip_null_members = true, .error_on_missing_keys = true};

void ensure_init() {
  if (g_fix.ready) return;
  rmi::StatusRequestPacket::Response st{};
  st.ErrorID = 0; st.ServoReady = 1; st.TPMode = 0; st.RMIMotionStatus = 1;
  st.ProgramStatus = 1; st.SingleStepMode = 0; st.NumberUTool = 1;
  st.NextSequenceID = 43; st.NumberUFrame = 2; st.Override = 100;

  rmi::ReadJointAnglesPacket::Response ja{};
  ja.ErrorID = 0; ja.TimeTag = 123456;
  ja.JointAngle = rmi::JointAngleData{
      .J1 = 10.5f, .J2 = -20.25f, .J3 = 35.0f, .J4 = 0.0f, .J5 = -45.5f, .J6 = 90.0f};
  ja.Group = 1;

  rmi::GetExtendedStatusPacket::Response ext{};
  ext.ErrorID = 0; ext.ErrorCode = "NONE"; ext.InMotion = 1;
  ext.ControlMode = "AUTO"; ext.DrivesPowered = 1; ext.GenOverride = 100;
  ext.SpeedClampLimit = 250.0f;

  rmi::ReadErrorPacket::Response err{};
  err.ErrorID = 0; err.Count = 2; err.ErrorData = "SYST-000 OK";
  err.ErrorData2 = "MOTN-000 READY";

  g_fix.f_st = *glz::write_json(st);
  g_fix.f_ja = *glz::write_json(ja);
  g_fix.f_ext = *glz::write_json(ext);
  g_fix.f_err = *glz::write_json(err);
  g_fix.probe_bytes = 5U * (g_fix.f_st.size() + g_fix.f_ja.size() +
                            g_fix.f_ext.size() + g_fix.f_err.size());
  g_fix.ready = true;
}
}  // namespace

extern "C" {
std::size_t probe_bytes() { ensure_init(); return g_fix.probe_bytes; }
std::uint64_t run_glaze_strict(int iters) {
  ensure_init();
  const std::array<const std::string*, 4> msgs = {
      &g_fix.f_st, &g_fix.f_ja, &g_fix.f_ext, &g_fix.f_err};
  std::uint64_t sink = 0;
  for (int i = 0; i < iters; ++i) {
    std::uint64_t misses = 0;
    for (const std::string* msg : msgs) {
      rmi::InstructionResponse p1{};
      rmi::LinearMotionPacket::Response p2{};
      rmi::CommunicationPacket p3{};
      rmi::SystemFaultPacket p4{};
      rmi::GetCartesianPositionPacket::Response p5{};
      misses +=
          static_cast<std::uint64_t>(static_cast<bool>(glz::read<kStrictOpts>(p1, *msg))) +
          static_cast<std::uint64_t>(static_cast<bool>(glz::read<kStrictOpts>(p2, *msg))) +
          static_cast<std::uint64_t>(static_cast<bool>(glz::read<kStrictOpts>(p3, *msg))) +
          static_cast<std::uint64_t>(static_cast<bool>(glz::read<kStrictOpts>(p4, *msg))) +
          static_cast<std::uint64_t>(static_cast<bool>(glz::read<kStrictOpts>(p5, *msg)));
    }
    sink += misses;
  }
  return sink;
}
}
"""

DRIVER_SRC = r"""
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <dlfcn.h>
#include <string>
#include <vector>

using Fn = std::uint64_t (*)(int);
using BytesFn = std::size_t (*)();

struct Entry {
  std::string label;
  Fn fn;
  std::size_t bytes;
  int iters;
  std::vector<double> samples_us;
};

int main(int argc, char** argv) {
  int rounds = std::atoi(argv[1]);
  std::vector<Entry> entries;
  std::vector<void*> handles;
  for (int i = 2; i + 2 < argc; i += 3) {
    std::string label = argv[i];
    std::string so = argv[i + 1];
    std::string sym = argv[i + 2];
    void* h = dlopen(so.c_str(), RTLD_NOW | RTLD_LOCAL);
    if (!h) { std::fprintf(stderr, "dlopen %s: %s\n", so.c_str(), dlerror()); return 1; }
    handles.push_back(h);
    auto fn = reinterpret_cast<Fn>(dlsym(h, sym.c_str()));
    auto bfn = reinterpret_cast<BytesFn>(dlsym(h, "probe_bytes"));
    if (!fn || !bfn) { std::fprintf(stderr, "dlsym %s failed\n", sym.c_str()); return 1; }
    std::size_t bytes = bfn();
    // Verify 20 misses
    if (fn(1) != 20ULL) { std::fprintf(stderr, "%s expected 20 misses\n", label.c_str()); return 1; }
    // Calibrate to ~10 ms per round
    int iters = 100;
    for (;;) {
      auto t0 = std::chrono::steady_clock::now();
      volatile auto s = fn(iters); (void)s;
      double ms = std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - t0).count();
      if (ms >= 10.0 || iters >= 500000) break;
      iters = static_cast<int>(iters * (ms > 0.2 ? (12.0 / ms) : 10.0));
      if (iters < 100) iters = 100;
    }
    entries.push_back(Entry{label, fn, bytes, iters, {}});
  }
  const std::size_t n = entries.size();
  for (int r = 0; r < rounds; ++r) {
    for (std::size_t k = 0; k < n; ++k) {
      auto& e = entries[(k + static_cast<std::size_t>(r)) % n];
      auto t0 = std::chrono::steady_clock::now();
      volatile auto sink = e.fn(e.iters);
      auto t1 = std::chrono::steady_clock::now();
      if (sink != static_cast<std::uint64_t>(e.iters) * 20ULL) return 2;
      double us = std::chrono::duration<double, std::micro>(t1 - t0).count() / e.iters;
      e.samples_us.push_back(us);
    }
  }
  std::printf("{\n");
  for (std::size_t i = 0; i < n; ++i) {
    auto& e = entries[i];
    std::printf("  \"%s\": {\"bytes\": %zu, \"iters\": %d, \"samples_us\": [",
                e.label.c_str(), e.bytes, e.iters);
    for (std::size_t j = 0; j < e.samples_us.size(); ++j) {
      std::printf("%s%.6f", j ? "," : "", e.samples_us[j]);
    }
    std::printf("]}%s\n", (i + 1 < n) ? "," : "");
  }
  std::printf("}\n");
  return 0;
}
"""


def git_head(repo: Path) -> str:
    return subprocess.check_output(
        ["git", "-C", str(repo), "rev-parse", "--short=12", "HEAD"], text=True
    ).strip()


def summarize(samples: list[float], bytes_n: int) -> dict[str, Any]:
    s = sorted(samples)
    med = statistics.median(s)
    q1 = s[len(s) // 4]
    q3 = s[(3 * len(s)) // 4]
    iqr_pct = ((q3 - q1) / med * 100.0) if med > 0 else 0.0
    mb_s = (bytes_n / med) if med > 0 else 0.0
    return {
        "bytes": bytes_n,
        "med_us": round(med, 4),
        "med_mb_s": round(mb_s, 1),
        "iqr_pct": round(iqr_pct, 2),
        "min_us": round(s[0], 4),
        "max_us": round(s[-1], 4),
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--v0", type=Path, required=True)
    ap.add_argument("--v1", type=Path, required=True)
    ap.add_argument("--vjm", type=Path, required=True)
    ap.add_argument("--vjm-label", default="V_json_max")
    ap.add_argument("--v4", type=Path, default=None)
    ap.add_argument("--v4-label", default="V_new_only")
    ap.add_argument("--glaze", type=Path, required=True)
    ap.add_argument("--lib-dir", type=Path, required=True)
    ap.add_argument("--build-dir", type=Path, required=True)
    ap.add_argument("--rounds", type=int, default=30)
    ap.add_argument("--core", type=int, default=0)
    ap.add_argument("--cxx", default="clang++")
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()

    args.build_dir.mkdir(parents=True, exist_ok=True)
    rfl_src = args.build_dir / "probe_rfl.cpp"
    glz_src = args.build_dir / "probe_glz.cpp"
    drv_src = args.build_dir / "probe_driver.cpp"
    rfl_src.write_text(RFL_SO_SRC, encoding="utf-8")
    glz_src.write_text(GLAZE_SO_SRC, encoding="utf-8")
    drv_src.write_text(DRIVER_SRC, encoding="utf-8")

    cxx_ver = subprocess.check_output([args.cxx, "--version"], text=True).splitlines()[0]
    drv_bin = args.build_dir / "probe_driver"
    subprocess.check_call([args.cxx, "-std=c++20", "-O3", "-DNDEBUG", str(drv_src), "-ldl", "-o", str(drv_bin)])

    rfl_variants: list[tuple[str, Path]] = [
        ("V0_main", args.v0),
        ("V1_uq", args.v1),
        (args.vjm_label, args.vjm),
    ]
    if args.v4 is not None:
        rfl_variants.append((args.v4_label, args.v4))

    so_paths: dict[str, Path] = {}
    for label, repo in rfl_variants:
        lib_a = args.lib_dir / f"lib_{label}" / "libreflectcpp.a"
        if not lib_a.exists():
            raise FileNotFoundError(f"Missing prebuilt library: {lib_a}")
        so = args.build_dir / f"probe_{label}.so"
        subprocess.check_call([
            args.cxx, "-std=c++20", "-O3", "-DNDEBUG", "-fPIC", "-shared",
            f"-I{repo / 'include'}", f"-I{repo / 'include' / 'rfl' / 'thirdparty'}",
            f"-I{FANUC_INC}", str(rfl_src), str(lib_a), "-o", str(so),
        ])
        so_paths[label] = so

    glz_so = args.build_dir / "probe_Glaze_strict.so"
    subprocess.check_call([
        args.cxx, "-std=c++23", "-O3", "-DNDEBUG", "-fPIC", "-shared",
        f"-I{args.glaze / 'include'}", f"-I{FANUC_INC}", str(glz_src), "-o", str(glz_so),
    ])

    cmd = ["taskset", "-c", str(args.core), str(drv_bin), str(args.rounds)]
    rfl_labels = [label for label, _ in rfl_variants]
    for label in rfl_labels:
        for mode, sym in [("default", "run_default"), ("no_extra_fields", "run_no_extra"), ("no_extra_fields_fail_fast", "run_no_extra_ff")]:
            cmd.extend([f"{label}:{mode}", str(so_paths[label]), sym])
    cmd.extend(["Glaze_strict:strict", str(glz_so), "run_glaze_strict"])

    raw = json.loads(subprocess.check_output(cmd, text=True))
    results = {k: summarize(v["samples_us"], v["bytes"]) for k, v in raw.items()}

    # Compute speedups vs V0_main per mode
    for mode in ("default", "no_extra_fields", "no_extra_fields_fail_fast"):
        base_us = results[f"V0_main:{mode}"]["med_us"]
        for label in rfl_labels:
            results[f"{label}:{mode}"]["speedup_vs_v0"] = round(base_us / results[f"{label}:{mode}"]["med_us"], 2)
    results["Glaze_strict:strict"]["speedup_vs_v0_default"] = round(
        results["V0_main:default"]["med_us"] / results["Glaze_strict:strict"]["med_us"], 2
    )
    results["Glaze_strict:strict"]["speedup_vs_v0_no_extra"] = round(
        results["V0_main:no_extra_fields"]["med_us"] / results["Glaze_strict:strict"]["med_us"], 2
    )

    commits = {label: git_head(repo) for label, repo in rfl_variants}
    commits["Glaze_strict"] = git_head(args.glaze)
    out_doc = {
        "timestamp_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "rounds": args.rounds,
        "host": {
            "platform": platform.platform(),
            "machine": platform.machine(),
            "cxx": args.cxx,
            "cxx_version": cxx_ver,
            "flags": "-O3 -DNDEBUG (portable SSE2)",
            "core": args.core,
        },
        "commits": commits,
        "results": results,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(out_doc, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {args.out}")
    for k, v in results.items():
        print(f"  {k:38s}: {v['med_us']:7.3f} us ({v['med_mb_s']:8.1f} MB/s, IQR {v['iqr_pct']:.2f}%)")


if __name__ == "__main__":
    main()
