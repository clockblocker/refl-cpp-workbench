"""Validate paired receipts and make the GitHub/Pages artifacts without invoking a compiler."""
from __future__ import annotations

import json
import math
from pathlib import Path
from statistics import geometric_mean, median
from xml.etree import ElementTree as ET

from . import bssan

ADOPTERS = {
    "slang": ("slang-server", "LSP, RPC, config"),
    "fanuc": ("FANUC driver", "RMI packets"),
    "wolf": ("Wolf", "Config and API"),
    "moqx": ("moqx", "Config and schema"),
}
OFFICIAL = {"citm": "CITM catalog", "canada": "Canada", "licenses": "Licenses",
            "person": "Person", "record2": "2-field records", "record16": "16-field records"}


def _positive(value):
    if not math.isfinite(value) or value <= 0:
        raise ValueError(f"Invalid timing or ratio: {value}")
    return value


def summarize(meta, runs):
    """Use the main/other ratio *within* each paired run, even for reversed build order."""
    refs = meta["refs"]
    if (not runs or len(runs) != meta["repeats"] or set(refs) not in ({"main", "tip"}, {"main", "dual", "tip"})
            or len(set(refs.values())) != len(refs)):
        raise ValueError("Expected complete runs for two or three distinct revisions")
    expected = None
    samples = {}
    timings = {}
    for run in runs:
        if (sorted(run["variants"]) != sorted(refs) or not run["all_ok"] or not run["golden_parity"]
                or run["rounds"] != meta["rounds"] or run["write_mode"] != "alloc" or run["suite"] != "main"
                or run["host"] != runs[0]["host"]):
            raise ValueError("Incompatible, incomplete or unverified benchmark run")
        for name, revision in refs.items():
            build = run["build"][name]
            if build["lib"]["git_head"] != revision or build["lib"]["cached"]:
                raise ValueError(f"Wrong or cached library for {name}")
            for target in (*ADOPTERS, "official", "library"):
                seconds = build["lib"]["ninja_s"] if target == "library" else build["suite"]["tus"][target]["compile_s"]
                timings.setdefault(target, {}).setdefault(name, []).append(_positive(seconds))
        baseline_index = run["variants"].index("main")
        source = f"speedup_vs_v{baseline_index}"
        noise_key = f"iqr_ratio_v{baseline_index}_pct"
        names = set()
        for case in run["cases"]:
            key = case["name"]
            variants = case["variants"]
            if (not case["golden_match"] or set(variants) != set(refs)
                    or not all(v["ok"] for v in variants.values())
                    or any(v["golden"] != variants["main"]["golden"] for v in variants.values()) or key in names):
                raise ValueError(f"Unverified or duplicate workload: {key}")
            names.add(key)
            entry = samples.setdefault(key, {"consumer": case["consumer"], "ratios": [], "iqr": []})
            if entry["consumer"] != case["consumer"]:
                raise ValueError(f"Changed consumer for {key}")
            entry["ratios"].append(_positive(variants["tip"][source]))
            iqr = variants["tip"][noise_key]
            if not math.isfinite(iqr) or iqr < 0:
                raise ValueError(f"Invalid paired ratio IQR for {key}")
            entry["iqr"].append(iqr)
        if len(names) != 40 or (expected is not None and names != expected):
            raise ValueError("The pinned 40-workload suite changed between runs")
        expected = names
    cases = {k: median(v["ratios"]) for k, v in samples.items()}
    for key, count in {"slang": 8, "fanuc": 3, "wolf": 5, "moqx": 3, "official": 12}.items():
        if sum(x["consumer"] == key for x in samples.values()) != count:
            raise ValueError(f"Incomplete workload group: {key}")
    groups = {k: [name for name, row in samples.items() if row["consumer"] == k] for k in (*ADOPTERS, "official")}
    if set(groups["official"]) != {f"{k}_{d}" for k in OFFICIAL for d in ("read", "write")}:
        raise ValueError("Missing or unexpected reflect-cpp benchmark")
    return {
        "compile_range_s": {
            k: {v: [min(t), max(t)] for v, t in pair.items()} for k, pair in timings.items()
        },
        "metadata": meta, "host": runs[0]["host"],
        "compile_s": {k: {v: median(t) for v, t in pair.items()} for k, pair in timings.items()},
        "groups": groups, "speedup": {k: geometric_mean(cases[n] for n in group) for k, group in groups.items()},
        "case_speedup": cases,
        "paired_iqr_pct": {key: median(row["iqr"]) for key, row in samples.items()},
    }


def _revision_names(meta):
    before = meta.get("before_label") or meta.get("baseline_label", "main")
    after = meta.get("after_label") or ("without yyjson" if meta.get("native") else "tip")
    return before, after


class Chart:
    def __init__(self, data, dark, title, description, height):
        self.data = data
        palette = bssan.SVG_THEMES["dark" if dark else "light"]
        self.fg, self.mute = palette["fg"], palette["muted"]
        self.good, self.bad = palette["good"], palette["bad"]
        self.svg = ET.Element("svg", xmlns="http://www.w3.org/2000/svg", viewBox=f"0 0 960 {height}",
                              width="960", height=str(height), role="img", **{"aria-labelledby": "title desc"})
        meta = data["metadata"]
        before, after = _revision_names(meta)
        a, b = (meta["refs"][key][:8] for key in ("main", "tip"))
        ET.SubElement(self.svg, "title", id="title").text = title
        ET.SubElement(self.svg, "desc", id="desc").text = (
            f"{before} ({a}) → {after} ({b}). {description} "
            f"Clang -O3, {meta['repeats']} clean builds per revision, {meta['rounds']} paired rounds per build. "
            "Compile times are medians. Group speedups are geometric means.")
        self.rect(0, 0, 960, height, palette["panel"], 12)
        self.text(28, 38, title, 23, bold=True)
        comparison = f"{before.removeprefix('origin/')} → {after.removeprefix('origin/')}"
        self.text(932, 37, comparison if len(comparison) <= 36 else f"{a} → {b}", 16, palette["purple"], end=True)
        self.rect(28, 57, 904, 1, palette["line"])

    def rect(self, x, y, w, h, color, radius=0):
        ET.SubElement(self.svg, "rect", x=str(x), y=str(y), width=f"{w:.2f}", height=str(h), fill=color, rx=str(radius))

    def text(self, x, y, value, size=17, color=None, bold=False, end=False):
        attrs = {"font-family": "-apple-system, BlinkMacSystemFont, 'Segoe UI', Arial, sans-serif", "font-size": str(size),
                 "text-anchor": "end" if end else "start", "font-weight": "bold" if bold else "normal"}
        ET.SubElement(self.svg, "text", x=str(x), y=str(y), fill=color or self.fg, **attrs).text = value

    def time(self, key, x, y):
        times = self.data["compile_s"][key]
        delta = (times["tip"] / times["main"] - 1) * 100
        self.text(x + 62, y, f"{times['main']:.2f}", color=self.mute, end=True)
        self.text(x + 76, y, "→", color=self.mute)
        self.text(x + 170, y, f"{times['tip']:.2f} s", end=True)
        self.text(x + 278, y, f"{delta:+.1f}%".replace("-", "−"), color=self.bad if delta > 0 else self.fg, end=True)

    def rate(self, x, y, width, rate, maximum):
        color = self.good if rate >= 1 else self.bad
        self.rect(x, y - 10, (width - 78) * rate / maximum, 8, color, 3)
        self.text(x + width, y, f"{rate:.2f}×", bold=True, end=True)

    def heading(self, x, text):
        self.text(x, 87, text, 16, self.mute)

    def finish(self):
        return ET.tostring(self.svg, encoding="unicode") + "\n"


def downstream_svg(data, dark):
    details = " ".join(f"{name} ({detail}, {len(data['groups'][key])} cases)."
                       for key, (name, detail) in ADOPTERS.items())
    chart = Chart(data, dark, "JSON in downstream projects", details, 266)
    chart.heading(28, "Project")
    chart.heading(248, "Compile time per benchmark file")
    chart.heading(604, "Runtime speedup")
    maximum = max(1, *(data["speedup"][k] for k in ADOPTERS))
    for i, (key, (name, _)) in enumerate(ADOPTERS.items()):
        y = 124 + i * 38
        chart.text(28, y, name, 18)
        chart.time(key, 240, y)
        chart.rate(604, y, 328, data["speedup"][key], maximum)
    return chart.finish()


def library_svg(data, dark):
    chart = Chart(data, dark, "reflect-cpp",
                  "Clean static library build, benchmark compilation and 12 JSON read/write cases.", 318)
    chart.heading(28, "Compile time")
    for key, title, y in (("library", "Static library", 124), ("official", "JSON benchmarks", 195)):
        chart.text(28, y, title, 18)
        chart.time(key, 20, y + 28)
    overall = data["speedup"]["official"]
    chart.text(28, 289, f"{overall:.2f}×", 25, chart.good if overall >= 1 else chart.bad, True)
    chart.text(123, 288, "mean runtime speedup", 16)
    chart.heading(366, "Workload")
    chart.heading(548, "Read speedup")
    chart.heading(755, "Write speedup")
    maximum = max(1, *(data["case_speedup"][k] for k in data["groups"]["official"]))
    for i, (key, name) in enumerate(OFFICIAL.items()):
        y = 124 + i * 33
        chart.text(366, y, name)
        chart.rate(548, y, 177, data["case_speedup"][key + "_read"], maximum)
        chart.rate(755, y, 177, data["case_speedup"][key + "_write"], maximum)
    return chart.finish()


def render(out: Path, *, before_label=None, after_label=None):
    from bssan.grid_html import render_template_grid_html

    def load(name):
        return json.loads((out / f"{name}.json").read_text())

    meta = load("manifest")
    runs = [load(f"run-{i+1}") for i in range(meta["repeats"])]
    summary = summarize(meta, runs)
    main, tip = (meta["refs"][k][:8] for k in ("main", "tip"))
    graph = load("graph")
    traces = {key: load(f"trace-{key}") for key in ("main", "tip")}
    if not all(t.get("ok") and t.get("git_sha") == meta["refs"][k] for k, t in traces.items()):
        raise ValueError("Trace data do not match the two measured commits")
    if (graph["before_sha"], graph["after_sha"]) != (meta["refs"]["main"], meta["refs"]["tip"]):
        raise ValueError("Header graph does not match the two measured commits")
    # Derive both reports from the verified revisions, even for an older saved graph.
    before, after = _revision_names(meta)
    before, after = before_label or before, after_label or after
    labels = {"before_label": f"{before} {main}", "after_label": f"{after} {tip}"}
    grid = render_template_grid_html(traces["tip"], traces["main"], **labels, tu_label="reflect-cpp JSON benchmarks")
    site = out / "site"
    site.mkdir(exist_ok=True)
    if "dual" in meta["refs"]:
        from .json_impact_matrix import render_matrices
        render_matrices(out, meta, runs)
    (site / "grid.html").write_text(grid, encoding="utf-8")
    title = f"reflect-cpp · Header dependencies — {labels['before_label']} → {labels['after_label']}"
    graph_html = bssan.render_header_graph_html({**graph, **labels}, title=title)
    (site / "graph.html").write_text(graph_html, encoding="utf-8")
    chart_data = {**summary, "metadata": {**meta, "before_label": before, "after_label": after}}
    for theme in ("light", "dark"):
        for stem, render_svg in [("downstream", downstream_svg), ("reflect-cpp", library_svg)]:
            (site / f"{stem}-{theme}.svg").write_text(render_svg(chart_data, theme == "dark"), encoding="utf-8")
    (site / "measurements.json").write_text(json.dumps({**summary, "runs": runs}, indent=2) + "\n")
    print("Compile time in seconds, median [min, max]")
    for target, pair in summary["compile_s"].items():
        ranges = summary["compile_range_s"][target]
        print(f"{target:10}  " + "  ".join(
            f"{name} {pair[name]:.2f} [{rng[0]:.2f}, {rng[1]:.2f}]" for name, rng in ranges.items()
        ))
    for group, names in summary["groups"].items():
        worst = max(names, key=summary["paired_iqr_pct"].get)
        spread = summary["paired_iqr_pct"][worst]
        print(f"{group:10}  {len(names):2} cases  {summary['speedup'][group]:.2f}x  "
              f"largest paired IQR {spread:.1f}% ({worst})")
