from __future__ import annotations

import contextlib
import copy
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from workbench.config import load_corpus
from workbench.env import HostResources
from workbench.gh_cli import (
    bgh_supports,
    clear_capability_cache,
    detect_auth_token,
    detect_github_cli_status,
    preferred_gh_cli,
    run_bgh,
)
from workbench.queue_manifest import (
    fetch_queue_status,
    format_queue_status,
    load_manifest,
    render_descriptions_comments,
    render_pr_body,
    sync_comment,
    sync_fork_prs,
)
from workbench.tracked_bench import (
    publish_tracked_bench,
    render_consumer_issue_body,
    render_consumer_receipt_comment,
    resolve_baseline_cache,
    write_tracked_bench_artifacts,
)
from tests.test_tracked_bench import _make_sample_payload

MANIFEST_PATH = ROOT / "queue" / "upstream-queue.json"
QUEUE_DIR = ROOT / "queue"


class TestGhCliHelpers(unittest.TestCase):
    def setUp(self) -> None:
        clear_capability_cache()

    def tearDown(self) -> None:
        clear_capability_cache()

    def test_preferred_cli_and_capability_probes(self) -> None:
        with (
            mock.patch("workbench.gh_cli.find_bgh", return_value="/usr/local/bin/bgh"),
            mock.patch("workbench.gh_cli.find_gh", return_value="/usr/bin/gh"),
        ):
            self.assertEqual(preferred_gh_cli(), ("bgh", "/usr/local/bin/bgh"))

        with (
            mock.patch("workbench.gh_cli.find_bgh", return_value=None),
            mock.patch("workbench.gh_cli.find_gh", return_value="/usr/bin/gh"),
        ):
            self.assertEqual(preferred_gh_cli(), ("gh", "/usr/bin/gh"))

        help_top = "SUBCOMMANDS\n  get\n  sync    Declarative sync\n  auth    Auth helper\n"
        help_list = "FLAGS\n  --all   Paginate up to 500\n  --marker string  Body filter\n"

        def fake_probe(exe: str, subargs: list[str], env: Any = None) -> str:
            return help_list if subargs == ["issue", "list"] else help_top

        with mock.patch("workbench.gh_cli._probe_help", side_effect=fake_probe) as m_probe:
            self.assertTrue(bgh_supports("sync", exe="/fake/bgh"))
            self.assertTrue(bgh_supports("auth", exe="/fake/bgh"))
            self.assertFalse(bgh_supports("api", exe="/fake/bgh"))
            self.assertTrue(bgh_supports("issue-list-all", exe="/fake/bgh"))
            self.assertTrue(bgh_supports("issue-list-marker", exe="/fake/bgh"))
            # Cached on repeat call
            count_before = m_probe.call_count
            self.assertTrue(bgh_supports("sync", exe="/fake/bgh"))
            self.assertEqual(m_probe.call_count, count_before)

    def test_run_bgh_formats_structured_json_errors(self) -> None:
        err_json = json.dumps(
            {
                "error": "GitHubAuthError",
                "message": "No GitHub authentication token found.",
                "hint": "Set GH_TOKEN.",
            }
        )
        fake_proc = subprocess.CompletedProcess(
            args=["bgh", "get", "1"], returncode=1, stdout=err_json, stderr=""
        )
        with mock.patch("workbench.gh_cli.subprocess.run", return_value=fake_proc):
            with self.assertRaises(RuntimeError) as ctx:
                run_bgh(["get", "1"], exe="bgh")
        self.assertIn("GitHubAuthError: No GitHub authentication token found.", str(ctx.exception))
        self.assertIn("Set GH_TOKEN.", str(ctx.exception))

    def test_detect_auth_token_prefers_bgh_then_gh(self) -> None:
        # Already set -> None (no override)
        self.assertIsNone(detect_auth_token({"GH_TOKEN": "already"}))
        # BETTER_GH_TOKEN propagated
        self.assertEqual(detect_auth_token({"BETTER_GH_TOKEN": "bgh-tok"}), "bgh-tok")
        # bgh auth token preferred over gh auth token
        with (
            mock.patch("workbench.gh_cli.find_bgh", return_value="/fake/bgh"),
            mock.patch("workbench.gh_cli.bgh_supports", return_value=True),
            mock.patch("workbench.gh_cli.subprocess.check_output", return_value="tok_from_bgh\n") as m_co,
        ):
            self.assertEqual(detect_auth_token({}), "tok_from_bgh")
            self.assertEqual(m_co.call_args.args[0], ["/fake/bgh", "auth", "token"])

        # Falls back to gh auth token when bgh lacks auth subcommand
        with (
            mock.patch("workbench.gh_cli.find_bgh", return_value="/fake/bgh"),
            mock.patch("workbench.gh_cli.bgh_supports", return_value=False),
            mock.patch("workbench.gh_cli.find_gh", return_value="/fake/gh"),
            mock.patch("workbench.gh_cli.subprocess.check_output", return_value="tok_from_gh\n") as m_co,
        ):
            self.assertEqual(detect_auth_token({}), "tok_from_gh")
            self.assertEqual(m_co.call_args.args[0], ["/fake/gh", "auth", "token"])

    def test_detect_github_cli_status_reports_bgh_auth_rate_limit(self) -> None:
        auth_payload = {
            "authenticated": True,
            "login": "clockblocker",
            "source": "env:GH_TOKEN",
            "rateLimit": {"remaining": 4980, "limit": 5000},
        }
        with (
            mock.patch("workbench.gh_cli.find_bgh", return_value="/bin/bgh"),
            mock.patch("workbench.gh_cli.find_gh", return_value=None),
            mock.patch("workbench.gh_cli.probe_cli_version", return_value="bgh v0.5.0"),
            mock.patch("workbench.gh_cli.bgh_supports", return_value=True),
            mock.patch("workbench.gh_cli.run_bgh_json", return_value=auth_payload),
        ):
            status = detect_github_cli_status({})
        self.assertEqual(status["preferred"], "bgh")
        self.assertEqual(status["bgh_version"], "bgh v0.5.0")
        self.assertEqual(status["auth_status"], "authenticated")
        self.assertIn("@clockblocker", status["auth_detail"])
        self.assertIn("4980/5000", status["auth_detail"])


class TestTrackedBenchBghPath(unittest.TestCase):
    def test_publish_and_batched_baseline_reuse_via_bgh(self) -> None:
        cand_sha = "3d33e7218cca1111111111111111111111111111"
        payload = _make_sample_payload(cand_sha=cand_sha)
        issues_db: dict[int, dict[str, Any]] = {
            46: {
                "number": 46,
                "title": "Tracked Benchmarks: slang-server",
                "url": "https://github.com/clockblocker/refl-cpp-workbench/issues/46",
                "body": render_consumer_issue_body(payload["consumers"]["slang-server"]),
            }
        }
        comments_db: dict[int, list[dict[str, Any]]] = {46: [], 34: []}
        next_issue = [47]
        next_comment = [900]
        calls: list[list[str]] = []

        def fake_bgh_json(args: list[str], *, input_text: str | None = None) -> Any:
            calls.append(list(args))
            if args[:2] == ["issue", "list"]:
                return list(issues_db.values())
            if args[:2] == ["issue", "create"]:
                assert input_text is not None
                title = args[args.index("--title") + 1]
                num = next_issue[0]
                next_issue[0] += 1
                url = f"https://github.com/clockblocker/refl-cpp-workbench/issues/{num}"
                issues_db[num] = {"number": num, "title": title, "url": url, "body": input_text}
                comments_db[num] = []
                return issues_db[num]
            if args[:2] == ["issue", "edit"]:
                assert input_text is not None
                num = int(args[2])
                issues_db[num]["body"] = input_text
                return {"updated": True, "number": num, "url": issues_db[num]["url"]}
            if args[:2] == ["issue", "comment"]:
                assert input_text is not None
                num = int(args[2])
                marker = args[args.index("--marker") + 1]
                for c in comments_db.setdefault(num, []):
                    if marker in c["body"]:
                        c["body"] = input_text
                        return {"id": c["id"], "url": c["url"], "updated": True}
                cid = f"IC_{next_comment[0]}"
                next_comment[0] += 1
                c_url = f"https://github.com/clockblocker/refl-cpp-workbench/issues/{num}#issuecomment-{next_comment[0]}"
                rec = {"id": cid, "url": c_url, "body": input_text}
                comments_db[num].append(rec)
                return {"id": cid, "url": c_url, "updated": False}
            if args[0] == "get":
                nums = [int(tok) for tok in args[1].split(",")]
                return [
                    {
                        "kind": "issue",
                        "number": n,
                        "url": issues_db[n]["url"],
                        "comments": comments_db.get(n, []),
                    }
                    for n in nums
                    if n in issues_db
                ]
            raise AssertionError(f"Unexpected bgh call: {args}")

        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp) / "run"
            json_path = write_tracked_bench_artifacts(run_dir, payload)
            with (
                mock.patch("workbench.tracked_bench._use_bgh", return_value=True),
                mock.patch("workbench.tracked_bench.bgh_supports", return_value=True),
                mock.patch("workbench.tracked_bench._run_bgh_json", side_effect=fake_bgh_json),
            ):
                with contextlib.redirect_stdout(io.StringIO()):
                    publish_tracked_bench(
                        payload, summary_issue=34, dry_run=False, json_path=json_path
                    )
                # Verify --all and --marker were passed when bgh supports them
                self.assertIn("--all", calls[0])
                self.assertIn("--marker", calls[0])
                # Replay is idempotent via `bgh issue comment --upsert`
                with contextlib.redirect_stdout(io.StringIO()):
                    publish_tracked_bench(
                        payload, summary_issue=34, dry_run=False, json_path=json_path
                    )
            self.assertEqual(len(issues_db), 3)
            self.assertEqual(len(comments_db[46]), 1)
            self.assertEqual(len(comments_db[34]), 1)

            # Now verify batched 1-call `bgh get` baseline reuse across multiple consumers!
            calls.clear()
            corpus = load_corpus(ROOT)
            host = HostResources(
                cpu_count=8,
                total_ram_gib=16.0,
                available_ram_gib=9.0,
                usable_ram_gib=7.2,
                free_disk_gib=20.0,
            )
            empty_results = Path(tmp) / "empty"
            empty_results.mkdir()
            with (
                mock.patch("workbench.tracked_bench._use_bgh", return_value=True),
                mock.patch("workbench.tracked_bench.bgh_supports", return_value=False),
                mock.patch("workbench.tracked_bench._run_bgh_json", side_effect=fake_bgh_json),
            ):
                hits, misses = resolve_baseline_cache(
                    targets=[corpus.targets["synthetic"], corpus.targets["slang-server"]],
                    base_sha=cand_sha,
                    base_ref=cand_sha,
                    machine=payload["provenance"]["machine"],
                    compiler=payload["provenance"]["toolchain"]["compiler"],
                    build_type="Release",
                    requested_jobs=2,
                    host=host,
                    ccache_state="off",
                    vcpkg_state="off (not found)",
                    cmake_args=[],
                    skip_tests=False,
                    results_dir=empty_results,
                    reuse_from_github=True,
                )
            self.assertEqual(misses, {})
            self.assertEqual(set(hits.keys()), {"synthetic", "slang-server"})
            # Exactly 2 bgh calls total: 1 issue list + 1 batched `bgh get 46,47 --comments all`!
            get_calls = [c for c in calls if c[0] == "get"]
            self.assertEqual(len(get_calls), 1)
            self.assertEqual(get_calls[0][1], "46,47")
            self.assertIn("--comments", get_calls[0])


class TestQueueManifestBghPaths(unittest.TestCase):
    def setUp(self) -> None:
        self.manifest = load_manifest(MANIFEST_PATH)

    def test_sync_comment_via_bgh_sync_persists_urls(self) -> None:
        desc_parts = render_descriptions_comments(self.manifest, QUEUE_DIR)
        new_desc_url = "https://github.com/clockblocker/reflect-cpp/pull/209#issuecomment-7777"
        calls: list[dict[str, Any]] = []

        def fake_sync(plan: dict[str, Any], *, check_only: bool = False, dry_run: bool = False):
            calls.append(plan)
            item = plan["items"][0]
            if "comments" in item:
                results = [
                    {
                        "repo": plan["repo"],
                        "number": item["number"],
                        "target": f"comment:{c['label']}",
                        "id": f"IC_{idx}",
                        "url": new_desc_url if c["label"] == "descriptions" else f"https://github.com/clockblocker/reflect-cpp/pull/209#issuecomment-{8000 + idx}",
                        "action": "created" if c["label"] == "descriptions" else "unchanged",
                    }
                    for idx, c in enumerate(item["comments"])
                ]
                return 0, {"dryRun": dry_run, "check": check_only, "hasDrift": False, "results": results}
            return 0, {
                "dryRun": dry_run,
                "check": check_only,
                "hasDrift": False,
                "results": [
                    {
                        "repo": plan["repo"],
                        "number": item["number"],
                        "target": "body",
                        "id": "PR_209",
                        "url": "https://github.com/clockblocker/reflect-cpp/pull/209",
                        "action": "updated",
                    }
                ],
            }

        with tempfile.TemporaryDirectory() as tmp:
            tmp_manifest = Path(tmp) / "upstream-queue.json"
            tmp_manifest.write_text(MANIFEST_PATH.read_text(encoding="utf-8"), encoding="utf-8")
            with (
                mock.patch("workbench.queue_manifest._queue_gh_transport", return_value="bgh-sync"),
                mock.patch("workbench.queue_manifest._run_bgh_sync_plan", side_effect=fake_sync),
            ):
                with contextlib.redirect_stdout(io.StringIO()):
                    rc = sync_comment(
                        self.manifest,
                        target="all",
                        queue_dir=QUEUE_DIR,
                        manifest_path=tmp_manifest,
                    )
            self.assertEqual(rc, 0)
            self.assertEqual(len(calls), 2)  # 1 comments batch + 1 body sync with discovered URLs
            self.assertIn(new_desc_url, calls[1]["items"][0]["body"])
            persisted = load_manifest(tmp_manifest)
            self.assertEqual(persisted["pr"]["comment_urls"]["descriptions"], new_desc_url)

    def test_sync_fork_prs_via_bgh_sync_single_call(self) -> None:
        mini = copy.deepcopy(self.manifest)
        sample_item = next(it for it in mini["items"] if isinstance(it.get("fork_pr"), int))
        fp = sample_item["fork_pr"]

        def fake_sync(plan: dict[str, Any], *, check_only: bool = False, dry_run: bool = False):
            return (
                1 if check_only else 0,
                {
                    "dryRun": dry_run,
                    "check": check_only,
                    "hasDrift": check_only,
                    "results": [
                        {
                            "repo": plan["repo"],
                            "number": fp,
                            "target": "body",
                            "id": f"PR_{fp}",
                            "url": f"https://github.com/{plan['repo']}/pull/{fp}",
                            "action": "drifted" if check_only else "updated",
                        }
                    ],
                },
            )

        with (
            mock.patch("workbench.queue_manifest._queue_gh_transport", return_value="bgh-sync"),
            mock.patch("workbench.queue_manifest._run_bgh_sync_plan", side_effect=fake_sync) as m_sync,
        ):
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(sync_fork_prs(mini, queue_dir=QUEUE_DIR, check_only=True, pr_numbers=[fp]), 1)
                self.assertEqual(sync_fork_prs(mini, queue_dir=QUEUE_DIR, check_only=False, pr_numbers=[fp]), 0)
            self.assertEqual(m_sync.call_count, 2)

    def test_sync_fork_prs_via_bgh_cli_v04_fallback(self) -> None:
        mini = copy.deepcopy(self.manifest)
        sample_item = next(it for it in mini["items"] if isinstance(it.get("fork_pr"), int))
        fp = sample_item["fork_pr"]
        calls: list[list[str]] = []

        def fake_bgh(args: list[str], *, input_text: str | None = None) -> Any:
            calls.append(list(args))
            if args[0] == "get":
                return [
                    {
                        "kind": "pull_request",
                        "number": fp,
                        "id": f"PR_{fp}",
                        "url": f"https://github.com/clockblocker/reflect-cpp/pull/{fp}",
                        "body": "stale body\n",
                        "baseRefName": "main",
                        "headRefName": sample_item["branch"],
                        "state": "OPEN",
                    }
                ]
            if args[:2] == ["pr", "edit"]:
                assert input_text is not None
                return {"number": fp, "url": f"https://github.com/clockblocker/reflect-cpp/pull/{fp}"}
            raise AssertionError(f"Unexpected bgh call: {args}")

        with (
            mock.patch("workbench.queue_manifest._queue_gh_transport", return_value="bgh-cli"),
            mock.patch("workbench.queue_manifest._run_bgh_json", side_effect=fake_bgh),
        ):
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(sync_fork_prs(mini, queue_dir=QUEUE_DIR, check_only=False, pr_numbers=[fp]), 0)
        self.assertEqual(calls[0][0], "get")
        self.assertEqual(calls[1][:3], ["pr", "edit", str(fp)])

    def test_fetch_and_format_queue_status_flags_merged_ci_conflicts_and_base_drift(self) -> None:
        mini = {
            "pr": {
                "repo": "clockblocker/reflect-cpp",
                "upstream_repo": "munich-data-engineering/reflect-cpp",
                "number": 209,
                "branch": "origin/upstream-queue",
                "base": "main",
            },
            "items": [
                {
                    "fork_pr": 301,
                    "upstream_pr": 810,
                    "branch": "fix/first",
                    "title": "Merged upstream item",
                    "parent": None,
                    "score": {"total": 92},
                },
                {
                    "fork_pr": 302,
                    "branch": "fix/second",
                    "title": "Stacked item with CI fail and base drift",
                    "parent": 301,
                    "score": {"total": 85},
                },
                {
                    "fork_pr": 303,
                    "branch": "fix/green",
                    "title": "Healthy green item",
                    "parent": None,
                    "score": {"total": 80},
                },
            ],
        }

        def fake_bgh_get(args: list[str], *, input_text: str | None = None) -> Any:
            ref = args[1]
            if ref.startswith("clockblocker/reflect-cpp#"):
                return [
                    {
                        "kind": "pull_request",
                        "repo": {"owner": "clockblocker", "name": "reflect-cpp"},
                        "number": 301,
                        "state": "OPEN",
                        "isDraft": False,
                        "url": "https://github.com/clockblocker/reflect-cpp/pull/301",
                        "baseRefName": "main",
                        "headRefName": "fix/first",
                        "mergeable": "MERGEABLE",
                        "unresolvedThreadCount": 0,
                        "checks": {"state": "SUCCESS", "total": 4, "passed": 4, "failed": 0, "cancelled": 0},
                    },
                    {
                        "kind": "pull_request",
                        "repo": {"owner": "clockblocker", "name": "reflect-cpp"},
                        "number": 302,
                        "state": "OPEN",
                        "isDraft": True,
                        "url": "https://github.com/clockblocker/reflect-cpp/pull/302",
                        "baseRefName": "main",
                        "headRefName": "fix/second",
                        "mergeable": "CONFLICTING",
                        "unresolvedThreadCount": 2,
                        "checks": {"state": "FAILURE", "total": 5, "passed": 3, "failed": 1, "cancelled": 1},
                    },
                    {
                        "kind": "pull_request",
                        "repo": {"owner": "clockblocker", "name": "reflect-cpp"},
                        "number": 303,
                        "state": "OPEN",
                        "isDraft": False,
                        "url": "https://github.com/clockblocker/reflect-cpp/pull/303",
                        "baseRefName": "main",
                        "headRefName": "fix/green",
                        "mergeable": "MERGEABLE",
                        "unresolvedThreadCount": 0,
                        "checks": {"state": "SUCCESS", "total": 3, "passed": 3, "failed": 0, "cancelled": 0},
                    },
                ]
            if ref.startswith("munich-data-engineering/reflect-cpp#"):
                return [
                    {
                        "kind": "pull_request",
                        "repo": {"owner": "munich-data-engineering", "name": "reflect-cpp"},
                        "number": 810,
                        "state": "MERGED",
                        "isDraft": False,
                        "url": "https://github.com/munich-data-engineering/reflect-cpp/pull/810",
                        "mergeable": "UNKNOWN",
                        "unresolvedThreadCount": 0,
                        "checks": {"state": "SUCCESS", "total": 4, "passed": 4, "failed": 0, "cancelled": 0},
                    }
                ]
            raise AssertionError(f"Unexpected ref: {ref}")

        with (
            mock.patch("workbench.queue_manifest.find_bgh", return_value="/fake/bgh"),
            mock.patch("workbench.queue_manifest._run_bgh_json", side_effect=fake_bgh_get) as m_get,
        ):
            report = fetch_queue_status(mini, cache_ttl="60s")

        # 1 batched call for fork PRs + 1 batched call for upstream PRs
        self.assertEqual(m_get.call_count, 2)
        self.assertEqual(report["summary"]["total"], 3)
        self.assertEqual(report["summary"]["merged_upstream"], 1)
        self.assertEqual(report["summary"]["ci_failed"], 1)
        self.assertEqual(report["summary"]["conflicts"], 1)
        self.assertEqual(report["summary"]["unresolved_threads"], 1)
        self.assertEqual(report["summary"]["base_drift"], 1)
        self.assertEqual(report["summary"]["green"], 1)

        table_all = format_queue_status(report, problems_only=False)
        self.assertIn("#301", table_all)
        self.assertIn("#302", table_all)
        self.assertIn("#303", table_all)
        self.assertIn("refl-wb queue mark-merged 301 --upstream-pr 810", table_all)
        self.assertIn("base=main (expected fix/first)", table_all)

        table_problems = format_queue_status(report, problems_only=True)
        self.assertIn("#301", table_problems)
        self.assertIn("#302", table_problems)
        self.assertNotIn("#303", table_problems)


if __name__ == "__main__":
    unittest.main()
