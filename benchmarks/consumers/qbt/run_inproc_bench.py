#!/usr/bin/env python3
"""Run cross-variant semantic equality verification, counterbalanced/interleaved
in-process timing benchmarks, and separate heap allocation audits across
the Qt reference and port variants.

Guarantees:
- Timing runs use uninstrumented -O3 binaries (zero allocation hooks).
- Allocation audits run SEPARATELY using *_alloc binaries with glibc
  malloc/calloc/realloc/free interposition capturing BOTH Qt6Core and C++.
- Balanced mirrored blocks (e.g. A,B,C,C,B,A) balance execution order.
- Verifies semantic JSON equality & setPreferences decode digest equality
  across every variant before reporting numbers.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import pathlib
import statistics
import subprocess
import tempfile
import time
from typing import Any

def deep_semantic_diff(a: Any, b: Any, path: str = "$") -> tuple[list[str], list[str]]:
    """Return (real_diffs, numeric_format_exceptions).
    Follows RFC 8259: int -1 and float -1.0 are semantically equal numbers.
    """
    real: list[str] = []
    num_exc: list[str] = []

    if type(a) is bool or type(b) is bool:
        if type(a) is not type(b) or a != b:
            real.append(f"{path}: bool mismatch {a!r} vs {b!r}")
        return real, num_exc

    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        if a == b:
            if type(a) is not type(b):
                num_exc.append(f"{path}: {a!r} ({type(a).__name__}) vs {b!r} ({type(b).__name__})")
        else:
            real.append(f"{path}: numeric mismatch {a!r} vs {b!r}")
        return real, num_exc

    if type(a) is not type(b):
        real.append(f"{path}: type mismatch {type(a).__name__} vs {type(b).__name__}")
        return real, num_exc

    if isinstance(a, dict):
        ka, kb = set(a.keys()), set(b.keys())
        if ka != kb:
            if ka - kb:
                real.append(f"{path}: missing in b: {sorted(ka - kb)[:10]}")
            if kb - ka:
                real.append(f"{path}: extra in b: {sorted(kb - ka)[:10]}")
        for k in sorted(ka & kb):
            r, n = deep_semantic_diff(a[k], b[k], f"{path}.{k}")
            real.extend(r)
            num_exc.extend(n)
        return real, num_exc

    if isinstance(a, list):
        if len(a) != len(b):
            real.append(f"{path}: list len {len(a)} vs {len(b)}")
            return real, num_exc
        for i, (va, vb) in enumerate(zip(a, b)):
            r, n = deep_semantic_diff(va, vb, f"{path}[{i}]")
            real.extend(r)
            num_exc.extend(n)
        return real, num_exc

    if a != b:
        real.append(f"{path}: value mismatch {a!r} vs {b!r}")
    return real, num_exc


def verify_semantic_equality(
    variants: list[str],
    bin_dir: pathlib.Path,
    scales_str: str,
) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="qbt_inproc_verify_") as td:
        td_path = pathlib.Path(td)
        for v in variants:
            v_dump = td_path / v
            cmd = [
                str(bin_dir / f"bench_{v}"),
                "--quick",
                "--scales",
                scales_str,
                "--dump-dir",
                str(v_dump),
            ]
            subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL)

        ref = variants[0]
        ref_dir = td_path / ref
        files = sorted(p.name for p in ref_dir.iterdir() if p.is_file())
        if not files:
            raise ValueError("No payloads in the reference dump")
        report: dict[str, Any] = {
            "reference": ref,
            "variants_checked": variants,
            "files_checked": files,
            "all_passed": True,
            "comparisons": {},
        }

        for v in variants[1:]:
            v_dir = td_path / v
            if files != sorted(p.name for p in v_dir.iterdir() if p.is_file()):
                raise ValueError(f"{v} payload inventory differs from {ref}")
            comp: dict[str, Any] = {}
            for fname in files:
                raw_ref = (ref_dir / fname).read_text(encoding="utf-8")
                raw_v = (v_dir / fname).read_text(encoding="utf-8")
                obj_ref = json.loads(raw_ref)
                obj_v = json.loads(raw_v)

                if fname.endswith(".digest.json"):
                    ok = (
                        obj_ref["matched_count"] == obj_v["matched_count"]
                        and obj_ref["digest_hex"] == obj_v["digest_hex"]
                    )
                    comp[fname] = {
                        "semantic_equal": ok,
                        "ref": obj_ref,
                        "candidate": obj_v,
                    }
                    if not ok:
                        report["all_passed"] = False
                else:
                    real_diffs, num_exc = deep_semantic_diff(obj_ref, obj_v)
                    byte_identical = raw_ref == raw_v
                    # Check key order difference at top level
                    key_order_diff = (
                        isinstance(obj_ref, dict)
                        and isinstance(obj_v, dict)
                        and list(obj_ref.keys()) != list(obj_v.keys())
                    )
                    comp[fname] = {
                        "semantic_equal": len(real_diffs) == 0,
                        "byte_identical": byte_identical,
                        "ref_bytes": len(raw_ref.encode("utf-8")),
                        "candidate_bytes": len(raw_v.encode("utf-8")),
                        "top_level_key_order_differs": key_order_diff,
                        "numeric_int_vs_float_zero_fraction_count": len(num_exc),
                        "numeric_exceptions_sample": num_exc[:5],
                        "real_diffs": real_diffs[:10],
                    }
                    if real_diffs:
                        report["all_passed"] = False
            report["comparisons"][f"{ref}_vs_{v}"] = comp

        return report


def stats_of(xs: list[float]) -> dict[str, float]:
    s = sorted(xs)
    n = len(s)
    q1 = statistics.median(s[: n // 2]) if n >= 2 else s[0]
    q3 = statistics.median(s[(n + 1) // 2 :]) if n >= 2 else s[0]
    p95_idx = min(n - 1, int(0.95 * n))
    return {
        "n": n,
        "median": round(statistics.median(s), 3),
        "mean": round(statistics.mean(s), 3),
        "stdev": round(statistics.stdev(s), 3) if n > 1 else 0.0,
        "iqr": round(q3 - q1, 3),
        "p95": round(s[p95_idx], 3),
        "min": round(s[0], 3),
        "max": round(s[-1], 3),
    }


def make_balanced_schedule(variants: list[str], mirror_blocks: int) -> list[tuple[int, int, str]]:
    """Create balanced interleaved schedule.
    For 3 variants [A,B,C] with 3 mirror blocks (6 cycles):
      block 0: A, B, C | C, B, A
      block 1: B, C, A | A, C, B
      block 2: C, A, B | B, A, C
    Every variant appears equally often in every slot position (Latin square + mirror)!
    """
    k = len(variants)
    sched: list[tuple[int, int, str]] = []
    slot = 0
    for b in range(mirror_blocks):
        rot = variants[b % k :] + variants[: b % k]
        for v in rot:
            sched.append((slot, b, v))
            slot += 1
        for v in reversed(rot):
            sched.append((slot, b, v))
            slot += 1
    return sched


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--variants", default="orig,port")
    ap.add_argument("--bin-dir", type=pathlib.Path, required=True)
    ap.add_argument("--scales", default="1,50,500,5000")
    ap.add_argument("--mirror-blocks", type=int, default=3)
    ap.add_argument("--quick", action="store_true")
    ap.add_argument("--out", type=pathlib.Path, required=True)
    args = ap.parse_args()
    if args.out.exists():
        ap.error(f"Choose a fresh output path instead of {args.out}")

    variants = [x.strip() for x in args.variants.split(",") if x.strip()]
    if len(set(variants)) != len(variants) or len(variants) < 2 or not all(v.isidentifier() for v in variants):
        ap.error("Give two or more distinct variant identifiers")
    if args.mirror_blocks < 1 or any(int(n) < 1 for n in args.scales.split(",")):
        ap.error("mirror-blocks and scales must be positive")
    args.out.parent.mkdir(parents=True, exist_ok=True)

    binary_hashes = {
        file.name: hashlib.sha256(file.read_bytes()).hexdigest()
        for v in variants for file in (args.bin_dir / f"bench_{v}", args.bin_dir / f"bench_{v}_alloc")
    }
    t0 = time.monotonic()

    # 1. Cross-variant semantic equality verification
    print(f"[1/3] Verifying semantic payload & digest equality across {variants}...", flush=True)
    sem = verify_semantic_equality(variants, args.bin_dir, args.scales)
    if not sem["all_passed"]:
        print(json.dumps(sem, indent=2))
        raise SystemExit("SEMANTIC EQUALITY VERIFICATION FAILED!")
    print("  -> PASS: 0 real semantic diffs across all workloads & setPreferences digests!", flush=True)

    # 2. Balanced interleaved uninstrumented timing runs
    schedule = make_balanced_schedule(variants, args.mirror_blocks)
    print(
        f"[2/3] Running {len(schedule)} counterbalanced uninstrumented timing slots "
        f"({args.mirror_blocks} mirrored Latin blocks)...",
        flush=True,
    )
    timing_slots: list[dict[str, Any]] = []
    for slot_idx, block_idx, v in schedule:
        cmd = [str(args.bin_dir / f"bench_{v}"), "--scales", args.scales]
        if args.quick:
            cmd.append("--quick")
        res = subprocess.run(cmd, capture_output=True, text=True, check=True)
        parsed = json.loads(res.stdout)
        if parsed["variant"] != v or not parsed["workloads"]:
            raise ValueError(f"Unexpected timing output from {v}")
        parsed["slot_index"] = slot_idx
        parsed["block_index"] = block_idx
        timing_slots.append(parsed)
        # Brief progress line on key workloads
        wmap = {w["name"]: w for w in parsed["workloads"]}
        p_ns = wmap["prefs_read_prebuilt_tojson"]["median_ns"]
        s50_ns = wmap.get("sync_full_e2e_50", {}).get("median_ns", 0.0)
        s5000_ns = wmap.get("sync_full_e2e_5000", {}).get("median_ns", 0.0)
        print(
            f"  [slot {slot_idx:02d} b{block_idx} {v:4s}] "
            f"prefs_prebuilt={p_ns/1e3:.1f}us  sync50_e2e={s50_ns/1e3:.1f}us  sync5000_e2e={s5000_ns/1e6:.2f}ms",
            flush=True,
        )

    # 3. Separate allocation audit runs (*_alloc binaries)
    print(f"[3/3] Running separate heap allocation audit (*_alloc binaries) across {variants}...", flush=True)
    alloc_by_variant: dict[str, dict[str, Any]] = {}
    for v in variants:
        cmd = [str(args.bin_dir / f"bench_{v}_alloc"), "--scales", args.scales]
        res = subprocess.run(cmd, capture_output=True, text=True, check=True)
        parsed = json.loads(res.stdout)
        alloc_by_variant[v] = {w["name"]: w for w in parsed["workloads"]}

    # Aggregate timing stats per workload across processes (process medians + pooled blocks)
    workload_order: list[str] = []
    seen_w: set[str] = set()
    for slot in timing_slots:
        for w in slot["workloads"]:
            if w["name"] not in seen_w:
                seen_w.add(w["name"])
                workload_order.append(w["name"])

    summary: dict[str, Any] = {}
    for wname in workload_order:
        entry: dict[str, Any] = {"by_variant": {}}
        for v in variants:
            proc_meds: list[float] = []
            proc_p95s: list[float] = []
            pooled_blocks: list[float] = []
            payload_bytes = 0
            scale = 0
            category = ""
            checksums: set[str] = set()
            for slot in timing_slots:
                if slot["variant"] != v:
                    continue
                w = next((x for x in slot["workloads"] if x["name"] == wname), None)
                if w is None:
                    continue
                proc_meds.append(w["median_ns"])
                proc_p95s.append(w["p95_ns"])
                pooled_blocks.extend(w["per_block_ns"])
                payload_bytes = w["payload_bytes"]
                scale = w["scale"]
                category = w["category"]
                checksums.add(w["checksum_hex"])
            if not proc_meds:
                continue
            pstat = stats_of(proc_meds)
            bstat = stats_of(pooled_blocks)
            med_ns = pstat["median"]
            mb_s = (
                round((payload_bytes / (1024.0 * 1024.0)) / (med_ns * 1e-9), 2)
                if payload_bytes > 0 and med_ns > 0
                else 0.0
            )
            ns_per_item = round(med_ns / scale, 2) if scale > 0 else 0.0
            alloc_w = alloc_by_variant.get(v, {}).get(wname, {})
            entry["category"] = category
            entry["scale"] = scale
            entry["by_variant"][v] = {
                "payload_bytes": payload_bytes,
                "deterministic_checksum": len(checksums) == 1,
                "process_medians_ns": pstat,
                "process_p95s_ns": stats_of(proc_p95s),
                "pooled_blocks_ns": bstat,
                "median_mb_s": mb_s,
                "median_ns_per_item": ns_per_item,
                "counted_allocs": alloc_w.get("counted_allocs"),
                "alloc_notes": alloc_w.get("alloc_notes"),
            }
        # Compute speedups vs orig where present
        bv = entry["by_variant"]
        if "orig" in bv:
            o_ns = bv["orig"]["process_medians_ns"]["median"]
            for v in variants:
                if v != "orig" and v in bv and bv[v]["process_medians_ns"]["median"] > 0:
                    bv[v]["speedup_vs_orig"] = round(o_ns / bv[v]["process_medians_ns"]["median"], 3)
        summary[wname] = entry

    build_manifest_path = args.bin_dir / "build_manifest.json"
    build_manifest = (
        json.loads(build_manifest_path.read_text(encoding="utf-8"))
        if build_manifest_path.is_file()
        else {}
    )

    report = {
        "elapsed_s": round(time.monotonic() - t0, 2),
        "variants": variants,
        "scales": [int(x) for x in args.scales.split(",") if x.strip()],
        "schedule": [
            {"slot": s, "block": b, "variant": v} for s, b, v in schedule
        ],
        "methodology": {
            "timing": "Uninstrumented -O3 standalone binaries linked to exact production codec .o files (zero alloc hooks, steady_clock, FNV-1a anti-DCE blackhole).",
            "allocation_audit": "Separate *_alloc binaries using glibc __libc_malloc/__libc_calloc/__libc_realloc/__libc_free interposition capturing ALL dynamic heap allocations from Qt6Core, libstdc++, yyjson, and reflect-cpp on the benchmark thread.",
            "counted_vs_inferred": {
                "directly_counted": [
                    "alloc_calls, realloc_calls, free_calls_during_op, free_calls_after_destroy",
                    "total_requested_bytes, total_usable_bytes, peak_live_usable_bytes, result_live_usable_bytes",
                    "output payload_bytes and intermediate_requested_overhead_bytes (requested - payload)",
                ],
                "inferred_or_separate_decomposition": [
                    "For orig sync: QJsonDocument::toJson vs QVariantMap->QJsonObject conversion are directly measured as separate workloads.",
                    "For port codecs: std::string -> QByteArray copy overhead is directly observable as the 1x payload_bytes extra allocation inside serializePreferencesJson/serializeMainDataJson (and directly measurable when comparing QByteArray vs std::string codecs in C8+).",
                ],
            },
        },
        "build_manifest": build_manifest,
        "binary_sha256": binary_hashes,
        "semantic_verification": sem,
        "summary": summary,
        "raw_timing_slots": timing_slots,
    }

    args.out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"\nWrote receipt -> {args.out} ({report['elapsed_s']}s)\n")

    # Compact console table
    hdr = f"{'Workload':40s} | " + " | ".join(f"{v:>16s}" for v in variants)
    print(hdr)
    print("-" * len(hdr))
    for wname in workload_order:
        bv = summary[wname]["by_variant"]
        cols = []
        for v in variants:
            if v not in bv:
                cols.append(f"{'—':>16s}")
            else:
                ns = bv[v]["process_medians_ns"]["median"]
                al = bv[v]["counted_allocs"]
                ac = al["total_alloc_events"] if al else 0
                if ns >= 1e6:
                    tstr = f"{ns/1e6:.2f}ms/{ac}a"
                else:
                    tstr = f"{ns/1e3:.1f}us/{ac}a"
                cols.append(f"{tstr:>16s}")
        print(f"{wname:40s} | " + " | ".join(cols))


if __name__ == "__main__":
    main()
