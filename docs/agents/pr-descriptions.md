# PR Descriptions

Rules for writing and updating PR descriptions in `reflect-cpp` (both upstream PRs and multi-PR queue overviews such as `upstream-queue`).

## AI-authored demarcation

Start every AI-authored PR description on line 1 with:

```markdown
> *AI-authored below this line.*
```

- When line 1 is this marker, the entire PR description is AI-authored.
- When a human adds notes above it, everything above the marker is human-authored and everything below is AI-authored.
- Omit bottom `*AI-authored.*` footers so attribution appears once, at the boundary.

## Human-first body structure

Write for a busy human reviewer who decides in seconds whether a PR is worth reading.

1. **Problem first — short, tweet-sized paragraphs:** Open with `**Problem:**` (or `## Problem`) using 1–2 short, airy paragraphs (one thought per paragraph, blank line between them—never pack multiple technical sentences into a single dense block). State the concrete consumer pain and quantify why the current workaround hurts using verified structural costs (e.g., $O(\text{nodes})$ heap allocations, double reflection passes, wire escaping) or real measured numbers (wall time, `.o` size, RSS, warning counts).
   - **Link measurement issues:** Never cite performance numbers without linking the GitHub issue documenting how they were measured (hardware/compiler, flags, baseline/candidate SHAs, noise floor).
   - **Use nested lists (`li`) for multiple technical angles:** Break multi-metric results (`.o` size, compile wall time, peak RSS) into sub-bullets rather than chaining 3–4 metrics into one sentence.
2. **Concrete example immediately after the problem:**
   - **Bugs:** minimal repro showing `// Before:` (broken) vs `// After:` (fixed).
   - **Proposed interfaces / schema features:** realistic C++ usage snippet (plus generated JSON, Schema, or `--help` output when that is the payoff).
   - **Perf / header hygiene:** the triggering compiler flags or structural bottleneck paired with verified measurements.
   - Verify every type name, method signature, and output against the actual branch diff and tests before publishing.
3. **Short plain-English summary bullets:** Keep to 2–3 tight bullets proportional to the change size (don't write a file-by-file symbol laundry list for a 15-LOC fix). Move exhaustive symbol inventories, CI command matrices, and verification tables into `<details><summary><strong>For Agents</strong></summary>` (or the `<!-- for-agents -->` comment). Keep prose scannable by capping inline code tokens per sentence.

## OSS consumer citations

When real OSS consumers motivate the change, format citations as a compact Markdown table with verified pinned commit permalinks:

```markdown
| Consumer | Location | Pain point solved |
| :--- | :--- | :--- |
| `org/repo` | [`short/path.hpp#L10-L20`](https://github.com/org/repo/blob/<sha>/path.hpp#L10-L20) | One plain-English sentence describing the workaround or bug. |
```

- On external upstream PRs (`munich-data-engineering/reflect-cpp`), title the section `## Real-world motivation` (`Project | Reference | Context`).
- Omit the table when a PR has no consumer citation.

## Separating agent metadata

Keep high-signal agent reference context out of the human narrative—and include only what an agent cannot cheaply derive from `git show <sha>`:

- **Include:** mergeability rubrics, `S+M+D+R` scores, compact queue index (rank, clickable PR/commit links, prod LOC, parent, refs), parked-item scores, CI/benchmark verification receipts, and open follow-up nits.
- **Skip:** per-item file/symbol inventories already visible in `git show` and historical "judge polish applied" diaries of already-committed edits.
- **Codegen for living queue PRs (`upstream-queue`):** Never hand-edit the PR body or comments on GitHub. Edit local files under `queue/` (`queue/upstream-queue.json`, `queue/pr-header.md`, and `queue/descriptions/<commit>.md`, validated against `queue/upstream-queue.schema.json`), then run (or `python3 wb.py queue ...`):
  ```bash
  refl-wb queue validate
  refl-wb queue sync
  ```
  Ranks are computed programmatically from `score` and `parent` commit SHAs—just append new entries to `items` without hand-numbering. Keep only one canonical queue table (the code-generated one in the **For Agents** comment); write `queue/pr-header.md` like release notes (big-ticket measured gains with nested `li` bullets + measurement-issue links, user-facing features, no bugfix laundry lists). Track merged ex-queue PRs in a separate `<!-- merged-upstream -->` comment via `refl-wb queue mark-merged <commit-or-pr>` + `refl-wb queue sync`.
- **No noisy agent-comment banners:** Keep individual PR bodies free of `> *Agent provenance... live in the For Agents comment below.*` preambles—agents already read `<!-- for-agents -->` comments automatically (e.g. `bgh comments <n> --marker "<!-- for-agents -->"`). Only multi-PR overview PRs with long commit timelines should include a compact clickable `Jump to:` link bar.
- **Alternative for single internal PRs:** place a clearly labeled `<details><summary><strong>For Agents</strong></summary>` block at the bottom of the description.
- **External upstream PRs:** omit internal agent metadata, queue ranks, mergeability scores, and fork-internal issue references completely.

## Publishing checklist

- Verify every code example, file path, and count against the live branch diff (not just an earlier queue commit).
- Never use bare `#<N>` for queue ranks (or unlinked cross-repo issue numbers) in GitHub Markdown—GitHub auto-links bare `#8` to fork PR/issue `#8`. Write `Rank 8` / `Ranks 1–11` for queue ranks and explicit links (or backticks) for cross-repo issue/PR numbers.
- Re-read the target PR immediately before updating (`bgh pr view <n>` / `bgh comments <n>`) so concurrent pushes or edits are never overwritten.
- For multi-PR queue descriptions approaching GitHub size limits, deduplicate repeated URLs with GFM reference-style links and verify `0` undefined/unused links and `0` truncated characters after publishing.
