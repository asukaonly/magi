"""Durable task-execution budgets keyed by the accepted root chat turn."""

from __future__ import annotations

import json
import time

from magi_plugin_sdk.storage_models.chat_terminal import chat_continuation_task_id

from magi_chat_storage.connections import ChatWriteConnections
from magi_chat_storage.ownership import require_open_scope
from magi_chat_storage.relational import AsyncChatConnection, ChatRow
from magi_chat_storage.statements import statement

_RESOURCE_COLUMNS = {
    "llm_calls": ("llm_calls_used", "max_llm_calls"),
    "worker_launches": ("worker_launches_used", "max_worker_launches"),
}


class TaskExecutionBudgets:
    """Atomically reserve execution capacity across processes and retries."""

    def __init__(self, connections: ChatWriteConnections) -> None:
        self._connections = connections

    async def claim_task_continuation(
        self, *, root_turn_id: str, user_id: str, session_id: str, run_id: str,
    ) -> bool:
        """Consume the right to resume an existing root before any detached dispatch."""
        if not all(part.strip() for part in (root_turn_id, user_id, session_id, run_id)):
            raise ValueError("A continuation requires the accepted chat origin")
        await self._connections.initialize()
        async with self._connections.session() as db:
            try:
                await require_open_scope(db, session_id)
                result = await db.execute(
                    """
                    UPDATE chat_task_execution_budgets
                    SET continuation_claimed = 1
                    WHERE root_turn_id = ? AND continuation_claimed = 0 AND EXISTS (
                        SELECT 1 FROM chat_turns
                        WHERE turn_id = ? AND user_id = ? AND session_id = ?
                          AND (run_id IS NULL OR run_id = ?)
                          AND superseded_by_turn_id IS NULL
                          AND (
                              status IN ('queued', 'running') OR (
                                  status = 'completed' AND EXISTS (
                                      SELECT 1 FROM chat_messages AS receipt
                                      WHERE receipt.turn_id = chat_turns.turn_id
                                        AND receipt.session_id = chat_turns.session_id
                                        AND receipt.user_id = chat_turns.user_id
                                        AND receipt.role = 'assistant'
                                        AND receipt.is_visible = 1 AND receipt.is_final = 1
                                        AND receipt.replaced_by_message_id IS NULL
                                        AND JSON_EXTRACT(receipt.payload_json, '$.background_task_id')
                                            = JSON_EXTRACT(?, '$.task_id')
                                  )
                              )
                          )
                    )
                    """,
                    (
                        root_turn_id, root_turn_id, user_id, session_id, run_id,
                        json.dumps({"task_id": chat_continuation_task_id(root_turn_id)}),
                    ),
                )
                claimed = result.rowcount == 1
                await db.commit()
            except BaseException:
                await db.rollback()
                raise
        return claimed

    async def ensure_task_execution_budget(
        self,
        *,
        root_turn_id: str,
        max_llm_calls: int,
        max_worker_launches: int,
    ) -> tuple[int, int, int, int]:
        """Create a root budget once, then return its authoritative counters."""
        self._validate_identity_and_limits(
            root_turn_id=root_turn_id,
            max_llm_calls=max_llm_calls,
            max_worker_launches=max_worker_launches,
        )
        await self._connections.initialize()
        async with self._connections.session() as db:

            await db.begin_write()
            try:
                row = await self._ensure_task_execution_budget_row(
                    db,
                    root_turn_id=root_turn_id,
                    max_llm_calls=max_llm_calls,
                    max_worker_launches=max_worker_launches,
                )
                await db.commit()
            except BaseException:
                await db.rollback()
                raise
        return self._budget_state(row)

    async def reserve_task_execution_budget(
        self,
        *,
        root_turn_id: str,
        resource: str,
        count: int,
        max_llm_calls: int,
        max_worker_launches: int,
    ) -> tuple[bool, int, int, int, int]:
        """Reserve a positive count without allowing concurrent oversubscription."""
        self._validate_identity_and_limits(
            root_turn_id=root_turn_id,
            max_llm_calls=max_llm_calls,
            max_worker_launches=max_worker_launches,
        )
        if count < 1:
            raise ValueError("Task budget reservations must be positive")
        columns = _RESOURCE_COLUMNS.get(resource)
        if columns is None:
            raise ValueError(f"Unknown task budget resource: {resource}")
        used_column, limit_column = columns

        await self._connections.initialize()
        async with self._connections.session() as db:

            await db.begin_write()
            try:
                row = await self._ensure_task_execution_budget_row(
                    db,
                    root_turn_id=root_turn_id,
                    max_llm_calls=max_llm_calls,
                    max_worker_launches=max_worker_launches,
                )
                accepted = int(row[used_column]) + count <= int(row[limit_column])
                if accepted:
                    await db.execute(
                        statement("""
                        UPDATE chat_task_execution_budgets
                        SET {part0} = {part1} + ?
                        WHERE root_turn_id = ?
                        """, part0=used_column, part1=used_column),
                        (count, root_turn_id),
                    )
                    updated_row = await self._fetch_budget_row(db, root_turn_id)
                    if updated_row is None:
                        raise RuntimeError("Task execution budget row disappeared")
                    row = updated_row
                await db.commit()
            except BaseException:
                await db.rollback()
                raise
        return (accepted, *self._budget_state(row))

    async def release_task_execution_budget(
        self,
        *,
        root_turn_id: str,
        resource: str,
        count: int,
    ) -> tuple[int, int, int, int] | None:
        """Release a bounded reservation for work that did not run."""
        if not str(root_turn_id or "").strip():
            raise ValueError("Task budget root_turn_id is required")
        columns = _RESOURCE_COLUMNS.get(resource)
        if columns is None:
            raise ValueError(f"Unknown task budget resource: {resource}")
        used_column = columns[0]
        if count < 1:
            raise ValueError("Task budget releases must be positive")
        await self._connections.initialize()
        async with self._connections.session() as db:

            await db.begin_write()
            try:
                row = await self._fetch_budget_row(db, root_turn_id)
                if row is None:
                    # The owning turn may be deleted while an admitted branch
                    # is unwinding. Its FK-owned projection is already gone,
                    # so release is idempotently complete.
                    await db.commit()
                    return None
                if count > int(row[used_column]):
                    raise ValueError("Cannot release more capacity than was reserved")
                await db.execute(
                    statement("""
                    UPDATE chat_task_execution_budgets
                    SET {part0} = {part1} - ?
                    WHERE root_turn_id = ?
                    """, part0=used_column, part1=used_column),
                    (count, root_turn_id),
                )
                updated_row = await self._fetch_budget_row(db, root_turn_id)
                if updated_row is None:
                    raise RuntimeError("Task execution budget row disappeared")
                await db.commit()
            except BaseException:
                await db.rollback()
                raise
        return self._budget_state(updated_row)

    async def _ensure_task_execution_budget_row(
        self,
        db: AsyncChatConnection,
        *,
        root_turn_id: str,
        max_llm_calls: int,
        max_worker_launches: int,
    ) -> ChatRow:
        await db.execute(
            statement("""
            INSERT INTO chat_task_execution_budgets(
                root_turn_id,
                max_llm_calls,
                llm_calls_used,
                max_worker_launches,
                worker_launches_used,
                created_at_ms
            )
            SELECT ?, ?, 0, ?, 0, ?
            WHERE EXISTS (
                SELECT 1 FROM chat_turns WHERE turn_id = ?
            )
            ON CONFLICT(root_turn_id) DO NOTHING
            """, mysql="""
            INSERT IGNORE INTO chat_task_execution_budgets(
                root_turn_id,
                max_llm_calls,
                llm_calls_used,
                max_worker_launches,
                worker_launches_used,
                created_at_ms
            )
            SELECT ?, ?, 0, ?, 0, ?
            WHERE EXISTS (
                SELECT 1 FROM chat_turns WHERE turn_id = ?
            )

            """),
            (
                root_turn_id,
                max_llm_calls,
                max_worker_launches,
                int(time.time() * 1000),
                root_turn_id,
            ),
        )
        row = await self._fetch_budget_row(db, root_turn_id)
        if row is None:
            raise ValueError(f"Task budget root turn does not exist: {root_turn_id}")
        return row

    @staticmethod
    async def _fetch_budget_row(
        db: AsyncChatConnection,
        root_turn_id: str,
    ) -> ChatRow | None:
        cursor = await db.execute(
            """
            SELECT
                max_llm_calls,
                llm_calls_used,
                max_worker_launches,
                worker_launches_used
            FROM chat_task_execution_budgets
            WHERE root_turn_id = ?
            """,
            (root_turn_id,),
        )
        return await cursor.fetchone()

    @staticmethod
    def _budget_state(row: ChatRow | None) -> tuple[int, int, int, int]:
        if row is None:
            raise RuntimeError("Task execution budget row disappeared")
        return (
            int(row["max_llm_calls"]),
            int(row["llm_calls_used"]),
            int(row["max_worker_launches"]),
            int(row["worker_launches_used"]),
        )

    @staticmethod
    def _validate_identity_and_limits(
        *,
        root_turn_id: str,
        max_llm_calls: int,
        max_worker_launches: int,
    ) -> None:
        if not str(root_turn_id or "").strip():
            raise ValueError("Task budget root_turn_id is required")
        if max_llm_calls < 1 or max_worker_launches < 1:
            raise ValueError("Task budget limits must be positive")


__all__ = ["TaskExecutionBudgets"]
