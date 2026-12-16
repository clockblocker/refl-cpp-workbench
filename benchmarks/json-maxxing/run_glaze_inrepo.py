#!/usr/bin/env python3
"""
Separate benchmark command for Glaze's In-Repo JSON Performance Suite
(tests/json_performance/ + benchmarks/generic_benchmark.cpp) comparing
reflect-cpp variants and Glaze side-by-side.

Example:
  python3 benchmarks/json-maxxing/run_glaze_inrepo.py \
      --variants \
        V0_main=.work/reflect-cpp/wt-A \
        V1_uq=.work/reflect-cpp/wt-B \
        V_json_max=.work/reflect-cpp/wt-json-max \
        Glaze_strict=glaze:.work/repos/glaze \
        Glaze_default=glaze-default:.work/repos/glaze \
      --rounds 30 --core 0
"""

from __future__ import annotations

import os
import sys
from pathlib import Path


def main() -> int:
    here = Path(__file__).resolve().parent
    run_bench = here / "run_bench.py"
    argv = list(sys.argv[1:])

    if "--suite" not in argv:
        argv = ["--suite", "glaze-inrepo", *argv]
    if "--build-dir" not in argv:
        default_bdir = here.parents[1] / ".work" / "json-maxxing-glaze-build"
        argv = ["--build-dir", str(default_bdir), *argv]

    os.execv(sys.executable, [sys.executable, str(run_bench), *argv])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
