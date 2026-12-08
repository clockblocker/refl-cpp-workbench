# Issue tracker: GitHub

Issues and specs for this repo live as GitHub issues on `clockblocker/refl-cpp-workbench`. Use [`bgh`](https://github.com/clockblocker/better-gh) (`better-gh`) by default for all GitHub issue, PR, CI, and Wayfinder operations (run `bgh guide` for full command syntax; fall back to `gh` only when `bgh` is unavailable or lacks a subcommand).

Note: `clockblocker/refl-cpp-workbench` is the mission-control tracker for the new `reflect-cpp` core rewrite + OSS corpus/harness effort. Historical maps (`#84`–`#117`) and library PRs live in `clockblocker/reflect-cpp`; when opening PRs in `clockblocker/reflect-cpp`, reference tickets here as `clockblocker/refl-cpp-workbench#<number>`.

## Conventions (`bgh` default)

- **Batch-read issues / PRs**: `bgh get <n1>,<n2>` or `bgh get 275..286 -R owner/repo` (supports `--detail index|summary|full`, `--section "..."`, `--max-chars`, `--page`, `--cache 60s`).
- **Read mega-PR / issue comments**: `bgh comments <n>` (index), then `--marker "..."`, `--section "..."`, `--index <k>`, or `--grep "..."`.
- **Search / list**: `bgh search "<query>" --type issue --state open --label <label>`.
- **Create an issue**: `bgh issue create --title "..." --body-file <path>` (or `gh issue create`).
- **Comment / upsert marker comment**: `bgh issue comment <n> --body-file <path>` (add `--marker "<!-- id -->" --upsert` to update in place).
- **Apply / remove labels**: `bgh issue edit <n> --add-label "..." --remove-label "..."`.
- **Sub-issues & blocking**: `bgh issue link <child> --parent <map> --blocked-by <b1>,<b2>`.
- **Close**: `bgh issue close <n> --comment "..."` (posts comment before closing even on already-closed issues).
- **PRs & CI**: `bgh pr view <n>`, `bgh pr fleet -R clockblocker/reflect-cpp --cluster-errors --compare-base`, `bgh pr list --all --stack`, `bgh pr files <n>`, `bgh pr commits <n>`, `bgh pr diff <n>` (auto-handles >20k-line 406), `bgh pr checks <n> --failed-only --dedupe --logs`, `bgh job <id> --logs --grep "..."`, `bgh pr create`, `bgh pr edit`, `bgh pr review`, `bgh pr threads`.

`bgh` infers the repo from `git remote -v` and enforces fork/external-repo write safety automatically (on both `--dry-run` and live runs; `.bgh.json` scopes allowed write targets to `clockblocker/refl-cpp-workbench` and `clockblocker/reflect-cpp`). Never file issues into `mattpocock/skills` unless the user owns it.

## `gh` CLI fallback conventions

- **Create an issue**: `gh issue create --title "..." --body "..."`. Use a heredoc for multi-line bodies.
- **Read an issue**: `gh issue view <number> --json number,title,body,labels,comments`.
- **List issues**: `gh issue list --state open --json number,title,body,labels,comments --jq '[.[] | {number, title, body, labels: [.labels[].name], comments: [.comments[].body]}]'` with appropriate `--label` and `--state` filters.
- **Make an issue a sub-issue of a parent**: `gh issue create --parent <parent> ...`, or `gh issue edit <parent> --add-sub-issue <child>` afterwards (`gh` 2.94+). Older `gh`: `gh api --method POST repos/<owner>/<repo>/issues/<parent>/sub_issues -F sub_issue_id=<child-db-id>` (database id, as in **Blocking** below). Without sub-issues, put `Part of #<parent>` at the top of the child body.
- **Blocking**: GitHub's **native issue dependencies**, the canonical, UI-visible representation. Add an edge with `gh issue create --blocked-by <n>,<n> ...` or `gh issue edit <child> --add-blocked-by <blocker>` (`gh` 2.94+). Older `gh`: `gh api --method POST repos/<owner>/<repo>/issues/<child>/dependencies/blocked_by -F issue_id=<blocker-db-id>`, where `<blocker-db-id>` is the blocker's numeric **database id** (`gh api repos/<owner>/<repo>/issues/<n> --jq .id`, _not_ the `#number` or `node_id`). Where dependencies aren't available, fall back to a `Blocked by: #<n>, #<n>` line at the top of the child body. A ticket is unblocked when every blocker is closed.
- **Count open blockers**: `gh api repos/<owner>/<repo>/issues/<n> --jq .issue_dependencies_summary.blocked_by` (open blockers only; 0 means startable). `gh issue view <n> --json blockedBy` also lists closed blockers, so filter it: `--jq '[.blockedBy.nodes[] | select(.state == "OPEN")] | length'`.
- **Comment on an issue**: `gh issue comment <number> --body "..."`
- **Apply / remove labels**: `gh issue edit <number> --add-label "..."` / `--remove-label "..."`
- **Close**: post the explanation with `gh issue comment <number> --body "..."`, then `gh issue close <number>`. On an already-closed issue, `gh issue close --comment` drops the comment and still exits 0.

Infer the repo from `git remote -v`; `gh` does this automatically when run inside a clone.

File issues only into the user's own repo. Never file into `mattpocock/skills` (the repo these skills come from) unless the user owns it. In a fork, `gh` can default to the upstream parent, so before the first `gh issue create` of a session, check the target with `gh repo view --json nameWithOwner` and confirm it with the user if it is not their repo.

## Pull requests as a triage surface

**PRs as a request surface: no.** _(Set to `yes` if this repo treats external PRs as feature requests; `/triage` reads this flag.)_

When set to `yes`, PRs run through the same labels and states as issues, using `bgh` (`gh` fallback):

- **Read a PR**: `bgh pr view <number>`, `bgh comments <number>` (index/slice), and `bgh pr diff <number>` (auto-handles >20k-line 406). (`gh` fallback: `gh pr view <number>`, then `gh pr view <number> --comments`, and `gh pr diff <number>`.)
- **List / triage open PRs**: `bgh pr fleet --cluster-errors --compare-base` or `bgh pr list --all --stack`. (`gh` fallback for external PRs: `gh api --paginate 'repos/{owner}/{repo}/pulls?state=open' --jq '.[] | select(.author_association | IN("OWNER","MEMBER","COLLABORATOR") | not) | {number, title, author: .user.login, author_association, labels: [.labels[].name]}'`.)
- **Comment / label / close**: `bgh issue comment <number>`, `bgh pr edit <number> --add-label`/`--remove-label`, `bgh pr review <number>`. (`gh` fallback: `gh pr comment`, `gh pr edit`, `gh pr close`.)

GitHub shares one number space across issues and PRs, so a bare `#42` may be either: `bgh get 42` resolves both automatically (`gh` fallback: `gh pr view 42`, then `gh issue view 42`).

## When a skill says "publish to the issue tracker"

Create a GitHub issue (`bgh issue create`).

## When a skill says "fetch the relevant ticket"

Read it via `bgh get <number>` (or `bgh get <n1>,<n2>` for multiple tickets; see **Conventions (`bgh` default)** above).

## Wayfinding operations (`bgh` default)

Used by `/wayfinder`. The **map** is a single issue (`wayfinder:map`) with **child** sub-issues as tickets.

- **List maps**: `bgh map list`
- **Load map (1 GraphQL call)**: `bgh map view <map>` (add `--depth 2` for nested lane maps)
- **Frontier query**: `bgh map frontier <map>` (open, unassigned, unblocked children in map order; add `--next --claim` to claim atomically)
- **Claim / Unclaim**: `bgh map claim <n>` / `bgh map unclaim <n>`
- **Resolve**: `bgh map resolve <n> --gist "<one-liner>" --answer-file <path>` (comment-before-close + idempotent `Decisions so far` update; supports `--out-of-scope`, `--clear-fog "..."`, `--no-map-update`)
- **Batch resolve a wave**: `bgh map resolve-batch <map> --from decisions.json`
- **Chart map + tickets + DAG**: `bgh map chart --from plan.json` (dry-run preview), then `--apply`
- **Audit / graph**: `bgh map audit <map>` / `bgh map graph <map> --graph-format mermaid`

(`gh` fallback: create map with `gh issue create --label wayfinder:map`, link child as sub-issue, claim with `gh issue edit <n> --add-assignee @me`, resolve with `gh issue comment` then `gh issue close`, and update the map's `Decisions so far`.)
