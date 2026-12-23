"""Public JSON API replays, with independent byte oracles and process rotation."""

import base64
import hashlib
import json
import statistics
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SIZES = (1, 2, 3, 32, 3072, 1048576)


def binary_payload():
    data = bytearray()
    for n in SIZES:
        raw = (bytes(range(256)) * ((n + 255) // 256))[:n]
        wire = b'"' + base64.b64encode(raw) + b'"'
        for part in (raw, wire):
            data += str(len(part)).encode() + b'\n' + part
    return bytes(data)


def rotations(labels, rounds):
    if not labels or rounds < 1:
        raise ValueError("Supply at least one variant and one round")
    block = [seq[i:] + seq[:i] for seq in (labels, labels[::-1]) for i in range(len(seq))]
    return block * ((rounds + len(block) - 1) // len(block))


def run_suite(args, variants, build_lib, compiler):
    if (getattr(args, "write_mode", "alloc") != "alloc" or args.allow_subset
            or args.allow_golden_diff or args.cross_lib):
        raise ValueError("Public replays require default write mode and exact output parity")
    labels = [label for label, _, _ in variants]
    if len(set(labels)) != len(labels) or any(kind != "reflect-cpp" for _, kind, _ in variants):
        raise ValueError("Use distinct labels for reflect-cpp checkouts")
    order = rotations(labels, args.rounds)
    if args.suite == "forum":
        forum = HERE.parent / "json-forum"
        sys.path.insert(0, str(forum))
        from fetch import SNAPSHOT, describe, encode, load

        snapshot = args.forum_snapshot or SNAPSHOT
        if not snapshot.is_file():
            raise SystemExit("Missing forum cache. Run python3 benchmarks/json-forum/fetch.py first.")
        threads = load(snapshot)
        meta = describe(threads, snapshot)
        payload = encode(threads)
        source = forum / "replay.cpp"
        cases = {"body": meta["messages"], "message": meta["messages"],
                 "thread": len(threads), "repeated": 1}
    else:
        meta = {"sizes": SIZES, "generator": "ascending bytes modulo 256"}
        payload = binary_payload()
        source = HERE / "base64_replay.cpp"
        cases = {f"{op}_{n}": 1 for n in SIZES for op in ("write", "read")}

    root = args.build_dir.expanduser().resolve() / "public-replay"
    builds, binaries = {}, {}
    for label, _, src in variants:
        # Keep each CMake cache bound to the same checkout, even if labels rotate.
        key = hashlib.sha256(str(src).encode()).hexdigest()[:16]
        folder = root / key
        lib, builds[label] = build_lib(
            label, src, folder, cxx=args.cxx, cc=args.cc, cxx_version=compiler,
            rebuild=args.rebuild, jobs=args.lib_jobs,
        )
        binaries[label] = folder / "replay"
        subprocess.run([
            args.cxx, "-O3", "-DNDEBUG", "-std=c++20", "-I", src / "include",
            "-I", folder / "include", "-I", src / "include/rfl/thirdparty",
            source, lib, "-o", binaries[label],
        ], check=True)

    pin = ["taskset", "-c", str(args.core)] if args.core >= 0 else []
    samples = {case: {label: [] for label in labels} for case in cases}
    counts = {}
    for row in order:
        for label in row:
            lines = subprocess.check_output(pin + [binaries[label]], input=payload).decode().splitlines()
            rows = [line.split() for line in lines]
            if [r[0] for r in rows] != list(cases):
                raise ValueError("Incomplete or unexpected workload set")
            for case, n, passes, size, ns in rows:
                units = [int(n), int(passes), int(size)]
                if (units[0] != cases[case] or min(units) <= 0 or int(ns) <= 0
                        or counts.setdefault(case, units) != units):
                    raise ValueError(f"Inconsistent workload: {case}")
                samples[case][label].append(int(ns))

    medians = {}
    for case, values in samples.items():
        n, passes, _ = counts[case]
        medians[case] = {k: statistics.median(v) / (n * passes) for k, v in values.items()}
        print(case, "ns/item", " ".join(f"{k}={v:.2f}" for k, v in medians[case].items()))
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        with args.out.open("x") as f:
            json.dump(dict(suite=args.suite, snapshot=meta, compiler=compiler, core=args.core,
                           build=builds, variants=labels, rounds=len(order), order=order,
                           count_passes_bytes=counts, elapsed_ns=samples, median_ns=medians,
                           golden_parity=True), f, indent=2)
    return 0
