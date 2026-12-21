#!/usr/bin/env python3
"""Build standalone in-process timing & separate allocation-audit binaries
for the Qt reference and a C8-compatible qBittorrent port.

NEVER modifies frozen build directories, frozen source directories, or shared libs.
Links the consumer directly against their ACTUAL compiled production codec .o files:
  - preferences_write_codec.cpp.o
  - preferences_patch_codec.cpp.o
  - sync_codec.cpp.o
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import pathlib
import subprocess
import sys

BENCH_SRC = pathlib.Path(__file__).resolve().parent
CXX = os.environ.get("CXX", "clang++")
QT_DIR: pathlib.Path


def sha256_file(p: pathlib.Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def common_qt_flags() -> list[str]:
    return [
        "-O3",
        "-DNDEBUG",
        "-std=c++20",
        "-fexceptions",
        "-fPIC",
        "-DQT_CORE_LIB",
        "-DQT_NO_DEBUG",
        "-DQT_NO_CAST_FROM_ASCII",
        "-DQT_NO_CAST_TO_ASCII",
        "-DQT_NO_CAST_FROM_BYTEARRAY",
        "-DQT_STRICT_ITERATORS",
        "-DQT_USE_QSTRINGBUILDER",
        f"-I{BENCH_SRC}",
        f"-isystem{QT_DIR}/include",
        f"-isystem{QT_DIR}/include/QtCore",
        f"-isystem{QT_DIR}/mkspecs/linux-g++",
    ]


def common_link_flags() -> list[str]:
    return [
        "-fuse-ld=lld",
        f"-L{QT_DIR}/lib",
        f"-Wl,-rpath,{QT_DIR}/lib",
        "-lQt6Core",
    ]


def build_orig(out_dir: pathlib.Path) -> dict:
    info = {"variant": "orig", "binaries": {}}
    for mode, alloc_def, suffix in [
        ("timing", "-DQBT_BENCH_ALLOC_AUDIT=0", ""),
        ("alloc_audit", "-DQBT_BENCH_ALLOC_AUDIT=1", "_alloc"),
    ]:
        out_bin = out_dir / f"bench_orig{suffix}"
        cmd = [
            CXX,
            *common_qt_flags(),
            alloc_def,
            str(BENCH_SRC / "bench_orig.cpp"),
            *common_link_flags(),
            "-o",
            str(out_bin),
        ]
        subprocess.run(cmd, check=True)
        info["binaries"][mode] = {
            "path": str(out_bin),
            "size_bytes": out_bin.stat().st_size,
            "sha256": sha256_file(out_bin),
        }
    return info


def build_port_variant(name: str, cfg: dict, out_dir: pathlib.Path) -> dict:
    src_dir = pathlib.Path(cfg["src_dir"])
    build_dir = pathlib.Path(cfg["build_dir"])
    rfl_dir = pathlib.Path(cfg["rfl_dir"])
    extra_defs = ["-DQBT_BENCH_SYNC_ZEROCOPY=1"]

    dto_inc = src_dir / "src" / "webui" / "api" / "dto"
    obj_dir = build_dir / "src" / "webui" / "CMakeFiles" / "qbt_webui.dir" / "api" / "dto"
    codec_objs = [
        obj_dir / "preferences_write_codec.cpp.o",
        obj_dir / "preferences_patch_codec.cpp.o",
        obj_dir / "sync_codec.cpp.o",
    ]
    for o in codec_objs:
        if not o.is_file():
            raise FileNotFoundError(f"Missing compiled production codec object: {o}")
    rfl_lib = rfl_dir / "lib" / "libreflectcpp.a"
    if not rfl_lib.is_file():
        raise FileNotFoundError(f"Missing libreflectcpp.a: {rfl_lib}")

    info = {
        "variant": name,
        "src_dir": str(src_dir),
        "build_dir": str(build_dir),
        "rfl_dir": str(rfl_dir),
        "linked_production_objects": {
            o.name: {"path": str(o), "size_bytes": o.stat().st_size, "sha256": sha256_file(o)}
            for o in codec_objs
        },
        "libreflectcpp": {
            "path": str(rfl_lib),
            "size_bytes": rfl_lib.stat().st_size,
            "sha256": sha256_file(rfl_lib),
        },
        "binaries": {},
    }

    for mode, alloc_def, suffix in [
        ("timing", "-DQBT_BENCH_ALLOC_AUDIT=0", ""),
        ("alloc_audit", "-DQBT_BENCH_ALLOC_AUDIT=1", "_alloc"),
    ]:
        out_bin = out_dir / f"bench_{name}{suffix}"
        cmd = [
            CXX,
            *common_qt_flags(),
            alloc_def,
            f'-DQBT_BENCH_VARIANT_NAME="{name}"',
            *extra_defs,
            f"-I{dto_inc}",
            f"-isystem{rfl_dir}/include",
            f"-isystem{rfl_dir}/include/rfl/thirdparty",
            str(BENCH_SRC / "bench_port.cpp"),
            *[str(o) for o in codec_objs],
            str(rfl_lib),
            *common_link_flags(),
            "-o",
            str(out_bin),
        ]
        subprocess.run(cmd, check=True)
        info["binaries"][mode] = {
            "path": str(out_bin),
            "size_bytes": out_bin.stat().st_size,
            "sha256": sha256_file(out_bin),
        }
    for case in ("test_patch_decode_parity", "test_sync_zerocopy_parity"):
        binary = out_dir / case
        subprocess.run([
            CXX, *common_qt_flags(), "-UNDEBUG", f"-I{dto_inc}",
            f"-isystem{rfl_dir}/include", f"-isystem{rfl_dir}/include/rfl/thirdparty",
            str(BENCH_SRC / f"{case}.cpp"), *map(str, codec_objs), str(rfl_lib),
            *common_link_flags(), "-o", str(binary),
        ], check=True)
        subprocess.run([str(binary)], check=True)
    return info


def main() -> None:
    global QT_DIR
    ap = argparse.ArgumentParser(description="Build Qt and production C8 controls and run both parity tests.")
    for name in ("qt", "src", "build", "rfl", "out"):
        ap.add_argument(f"--{name}", type=pathlib.Path, required=True)
    args = ap.parse_args()
    QT_DIR = args.qt.resolve()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    variant = {"src_dir": args.src.resolve(), "build_dir": args.build.resolve(),
               "rfl_dir": args.rfl.resolve()}
    manifest = {"orig": build_orig(out), "port": build_port_variant("port", variant, out)}
    (out / "build_manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")


if __name__ == "__main__":
    main()
