"""Background task row persistence and queries."""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Callable
from dataclasses import dataclass

import aiosqlite

from ...core.logger import get_logger
from magi.control.cancel import CancellationProbe
from ...core.sqlite import secure_compact_sqlite, sqlite_connection_async, sqlite_transaction_async
from .contracts import BackgroundTask, BackgroundTaskEvent, BackgroundTaskStatus, ScheduledTaskActive

logger = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class BackgroundTaskPage:
    tasks: list[BackgroundTask]
    total: int
    active_count: int


def _task_filter(
    user_id: str | None, session_id: str | None, statuses: list[BackgroundTaskStatus] | None,
) -> tuple[str, list[object]]:
    conditions: list[str] = []
    params: list[object] = []
    if user_id is not None:
        conditions.append("user_id = ?")
        params.append(user_id)
    if session_id is not None:
        conditions.append("session_id = ?")
        params.append(session_id)
    if statuses:
        placeholders = ",".join(["?"] * len(statuses))
        conditions.append(f"status IN ({placeholders})")
        params.extend(status.value for status in statuses)
    where = f"WHERE {' AND '.join(conditions)}" if conditions else ""
    return where, params


class BackgroundTaskRowStoreMixin:
    """Persist, query, recover, and purge background task rows."""

    db_path: str

    async def create_task(self, task: BackgroundTask) -> BackgroundTask:
        """Insert a brand-new task row. Fails loudly if ``task_id`` exists."""
        await self.initialize()
        async with sqlite_connection_async(self.db_path, profile="hot_write") as db:
            await db.execute("BEGIN IMMEDIATE")
            await self._insert_task_row(db, task)
            await db.commit()
        return task

    async def create_pending_group(
        self, tasks: list[BackgroundTask], *, cancel_token: CancellationProbe | None,
        on_committing: Callable[[], None] | None,
    ) -> None:
        """Publish every task and its first transition in one SQLite transaction."""
        await self.initialize()
        async with sqlite_connection_async(self.db_path, profile="hot_write") as db:
            await db.execute("BEGIN IMMEDIATE")
            try:
                for task in tasks:
                    await self._insert_task_row(db, task)
                    await self._insert_event_row(db, BackgroundTaskEvent.transition(
                        task_id=task.task_id, attempt_index=task.attempt_index,
                        from_status=None, to_status=BackgroundTaskStatus.PENDING,
                        message=task.spec.trigger.trigger_type,
                    ))
                if cancel_token and await cancel_token.is_cancelled():
                    raise asyncio.CancelledError
                # From this point a lost reply cannot prove that the transaction rolled back.
                if on_committing is not None:
                    on_committing()
                await db.commit()
            except BaseException:
                await db.rollback()
                raise

    async def next_serial_task(self, task_ids: tuple[str, ...]) -> str | None:
        """Select the earliest pending member only while the group is idle."""
        if not task_ids:
            return None
        placeholders = ",".join("?" for _ in task_ids)
        async with sqlite_connection_async(self.db_path, profile="readonly") as db:
            cursor = await db.execute(
                f"SELECT task_id, status FROM background_tasks WHERE task_id IN ({placeholders})",
                task_ids,
            )
            states = {row[0]: BackgroundTaskStatus(row[1]) for row in await cursor.fetchall()}
        if any(not state.is_terminal and state is not BackgroundTaskStatus.PENDING for state in states.values()):
            return None
        return next((key for key in task_ids if states.get(key) is BackgroundTaskStatus.PENDING), None)

    @staticmethod
    async def _insert_task_row(db: aiosqlite.Connection, task: BackgroundTask) -> None:
        if task.spec.execution_preset == "scheduled" and not task.status.is_terminal:
            active = tuple(status.value for status in BackgroundTaskStatus if not status.is_terminal)
            placeholders = ", ".join("?" for _ in active)
            cursor = await db.execute(
                f"""
                SELECT task_id FROM background_tasks
                WHERE user_id = ? AND session_id = ? AND origin_turn_id = ?
                  AND status IN ({placeholders})
                  AND json_extract(spec_json, '$.execution_preset') = 'scheduled'
                LIMIT 1
                """,
                (task.spec.user_id, task.spec.session_id, task.spec.origin_turn_id, *active),
            )
            if row := await cursor.fetchone():
                raise ScheduledTaskActive(row[0])
        await db.execute(
            """
            INSERT INTO background_tasks (
                task_id, user_id, session_id, origin_turn_id,
                title, goal, status, attempt_index, spec_json,
                user_task_id, summary, result_payload_json,
                error, cancel_reason, created_at, started_at, finished_at,
                updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                task.task_id,
                task.spec.user_id,
                task.spec.session_id,
                task.spec.origin_turn_id,
                task.spec.title,
                task.spec.goal,
                task.status.value,
                int(task.attempt_index),
                json.dumps(task.spec.to_dict(), ensure_ascii=False),
                task.user_task_id,
                task.summary,
                json.dumps(task.result_payload, ensure_ascii=False),
                task.error,
                task.cancel_reason,
                float(task.created_at),
                (float(task.started_at) if task.started_at is not None else None),
                (float(task.finished_at) if task.finished_at is not None else None),
                float(task.updated_at),
            ),
        )

    async def update_task(self, task: BackgroundTask) -> BackgroundTask:
        """Overwrite the mutable columns for an existing task row."""
        await self.initialize()
        task.updated_at = time.time()
        async with sqlite_connection_async(self.db_path, profile="hot_write") as db:
            await db.execute(
                """
                UPDATE background_tasks SET
                    status = ?,
                    attempt_index = ?,
                    user_task_id = ?,
                    summary = ?,
                    result_payload_json = ?,
                    error = ?,
                    cancel_reason = ?,
                    started_at = ?,
                    finished_at = ?,
                    updated_at = ?
                WHERE task_id = ?
                """,
                (
                    task.status.value,
                    int(task.attempt_index),
                    task.user_task_id,
                    task.summary,
                    json.dumps(task.result_payload, ensure_ascii=False),
                    task.error,
                    task.cancel_reason,
                    (float(task.started_at) if task.started_at is not None else None),
                    (float(task.finished_at) if task.finished_at is not None else None),
                    float(task.updated_at),
                    task.task_id,
                ),
            )
            await db.commit()
        return task

    async def get_task(self, task_id: str) -> BackgroundTask | None:
        await self.initialize()
        async with sqlite_connection_async(self.db_path, profile="hot_write") as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                "SELECT * FROM background_tasks WHERE task_id = ?", (task_id,)
            )
            row = await cursor.fetchone()
        if row is None:
            return None
        return self._row_to_task(row)

    async def delete_task(self, task_id: str) -> bool:
        """Hard-delete a task and its event log. Used for admin dismiss."""
        await self.initialize()
        async with sqlite_connection_async(self.db_path, profile="hot_write") as db:
            await db.execute(
                "DELETE FROM tool_effect_attempts WHERE task_id = ?",
                (task_id,),
            )
            await db.execute(
                "DELETE FROM background_task_completion_intents WHERE task_id = ?",
                (task_id,),
            )
            await db.execute(
                "DELETE FROM background_task_events WHERE task_id = ?",
                (task_id,),
            )
            cursor = await db.execute(
                "DELETE FROM background_tasks WHERE task_id = ?",
                (task_id,),
            )
            await db.commit()
            return cursor.rowcount > 0

    async def clear_all(self) -> dict[str, int]:
        """Atomically remove all task rows, events, and completion intents."""
        await self.initialize()
        tables = (
            "tool_effect_attempts",
            "background_task_completion_intents",
            "background_task_events",
            "background_tasks",
        )
        async with sqlite_connection_async(self.db_path, profile="hot_write") as db:
            await db.execute("BEGIN IMMEDIATE")
            try:
                removed: dict[str, int] = {}
                for table in tables:
                    cursor = await db.execute(f"SELECT COUNT(*) FROM {table}")
                    row = await cursor.fetchone()
                    removed[table] = int(row[0]) if row is not None else 0
                for table in tables:
                    await db.execute(f"DELETE FROM {table}")
                await db.commit()
            except BaseException:
                await db.rollback()
                raise
        await secure_compact_sqlite(self.db_path, profile="hot_write")
        return removed

    async def list_tasks(
        self,
        *,
        user_id: str | None = None,
        session_id: str | None = None,
        statuses: list[BackgroundTaskStatus] | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[BackgroundTask]:
        await self.initialize()
        where, params = _task_filter(user_id, session_id, statuses)
        async with sqlite_connection_async(self.db_path, profile="readonly") as db:
            return await self._read_tasks(db, where, params, limit, offset)

    async def _read_tasks(
        self, db: aiosqlite.Connection, where: str, params: list[object], limit: int, offset: int,
    ) -> list[BackgroundTask]:
        cursor = await db.execute(
            f"SELECT * FROM background_tasks {where} ORDER BY created_at DESC LIMIT ? OFFSET ?",
            [*params, int(limit), int(offset)],
        )
        return [self._row_to_task(row) for row in await cursor.fetchall()]

    async def list_task_page(
        self,
        *,
        user_id: str | None,
        session_id: str | None,
        statuses: list[BackgroundTaskStatus] | None,
        limit: int,
        offset: int,
    ) -> BackgroundTaskPage:
        """Read a page and its unpaginated status counts from one snapshot."""
        await self.initialize()
        where, params = _task_filter(user_id, session_id, statuses)
        active = [status.value for status in BackgroundTaskStatus if not status.is_terminal]
        placeholders = ",".join("?" for _ in active)
        async with sqlite_transaction_async(self.db_path, profile="readonly") as db:
            await db.execute("BEGIN")
            cursor = await db.execute(
                f"SELECT COUNT(*), COUNT(*) FILTER (WHERE status IN ({placeholders})) "
                f"FROM background_tasks {where}",
                [*active, *params],
            )
            counts = await cursor.fetchone()
            assert counts is not None
            tasks = await self._read_tasks(db, where, params, limit, offset)
        return BackgroundTaskPage(tasks=tasks, total=counts[0], active_count=counts[1])

    async def count_tasks(
        self,
        *,
        user_id: str | None = None,
        session_id: str | None = None,
        statuses: list[BackgroundTaskStatus] | None = None,
    ) -> int:
        await self.initialize()
        where, params = _task_filter(user_id, session_id, statuses)
        query = f"SELECT COUNT(*) FROM background_tasks {where}"
        async with sqlite_connection_async(self.db_path, profile="readonly") as db:
            cursor = await db.execute(query, params)
            row = await cursor.fetchone()
        return int(row[0]) if row is not None else 0

    async def list_pending_ids(self) -> list[str]:
        """Return every pending task ID in FIFO order for startup recovery."""
        await self.initialize()
        async with sqlite_connection_async(self.db_path, profile="readonly") as db:
            cursor = await db.execute(
                """
                SELECT task_id FROM background_tasks
                WHERE status = ?
                ORDER BY created_at ASC, task_id ASC
                """,
                (BackgroundTaskStatus.PENDING.value,),
            )
            rows = await cursor.fetchall()
        return [row[0] for row in rows]

    async def recover_interrupted_tasks(self, *, cancel_pending: bool) -> list[BackgroundTask]:
        """Settle lost attempts and remove disabled work from automatic recovery atomically."""
        await self.initialize()
        now = time.time()
        statuses = [
            BackgroundTaskStatus.RUNNING, BackgroundTaskStatus.CANCELLING,
            BackgroundTaskStatus.SUSPENDED_WAITING_USER, BackgroundTaskStatus.PENDING,
        ]
        placeholders = ",".join("?" for _ in statuses)
        async with sqlite_connection_async(self.db_path, profile="hot_write") as db:
            db.row_factory = aiosqlite.Row
            await db.execute("BEGIN IMMEDIATE")
            cursor = await db.execute(
                f"SELECT * FROM background_tasks WHERE status IN ({placeholders})",
                [status.value for status in statuses],
            )
            rows = await cursor.fetchall()
            recovered: list[BackgroundTask] = []
            for row in rows:
                task = self._row_to_task(row)
                previous = task.status
                if previous is BackgroundTaskStatus.PENDING:
                    if not cancel_pending and not task.spec.requires_authorization:
                        continue
                    task.status = BackgroundTaskStatus.CANCELLED
                    reason = "background_disabled" if cancel_pending else "authorization_expired"
                    task.cancel_reason = reason
                elif previous is BackgroundTaskStatus.CANCELLING:
                    task.status = BackgroundTaskStatus.CANCELLED
                    reason = task.cancel_reason or "user_requested"
                    task.cancel_reason = reason
                else:
                    task.status = BackgroundTaskStatus.FAILED
                    reason = "backend_restart"
                    task.error = reason
                task.finished_at = now
                task.updated_at = now
                await self._update_task_row(db, task)
                await self._insert_event_row(
                    db,
                    BackgroundTaskEvent.transition(
                        task_id=task.task_id,
                        attempt_index=task.attempt_index,
                        from_status=previous,
                        to_status=task.status,
                        message=reason,
                    ),
                )
                await self._insert_completion_intent_row(db, task)
                recovered.append(task)
            await db.commit()
        if recovered:
            logger.info(
                "Settled interrupted background tasks on startup",
                count=len(recovered),
                cancelled_pending=cancel_pending,
            )
        return recovered

    async def purge_expired(
        self,
        *,
        retention_seconds: float,
        now: float | None = None,
    ) -> int:
        """Hard-delete terminal tasks older than ``retention_seconds``."""
        if retention_seconds <= 0:
            return 0
        await self.initialize()
        cutoff = (now if now is not None else time.time()) - retention_seconds
        async with sqlite_connection_async(self.db_path, profile="hot_write") as db:
            statuses = [status.value for status in BackgroundTaskStatus.terminal()]
            placeholders = ",".join("?" for _ in statuses)
            cursor = await db.execute(
                f"""
                SELECT task_id FROM background_tasks
                WHERE status IN ({placeholders})
                  AND COALESCE(finished_at, updated_at) < ?
                """,
                (*statuses, cutoff),
            )
            rows = await cursor.fetchall()
            task_ids = [str(row[0]) for row in rows]
            if not task_ids:
                return 0
            placeholders = ",".join("?" * len(task_ids))
            await db.execute(
                f"DELETE FROM background_task_events WHERE task_id IN ({placeholders})",
                task_ids,
            )
            await db.execute(
                "DELETE FROM background_task_completion_intents "
                f"WHERE task_id IN ({placeholders})",
                task_ids,
            )
            await db.execute(
                f"DELETE FROM tool_effect_attempts WHERE task_id IN ({placeholders})",
                task_ids,
            )
            await db.execute(
                f"DELETE FROM background_tasks WHERE task_id IN ({placeholders})",
                task_ids,
            )
            await db.commit()
        logger.info(
            "Purged expired background tasks",
            count=len(task_ids),
            retention_seconds=retention_seconds,
        )
        return len(task_ids)


__all__ = ["BackgroundTaskRowStoreMixin"]
