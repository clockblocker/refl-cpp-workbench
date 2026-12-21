# refl-cpp-workbench

Cross-platform (Windows, Linux/WSL2, macOS) A/B regression, compile-time, and benchmark harness for [`munich-data-engineering/reflect-cpp`](https://github.com/munich-data-engineering/reflect-cpp) — works seamlessly with upstream commits/branches/PRs, forks, and local checkouts.

Instead of maintaining downstream forks of consumer projects, `refl-cpp-workbench` stays a thin orchestrator: **`corpus.toml`** pins upstream commits and resource profiles across 4 tiers, **`refl-wb`** injects `reflect-cpp` variants via standard CMake hooks (`FetchContent`, `CPM`, `vcpkg` overlay, `CMAKE_PREFIX_PATH`, `submodule_swap`), and per-run outputs land in the gitignored **`results/`** directory formatted for GitHub issues.

## Install & Usage

Requires Python 3.9+ (3.11+ recommended), `git`, `cmake` (>= 3.23, >= 3.28 for `slang-server`), `ninja` (recommended), and a C++20 compiler (`clang++`, `g++`, or MSVC). Zero Python dependencies. For GitHub publishing and queue commands (`tracked-bench --publish`, `queue sync`, `queue status`), install [`bgh`](https://github.com/clockblocker/better-gh) (`better-gh`, preferred; `gh` works as a fallback for most write paths).

```bash
# Editable install (exposes `refl-wb` on PATH; or invoke `python wb.py` directly)
# Add `--no-build-isolation` if offline with `setuptools` + `wheel` already installed
pip install -e .

# Check host CPUs/RAM/disk/compilers and see all commands + options
refl-wb doctor
refl-wb --help
refl-wb list
```

## JSON impact reports

Use `refl-wb json-impact` on Linux or WSL with Git, Clang, CMake, Ninja and
`taskset`. It exports the reflect-cpp commits, a [pinned benchmark
harness](https://github.com/clockblocker/refl-cpp-workbench/tree/602249adc60bdd250505367837bfa1d004a60a49/benchmarks/json-maxxing)
and pinned consumer headers into a temporary directory. Missing dependencies
are fetched on demand. Local edits in the source checkouts stay out of the run.

```bash
refl-wb fetch --tier 0 --refresh
refl-wb json-impact run origin/perf/json-zero-yyjson --vs origin/main \
  --before-label origin/main --after-label '#356 without yyjson' \
  --require-native --core 0 --out results/json-comparison

# Regenerate both themes and interactive reports without compiling again
refl-wb json-impact render results/json-comparison

# Add the revision that compiled both JSON engines (#353)
refl-wb json-impact run origin/perf/json-zero-yyjson --vs origin/main \
  --two-engines origin/perf/json-fast-error-and-micro \
  --before-label origin/main --after-label '#356 without yyjson' \
  --core 0 --out results/json-three
refl-wb json-impact render results/json-three
```

All refs must resolve in the workbench mirror or a local Git repository
supplied with `--repo`. Use a new output directory for each run. Omit
`--require-native` for candidates that still use yyjson. To run a short local
check, pass `--repeats 1 --rounds 3`.

The run saves revision labels for the overview charts and HTML reports.
The SVG descriptions and both HTML reports include the measured commit IDs.
Pass `--before-label` or `--after-label` to `render` to override a label for one export.

The `site/` subdirectory contains the files to publish. The CLI keeps them local.

| Output | What it measures |
| --- | --- |
| `downstream-{light,dark}.svg` | Compilation of one benchmark translation unit per project and JSON runtime on 19 cases from slang-server, FANUC, Wolf and moqx. The harness uses project headers and isolated fixtures, including standalone Wolf API types. The results apply to the isolated workloads. |
| `reflect-cpp-{light,dark}.svg` | Clean static library build, compile time for the JSON benchmark translation unit, and read/write speedups on six reflect-cpp datasets. |
| `grid.html` | Interactive bssan template costs for the JSON benchmark translation unit. |
| `graph.html` | Interactive bssan header dependencies for both revisions with the standard workbench C++20 exclusions. |
| `measurements.json` | Git revisions, input pins, compiler, host, per-run timings, verification hashes and chart values. |
| `40-workloads.md` with `--two-engines` | Three rows of speedups, serial compile times and object sizes across all eight benchmark files. |
| `compile_matrix_{wide,inrepo}` with `--two-engines` | Clang and GCC compile time, peak memory and object size for all three revisions. Each matrix includes JSON and dark and light SVGs. |

`--two-engines` requires `g++`, the `bssan` CLI and a tip without yyjson.
It rotates the order of the three revisions across builds. The opening charts
and interactive reports still compare the baseline and tip. The suite table
uses the median of each revision's per-build totals, excluding the library
build and link. The separate compiler matrices measure each translation unit
once per compiler and revision. Both use C++20 with GCC `-O2`. Clang uses
`-O2` for the nested and wide structs and `-O3` for the three JSON workloads.

By default, the harness runs three clean, single-core build pairs in alternating
order. Build times are medians. Library wall time comes from the Ninja log and
excludes CMake configuration. Benchmark files use C++20, Clang `-O3` and the
allocating JSON write API. Each build interleaves 30 rounds. A case's speedup
is the median of the paired baseline/candidate latency ratios, then the median
across builds. Each group uses the geometric mean of its case speedups. A
value above 1× means the candidate ran faster. A negative compile-time change
means it compiled faster. The command also prints the largest median
interquartile range of the paired speedups in each group. Check noisy cases
in the receipts before publishing a comparison.

The runner requires successful checks and matching harness hashes for all
40 cases before rendering. Some checks normalize results, including the Wolf
OpenAPI schema. The runtime charts exclude the generic-only Holoscan replay,
synthetic telemetry and Glaze examples. The timed benchmark file
`suite_official.cpp` also compiles the telemetry fixture. Keep the entire run
directory for offline regeneration, including the bssan inputs and logs.

## Common Presets

| Command | Typical Time | What It Runs | Defaults |
| :--- | :--- | :--- | :--- |
| **`refl-wb quick <candidate>`** | ~1–2 min | Tier 0 A/B (`synthetic`, `reflect-cpp-self`) — correctness, FNV-1a golden hash & quick compile/runtime sanity | `Release`, warm `ccache`, RAM-aware `-j` |
| **`refl-wb bench <candidate>`** | ~10–15 min | Strictly interleaved `N = 3` (`synthetic` runtime + surgical compiles + C++20 `control_noop` noise floor + `reflect-cpp-bench-json` runtime) | `Release`, `--no-ccache`, `N = 3` medians |
| **`refl-wb full <candidate>`** *(alias `battle`)* | ~30–60 min | Cold clean A/B across all platform-supported Tier 0–2 OSS consumers (`synthetic`, `reflect-cpp-self`, `reflect-cpp-bench-json`, `sqlgen`, `slang-server`, `fanuc-libs`, `moqx`, `wolf`) | `Release`, `--no-ccache`, `--clean`, RAM-aware `-j` |
| **`refl-wb tracked-bench [candidate]`** | ~15–60 min | Automated cold clean A/B + optional `N=3` interleaved surgical-TU/runtime runs with full provenance, build-dir cleanup between targets, per-consumer GitHub tracking issues, rollup comment, and `queue/` SSOT update + PR sync | `Release`, `--no-ccache`, `--clean-between-targets`, `--interleaved-runs 3`, local-only unless `--publish` |

```bash
# Fast sanity check against a local checkout, upstream PR, or branch
refl-wb quick /path/to/reflect-cpp
refl-wb quick pr/789 --baseline upstream/main
refl-wb quick https://github.com/munich-data-engineering/reflect-cpp/pull/789

# Publishable interleaved compile + runtime numbers
refl-wb bench my-branch --compiler clang++ --issue 14
refl-wb bench --variants A=upstream/main B=pr/789 --compiler clang++

# Full battle-test across all Tier 0-2 OSS consumers (add --parallel-targets for faster correctness/size sweeps)
refl-wb full my-branch --compiler clang++ --issue 14
refl-wb full my-branch --parallel-targets --dry-run

# Automated tracked A/B with per-consumer GitHub receipt issues & queue/PR sync
refl-wb tracked-bench origin/upstream-queue --dry-run
refl-wb tracked-bench origin/upstream-queue \
  --targets synthetic,reflect-cpp-self,sqlgen,fanuc-libs,slang-server \
  --interleaved-runs 3 --publish --summary-issue 34 --update-queue --sync-queue

# Benchmark a proposal without re-measuring baseline A (reuses strictly matching local receipts,
# checking both baseline & candidate sides of prior tracked-bench.json runs)
refl-wb tracked-bench my-proposal --base 3d33e7218ccaa35751be14d1d106578c7ebde399 \
  --reuse-baseline --jobs 4 --dry-run

# Pin explicit receipt file(s)/run dir(s), or fall back to GitHub consumer issue snapshots on a fresh clone
refl-wb tracked-bench my-proposal --base 3d33e7218ccaa35751be14d1d106578c7ebde399 \
  --baseline-receipt results/tracked-bench-20261206T052041Z-clangpp-Release --jobs 4
refl-wb tracked-bench my-proposal --base 3d33e7218ccaa35751be14d1d106578c7ebde399 \
  --reuse-baseline-from-github --jobs 4

# Replay publishing or queue updates from an existing completed run without rebuilding
refl-wb tracked-bench --from-results results/tracked-bench-<run-id> \
  --publish --summary-issue 34 --update-queue --sync-queue
```

**Supported variant specs** (usable for `--baseline`, `--candidate`, `--variants`, or `--rev`): local directory path, branch/tag/SHA (resolved across both configured `origin` and `upstream` remotes), `upstream/<branch>`, `pr/<N>` / `#<N>` (upstream PR), `fork#<N>`, `owner/repo#<N>`, `owner/repo@<ref>`, or a full GitHub PR / `tree` / `commit` URL.

Run `refl-wb <command> --help` for full flags and low-level commands (`fetch`, `run`, `ab`, `interleaved`).

## Corpus Tiers

| Tier | Target | Injection | Platforms | What It Stresses |
| :--- | :--- | :--- | :--- | :--- |
| **0** | `synthetic` | `direct_subdir` | Win / Linux / macOS | Compile-time scaling (32/64/128-field structs), `citm_catalog.json` throughput, FNV-1a golden hash, `.o`/binary size, C++20 `control_noop` noise floor |
| **0** | `reflect-cpp-self` | `self` | Win / Linux / macOS | Upstream `reflect-cpp` multi-format test suite + `REFLECTCPP_CHECK_HEADERS=ON` |
| **0** | `reflect-cpp-bench-json` | `direct_subdir` | Win / Linux / macOS | Upstream Google Benchmark JSON suite (`BM_person_*`, `BM_licenses_*`, `Record2`/`Record16`) |
| **1** | `sqlgen` | `vcpkg_overlay` / `CMAKE_PREFIX_PATH` | Win / Linux / macOS | Heavy template metaprogramming & reflection internals (SQLite3 backend, `ctest_jobs = 1`) |
| **1** | `slang-server` | `submodule_swap` | Win / Linux / macOS | Huge LSP JSON-RPC schema surface, optionals, variants, 561 Catch2 tests |
| **1** | `fanuc-libs` | `fetchcontent` (`REFLECT-CPP`) | Linux / macOS | Standalone `fanuc_libs/` (no ROS 2), `REFLECTCPP_YAML=ON`, static PIC C++20 |
| **2** | `moqx` | `cpm` (`reflectcpp`) | Linux / macOS | OpenMOQ relay, `REFLECTCPP_YAML=ON`, prebuilt `moxygen` |
| **2** | `wolf` | `fetchcontent` (`reflectcpp`) | Linux | `games-on-whales/wolf` TOML + `to_schema` + custom `Reflector`s + Catch2 offline `ctest` |
| **3** | `cuda-quantum` *(+ standalone canary)* | `fetchcontent` (`REFLECT-CPP`) | Linux | `REFLECTCPP_YAML=ON`, `REFLECTCPP_JSON=OFF`, hidden symbol visibility (`benchmarks/canaries/cuda_quantum_canary/`) |
| **3** | `holoscan-sdk` | `cpm` (`reflectcpp`) | Linux (Docker) | `rapids_cpm_find`, JSON-only, bundled `yyjson`/`ctre`/`enchantum` |

## Results Output & GitHub Issue Workflow

Outputs go to the gitignored **`results/`** directory (never committed to source control) in a uniform layout ready to post to GitHub issues:

```text
results/
  <kind>-<UTC-timestamp>-<compiler>-<build-type>/
    issue-comment.md   # GitHub-issue-ready Markdown (<= 65,536 chars)
    report.md          # Full Markdown report
    report.json        # Machine-readable JSON (schema_version: 1, kind, issue, meta, metrics)
    logs/              # Configure / build / ctest / benchmark stdout+stderr logs
```

```bash
# Preferred (better-gh); `gh issue comment` has the same syntax as a fallback
bgh issue comment <ISSUE_NUMBER> --body-file results/<run-dir>/issue-comment.md

# Check live GitHub status (CI, conflicts, merged-upstream PRs) of the upstream queue
refl-wb queue status --problems-only

# Run static PR diff, prod-only test, NOMINMAX/CUDA/CMake, description-truth & merge-tree audits
refl-wb queue validate --audit --pr 408
```

## Cross-Platform Qualification (`refl-wb qualify`)

Run `refl-wb qualify` on Linux, macOS, and Windows before filing upstream PRs or cutting a release. It auto-detects the host OS, installed compilers (Clang, GCC, support-floor Clang 14/15, AppleClang + Homebrew GCC, MSVC + Clang-CL, and `nvcc` if present), installed format libraries (YAML, XML, BSON, Cap'n Proto, CBOR, UBJSON, FlexBuffers, Avro, TOML, GTest), and platform-supported OSS consumers:

```bash
# Preview the resolved OS / compiler / format / consumer matrix without compiling
refl-wb qualify origin/queue/my-pr --vs origin/main --pr 408 --dry-run

# Fast pre-flight (~1-3 min): static audit + C++20/23 hostile-header torture (NOMINMAX, Qt,
# -fno-char8_t, -D__CUDACC__) + CMake/ABI DSO symbol-leak smoke + all-format queue-tests + per-PR .o delta
refl-wb qualify origin/queue/my-pr --vs origin/main --pr 408 --profile fast

# Standard (adds all-format upstream self-tests + Tier 0-1 OS consumers + CUDA-Q YAML canary)
refl-wb qualify origin/upstream-queue --profile standard

# Combine receipts collected across Linux, macOS, and Windows machines into one Markdown matrix
refl-wb qualify --merge results/qualify-*-linux-* results/qualify-*-macos-* results/qualify-*-windows-* -o results/qualify-matrix.md
```

## Methodology & Standalone Harnesses

- **Quiet-machine benchmarks (`refl-wb bench` / `interleaved`):** Strictly interleaved `A → B → ...` cycles (`N >= 3`), cold `--no-ccache` compiles, medians + min/max spread % alongside a C++20 no-op control TU, peak RSS, `.o`/binary sizes, and FNV-1a golden hash checks.
- **Dynamic resource scaling & `--parallel-targets`:** `-j` auto-scales from host CPUs and available RAM (`80%` safety budget) per target `ram_per_job_gib`. For correctness/size sweeps (`run`, `ab`, `quick`, `full`), `--parallel-targets` packs targets via an LPT 2D `(ram_gib, cpu_slots)` + exclusive lock scheduler (`target:<name>`, `vcpkg`) and marks wall timings as non-benchmark.
- **`benchmarks/oracle/`:** Differential oracle (`TableStructParser` vs `NamedTupleParser`) + custom `Reader`/`Writer` contract test + compile-fail probes.
- **`benchmarks/canaries/cuda_quantum_canary/`:** Standalone YAML-only (`REFLECTCPP_JSON=OFF`), `-fvisibility=hidden` DSO boundary canary.
- **`tests/`:** Unit test suite (`python3 -m unittest discover -s tests -v`).
