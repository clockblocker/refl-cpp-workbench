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

## OSS consumer & potential-adopter citations

Our effort targets two complementary evidence tracks:

1. **Existing OSS consumers** — verified bugs, workarounds, and perf/compile-time pains in real projects already shipping `reflect-cpp` (`NVIDIA/cuda-quantum`, `nvidia-holoscan/holoscan-sdk`, `openmoq/moqx`, `hudson-trading/slang-server`, `games-on-whales/wolf`, `munich-data-engineering/sqlgen`, `FANUC-CORPORATION/fanuc_driver`; catalogued in `clockblocker/reflect-cpp#138`).
2. **Potential adopters (held-out migration PoCs)** — adoption ceilings and migration pains surfaced by forcing popular C++ OSS projects that do *not* use `reflect-cpp` upstream onto it in working fork PoCs (`clockblocker/solidity`, `clockblocker/transmission`, `clockblocker/obs-websocket`, `clockblocker/osmium-tool`, `clockblocker/ccache`, `clockblocker/cppcheck`).

When existing consumers or potential-adopter PoCs motivate a PR, format citations as a compact Markdown table where **every citation links to concrete lines of code at a pinned commit SHA**:
- **Existing OSS consumers:** cite the **upstream repo** (`org/repo/blob/<pinned_sha>/path#Lstart-Lend`).
- **Potential adopters (PoC):** cite the **migration fork** (`clockblocker/<repo>/blob/<poc_sha>/path#Lstart-Lend`) and make the **Kind** explicit so reviewers never confuse a fork PoC with an upstream request.

```markdown
| Project | Kind | Location | Concrete pain solved |
| :--- | :--- | :--- | :--- |
| `hudson-trading/slang-server` | Existing consumer | [`JsonRpcServer.h#L49-L83`](https://github.com/hudson-trading/slang-server/blob/1b413a4655877a55b3f8a450c23e4ba6c2bf4267/include/lsp/JsonRpcServer.h#L49-L83) | One plain-English sentence describing the real workaround, bug, or perf cliff. |
| `clockblocker/obs-websocket` | Potential adopter (PoC) | [`ProtocolTypes.h#L248-L257`](https://github.com/clockblocker/obs-websocket/blob/14aefd0c.../src/protocol/ProtocolTypes.h#L248-L257) | One plain-English sentence describing the migration blocker hit when porting `nlohmann::json` handlers. |
```

- Every row MUST link to verified, concrete lines of code (`#L...`) checked directly against the pinned commit—never cite a repo or PR generically without line-level code evidence.
- On external upstream PRs (`munich-data-engineering/reflect-cpp`), title the section `## Real-world motivation` (`Project | Kind | Reference | Context`), keeping PoC citations explicitly labeled as migration PoCs.
- Only cite projects where the PR genuinely solves a verified pain or measurable bottleneck—never stretch or fabricate citations, and omit the table when a PR has no concrete consumer/adopter match.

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
