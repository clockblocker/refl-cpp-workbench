from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from workbench.config import ReflectCppConfig
from workbench.git_ops import (
    ParsedRemoteSpec,
    _replace_with_link,
    ensure_reflect_cpp_mirror,
    parse_remote_spec,
    resolve_reflect_cpp_variant,
)
from workbench.interleaved import parse_variant_specs


def _git(args: list[str], cwd: Path, env: dict[str, str]) -> str:
    proc = subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        env=env,
        text=True,
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    return proc.stdout.strip()


def _commit_file(repo: Path, filename: str, content: str, msg: str, env: dict[str, str]) -> str:
    (repo / filename).write_text(content, encoding="utf-8")
    _git(["add", filename], repo, env)
    _git(["commit", "-m", msg], repo, env)
    return _git(["rev-parse", "HEAD"], repo, env)


class TestParseRemoteSpec(unittest.TestCase):
    def setUp(self) -> None:
        self.rc = ReflectCppConfig(
            repo="https://github.com/clockblocker/reflect-cpp.git",
            upstream="https://github.com/munich-data-engineering/reflect-cpp.git",
            default_branch="main",
            default_rev="290bdb24b7d6e9a1bbd578f817079802f3f0cdc9",
        )

    def test_github_pr_url_variants(self) -> None:
        for url in [
            "https://github.com/munich-data-engineering/reflect-cpp/pull/789",
            "https://github.com/munich-data-engineering/reflect-cpp/pull/789/",
            "https://github.com/munich-data-engineering/reflect-cpp/pull/789/files",
            "https://github.com/munich-data-engineering/reflect-cpp/pull/789/commits?w=1#diff-1",
        ]:
            parsed = parse_remote_spec(url, self.rc)
            self.assertEqual(
                parsed,
                ParsedRemoteSpec(
                    remote_url="https://github.com/munich-data-engineering/reflect-cpp.git",
                    remote_ref="refs/pull/789/head",
                    local_pin_ref="refs/wb/pr/munich-data-engineering/reflect-cpp/789",
                ),
            )

    def test_github_tree_and_commit_urls(self) -> None:
        self.assertEqual(
            parse_remote_spec("https://github.com/someuser/reflect-cpp/tree/feat/fast-json", self.rc),
            ParsedRemoteSpec(
                remote_url="https://github.com/someuser/reflect-cpp.git",
                remote_ref="feat/fast-json",
                local_pin_ref=None,
            ),
        )
        self.assertEqual(
            parse_remote_spec(
                "https://github.com/munich-data-engineering/reflect-cpp/commit/290bdb24b7d6",
                self.rc,
            ),
            ParsedRemoteSpec(
                remote_url="https://github.com/munich-data-engineering/reflect-cpp.git",
                remote_ref="290bdb24b7d6",
                local_pin_ref=None,
            ),
        )

    def test_pr_shorthands_distinguish_upstream_origin_and_cross_repo(self) -> None:
        for spec in ["pr/789", "PR/789", "pr#789", "#789", "upstream#789", "upstream/pr/789"]:
            self.assertEqual(
                parse_remote_spec(spec, self.rc),
                ParsedRemoteSpec(
                    remote_url=self.rc.upstream,
                    remote_ref="refs/pull/789/head",
                    local_pin_ref="refs/wb/pr/upstream/789",
                ),
                msg=f"Failed on spec={spec}",
            )

        for spec in ["origin#118", "origin/pr/118", "fork#118", "fork/pr/118"]:
            self.assertEqual(
                parse_remote_spec(spec, self.rc),
                ParsedRemoteSpec(
                    remote_url=self.rc.repo,
                    remote_ref="refs/pull/118/head",
                    local_pin_ref="refs/wb/pr/origin/118",
                ),
                msg=f"Failed on spec={spec}",
            )

        self.assertEqual(
            parse_remote_spec("clockblocker/reflect-cpp#118", self.rc),
            ParsedRemoteSpec(
                remote_url="https://github.com/clockblocker/reflect-cpp.git",
                remote_ref="refs/pull/118/head",
                local_pin_ref="refs/wb/pr/clockblocker/reflect-cpp/118",
            ),
        )
        self.assertEqual(
            parse_remote_spec("someone/reflect-cpp@perf/table-parser", self.rc),
            ParsedRemoteSpec(
                remote_url="https://github.com/someone/reflect-cpp.git",
                remote_ref="perf/table-parser",
                local_pin_ref=None,
            ),
        )

    def test_standard_git_refs_return_none(self) -> None:
        for spec in [
            "main",
            "upstream/main",
            "origin/main",
            "feat/my-branch",
            "pr/not-a-number",
            "v0.26.1",
            "290bdb24b7d6e9a1bbd578f817079802f3f0cdc9",
            "refs/pull/12/head",
        ]:
            self.assertIsNone(parse_remote_spec(spec, self.rc), msg=f"Unexpected match for {spec}")

    def test_interleaved_variant_specs_accept_urls_with_query_params(self) -> None:
        specs = parse_variant_specs(
            [
                "https://github.com/munich-data-engineering/reflect-cpp/pull/789?w=1",
                "pr800=https://github.com/munich-data-engineering/reflect-cpp/pull/800?w=1",
            ]
        )
        self.assertEqual(specs[0].label, "A")
        self.assertEqual(
            specs[0].spec, "https://github.com/munich-data-engineering/reflect-cpp/pull/789?w=1"
        )
        self.assertEqual(specs[1].label, "pr800")
        self.assertEqual(
            specs[1].spec, "https://github.com/munich-data-engineering/reflect-cpp/pull/800?w=1"
        )


class TestMultiRemoteResolution(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.env = {
            **os.environ,
            "GIT_AUTHOR_NAME": "Test",
            "GIT_AUTHOR_EMAIL": "test@example.com",
            "GIT_COMMITTER_NAME": "Test",
            "GIT_COMMITTER_EMAIL": "test@example.com",
        }

        # Build two bare repos: upstream.git and fork.git
        self.upstream_bare = self.root / "upstream.git"
        self.fork_bare = self.root / "fork.git"
        _git(["init", "--bare", str(self.upstream_bare)], self.root, self.env)
        _git(["init", "--bare", str(self.fork_bare)], self.root, self.env)

        # Seed upstream with main, an upstream-only branch, and refs/pull/42/head
        seed = self.root / "seed"
        seed.mkdir()
        _git(["init", "-b", "main"], seed, self.env)
        self.base_sha = _commit_file(seed, "version.txt", "base\n", "base", self.env)
        _git(["remote", "add", "upstream", str(self.upstream_bare)], seed, self.env)
        _git(["remote", "add", "fork", str(self.fork_bare)], seed, self.env)
        _git(["push", "upstream", "main"], seed, self.env)
        _git(["push", "fork", "main"], seed, self.env)

        # Upstream moves main forward, adds upstream-only branch, and PR #42
        self.upstream_main_sha = _commit_file(
            seed, "version.txt", "upstream-main\n", "upstream main", self.env
        )
        _git(["push", "upstream", "main"], seed, self.env)

        _git(["checkout", "-b", "upstream-only", self.upstream_main_sha], seed, self.env)
        self.upstream_only_sha = _commit_file(
            seed, "up.txt", "up-only\n", "upstream only", self.env
        )
        _git(["push", "upstream", "upstream-only"], seed, self.env)

        _git(["checkout", "-b", "pr42-v1", self.upstream_main_sha], seed, self.env)
        self.upstream_pr42_v1 = _commit_file(seed, "pr.txt", "up-pr-42-v1\n", "pr 42 v1", self.env)
        _git(["push", "upstream", "HEAD:refs/pull/42/head"], seed, self.env)

        # Fork moves main differently, adds fork-only branch, fork PR #42 (colliding number!), and PR #7
        _git(["checkout", "-b", "fork-main", self.base_sha], seed, self.env)
        self.fork_main_sha = _commit_file(seed, "version.txt", "fork-main\n", "fork main", self.env)
        _git(["push", "--force", "fork", "HEAD:refs/heads/main"], seed, self.env)

        _git(["checkout", "-b", "fork-only", self.fork_main_sha], seed, self.env)
        self.fork_only_sha = _commit_file(seed, "fork.txt", "fork-only\n", "fork only", self.env)
        _git(["push", "fork", "fork-only"], seed, self.env)

        _git(["checkout", "-b", "fork-pr42", self.fork_main_sha], seed, self.env)
        self.fork_pr42_sha = _commit_file(seed, "pr.txt", "fork-pr-42\n", "fork pr 42", self.env)
        _git(["push", "fork", "HEAD:refs/pull/42/head"], seed, self.env)

        _git(["checkout", "-b", "fork-pr7", self.fork_main_sha], seed, self.env)
        self.fork_pr7_sha = _commit_file(seed, "pr7.txt", "fork-pr-7\n", "fork pr 7", self.env)
        _git(["push", "fork", "HEAD:refs/pull/7/head"], seed, self.env)

        self.seed = seed
        self.rc = ReflectCppConfig(
            repo=str(self.fork_bare),
            upstream=str(self.upstream_bare),
            default_branch="main",
            default_rev=self.base_sha,
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_resolves_upstream_and_fork_branches_and_prs_seamlessly(self) -> None:
        work_dir = self.root / "work"

        # Upstream vs fork main are both addressable
        v_up_main = resolve_reflect_cpp_variant("A", "upstream/main", self.rc, work_dir, self.env)
        v_fk_main = resolve_reflect_cpp_variant("B", "origin/main", self.rc, work_dir, self.env)
        self.assertEqual(v_up_main.rev, self.upstream_main_sha[:12])
        self.assertEqual(v_fk_main.rev, self.fork_main_sha[:12])
        self.assertEqual((v_up_main.path / "version.txt").read_text(), "upstream-main\n")
        self.assertEqual((v_fk_main.path / "version.txt").read_text(), "fork-main\n")

        # Bare branch names resolve across both origin (fork) and upstream
        v_fork_only = resolve_reflect_cpp_variant("A", "fork-only", self.rc, work_dir, self.env)
        v_up_only = resolve_reflect_cpp_variant("B", "upstream-only", self.rc, work_dir, self.env)
        self.assertEqual(v_fork_only.rev, self.fork_only_sha[:12])
        self.assertEqual(v_up_only.rev, self.upstream_only_sha[:12])

        # Colliding PR #42: pr/42 hits upstream, fork#42 hits fork
        v_up_pr = resolve_reflect_cpp_variant("A", "pr/42", self.rc, work_dir, self.env)
        v_fk_pr = resolve_reflect_cpp_variant("B", "fork#42", self.rc, work_dir, self.env)
        self.assertEqual(v_up_pr.rev, self.upstream_pr42_v1[:12])
        self.assertEqual(v_fk_pr.rev, self.fork_pr42_sha[:12])

        # Pushing a new commit to upstream PR #42 is picked up live on next resolve
        _git(["checkout", "pr42-v1"], self.seed, self.env)
        pr42_v2 = _commit_file(self.seed, "pr.txt", "up-pr-42-v2\n", "pr 42 v2", self.env)
        _git(["push", "--force", "upstream", "HEAD:refs/pull/42/head"], self.seed, self.env)

        v_up_pr_v2 = resolve_reflect_cpp_variant("A", "#42", self.rc, work_dir, self.env)
        self.assertEqual(v_up_pr_v2.rev, pr42_v2[:12])
        self.assertEqual((v_up_pr_v2.path / "pr.txt").read_text(), "up-pr-42-v2\n")

        # Fork PR #7 via origin/pr/7
        v_fk_pr7 = resolve_reflect_cpp_variant("B", "origin/pr/7", self.rc, work_dir, self.env)
        self.assertEqual(v_fk_pr7.rev, self.fork_pr7_sha[:12])

    def test_migrates_legacy_mirror_without_pruning_upstream(self) -> None:
        work_dir = self.root / "work-legacy"
        mirror = work_dir / "reflect-cpp" / "mirror.git"
        mirror.parent.mkdir(parents=True, exist_ok=True)
        # Simulate pre-upgrade `git clone --mirror <fork>`
        _git(["clone", "--mirror", str(self.fork_bare), str(mirror)], self.root, self.env)

        ensure_reflect_cpp_mirror(self.rc, work_dir, self.env, refresh=True)

        # Legacy mirror=true must be gone, refs/heads/* must not shadow remote refs
        cfg = (mirror / "config").read_text(encoding="utf-8")
        self.assertNotIn("mirror = true", cfg)
        self.assertNotIn("+refs/*:refs/*", cfg)
        self.assertEqual(_git(["for-each-ref", "refs/heads"], mirror, self.env), "")

        # Both upstream/main and origin/main resolve accurately even after another refresh
        ensure_reflect_cpp_mirror(self.rc, work_dir, self.env, refresh=True)
        v_up = resolve_reflect_cpp_variant("A", "upstream/main", self.rc, work_dir, self.env)
        v_fk = resolve_reflect_cpp_variant("B", "fork-only", self.rc, work_dir, self.env)
        self.assertEqual(v_up.rev, self.upstream_main_sha[:12])
        self.assertEqual(v_fk.rev, self.fork_only_sha[:12])

    def test_replace_with_link_is_idempotent_and_retargets_safely(self) -> None:
        src1 = self.root / "src1"
        src2 = self.root / "src2"
        src1.mkdir()
        src2.mkdir()
        (src1 / "marker.txt").write_text("one", encoding="utf-8")
        (src2 / "marker.txt").write_text("two", encoding="utf-8")

        dst = self.root / "sub" / "reflect-cpp"
        # First link creation (uses symlink or Windows NTFS junction fallback)
        _replace_with_link(src1, dst)
        self.assertEqual((dst / "marker.txt").read_text(encoding="utf-8"), "one")

        # Second call to the exact same target must succeed idempotently (junction reuse on Windows)
        _replace_with_link(src1, dst)
        self.assertEqual((dst / "marker.txt").read_text(encoding="utf-8"), "one")

        # Retargeting to a different directory must swap cleanly without deleting src1 contents
        _replace_with_link(src2, dst)
        self.assertEqual((dst / "marker.txt").read_text(encoding="utf-8"), "two")
        self.assertEqual((src1 / "marker.txt").read_text(encoding="utf-8"), "one")


if __name__ == "__main__":
    unittest.main()
