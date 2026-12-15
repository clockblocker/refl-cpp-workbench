# refl-cpp-workbench

Cross-platform A/B regression, compile-time, and benchmark harness for [`clockblocker/reflect-cpp`](https://github.com/clockblocker/reflect-cpp), and mission control for the `reflect-cpp` core rewrite effort.

- **Library repo (code, branches, PRs, historical maps `#84`–`#117`)**: [`clockblocker/reflect-cpp`](https://github.com/clockblocker/reflect-cpp)
- **Workbench & mission-control repo (harness, OSS consumer corpus, new rewrite Wayfinder maps & decision tickets)**: [`clockblocker/refl-cpp-workbench`](https://github.com/clockblocker/refl-cpp-workbench)

## Agent skills

### Issue tracker & GitHub CLI

Use [`bgh`](https://github.com/clockblocker/better-gh) (`better-gh`) by default for GitHub issues, PRs, CI checks/logs, and Wayfinder maps on `clockblocker/refl-cpp-workbench` and `clockblocker/reflect-cpp` (run `bgh guide` for command syntax; fall back to `gh` only if `bgh` is unavailable or lacks a subcommand). See `docs/agents/issue-tracker.md`.

### Triage labels

Default five canonical labels (`needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`, `wontfix`). See `docs/agents/triage-labels.md`.

### Domain docs

Single-context (`GLOSSARY.md` and `docs/adr/` at the repo root). See `docs/agents/domain.md`.

### PR descriptions

Human-first PR descriptions (line-1 AI-authored boundary, problem + concrete example first, clean OSS consumer tables, separated agent metadata). See `docs/agents/pr-descriptions.md`.

### Compile-time profiling & header hygiene (bssan)

Use `bssan` (or `refl-wb bssan` for reflect-cpp defaults) for C++ compile-time and header audits: start with `bssan build <build_dir>` (`.ninja_log` TU breakdown + Gantt SVG) to locate slow TUs, use `bssan scan` / `bssan what-if-drop` for include weight, cut-edge dominators, and header hygiene (Pass 1/2 cached by default; `--no-cache` to bypass), drill into individual TUs with `bssan trace <tu|trace.json|->` (`--vs`, `--ladder`), and verify A/B regressions with `bssan matrix` / `bssan diff`. Run `bssan guide` for the full command map and verification rules.
