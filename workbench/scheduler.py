from __future__ import annotations

import math
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any, Callable, TypeVar

from .config import TargetConfig
from .env import DEFAULT_RAM_PER_JOB_GIB, HostResources, resolve_target_jobs

T = TypeVar("T")


@dataclass(frozen=True)
class ScheduledJob:
    job_id: str
    target_name: str
    variant_label: str
    est_duration_sec: float
    cpu_slots: int
    ram_gib: float
    locks: frozenset[str]


@dataclass
class SchedulerStats:
    total_jobs: int
    max_concurrent: int
    peak_scheduled_ram_gib: float
    peak_scheduled_cpus: int
    launch_order: list[str]


def build_parallel_plan(
    targets: list[TargetConfig],
    variant_labels: list[str],
    host: HostResources,
    build_type: str = "Release",
    requested_jobs: int | None = None,
) -> list[ScheduledJob]:
    """Build an LPT-ordered (Longest-Processing-Time-First) 2D RAM/CPU + lock job plan.

    Every job automatically acquires `target:<name>` so variants A and B of the same target
    never collide on per-target OS resources (ports, sockets, SQLite DBs, submodule worktrees),
    plus any explicit `resource_locks` (e.g. `vcpkg`).
    """
    multi_target = len(targets) > 1
    per_job_cpu_share = max(1, host.cpu_count // 2) if multi_target else host.cpu_count
    per_job_ram_share = host.usable_ram_gib * 0.60 if multi_target else host.usable_ram_gib

    jobs: list[ScheduledJob] = []
    for target in targets:
        ram_per_job = target.ram_per_job_for_build_type(build_type) or DEFAULT_RAM_PER_JOB_GIB
        solo_jobs = resolve_target_jobs(
            target,
            requested_jobs,
            build_type,
            cpus=host.cpu_count,
            mem_gib=host.available_ram_gib,
        )
        if requested_jobs is not None:
            alloc_cpus = max(1, min(solo_jobs, host.cpu_count))
        else:
            ram_share_jobs = max(1, int(math.floor(per_job_ram_share / ram_per_job)))
            alloc_cpus = max(1, min(solo_jobs, per_job_cpu_share, ram_share_jobs))
        alloc_ram = round(alloc_cpus * ram_per_job, 2)
        locks = frozenset({f"target:{target.name}", *target.resource_locks})
        for vlabel in variant_labels:
            jobs.append(
                ScheduledJob(
                    job_id=f"{target.name}:{vlabel}",
                    target_name=target.name,
                    variant_label=vlabel,
                    est_duration_sec=float(target.est_duration_sec),
                    cpu_slots=alloc_cpus,
                    ram_gib=alloc_ram,
                    locks=locks,
                )
            )

    # Longest-Processing-Time-First (LPT): start heavy/slow targets first to minimize straggler tail.
    variant_rank = {lbl: idx for idx, lbl in enumerate(variant_labels)}
    jobs.sort(
        key=lambda j: (-j.est_duration_sec, -j.ram_gib, variant_rank.get(j.variant_label, 0), j.target_name)
    )
    return jobs


def run_lpt_scheduler(
    jobs: list[ScheduledJob],
    host: HostResources,
    worker_fn: Callable[[ScheduledJob], T],
) -> tuple[dict[str, T], SchedulerStats]:
    """Execute jobs dynamically using greedy 2D (ram_gib, cpu_slots) + exclusive lock packing.

    Guarantees:
    - Never exceeds host `usable_ram_gib` or `cpu_count` across concurrent jobs.
    - Never runs two jobs sharing any lock in `job.locks` simultaneously.
    - Deadlock-free: if nothing is running and the top pending job exceeds host RAM/CPU,
      dispatches it solo (clamped to `cpu_slots=1`) so progress is always guaranteed.
    """
    if not jobs:
        return {}, SchedulerStats(0, 0, 0.0, 0, [])

    pending: list[ScheduledJob] = list(jobs)
    results: dict[str, T] = {}
    errors: list[BaseException] = []
    launch_order: list[str] = []

    cond = threading.Condition()
    used_ram = 0.0
    used_cpus = 0
    held_locks: set[str] = set()
    active_count = 0

    max_concurrent = 0
    peak_ram = 0.0
    peak_cpus = 0

    def _fits(job: ScheduledJob) -> bool:
        if job.locks & held_locks:
            return False
        if used_cpus + job.cpu_slots > host.cpu_count:
            return False
        if used_ram + job.ram_gib > host.usable_ram_gib + 1e-6:
            return False
        return True

    def _run_one(job: ScheduledJob, eff_cpus: int, eff_ram: float) -> None:
        nonlocal used_ram, used_cpus, active_count
        try:
            res = worker_fn(job)
            with cond:
                results[job.job_id] = res
        except BaseException as exc:  # pragma: no cover - surfaced to caller below
            with cond:
                errors.append(exc)
        finally:
            with cond:
                used_ram = max(0.0, used_ram - eff_ram)
                used_cpus = max(0, used_cpus - eff_cpus)
                held_locks.difference_update(job.locks)
                active_count -= 1
                cond.notify_all()

    pool_workers = max(1, min(len(jobs), host.cpu_count))
    with ThreadPoolExecutor(max_workers=pool_workers) as pool:
        with cond:
            while pending or active_count > 0:
                if errors:
                    if active_count == 0:
                        break
                    cond.wait()
                    continue

                dispatched_any = False
                for idx, job in enumerate(list(pending)):
                    if _fits(job):
                        pending.pop(idx)
                        used_ram += job.ram_gib
                        used_cpus += job.cpu_slots
                        held_locks.update(job.locks)
                        active_count += 1
                        max_concurrent = max(max_concurrent, active_count)
                        peak_ram = max(peak_ram, used_ram)
                        peak_cpus = max(peak_cpus, used_cpus)
                        launch_order.append(job.job_id)
                        pool.submit(_run_one, job, job.cpu_slots, job.ram_gib)
                        dispatched_any = True
                        break

                if dispatched_any:
                    continue

                # Deadlock-free solo fallback if host is smaller than the single next job
                if active_count == 0 and pending:
                    job = pending.pop(0)
                    solo_job = ScheduledJob(
                        job_id=job.job_id,
                        target_name=job.target_name,
                        variant_label=job.variant_label,
                        est_duration_sec=job.est_duration_sec,
                        cpu_slots=min(1, job.cpu_slots),
                        ram_gib=job.ram_gib,
                        locks=job.locks,
                    )
                    used_ram += solo_job.ram_gib
                    used_cpus += solo_job.cpu_slots
                    held_locks.update(solo_job.locks)
                    active_count += 1
                    max_concurrent = max(max_concurrent, active_count)
                    peak_ram = max(peak_ram, used_ram)
                    peak_cpus = max(peak_cpus, used_cpus)
                    launch_order.append(solo_job.job_id)
                    pool.submit(_run_one, solo_job, solo_job.cpu_slots, solo_job.ram_gib)
                    continue

                if active_count > 0:
                    cond.wait()

    if errors:
        raise errors[0]

    return results, SchedulerStats(
        total_jobs=len(jobs),
        max_concurrent=max_concurrent,
        peak_scheduled_ram_gib=round(peak_ram, 2),
        peak_scheduled_cpus=peak_cpus,
        launch_order=launch_order,
    )
