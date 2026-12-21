#!/usr/bin/env python3
"""Separate real HTTP scale & balanced-order benchmark for qBittorrent binaries
(orig, C6, C7, and future C8+ iterations) under hardened CLONE_NEWNET isolation.

Guarantees:
- Never modifies frozen binaries, profiles, or existing receipts.
- Sequential single-process execution inside QbtInstance (CLONE_NEWNET loopback-only,
  MigrationVersion=12, continuous /proc/<pid> socket audit, 0 violations asserted).
- Counterbalanced mirrored Latin schedule across variants to remove order bias.
- Never subtracts HTTP medians from in-process measurements; reports real HTTP
  latency, payload bytes, live VmHWM Peak RSS, and exact torrent-scale coverage.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import pathlib
import statistics
import time
from typing import Any

import requests

from qbt_harness import QbtInstance, make_synthetic_torrent

QT_LIB = os.environ.get("QBT_QT_LIB")

def sha256_file(path: pathlib.Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def read_proc_rss_kb(pid: int) -> dict[str, int]:
    out: dict[str, int] = {}
    try:
        for line in pathlib.Path(f"/proc/{pid}/status").read_text(encoding="ascii").splitlines():
            if line.startswith(("VmHWM:", "VmRSS:")):
                k, rest = line.split(":", 1)
                out[k] = int(rest.strip().split()[0])
    except OSError:
        pass
    return out


def summarize_ms(times_ms: list[float]) -> dict[str, float]:
    s = sorted(times_ms)
    n = len(s)
    q1 = statistics.median(s[: n // 2]) if n >= 2 else s[0]
    q3 = statistics.median(s[(n + 1) // 2 :]) if n >= 2 else s[0]
    p95_idx = min(n - 1, int(0.95 * n))
    return {
        "n": n,
        "min_ms": round(s[0], 3),
        "median_ms": round(statistics.median(s), 3),
        "mean_ms": round(statistics.mean(s), 3),
        "iqr_ms": round(q3 - q1, 3),
        "p95_ms": round(s[p95_idx], 3),
        "max_ms": round(s[-1], 3),
    }


def make_balanced_schedule(variants: list[str], mirror_blocks: int) -> list[tuple[int, int, str]]:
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


def add_torrents_batched(
    sess: requests.Session,
    base: str,
    torrents: list[tuple[bytes, str]],
    start_idx: int,
    end_idx: int,
    batch_size: int = 100,
) -> None:
    """Upload synthetic stopped private torrents in grouped batches by (category, tag)."""
    # Group by (cat, tag) so each batch sets exact category & tag cleanly
    buckets: dict[tuple[int, int], list[tuple[int, bytes]]] = {}
    for i in range(start_idx, end_idx):
        buckets.setdefault((i % 5, i % 10), []).append((i, torrents[i][0]))

    for (cat_i, tag_i), items in buckets.items():
        for off in range(0, len(items), batch_size):
            chunk = items[off : off + batch_size]
            files = [
                ("torrents", (f"bench-{idx:04d}.torrent", tbytes, "application/x-bittorrent"))
                for idx, tbytes in chunk
            ]
            r = sess.post(
                f"{base}/api/v2/torrents/add",
                files=files,
                data={
                    "stopped": "true",
                    "category": f"cat-{cat_i}",
                    "tags": f"tag-{tag_i}",
                },
                timeout=60,
            )
            assert r.status_code == 200, f"add failed: {r.status_code} {r.text}"

    # Wait for all torrents up to end_idx to settle in stoppedDL
    deadline = time.monotonic() + max(15.0, (end_idx - start_idx) * 0.05)
    while time.monotonic() < deadline:
        info = sess.get(f"{base}/api/v2/torrents/info", timeout=60).json()
        if len(info) == end_idx and all(t["state"] == "stoppedDL" for t in info):
            return
        time.sleep(0.05)
    info = sess.get(f"{base}/api/v2/torrents/info", timeout=60).json()
    raise RuntimeError(
        f"Timed out waiting for {end_idx} torrents to settle (have {len(info)}, "
        f"stoppedDL={sum(1 for t in info if t['state'] == 'stoppedDL')})"
    )


def run_slot(
    slot_idx: int,
    block_idx: int,
    label: str,
    binary: pathlib.Path,
    torrents: list[tuple[bytes, str]],
    scales: list[int],
    quick: bool,
    skip_prefs: bool = False,
    skip_set_prefs: bool = False,
) -> dict[str, Any]:
    with QbtInstance(binary, qt_lib_dir=QT_LIB) as inst:
        sess = requests.Session()
        base = inst.base_url

        latencies: dict[str, dict[str, float]] = {}
        payload_bytes: dict[str, dict[str, int]] = {}
        settled_by_scale: dict[str, dict[str, Any]] = {}
        rss_by_stage: dict[str, dict[str, int]] = {}

        if not skip_prefs:
            # --- 1. GET /api/v2/app/preferences ---
            for _ in range(15):
                assert sess.get(f"{base}/api/v2/app/preferences").status_code == 200

            n_prefs = 40 if quick else 150
            t_prefs: list[float] = []
            s_prefs: list[int] = []
            base_prefs_obj: dict[str, Any] = {}
            for i in range(n_prefs):
                t0 = time.perf_counter()
                r = sess.get(f"{base}/api/v2/app/preferences")
                dt = (time.perf_counter() - t0) * 1000.0
                assert r.status_code == 200
                s_prefs.append(len(r.content))
                t_prefs.append(dt)
                if i == 0:
                    base_prefs_obj = r.json()
            latencies["get_preferences"] = summarize_ms(t_prefs)
            payload_bytes["get_preferences"] = {"min": min(s_prefs), "max": max(s_prefs)}

        if not skip_prefs and not skip_set_prefs:
            # --- 2. POST /api/v2/app/setPreferences (sparse_8, legacy_compat, full_240_roundtrip) ---
            n_set = 20 if quick else 60
            t_set_sparse: list[float] = []
            for i in range(n_set):
                patch = {
                    "dl_limit": 102400 + (i % 10) * 1024,
                    "up_limit": 51200 + (i % 10) * 1024,
                    "queueing_enabled": (i % 2 == 0),
                    "max_active_downloads": 3 + (i % 4),
                    "torrent_content_layout": "Subfolder" if i % 2 == 0 else "Original",
                    "encryption": i % 3,
                    "max_ratio_enabled": True,
                    "max_ratio": 1.5 + (i % 5) * 0.25,
                }
                t0 = time.perf_counter()
                r = sess.post(f"{base}/api/v2/app/setPreferences", data={"json": json.dumps(patch)})
                dt = (time.perf_counter() - t0) * 1000.0
                assert r.status_code == 200
                t_set_sparse.append(dt)
            latencies["set_preferences_sparse_8"] = summarize_ms(t_set_sparse)

            n_set_leg = 15 if quick else 40
            t_set_legacy: list[float] = []
            for i in range(n_set_leg):
                # Safe legacy-compat payload (never touches web_ui_port/address/auth/network isolation)
                patch = {
                    "dl_limit": str(204800 + (i % 10) * 1024),
                    "up_limit": 65536,
                    "encryption": 99,
                    "disk_io_type": 99,
                    "schedule_from_hour": -1,
                    "schedule_from_min": -1,
                    "torrent_content_layout": "BogusLegacyLayout",
                    "max_ratio": None,
                    "web_ui_api_key": "ignored-readonly",
                    "legacy_unknown_extra_key": 42,
                }
                t0 = time.perf_counter()
                r = sess.post(f"{base}/api/v2/app/setPreferences", data={"json": json.dumps(patch)})
                dt = (time.perf_counter() - t0) * 1000.0
                assert r.status_code == 200
                t_set_legacy.append(dt)
            latencies["set_preferences_legacy_compat"] = summarize_ms(t_set_legacy)

            # Full round-trip safe payload (all 240 keys from clean GET, keeping loopback & offline intact)
            safe_full = dict(base_prefs_obj)
            n_set_full = 10 if quick else 30
            t_set_full: list[float] = []
            for i in range(n_set_full):
                safe_full["dl_limit"] = 102400 + (i % 5) * 1024
                payload_str = json.dumps(safe_full)
                t0 = time.perf_counter()
                r = sess.post(f"{base}/api/v2/app/setPreferences", data={"json": payload_str})
                dt = (time.perf_counter() - t0) * 1000.0
                assert r.status_code == 200
                t_set_full.append(dt)
            latencies["set_preferences_full_roundtrip"] = summarize_ms(t_set_full)

            # Restore clean safe preferences before sync tests
            assert sess.post(f"{base}/api/v2/app/setPreferences", data={"json": json.dumps(base_prefs_obj)}).status_code == 200

        # Create 5 categories & 10 tags
        for c in range(5):
            assert sess.post(
                f"{base}/api/v2/torrents/createCategory",
                data={"category": f"cat-{c}", "savePath": str(inst.downloads_dir / f"cat-{c}")},
            ).status_code == 200
        assert sess.post(
            f"{base}/api/v2/torrents/createTags",
            data={"tags": ",".join(f"tag-{i}" for i in range(10))},
        ).status_code == 200

        # --- 3. Incremental scale progression for GET /api/v2/sync/maindata ---
        loaded = 0
        cur_cat = 0
        for scale in sorted(scales):
            t_add0 = time.monotonic()
            add_torrents_batched(sess, base, torrents, loaded, scale)
            add_elapsed = round(time.monotonic() - t_add0, 2)
            loaded = scale

            # Warmup sync full and record settled state right before timing
            warm = 3 if scale >= 500 else 10
            last_warm_j: dict[str, Any] = {}
            for _ in range(warm):
                r = sess.get(f"{base}/api/v2/sync/maindata", params={"rid": "0"}, timeout=60)
                assert r.status_code == 200
                last_warm_j = r.json()
            settled_by_scale[str(scale)] = {
                "torrents_count": len(last_warm_j.get("torrents", {})),
                "categories_count": len(last_warm_j.get("categories", {})),
                "tags_count": len(last_warm_j.get("tags", [])),
                "trackers_count": len(last_warm_j.get("trackers", {})),
                "connection_status": last_warm_j.get("server_state", {}).get("connection_status"),
                "all_stopped_dl": all(
                    t.get("state") == "stoppedDL" for t in last_warm_j.get("torrents", {}).values()
                ),
            }

            if scale >= 5000:
                n_full, n_idle, n_mut = (5, 20, 10) if quick else (12, 50, 20)
            elif scale >= 500:
                n_full, n_idle, n_mut = (8, 30, 15) if quick else (30, 80, 30)
            else:
                n_full, n_idle, n_mut = (20, 40, 20) if quick else (80, 100, 50)

            t_full: list[float] = []
            s_full: list[int] = []
            last_rid = 0
            for _ in range(n_full):
                t0 = time.perf_counter()
                r = sess.get(f"{base}/api/v2/sync/maindata", params={"rid": "0"}, timeout=60)
                dt = (time.perf_counter() - t0) * 1000.0
                assert r.status_code == 200
                s_full.append(len(r.content))
                j = r.json()
                assert j.get("full_update") is True
                assert len(j.get("torrents", {})) == scale
                last_rid = j["rid"]
                t_full.append(dt)

            t_idle: list[float] = []
            s_idle: list[int] = []
            for _ in range(n_idle):
                t0 = time.perf_counter()
                r = sess.get(f"{base}/api/v2/sync/maindata", params={"rid": str(last_rid)}, timeout=60)
                dt = (time.perf_counter() - t0) * 1000.0
                assert r.status_code == 200
                s_idle.append(len(r.content))
                j = r.json()
                assert "full_update" not in j
                last_rid = j["rid"]
                t_idle.append(dt)

            # Sparse mutation: synchronously toggle category on torrent 0 (fires torrentCategoryChanged)
            t_mut: list[float] = []
            s_mut: list[int] = []
            target_hash = torrents[0][1]
            for _ in range(n_mut):
                cur_cat = (cur_cat + 1) % 5
                new_cat = f"cat-{cur_cat}"
                assert sess.post(
                    f"{base}/api/v2/torrents/setCategory",
                    data={"hashes": target_hash, "category": new_cat},
                ).status_code == 200
                t0 = time.perf_counter()
                r = sess.get(f"{base}/api/v2/sync/maindata", params={"rid": str(last_rid)}, timeout=60)
                dt = (time.perf_counter() - t0) * 1000.0
                assert r.status_code == 200
                s_mut.append(len(r.content))
                j = r.json()
                assert "full_update" not in j
                assert target_hash in j.get("torrents", {}), f"Expected dirty torrent delta, got {j}"
                last_rid = j["rid"]
                t_mut.append(dt)

            latencies[f"sync_full_{scale}"] = summarize_ms(t_full)
            latencies[f"sync_idle_{scale}"] = summarize_ms(t_idle)
            latencies[f"sync_sparse_mut_{scale}"] = summarize_ms(t_mut)
            payload_bytes[f"sync_full_{scale}"] = {"min": min(s_full), "max": max(s_full), "add_s": add_elapsed}
            payload_bytes[f"sync_idle_{scale}"] = {"min": min(s_idle), "max": max(s_idle)}
            payload_bytes[f"sync_sparse_mut_{scale}"] = {"min": min(s_mut), "max": max(s_mut)}
            if inst.proc:
                rss_by_stage[f"after_{scale}"] = read_proc_rss_kb(inst.proc.pid)

    assert inst.isolation_report.get("isolated") is True
    assert len(inst.isolation_report.get("non_loopback_violations", [])) == 0
    return {
        "slot_index": slot_idx,
        "block_index": block_idx,
        "label": label,
        "binary": str(binary),
        "latencies": latencies,
        "payload_bytes": payload_bytes,
        "settled_state": settled_by_scale,
        "rss_kb_by_stage": rss_by_stage,
        "isolated": inst.isolation_report["isolated"],
        "samples_taken": inst.isolation_report["samples_taken"],
        "violations": len(inst.isolation_report["non_loopback_violations"]),
    }


def stats_of(xs: list[float]) -> dict[str, float]:
    s = sorted(xs)
    n = len(s)
    q1 = statistics.median(s[: n // 2]) if n >= 2 else s[0]
    q3 = statistics.median(s[(n + 1) // 2 :]) if n >= 2 else s[0]
    return {
        "n": n,
        "median": round(statistics.median(s), 3),
        "mean": round(statistics.mean(s), 3),
        "iqr": round(q3 - q1, 3),
        "min": round(s[0], 3),
        "max": round(s[-1], 3),
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--binary", action="append", required=True, help="label=/abs/path/to/qbittorrent-nox")
    ap.add_argument("--scales", default="1,50,500")
    ap.add_argument("--mirror-blocks", type=int, default=2)
    ap.add_argument("--quick", action="store_true")
    ap.add_argument("--skip-prefs", action="store_true")
    ap.add_argument("--skip-set-prefs", action="store_true")
    ap.add_argument("--out", type=pathlib.Path, required=True)
    args = ap.parse_args()
    if args.out.exists():
        ap.error(f"Choose a fresh output path instead of {args.out}")

    bins = {}
    for item in args.binary:
        label, path = item.split("=", 1)
        if not label or label in bins:
            ap.error("Give each binary a unique nonempty label")
        bins[label] = pathlib.Path(path).resolve()
    variants = list(bins)
    if args.mirror_blocks < 1:
        ap.error("mirror-blocks must be positive")
    scales = sorted(int(x) for x in args.scales.split(",") if x.strip())
    if not scales or scales[0] < 1 or len(scales) != len(set(scales)):
        ap.error("scales must be distinct positive integers")
    max_scale = max(scales)
    args.out.parent.mkdir(parents=True, exist_ok=True)

    print(f"Generating {max_scale} synthetic private torrents...", flush=True)
    torrents = [
        make_synthetic_torrent(
            name=f"bench-tor-{i:04d}.bin",
            payload=(f"bench-payload-{i:04d}-".encode() * 32),
            tracker_url=f"http://127.0.0.1:1/announce/{i % 5}",
            private=True,
        )
        for i in range(max_scale)
    ]

    bin_hashes = {v: {"path": str(bins[v]), "sha256": sha256_file(bins[v])} for v in variants}
    schedule = make_balanced_schedule(variants, args.mirror_blocks)

    t0 = time.monotonic()
    slots: list[dict[str, Any]] = []
    for slot_idx, block_idx, v in schedule:
        res = run_slot(
            slot_idx, block_idx, v, bins[v], torrents, scales, args.quick,
            skip_prefs=args.skip_prefs, skip_set_prefs=args.skip_set_prefs,
        )
        slots.append(res)
        lat = res["latencies"]
        smax = f"sync_full_{max_scale}"
        prefs_str = ""
        if "get_preferences" in lat:
            prefs_str += f"prefs={lat['get_preferences']['median_ms']:.3f}ms  "
        if "set_preferences_sparse_8" in lat:
            prefs_str += f"set8={lat['set_preferences_sparse_8']['median_ms']:.3f}ms  "
        print(
            f"  [slot {slot_idx:02d} b{block_idx} {v:4s}] "
            f"{prefs_str}"
            f"{smax}={lat[smax]['median_ms']:.3f}ms (p95={lat[smax]['p95_ms']:.3f}, "
            f"bytes={res['payload_bytes'][smax]['min']}, mut_bytes={res['payload_bytes'][f'sync_sparse_mut_{max_scale}']['min']})  "
            f"rss={res['rss_kb_by_stage'].get(f'after_{max_scale}', {}).get('VmHWM')}KiB",
            flush=True,
        )

    # Aggregate summary
    ep_names = list(slots[0]["latencies"].keys())
    summary: dict[str, Any] = {}
    for ep in ep_names:
        ep_row: dict[str, Any] = {}
        for v in variants:
            meds = [s["latencies"][ep]["median_ms"] for s in slots if s["label"] == v]
            p95s = [s["latencies"][ep]["p95_ms"] for s in slots if s["label"] == v]
            ep_row[v] = {
                "process_medians_ms": stats_of(meds),
                "process_p95s_ms": stats_of(p95s),
            }
            if ep in slots[0]["payload_bytes"]:
                sample = next(s["payload_bytes"][ep] for s in slots if s["label"] == v)
                ep_row[v]["payload_bytes"] = sample
        if "orig" in ep_row:
            o = ep_row["orig"]["process_medians_ms"]["median"]
            for v in variants:
                if v != "orig" and ep_row[v]["process_medians_ms"]["median"] > 0:
                    ep_row[v]["speedup_vs_orig"] = round(o / ep_row[v]["process_medians_ms"]["median"], 3)
        summary[ep] = ep_row

    # RSS summary
    rss_summary: dict[str, Any] = {}
    for stage in slots[0]["rss_kb_by_stage"]:
        rss_summary[stage] = {
            v: stats_of([float(s["rss_kb_by_stage"][stage]["VmHWM"]) for s in slots if s["label"] == v])
            for v in variants
        }

    report = {
        "elapsed_s": round(time.monotonic() - t0, 2),
        "variants": variants,
        "scales": scales,
        "schedule": [{"slot": s, "block": b, "variant": v} for s, b, v in schedule],
        "binaries": bin_hashes,
        "summary_ms": summary,
        "rss_vmhwm_kib": rss_summary,
        "slots": slots,
    }
    args.out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"\nWrote HTTP scale receipt -> {args.out} ({report['elapsed_s']}s)")


if __name__ == "__main__":
    main()
