#!/usr/bin/env python3
"""Live isolated CLONE_NEWNET differential test for stale-rid retry across a
full resync followed by mutations AND removals before acknowledgement.

Specifically exercises Patch 2's lazy `syncBufIsFullSnapshot` materialization
(Case 3: ack rid_A -> rid=0 full resync -> mutate & remove torrents/categories/tags
BEFORE acking the full resync -> send OLD accepted rid_A!) and verifies both
raw sync delta parity AND identical full reconstructed client state (orig == port).
"""

from __future__ import annotations

import argparse
import copy
import json
import os
import pathlib
import time
from typing import Any

import requests

from qbt_harness import QbtInstance, make_synthetic_torrent

QT_LIB = os.environ.get("QBT_QT_LIB")
VOLATILE_TORRENT_KEYS = {"added_on", "last_activity", "time_active", "reannounce"}
VOLATILE_SERVER_KEYS = {"free_space_on_disk", "average_time_queue", "queued_io_jobs", "request_latency"}

def apply_maindata_to_state(state: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
    """Minimal exact client state reducer matching MainDataSyncStore semantics."""
    if payload.get("full_update"):
        state = {
            "server_state": {},
            "torrents": {},
            "categories": {},
            "tags": [],
            "trackers": {},
        }
    else:
        state = copy.deepcopy(state)

    if "server_state" in payload:
        state["server_state"].update(payload["server_state"])

    for k in payload.get("torrents_removed", []):
        state["torrents"].pop(k, None)
    for k, patch in payload.get("torrents", {}).items():
        if k in state["torrents"]:
            state["torrents"][k].update(patch)
        else:
            state["torrents"][k] = dict(patch)

    for k in payload.get("categories_removed", []):
        state["categories"].pop(k, None)
    for k, patch in payload.get("categories", {}).items():
        if k in state["categories"]:
            state["categories"][k].update(patch)
        else:
            state["categories"][k] = dict(patch)

    for t in payload.get("tags_removed", []):
        if t in state["tags"]:
            state["tags"].remove(t)
    for t in payload.get("tags", []):
        if t not in state["tags"]:
            state["tags"].append(t)

    for k in payload.get("trackers_removed", []):
        state["trackers"].pop(k, None)
    for k, vals in payload.get("trackers", {}).items():
        state["trackers"][k] = list(vals)

    return state


def normalize_state(state: dict[str, Any], port_root: pathlib.Path, orig_root: pathlib.Path) -> dict[str, Any]:
    """Strip volatile timestamps/free-space and normalize profile temp paths."""
    s = copy.deepcopy(state)
    for k in VOLATILE_SERVER_KEYS:
        s["server_state"].pop(k, None)
    for t in s["torrents"].values():
        for k in VOLATILE_TORRENT_KEYS:
            t.pop(k, None)
        for pk in ("save_path", "download_path", "content_path", "root_path"):
            if pk in t and isinstance(t[pk], str):
                t[pk] = t[pk].replace(str(orig_root), "<PROF>").replace(str(port_root), "<PROF>")
    for c in s["categories"].values():
        for pk in ("savePath", "download_path"):
            if pk in c and isinstance(c[pk], str):
                c[pk] = c[pk].replace(str(orig_root), "<PROF>").replace(str(port_root), "<PROF>")
    s["tags"] = sorted(s["tags"])
    for k in list(s["trackers"].keys()):
        s["trackers"][k] = sorted(s["trackers"][k])
    return s


def assert_states_equal(step: str, so: dict[str, Any], sp: dict[str, Any], po_dir: pathlib.Path, pp_dir: pathlib.Path) -> None:
    no = normalize_state(so, pp_dir, po_dir)
    np = normalize_state(sp, pp_dir, po_dir)
    if no != np:
        # Find exact first differing key
        for sec in ("server_state", "categories", "tags", "trackers", "torrents"):
            if no[sec] != np[sec]:
                raise AssertionError(
                    f"[{step}] Reconstructed state mismatch in {sec}:\n"
                    f"  orig={json.dumps(no[sec], sort_keys=True)[:600]}\n"
                    f"  port={json.dumps(np[sec], sort_keys=True)[:600]}"
                )
        raise AssertionError(f"[{step}] Reconstructed state mismatch")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=pathlib.Path)
    parser.add_argument("candidate", type=pathlib.Path)
    parser.add_argument("--out", type=pathlib.Path, required=True)
    args = parser.parse_args()
    orig_bin, port_bin, out_path = args.baseline, args.candidate, args.out

    if out_path and out_path.exists():
        raise SystemExit(f"Choose a fresh output path instead of {out_path}")
    torrents = [
        make_synthetic_torrent(
            name=f"stale-tor-{i}.bin",
            payload=(f"stale-payload-{i}-".encode() * 64),
            tracker_url=f"http://127.0.0.1:1/announce/{i % 2}",
            private=True,
        )
        for i in range(4)
    ]
    magnet_hash = "0123456789abcdef0123456789abcdef01234567"
    magnet_uri = f"magnet:?xt=urn:btih:{magnet_hash}&dn=nometa-stale-magnet"

    steps_log: list[dict[str, Any]] = []
    with QbtInstance(orig_bin, qt_lib_dir=QT_LIB) as orig, QbtInstance(port_bin, qt_lib_dir=QT_LIB) as port:
        so, sp = requests.Session(), requests.Session()
        bo, bp = orig.base_url, port.base_url

        # Setup initial categories, tags, and 4 stopped torrents on both
        for sess, base, dl in ((so, bo, orig.downloads_dir), (sp, bp, port.downloads_dir)):
            for c in ("cat-keep", "cat-drop"):
                assert sess.post(
                    f"{base}/api/v2/torrents/createCategory",
                    data={"category": c, "savePath": str(dl / c)},
                ).status_code == 200
            assert sess.post(f"{base}/api/v2/torrents/createTags", data={"tags": "tag-keep,tag-drop"}).status_code == 200
            for i, (tb, _th) in enumerate(torrents):
                assert sess.post(
                    f"{base}/api/v2/torrents/add",
                    files={"torrents": (f"t{i}.torrent", tb, "application/x-bittorrent")},
                    data={
                        "stopped": "true",
                        "category": "cat-keep" if i % 2 == 0 else "cat-drop",
                        "tags": "tag-keep" if i % 2 == 0 else "tag-drop",
                    },
                ).status_code == 200

        # Wait for both daemons to finish async torrent ingestion AND libtorrent
        # listen-socket startup (connection_status settles disconnected -> firewalled)
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            ro0 = so.get(f"{bo}/api/v2/sync/maindata", params={"rid": "0"}, timeout=10).json()
            rp0 = sp.get(f"{bp}/api/v2/sync/maindata", params={"rid": "0"}, timeout=10).json()
            if (
                len(ro0.get("torrents", {})) == 4
                and len(rp0.get("torrents", {})) == 4
                and ro0.get("server_state", {}).get("connection_status")
                == rp0.get("server_state", {}).get("connection_status")
                and ro0.get("server_state", {}).get("connection_status") != "disconnected"
            ):
                break
            time.sleep(0.15)
        # Note: polling rid=0 bumped rid identically on both instances.

        state_o: dict[str, Any] = {}
        state_p: dict[str, Any] = {}

        def sync(step: str, rid_param: int) -> tuple[dict[str, Any], dict[str, Any]]:
            nonlocal state_o, state_p
            ro = so.get(f"{bo}/api/v2/sync/maindata", params={"rid": str(rid_param)}, timeout=10)
            rp = sp.get(f"{bp}/api/v2/sync/maindata", params={"rid": str(rid_param)}, timeout=10)
            assert ro.status_code == rp.status_code == 200
            jo, jp = ro.json(), rp.json()
            assert jo["rid"] == jp["rid"], f"[{step}] rid mismatch: {jo['rid']} vs {jp['rid']}"
            assert jo.get("full_update") == jp.get("full_update"), (
                f"[{step}] full_update mismatch: {jo.get('full_update')} vs {jp.get('full_update')}"
            )
            state_o = apply_maindata_to_state(state_o, jo)
            state_p = apply_maindata_to_state(state_p, jp)
            assert_states_equal(step, state_o, state_p, orig.profile_dir, port.profile_dir)
            steps_log.append({
                "step": step,
                "req_rid": rid_param,
                "resp_rid": jo["rid"],
                "full_update": jo.get("full_update", False),
                "orig_keys": sorted(jo.keys()),
                "port_keys": sorted(jp.keys()),
                "torrents_in_state": len(state_o["torrents"]),
                "state_identical": True,
            })
            return jo, jp

        # 1. Initial full sync (rid=0 -> rid=1) and ack (rid=1 -> rid=2, sets acceptedID=1)
        j1o, _ = sync("initial_full", 0)
        rid1 = j1o["rid"]
        j2o, _ = sync("ack_initial_idle", rid1)
        rid2 = j2o["rid"]
        # Ack rid2 too so acceptedID = rid2 (and lastSentID = rid3)
        j3o, _ = sync("ack_second_idle", rid2)
        assert j3o == {"rid": j3o["rid"]}

        # 2. Trigger full resync (rid=0 -> rid=4, full_update=True).
        #    Note: acceptedID is STILL rid2! Client does NOT ack rid=4 yet.
        j4o, _ = sync("mid_full_resync_unacked", 0)
        assert j4o.get("full_update") is True
        rid_full = j4o["rid"]

        # 3. Perform mutations AND removals BEFORE acking rid_full:
        #    - change category on torrent 0
        #    - delete torrent 1 (removal!)
        #    - add a metadata-less magnet torrent (add with private: null/omitted!)
        #    - remove category cat-drop (removal!)
        #    - add tag-new and remove tag-drop (add + removal!)
        #    - change dl_limit (server_state mutation!)
        t0_hash = torrents[0][1]
        t1_hash = torrents[1][1]
        for sess, base in ((so, bo), (sp, bp)):
            assert sess.post(f"{base}/api/v2/torrents/setCategory", data={"hashes": t0_hash, "category": "cat-keep"}).status_code == 200
            assert sess.post(f"{base}/api/v2/torrents/delete", data={"hashes": t1_hash, "deleteFiles": "false"}).status_code == 200
            assert sess.post(f"{base}/api/v2/torrents/add", data={"urls": magnet_uri, "stopped": "true"}).status_code == 200
            assert sess.post(f"{base}/api/v2/torrents/removeCategories", data={"categories": "cat-drop"}).status_code == 200
            assert sess.post(f"{base}/api/v2/torrents/createTags", data={"tags": "tag-new"}).status_code == 200
            assert sess.post(f"{base}/api/v2/torrents/deleteTags", data={"tags": "tag-drop"}).status_code == 200
            assert sess.post(f"{base}/api/v2/app/setPreferences", data={"json": json.dumps({"dl_limit": 333333})}).status_code == 200

        time.sleep(0.5)

        # 4. CASE 3: Send OLD accepted rid2 (NOT rid_full!) after full_update + mutations & removals!
        #    Both orig and port must emit fullUpdate=False with materialized snapshot + mutations/removals,
        #    and client state reconstructed from rid2's state must match 100%!
        #    Save pre-step-2 state? Actually state_o/state_p currently reflect rid_full, which had the old snapshot;
        #    applying Case 3's delta (which carries removed items & updated items!) must converge identically!
        j5o, j5p = sync("case3_resend_old_accepted_rid_after_full_and_mutations", rid2)
        assert "full_update" not in j5o and "full_update" not in j5p
        assert t1_hash in j5o.get("torrents_removed", []) and t1_hash in j5p.get("torrents_removed", [])
        assert "cat-drop" in j5o.get("categories_removed", []) and "cat-drop" in j5p.get("categories_removed", [])
        assert "tag-drop" in j5o.get("tags_removed", []) and "tag-drop" in j5p.get("tags_removed", [])
        assert magnet_hash in j5o.get("torrents", {}) and magnet_hash in j5p.get("torrents", {})
        # Incremental add of metadata-less magnet must omit "private" on both!
        assert ("private" in j5o["torrents"][magnet_hash]) == ("private" in j5p["torrents"][magnet_hash])
        rid5 = j5o["rid"]

        # 5. Now perform ANOTHER mutation & removal BEFORE acking rid5, then send rid2 AGAIN (double unacked retry!)
        t2_hash = torrents[2][1]
        for sess, base in ((so, bo), (sp, bp)):
            assert sess.post(f"{base}/api/v2/torrents/delete", data={"hashes": t2_hash, "deleteFiles": "false"}).status_code == 200
            assert sess.post(f"{base}/api/v2/app/setPreferences", data={"json": json.dumps({"dl_limit": 444444})}).status_code == 200
        time.sleep(0.4)

        j6o, j6p = sync("double_unacked_retry_with_more_removals", rid2)
        assert "full_update" not in j6o and "full_update" not in j6p
        assert t2_hash in j6o.get("torrents_removed", []) and t2_hash in j6p.get("torrents_removed", [])
        rid6 = j6o["rid"]

        # 6. Ack rid6 -> idle, then trigger unknown stale rid=999999 -> full resync (checks private: null on magnet!)
        j7o, j7p = sync("ack_after_retries_idle", rid6)
        assert "torrents" not in j7o and "torrents" not in j7p
        j8o, j8p = sync("stale_unknown_rid_999999_full_resync", 999999)
        assert j8o.get("full_update") is True and j8p.get("full_update") is True
        assert j8o["torrents"][magnet_hash]["private"] is None
        assert j8p["torrents"][magnet_hash]["private"] is None

        # 7. Final ack after full resync -> clean idle
        j9o, j9p = sync("final_ack_idle", j8o["rid"])
        assert j9o == {"rid": j9o["rid"]} and j9p == {"rid": j9p["rid"]}

    iso = {"orig": orig.isolation_report, "port": port.isolation_report}
    assert iso["orig"].get("isolated") is True and iso["port"].get("isolated") is True
    assert not iso["orig"]["non_loopback_violations"] and not iso["port"]["non_loopback_violations"]
    report = {
        "orig_bin": str(orig_bin),
        "port_bin": str(port_bin),
        "all_steps_passed": True,
        "steps_count": len(steps_log),
        "steps": steps_log,
        "isolation": iso,
    }
    if out_path:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"ALL {len(steps_log)}/{len(steps_log)} LIVE STALE-RID RESYNC + MUTATION/REMOVAL PARITY STEPS PASSED (0 diffs, isolated)!")


if __name__ == "__main__":
    main()
