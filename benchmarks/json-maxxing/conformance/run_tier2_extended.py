#!/usr/bin/env python3
"""
Tier 2 Extended / Nightly JSON Conformance Dataset Fetcher & Runner (Issue #103).

Downloads external heavy oracle datasets on demand into `.work/conformance-cache/`
(never committed to git) and invokes `run_conformance.py --tier 2` (or fetches
only when `--fetch-only` is passed).

Datasets:
  - fxx              : nigeltao/parse-number-fxx-test-data (5.9M+ rows, ~280 MB)
  - yyjson_num       : ibireme/yyjson test/data/num/*.txt (23 files, ~2.35 MB)
  - nlohmann_unicode : nlohmann/json_test_data all_unicode{,_ascii}.json (~22 MB)
  - special_real     : offline deterministic ~410k boundary doubles (always built-in)
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path

CONFORMANCE_DIR = Path(__file__).resolve().parent
WORKBENCH_ROOT = CONFORMANCE_DIR.parents[2]


def resolve_work_dir() -> Path:
    local = WORKBENCH_ROOT / ".work"
    if local.exists():
        return local
    try:
        common = subprocess.check_output(
            ["git", "-C", str(WORKBENCH_ROOT), "rev-parse", "--git-common-dir"],
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
        cand = (WORKBENCH_ROOT / common).resolve().parent / ".work"
        if cand.exists():
            return cand
    except Exception:
        pass
    return local


def _run(cmd: list[str]) -> None:
    print("+", " ".join(cmd), flush=True)
    subprocess.run(cmd, check=True)


def fetch_fxx(cache_dir: Path) -> Path:
    dest = cache_dir / "parse-number-fxx-test-data"
    if (dest / "data").is_dir() and any((dest / "data").glob("*.txt")):
        print(f"[cache hit] fxx dataset: {dest / 'data'}")
        return dest
    if dest.exists():
        shutil.rmtree(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    _run([
        "git", "clone", "--depth", "1", "--filter=blob:none", "--sparse",
        "https://github.com/nigeltao/parse-number-fxx-test-data.git",
        str(dest),
    ])
    _run(["git", "-C", str(dest), "sparse-checkout", "set", "data"])
    return dest


def fetch_yyjson_num(cache_dir: Path) -> Path:
    dest = cache_dir / "yyjson-num"
    num_dir = dest / "test" / "data" / "num"
    if num_dir.is_dir() and any(num_dir.glob("*.txt")):
        print(f"[cache hit] yyjson num/*.txt: {num_dir}")
        return dest
    if dest.exists():
        shutil.rmtree(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    _run([
        "git", "clone", "--depth", "1", "--filter=blob:none", "--sparse",
        "https://github.com/ibireme/yyjson.git",
        str(dest),
    ])
    _run(["git", "-C", str(dest), "sparse-checkout", "set", "test/data/num"])
    return dest


def fetch_nlohmann_unicode(cache_dir: Path) -> Path:
    dest = cache_dir / "nlohmann-unicode"
    dest.mkdir(parents=True, exist_ok=True)
    base_url = (
        "https://raw.githubusercontent.com/nlohmann/json_test_data/master/"
        "json_nlohmann_tests"
    )
    for fname in ("all_unicode.json", "all_unicode_ascii.json"):
        target = dest / fname
        if target.is_file() and target.stat().st_size > 1_000_000:
            print(f"[cache hit] nlohmann {fname}: {target}")
            continue
        url = f"{base_url}/{fname}"
        print(f"[download] {url} -> {target}", flush=True)
        tmp = target.with_suffix(".json.tmp")
        urllib.request.urlretrieve(url, tmp)
        tmp.replace(target)
    return dest


def ensure_datasets(cache_dir: Path, datasets: list[str]) -> None:
    cache_dir.mkdir(parents=True, exist_ok=True)
    for ds in datasets:
        if ds == "fxx":
            fetch_fxx(cache_dir)
        elif ds == "yyjson_num":
            fetch_yyjson_num(cache_dir)
        elif ds == "nlohmann_unicode":
            fetch_nlohmann_unicode(cache_dir)
        elif ds == "special_real":
            pass
        else:
            raise ValueError(f"Unknown Tier 2 dataset: {ds}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Fetch and run Tier 2 extended JSON conformance oracle datasets."
    )
    parser.add_argument(
        "--reflect-cpp",
        type=Path,
        help="Path to reflect-cpp checkout (required unless --fetch-only).",
    )
    parser.add_argument(
        "--cache-dir",
        type=Path,
        default=resolve_work_dir() / "conformance-cache",
        help="On-demand dataset cache directory (default: .work/conformance-cache).",
    )
    parser.add_argument(
        "--datasets",
        default="fxx,yyjson_num,nlohmann_unicode,special_real",
        help="Comma-separated list of datasets to fetch/run.",
    )
    parser.add_argument(
        "--fetch-only",
        action="store_true",
        help="Only download datasets into cache without compiling/running.",
    )
    parser.add_argument(
        "--no-fetch",
        action="store_true",
        help="Do not download missing datasets (run offline with whatever is cached).",
    )
    parser.add_argument("--compiler", default="clang++", help="C++ compiler (clang++|g++).")
    parser.add_argument("--sanitizers", action="store_true", help="Enable ASan + UBSan.")
    parser.add_argument("--jobs", type=int, default=1, help="Build parallelism (default: 1).")
    parser.add_argument(
        "--max-fxx-rows",
        type=int,
        default=0,
        help="Optional cap on fxx rows (0 = all 5.9M+ rows).",
    )
    parser.add_argument("--out", type=Path, help="Optional JSON summary report path.")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args(argv)

    datasets = [d.strip() for d in args.datasets.split(",") if d.strip()]
    if not args.no_fetch:
        ensure_datasets(args.cache_dir, datasets)

    if args.fetch_only:
        print(f"Tier 2 datasets ready in {args.cache_dir}")
        return 0

    if not args.reflect_cpp:
        parser.error("--reflect-cpp is required unless --fetch-only is specified")

    cmd = [
        sys.executable,
        str(CONFORMANCE_DIR / "run_conformance.py"),
        "--reflect-cpp", str(args.reflect_cpp),
        "--tier", "2",
        "--compiler", args.compiler,
        "--jobs", str(args.jobs),
        "--cache-dir", str(args.cache_dir),
        "--no-fetch",
    ]
    if args.sanitizers:
        cmd.append("--sanitizers")
    if args.max_fxx_rows > 0:
        cmd.extend(["--max-fxx-rows", str(args.max_fxx_rows)])
    if args.out:
        cmd.extend(["--out", str(args.out)])
    if args.verbose:
        cmd.append("--verbose")

    return subprocess.run(cmd, check=False).returncode


if __name__ == "__main__":
    raise SystemExit(main())
