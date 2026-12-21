from __future__ import annotations

import contextlib
import copy
import io
import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from workbench.queue_manifest import (
    DEFAULT_MANIFEST_REL,
    DEFAULT_MIRROR_REL,
    DEFAULT_UPSTREAM_REPO,
    GITHUB_COMMENT_MAX_CHARS,
    assign_ranks,
    item_description_filename,
    item_key,
    item_key_label,
    item_primary_commit,
    load_manifest,
    mark_merged,
    render_agent_comment,
    render_agent_comments,
    render_descriptions_comment,
    render_descriptions_comments,
    render_fork_pr_body,
    render_merged_comment,
    render_pr_body,
    sync_comment,
    sync_fork_prs,
    validate_manifest,
)

MANIFEST_PATH = ROOT / DEFAULT_MANIFEST_REL
QUEUE_DIR = MANIFEST_PATH.parent
SCHEMA_PATH = ROOT / "queue" / "upstream-queue.schema.json"
MIRROR_PATH = ROOT / DEFAULT_MIRROR_REL
TRUNCATED_WOLF_SHA = "ac2461f68feda1fdc7a7c8e812b9ab4b80520b7"

_REF_DEF_RE = re.compile(r"^\[([^\]]+)\]:\s+(\S+)\s*$")
_REF_USE_RE = re.compile(r"\[(?:[^\[\]\\]|\\.)+\]\[([^\]]+)\]")


def _extract_ref_links(md: str) -> tuple[dict[str, str], set[str]]:
    defs: dict[str, str] = {}
    body_lines: list[str] = []
    for line in md.splitlines():
        m = _REF_DEF_RE.match(line)
        if m:
            ref_id, url = m.group(1), m.group(2)
            assert ref_id not in defs, f"duplicate ref def [{ref_id}]"
            defs[ref_id] = url
        else:
            body_lines.append(line)
    body = "\n".join(body_lines)
    used = set(_REF_USE_RE.findall(body))
    return defs, used


def _extract_queue_table_rows(md: str) -> list[list[str]]:
    lines = md.splitlines()
    in_section = False
    rows: list[list[str]] = []
    for line in lines:
        if line.startswith("### 2. Full Queue Index"):
            in_section = True
            continue
        if in_section and line.startswith("---"):
            break
        if in_section and line.startswith("| **"):
            cells = [c.strip() for c in re.split(r"(?<!\\)\|", line)[1:-1]]
            rows.append(cells)
    return rows


def _make_item(commit: str, total: int | str, *, parent: str | None = None) -> dict[str, object]:
    item: dict[str, object] = {
        "commit": commit,
        "full_sha": commit + "0" * (40 - len(commit)),
        "title": f"commit {commit}",
        "status": "Ready",
        "prod_loc": "+1/-0",
        "files": 1,
        "score": {"total": total},
        "refs": [],
    }
    if parent is not None:
        item["parent"] = parent
    return item


class TestQueueManifest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.manifest = load_manifest(MANIFEST_PATH)

    def test_schema_is_valid_draft_2020_12_json(self) -> None:
        schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
        self.assertEqual(schema.get("$schema"), "https://json-schema.org/draft/2020-12/schema")
        self.assertEqual(schema.get("type"), "object")
        for key in ("pr", "rubric", "items", "merged", "follow_ups", "parked", "verification"):
            self.assertIn(key, schema["required"])
            self.assertIn(key, schema["properties"])
        item_schema = schema["properties"]["items"]["items"]
        self.assertNotIn("rank", item_schema["required"])
        self.assertNotIn("rank", item_schema["properties"])
        self.assertIn("fork_pr", item_schema["properties"])
        self.assertIn("branch", item_schema["properties"])
        self.assertIn("commits", item_schema["properties"])
        self.assertIn("oneOf", item_schema["properties"]["parent"])
        fu_schema = schema["properties"]["follow_ups"]["items"]
        self.assertNotIn("rank", fu_schema["required"])
        self.assertNotIn("rank", fu_schema["properties"])

    def test_real_manifest_passes_validation_and_git_crosscheck(self) -> None:
        self.assertEqual(self.manifest["pr"]["number"], 209)
        self.assertGreater(len(self.manifest["items"]), 0)
        self.assertGreaterEqual(len(self.manifest["merged"]), 1)
        self.assertEqual(item_primary_commit(self.manifest["merged"][0])[0], "d1f84224")
        self.assertGreater(len(self.manifest["parked"]), 0)
        self.assertEqual(len(self.manifest["follow_ups"]), 0)
        self.assertEqual(len(self.manifest["rubric"]["corpus"]), 7)
        self.assertEqual(validate_manifest(self.manifest, queue_dir=QUEUE_DIR), [])
        if MIRROR_PATH.exists():
            self.assertEqual(
                validate_manifest(self.manifest, git_dir=MIRROR_PATH, queue_dir=QUEUE_DIR),
                [],
            )

    def test_assign_ranks_orders_by_score_descending_with_manifest_tiebreak(self) -> None:
        items = [
            _make_item("aaaa1111", 75),
            _make_item("bbbb2222", 90),
            _make_item("cccc3333", "85+"),
            _make_item("dddd4444", 90),
            _make_item("eeee5555", 85),
        ]
        ranked = assign_ranks(items)
        self.assertEqual(
            [(r, it["commit"]) for r, it in ranked],
            [
                (1, "bbbb2222"),  # 90 (earlier in manifest)
                (2, "dddd4444"),  # 90 (later in manifest)
                (3, "cccc3333"),  # 85+ (earlier in manifest)
                (4, "eeee5555"),  # 85 (later in manifest)
                (5, "aaaa1111"),  # 75
            ],
        )

    def test_assign_ranks_blocks_high_score_child_until_lower_score_parent_emitted(self) -> None:
        # Child (95) depends on parent (70). Unrelated items (80) and (60) exist.
        # Expected order: 80 -> parent(70) -> child(95) unlocked immediately -> 60.
        items = [
            _make_item("c0000001", 95, parent="a0000001"),
            _make_item("d0000001", 60),
            _make_item("b0000001", 80),
            _make_item("a0000001", 70),
        ]
        ranked = assign_ranks(items)
        self.assertEqual(
            [(r, it["commit"]) for r, it in ranked],
            [
                (1, "b0000001"),
                (2, "a0000001"),
                (3, "c0000001"),
                (4, "d0000001"),
            ],
        )

    def test_negative_hand_written_rank_rejected(self) -> None:
        bad = copy.deepcopy(self.manifest)
        bad["items"][0]["rank"] = 1
        bad["follow_ups"] = [
            {
                "fork_pr": bad["items"][0]["fork_pr"],
                "note": "synthetic follow-up",
                "rank": 1,
            }
        ]
        errs = validate_manifest(bad)
        self.assertTrue(any("items[0].rank" in e for e in errs), errs)
        self.assertTrue(any("follow_ups[0].rank" in e for e in errs), errs)

    def test_negative_duplicate_short_and_full_sha(self) -> None:
        bad = copy.deepcopy(self.manifest)
        bad["items"][1]["commits"][0]["commit"] = bad["items"][0]["commits"][0]["commit"]
        bad["items"][1]["commits"][0]["full_sha"] = bad["items"][0]["commits"][0]["full_sha"]
        bad["items"][1]["fork_pr"] = bad["items"][0]["fork_pr"]
        errs = validate_manifest(bad)
        self.assertTrue(any("duplicate short SHA" in e for e in errs), errs)
        self.assertTrue(any("duplicate full SHA" in e for e in errs), errs)
        self.assertTrue(any("duplicate PR" in e for e in errs), errs)

    def test_negative_score_sum_mismatch(self) -> None:
        bad = copy.deepcopy(self.manifest)
        scored = next(it for it in bad["items"] if "S" in it["score"])
        scored["score"]["total"] = scored["score"]["total"] - 1
        errs = validate_manifest(bad)
        self.assertTrue(any("does not equal total" in e for e in errs), errs)

    def test_negative_axis_overflow_and_partial_breakdown(self) -> None:
        bad = copy.deepcopy(self.manifest)
        scored = next(it for it in bad["items"] if "S" in it["score"])
        scored["score"]["S"] = 31
        errs = validate_manifest(bad)
        self.assertTrue(any("score.S: must be in 0..30" in e for e in errs), errs)

        partial = copy.deepcopy(self.manifest)
        scored2 = next(it for it in partial["items"] if "S" in it["score"])
        del scored2["score"]["R"]
        errs2 = validate_manifest(partial)
        self.assertTrue(any("partial axis breakdown" in e for e in errs2), errs2)

    def test_negative_parent_cycle_and_missing_parent(self) -> None:
        # 2-node cycle A -> B -> A
        cyclic = copy.deepcopy(self.manifest)
        a_pr = cyclic["items"][1]["fork_pr"]
        b_pr = cyclic["items"][2]["fork_pr"]
        cyclic["items"][1]["parent"] = b_pr
        cyclic["items"][2]["parent"] = a_pr
        errs = validate_manifest(cyclic)
        self.assertTrue(any("cycle" in e for e in errs), errs)
        with self.assertRaises(ValueError):
            assign_ranks(cyclic["items"])

        # Self-cycle A -> A
        self_cyc = copy.deepcopy(self.manifest)
        self_cyc["items"][1]["parent"] = self_cyc["items"][1]["fork_pr"]
        errs_self = validate_manifest(self_cyc)
        self.assertTrue(any("cannot be its own parent" in e for e in errs_self), errs_self)

        # Missing parent PR
        missing = copy.deepcopy(self.manifest)
        missing["items"][1]["parent"] = 999999
        errs_missing = validate_manifest(missing)
        self.assertTrue(any("does not exist in items" in e for e in errs_missing), errs_missing)
        with self.assertRaises(ValueError):
            assign_ranks(missing["items"])

    def test_negative_bad_urls(self) -> None:
        bad = copy.deepcopy(self.manifest)
        bad["rubric"]["corpus_issue_url"] = "http://github.com/clockblocker/reflect-cpp/issues/138"
        ref_idx, ref_item = next(
            (idx, it)
            for idx, it in enumerate(bad["items"])
            if any("url" in r for r in it["refs"])
        )
        r_idx = next(i for i, r in enumerate(ref_item["refs"]) if "url" in r)
        ref_item["refs"][r_idx]["url"] = "not-a-url"
        parked_idx = next(
            i for i, p in enumerate(bad["parked"]) if isinstance(p.get("issue"), dict)
        )
        bad["parked"][parked_idx]["issue"]["url"] = "https://github.com/has space"
        errs = validate_manifest(bad)
        self.assertTrue(any("corpus_issue_url" in e for e in errs), errs)
        self.assertTrue(any(f"items[{ref_idx}].refs[{r_idx}].url" in e for e in errs), errs)
        self.assertTrue(any(f"parked[{parked_idx}].issue.url" in e for e in errs), errs)

    def test_negative_short_and_full_sha_mismatch(self) -> None:
        bad = copy.deepcopy(self.manifest)
        bad["items"][1]["commits"][0]["commit"] = "deadbeef"
        errs = validate_manifest(bad)
        self.assertTrue(any("does not start with commit" in e for e in errs), errs)

        bad_len = copy.deepcopy(self.manifest)
        bad_len["items"][1]["commits"][0]["commit"] = "e5c6053"  # 7 chars instead of 8
        bad_len["items"][1]["commits"][0]["full_sha"] = "e5c60531"  # 8 chars instead of 40
        errs2 = validate_manifest(bad_len)
        self.assertTrue(any("8-char lowercase hex" in e for e in errs2), errs2)
        self.assertTrue(any("40-char lowercase hex" in e for e in errs2), errs2)

    def test_git_crosscheck_validates_commit_set_and_parent_order(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            repo.mkdir()
            env = {
                "GIT_AUTHOR_NAME": "Test",
                "GIT_AUTHOR_EMAIL": "test@example.com",
                "GIT_COMMITTER_NAME": "Test",
                "GIT_COMMITTER_EMAIL": "test@example.com",
            }
            subprocess.run(["git", "init", "-b", "main", str(repo)], check=True, capture_output=True)
            (repo / "f.txt").write_text("base\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(repo), "add", "f.txt"], check=True, capture_output=True)
            subprocess.run(
                ["git", "-C", str(repo), "commit", "-m", "base"],
                check=True,
                capture_output=True,
                env=env,
            )
            subprocess.run(
                ["git", "-C", str(repo), "checkout", "-b", "queue"],
                check=True,
                capture_output=True,
            )
            shas: list[str] = []
            for idx in (1, 2):
                (repo / "f.txt").write_text(f"c{idx}\n", encoding="utf-8")
                subprocess.run(["git", "-C", str(repo), "add", "f.txt"], check=True, capture_output=True)
                subprocess.run(
                    ["git", "-C", str(repo), "commit", "-m", f"commit {idx}"],
                    check=True,
                    capture_output=True,
                    env=env,
                )
                sha = subprocess.check_output(
                    ["git", "-C", str(repo), "rev-parse", "HEAD"], text=True
                ).strip()
                shas.append(sha)

            mini = copy.deepcopy(self.manifest)
            mini["pr"]["base"] = "main"
            mini["pr"]["branch"] = "queue"
            mini["follow_ups"] = []
            mini["items"] = [
                {
                    "commit": shas[0][:8],
                    "full_sha": shas[0],
                    "title": "commit 1",
                    "status": "Ready",
                    "prod_loc": "+1/-0",
                    "files": 1,
                    "score": {"total": 90, "S": 30, "M": 25, "D": 20, "R": 15},
                    "refs": [],
                },
                {
                    "commit": shas[1][:8],
                    "full_sha": shas[1],
                    "title": "commit 2",
                    "status": "Ready",
                    "prod_loc": "+1/-0",
                    "files": 1,
                    "score": {"total": 85, "S": 28, "M": 25, "D": 18, "R": 14},
                    "parent": shas[0][:8],
                    "refs": [],
                },
            ]
            git_dir = repo / ".git"
            self.assertEqual(validate_manifest(mini, git_dir=git_dir), [])

            # Reordering two items in JSON still passes when git branch order respects parent -> child.
            reordered = copy.deepcopy(mini)
            reordered["items"] = [reordered["items"][1], reordered["items"][0]]
            self.assertEqual(validate_manifest(reordered, git_dir=git_dir), [])

            # Declaring commit 2 (later on git branch) as parent of commit 1 (earlier) must fail!
            inverted = copy.deepcopy(mini)
            del inverted["items"][1]["parent"]
            inverted["items"][0]["parent"] = shas[1][:8]
            errs_inv = validate_manifest(inverted, git_dir=git_dir)
            self.assertTrue(any("must precede child" in e for e in errs_inv), errs_inv)

            # Missing commit from git branch must fail!
            missing_git = copy.deepcopy(mini)
            missing_git["items"] = [missing_git["items"][0]]
            errs_miss = validate_manifest(missing_git, git_dir=git_dir)
            self.assertTrue(any("missing commit(s)" in e for e in errs_miss), errs_miss)

            # Moving commit 1 into `merged` while it is still on the branch prior to rebase must PASS!
            merged_manifest, _ = mark_merged(
                mini, shas[0][:8], upstream_pr=999, merged_at="2026-11-30"
            )
            self.assertEqual(validate_manifest(merged_manifest, git_dir=git_dir), [])

    def test_mark_merged_by_sha_and_pr_unblocks_children_and_drops_followups(self) -> None:
        # Match by short commit SHA prefix (#801 / fork PR #72, which has dependent children).
        pr801_item = next(it for it in self.manifest["items"] if it.get("upstream_pr") == 801)
        pr801_key = item_key(pr801_item)
        pr801_sha, _ = item_primary_commit(pr801_item)
        child_items = [it for it in self.manifest["items"] if it.get("parent") == pr801_key]
        child_keys = [item_key(it) for it in child_items]
        child_key = child_keys[0]
        other_item = next(
            it for it in self.manifest["items"] if item_key(it) not in (pr801_key, *child_keys)
        )
        other_key = item_key(other_item)

        manifest_with_fu = copy.deepcopy(self.manifest)
        manifest_with_fu["follow_ups"] = [
            {"fork_pr": pr801_key, "note": "synthetic nit for #801"},
            {"fork_pr": other_key, "note": "unrelated synthetic nit"},
        ]
        updated, summary = mark_merged(
            manifest_with_fu, pr801_sha, merged_at="2026-11-30", note="merged cleanly"
        )
        self.assertEqual(summary["commit"], pr801_sha)
        self.assertEqual(summary["fork_pr"], pr801_key)
        self.assertEqual(summary["upstream_pr"], 801)
        self.assertEqual(summary["merged_at"], "2026-11-30")
        self.assertEqual(summary["unblocked_children"], [item_key_label(ck) for ck in child_keys])
        self.assertEqual(summary["dropped_follow_ups"], 1)

        self.assertEqual(len(updated["items"]), len(manifest_with_fu["items"]) - 1)
        self.assertEqual(len(updated["merged"]), len(manifest_with_fu["merged"]) + 1)
        self.assertEqual(item_primary_commit(updated["merged"][-1])[0], pr801_sha)
        self.assertEqual(updated["merged"][-1]["note"], "merged cleanly")

        # Child is unblocked (parent removed, parent_note populated).
        child = next(it for it in updated["items"] if item_key(it) == child_key)
        self.assertNotIn("parent", child)
        self.assertIn("#801", child["parent_note"])

        # Follow-up for #801 dropped; unrelated follow-up remains intact.
        self.assertEqual(len(updated["follow_ups"]), len(manifest_with_fu["follow_ups"]) - 1)
        self.assertNotIn(pr801_key, [fu.get("fork_pr") for fu in updated["follow_ups"]])

        # Valid against real mirror.git even though #801 hasn't been dropped by rebase yet!
        self.assertEqual(validate_manifest(updated), [])
        if MIRROR_PATH.exists():
            self.assertEqual(validate_manifest(updated, git_dir=MIRROR_PATH), [])

        # Match by upstream PR ("801", "#801") or fork PR ("72", "#72") produces the same move.
        for sel in ("801", "#801", str(pr801_key), f"#{pr801_key}"):
            upd_pr, sum_pr = mark_merged(self.manifest, sel, merged_at="2026-11-30")
            self.assertEqual(sum_pr["commit"], pr801_sha)
            self.assertEqual(len(upd_pr["merged"]), len(self.manifest["merged"]) + 1)

        # Unknown selector fails cleanly.
        with self.assertRaises(ValueError):
            mark_merged(self.manifest, "deadbeef")

        # Item without upstream_pr requires --upstream-pr.
        no_pr_item = next(it for it in self.manifest["items"] if it.get("upstream_pr") is None)
        no_pr_sel = f"#{no_pr_item['fork_pr']}"
        with self.assertRaises(ValueError):
            mark_merged(self.manifest, no_pr_sel)
        upd_explicit, sum_explicit = mark_merged(
            self.manifest, no_pr_sel, upstream_pr=810, merged_at="2026-11-30"
        )
        self.assertEqual(sum_explicit["upstream_pr"], 810)
        self.assertEqual(upd_explicit["merged"][-1]["upstream_pr"], 810)

    def test_render_merged_comment_empty_and_populated(self) -> None:
        empty_manifest = copy.deepcopy(self.manifest)
        empty_manifest["merged"] = []
        empty_md = render_merged_comment(empty_manifest)
        self.assertEqual(empty_md.splitlines()[0], "> *AI-authored below this line.*")
        self.assertIn("<!-- merged-upstream -->", empty_md)
        self.assertIn("<!-- generated-from: queue/upstream-queue.json -->", empty_md)
        self.assertIn("## Merged Upstream (Ex-Queue PRs)", empty_md)
        self.assertIn("**0** ex-queue PRs", empty_md)
        self.assertLess(len(empty_md), GITHUB_COMMENT_MAX_CHARS)

        # Single-item singular grammar check
        single_manifest = copy.deepcopy(self.manifest)
        single_manifest["merged"] = single_manifest["merged"][:1]
        self.assertIn("**1** ex-queue PR merged upstream", render_merged_comment(single_manifest))

        # Real manifest has d1f84224 (#804) and any subsequent merged PRs
        merged_md = render_merged_comment(self.manifest)
        self.assertEqual(merged_md, render_merged_comment(self.manifest))
        self.assertEqual(merged_md.splitlines()[0], "> *AI-authored below this line.*")
        self.assertIn("<!-- merged-upstream -->", merged_md)
        merged_count = len(self.manifest["merged"])
        merged_noun = "PR" if merged_count == 1 else "PRs"
        self.assertIn(f"**{merged_count}** ex-queue {merged_noun} merged upstream", merged_md)
        self.assertIn("`d1f84224`", merged_md)
        self.assertLess(len(merged_md), GITHUB_COMMENT_MAX_CHARS)

        defs, used = _extract_ref_links(merged_md)
        self.assertEqual(used - set(defs.keys()), set())
        self.assertEqual(set(defs.keys()) - used, set())
        self.assertEqual(len(set(defs.values())), len(defs))
        self.assertIn(
            defs["pr804"],
            "https://github.com/munich-data-engineering/reflect-cpp/pull/804",
        )
        self.assertIn("[#804][pr804]", merged_md)
        self.assertIn("| **98** |", merged_md)
        self.assertNotIn("30+30+24+14", merged_md)

    def test_render_pr_body_is_lean_overview_without_pr_descriptions(self) -> None:
        body = render_pr_body(self.manifest, QUEUE_DIR)
        self.assertEqual(body, render_pr_body(self.manifest, QUEUE_DIR))

        lines = body.splitlines()
        self.assertEqual(lines[0], "> *AI-authored below this line.*")
        self.assertIn("<!-- generated-from: queue/upstream-queue.json -->", body)
        # Adaptive SVG <picture> sits immediately after the two intro paragraphs, before the Draft PR note.
        intro_end = body.index("discuss/ssot")
        pic_idx = body.index("<picture>")
        draft_idx = body.index("> **Draft PR")
        self.assertLess(intro_end, pic_idx)
        self.assertLess(pic_idx, draft_idx)
        self.assertEqual(body.count("<picture>"), 1)
        self.assertRegex(body, r"tracked-bench-[a-z0-9_-]+-dark\.svg\?v=[0-9a-f]{8}-[0-9a-f]{8}")
        self.assertRegex(body, r"tracked-bench-[a-z0-9_-]+-light\.svg\?v=[0-9a-f]{8}-[0-9a-f]{8}")
        self.assertIn("## Highlights", body)
        # Detailed benchmark tables are folded into the For Agents comment, not the PR body.
        self.assertNotIn("| Consumer |", body)
        self.assertNotIn("| Project |", body)
        self.assertNotIn("| Benchmark |", body)
        self.assertIn("## Parked Work", body)
        self.assertIn("https://github.com/clockblocker/reflect-cpp/pull/208", body)
        curls = self.manifest["pr"].get("comment_urls") or {}
        self.assertIn(f"[Full Queue Index]({curls['agents']})", body)
        self.assertIn(f"[PR Descriptions]({curls['descriptions']})", body)
        self.assertIn(f"[Merged Upstream]({curls['merged']})", body)
        self.assertIn("[Parked Work (#208)][", body)
        self.assertNotIn("## PR Descriptions", body)
        self.assertNotIn("<details>", body)
        self.assertNotIn("<!-- jump-links -->", body)
        self.assertNotIn(TRUNCATED_WOLF_SHA, body)
        self.assertLess(len(body), 8000)

        # Removing pr.comment_urls.descriptions falls back gracefully to plain 'PR Descriptions'.
        no_desc_url = copy.deepcopy(self.manifest)
        no_desc_url["pr"]["comment_urls"].pop("descriptions", None)
        body_fallback = render_pr_body(no_desc_url, QUEUE_DIR)
        self.assertIn(" · PR Descriptions · ", body_fallback)

        # Passing live descriptions URL overrides fallback into a clickable jump link.
        body_all_linked = render_pr_body(
            no_desc_url,
            QUEUE_DIR,
            comment_urls={
                "descriptions": "https://github.com/clockblocker/reflect-cpp/pull/191#issuecomment-9999"
            },
        )
        self.assertIn(
            "[PR Descriptions](https://github.com/clockblocker/reflect-cpp/pull/191#issuecomment-9999)",
            body_all_linked,
        )

        defs, used = _extract_ref_links(body)
        self.assertEqual(used - set(defs.keys()), set())
        self.assertEqual(set(defs.keys()) - used, set())
        self.assertEqual(len(set(defs.values())), len(defs))

    def test_render_descriptions_comment_structure_tiers_links_and_validation(self) -> None:
        parts = render_descriptions_comments(self.manifest, QUEUE_DIR)
        self.assertEqual(parts, render_descriptions_comments(self.manifest, QUEUE_DIR))
        self.assertGreaterEqual(len(parts), 2)
        self.assertEqual(parts[0][0], "<!-- pr-descriptions -->")
        for idx in range(2, len(parts) + 1):
            self.assertEqual(parts[idx - 1][0], f"<!-- pr-descriptions-part-{idx} -->")

        # Single-comment wrapper raises cleanly when multi-part pagination is needed.
        with self.assertRaises(ValueError):
            render_descriptions_comment(self.manifest, QUEUE_DIR)

        # Small subset still renders as a single backwards-compatible comment.
        mini = copy.deepcopy(self.manifest)
        mini["items"] = [it for it in self.manifest["items"] if not it.get("parent")][:3]
        mini["follow_ups"] = []
        single_md = render_descriptions_comment(mini, QUEUE_DIR)
        self.assertIn("<!-- pr-descriptions -->", single_md)
        self.assertIn("## PR Descriptions\n", single_md)
        self.assertLess(len(single_md), GITHUB_COMMENT_MAX_CHARS)

        all_headings: list[str] = []
        all_summaries: list[str] = []
        for idx, (marker, part_md) in enumerate(parts, start=1):
            lines = part_md.splitlines()
            self.assertEqual(lines[0], "> *AI-authored below this line.*")
            self.assertIn(marker, part_md)
            self.assertIn("<!-- generated-from: queue/upstream-queue.json -->", part_md)
            self.assertIn(f"## PR Descriptions (Part {idx}/{len(parts)})", part_md)
            self.assertNotIn(TRUNCATED_WOLF_SHA, part_md)
            self.assertLess(len(part_md), GITHUB_COMMENT_MAX_CHARS)
            self.assertNotIn("fix dangling string_view in rfl::internal::get_type_name_str_view", part_md)

            all_headings.extend(ln for ln in lines if re.match(r"^### \d+\.\s+", ln))
            all_summaries.extend(ln for ln in lines if ln.startswith("<summary>"))

            # Reference link hygiene per comment part (0 undefined, 0 unused, 0 duplicate URLs).
            defs, used = _extract_ref_links(part_md)
            self.assertEqual(used - set(defs.keys()), set())
            self.assertEqual(set(defs.keys()) - used, set())
            self.assertEqual(len(set(defs.values())), len(defs))

        # Merged item d1f84224 stays archived on disk, NOT rendered in active PR descriptions!
        self.assertTrue((QUEUE_DIR / "descriptions" / "d1f84224.md").is_file())

        # All active items rendered with contiguous headings ### 1. .. ### N.
        n_items = len(self.manifest["items"])
        self.assertEqual(len(all_headings), n_items)
        for idx, h in enumerate(all_headings, start=1):
            self.assertTrue(h.startswith(f"### {idx}. "), f"Expected ### {idx}., got {h}")

        # Dynamic tier summaries cover Ranks 1..N across 3+ tiers/continuations with clean human labels (no score text, no #N).
        self.assertGreaterEqual(len(all_summaries), 3)
        self.assertIn("Tier 1 (Ranks 1–", all_summaries[0])
        self.assertIn("Tier 2 (Ranks ", all_summaries[1])
        self.assertIn(f"–{n_items})", all_summaries[-1])
        for s in all_summaries:
            self.assertNotIn("score", s.lower())
            self.assertNotRegex(s, r"#\d+")

        # Validation catches missing pr-header.md, missing description file, and truncated wolf SHA.
        with tempfile.TemporaryDirectory() as tmp:
            qdir = Path(tmp) / "queue"
            (qdir / "descriptions").mkdir(parents=True)
            errs_missing = validate_manifest(self.manifest, queue_dir=qdir)
            self.assertTrue(any("missing required PR header" in e for e in errs_missing), errs_missing)
            self.assertTrue(any("missing PR description file" in e for e in errs_missing), errs_missing)

            (qdir / "pr-header.md").write_text("# Header\n", encoding="utf-8")
            for item in self.manifest["items"]:
                (qdir / "descriptions" / item_description_filename(item)).write_text(
                    "## Problem\n\nok\n", encoding="utf-8"
                )
            self.assertEqual(validate_manifest(self.manifest, queue_dir=qdir), [])

            first_desc = item_description_filename(self.manifest["items"][0])
            (qdir / "descriptions" / first_desc).write_text(
                f"bad link {TRUNCATED_WOLF_SHA}\n", encoding="utf-8"
            )
            errs_wolf = validate_manifest(self.manifest, queue_dir=qdir)
            self.assertTrue(any("truncated 39-char wolf SHA" in e for e in errs_wolf), errs_wolf)

    def test_render_comment_structure_links_and_determinism(self) -> None:
        parts = render_agent_comments(self.manifest)
        self.assertEqual(parts, render_agent_comments(self.manifest))
        self.assertGreaterEqual(len(parts), 1)
        self.assertEqual(parts[0][0], "<!-- for-agents -->")
        for idx, (marker, part_md) in enumerate(parts, start=1):
            if idx >= 2:
                self.assertEqual(marker, f"<!-- for-agents-part-{idx} -->")
            lines = part_md.splitlines()
            self.assertEqual(lines[0], "> *AI-authored below this line.*")
            self.assertIn(marker, part_md)
            self.assertIn("<!-- generated-from: queue/upstream-queue.json -->", part_md)
            self.assertIn("## For Agents — Queue Scoring, Commit Metadata & Verification", part_md)
            self.assertLess(len(part_md), GITHUB_COMMENT_MAX_CHARS)
            defs_p, used_p = _extract_ref_links(part_md)
            self.assertEqual(used_p - set(defs_p.keys()), set(), f"Undefined ref links in part {idx}")
            self.assertEqual(set(defs_p.keys()) - used_p, set(), f"Unused ref links in part {idx}")
            self.assertEqual(len(set(defs_p.values())), len(defs_p))

        # Small queue fits in a single comment via render_agent_comment(); low max_chars forces pagination.
        mini = copy.deepcopy(self.manifest)
        mini["items"] = [it for it in self.manifest["items"] if it.get("parent") is None][:3]
        single_md = render_agent_comment(mini)
        self.assertEqual(single_md, render_agent_comments(mini)[0][1])
        forced_parts = render_agent_comments(self.manifest, queue_dir=QUEUE_DIR, max_chars=24000)
        self.assertGreaterEqual(len(forced_parts), 3)
        for _, fmd in forced_parts:
            self.assertLess(len(fmd), 24000)
            fdefs, fused = _extract_ref_links(fmd)
            self.assertEqual(fused - set(fdefs.keys()), set())
            self.assertEqual(set(fdefs.keys()) - fused, set())

        rendered = "\n\n".join(body for _, body in parts)

        ranked = assign_ranks(self.manifest["items"])
        by_key = {item_key(it): it for _, it in ranked}

        # Collect queue rows alongside the per-part ref definitions that own them.
        rows_with_defs: list[tuple[list[str], dict[str, str]]] = []
        for _, part_md in parts:
            p_defs, _ = _extract_ref_links(part_md)
            for row in _extract_queue_table_rows(part_md):
                rows_with_defs.append((row, p_defs))
        self.assertEqual(len(rows_with_defs), len(self.manifest["items"]))
        self.assertIn(
            "| Rank | Fork PR | Commit(s) | Title | Status | Prod LOC | Score | Parent | Refs |",
            rendered,
        )
        self.assertNotIn("Score (`S+M+D+R`)", rendered)
        pr = self.manifest["pr"]
        upstream_repo = pr.get("upstream_repo") or DEFAULT_UPSTREAM_REPO
        for (rank, item), (cells, defs) in zip(ranked, rows_with_defs):
            self.assertEqual(len(cells), 9, f"Rank {rank} expected 9 columns, got {cells}")
            self.assertEqual(cells[0], f"**{rank}**")
            # Fork PR cell links directly to clockblocker/reflect-cpp#<fork_pr>.
            fpr_match = re.fullmatch(r"\[#(\d+)\]\[([^\]]+)\]", cells[1])
            self.assertIsNotNone(fpr_match, f"Rank {rank} Fork PR cell not linked: {cells[1]}")
            assert fpr_match is not None
            self.assertEqual(int(fpr_match.group(1)), item["fork_pr"])
            expected_fpr_url = f"https://github.com/{pr['repo']}/pull/{item['fork_pr']}"
            self.assertEqual(defs[fpr_match.group(2)], expected_fpr_url)

            # Clean canonical status (no parenthetical status_note clutter).
            self.assertNotIn("*(", cells[4], f"Rank {rank} status_note leaked: {cells[4]}")
            # Clean single-integer score (no est./split/breakdown/+ clutter).
            self.assertRegex(cells[6], r"^\*\*\d+\*\*$", f"Rank {rank} score not clean int: {cells[6]}")

            tip_short, tip_full = item_primary_commit(item)
            expected_commit_url = (
                f"https://github.com/{pr['repo']}/pull/{pr['number']}/commits/{tip_full}"
            )
            commit_match = re.match(r"\[`([0-9a-f]{8})`\]\[([^\]]+)\]", cells[2])
            self.assertIsNotNone(commit_match, f"Rank {rank} Commit cell not linked: {cells[2]}")
            assert commit_match is not None
            self.assertEqual(commit_match.group(1), tip_short)
            self.assertEqual(defs[commit_match.group(2)], expected_commit_url)

            pr_match = re.fullmatch(r"\[(.+)\]\[([^\]]+)\]", cells[3])
            self.assertIsNotNone(pr_match, f"Rank {rank} Title cell not linked: {cells[3]}")
            assert pr_match is not None
            pr_link_url = defs[pr_match.group(2)]
            if item.get("upstream_pr") is not None:
                expected_pr_url = (
                    f"https://github.com/{upstream_repo}/pull/{item['upstream_pr']}"
                )
                self.assertEqual(pr_link_url, expected_pr_url)
            else:
                self.assertEqual(pr_link_url, expected_fpr_url)

            parent_key = item.get("parent")
            if parent_key is not None:
                p_item = by_key[parent_key]
                p_match = re.match(r"\[#(\d+)\]\[([^\]]+)\]", cells[7])
                self.assertIsNotNone(p_match, f"Rank {rank} Parent cell not linked: {cells[7]}")
                assert p_match is not None
                if p_item.get("upstream_pr") is not None:
                    self.assertEqual(int(p_match.group(1)), p_item["upstream_pr"])
                    expected_p_url = (
                        f"https://github.com/{upstream_repo}/pull/{p_item['upstream_pr']}"
                    )
                else:
                    self.assertEqual(int(p_match.group(1)), p_item["fork_pr"])
                    expected_p_url = f"https://github.com/{pr['repo']}/pull/{p_item['fork_pr']}"
                self.assertEqual(defs[p_match.group(2)], expected_p_url)

        # Follow-ups resolve their computed rank dynamically without bare #N auto-linking.
        rank8_pr = ranked[7][1]["fork_pr"]
        with_fu = copy.deepcopy(self.manifest)
        with_fu["follow_ups"] = [{"fork_pr": rank8_pr, "note": "synthetic nit"}]
        rendered_fu = "\n\n".join(body for _, body in render_agent_comments(with_fu))
        self.assertIn(f"- **Rank 8** ([#{rank8_pr}]", rendered_fu)
        self.assertNotIn("- **#8**", rendered_fu)

        # All parked rows appear under section 4 with clean single-integer scores.
        parked_section = rendered.split("### 4. Parked")[1].split("### 5. CI & Sanitizer Checks")[0]
        parked_rows = [
            ln
            for ln in parked_section.splitlines()
            if ln.startswith("| ") and not ln.startswith("| Item |") and not ln.startswith("| :---")
        ]
        self.assertEqual(len(parked_rows), len(self.manifest["parked"]))
        for p_ln in parked_rows:
            p_cells = [c.strip() for c in re.split(r"(?<!\\)\|", p_ln)[1:-1]]
            self.assertRegex(p_cells[1], r"^\*\*\d+\*\*$", f"Parked score not clean int: {p_cells[1]}")

        # Section 5 renders a compact CI & Sanitizer Checks table + 1-line benchmark pointer.
        self.assertNotIn("### 5. Verification Receipts", rendered)
        ci_section = rendered.split("### 5. CI & Sanitizer Checks")[1].split("\n[pr")[0]
        self.assertIn("https://github.com/clockblocker/refl-cpp-workbench/issues/34", ci_section)
        self.assertIn("https://github.com/clockblocker/refl-cpp-workbench/issues/44", ci_section)
        self.assertIn("https://github.com/clockblocker/refl-cpp-workbench/issues/50", ci_section)
        self.assertIn(f"**`upstream-queue` @ `{self.manifest['verification'][0]['sha']}`**", ci_section)
        self.assertIn("| Check | Scope | Result |", ci_section)
        ci_rows = [
            ln
            for ln in ci_section.splitlines()
            if ln.startswith("| **")
        ]
        expected_ci_rows = sum(len(v["checks"]) for v in self.manifest["verification"])
        self.assertEqual(len(ci_rows), expected_ci_rows)
        for c_ln in ci_rows:
            c_cells = [c.strip() for c in re.split(r"(?<!\\)\|", c_ln)[1:-1]]
            self.assertEqual(len(c_cells), 3, f"Expected 3 columns in CI table row: {c_ln}")

        # Missing `context` renders as em-dash `—` in the Scope column.
        no_ctx = copy.deepcopy(self.manifest)
        no_ctx["verification"] = [
            {
                "target": "upstream-queue",
                "sha": "3d33e721",
                "checks": [
                    {"label": "Smoke check", "details": "All PASS."},
                ],
            }
        ]
        rendered_no_ctx = "\n\n".join(body for _, body in render_agent_comments(no_ctx))
        self.assertIn("| **Smoke check** | — | All PASS. |", rendered_no_ctx)

        # Passing queue_dir folds detailed cross-platform benchmark tables into a collapsed section 6.
        bench_parts = render_agent_comments(self.manifest, queue_dir=QUEUE_DIR)
        self.assertEqual(bench_parts, render_agent_comments(self.manifest, queue_dir=QUEUE_DIR))
        self.assertGreaterEqual(len(bench_parts), 2)
        with self.assertRaises(ValueError):
            render_agent_comment(self.manifest, queue_dir=QUEUE_DIR)
        for _, part_md in bench_parts:
            self.assertLess(len(part_md), GITHUB_COMMENT_MAX_CHARS)
            defs_b, used_b = _extract_ref_links(part_md)
            self.assertEqual(used_b - set(defs_b.keys()), set())
            self.assertEqual(set(defs_b.keys()) - used_b, set())
            self.assertEqual(len(set(defs_b.values())), len(defs_b))
        rendered_with_bench = "\n\n".join(body for _, body in bench_parts)
        self.assertIn("### 6. Detailed Benchmark Tables", rendered_with_bench)
        self.assertIn("<details>", rendered_with_bench)
        self.assertIn("</details>", rendered_with_bench)
        self.assertIn("compile_stress_wide.cpp", rendered_with_bench)
        self.assertIn("issuecomment-7349710165", rendered_with_bench)
        self.assertIn("macOS arm64 verification", rendered_with_bench)
        self.assertRegex(rendered_with_bench, r"\*\*\d+\. JSON runtime")
        self.assertNotIn("<picture>", rendered_with_bench)

    def test_no_bare_hash_numbers_in_any_rendered_markdown(self) -> None:
        """Prevent GitHub from auto-linking bare `#N` queue ranks or upstream refs to random fork PRs."""
        outputs = {
            "body": render_pr_body(self.manifest, QUEUE_DIR),
            "merged": render_merged_comment(self.manifest),
        }
        for idx, (_, part_md) in enumerate(render_agent_comments(self.manifest, queue_dir=QUEUE_DIR), start=1):
            outputs[f"agents-part-{idx}"] = part_md
        for idx, (_, part_md) in enumerate(render_descriptions_comments(self.manifest, QUEUE_DIR), start=1):
            outputs[f"descriptions-part-{idx}"] = part_md
        ranked = assign_ranks(self.manifest["items"])
        by_key = {item_key(it): it for _, it in ranked}
        for rank, item in ranked:
            outputs[f"fork-pr-{item['fork_pr']}"] = render_fork_pr_body(
                self.manifest, item, rank, QUEUE_DIR, by_key=by_key
            )
        link_re = re.compile(r"\[(?:`[^`]*`|[^\[\]\\]|\\.)+\](?:\([^)]*\)|\[[^\]]*\])")
        inline_code_re = re.compile(r"`[^`]*`")
        bare_hash_re = re.compile(r"(?<![A-Za-z0-9_/#])#(\d+)\b")

        for name, text in outputs.items():
            hits: list[str] = []
            in_fence = False
            for lineno, line in enumerate(text.splitlines(), start=1):
                if re.match(r"^\s*```", line):
                    in_fence = not in_fence
                    continue
                if in_fence or _REF_DEF_RE.match(line):
                    continue
                cleaned = link_re.sub(" ", line)
                cleaned = inline_code_re.sub(" ", cleaned)
                for m in bare_hash_re.finditer(cleaned):
                    hits.append(f"{name}:L{lineno}: {m.group(0)} in {line.strip()[:120]}")
            self.assertEqual(hits, [], f"Bare #N auto-link hazard(s) in {name}:\n" + "\n".join(hits))

    def test_sync_comment_mocked_check_dry_run_and_mutations(self) -> None:
        agent_parts_bare = render_agent_comments(self.manifest)
        pr_payload = {
            "repository": {
                "pullRequest": {
                    "id": "PR_191",
                    "comments": {
                        "nodes": [
                            {
                                "id": "IC_42" if idx == 0 else f"IC_42{idx + 1}",
                                "url": (
                                    "https://github.com/clockblocker/reflect-cpp/pull/191#issuecomment-42"
                                    if idx == 0
                                    else f"https://github.com/clockblocker/reflect-cpp/pull/191#issuecomment-42{idx + 1}"
                                ),
                                "body": part_body,
                            }
                            for idx, (_, part_body) in enumerate(agent_parts_bare)
                        ],
                        "pageInfo": {"hasNextPage": False, "endCursor": None},
                    },
                }
            }
        }

        with (
            mock.patch("workbench.queue_manifest._queue_gh_transport", return_value="graphql"),
            mock.patch("workbench.queue_manifest._run_gh_graphql", return_value=pr_payload) as m_gh,
        ):
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(sync_comment(self.manifest, check_only=True), 0)
            self.assertEqual(m_gh.call_count, 1)

        drifted = copy.deepcopy(pr_payload)
        drifted["repository"]["pullRequest"]["comments"]["nodes"][0]["body"] = (
            "<!-- for-agents -->\nold body\n"
        )
        with (
            mock.patch("workbench.queue_manifest._queue_gh_transport", return_value="graphql"),
            mock.patch("workbench.queue_manifest._run_gh_graphql", return_value=drifted) as m_gh,
        ):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                self.assertEqual(sync_comment(self.manifest, check_only=True), 1)
                self.assertEqual(sync_comment(self.manifest, dry_run=True), 0)
            self.assertIn("DRIFT [agents]:", buf.getvalue())
            self.assertIn("[dry-run] [agents] Would update", buf.getvalue())
            self.assertEqual(m_gh.call_count, 2)

        update_reply = {
            "updateIssueComment": {
                "issueComment": {
                    "id": "IC_42",
                    "url": "https://github.com/clockblocker/reflect-cpp/pull/191#issuecomment-42",
                }
            }
        }
        with (
            mock.patch("workbench.queue_manifest._queue_gh_transport", return_value="graphql"),
            mock.patch(
                "workbench.queue_manifest._run_gh_graphql", side_effect=[drifted, update_reply]
            ) as m_gh,
        ):
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(sync_comment(self.manifest, check_only=False, dry_run=False), 0)
            self.assertEqual(m_gh.call_count, 2)
            self.assertIn("updateIssueComment", m_gh.call_args_list[1].args[0])

        empty_pr = copy.deepcopy(pr_payload)
        empty_pr["repository"]["pullRequest"]["comments"]["nodes"] = []
        add_replies = [
            {
                "addComment": {
                    "commentEdge": {
                        "node": {
                            "id": f"IC_{99 + idx}",
                            "url": f"https://github.com/clockblocker/reflect-cpp/pull/191#issuecomment-{99 + idx}",
                        }
                    }
                }
            }
            for idx in range(len(agent_parts_bare))
        ]
        with (
            mock.patch("workbench.queue_manifest._queue_gh_transport", return_value="graphql"),
            mock.patch(
                "workbench.queue_manifest._run_gh_graphql", side_effect=[empty_pr, *add_replies]
            ) as m_gh,
        ):
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(sync_comment(self.manifest, check_only=False, dry_run=False), 0)
            self.assertEqual(m_gh.call_count, 1 + len(agent_parts_bare))
            for idx in range(len(agent_parts_bare)):
                self.assertIn("addComment", m_gh.call_args_list[1 + idx].args[0])

        # Multi-target ("all" with queue_dir) checks body (with live jump URLs), paginated descriptions, paginated agents, and merged in 1 GraphQL fetch.
        live_desc_url = "https://github.com/clockblocker/reflect-cpp/pull/191#issuecomment-41"
        live_desc2_url = "https://github.com/clockblocker/reflect-cpp/pull/191#issuecomment-412"
        live_agents_url = "https://github.com/clockblocker/reflect-cpp/pull/191#issuecomment-42"
        live_merged_url = "https://github.com/clockblocker/reflect-cpp/pull/191#issuecomment-43"
        desc_parts = render_descriptions_comments(self.manifest, QUEUE_DIR)
        agent_parts = render_agent_comments(self.manifest, queue_dir=QUEUE_DIR)
        all_payload = {
            "repository": {
                "pullRequest": {
                    "id": "PR_191",
                    "url": "https://github.com/clockblocker/reflect-cpp/pull/191",
                    "body": render_pr_body(
                        self.manifest,
                        QUEUE_DIR,
                        comment_urls={
                            "descriptions": live_desc_url,
                            "agents": live_agents_url,
                            "merged": live_merged_url,
                        },
                    ),
                    "comments": {
                        "nodes": [
                            *[
                                {
                                    "id": "IC_41" if idx == 0 else f"IC_41{idx + 1}",
                                    "url": (
                                        live_desc_url
                                        if idx == 0
                                        else f"https://github.com/clockblocker/reflect-cpp/pull/191#issuecomment-41{idx + 1}"
                                    ),
                                    "body": part_body,
                                }
                                for idx, (_, part_body) in enumerate(desc_parts)
                            ],
                            *[
                                {
                                    "id": "IC_42" if idx == 0 else f"IC_42{idx + 1}",
                                    "url": (
                                        live_agents_url
                                        if idx == 0
                                        else f"https://github.com/clockblocker/reflect-cpp/pull/191#issuecomment-42{idx + 1}"
                                    ),
                                    "body": part_body,
                                }
                                for idx, (_, part_body) in enumerate(agent_parts)
                            ],
                            {
                                "id": "IC_43",
                                "url": live_merged_url,
                                "body": render_merged_comment(self.manifest),
                            },
                        ],
                        "pageInfo": {"hasNextPage": False, "endCursor": None},
                    },
                }
            }
        }
        with (
            mock.patch("workbench.queue_manifest._queue_gh_transport", return_value="graphql"),
            mock.patch("workbench.queue_manifest._run_gh_graphql", return_value=all_payload) as m_gh,
        ):
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(
                    sync_comment(self.manifest, check_only=True, target="all", queue_dir=QUEUE_DIR),
                    0,
                )
            self.assertEqual(m_gh.call_count, 1)

        # Creating missing descriptions comments runs BEFORE body update so body gets Part 1's URL
        # and manifest_path caches pr.comment_urls.descriptions!
        missing_desc_payload = copy.deepcopy(all_payload)
        missing_desc_payload["repository"]["pullRequest"]["body"] = "old body\n"
        missing_desc_payload["repository"]["pullRequest"]["comments"]["nodes"] = (
            missing_desc_payload["repository"]["pullRequest"]["comments"]["nodes"][len(desc_parts):]
        )
        new_desc_url = "https://github.com/clockblocker/reflect-cpp/pull/191#issuecomment-5555"
        add_desc_replies = [
            {
                "addComment": {
                    "commentEdge": {
                        "node": {
                            "id": f"IC_{5555 + idx}",
                            "url": (
                                new_desc_url
                                if idx == 0
                                else f"https://github.com/clockblocker/reflect-cpp/pull/191#issuecomment-{5555 + idx}"
                            ),
                        }
                    }
                }
            }
            for idx in range(len(desc_parts))
        ]
        update_pr_ok = {
            "updatePullRequest": {
                "pullRequest": {
                    "id": "PR_191",
                    "url": "https://github.com/clockblocker/reflect-cpp/pull/191",
                }
            }
        }
        with tempfile.TemporaryDirectory() as tmp:
            tmp_manifest = Path(tmp) / "upstream-queue.json"
            tmp_manifest.write_text(MANIFEST_PATH.read_text(encoding="utf-8"), encoding="utf-8")
            with (
                mock.patch("workbench.queue_manifest._queue_gh_transport", return_value="graphql"),
                mock.patch(
                    "workbench.queue_manifest._run_gh_graphql",
                    side_effect=[missing_desc_payload, *add_desc_replies, update_pr_ok],
                ) as m_gh,
            ):
                with contextlib.redirect_stdout(io.StringIO()):
                    rc = sync_comment(
                        self.manifest,
                        check_only=False,
                        target="all",
                        queue_dir=QUEUE_DIR,
                        manifest_path=tmp_manifest,
                    )
                self.assertEqual(rc, 0)
                self.assertEqual(m_gh.call_count, 2 + len(desc_parts))
                for idx in range(len(desc_parts)):
                    self.assertIn("addComment", m_gh.call_args_list[1 + idx].args[0])
                self.assertIn("updatePullRequest", m_gh.call_args_list[1 + len(desc_parts)].args[0])
                self.assertIn(new_desc_url, m_gh.call_args_list[1 + len(desc_parts)].args[1]["body"])
            persisted = load_manifest(tmp_manifest)
            self.assertEqual(persisted["pr"]["comment_urls"]["descriptions"], new_desc_url)

        # Mocked descriptions drift -> check_only=1, sync calls updateIssueComment on IC_41.
        drifted_desc = copy.deepcopy(all_payload)
        drifted_desc["repository"]["pullRequest"]["comments"]["nodes"][0]["body"] = (
            "<!-- pr-descriptions -->\nold descriptions\n"
        )
        with (
            mock.patch("workbench.queue_manifest._queue_gh_transport", return_value="graphql"),
            mock.patch(
                "workbench.queue_manifest._run_gh_graphql", side_effect=[drifted_desc, update_reply]
            ) as m_gh,
        ):
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(
                    sync_comment(
                        self.manifest, check_only=False, target="descriptions", queue_dir=QUEUE_DIR
                    ),
                    0,
                )
            self.assertEqual(m_gh.call_count, 2)
            self.assertIn("updateIssueComment", m_gh.call_args_list[1].args[0])

        # Mocked body drift -> check_only returns 1, dry_run returns 0, sync calls updatePullRequest.
        drifted_body = copy.deepcopy(all_payload)
        drifted_body["repository"]["pullRequest"]["body"] = "stale pr body\n"
        update_pr_reply = {
            "updatePullRequest": {
                "pullRequest": {
                    "id": "PR_191",
                    "url": "https://github.com/clockblocker/reflect-cpp/pull/191",
                }
            }
        }
        with (
            mock.patch("workbench.queue_manifest._queue_gh_transport", return_value="graphql"),
            mock.patch("workbench.queue_manifest._run_gh_graphql", return_value=drifted_body),
        ):
            buf_body = io.StringIO()
            with contextlib.redirect_stdout(buf_body):
                self.assertEqual(
                    sync_comment(self.manifest, check_only=True, target="body", queue_dir=QUEUE_DIR),
                    1,
                )
                self.assertEqual(
                    sync_comment(self.manifest, dry_run=True, target="body", queue_dir=QUEUE_DIR),
                    0,
                )
            self.assertIn("DRIFT [body]:", buf_body.getvalue())
            self.assertIn("[dry-run] [body] Would update PR description", buf_body.getvalue())

        with (
            mock.patch("workbench.queue_manifest._queue_gh_transport", return_value="graphql"),
            mock.patch(
                "workbench.queue_manifest._run_gh_graphql", side_effect=[drifted_body, update_pr_reply]
            ) as m_gh,
        ):
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(
                    sync_comment(self.manifest, check_only=False, target="body", queue_dir=QUEUE_DIR),
                    0,
                )
            self.assertEqual(m_gh.call_count, 2)
            self.assertIn("updatePullRequest", m_gh.call_args_list[1].args[0])

    def test_cli_validate_and_render_smoke(self) -> None:
        # Bare `wb.py queue` prints pretty grouped help text (exit 0).
        res_help = subprocess.run(
            [sys.executable, str(ROOT / "wb.py"), "queue"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(res_help.returncode, 0, res_help.stderr)
        for snippet in (
            "Commands:",
            "Defaults:",
            "Examples:",
            "refl-wb queue sync",
            "refl-wb queue render body",
        ):
            self.assertIn(snippet, res_help.stdout)

        # Zero-flag `wb.py queue validate` auto-detects `.work/reflect-cpp/mirror.git`.
        res_val = subprocess.run(
            [sys.executable, str(ROOT / "wb.py"), "queue", "validate"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(res_val.returncode, 0, res_val.stderr)
        self.assertIn("OK:", res_val.stdout)
        if MIRROR_PATH.exists():
            self.assertIn("matches origin/main..origin/upstream-queue", res_val.stdout)

        # `--no-git` explicitly skips the git cross-check.
        res_nogit = subprocess.run(
            [sys.executable, str(ROOT / "wb.py"), "queue", "validate", "--no-git"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(res_nogit.returncode, 0, res_nogit.stderr)
        self.assertIn("OK:", res_nogit.stdout)
        self.assertNotIn("matches origin/main..origin/upstream-queue", res_nogit.stdout)

        with tempfile.TemporaryDirectory() as tmp:
            # Missing default mirror gracefully skips git check with a 1-line note on stderr.
            res_missing_mirror = subprocess.run(
                [sys.executable, str(ROOT / "wb.py"), "--work-dir", tmp, "queue", "validate"],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res_missing_mirror.returncode, 0, res_missing_mirror.stderr)
            self.assertIn("skipping git cross-check", res_missing_mirror.stderr)

            out_file = Path(tmp) / "rendered.md"
            res_render = subprocess.run(
                [sys.executable, str(ROOT / "wb.py"), "queue", "render", "-o", str(out_file)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res_render.returncode, 0, res_render.stderr)
            text = out_file.read_text(encoding="utf-8")
            self.assertTrue(text.startswith("> *AI-authored below this line.*"))
            self.assertIn("<!-- for-agents -->", text)
            for part_md in text.split("\n\n---\n\n> *AI-authored below this line.*"):
                self.assertLess(len(part_md), GITHUB_COMMENT_MAX_CHARS)

            # Positional render target `wb.py queue render body` works cleanly (and conflicts fail with rc=2).
            res_body_pos = subprocess.run(
                [sys.executable, str(ROOT / "wb.py"), "queue", "render", "body"],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res_body_pos.returncode, 0, res_body_pos.stderr)
            self.assertIn("## Highlights", res_body_pos.stdout)
            self.assertNotIn("## PR Descriptions", res_body_pos.stdout)

            res_conflict = subprocess.run(
                [sys.executable, str(ROOT / "wb.py"), "queue", "render", "body", "--target", "agents"],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res_conflict.returncode, 2)
            self.assertIn("not both", res_conflict.stderr)

            # CLI render --target body and --target descriptions work end-to-end.
            res_body = subprocess.run(
                [sys.executable, str(ROOT / "wb.py"), "queue", "render", "--target", "body"],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res_body.returncode, 0, res_body.stderr)
            self.assertTrue(res_body.stdout.startswith("> *AI-authored below this line.*"))
            self.assertIn("## Highlights", res_body.stdout)
            self.assertIn("## Parked Work", res_body.stdout)
            self.assertNotIn("## PR Descriptions", res_body.stdout)
            self.assertLess(len(res_body.stdout), 20000)

            res_desc = subprocess.run(
                [sys.executable, str(ROOT / "wb.py"), "queue", "render", "--target", "descriptions"],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res_desc.returncode, 0, res_desc.stderr)
            self.assertTrue(res_desc.stdout.startswith("> *AI-authored below this line.*"))
            self.assertIn("<!-- pr-descriptions -->", res_desc.stdout)

            # CLI mark-merged + render --target merged on a temp manifest copy.
            pr801_item = next(it for it in self.manifest["items"] if it.get("upstream_pr") == 801)
            pr801_key = item_key(pr801_item)
            pr801_sha, _ = item_primary_commit(pr801_item)
            pr801_child = next(
                item_key_label(item_key(it))
                for it in self.manifest["items"]
                if it.get("parent") == pr801_key
            )
            tmp_manifest = Path(tmp) / "queue.json"
            tmp_manifest.write_text(MANIFEST_PATH.read_text(encoding="utf-8"), encoding="utf-8")
            res_mm = subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "wb.py"),
                    "queue",
                    "mark-merged",
                    pr801_sha,
                    "--merged-at",
                    "2026-11-30",
                    "--manifest",
                    str(tmp_manifest),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res_mm.returncode, 0, res_mm.stderr)
            self.assertIn(f"Marked {item_key_label(pr801_key)} (#801", res_mm.stdout)
            self.assertIn(f"unblocked children: {pr801_child}", res_mm.stdout)

            res_merged_render = subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "wb.py"),
                    "queue",
                    "render",
                    "--target",
                    "merged",
                    "--manifest",
                    str(tmp_manifest),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res_merged_render.returncode, 0, res_merged_render.stderr)
            self.assertIn("<!-- merged-upstream -->", res_merged_render.stdout)
            self.assertIn("[#804][pr804]", res_merged_render.stdout)
            self.assertIn("[#801][pr801]", res_merged_render.stdout)

            bad_file = Path(tmp) / "bad.json"
            bad = copy.deepcopy(self.manifest)
            scored = next(it for it in bad["items"] if "S" in it["score"])
            scored["score"]["S"] = 99
            bad_file.write_text(json.dumps(bad), encoding="utf-8")
            res_bad = subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "wb.py"),
                    "queue",
                    "validate",
                    "--manifest",
                    str(bad_file),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res_bad.returncode, 1)
            self.assertIn("score.S", res_bad.stderr)

    def test_pr_keyed_multi_commit_topo_sort_and_fork_pr_sync(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            repo.mkdir()
            env = {
                "GIT_AUTHOR_NAME": "Test",
                "GIT_AUTHOR_EMAIL": "test@example.com",
                "GIT_COMMITTER_NAME": "Test",
                "GIT_COMMITTER_EMAIL": "test@example.com",
            }
            subprocess.run(["git", "init", "-b", "main", str(repo)], check=True, capture_output=True)
            (repo / "f.txt").write_text("base\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(repo), "add", "f.txt"], check=True, capture_output=True)
            subprocess.run(
                ["git", "-C", str(repo), "commit", "-m", "base"],
                check=True,
                capture_output=True,
                env=env,
            )
            subprocess.run(
                ["git", "-C", str(repo), "checkout", "-b", "queue"],
                check=True,
                capture_output=True,
            )
            shas: list[str] = []
            for idx in (1, 2, 3):
                (repo / "f.txt").write_text(f"c{idx}\n", encoding="utf-8")
                subprocess.run(["git", "-C", str(repo), "add", "f.txt"], check=True, capture_output=True)
                subprocess.run(
                    ["git", "-C", str(repo), "commit", "-m", f"commit {idx}"],
                    check=True,
                    capture_output=True,
                    env=env,
                )
                shas.append(
                    subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"], text=True).strip()
                )
            subprocess.run(["git", "-C", str(repo), "branch", "pr-parent", shas[1]], check=True)
            subprocess.run(["git", "-C", str(repo), "branch", "pr-child", shas[2]], check=True)

            qdir = Path(tmp) / "queue"
            (qdir / "descriptions").mkdir(parents=True)
            (qdir / "pr-header.md").write_text("# Queue\n", encoding="utf-8")
            (qdir / "descriptions" / "pr-301.md").write_text(
                "## Problem\n\nParent problem.\n\n## Summary\n\n- Two commits.\n", encoding="utf-8"
            )
            (qdir / "descriptions" / "pr-302.md").write_text(
                "## Problem\n\nChild problem.\n\n## Summary\n\n- Builds on parent.\n", encoding="utf-8"
            )

            mini = copy.deepcopy(self.manifest)
            mini["pr"]["base"] = "main"
            mini["pr"]["branch"] = "queue"
            mini["merged"] = []
            mini["follow_ups"] = []
            mini["items"] = [
                {
                    "fork_pr": 302,
                    "branch": "pr-child",
                    "commits": [{"commit": shas[2][:8], "full_sha": shas[2]}],
                    "title": "Child PR",
                    "status": "Ready",
                    "prod_loc": "+2/-0",
                    "files": 1,
                    "score": {"total": 95, "S": 30, "M": 25, "D": 25, "R": 15},
                    "parent": 301,
                    "refs": [],
                },
                {
                    "fork_pr": 301,
                    "branch": "pr-parent",
                    "commits": [
                        {"commit": shas[0][:8], "full_sha": shas[0]},
                        {"commit": shas[1][:8], "full_sha": shas[1]},
                    ],
                    "title": "Multi-commit parent PR",
                    "status": "Ready",
                    "prod_loc": "+5/-1",
                    "files": 2,
                    "score": {"total": 80, "S": 25, "M": 20, "D": 20, "R": 15},
                    "refs": [],
                },
            ]

            git_dir = repo / ".git"
            self.assertEqual(validate_manifest(mini, git_dir=git_dir, queue_dir=qdir), [])

            # Score-prioritized topo sort puts lower-score parent (#301) ahead of higher-score child (#302).
            ranked = assign_ranks(mini["items"])
            self.assertEqual([(r, it["fork_pr"]) for r, it in ranked], [(1, 301), (2, 302)])

            # Out-of-order commits within a multi-commit PR fail git cross-check.
            bad_order = copy.deepcopy(mini)
            bad_order["items"][1]["commits"].reverse()
            errs = validate_manifest(bad_order, git_dir=git_dir, queue_dir=qdir)
            self.assertTrue(any("out of git order" in e for e in errs), errs)

            # Rendered fork PR bodies include multi-commit links and Stacked-on banner.
            body_301 = render_fork_pr_body(mini, ranked[0][1], 1, qdir)
            body_302 = render_fork_pr_body(mini, ranked[1][1], 2, qdir)
            self.assertIn(shas[0][:8], body_301)
            self.assertIn(shas[1][:8], body_301)
            self.assertIn("> **Stacked on:** [#301]", body_302)
            self.assertIn("`pr-parent`", body_302)

            # Agent comment annotates multi-commit PR with *(+1)*.
            agents_md = render_agent_comment(mini)
            self.assertIn("*(+1)*", agents_md)

            # Mocked batched sync_fork_prs detects drift on #302 and updates only #302.
            batch_resp = {
                "repository": {
                    "pr301": {
                        "id": "PR_301",
                        "url": "https://github.com/clockblocker/reflect-cpp/pull/301",
                        "body": body_301,
                        "baseRefName": "main",
                        "headRefName": "pr-parent",
                        "state": "OPEN",
                    },
                    "pr302": {
                        "id": "PR_302",
                        "url": "https://github.com/clockblocker/reflect-cpp/pull/302",
                        "body": "stale child body\n",
                        "baseRefName": "pr-parent",
                        "headRefName": "pr-child",
                        "state": "OPEN",
                    },
                }
            }
            update_resp = {
                "updatePullRequest": {
                    "pullRequest": {
                        "id": "PR_302",
                        "url": "https://github.com/clockblocker/reflect-cpp/pull/302",
                    }
                }
            }
            with (
                mock.patch("workbench.queue_manifest._queue_gh_transport", return_value="graphql"),
                mock.patch("workbench.queue_manifest._run_gh_graphql", return_value=batch_resp),
            ):
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(sync_fork_prs(mini, queue_dir=qdir, check_only=True), 1)
            with (
                mock.patch("workbench.queue_manifest._queue_gh_transport", return_value="graphql"),
                mock.patch(
                    "workbench.queue_manifest._run_gh_graphql", side_effect=[batch_resp, update_resp]
                ) as m_gh,
            ):
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(sync_fork_prs(mini, queue_dir=qdir, check_only=False), 0)
                self.assertEqual(m_gh.call_count, 2)
                self.assertEqual(m_gh.call_args_list[1].args[1]["pullRequestId"], "PR_302")

    def test_preserve_human_prefix_above_ai_marker(self) -> None:
        from workbench.queue_manifest import _preserve_human_prefix

        rendered = "> *AI-authored below this line.*\n\n## Problem\nNew body.\n"
        live_with_human = (
            "My custom note above the line.\n\n"
            "> *AI-authored below this line.*\n\n## Problem\nOld body.\n"
        )
        merged = _preserve_human_prefix(live_with_human, rendered)
        self.assertTrue(merged.startswith("My custom note above the line.\n\n> *AI-authored below this line.*"))
        self.assertIn("New body.", merged)
        self.assertNotIn("Old body.", merged)
        # No human prefix -> unchanged
        self.assertEqual(_preserve_human_prefix(rendered, rendered), rendered)
        self.assertEqual(_preserve_human_prefix("legacy body without marker", rendered), rendered)

    def test_queue_manifest_reexports_pr_audit_api(self) -> None:
        from workbench.queue_manifest import (
            audit_description_text,
            audit_diff_static,
            format_audit_findings,
        )

        findings = audit_description_text(
            "Adds tests in `tests/json/test_fake.cpp`.",
            pr_label="#999",
            diff_files=["include/rfl/AllOf.hpp"],
        )
        self.assertTrue(any(f.code == "FAKE_TEST_CLAIM" for f in findings))
        self.assertIn("FAKE_TEST_CLAIM", format_audit_findings(findings))
        self.assertEqual(audit_diff_static("", [], pr_label="#999"), [])


if __name__ == "__main__":
    unittest.main()
