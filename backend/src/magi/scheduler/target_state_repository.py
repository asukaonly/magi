"""Target state persistence operations for scheduler repository."""

from __future__ import annotations

import json
import time
from typing import Optional

import aiosqlite

from .contracts import ScheduledExecutionResult, ScheduledTargetState, ScheduledTargetType


class SchedulerTargetStateRepositoryMixin:
    """Persist scheduler target locks, cursors, success, and failure state."""

    async def get_runtime_metrics(self) -> dict[str, object]:
        """Read scheduler counters, using the job store for next-run times."""
        async with self._connect(profile="readonly") as db:
            cursor = await db.execute("SELECT COUNT(*) FROM schedules WHERE enabled=1")
            enabled = int((await cursor.fetchone())[0])
            cursor = await db.execute(
                "SELECT COALESCE(SUM(running=1),0), "
                "COALESCE(SUM(last_error IS NOT NULL AND last_error!=''),0) FROM target_state",
            )
            running, errored = await cursor.fetchone()
            cursor = await db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='apscheduler_jobs'")
            has_jobs = await cursor.fetchone() is not None
            next_runs: dict[tuple[str, str], float] = {}
            if has_jobs:
                cursor = await db.execute(
                    "SELECT s.target_type, s.target_key, MIN(j.next_run_time) "
                    "FROM schedules s JOIN apscheduler_jobs j ON j.id=COALESCE(NULLIF(s.job_id,''),s.schedule_id) "
                    "LEFT JOIN target_state t ON t.target_type=s.target_type AND t.target_key=s.target_key "
                    "WHERE s.enabled=1 AND j.next_run_time IS NOT NULL AND COALESCE(t.running,0)=0 "
                    "GROUP BY s.target_type,s.target_key",
                )
                next_runs = {(str(row[0]), str(row[1])): float(row[2]) for row in await cursor.fetchall()}
            cursor = await db.execute(
                "SELECT target_type,target_key,running,last_error,updated_at "
                "FROM target_state ORDER BY updated_at DESC LIMIT 5",
            )
            recent = [{"target_type": str(row[0]), "target_key": str(row[1]),
                       "running": bool(row[2]), "last_error": row[3],
                       "next_run_at": next_runs.get((str(row[0]), str(row[1]))),
                       "updated_at": row[4]} for row in await cursor.fetchall()]
        return {"enabled_schedule_count": enabled, "running_target_count": int(running),
                "errored_target_count": int(errored), "upcoming_target_count": len(next_runs),
                "recent_targets": recent}

    async def get_target_state(
        self,
        target_type: ScheduledTargetType,
        target_key: str,
    ) -> ScheduledTargetState:
        key = (target_type.value, target_key)
        query = """
            SELECT running, last_run_at, last_success_at, last_error, last_cursor,
                   watermark_ts, scheduler_job_id, stats_json, updated_at
            FROM target_state
            WHERE target_type = ? AND target_key = ?
        """
        async with self._connect(profile="readonly") as db:
            rows = await db.execute_fetchall(query, key)
        if not rows:
            async with self._connect() as db:
                await db.execute(
                    """
                    INSERT INTO target_state (target_type, target_key, updated_at)
                    VALUES (?, ?, ?) ON CONFLICT(target_type, target_key) DO NOTHING
                    """,
                    (*key, time.time()),
                )
                rows = await db.execute_fetchall(query, key)
                await db.commit()
        return self._target_state_from_row(target_type, target_key, rows[0])

    @staticmethod
    def _target_state_from_row(target_type, target_key, row) -> ScheduledTargetState:
        return ScheduledTargetState(
            target_type=target_type,
            target_key=target_key,
            running=bool(row[0]),
            last_run_at=row[1],
            last_success_at=row[2],
            last_error=row[3],
            last_cursor=row[4],
            watermark_ts=row[5],
            next_run_at=None,  # not persisted; populated by get_schedule_runtime_state from jobstore
            scheduler_job_id=row[6],
            stats=json.loads(row[7] or "{}"),
            updated_at=row[8],
        )

    async def acquire_target_lock(
        self,
        target_type: ScheduledTargetType,
        target_key: str,
    ) -> bool:
        async with self._connect() as db:
            state = await self._lock_target(db, target_type, target_key, time.time())
            await db.commit()
            return state is not None

    async def _lock_target(
        self, db: aiosqlite.Connection, target_type: ScheduledTargetType,
        target_key: str, started_at: float,
    ) -> ScheduledTargetState | None:
        rows = await db.execute_fetchall(
            """
            INSERT INTO target_state (target_type, target_key, running, last_run_at, updated_at)
            VALUES (?, ?, 1, ?, ?)
            ON CONFLICT(target_type, target_key) DO UPDATE SET
                running = 1, last_run_at = excluded.last_run_at, updated_at = excluded.updated_at
            WHERE running = 0
            RETURNING running, last_run_at, last_success_at, last_error, last_cursor,
                      watermark_ts, scheduler_job_id, stats_json, updated_at
            """,
            (target_type.value, target_key, started_at, started_at),
        )
        return self._target_state_from_row(target_type, target_key, rows[0]) if rows else None

    async def record_target_result(
        self,
        target_type: ScheduledTargetType,
        target_key: str,
        *,
        result: ScheduledExecutionResult,
        scheduler_job_id: Optional[str],
    ) -> None:
        async with self._connect() as db:
            await self._record_target_result(db, target_type, target_key, result, scheduler_job_id, time.time())
            await db.commit()

    @staticmethod
    async def _record_target_result(
        db: aiosqlite.Connection, target_type: ScheduledTargetType, target_key: str,
        result: ScheduledExecutionResult, scheduler_job_id: str | None, now: float,
    ) -> None:
        await db.execute(
            """
            UPDATE target_state
            SET running = 0,
                last_success_at = CASE WHEN ? THEN ? ELSE last_success_at END,
                last_error = ?,
                last_cursor = CASE WHEN ? THEN ? ELSE last_cursor END,
                watermark_ts = CASE WHEN ? THEN ? ELSE watermark_ts END,
                scheduler_job_id = ?,
                stats_json = ?,
                updated_at = ?
            WHERE target_type = ? AND target_key = ?
            """,
            (
                int(result.success),
                now,
                None if result.success else str(result.stats.get("error") or result.message or "Scheduled execution failed"),
                int(result.success),
                result.next_cursor,
                int(result.success),
                result.watermark_ts,
                scheduler_job_id,
                json.dumps(result.stats, ensure_ascii=False),
                now,
                target_type.value,
                target_key,
            ),
        )

    async def update_target_cursor(
        self,
        target_type: ScheduledTargetType,
        target_key: str,
        *,
        cursor: str,
        watermark_ts: float | None = None,
    ) -> None:
        """Persist a partial cursor without marking the target as completed."""
        now = time.time()
        async with self._connect() as db:
            await db.execute(
                """
                UPDATE target_state
                SET last_cursor = ?,
                    watermark_ts = COALESCE(?, watermark_ts),
                    updated_at = ?
                WHERE target_type = ? AND target_key = ?
                """,
                (
                    cursor,
                    watermark_ts,
                    now,
                    target_type.value,
                    target_key,
                ),
            )
            await db.commit()

    async def record_target_failure(
        self,
        target_type: ScheduledTargetType,
        target_key: str,
        *,
        error: str,
        scheduler_job_id: Optional[str],
    ) -> None:
        async with self._connect() as db:
            await self._record_target_failure(db, target_type, target_key, error, scheduler_job_id, time.time())
            await db.commit()

    @staticmethod
    async def _record_target_failure(
        db: aiosqlite.Connection, target_type: ScheduledTargetType, target_key: str,
        error: str, scheduler_job_id: str | None, now: float,
    ) -> None:
        await db.execute(
            """
            UPDATE target_state
            SET running = 0,
                last_error = ?,
                scheduler_job_id = ?,
                updated_at = ?
            WHERE target_type = ? AND target_key = ?
            """,
            (
                error,
                scheduler_job_id,
                now,
                target_type.value,
                target_key,
            ),
        )

    async def clear_target_schedule_binding(
        self,
        target_type: ScheduledTargetType,
        target_key: str,
    ) -> None:
        """Clear scheduler metadata and stale errors when a recurring schedule is removed."""
        now = time.time()
        async with self._connect() as db:
            await db.execute(
                """
                UPDATE target_state
                SET scheduler_job_id = NULL,
                    running = 0,
                    last_error = NULL,
                    updated_at = ?
                WHERE target_type = ? AND target_key = ?
                """,
                (now, target_type.value, target_key),
            )
            await db.commit()

    async def release_target_after_data_clear(
        self,
        target_type: ScheduledTargetType,
        target_key: str,
    ) -> None:
        """Release a stale handler without restoring cleared result content."""

        now = time.time()
        async with self._connect() as db:
            await db.execute(
                """
                UPDATE target_state
                SET running = 0,
                    last_error = NULL,
                    stats_json = '{}',
                    updated_at = ?
                WHERE target_type = ? AND target_key = ?
                """,
                (now, target_type.value, target_key),
            )
            await db.commit()


__all__ = ["SchedulerTargetStateRepositoryMixin"]
