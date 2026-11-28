# refl-cpp-workbench

Cross-platform (Windows, Linux/WSL2, macOS) A/B regression, compile-time, and benchmark harness for [`clockblocker/reflect-cpp`](https://github.com/clockblocker/reflect-cpp).

Instead of merging `reflect-cpp` and downstream OSS projects into one monorepo (or maintaining 6 downstream forks), this workbench stays a thin orchestrator:

- **`corpus.toml`** pins upstream commits and build recipes across 4 tiers.
- **`wb.py`** creates isolated `git worktree` checkouts of `reflect-cpp` for **baseline (`A`)** and **candidate (`B`)**, injects each into every selected consumer via standard CMake hooks (`FetchContent`, `CPM`, `vcpkg` overlay port, `CMAKE_PREFIX_PATH`, or `submodule_swap`), runs builds + `ctest` + benchmarks, and writes an A/B diff report.
- **`.work/`** (gitignored) holds mirrors, worktrees, shared caches (`CPM_SOURCE_CACHE`, `vcpkg` binary cache, `ccache`/`sccache`), isolated per-variant build trees, and JSON/Markdown reports.

## Corpus Tiers

| Tier | Target | Injection | Platforms | What it stresses |
| :--- | :--- | :--- | :--- | :--- |
| **0** | `synthetic` | `direct_subdir` | Win / Linux / macOS | Zero-dep compile-time scaling, JSON golden output diff, runtime throughput, binary size |
| **0** | `reflect-cpp-self` | `self` | Win / Linux / macOS | Upstream `reflect-cpp` test suite |
| **1** | `sqlgen` | `vcpkg_overlay` / `CMAKE_PREFIX_PATH` | Win / Linux / macOS | Heavy template metaprogramming & reflection internals (SQLite3 backend) |
| **1** | `slang-server` | `submodule_swap` | Win / Linux / macOS | Huge LSP JSON-RPC schema surface, optionals, variants, Catch2 tests |
| **1** | `fanuc-libs` | `fetchcontent` (`REFLECT-CPP`) | Linux / macOS | Standalone `fanuc_libs/` (no ROS 2), `REFLECTCPP_YAML=ON`, static PIC C++20 |
| **2** | `moqx` | `cpm` (`reflectcpp`) | Linux / macOS | OpenMOQ relay, `REFLECTCPP_YAML=ON`, prebuilt `moxygen` |
| **3** | `cuda-quantum` | `fetchcontent` (`REFLECTCPP`) | Linux (Docker) | `REFLECTCPP_YAML=ON`, `REFLECTCPP_JSON=OFF`, hidden symbol visibility |
| **3** | `holoscan-sdk` | `cpm` (`reflectcpp`) | Linux (Docker) | `rapids_cpm_find`, JSON-only, bundled `yyjson`/`ctre`/`enchantum` |

## Quick Start

Requires Python 3.11+, `git`, `cmake` (>= 3.23, >= 3.28 for `slang-server`), `ninja` (recommended), and a C++20 compiler (`g++`, `clang++`, or MSVC).

```bash
# List targets and check detected host toolchain
python3 wb.py doctor
python3 wb.py list

# Fetch/sync reflect-cpp mirror + selected targets (no builds yet)
python3 wb.py fetch --tier 0
python3 wb.py fetch --target slang-server --target fanuc-libs

# Run A/B comparison between two git refs OR local paths of reflect-cpp
python3 wb.py ab \
  --baseline main \
  --candidate /path/to/your/reflect-cpp-rewrite \
  --tier 0 \
  --build-type Release

# Run Tier 1 OSS regression suite (use --no-ccache for clean compile-time timing)
python3 wb.py ab \
  --baseline 290bdb24b7d6 \
  --candidate my-rewrite-branch \
  --target synthetic --target slang-server --target fanuc-libs \
  --compiler clang++ \
  --no-ccache
```

### Useful Flags

- `--baseline <ref-or-path>` / `--candidate <ref-or-path>`: Accepts any git branch/tag/SHA in `clockblocker/reflect-cpp` **or** a local directory path (great for iterating on uncommitted edits!).
- `--compiler <name>`: e.g. `clang++`, `g++`, `cl`, or full path; paired automatically with matching C compiler.
- `--build-type Release|RelWithDebInfo|Debug` (default: `Release`).
- `--clean`: Wipe target build directories before configuring (recommended for clean compile-time A/B runs).
- `--no-ccache`: Disable `ccache`/`sccache` launcher so compile-time numbers reflect real compiler work.
- `--time-trace`: Pass `-ftime-trace` (Clang) or `/Bt+` (MSVC) to capture template instantiation timing traces.
- `--no-vcpkg`: For `sqlgen` / `reflect-cpp-self`, skip vcpkg and resolve dependencies from the host environment + pre-installed `reflect-cpp`.
- `--jobs N`: Parallel build jobs (defaults to CPU count).

## Reports

Every `wb.py ab` run writes:
- `.work/reports/<timestamp>/report.md` — human-readable Markdown A/B diff table
- `.work/reports/<timestamp>/report.json` — machine-readable timings, test counts, binary sizes, and benchmark metrics
- `.work/reports/<timestamp>/logs/` — full configure/build/test stdout+stderr logs for every `(target, variant)`
