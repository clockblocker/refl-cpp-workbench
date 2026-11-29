# refl-cpp-workbench

Cross-platform (Windows, Linux/WSL2, macOS) A/B regression, compile-time, and benchmark harness for [`clockblocker/reflect-cpp`](https://github.com/clockblocker/reflect-cpp).

Instead of merging `reflect-cpp` and downstream OSS projects into one monorepo (or maintaining downstream forks), this workbench stays a thin orchestrator:

- **`corpus.toml`** pins upstream commits and build recipes across 4 tiers.
- **`wb.py`** creates isolated `git worktree` checkouts of `reflect-cpp` for each variant, injects each into selected consumers via standard CMake hooks (`FetchContent`, `CPM`, `vcpkg` overlay port, `CMAKE_PREFIX_PATH`, or `submodule_swap`), runs builds + `ctest` + benchmarks (including `N >= 3` strictly interleaved timing loops with control-TU noise floors), and emits issue-ready reports into the gitignored `results/` folder.
- **`benchmarks/`** provides zero-dep compile/runtime stress harnesses (`benchmarks/src/`), a `TableStructParser` vs `NamedTupleParser` differential oracle + custom backend contract test (`benchmarks/oracle/`), and a standalone `cuda-quantum` hidden-visibility YAML-only canary (`benchmarks/canaries/cuda_quantum_canary/`).
- **`.work/`** (gitignored) holds mirrors, worktrees, shared caches (`CPM_SOURCE_CACHE`, `vcpkg` binary cache, `ccache`/`sccache`), and isolated per-variant build trees.
- **`results/`** (gitignored) holds structured per-run outputs meant to be attached to related GitHub issues — never committed to source control.

## Corpus Tiers

| Tier | Target | Injection | Platforms | What it stresses |
| :--- | :--- | :--- | :--- | :--- |
| **0** | `synthetic` | `direct_subdir` | Win / Linux / macOS | Compile-time scaling (incl. 32/64/128-field wide structs), `citm_catalog.json` throughput, FNV-1a golden hash diff, `.o` & binary size |
| **0** | `reflect-cpp-self` | `self` | Win / Linux / macOS | Upstream `reflect-cpp` multi-format test suite + `REFLECTCPP_CHECK_HEADERS=ON` |
| **0** | `reflect-cpp-bench-json` | `direct_subdir` | Win / Linux / macOS | Upstream Google Benchmark JSON suite (`BM_person_*`, `BM_licenses_*`, `Record2`/`Record16`) |
| **1** | `sqlgen` | `vcpkg_overlay` / `CMAKE_PREFIX_PATH` | Win / Linux / macOS | Heavy template metaprogramming & reflection internals (SQLite3 backend, `ctest_jobs = 1`) |
| **1** | `slang-server` | `submodule_swap` | Win / Linux / macOS | Huge LSP JSON-RPC schema surface, optionals, variants, Catch2 tests |
| **1** | `fanuc-libs` | `fetchcontent` (`REFLECT-CPP`) | Linux / macOS | Standalone `fanuc_libs/` (no ROS 2), `REFLECTCPP_YAML=ON`, static PIC C++20 |
| **2** | `moqx` | `cpm` (`reflectcpp`) | Linux / macOS | OpenMOQ relay, `REFLECTCPP_YAML=ON`, prebuilt `moxygen` |
| **2** | `wolf` | `fetchcontent` (`reflectcpp`) | Linux | `games-on-whales/wolf` TOML + `to_schema` + custom `Reflector`s + Catch2 offline `ctest` |
| **3** | `cuda-quantum` *(+ standalone canary)* | `fetchcontent` (`REFLECT-CPP`) | Linux | `REFLECTCPP_YAML=ON`, `REFLECTCPP_JSON=OFF`, hidden symbol visibility (`benchmarks/canaries/cuda_quantum_canary/`) |
| **3** | `holoscan-sdk` | `cpm` (`reflectcpp`) | Linux (Docker) | `rapids_cpm_find`, JSON-only, bundled `yyjson`/`ctre`/`enchantum` |

## Common Presets (Recommended)

Three high-ROI preset commands cover the normal iteration-to-release workflow without memorizing long flag lists (all support `--baseline`, `--compiler`, `--build-type`, `--extra-target`, `--issue <N>`, and `--dry-run`):

| Command | Typical Time | What It Runs | Default Settings |
| :--- | :--- | :--- | :--- |
| **`wb.py quick <candidate>`** | ~1–2 min | Tier 0 A/B (`synthetic`, `reflect-cpp-self`) — fast correctness, FNV-1a golden hash & compile/runtime sanity between edits | `Release`, warm `ccache`, adaptive jobs |
| **`wb.py bench <candidate>`** | ~10–15 min | Strictly interleaved `N = 3` (`synthetic` runtime + surgical compiles `compile_stress_large`, `compile_stress_wide`, `citm_bench` + C++20 `control_noop` noise floor + `reflect-cpp-bench-json` runtime) | `Release`, cold (`--no-ccache`), `N = 3` medians |
| **`wb.py full <candidate>`** *(alias: `battle`)* | ~30–60 min | Full cold clean A/B across all platform-supported Tier 0–2 OSS consumers (`synthetic`, `reflect-cpp-self`, `reflect-cpp-bench-json`, `sqlgen`, `slang-server`, `fanuc-libs`, `moqx`, `wolf`) | `Release`, `--no-ccache`, `--clean`, adaptive jobs |

```bash
# 1. Fast sanity check between edits
python3 wb.py quick /path/to/local/reflect-cpp

# 2. Publishable interleaved compile + runtime signal (ready to post to issue #14)
python3 wb.py bench my-branch --compiler clang++ --issue 14

#    ...or compare 3+ variants in one interleaved sweep
python3 wb.py bench --variants A=main B=wave1 C=wave2 --repeats 5

# 3. Full battle-test across the real-world OSS corpus before opening a PR
python3 wb.py full my-branch --compiler clang++ --issue 14

#    ...or pack targets concurrently for a fast correctness/size-only sweep (timings flagged non-benchmark)
python3 wb.py full my-branch --parallel-targets --issue 14

# Preview any preset's resolved targets, host RAM/CPU plan, flags, and output path without building
python3 wb.py full my-branch --parallel-targets --dry-run
```

## Quick Start (Low-Level Commands)

Requires Python 3.11+, `git`, `cmake` (>= 3.23, >= 3.28 for `slang-server`), `ninja` (recommended), and a C++20 compiler (`g++`, `clang++`, or MSVC).

```bash
# List targets, presets, and check detected host toolchain
python3 wb.py doctor
python3 wb.py list

# Fetch/sync reflect-cpp mirror + selected targets (no builds yet)
python3 wb.py fetch --tier 0
python3 wb.py fetch --target slang-server --target fanuc-libs --target wolf

# Run single-variant build + test check
python3 wb.py run --rev main --tier 0 --build-type Release --issue 14

# Custom A/B comparison on specific targets
python3 wb.py ab \
  --baseline main \
  --candidate /path/to/your/reflect-cpp-branch \
  --target synthetic --target slang-server --target fanuc-libs \
  --compiler clang++ \
  --no-ccache \
  --issue 14

# Custom N >= 3 interleaved surgical TU or runtime sweep
python3 wb.py interleaved \
  --variant A=main \
  --variant B=my-branch \
  --target synthetic \
  --mode both \
  --tu synthetic:compile_stress_large.cpp \
  --control-tu synthetic:control_noop.cpp \
  --repeats 3 \
  --compiler clang++ \
  --no-ccache \
  --issue 14
```

### Useful Flags

- `--work-dir <path>`: Override `.work/` cache/build root.
- `--results-dir <path>`: Override gitignored `results/` output root.
- `--output-dir <path>`: Write a run directly into a specific directory.
- `--issue <num>`: Record the related GitHub issue in `report.json` and print the ready-to-run `gh issue comment` command.
- `--baseline <ref-or-path>` / `--candidate <ref-or-path>`: Accepts any git branch/tag/SHA in `clockblocker/reflect-cpp` **or** a local directory path.
- `--compiler <name>`: e.g. `clang++`, `g++`, `cl`, or full path; paired automatically with matching C compiler.
- `--build-type Release|RelWithDebInfo|Debug` (default: `Release`).
- `--clean`: Wipe target build directories before configuring.
- `--no-ccache`: Disable `ccache`/`sccache` launcher for clean compile-time timing.
- `--time-trace`: Pass `-ftime-trace` (Clang) or `/Bt+` (MSVC) to capture template instantiation timing traces.
- `--no-vcpkg`: Skip vcpkg and resolve dependencies from the host environment + pre-installed `reflect-cpp`.
- `--jobs N`: Override automatic dynamic RAM/CPU-aware per-target job sizing.
- `--parallel-targets`: On `run`, `ab`, `quick`, and `full`, pack multiple targets concurrently using the Longest-Processing-Time-First (LPT) 2D `(ram_gib, cpu_slots)` + exclusive lock scheduler (`target:<name>` + `vcpkg`). Ideal for fast correctness/size sweeps; intentionally unavailable on `bench`/`interleaved` and clearly marks wall timings as non-benchmark in the report.

## Results Output & GitHub Issue Workflow

Run results are written to the gitignored **`results/`** directory — they are **not** committed to source control; instead, they are formatted to attach directly to the related GitHub issue.

Every `wb.py run`, `wb.py ab`, and `wb.py interleaved` invocation writes the same layout:

```text
results/
  <kind>-<UTC-timestamp>-<compiler>-<build-type>/
    issue-comment.md   # GitHub-issue-ready Markdown (guaranteed <= 65,536 chars)
    report.md          # Full Markdown report
    report.json        # Machine-readable JSON (schema_version: 1, kind, issue, meta, metrics)
    logs/              # Full configure / build / ctest / benchmark stdout+stderr logs
```

Where `<kind>` is `quick`, `bench`, `full`, `run`, `ab`, or `interleaved`. Post a run directly to its GitHub issue with:

```bash
gh issue comment <ISSUE_NUMBER> --body-file results/<run-dir>/issue-comment.md
```

## Benchmark Methodology & Rigor

For publishable compile-time and runtime numbers, `wb.py interleaved` enforces:

1. **Strictly interleaved cycles (`A → B → C`, repeated `N >= 3`)** on a quiet, sequential host so thermal or background drift affects every variant equally.
2. **Medians + min/max spread %** reported alongside a **no-op control TU** (`--control-tu`) so host noise floors are visible.
3. **Cold builds (`--no-ccache`)** — surgical single-TU compiles always strip `ccache` automatically.
4. **Full metric capture**: wall time, peak RSS (`/usr/bin/time -v`), total/max `.o` sizes, linked binary sizes, and FNV-1a golden output hash verification.
5. **Adaptive per-target job caps** (`recommended_jobs` / `recommended_jobs_by_build_type` in `corpus.toml`) to stay safely within host RAM limits.

## Standalone Verification Harnesses

- **`benchmarks/oracle/`**: Differential oracle (`TableStructParser` vs `NamedTupleParser`) + custom `Reader`/`Writer` contract test + compile-fail probes.
- **`benchmarks/canaries/cuda_quantum_canary/`**: Standalone YAML-only (`REFLECTCPP_JSON=OFF`), `-fvisibility=hidden` DSO boundary canary.
- **`tests/`**: Harness unit tests (`python3 -m unittest discover -s tests -v`).
