# BSSan — C++ HeaderBS & Compile-Time Pitfall Sanitizer

Standalone, zero-dependency Python tool (stdlib only) built on Clang, `clang-tidy`, and LLVM binutils for auditing C++ header hygiene, transitive include bloat, template instantiation hotspots, LLVM backend codegen sinks, Peak RSS, and multi-variant compile-time regressions.

Designed to be self-contained for standalone spin-out and a future Rust port against a versioned CLI & JSON schema contract (`schema_version = 1`).

## Installation

```bash
pip install --no-build-isolation --no-deps -e ./bssan
```

## Subcommands

### 1. Default 3-Pass Scan (`bssan [scan] <repo_or_dir>`)
- **Pass 1 (`includes`)**: Preprocessed LOC, tokens, blast radius, banned heavy stdlib & SIMD intrinsic umbrella headers (`<immintrin.h>`, `<x86intrin.h>`, `<arm_neon.h>`, etc.) with transitive culprit chains, zero-extra-compile **Top-10 Include-DAG Cut-Edge / Dominator Ranking**, and `--flag-matrix default,-mavx2`.
- **Pass 2 (`hygiene`)**: Self-containment, double-include guard verification, cross-header guard collisions, `clang-tidy` header checks (with `-p/--cdb` compilation database support), and static HeaderBS pitfall detectors (`bssan:simd-intrinsics-in-header`, `bssan:bare-has-include`, `bssan:msvc-crt-unsafe`, `bssan:msvc-invoke-result`, `bssan:signed-char-ctype`, `bssan:stringstream-in-header`, `bssan:always-inline-large-fn`).
- **Pass 3 (`stats`)**: Dense 1-line-per-TU AST/template/CFG/ELF/Peak-RSS/`Parse / Inst / BE` summary, upgraded interval-stack `-ftime-trace`, compile presets (`--preset default|o3|avx2|asan-ubsan|glt-asan-ubsan`), `--timeout`, and 5 automated smells (`dual-path-instantiation`, `std-tuple-recursive-blowup`, `backend-dominated-codegen`, `max-cfg-cliff`, `lambda-pack-explosion`).
- **Content-addressed dep-hash cache**: Pass 1 & Pass 2 results are cached by default in `${BSSAN_CACHE_DIR:-${XDG_CACHE_HOME:-~/.cache}/bssan}/v1/` (cross-worktree root canonicalization + transitive dep validation + 4-slot LRU; Pass 3 is never cached). Pass `--no-cache` to bypass or `--cache-dir PATH` to override.
- Supports `-p / --cdb <build_dir_or_compile_commands.json>` and `--json -` (stdout).

```bash
bssan /path/to/cpp-repo -p build/ --flag-matrix default,-mavx2
bssan --root /path/to/cpp-repo --passes includes,hygiene --no-tidy --no-cache --json -
```

### 2. Whole-Build `.ninja_log` Analyzer & Gantt SVG (`bssan build <dir|.ninja_log>`)
- Fast (~10ms, zero-recompile) Ninja log v5/v6 parser selecting the latest build invocation (or `--all-runs`), classifying targets (`compile`, `pch`, `link`, `other`), and computing wall time, total/compile CPU, effective parallelism, exact peak concurrency, idle tail (`<=2` workers), latency percentiles (`p50`/`p90`/`p99`), slowest TUs, and per-directory/target CPU share.
- Renders a **Parallel Worker Swimlane Gantt + Top-10 Slowest TUs & Directory Share SVG** (`--svg`, `--theme dark|light|both`), including stacked Before/After timelines on a shared X-axis with `--vs <before_dir_or_ninja_log>`.

```bash
bssan build build/ --svg build-gantt.svg
bssan build build-after/ --vs build-before/ --svg build-diff.svg --theme both
```

### 3. Deep `-ftime-trace` & TU Profiler (`bssan trace <tu|trace.json|->`)
- Computes interval-stack **exclusive (self) time** and **non-recursive inclusive time** per `(event, family)` across `InstantiateClass`, `InstantiateFunction`, `EvaluateAsConstantExpr`, `EvaluateAsRValue`, and `EvaluateAsBooleanCondition`.
- Profiles LLVM backend `OptFunction` (batch-demangled specific symbols + top-250 family rollup), `RunPass`, `CodeGen Function`, and `Source` (`Parse / Inst / BE`).
- Supports stdin (`bssan trace -`), `-p/--cdb`, `--vs <before.json_or_ref>`, `--ladder` (`-O2` → `+ASan/UBSan` → `+gline+ASan/UBSan` → `+g+ASan/UBSan`), `--timeout`, and `--svg PATH --theme dark|light|both`.

```bash
bssan trace path/to/tu.cpp -p build/ --ladder
bssan trace - -I include < snippet.cpp
bssan trace after.json --vs before.json --svg trace-diff.svg --theme both
```

### 4. Single-TU Compile-Time & Peak-RSS Matrix (`bssan matrix`)
- Single-threaded (`-j1`) multi-variant × multi-compiler × multi-TU benchmark matrix with **fail-fast `-fsyntax-only` preflight** (`--no-preflight` escape hatch), **per-row atomic JSON checkpointing**, **`--merge EXISTING.json` + `--only v1,v2`**, and process-group `--timeout`.
- Exports git refs read-only via `git archive` (never mutates live worktrees).
- Supports built-in `--suite minimal,medium,wide64,wide128` (`--suite-kind generic` requires `--suite-header <hdr.hpp>`, or use `--tu [label=]path --suite none`, or `--suite-kind rfl`), optional `--with-glaze [PATH]`, Clang AST/trace `--stats`, `--markdown`, `--json`, and `--svg`.

```bash
bssan matrix --refs base=main,cand=HEAD --repo /path/to/repo --suite minimal,medium --suite-header mylib/api.hpp --json mat.json --svg matrix.svg
bssan matrix --refs base=main,cand=HEAD,proto=/tmp/p --only proto --suite minimal,medium --suite-header mylib/api.hpp --merge mat.json --json mat.json --svg matrix.svg
```

### 5. Multi-Snapshot Diff (`bssan diff a.json b.json [c.json ...]`)
- Compares 2..N saved `bssan` JSON snapshots across Pass 1 (PP LOC + banned culprit chains), Pass 2 (new & fixed findings), and Pass 3 (16 AST/ELF/mangled/RSS/FE/BE metrics + >2× `max-cfg-cliff` alert).
- Supports `--fail-on-regressions`, `--max-regression-pct`, `--labels`, `--headers`, `--top`, `--filter`, `--markdown`, `--json`, and `--svg` (Delta Tornado + Heavy Stdlib/SIMD Poison Scorecard).

```bash
bssan diff base.json cand.json --labels main,candidate --fail-on-regressions --svg diff.svg --theme both
```

### 6. In-Memory `#include` Drop Simulator (`bssan what-if-drop`)
- Strips matching `#include` directives **in-memory** (never edits disk), resolves relative includes canonically, and reports exact before/after PP LOC, token count, unique includes, and newly eliminated default & strict banned headers.

```bash
bssan what-if-drop /path/to/repo include/api.hpp --drop heavy.hpp --extra-flag=-mavx2
```

### 7. Quick Reference (`bssan guide`)
- Prints a concise command map and qualitative compile-time verification rules.

## JSON Schema Contract & Future Rust Port

Every subcommand JSON output includes:
- `"schema_version": 1`
- `"tool": "bssan"`
- `"subcommand": "scan" | "build" | "trace" | "matrix" | "diff" | "what-if-drop"`

All core logic lives strictly inside `bssan/src/bssan/` with zero imports from external packages or repository-specific harnesses. Process-group timeouts (`start_new_session` + `os.killpg`) guarantee zero orphaned compiler child processes.
