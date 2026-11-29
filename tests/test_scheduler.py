from __future__ import annotations

import contextlib
import io
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import wb
from workbench.build import RunResult
from workbench.config import load_corpus
from workbench.env import HostResources, detect_host_resources, resolve_target_jobs
from workbench.report import write_ab_report
from workbench.scheduler import ScheduledJob, build_parallel_plan, run_lpt_scheduler


class TestResourceAwareScheduler(unittest.TestCase):
    def test_detect_host_resources_and_dynamic_scaling(self) -> None:
        host = detect_host_resources(ROOT)
        self.assertGreaterEqual(host.cpu_count, 1)
        self.assertGreater(host.total_ram_gib, 0.5)
        self.assertGreater(host.usable_ram_gib, 0.5)
        self.assertIsNotNone(host.free_disk_gib)

        corpus = load_corpus(ROOT)
        slang = corpus.targets["slang-server"]
        # 16 GiB laptop -> usable 12.8 GiB / 3.5 = 3 Rel, / 5.0 = 2 Debug
        self.assertEqual(resolve_target_jobs(slang, None, "Release", cpus=12, mem_gib=16.0), 3)
        self.assertEqual(resolve_target_jobs(slang, None, "Debug", cpus=12, mem_gib=16.0), 2)
        # 64 GiB 16-core workstation -> usable 51.2 GiB / 3.5 = 14 Rel, / 5.0 = 10 Debug
        self.assertEqual(resolve_target_jobs(slang, None, "Release", cpus=16, mem_gib=64.0), 14)
        self.assertEqual(resolve_target_jobs(slang, None, "Debug", cpus=16, mem_gib=64.0), 10)

    def test_build_parallel_plan_is_lpt_ordered_with_per_target_and_vcpkg_locks(self) -> None:
        corpus = load_corpus(ROOT)
        host = HostResources(
            cpu_count=12,
            total_ram_gib=21.0,
            available_ram_gib=20.0,
            usable_ram_gib=16.0,
            free_disk_gib=100.0,
        )
        targets = [
            corpus.targets["synthetic"],
            corpus.targets["sqlgen"],
            corpus.targets["slang-server"],
            corpus.targets["wolf"],
        ]
        plan = build_parallel_plan(targets, ["A", "B"], host, "Release")
        # Longest-Processing-Time-First: slang-server (480s) -> wolf (240s) -> sqlgen (180s) -> synthetic (45s)
        self.assertEqual(
            [j.job_id for j in plan],
            [
                "slang-server:A",
                "slang-server:B",
                "wolf:A",
                "wolf:B",
                "sqlgen:A",
                "sqlgen:B",
                "synthetic:A",
                "synthetic:B",
            ],
        )
        by_id = {j.job_id: j for j in plan}
        self.assertIn("target:wolf", by_id["wolf:A"].locks)
        self.assertIn("target:wolf", by_id["wolf:B"].locks)
        self.assertIn("vcpkg", by_id["sqlgen:A"].locks)
        self.assertIn("target:sqlgen", by_id["sqlgen:A"].locks)

    def test_lpt_scheduler_enforces_ram_cpu_and_locks_concurrently(self) -> None:
        host = HostResources(
            cpu_count=8,
            total_ram_gib=20.0,
            available_ram_gib=20.0,
            usable_ram_gib=16.0,
            free_disk_gib=50.0,
        )
        jobs = [
            ScheduledJob("slang:A", "slang", "A", 480.0, 4, 10.0, frozenset({"target:slang"})),
            ScheduledJob("slang:B", "slang", "B", 480.0, 4, 10.0, frozenset({"target:slang"})),
            ScheduledJob("sqlgen:A", "sqlgen", "A", 180.0, 3, 5.0, frozenset({"target:sqlgen", "vcpkg"})),
            ScheduledJob("bench:A", "bench", "A", 45.0, 2, 4.0, frozenset({"target:bench", "vcpkg"})),
            ScheduledJob("fanuc:A", "fanuc", "A", 90.0, 3, 5.0, frozenset({"target:fanuc"})),
        ]

        guard = threading.Lock()
        active_ram = 0.0
        active_cpus = 0
        active_locks: set[str] = set()
        violations: list[str] = []

        def worker(job: ScheduledJob) -> str:
            nonlocal active_ram, active_cpus
            with guard:
                if job.locks & active_locks:
                    violations.append(f"lock collision on {job.job_id}: {job.locks & active_locks}")
                active_ram += job.ram_gib
                active_cpus += job.cpu_slots
                active_locks.update(job.locks)
                if active_ram > host.usable_ram_gib + 1e-6:
                    violations.append(f"RAM exceeded: {active_ram} > {host.usable_ram_gib}")
                if active_cpus > host.cpu_count:
                    violations.append(f"CPU exceeded: {active_cpus} > {host.cpu_count}")
            time.sleep(0.03)
            with guard:
                active_ram -= job.ram_gib
                active_cpus -= job.cpu_slots
                active_locks.difference_update(job.locks)
            return f"ok:{job.job_id}"

        results, stats = run_lpt_scheduler(jobs, host, worker)
        self.assertEqual(violations, [])
        self.assertEqual(len(results), len(jobs))
        self.assertGreaterEqual(stats.max_concurrent, 2)
        self.assertLessEqual(stats.peak_scheduled_ram_gib, host.usable_ram_gib + 1e-6)
        self.assertLessEqual(stats.peak_scheduled_cpus, host.cpu_count)
        # First launched must be slang:A (longest), backfilled by sqlgen:A (fits in 6 GiB / 4 CPUs!)
        self.assertEqual(stats.launch_order[0], "slang:A")
        self.assertEqual(stats.launch_order[1], "sqlgen:A")

    def test_lpt_scheduler_deadlock_free_on_tiny_host(self) -> None:
        tiny_host = HostResources(
            cpu_count=2,
            total_ram_gib=4.0,
            available_ram_gib=4.0,
            usable_ram_gib=3.2,
            free_disk_gib=20.0,
        )
        jobs = [
            ScheduledJob("huge:A", "huge", "A", 300.0, 2, 10.0, frozenset({"target:huge"})),
            ScheduledJob("small:A", "small", "A", 30.0, 1, 2.0, frozenset({"target:small"})),
        ]
        seen_cpus: dict[str, int] = {}

        def worker(job: ScheduledJob) -> str:
            seen_cpus[job.job_id] = job.cpu_slots
            return "done"

        results, stats = run_lpt_scheduler(jobs, tiny_host, worker)
        self.assertEqual(results, {"huge:A": "done", "small:A": "done"})
        # small:A fits immediately; huge:A runs solo clamped to cpu_slots=1 without deadlock
        self.assertEqual(seen_cpus["huge:A"], 1)
        self.assertEqual(stats.max_concurrent, 1)

    def test_parallel_targets_dry_run_and_report_banner(self) -> None:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = wb.main(["full", "my-branch", "--parallel-targets", "--dry-run"])
        out = buf.getvalue()
        self.assertEqual(rc, 0)
        self.assertIn("parallel-targets (LPT 2D RAM/CPU + locks; timings non-benchmark)", out)
        self.assertIn("slang-server:A", out)
        self.assertIn("locks=[target:sqlgen,vcpkg]", out)

        # Ensure `bench` preset rejects --parallel-targets so timing runs stay strictly quiet
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            with self.assertRaises(SystemExit) as cm:
                wb.main(["bench", "my-branch", "--parallel-targets", "--dry-run"])
        self.assertEqual(cm.exception.code, 2)

        # Verify report.md includes non-benchmark warning when parallel_targets=True
        sample = RunResult(
            target="synthetic",
            variant="A",
            rev="290bdb24",
            effective_build_type="Release",
            compiler_slug="clangpp",
            configure_ok=True,
            build_ok=True,
            test_ok=True,
            tests_passed=1,
            tests_total=1,
        )
        with tempfile.TemporaryDirectory() as tmp:
            md_path, _, _ = write_ab_report(
                Path(tmp),
                {
                    "timestamp": "20261129T000000Z",
                    "platform": "linux",
                    "compiler": "clang++ 23.1.6",
                    "build_type": "Release",
                    "ccache": "off",
                    "baseline_spec": "main",
                    "baseline_rev": "290bdb24",
                    "candidate_spec": "my-branch",
                    "candidate_rev": "deadbeef",
                    "parallel_targets": True,
                },
                {"synthetic": sample},
                {"synthetic": sample},
            )
            md = md_path.read_text(encoding="utf-8")
            self.assertIn("--parallel-targets", md)
            self.assertIn("non-benchmark", md)


if __name__ == "__main__":
    unittest.main()
