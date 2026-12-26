"""Lease, replenish, and reconcile bounded background batch runs.

The driver enqueues each lease as a separate background run. Completion
listeners reclaim that run's unfinished items, replenish work, and finalize
only after the manifest has drained.
"""
from __future__ import annotations

import json
from typing import Awaitable, Callable

from ..background.contracts import BackgroundTask
from .contracts import BatchItem, BatchJob, BatchJobStatus
from .store import BatchStore, _now_ms

# Seam: enqueue ONE bounded background agent run for this batch of items.
EnqueueRun = Callable[[BatchJob, "list[BatchItem]"], Awaitable[None]]

_LEASE_TTL_MS = 30 * 60 * 1000  # matches the background-run timeout


def build_batch_goal(handler_prompt: str, job: BatchJob, items: "list[BatchItem]") -> str:
    """Compose model instructions; runtime ownership lives on the run trigger."""
    payload = [
        {"item_id": item.item_id, "input": item.input,
         **({"review_decision": item.review_decision} if item.review_decision else {})}
        for item in items
    ]
    return (
        f"{handler_prompt}\n\n"
        f"Process each of the following {len(items)} items, then report every "
        f'outcome by calling batch_item_update(job_id="{job.job_id}", updates=[...]). '
        f"Each update is {{item_id, status, result?, review_reason?, error?}}.\n"
        f"`status` MUST be exactly one of:\n"
        f"  done         — you completed it confidently (put your output in result).\n"
        f"  needs_review — you are NOT confident (ambiguous, can't find it, doesn't "
        f"look like a valid target). IMPORTANT: needs_review is a STATUS you REPORT — "
        f"do NOT rename/relabel/alter the item itself and do NOT guess; leave the "
        f"underlying item untouched and explain in review_reason. A human decides later.\n"
        f"  failed       — you tried but it errored (put the error in error).\n"
        f"  skipped      — intentionally skipped / not applicable.\n"
        f"Choose done vs needs_review honestly: prefer needs_review over guessing.\n"
        f"Items:\n{json.dumps(payload, ensure_ascii=False)}"
    )


async def kickoff_next_batch(
    store: BatchStore,
    job: BatchJob,
    *,
    enqueue_run: EnqueueRun,
    now_fn: Callable[[], int] | None = None,
    max_active: int | None = None,
) -> int:
    """Lease the next batch and enqueue a background run for it. Returns the
    number of items leased (0 means nothing pending)."""
    now = now_fn() if now_fn is not None else _now_ms()
    leased = await store.lease_next_batch(
        job.job_id,
        limit=job.batch_size,
        lease_owner=BackgroundTask.allocate_id(),
        max_active=max_active,
        lease_ttl_ms=_LEASE_TTL_MS,
        now_ms=now,
    )
    if leased:
        await enqueue_run(job, leased)
    return len(leased)


async def fill_to_concurrency(
    store: BatchStore,
    job: BatchJob,
    *,
    enqueue_run: EnqueueRun,
    target_n: int,
    now_fn: Callable[[], int] | None = None,
) -> int:
    """Refill only available slots. Atomic claims serialize competing listeners."""
    started = 0
    for _ in range(target_n):
        leased = await kickoff_next_batch(
            store, job, enqueue_run=enqueue_run, now_fn=now_fn, max_active=target_n,
        )
        if leased == 0:
            break
        started += 1
    return started


async def replenish_job(
    store: BatchStore, job: BatchJob, *, enqueue_run: EnqueueRun, target_n: int,
    now_fn: Callable[[], int] | None = None,
) -> int:
    """Use the same bounded replenishment and finalization on kickoff, review and recovery."""
    if job.status is not BatchJobStatus.RUNNING:
        return 0
    now = now_fn() if now_fn is not None else _now_ms()
    await store.requeue_retryable(job.job_id, job.max_attempts, now_ms=now)
    started = await fill_to_concurrency(
        store, job, enqueue_run=enqueue_run, target_n=target_n, now_fn=now_fn,
    )
    if started == 0:
        report = await store.reconcile_scan(job.job_id)
        status = (
            BatchJobStatus.DONE if report.complete and not report.conflicts
            else BatchJobStatus.RECONCILING
        )
        await store.finish_if_drained(job.job_id, status)
    return started
