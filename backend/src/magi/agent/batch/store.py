"""BatchStore — aiosqlite manifest persistence for the batch orchestrator.

Mirrors identity/bindings_store.py: one connection per call, schema built
by alembic at startup, ``initialize()`` only ensures the parent dir.
The store is task-agnostic — JSON blobs (input/result/...) are opaque.
"""
from __future__ import annotations

import json
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Iterable

import aiosqlite

from ...core.sqlite import secure_compact_sqlite
from .budget import BatchLeaseBudget, reserve_lease_capacity
from .contracts import (
    BatchItem,
    BatchItemStatus,
    BatchJob,
    BatchJobStatus,
    BatchRunIdentity,
    ItemOutcome,
    ReconcileReport,
    TERMINAL_ITEM_STATUSES,
)


def _now_ms() -> int:
    return int(time.time() * 1000)


def _loads(blob: str | None) -> Any:
    return json.loads(blob) if blob else None


def _row_to_job(row: aiosqlite.Row) -> BatchJob:
    return BatchJob(
        job_id=row["job_id"],
        title=row["title"],
        owner=row["owner"],
        origin_session_id=row["origin_session_id"],
        origin_turn_id=row["origin_turn_id"],
        handler_config=json.loads(row["handler_config"]),
        seed_spec=json.loads(row["seed_spec"]),
        status=BatchJobStatus(row["status"]),
        batch_size=row["batch_size"],
        concurrency=row["concurrency"],
        max_attempts=row["max_attempts"],
        max_llm_calls=row["max_llm_calls"],
        llm_calls=row["llm_calls"],
        created_at_ms=row["created_at_ms"],
        updated_at_ms=row["updated_at_ms"],
    )


def _row_to_item(row: aiosqlite.Row) -> BatchItem:
    return BatchItem(
        job_id=row["job_id"],
        item_id=row["item_id"],
        input=json.loads(row["input"]),
        status=BatchItemStatus(row["status"]),
        attempts=row["attempts"],
        result=_loads(row["result"]),
        error=row["error"],
        review_reason=row["review_reason"],
        review_decision=_loads(row["review_decision"]),
        lease_owner=row["lease_owner"],
        updated_at_ms=row["updated_at_ms"],
    )


class BatchStore:
    def __init__(self, *, db_path: str) -> None:
        self._db_path = str(Path(db_path).expanduser())
        self._initialized = False

    async def initialize(self) -> None:
        Path(self._db_path).parent.mkdir(parents=True, exist_ok=True)
        self._initialized = True

    @asynccontextmanager
    async def _connect(self):
        """One connection per call, configured for concurrent access: WAL journal
        so readers never block the writer (persistent once set, idempotent to
        re-assert), plus a busy_timeout so a concurrent writer waits for the lock
        instead of immediately raising 'database is locked'."""
        db = await aiosqlite.connect(self._db_path)
        try:
            await db.execute("PRAGMA journal_mode=WAL")
            await db.execute("PRAGMA busy_timeout=5000")
            yield db
        finally:
            await db.close()

    # --- jobs -------------------------------------------------------------

    async def create_job(
        self,
        *,
        title: str,
        owner: str,
        origin_session_id: str,
        origin_turn_id: str,
        handler_config: dict[str, Any],
        seed_spec: dict[str, Any],
        batch_size: int = 15,
        concurrency: int = 1,
        max_attempts: int = 3,
    ) -> BatchJob:
        prompt = handler_config.get("prompt")
        if not isinstance(prompt, str) or not prompt.strip():
            raise ValueError("A batch handler prompt is required")
        if batch_size <= 0 or concurrency <= 0 or max_attempts <= 0:
            raise ValueError("Batch limits must be positive")
        now = _now_ms()
        job = BatchJob(
            job_id=uuid.uuid4().hex,
            title=title,
            owner=owner,
            origin_session_id=origin_session_id,
            origin_turn_id=origin_turn_id,
            handler_config=handler_config,
            seed_spec=seed_spec,
            status=BatchJobStatus.PLANNING,
            batch_size=batch_size,
            concurrency=concurrency,
            max_attempts=max_attempts,
            created_at_ms=now,
            updated_at_ms=now,
        )
        async with self._connect() as db:
            await db.execute(
                """
                INSERT INTO batch_job (
                    job_id, title, owner, origin_session_id, origin_turn_id,
                    handler_config, seed_spec, status, batch_size,
                    concurrency, max_attempts,
                    created_at_ms, updated_at_ms
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    job.job_id, job.title, job.owner, job.origin_session_id,
                    job.origin_turn_id,
                    json.dumps(job.handler_config), json.dumps(job.seed_spec),
                    job.status.value, job.batch_size, job.concurrency,
                    job.max_attempts,
                    job.created_at_ms, job.updated_at_ms,
                ),
            )
            await db.commit()
        return job

    async def get_job(self, job_id: str) -> BatchJob | None:
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute(
                "SELECT * FROM batch_job WHERE job_id = ?", (job_id,)
            )
            row = await cur.fetchone()
            return _row_to_job(row) if row else None

    async def list_jobs_by_status(self, status: BatchJobStatus) -> "list[BatchJob]":
        """All jobs in a given status, oldest first. Used by restart-resume."""
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute(
                "SELECT * FROM batch_job WHERE status = ? ORDER BY created_at_ms",
                (status.value,),
            )
            return [_row_to_job(r) for r in await cur.fetchall()]

    async def set_job_status(self, job_id: str, status: BatchJobStatus) -> None:
        async with self._connect() as db:
            await db.execute(
                "UPDATE batch_job SET status = ?, updated_at_ms = ? WHERE job_id = ?",
                (status.value, _now_ms(), job_id),
            )
            await db.commit()

    # --- items ------------------------------------------------------------

    async def add_items(
        self, job_id: str, inputs: "Iterable[dict[str, Any]]", *, chunk_size: int = 1000
    ) -> int:
        """Seed pending items from a (possibly lazy) iterable, committing in
        chunks so a huge seed never builds one giant transaction. Returns total."""
        now = _now_ms()
        total = 0
        chunk: list[tuple] = []

        async def _flush(db) -> None:
            nonlocal total, chunk
            if not chunk:
                return
            await db.executemany(
                """
                INSERT INTO batch_item (
                    job_id, item_id, input, status, attempts, result, error,
                    review_reason, review_decision, lease_owner,
                    updated_at_ms
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?)
                """,
                chunk,
            )
            await db.commit()
            total += len(chunk)
            chunk = []

        async with self._connect() as db:
            for inp in inputs:
                chunk.append((
                    job_id, uuid.uuid4().hex, json.dumps(inp),
                    BatchItemStatus.PENDING.value, 0, None, None, None, None,
                    None, now,
                ))
                if len(chunk) >= chunk_size:
                    await _flush(db)
            await _flush(db)
        return total

    async def get_item(self, job_id: str, item_id: str) -> BatchItem | None:
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute(
                "SELECT * FROM batch_item WHERE job_id = ? AND item_id = ?",
                (job_id, item_id),
            )
            row = await cur.fetchone()
            return _row_to_item(row) if row else None

    async def list_by_status(
        self, job_id: str, status: BatchItemStatus
    ) -> list[BatchItem]:
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute(
                "SELECT * FROM batch_item WHERE job_id = ? AND status = ? ORDER BY item_id",
                (job_id, status.value),
            )
            return [_row_to_item(r) for r in await cur.fetchall()]

    # --- lease (CAS claim) ------------------------------------------------

    def lease_budget(self, identity: BatchRunIdentity) -> BatchLeaseBudget:
        """Bind an execution budget to the same database as its claimed items."""
        return BatchLeaseBudget(self._connect, identity)

    async def lease_next_batch(
        self,
        job_id: str,
        *,
        limit: int,
        lease_owner: str,
        max_active: int | None = None,
        now_ms: int | None = None,
    ) -> list[BatchItem]:
        """Atomically claim up to ``limit`` pending items for ``lease_owner``.

        CAS: pending -> running. A unique ``lease_owner`` per run lets us
        SELECT exactly what this call claimed. Idempotent across crashes.
        """
        now = now_ms if now_ms is not None else _now_ms()
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            await db.execute("BEGIN IMMEDIATE")
            # Count owners, including a reported batch awaiting its terminal callback.
            capacity = await (await db.execute(
                """
                SELECT concurrency, (SELECT COUNT(DISTINCT lease_owner) FROM batch_item
                    WHERE job_id = ?) AS active
                FROM batch_job WHERE job_id = ? AND status = 'running'
                """, (job_id, job_id),
            )).fetchone()
            if capacity is None or capacity["active"] >= min(
                capacity["concurrency"], max_active if max_active is not None else capacity["concurrency"],
            ):
                await db.rollback()
                return []
            if await (await db.execute(
                "SELECT 1 FROM batch_lease_budget WHERE lease_owner = ?", (lease_owner,)
            )).fetchone():
                await db.rollback()
                return []
            if not await reserve_lease_capacity(db, job_id, lease_owner, now):
                await db.commit()
                return []
            await db.execute(
                """
                UPDATE batch_item
                SET status = 'running', lease_owner = ?,
                    updated_at_ms = MAX(updated_at_ms + 1, ?)
                WHERE (job_id, item_id) IN (
                    SELECT job_id, item_id FROM batch_item
                    WHERE job_id = ? AND status = 'pending' AND lease_owner IS NULL
                    ORDER BY attempts, item_id LIMIT ?
                )
                """,
                (lease_owner, now, job_id, limit),
            )
            cur = await db.execute(
                """
                SELECT * FROM batch_item
                WHERE job_id = ? AND status = 'running' AND lease_owner = ?
                ORDER BY item_id
                """,
                (job_id, lease_owner),
            )
            rows = await cur.fetchall()
            if not rows:
                await db.rollback()
                return []
            await db.commit()
            return [_row_to_item(r) for r in rows]

    # --- update (array idempotent write-back) -----------------------------

    async def update_items(
        self, job_id: str, outcomes: list[ItemOutcome], *, lease_owner: str, now_ms: int | None = None
    ) -> int:
        """Apply agent-reported outcomes. Idempotent: only rows currently
        ``running`` are updated; ``attempts`` += 1 per applied row. Returns
        the number of rows actually updated.
        """
        now = now_ms if now_ms is not None else _now_ms()
        if not lease_owner or not outcomes:
            return 0
        if len({oc.item_id for oc in outcomes}) != len(outcomes):
            return 0
        applied = 0
        async with self._connect() as db:
            await db.execute("BEGIN IMMEDIATE")
            for oc in outcomes:
                cur = await db.execute(
                    """
                    UPDATE batch_item
                    SET status = ?, result = ?, review_reason = ?, error = ?,
                        attempts = attempts + 1, updated_at_ms = MAX(updated_at_ms + 1, ?)
                    WHERE job_id = ? AND item_id = ? AND status = 'running' AND lease_owner = ?
                      AND EXISTS (SELECT 1 FROM batch_job WHERE job_id = ? AND status = 'running')
                    """,
                    (
                        oc.status.value,
                        json.dumps(oc.result, allow_nan=False) if oc.result is not None else None,
                        oc.review_reason,
                        oc.error,
                        now,
                        job_id,
                        oc.item_id,
                        lease_owner,
                        job_id,
                    ),
                )
                if cur.rowcount != 1:
                    await db.rollback()
                    return 0
                applied += 1
            await db.commit()
        return applied

    # --- counts / reconcile ----------------------------------------------

    @staticmethod
    async def _counts(db: aiosqlite.Connection, job_id: str) -> dict[str, int]:
        cur = await db.execute(
            "SELECT status, COUNT(*) FROM batch_item WHERE job_id = ? GROUP BY status",
            (job_id,),
        )
        return {status: count for status, count in await cur.fetchall()}

    async def status_counts(self, job_id: str) -> dict[str, int]:
        async with self._connect() as db:
            return await self._counts(db, job_id)

    async def settled_report(self, job_id: str) -> tuple[BatchJob, dict[str, int]] | None:
        """Read the manifest owner, final version and counts from one settled snapshot."""
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            await db.execute("BEGIN")
            row = await (await db.execute(
                """
                SELECT * FROM batch_job WHERE job_id = ?
                  AND status IN ('reconciling', 'done', 'partial', 'failed') AND NOT EXISTS (
                    SELECT 1 FROM batch_item WHERE job_id = ?
                      AND (lease_owner IS NOT NULL OR status IN ('running', 'pending'))
                  )
                """, (job_id, job_id),
            )).fetchone()
            if row is None:
                return None
            return _row_to_job(row), await self._counts(db, job_id)

    async def lease_owners(self, job_id: str) -> set[str]:
        """Ownership ends when the background task settles, never solely by wall time."""
        async with self._connect() as db:
            cursor = await db.execute(
                "SELECT DISTINCT lease_owner FROM batch_item WHERE job_id = ? AND lease_owner IS NOT NULL",
                (job_id,),
            )
            return {row[0] for row in await cursor.fetchall()}

    async def reconcile_scan(self, job_id: str) -> ReconcileReport:
        """Read item counts and conflicts without reclaiming live work."""
        async with self._connect() as db:
            await db.execute("BEGIN")
            return await self._scan(db, job_id)

    async def _scan(self, db: aiosqlite.Connection, job_id: str) -> ReconcileReport:
        counts = await self._counts(db, job_id)
        total = sum(counts.values())

        non_terminal = (
            counts.get(BatchItemStatus.PENDING.value, 0)
            + counts.get(BatchItemStatus.RUNNING.value, 0)
            + counts.get(BatchItemStatus.NEEDS_REVIEW.value, 0)
        )
        terminal_sum = sum(counts.get(s.value, 0) for s in TERMINAL_ITEM_STATUSES)
        complete = non_terminal == 0 and (terminal_sum == total)

        conflicts = await self._dedup_conflicts(db, job_id)
        return ReconcileReport(
            job_id=job_id, counts=counts, total=total, conflicts=conflicts,
            complete=complete,
        )

    @staticmethod
    async def _dedup_conflicts(db: aiosqlite.Connection, job_id: str) -> list[tuple[str, str]]:
        cur = await db.execute(
            "SELECT item_id, result FROM batch_item WHERE job_id = ? AND status = 'done' ORDER BY item_id",
            (job_id,),
        )
        by_key: dict[str, str] = {}
        conflicts: list[tuple[str, str]] = []
        for item_id, raw in await cur.fetchall():
            result = _loads(raw)
            key = result.get("dedup_key") if isinstance(result, dict) else None
            if not isinstance(key, str) or not key.strip():
                continue
            if key in by_key:
                conflicts.append((by_key[key], item_id))
            else:
                by_key[key] = item_id
        return conflicts

    async def review_page(self, job_id: str, *, after: str, limit: int) -> list[BatchItem]:
        """List actionable review versions, excluding a still-running reporter."""
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute(
                """
                SELECT * FROM batch_item WHERE job_id = ? AND item_id > ?
                  AND status = 'needs_review' AND lease_owner IS NULL
                ORDER BY item_id LIMIT ?
                """, (job_id, after, limit),
            )
            return [_row_to_item(row) for row in await cur.fetchall()]

    async def apply_review(
        self, job_id: str, item_id: str, decision: str, *, review_version: int, data: Any = None,
    ) -> bool:
        """Commit a reviewed version and its durable wake in one transaction."""
        if decision not in {"approve", "override", "skip"}:
            raise ValueError("Invalid batch review decision")
        now = _now_ms()
        new_status = "skipped" if decision == "skip" else "pending"
        payload = json.dumps({"decision": decision, "data": data, "review_version": review_version})
        async with self._connect() as db:
            await db.execute("BEGIN IMMEDIATE")
            cur = await db.execute(
                """
                UPDATE batch_item SET status = ?, review_decision = ?,
                    updated_at_ms = MAX(updated_at_ms + 1, ?), error = NULL, review_reason = NULL
                WHERE job_id = ? AND item_id = ? AND status = 'needs_review'
                  AND lease_owner IS NULL AND updated_at_ms = ?
                  AND EXISTS (SELECT 1 FROM batch_job WHERE job_id = ?
                      AND status IN ('running', 'reconciling', 'paused'))
                """, (new_status, payload, now, job_id, item_id, review_version, job_id),
            )
            if cur.rowcount != 1:
                await db.rollback()
                return False
            await db.execute(
                """
                UPDATE batch_job SET status = CASE WHEN status = 'paused' THEN 'paused' ELSE 'running' END,
                    updated_at_ms = ? WHERE job_id = ?
                """, (now, job_id),
            )
            await db.commit()
            return True

    async def set_paused(self, job_id: str, *, paused: bool) -> bool:
        """Fence the whole job before signalling its owners. Resume only after draining."""
        async with self._connect() as db:
            if paused:
                cur = await db.execute(
                    "UPDATE batch_job SET status = 'paused', updated_at_ms = ? "
                    "WHERE job_id = ? AND status IN ('running', 'reconciling')",
                    (_now_ms(), job_id),
                )
            else:
                cur = await db.execute(
                    """
                    UPDATE batch_job SET status = 'running', updated_at_ms = ?
                    WHERE job_id = ? AND status = 'paused' AND NOT EXISTS (
                        SELECT 1 FROM batch_item WHERE job_id = ? AND lease_owner IS NOT NULL
                    )
                    """, (_now_ms(), job_id, job_id),
                )
            await db.commit()
            return cur.rowcount == 1

    async def settle_lease(
        self, job_id: str, lease_owner: str, *, cancelled: bool = False,
        orphaned: bool = False, deferred: bool = False, now_ms: int | None = None,
    ) -> bool:
        """Release one ownership claim exactly once, preserving already reported results."""
        now = now_ms if now_ms is not None else _now_ms()
        async with self._connect() as db:
            await db.execute("BEGIN IMMEDIATE")
            job = await (await db.execute(
                "SELECT status, max_attempts FROM batch_job WHERE job_id = ?", (job_id,),
            )).fetchone()
            if job is None:
                await db.rollback()
                return False
            stopped = cancelled or job[0] == BatchJobStatus.PAUSED.value
            if deferred and not cancelled:
                # A late duplicate callback cannot pause a resumed job.
                await db.execute(
                    """
                    UPDATE batch_job SET status = 'paused', updated_at_ms = ?
                    WHERE job_id = ? AND status = 'running' AND EXISTS (
                        SELECT 1 FROM batch_item WHERE job_id = ? AND lease_owner = ?
                    )
                    """, (now, job_id, job_id, lease_owner),
                )
                await db.execute(
                    "UPDATE batch_item SET status = 'pending' "
                    "WHERE job_id = ? AND lease_owner = ? AND status = 'running'",
                    (job_id, lease_owner),
                )
            elif stopped:
                await db.execute(
                    """
                    UPDATE batch_item SET status = 'needs_review', review_reason = 'run_cancelled'
                    WHERE job_id = ? AND lease_owner = ? AND status IN ('running', 'failed')
                    """,
                    (job_id, lease_owner),
                )
            else:
                # No task existed for an orphaned claim, so no attempt was consumed.
                charge = 0 if orphaned else 1
                await db.execute(
                    """
                    UPDATE batch_item SET
                        status = CASE WHEN attempts + ? >= ? THEN 'failed' ELSE 'pending' END,
                        attempts = attempts + ?, error = CASE WHEN attempts + ? >= ? THEN 'orphaned run' ELSE error END
                    WHERE job_id = ? AND lease_owner = ? AND status = 'running'
                    """, (charge, job[1], charge, charge, job[1], job_id, lease_owner),
                )
            cur = await db.execute(
                """
                UPDATE batch_item SET lease_owner = NULL,
                    updated_at_ms = MAX(updated_at_ms + 1, ?)
                WHERE job_id = ? AND lease_owner = ?
                """, (now, job_id, lease_owner),
            )
            if cur.rowcount:
                await db.execute(
                    "DELETE FROM batch_lease_budget WHERE job_id = ? AND lease_owner = ?",
                    (job_id, lease_owner),
                )
            await db.commit()
            return cur.rowcount > 0

    async def finish_if_drained(self, job_id: str) -> bool:
        """Decide the final status and publish reviewable conflicts in one snapshot."""
        async with self._connect() as db:
            await db.execute("BEGIN IMMEDIATE")
            eligible = await (await db.execute(
                """
                SELECT 1 FROM batch_job WHERE job_id = ? AND status = 'running' AND NOT EXISTS (
                    SELECT 1 FROM batch_item WHERE job_id = ? AND (
                        lease_owner IS NOT NULL OR status IN ('running', 'pending')
                        OR (status = 'failed' AND attempts < batch_job.max_attempts)
                    )
                )
                """, (job_id, job_id),
            )).fetchone()
            if not eligible:
                await db.rollback()
                return False
            report = await self._scan(db, job_id)
            now = _now_ms()
            if report.conflicts:
                await db.executemany(
                    """
                    UPDATE batch_item SET status = 'needs_review', review_reason = 'duplicate_result',
                        updated_at_ms = MAX(updated_at_ms + 1, ?)
                    WHERE job_id = ? AND item_id = ? AND status = 'done'
                    """,
                    [(now, job_id, item_id) for item_id in {i for pair in report.conflicts for i in pair}],
                )
            if not report.complete or report.conflicts:
                status = BatchJobStatus.RECONCILING
            elif report.counts.get("failed"):
                status = BatchJobStatus.PARTIAL if report.counts.get("done") else BatchJobStatus.FAILED
            else:
                status = BatchJobStatus.DONE
            await db.execute(
                "UPDATE batch_job SET status = ?, updated_at_ms = MAX(updated_at_ms + 1, ?) WHERE job_id = ?",
                (status.value, now, job_id),
            )
            await db.commit()
            return True

    async def requeue_retryable(
        self, job_id: str, max_attempts: int, *, now_ms: int | None = None
    ) -> int:
        """Failed items still under the attempt limit go back to pending."""
        now = now_ms if now_ms is not None else _now_ms()
        async with self._connect() as db:
            cur = await db.execute(
                "UPDATE batch_item SET status = 'pending', lease_owner = NULL, "
                "updated_at_ms = ? "
                "WHERE job_id = ? AND status = 'failed' AND attempts < ? AND lease_owner IS NULL",
                (now, job_id, max_attempts),
            )
            await db.commit()
            return cur.rowcount

    async def clear_all(self) -> dict[str, int]:
        """Delete every persisted batch manifest and its content payloads."""
        async with self._connect() as db:
            await db.execute("BEGIN IMMEDIATE")
            try:
                item_row = await (
                    await db.execute("SELECT COUNT(*) FROM batch_item")
                ).fetchone()
                job_row = await (
                    await db.execute("SELECT COUNT(*) FROM batch_job")
                ).fetchone()
                await db.execute("DELETE FROM batch_lease_budget")
                await db.execute("DELETE FROM batch_item")
                await db.execute("DELETE FROM batch_job")
                await db.commit()
            except BaseException:
                await db.rollback()
                raise
        await secure_compact_sqlite(self._db_path)
        return {
            "batch_items": int(item_row[0] if item_row else 0),
            "batch_jobs": int(job_row[0] if job_row else 0),
        }


def default_batch_store() -> BatchStore:
    """Construct a BatchStore against the runtime batch DB (schema built by
    alembic at startup). The store is stateless — one connection per call — so
    a fresh instance per tool invocation is fine."""
    from ...utils.runtime import get_runtime_paths

    return BatchStore(db_path=str(get_runtime_paths().batch_db_path))
