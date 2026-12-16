"""Measure JSON workloads on pinned reflect-cpp trees. Never switch user checkouts."""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile

from . import bssan
from .env import ensure_citm_catalog

ROOT = Path(__file__).resolve().parents[1]
# This harness lives on the workbench benchmark branch, independently of the CLI.
HARNESS = "602249adc60bdd250505367837bfa1d004a60a49"
CITM_SHA256 = "a73e7a883f6ea8de113dff59702975e60119b4b58d451d518a929f31c92e2059"
SUITE = Path("benchmarks/json-maxxing")
# Directory, upstream repository, exact commit and headers needed by the harness.
SOURCES = {
    "slang-server": ("hudson-trading/slang-server", "1b413a4655877a55b3f8a450c23e4ba6c2bf4267", "include"),
    "fanuc-libs": ("FANUC-CORPORATION/fanuc_driver", "da5db3f611cdc9dffe687e056c4e79bea584bf5c", "fanuc_libs/rmi/include"),
    "moqx": ("openmoq/moqx", "60bab7f13925acbaf578670223e660d71e891547", "src/config"),
    "wolf": ("games-on-whales/wolf", "ac2461f68feda41fdc7a7c8e812b9ab4b80520b7", "src/moonlight-server"),
    "fanuc-libs/fanuc_libs/dependencies/yaml-cpp": ("jbeder/yaml-cpp", "2f86d13775d119edbb69af52e5f566fd65c6953b", "include"),
}


def _positive(value):
    n = int(value)
    if n < 1:
        raise argparse.ArgumentTypeError("must be positive")
    return n


def add_parser(sub, command):
    parser = sub.add_parser("json-impact", description="Measure two or three Git revisions or re-render a comparison.")
    actions = parser.add_subparsers(dest="action", required=True)
    run = actions.add_parser("run", help="Prepare pinned dependencies, build, measure and render")
    run.add_argument("tip", help="Candidate commit or ref in the local reflect-cpp repository")
    run.add_argument("--vs", default="origin/main", help="Baseline ref (default: origin/main)")
    run.add_argument("--two-engines", metavar="REF",
                     help="Add the fallback revision, a three-way suite table and Clang/GCC matrices. Requires a native tip.")
    run.add_argument("--repo", type=Path, help="Local reflect-cpp repository (defaults to the workbench mirror)")
    run.add_argument("--rounds", type=_positive, default=30, help="Paired runtime rounds per build")
    run.add_argument("--repeats", type=_positive, default=3, help="Clean builds per revision, rotating order")
    run.add_argument("--core", type=int, default=0, help="Linux CPU ID for the timed builds and runtime")
    run.add_argument("--out", type=Path, help="New results directory")
    run.add_argument("--require-native", action="store_true", help="Reject a candidate still referencing yyjson in the library")
    render = actions.add_parser("render", help="Regenerate SVGs and both HTML reports from saved data")
    render.add_argument("directory", type=Path, help="Results directory from a completed run")
    for action in (run, render):
        action.add_argument("--before-label", help="Baseline name for charts and HTML reports, e.g. origin/main")
        action.add_argument("--after-label", help="Candidate name for charts and HTML reports, e.g. '#356 without yyjson'")
    parser.set_defaults(func=command)


def _git(repo, *args):
    return subprocess.check_output(["git", "-C", repo, *args])


def _commit(repo, ref):
    return _git(repo, "rev-parse", "--verify", "--end-of-options", ref + "^{commit}").decode().strip()


def _archive(repo, sha, dest, *paths):
    dest.mkdir(parents=True, exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(_git(repo, "archive", sha, "--", *paths))) as archive:
        archive.extractall(dest, **({"filter": "data"} if hasattr(tarfile, "data_filter") else {}))


def _source(local, upstream, sha, cache):
    """Reuse existing objects, including pinned submodules. Never use dirty source files."""
    bare = cache / (upstream.replace("/", "-") + ".git")
    for repo in [local, bare]:
        if repo.exists() and not subprocess.call(
            ["git", "-C", repo, "cat-file", "-e", sha + "^{commit}"], stderr=subprocess.DEVNULL
        ):
            return repo
    bare.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", "--bare", bare], check=True)
    _git(bare, "fetch", "-q", "--depth=1", f"https://github.com/{upstream}.git", sha)
    return bare


def prepare(work, stage, repo, refs):
    cache = work / "caches/json-impact"
    harness = _source(ROOT, "clockblocker/refl-cpp-workbench", HARNESS, cache)
    _archive(harness, HARNESS, stage, SUITE, "targets/consumer-runtime/stubs")
    for folder, (project, sha, subtree) in SOURCES.items():
        local = _source(work / "repos" / folder, project, sha, cache)
        _archive(local, sha, stage / ".work/repos" / folder, subtree)
    citm = ensure_citm_catalog(work)
    if citm is None or hashlib.sha256(citm.read_bytes()).hexdigest() != CITM_SHA256:
        raise ValueError("Missing or unexpected CITM catalog. Check the dataset in the workbench cache.")
    data = stage / ".work/caches/datasets"
    data.mkdir(parents=True)
    shutil.copyfile(citm, data / citm.name)
    for name, sha in refs.items():
        bssan.export_git_ref_readonly(sha, repo, stage / name)


def measure(stage, out, refs, args, index):
    order = list(refs)
    offset = index % len(order)
    order = order[offset:] + order[:offset]
    print(f"Clean build {index + 1}/{args.repeats}, {' then '.join(order)}", flush=True)
    build = stage / f"build-{index}"
    receipt = stage / "run.json"
    cmd = ["taskset", "-c", str(args.core), sys.executable, stage / SUITE / "run_bench.py",
           "--variants", *(f"{name}={stage / name}" for name in order), "--rounds", str(args.rounds),
           "--core", str(args.core), "--compile-jobs", "1", "--lib-jobs", "1",
           "--build-dir", build, "--out", receipt]
    # The source trees are git archives. Never let the runner identify them with the enclosing repo.
    with (out / f"run-{index+1}.log").open("w") as log:
        subprocess.run(cmd, check=True, stdout=log, cwd=stage,
                       env={**os.environ, "GIT_CEILING_DIRECTORIES": str(stage)})
    run = json.loads(receipt.read_text())
    for name, sha in refs.items():
        details = run["build"][name]
        details.pop("source_dir")
        profile = bssan.analyze_ninja_log(build / ("lib_" + name))
        if details["lib"]["cached"] or profile["peak_concurrency"] != 1 or not profile["tu_count"]:
            raise ValueError(f"{name}: expected a clean serial Ninja build")
        # Ninja starts after CMake configuration. Keep the two times distinct.
        details["lib"].update(git_head=sha, ninja_s=profile["wall_ms"] / 1000)
    return run


def profile(stage, refs, out, baseline_label):
    from bssan.graph_html import build_graph_payload, extract_include_graph

    labels = [f"{baseline_label} {refs['main'][:8]}", f"tip {refs['tip'][:8]}"]
    graphs = []
    for name, label in zip(("main", "tip"), labels):
        print(f"Profiling {label} with bssan", flush=True)
        headers = stage / name / "include"
        thirdparty = headers / "rfl/thirdparty"
        trace = bssan.compile_and_trace_tu(
            stage / SUITE / "suite_official.cpp", opt="-O3", label_override="reflect-cpp JSON benchmarks",
            include_dirs=[stage / SUITE, headers, stage / "build-0" / ("lib_" + name) / "include", thirdparty],
            defines=["NDEBUG", "BENCH_WRITE_REUSE=0"], extra_flags=["-fPIC", "-fvisibility=hidden"],
            display_roots=[stage / name, stage], timeout_s=300, all_families=True,
        )
        if not trace["ok"]:
            raise ValueError(trace["error"])
        trace["git_sha"] = refs[name]
        (out / f"trace-{name}.json").write_text(json.dumps(trace).replace(str(stage) + "/", ""))
        graph = extract_include_graph(headers, include_dirs=[thirdparty], label=label,
                                      excludes=bssan.default_reflect_cpp_excludes("c++20"), jobs=3)
        graph["git_sha"] = refs[name]
        if graph["stats"]["preprocess_failures"]:
            raise ValueError(f"{name}: bssan failed to preprocess {graph['stats']['preprocess_failures']} headers")
        if not graph["nodes"] or not graph["edges"]:
            raise ValueError(f"Empty include graph for {name}")
        graphs.append(graph)
    graph = build_graph_payload(*graphs, before_label=labels[0], after_label=labels[1],
                                title="reflect-cpp · Header dependencies")
    (out / "graph.json").write_text(json.dumps(graph).replace(str(stage) + "/", ""))


def verify_native(repo, revision):
    match = subprocess.run(["git", "-C", repo, "grep", "-i", "-l", "yyjson", revision,
                            "--", "CMakeLists.txt", "src", "include"], capture_output=True)
    if match.returncode != 1:
        raise ValueError("Could not verify yyjson removal: " + (match.stdout + match.stderr).decode()[:600])


def run_comparison(args, work, results):
    for tool in ("git", "clang", "clang++", "cmake", "ninja", "taskset"):
        if not shutil.which(tool):
            raise ValueError("Required executable unavailable: " + tool)
    if not hasattr(os, "sched_getaffinity") or args.core not in os.sched_getaffinity(0):
        raise ValueError(f"CPU {args.core} is unavailable. Choose a permitted --core.")
    repo = args.repo or (work / "reflect-cpp/mirror.git")
    if not repo.is_dir():
        raise ValueError(f"No reflect-cpp repository at {repo}. Run refl-wb fetch --tier 0 or use --repo.")
    refs = {"main": _commit(repo, args.vs)}
    if args.two_engines:
        if not shutil.which("g++") or not shutil.which("bssan"):
            raise ValueError("The three-way compile matrices require g++ and bssan")
        refs["dual"] = _commit(repo, args.two_engines)
        for header in ("rfl/thirdparty/yyjson.h", "rfl/json/internal/DirectJsonReader.hpp"):
            if not _git(repo, "ls-tree", refs["dual"], "--", "include/" + header):
                raise ValueError(f"--two-engines revision is missing {header}")
    refs["tip"] = _commit(repo, args.tip)
    if len(set(refs.values())) != len(refs):
        raise ValueError("All refs must resolve to distinct commits")
    if args.require_native or args.two_engines:
        verify_native(repo, refs["tip"])
    out = (args.out or results / f"json-{refs['main'][:8]}-{refs['tip'][:8]}").resolve()
    print(f"Comparing {' → '.join(refs.values())} in {out}", flush=True)
    out.mkdir(parents=True, exist_ok=False)
    work.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=work, prefix="json-impact-") as tmp:
        stage = Path(tmp)
        prepare(work, stage, repo, refs)
        metadata = {
            "refs": refs,
            "native": args.require_native or bool(args.two_engines),
            "baseline_label": "main" if args.vs.split("/")[-1] == "main" else "base",
            "before_label": args.before_label,
            "after_label": args.after_label,
            "harness": HARNESS,
            "consumers": {p: rev for p, rev, _ in SOURCES.values()},
            "citm_sha256": CITM_SHA256,
            "rounds": args.rounds,
            "repeats": args.repeats,
            "library_build": "CMake Release, Ninja -j1, clean static library, no configure time",
            "suite_flags": "-std=c++20 -O3 -DNDEBUG -fPIC -fvisibility=hidden -DBENCH_WRITE_REUSE=0",
            "cpu": next((line.split(":", 1)[1].strip() for line in Path("/proc/cpuinfo").read_text().splitlines()
                         if line.startswith("model name")), "unknown"),
        }
        for i in range(args.repeats):
            run = measure(stage, out, refs, args, i)
            (out / f"run-{i+1}.json").write_text(json.dumps(run, indent=2) + "\n")
        (out / "manifest.json").write_text(json.dumps(metadata, indent=2) + "\n")
        profile(stage, refs, out, metadata["baseline_label"])
        if args.two_engines:
            from .json_impact_matrix import measure_matrices
            measure_matrices(repo, stage / SUITE, out, metadata, args.core)
    return out


def command(args, work, results):
    from .json_impact_report import render
    try:
        out = run_comparison(args, work, results) if args.action == "run" else args.directory
        render(out, before_label=args.before_label, after_label=args.after_label)
        print(f"Report files: {out / 'site'}")
        return 0
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        print(f"json-impact: {error}", file=sys.stderr)
        return 1
