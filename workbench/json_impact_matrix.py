"""Clang/GCC compile matrices and the three-revision JSON suite table."""
from __future__ import annotations

import json
import math
from pathlib import Path
from statistics import geometric_mean, median
import subprocess

from . import bssan

IN_REPO = {"Discord": "rfl_discord.cpp", "Big mixed": "rfl_big_mixed.cpp", "Generic": "rfl_generic.cpp"}
SUITES = {"wide": ("medium", "wide64", "wide128"), "inrepo": tuple(IN_REPO)}
COMPILERS = {"wide": "clang++:-O2,g++:-O2", "inrepo": "clang++:-O3,g++:-O2"}


def labels(meta):
    # bssan abbreviates bar labels longer than nine characters.
    return {"main": meta["baseline_label"], "dual": "2 engines", "tip": "No yyjson"}


def measure_matrices(repo: Path, suite: Path, out: Path, meta, core: int):
    common = ["taskset", "-c", str(core), "bssan", "matrix", "--repo", repo, "--std", "c++20",
              "--timeout", "300", "--no-stats"]
    for key, label in labels(meta).items():
        common.extend(["--refs", f"{label}={meta['refs'][key]}"])
    for kind, sources in SUITES.items():
        print(f"Compiling {kind} matrix with Clang and GCC", flush=True)
        path = out / f"compile_matrix_{kind}.json"
        cmd = [*common, "--compilers", COMPILERS[kind], "--json", path]
        if kind == "wide":
            cmd.extend(["--suite-kind", "rfl", "--suite", ",".join(sources)])
        else:
            cmd.extend(["--suite", "none", "-I", suite])
            for name, file in IN_REPO.items():
                cmd.extend(["--tu", f"{name}={suite / 'inrepo' / file}"])
        log_path = path.with_suffix(".log")
        with log_path.open("w") as log:
            if subprocess.run(cmd, stdout=log, stderr=subprocess.STDOUT).returncode:
                raise ValueError(f"{kind} matrix failed. See {log_path}")
        report = json.loads(path.read_text())
        report["std"] = "c++20"
        report["compiler_versions"] = {
            tool: subprocess.check_output([tool, "--version"], text=True).splitlines()[0]
            for tool in ("clang++", "g++")
        }
        if kind == "inrepo":
            report["sources"] = {name: "inrepo/" + file for name, file in IN_REPO.items()}
        check_matrix(meta, kind, report)
        path.write_text(json.dumps(report, indent=2) + "\n")


def check_matrix(meta, kind, report):
    expected = [(label, meta["refs"][key]) for key, label in labels(meta).items()]
    variants = report["variants"]
    actual = [(v["label"], v["spec"]) for v in variants]
    compilers = COMPILERS[kind].split(",")
    if (actual != expected or any(not v["rev"] or not v["spec"].startswith(v["rev"]) for v in variants)
            or report["preflight_failed"] or report["compilers"] != compilers
            or tuple(report["tus"]) != SUITES[kind]):
        raise ValueError(f"{kind} matrix does not match the measured commits or workload")
    pending = {(label, cc, tu) for label, _ in expected for cc in compilers for tu in SUITES[kind]}
    for row in report["rows"]:
        cell = (row["variant"], row["compiler"], row["tu"])
        if (cell not in pending or not row["ok"] or
                any(not math.isfinite(row[k]) or row[k] <= 0 for k in ("wall_s", "rss_mb", "obj_bytes"))):
            raise ValueError(f"Bad or duplicate {kind} matrix cell {cell}")
        pending.remove(cell)
    if pending:
        raise ValueError(f"Missing {kind} matrix cells")


def suite_table(meta, runs):
    """Keep the per-case ratios paired even when main was built second or third."""
    names = {"main": meta["baseline_label"], "dual": "Two engines", "tip": "Without yyjson"}
    table = [f"| Revision | Speed vs `{names['main']}` | Suite compile time | Object files |",
             "| --- | ---: | ---: | ---: |"]
    for key, label in names.items():
        cases = {}
        times, sizes = [], []
        for run in runs:
            source = f"speedup_vs_v{run['variants'].index('main')}"
            for case in run["cases"]:
                ratio = case["variants"][key][source]
                if not math.isfinite(ratio) or ratio <= 0:
                    raise ValueError(f"Invalid speedup for {key} in {case['name']}")
                cases.setdefault(case["name"], []).append(ratio)
            tus = run["build"][key]["suite"]["tus"]
            if len(tus) != 8 or any(not math.isfinite(t[k]) or t[k] <= 0
                                    for t in tus.values() for k in ("obj_bytes", "compile_s")):
                raise ValueError(f"Expected eight compiled benchmark files for {key}")
            times.append(sum(t["compile_s"] for t in tus.values()))
            sizes.append(sum(t["obj_bytes"] for t in tus.values()))
        speed = geometric_mean(median(ratios) for ratios in cases.values())
        table.append(f"| {label} | {speed:.2f}× | {median(times):.1f} s | {median(sizes) / 2**20:.1f} MiB |")
    return "\n".join(table) + "\n"


def render_matrices(out: Path, meta, runs):
    from bssan.matrix import recompute_matrix_deltas

    table = suite_table(meta, runs)
    reports = {}
    for kind in SUITES:
        report = json.loads((out / f"compile_matrix_{kind}.json").read_text())
        check_matrix(meta, kind, report)
        recompute_matrix_deltas(report)
        reports[kind] = report
    site = out / "site"
    for kind, report in reports.items():
        stem = f"compile_matrix_{kind}"
        (site / f"{stem}.json").write_text(json.dumps(report, indent=2) + "\n")
        title = "Nested and wide structs" if kind == "wide" else "JSON workloads"
        for theme in ("light", "dark"):
            svg = bssan.render_matrix_svg(report, theme=theme)
            svg = svg.replace("BSSan Compile Matrix", title).replace("Peak RSS", "Peak memory")
            svg = svg.replace("Compile wall time", "Compile time").replace("Object size (.o)", "Object file size")
            (site / f"{stem}-{theme}.svg").write_text(svg, encoding="utf-8")
    (site / "40-workloads.md").write_text(table, encoding="utf-8")
    print(table)
