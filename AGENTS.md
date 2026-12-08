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
