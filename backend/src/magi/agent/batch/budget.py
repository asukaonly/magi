"""Reserve job capacity when leasing items and charge individual model decisions."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import AsyncContextManager

import aiosqlite

from ..execution.task_budget import UNATTENDED_TASK_MAX_LLM_CALLS
from .contracts import BatchRunIdentity


async def reserve_lease_capacity(db: aiosqlite.Connection, job_id: str, owner: str, now: int) -> bool:
    """Allocate a disjoint share inside the manifest claim transaction."""
    allowance = UNATTENDED_TASK_MAX_LLM_CALLS
    await db.execute(
        """
        UPDATE batch_job SET max_llm_calls = ? * (
            ((SELECT COUNT(*) FROM batch_item WHERE job_id = ? AND status = 'pending')
                + batch_size - 1) / batch_size
        ) WHERE job_id = ? AND max_llm_calls IS NULL
        """, (allowance, job_id, job_id),
    )
    row = await (await db.execute(
        """
        SELECT max_llm_calls - llm_calls, (
            SELECT COALESCE(SUM(max_llm_calls - llm_calls), 0)
            FROM batch_lease_budget WHERE job_id = ?
        ) FROM batch_job WHERE job_id = ?
        """, (job_id, job_id),
    )).fetchone()
    available, reserved = row
    grant = min(allowance, available - reserved)
    if grant <= 0:
        if available == 0:
            # In-flight calls may release unused prepayment on teardown.
            await db.execute(
                """
                UPDATE batch_item SET status = 'needs_review', review_reason = 'job_budget_exhausted',
                    updated_at_ms = MAX(updated_at_ms + 1, ?)
                WHERE job_id = ? AND status = 'pending' AND lease_owner IS NULL
                    AND NOT EXISTS (SELECT 1 FROM batch_lease_budget WHERE job_id = ?)
                """, (now, job_id, job_id),
            )
        return False
    await db.execute(
        "INSERT INTO batch_lease_budget(job_id, lease_owner, max_llm_calls) VALUES (?, ?, ?)",
        (job_id, owner, grant),
    )
    return True


@dataclass(frozen=True, slots=True)
class BatchLeaseBudget:
    """A single manifest transaction owns both the job and active lease counters."""

    connect: Callable[[], AsyncContextManager[aiosqlite.Connection]]
    identity: BatchRunIdentity

    async def _change(
        self, root: str, delta: int, *, resource: str = "llm_calls",
    ) -> tuple[bool, int, int, int, int]:
        if root != self.identity.lease_owner:
            raise PermissionError("Batch lease budget belongs to another task")
        job_id = self.identity.job_id
        async with self.connect() as db:
            await db.execute("BEGIN IMMEDIATE")
            row = await (await db.execute(
                """
                SELECT b.max_llm_calls, b.llm_calls, j.status
                FROM batch_lease_budget b JOIN batch_job j ON j.job_id = b.job_id
                WHERE b.job_id = ? AND b.lease_owner = ?
                """, (job_id, root),
            )).fetchone()
            if row is None or (delta >= 0 and row[2] != "running"):
                raise PermissionError("Batch lease is no longer active")
            limit, used = row[0], row[1]
            if resource not in {"llm_calls", "worker_launches"} or used + delta < 0:
                raise ValueError("Invalid batch budget operation")
            accepted = resource == "llm_calls" and used + delta <= limit
            if accepted and delta:
                await db.execute(
                    "UPDATE batch_lease_budget SET llm_calls = llm_calls + ? WHERE lease_owner = ?",
                    (delta, root),
                )
                total = await db.execute(
                    "UPDATE batch_job SET llm_calls = llm_calls + ? "
                    "WHERE job_id = ? AND llm_calls + ? BETWEEN 0 AND max_llm_calls",
                    (delta, job_id, delta),
                )
                if total.rowcount != 1:
                    raise RuntimeError("Batch job and lease budgets disagree")
                used += delta
            await db.commit()
            return accepted, limit, used, 0, 0

    async def ensure_task_execution_budget(
        self, *, root_turn_id: str, max_llm_calls: int, max_worker_launches: int,
    ) -> tuple[int, int, int, int]:
        return (await self._change(root_turn_id, 0))[1:]

    async def reserve_task_execution_budget(
        self, *, root_turn_id: str, resource: str, count: int,
        max_llm_calls: int, max_worker_launches: int,
    ) -> tuple[bool, int, int, int, int]:
        if count < 1:
            raise ValueError("Batch reservations must be positive")
        return await self._change(root_turn_id, count, resource=resource)

    async def release_task_execution_budget(
        self, *, root_turn_id: str, resource: str, count: int,
    ) -> tuple[int, int, int, int]:
        if count < 1 or resource != "llm_calls":
            raise ValueError("Only a positive model reservation can be released")
        return (await self._change(root_turn_id, -count))[1:]
