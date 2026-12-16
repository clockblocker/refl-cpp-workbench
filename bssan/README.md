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
- Profiles LLVM backend `OptFunction`, `RunPass`, `CodeGen Function`, and `Source`. Comparisons and grids group all recorded optimizer symbols after demangling.
- Supports stdin (`bssan trace -`), `-p/--cdb`, `--vs <before.json_or_ref>`, `--ladder` (`-O2` → `+ASan/UBSan` → `+gline+ASan/UBSan` → `+g+ASan/UBSan`), `--timeout`, and `--svg PATH --theme dark|light|both`.

```bash
bssan trace path/to/tu.cpp -p build/ --ladder
bssan trace - -I include < snippet.cpp
bssan trace after.json --vs before.json --svg trace-diff.svg --theme both
bssan trace after.json --vs before.json --grid-html grid.html
bssan trace after.json --vs before.json --json - | jq '.family_diffs.self[:5]'
bssan trace after.json --vs before.json --json - | jq '[.family_attribution[] | select(.optimizer.delta > 0)] | sort_by(-.optimizer.delta)[:5]'
bssan trace trace.json --json - | jq '[.family_attribution[] | select(.self and .optimizer)] | sort_by(-.self.after)[:5]'
```

**Reading a comparison.** Supply raw Clang `-ftime-trace` files or compile a TU
against two revisions. BSSan matches full family names and event kinds before
ranking. A family moving from rank 60 to 61 keeps its measured cost.
The terminal and Markdown tables show changes of at least 2 ms or 64 bytes,
up to eight per list. Use `--top` to show fewer.

The JSON `family_diffs` object records every change in cost or count, including
small changes. Its lists are `self`, `inclusive`, `optimizer`, and, when both
objects were inspected, `elf`. Each row includes the full family name, unit,
before and after values and counts, delta, and percentage. A missing measurement
leaves the delta and percentage null. Trace granularity can hide short events.
Check the event counts to distinguish repeated work from a slower individual
instantiation. MaxCFG measures Sema AST blocks, which can disappear during
constant evaluation. Check optimizer time and emitted symbols before drawing
conclusions about code generation.

**Cross-stage family attribution.** The terminal and Markdown reports link a
frontend family to LLVM `OptFunction` events and emitted ELF symbols. To see all
three stages, compile the TU against both revisions. For example, to find the
largest increases in emitted bytes and inspect the associated timings, run

```bash
bssan trace path/to/tu.cpp --repo . --target HEAD --vs HEAD~1 --json report.json
jq '[.family_attribution[] | select(.elf.delta > 0)] | sort_by(-.elf.delta)[:5]' report.json
```

`family_attribution` keeps all recorded families before the report applies
`--top`. The report interleaves the largest changes in each metric, with
increases first. It shows up to eight families and five related lambdas.
Each row includes the full `family`, frontend event `kind` (empty for
backend-only rows), `match`, `related_to`, and four independent measurements.

| Field | Total | Count |
| --- | --- | --- |
| `self` | Exclusive frontend ms | Recorded events |
| `inclusive` | Non-recursive inclusive ms | Recorded events, including nested instances |
| `optimizer` | LLVM optimization ms | OptFunction events, which may repeat for a symbol |
| `elf` | Defined symbol bytes | Symbols |

Each measurement preserves its source `family` and `unit`, totals (`before`,
`after`, `delta`), counts (`before_cnt`, `after_cnt`), and averages per count
(`before_avg`, `after_avg`, `avg_delta`). A missing stage or value is `null`.
Single runs leave the baseline and deltas null. Raw Clang traces lack an
object file, so they provide no ELF measurements.

An `exact` or `normalized` match indicates a name association. Return types
and parameter lists can differ across stages. Ambiguous candidates stay
separate and carry `ambiguous`. A family with no counterpart is `unmatched`.
A nested lambda can point to its enclosing frontend family through
`related_to` while keeping its own measurements. Inlining and outlining can
shift work between families. These associations alone cannot establish cause.

The standalone template grid opens in Tokyo Night. Use the sliders button below
the grid for trace details, view, ordering and theme. By default **Compare** shows shared
time in blue, decreases in green and increases in red. A tinted cell marks a family
recorded on only one side. Its tint grows stronger with the square's size under
**Area** or **Linear**. Trace limits can hide events, so the grid leaves missing times and deltas null.
**Before** and **After** keep the same positions and scale. **Cost** ranks by the
larger time. **Change** ranks by absolute difference and puts unmatched families last.
Press `/` to find a family or click a square to pin its measurements.

On wide screens, use the icons beside the sliders to switch between one combined
grid and **Before** and **After** side by side. Both grids share the same scale,
positions, hover and selection. Each square shows its own run's cost. A blank
position opposite a tinted cell means that run didn't report the family.
Narrowing the window hides the toggle and returns to one grid until there's room again.

**LLVM** shows optimizer time per symbol family. **ELF** shows the sizes of
defined symbols in bytes. These buttons appear when the data is available.
Raw Clang traces lack object files, so use a TU with `--target` and `--vs` for
an ELF comparison. With no selection the ELF header shows object file size,
which also includes metadata and other sections.

The stacked bars sum the visible families using the selected metric.
Colors follow the grid legend. Muted segments show time reported on just one
side. The difference above the bars is
After minus Before. Inclusive times can overlap, so use the grid header for
whole-file compile time. The larger total sets the bar scale. Both grid views
use the largest family cost in either trace, even when it falls outside the grid.

Hover a square to outline its slices in the bars. Hover a pinned slice to find
its square, or a bar section to see all contributing families. Click to pin.
The header sums each selected family once using the active time metric. A dash
means no selected family was recorded on that side. Hover leaves the totals
unchanged. Click empty space to clear the selection and restore whole-file timings.
A slice smaller than one pixel appears as a thin line in the selection color.

**Tab** and **Shift+Tab** move between the bars, grid, and settings. Press
**Enter** to navigate within a section, then Tab through its items. **Esc**
closes open options, leaves the section, then clears pins on the next press.
Use the arrows or **H J K L** to move left, down, up, or right. In the grid,
hold **Shift** while moving to select a rectangle. Reverse direction to shrink
it. **Enter** pins the current item. **Shift+Enter** or **Shift-click** toggles
one pin without disturbing the rest.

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

### 7. Header graph and agent navigation (`bssan graph`)

```bash
bssan graph --before-dir old/include --after-dir new/include -o graph.html --json-out graph.json
```

Use the JSON for exhaustive queries. The self-contained HTML also exposes
`window.bssanGraph.observe()` for the current view and
`await window.bssanGraph.step({sink: "<ostream>"})` to navigate and wait for redraw.
Version 1 uses full header IDs, including angle brackets on system headers.

Click a sink row to trace its paths. Click a header to reveal its clickable
include chain, or press `/` to search. Press `F` to fit and `Esc` to clear.
The **⋯** menu holds the legend, zoom controls, theme and report details.
In the default theme, Diff shows reductions in green and increases in red. Unchanged
counts appear once.

Click the sink title or its **Bridges** count to compare routes. Reach counts project headers
that reach the sink through each direct include. Exclusive counts those that
would lose access if that edge alone disappeared. Shared headers have multiple
routes into the sink through different direct includes. Each shared header
counts once in the summary, even if it uses three or more direct includes.
The top bridge ranks by exclusive count, then reach. Diff uses the larger
count across the two snapshots for each measure.

**Poison cuts** ranks removed edges by how many project headers would lose
at least one sink in the Before graph after removing just that edge.
**Shed sinks** lists the observed losses per header and the change in
preprocessed lines. Several cuts can affect the same headers. These counts
model the recorded include graph. Verify candidate edits with a fresh scan.

#### Run a WebP capture loop

Run the optional helper with Node.js 18+ and Chromium.
Set `BSSAN_CHROME` to choose a browser executable. Otherwise the CLI searches
PATH, common system locations, Playwright caches (including
`PLAYWRIGHT_BROWSERS_PATH`), and the local T3 headless shell. Run Chromium as a
regular user with its sandbox available. Trace comparisons and JSON output
require no browser.
Use a trusted local report generated with the agent API.

```bash
bssan explore graph.html frames --viewport 728x762 --save-state state.json <<'EOF'
{}
{"search":"Error.hpp","capture":false}
{"scope":"all","fit":true}
{"mode":"diff","sink":"<ostream>","select":"<ostream>","export":true}
EOF
bssan explore graph.html replay --viewport 728x762 --restore state.json </dev/null
```

For interactive use, keep stdin open. Write one JSON object per line, then read
one response from stdout before choosing the next action. Each success includes
`step`, `action`, `state` and, by default, an absolute `webp` path. Each run gets
a new directory. Frames default to 1280 × 900 and include the inspector and
breadcrumbs when a header is selected.
Send `"capture":false` to skip the image. Close stdin to exit.
An invalid action returns `step` and `error` so the agent can correct it.

Set `"export":true` for a matching `json` file with the full filtered graph.
The browser equivalent is `window.bssanGraph.exportView()` after awaiting a step.
It includes the snapshot labels, camera, selected header, paths, all filtered nodes
and edges, and each node's screen position in CSS pixels. Panning leaves offscreen
nodes in the export with `on_screen: false`. Use `"capture":false,"export":true`
for a data-only step.

- Use `{}` to inspect the opening view. `search` returns matching IDs across both snapshots.
- Set `mode` to `before`, `after` or `diff`. Single snapshots use `before`.
- Set `sink` to a banned ID or set `scope` to `all`, `poison`, `cuts` or `wins`. The last two require Diff.
- Pass `select` with an exact ID in the requested view, or `null` to clear it.
  For example, send `{"scope":"all","select":"demo/Error.hpp"}` if search found that path.
  Changing the view clears the previous selection unless you include it again.
- Use relative `zoom`, `pan` as `[dx,dy]` in CSS pixels, or `"fit":true`.
- Use `{"restore":state}` as a standalone action to replay a saved observation.
  For exact screenshots, use the same report, browser, fonts and viewport.

The state includes view counts, camera, snapshot-specific paths and up to ten
direct neighbors in each direction for the selected header or focused sink.
Neighbor counts cover the active snapshot, including edges outside the current filter.
The `bridges` array lists direct edges with per-snapshot reach and exclusive
counts. In cuts and wins views, `state.changes` contains the first ten rows
and the full export contains the entire ranking under `changes`.
The helper uses Chromium's private debugging pipe and requires no npm packages.

### 8. Shared screenshots and sessions (`bssan explore`)

Select a template, bar section, header or sink, then press **⌘C** or **Ctrl+C**
to copy a **`bssan explore --replay` command**. Highlighted text takes precedence.
Paste the command into chat with your question. It includes the report
path, selection, view settings and viewport. It needs access to the same trusted
HTML file, Node.js 18+ and Chromium (set `BSSAN_CHROME` if needed). If the browser
blocks copying, copy the selected text at the bottom of the report.

Replay prints one JSON result with the selected data and paths to a WebP screenshot
and full JSON export, then exits. By default these go in a fresh temporary
directory. To keep them elsewhere, insert an output directory after the report path.
Local files use their current path. Embedded reports use the original output path,
so run relative paths from the directory where you generated the report.

Use the [capture loop](#run-a-webp-capture-loop) with either a template grid or a header graph.
Both expose `window.bssanView.observe()`, `step(action)` and `exportView()`.

```bash
bssan explore grid.html frames --save-state grid-state.json <<'EOF'
{"search":"parse","capture":false}
{"mode":"self","size":12,"rank":"change","display":"compare","export":true}
EOF
bssan explore grid.html replay --restore grid-state.json </dev/null
```

The grid accepts `mode` (`inclusive`, `self`, `optimizer` or `elf`), `scale` (`area` or `linear`),
`size` (8, 12, 16 or `"all"`), `layout` (`combined` or `split`), `display` (`compare`,
`before` or `after` in the combined grid) and `rank` (`cost` or `change`).
Split requires two traces and at least 1004 CSS pixels of available width.
Pass a full ID from `state.matches` to `select`.
Selecting a family outside the current grid expands it to show all families.
Use `{"segment":"increase","export":true}` to highlight the contributing families
and export each one's `contribution_ms`. Other sections are `shared`, `decrease`,
`before-only` and `after-only`. Both `select` and `segment` also accept arrays.
Supply both in one action to combine families and sections. `state.selection`
reports the unique family count, before and after values, and delta.
Check `state.unit` for `ms` or `bytes`. ELF exports use byte fields such as
`before_bytes`, `delta_bytes`, and `contribution_bytes`.
The export marks each selected template with `selected: true`.

`--save-state` writes the latest successful observation after each step.
`--restore` accepts that file or a full export and captures the restored view before
processing stdin. Moving between report types carries over only the theme.
Both selectors mark red–green colorblind-friendly themes with **◐**.
Tokyo Night and Latte variants (`tokyo-night-cvd`, `latte-cvd`) use blue for decreases
and gold or orange for increases. High Contrast (`high-contrast`) uses violet and yellow.
The original themes are `tokyo-night`, `one-dark`, `mocha` and `latte`.
To reproduce a screenshot, use the same report, browser, fonts and `--viewport`.

### 9. Quick Reference (`bssan guide`)
- Prints a concise command map and qualitative compile-time verification rules.

## JSON Schema Contract & Future Rust Port

Every subcommand JSON output includes:
- `"schema_version": 1`
- `"tool": "bssan"`
- `"subcommand": "scan" | "build" | "trace" | "matrix" | "diff" | "what-if-drop"`

All core logic lives strictly inside `bssan/src/bssan/` with zero imports from external packages or repository-specific harnesses. Process-group timeouts (`start_new_session` + `os.killpg`) guarantee zero orphaned compiler child processes.
