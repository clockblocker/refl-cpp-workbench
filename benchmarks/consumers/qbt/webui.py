#!/usr/bin/env python3
"""Interleaved clean `qbt_webui` + `qbittorrent-nox` link benchmark (orig vs C7 vs C8)
using disposable Ninja replay directories in /tmp so frozen build-{orig,port-c7,port-c8}
directories and binaries remain 100% untouched (verified by pre/post SHA-256).

Scope:
- Replays EVERY `qbt_webui` compilation unit from each frozen build's `compile_commands.json`
  (21 TUs for orig, 24 TUs for C7 and C8), archives `libqbt_webui.a` with the exact
  `rules.ninja` `ar qc` + `ranlib` rule, and links `qbittorrent-nox` with the exact
  `build.ninja` `CXX_EXECUTABLE_LINKER__qbt_app_Release` flags/libraries (linking
  read-only against each frozen build's untouched `qbt_app` `.o`s and `libqbt_base.a`).
- Executes 3 Latin-balanced rounds at `-j 3` (each variant appears once in position 1, 2, 3),
  recording wall-clock, user/sys CPU, Peak RSS (`/usr/bin/time -v`), and `.ninja_log`
  summed compile/link durations, plus stripped-binary SHA-256 equivalence vs the frozen binary.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import pathlib
import re
import shlex
import shutil
import statistics
import subprocess
import tempfile
import time
from typing import Any

def sha256_file(p: pathlib.Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def stripped_sha256(p: pathlib.Path) -> tuple[str, int]:
    with tempfile.NamedTemporaryFile(prefix="qbt_strip_", delete=False) as tf:
        tmp = pathlib.Path(tf.name)
    try:
        shutil.copy2(p, tmp)
        subprocess.run(["strip", str(tmp)], check=True)
        return sha256_file(tmp), tmp.stat().st_size
    finally:
        tmp.unlink(missing_ok=True)


def parse_time_v(stderr_text: str) -> dict[str, float | int]:
    m_w = re.search(r"Elapsed \(wall clock\) time.*?: (\d+):(\d+\.\d+)", stderr_text)
    m_u = re.search(r"User time \(seconds\): (\d+\.\d+)", stderr_text)
    m_s = re.search(r"System time \(seconds\): (\d+\.\d+)", stderr_text)
    m_r = re.search(r"Maximum resident set size \(kbytes\): (\d+)", stderr_text)
    wall = int(m_w.group(1)) * 60 + float(m_w.group(2)) if m_w else 0.0
    user = float(m_u.group(1)) if m_u else 0.0
    sys_s = float(m_s.group(1)) if m_s else 0.0
    rss_kb = int(m_r.group(1)) if m_r else 0
    return {
        "wall_s": round(wall, 3),
        "user_s": round(user, 3),
        "sys_s": round(sys_s, 3),
        "cpu_s": round(user + sys_s, 3),
        "maxrss_kb": rss_kb,
        "maxrss_mb": round(rss_kb / 1024.0, 2),
    }


def parse_ninja_log(log_path: pathlib.Path) -> dict[str, Any]:
    compile_ms = 0
    link_ms = 0
    archive_ms = 0
    per_target: list[dict[str, Any]] = []
    for line in log_path.read_text(encoding="utf-8").splitlines():
        if not line or line.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) < 4:
            continue
        start_ms, end_ms, _, out = int(parts[0]), int(parts[1]), parts[2], parts[3]
        dur = max(0, end_ms - start_ms)
        per_target.append({"output": out, "start_ms": start_ms, "end_ms": end_ms, "dur_ms": dur})
        if out.endswith(".o"):
            compile_ms += dur
        elif out.endswith(".a"):
            archive_ms += dur
        else:
            link_ms += dur
    per_target.sort(key=lambda x: x["dur_ms"], reverse=True)
    return {
        "compile_elapsed_ms": compile_ms,
        "archive_ms": archive_ms,
        "link_ms": link_ms,
        "total_action_ms": compile_ms + archive_ms + link_ms,
        "top_5_actions": per_target[:5],
    }


def parse_link_spec(build_dir: pathlib.Path) -> dict[str, Any]:
    """Extract exact qbittorrent-nox link inputs, FLAGS, LINK_FLAGS, LINK_LIBRARIES from build.ninja."""
    lines = (build_dir / "build.ninja").read_text(encoding="utf-8").splitlines()
    for i, line in enumerate(lines):
        if line.startswith("build qbittorrent-nox: CXX_EXECUTABLE_LINKER__qbt_app_Release "):
            header = line[len("build qbittorrent-nox: CXX_EXECUTABLE_LINKER__qbt_app_Release ") :]
            explicit_part = header.split(" | ", 1)[0]
            app_objs = [
                str((build_dir / tok).resolve()) if not tok.startswith("/") else tok
                for tok in explicit_part.split()
                if tok
            ]
            props: dict[str, str] = {}
            j = i + 1
            while j < len(lines) and lines[j].startswith("  "):
                k, _, v = lines[j].strip().partition(" = ")
                props[k] = v
                j += 1
            return {"app_objs": app_objs, "props": props}
    raise RuntimeError(f"Could not locate qbittorrent-nox link rule in {build_dir / 'build.ninja'}")


def generate_disposable_ninja(variant: str, build_dir: pathlib.Path, work_dir: pathlib.Path) -> dict[str, Any]:
    """Generate a self-contained disposable build.ninja in work_dir replaying qbt_webui + link."""
    obj_dir = work_dir / "obj"
    obj_dir.mkdir(parents=True)

    cc = json.loads((build_dir / "compile_commands.json").read_text(encoding="utf-8"))
    webui_raw = [e for e in cc if "qbt_webui.dir/" in e["command"]]
    # Preserve build.ninja's exact libqbt_webui.a member order so linked binaries
    # are 100% bit-identical (unstripped AND stripped) to the frozen build!
    bn_text = (build_dir / "build.ninja").read_text(encoding="utf-8")
    m_ar = re.search(
        r"^build src/webui/libqbt_webui\.a: CXX_STATIC_LIBRARY_LINKER__qbt_webui_Release (.*?) \|\|",
        bn_text,
        re.M,
    )
    assert m_ar, f"Could not locate libqbt_webui.a rule in {build_dir / 'build.ninja'}"
    ninja_order = {obj: idx for idx, obj in enumerate(m_ar.group(1).split())}

    def obj_rel_key(entry: dict[str, Any]) -> int:
        out_p = pathlib.Path(entry["output"])
        rel = str(out_p.relative_to(build_dir)) if out_p.is_absolute() else entry["output"]
        if rel not in ninja_order:
            raise RuntimeError(f"Object {rel} missing from build.ninja libqbt_webui.a order")
        return ninja_order[rel]

    webui_entries = sorted(webui_raw, key=obj_rel_key)

    if not webui_entries or len(ninja_order) != len(webui_entries):
        raise ValueError("Incomplete WebUI compile database")
    link_spec = parse_link_spec(build_dir)
    props = link_spec["props"]

    # Rewrite LINK_LIBRARIES so relative paths resolve against frozen build_dir,
    # EXCEPT src/webui/libqbt_webui.a which points to our freshly built archive!
    new_archive = str(work_dir / "libqbt_webui.a")
    raw_libs = shlex.split(props.get("LINK_LIBRARIES", ""))
    resolved_libs: list[str] = []
    replaced_webui = False
    for tok in raw_libs:
        if tok == "src/webui/libqbt_webui.a":
            resolved_libs.append(new_archive)
            replaced_webui = True
        elif tok.startswith("-") or tok.startswith("/"):
            resolved_libs.append(tok)
        else:
            resolved_libs.append(str((build_dir / tok).resolve()))
    assert replaced_webui, f"Did not find src/webui/libqbt_webui.a in LINK_LIBRARIES for {variant}"

    def nesc(s: str) -> str:
        return s.replace("$", "$$")

    ninja_lines: list[str] = [
        "ninja_required_version = 1.5",
        "",
        "rule cxx_tu",
        "  command = $cmd",
        "  description = CXX $desc",
        "",
        "rule archive_webui",
        "  command = /usr/bin/cmake -E rm -f $out && /usr/bin/ar qc $out $in && /usr/bin/ranlib $out",
        "  description = AR $out",
        "",
        "rule link_nox",
        "  command = $cmd",
        "  description = LINK $out",
        "",
    ]

    out_objs: list[str] = []
    for idx, entry in enumerate(webui_entries):
        src_abs = entry["file"]
        src_name = pathlib.Path(src_abs).name
        obj_rel = f"obj/{idx:02d}_{src_name}.o"
        dep_rel = f"obj/{idx:02d}_{src_name}.d"
        obj_abs = str(work_dir / obj_rel)
        dep_abs = str(work_dir / dep_rel)
        toks = shlex.split(entry["command"])
        if toks.count("-o") != 1 or any(t.startswith(("-ftime-trace", "-MJ", "-save-temps", "@")) for t in toks):
            raise ValueError(f"Expected ordinary CMake compile with explicit -o for {src_name}")
        new_toks: list[str] = []
        i = 0
        while i < len(toks):
            t = toks[i]
            if t == "-o" and i + 1 < len(toks):
                new_toks.extend(["-o", obj_abs])
                i += 2
            elif t == "-MT" and i + 1 < len(toks):
                new_toks.extend(["-MT", obj_abs])
                i += 2
            elif t == "-MF" and i + 1 < len(toks):
                new_toks.extend(["-MF", dep_abs])
                i += 2
            else:
                new_toks.append(t)
                i += 1
        # Run compile from frozen build_dir cwd (read-only) so any relative -I paths resolve identically
        cmd_str = f"cd {shlex.quote(entry['directory'])} && " + " ".join(shlex.quote(x) for x in new_toks)
        out_objs.append(obj_rel)
        ninja_lines.append(f"build {obj_rel}: cxx_tu")
        ninja_lines.append(f"  cmd = {nesc(cmd_str)}")
        ninja_lines.append(f"  desc = {variant}:{src_name}")

    ninja_lines.append("")
    ninja_lines.append("build libqbt_webui.a: archive_webui " + " ".join(out_objs))

    link_flags = props.get("LINK_FLAGS", "")
    flags = props.get("FLAGS", "")
    link_path = props.get("LINK_PATH", "")
    out_bin = str(work_dir / "qbittorrent-nox")
    link_cmd_parts = ["/usr/bin/clang++"]
    if flags:
        link_cmd_parts.extend(shlex.split(flags))
    if link_flags:
        link_cmd_parts.extend(shlex.split(link_flags))
    link_cmd_parts.extend(link_spec["app_objs"])
    link_cmd_parts.extend(["-o", out_bin])
    if link_path:
        link_cmd_parts.extend(shlex.split(link_path))
    link_cmd_parts.extend(resolved_libs)
    link_cmd = " ".join(shlex.quote(x) for x in link_cmd_parts)

    ninja_lines.append("")
    ninja_lines.append("build qbittorrent-nox: link_nox libqbt_webui.a")
    ninja_lines.append(f"  cmd = {nesc(link_cmd)}")
    ninja_lines.append("")
    ninja_lines.append("default qbittorrent-nox")

    (work_dir / "build.ninja").write_text("\n".join(ninja_lines) + "\n", encoding="utf-8")
    return {"tu_count": len(webui_entries), "work_dir": str(work_dir)}


def stats_of(xs: list[float]) -> dict[str, float]:
    s = sorted(xs)
    return {
        "n": len(s),
        "min": round(s[0], 3),
        "median": round(statistics.median(s), 3),
        "mean": round(statistics.mean(s), 3),
        "max": round(s[-1], 3),
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--build", action="append", required=True, metavar="NAME=DIR")
    ap.add_argument("--rounds", type=int, default=3)
    ap.add_argument("--jobs", type=int, default=3)
    ap.add_argument("--out", type=pathlib.Path, required=True)
    args = ap.parse_args()
    if args.out.exists():
        ap.error(f"Choose a fresh output path instead of {args.out}")

    if args.rounds < 1 or args.jobs < 1 or not __debug__:
        ap.error("Use positive rounds/jobs and enable Python assertions")
    builds = {}
    for item in args.build:
        key, value = item.split("=", 1)
        if not key.isidentifier() or key in builds:
            ap.error("Use simple unique build labels")
        builds[key] = pathlib.Path(value).resolve()
    variants = list(builds)
    args.out.parent.mkdir(parents=True, exist_ok=True)

    # Record pre-run frozen binary hashes (full & stripped)
    pre_frozen: dict[str, dict[str, Any]] = {}
    for v in variants:
        b = builds[v] / "qbittorrent-nox"
        s_sha, s_sz = stripped_sha256(b)
        pre_frozen[v] = {
            "path": str(b),
            "unstripped_sha256": sha256_file(b),
            "unstripped_bytes": b.stat().st_size,
            "stripped_sha256": s_sha,
            "stripped_bytes": s_sz,
        }

    # Latin-balanced schedule across rounds (each variant appears once in pos 0, 1, 2 for 3 rounds)
    schedule: list[tuple[int, int, str]] = []
    slot = 0
    k = len(variants)
    for r in range(args.rounds):
        rot = variants[r % k :] + variants[: r % k]
        for v in rot:
            schedule.append((slot, r, v))
            slot += 1

    tmp_root = pathlib.Path(tempfile.mkdtemp(prefix="qbt_clean_webui_replay_"))
    runs: list[dict[str, Any]] = []
    t0 = time.monotonic()
    try:
        for slot_idx, round_idx, v in schedule:
            wdir = tmp_root / f"s{slot_idx:02d}_{v}"
            meta = generate_disposable_ninja(v, builds[v], wdir)
            res = subprocess.run(
                ["/usr/bin/time", "-v", "ninja", "-C", str(wdir), f"-j{args.jobs}", "qbittorrent-nox"],
                env={**os.environ, "LC_ALL": "C"},
                capture_output=True,
                text=True,
                check=True,
            )
            tinfo = parse_time_v(res.stderr)
            nlog = parse_ninja_log(wdir / ".ninja_log")
            rebuilt_bin = wdir / "qbittorrent-nox"
            r_sha = sha256_file(rebuilt_bin)
            r_strip_sha, r_strip_sz = stripped_sha256(rebuilt_bin)
            # Clean up disposable objects/binary right away to keep /tmp & / lean
            shutil.rmtree(wdir, ignore_errors=True)

            rec = {
                "slot": slot_idx,
                "round": round_idx,
                "variant": v,
                "tu_count": meta["tu_count"],
                "jobs": args.jobs,
                "time_v": tinfo,
                "ninja_log": nlog,
                "rebuilt_unstripped_sha256": r_sha,
                "rebuilt_stripped_sha256": r_strip_sha,
                "rebuilt_stripped_bytes": r_strip_sz,
                "matches_frozen_stripped_sha256": (r_strip_sha == pre_frozen[v]["stripped_sha256"]),
                "matches_frozen_unstripped_sha256": (r_sha == pre_frozen[v]["unstripped_sha256"]),
            }
            runs.append(rec)
            print(
                f"  [slot {slot_idx:02d} r{round_idx} {v:4s}] tus={meta['tu_count']} "
                f"wall={tinfo['wall_s']:.2f}s cpu={tinfo['cpu_s']:.2f}s rss={tinfo['maxrss_mb']:.1f}MB "
                f"ninja_compile={nlog['compile_elapsed_ms']/1000:.2f}s link={nlog['link_ms']/1000:.2f}s "
                f"stripped_match={rec['matches_frozen_stripped_sha256']}",
                flush=True,
            )
    finally:
        shutil.rmtree(tmp_root, ignore_errors=True)

    # Verify frozen binaries untouched post-run
    post_frozen_intact = True
    for v in variants:
        b = builds[v] / "qbittorrent-nox"
        if sha256_file(b) != pre_frozen[v]["unstripped_sha256"]:
            post_frozen_intact = False
    assert post_frozen_intact, "Frozen binary hash changed unexpectedly!"

    summary: dict[str, Any] = {}
    for v in variants:
        vruns = [r for r in runs if r["variant"] == v]
        summary[v] = {
            "tu_count": vruns[0]["tu_count"],
            "wall_s": stats_of([r["time_v"]["wall_s"] for r in vruns]),
            "cpu_s": stats_of([r["time_v"]["cpu_s"] for r in vruns]),
            "compile_elapsed_s": stats_of([r["ninja_log"]["compile_elapsed_ms"] / 1000.0 for r in vruns]),
            "link_s": stats_of([r["ninja_log"]["link_ms"] / 1000.0 for r in vruns]),
            "maxrss_mb": stats_of([r["time_v"]["maxrss_mb"] for r in vruns]),
            "all_stripped_hashes_match_frozen": all(r["matches_frozen_stripped_sha256"] for r in vruns),
        }

    report = {
        "elapsed_s": round(time.monotonic() - t0, 2),
        "scope": "Clean compile of all qbt_webui TUs + libqbt_webui.a archive + qbittorrent-nox link via disposable Ninja replay in /tmp (frozen build-{orig,port-c7,port-c8} untouched read-only; excludes non-webui qbt_base/qbt_app).",
        "jobs": args.jobs,
        "rounds": args.rounds,
        "variants": variants,
        "schedule": [{"slot": s, "round": r, "variant": v} for s, r, v in schedule],
        "frozen_binaries": pre_frozen,
        "frozen_binaries_untouched_post_run": post_frozen_intact,
        "summary": summary,
        "runs": runs,
    }
    args.out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    if not all(r["matches_frozen_stripped_sha256"] and r["matches_frozen_unstripped_sha256"] for r in runs):
        raise SystemExit(f"Binary mismatch, review {args.out} before interpreting timings")
    print(f"\nWrote interleaved clean qbt_webui+link receipt -> {args.out} ({report['elapsed_s']}s)")


if __name__ == "__main__":
    main()
