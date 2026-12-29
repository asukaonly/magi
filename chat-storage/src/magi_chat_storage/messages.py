"""Transcript message persistence for the chat store."""

from __future__ import annotations

import json

from magi_plugin_sdk.storage_models.chat import ChatMessageLabel, ChatMessageRecord
from magi_plugin_sdk.storage_models.chat_artifacts import (
    normalize_code_agent_delegation_references,
)
from magi_plugin_sdk.storage_models.chat_errors import ChatMessageConflictError
from magi_plugin_sdk.storage_models.chat_frontier import (
    MESSAGE_FRONTIER_SELECT_SQL,
    MESSAGE_ORDER_SQL,
    build_inclusive_frontier_filter,
)

from magi_chat_storage.attachments import ChatAttachments
from magi_chat_storage.connections import ChatWriteConnections
from magi_chat_storage.relational import AsyncChatConnection, ChatRow
from magi_chat_storage.retired_turns import require_active_turn
from magi_chat_storage.serialization import (
    normalize_message_label,
    parse_message_label,
    row_to_message,
    serialize_message_label,
)
from magi_chat_storage.statements import statement

MESSAGE_SELECT_COLUMNS = """
    message_id, session_id, turn_id, user_id, role, message_kind,
    content_text, payload_json, is_final, is_visible, created_at_ms,
    sequence_no, replaces_message_id, replaced_by_message_id, persona_id,
    reply_to_message_id, label_json
"""


class ChatMessages:
    """Persist chat transcript message records."""

    def __init__(self, connections: ChatWriteConnections, attachments: ChatAttachments) -> None:
        self._connections = connections
        self._attachments = attachments

    async def append_message(
        self,
        record: ChatMessageRecord,
        *,
        attachment_payloads: list[dict[str, object]] | None = None,
    ) -> None:
        """Insert or replace one transcript message row."""
        await self._connections.initialize()
        async with self._connections.session() as db:
            await self._insert_message_with_connection(
                db,
                record=record,
                or_ignore=False,
            )
            if attachment_payloads is not None:
                await self._attachments.replace_for_message(
                    db,
                    message=record,
                    attachment_payloads=attachment_payloads,
                )
            await db.commit()

    async def append_session_message_once(
        self, record: ChatMessageRecord, *, workspace_path: str | None,
        parent_message_id: str | None = None,
    ) -> tuple[ChatMessageRecord, bool]:
        """Claim a stable message ID in its live session, or return the original unmodified row."""
        await self._connections.initialize()
        async with self._connections.session() as db:
            await db.begin_write()
            await require_active_turn(db, record.turn_id)
            if parent_message_id is not None:
                parent = await self._bound_message(
                    db, user_id=record.user_id, session_id=record.session_id, message_id=parent_message_id,
                    workspace_path=workspace_path,
                )
                if parent is None or parent.turn_id != record.turn_id:
                    raise ChatMessageConflictError("The parent message is unavailable")
            existing = await self._bound_message(
                db, user_id=record.user_id, session_id=record.session_id, message_id=record.message_id,
                workspace_path=workspace_path,
            )
            if existing is not None:
                await db.rollback()
                return existing, False
            await self._insert_message_with_connection(db, record=record, or_ignore=True)
            await db.execute(
                "UPDATE chat_sessions SET history_version = history_version + 1 WHERE session_id = ?",
                (record.session_id,),
            )
            await db.commit()
        return record, True

    async def read_session_message(
        self, *, user_id: str, session_id: str, message_id: str, workspace_path: str | None,
    ) -> ChatMessageRecord | None:
        """Read a visible row with its session ownership and workspace in the same snapshot."""
        await self._connections.initialize()
        async with self._connections.session() as db:
            return await self._bound_message(
                db, user_id=user_id, session_id=session_id, message_id=message_id, workspace_path=workspace_path,
            )

    async def _bound_message(
        self, db: AsyncChatConnection, *, user_id: str, session_id: str, message_id: str, workspace_path: str | None,
    ) -> ChatMessageRecord | None:
        cursor = await db.execute(
            """
            SELECT m.*, s.session_id AS owner_session, s.user_id AS owner_user, s.workspace_path AS owner_workspace
            FROM chat_sessions s LEFT JOIN chat_messages m
              ON m.message_id = ? AND m.user_id = s.user_id AND m.session_id = s.session_id
            WHERE s.session_id = ? AND s.user_id = ?
              AND s.archived_at_ms IS NULL AND s.deleted_at_ms IS NULL
              AND NOT EXISTS (SELECT 1 FROM chat_global_clear_intent WHERE intent_key = 'global')
              AND NOT EXISTS (
                  SELECT 1 FROM chat_cleared_message_scopes WHERE session_id = ? AND message_id = ?
              )
            """,
            (message_id, session_id, user_id, session_id, message_id),
        )
        row = await cursor.fetchone()
        if (row is None or row["owner_session"] != session_id or row["owner_user"] != user_id
                or (row["owner_workspace"] or None) != (workspace_path or None)):
            raise ChatMessageConflictError("Session, workspace or message is unavailable")
        if row["message_id"] is None:
            return None
        if (row["user_id"] != user_id or row["session_id"] != session_id or row["message_id"] != message_id
                or not row["is_visible"] or row["replaced_by_message_id"] is not None):
            raise ChatMessageConflictError("Message is unavailable")
        return self._row_to_message(row)

    async def append_completion_message_once(
        self,
        record: ChatMessageRecord,
    ) -> tuple[ChatMessageRecord, bool]:
        """Atomically append one stable completion row and update its session."""

        await self._connections.initialize()
        async with self._connections.session() as db:

            await db.begin_write()
            cur = await db.execute(
                statement("""
                SELECT {part0}
                FROM chat_messages
                WHERE message_id = ?
                """, part0=MESSAGE_SELECT_COLUMNS),
                (record.message_id,),
            )
            existing_row = await cur.fetchone()
            if existing_row is not None:
                existing = self._row_to_message(existing_row)
                if not self._same_completion_identity(existing, record):
                    await db.rollback()
                    raise ChatMessageConflictError(
                        f"Message ID {record.message_id!r} was reused with different content"
                    )
                await db.rollback()
                return existing, False

            await self._insert_message_with_connection(
                db,
                record=record,
                or_ignore=True,
            )
            if record.replaces_message_id is not None:
                replaced = await db.execute(
                    """
                    UPDATE chat_messages
                    SET replaced_by_message_id = ?
                    WHERE message_id = ?
                      AND (
                          replaced_by_message_id IS NULL
                          OR replaced_by_message_id = ?
                      )
                    """,
                    (
                        record.message_id,
                        record.replaces_message_id,
                        record.message_id,
                    ),
                )
                if int(replaced.rowcount or 0) != 1:
                    pending = await db.execute(
                        """
                        SELECT replaced_by_message_id
                        FROM chat_messages
                        WHERE message_id = ?
                        """,
                        (record.replaces_message_id,),
                    )
                    pending_row = await pending.fetchone()
                    if pending_row is not None:
                        await db.rollback()
                        raise ChatMessageConflictError(
                            "Pending completion message was replaced by another result"
                        )
            await db.execute(
                """
                UPDATE chat_sessions
                SET history_version = history_version + 1
                WHERE session_id = ?
                """,
                (record.session_id,),
            )
            await db.commit()
        return record, True

    async def _insert_message_with_connection(
        self,
        db: AsyncChatConnection,
        *,
        record: ChatMessageRecord,
        or_ignore: bool,
    ) -> None:
        await require_active_turn(db, record.turn_id)
        insert_verb = statement("""INSERT OR IGNORE""", mysql="""INSERT IGNORE""") if or_ignore else statement("""INSERT OR REPLACE""", mysql="""REPLACE""")
        inserted = await db.execute(
            statement("""
            {part0} INTO chat_messages (
                message_id,
                session_id,
                turn_id,
                user_id,
                role,
                message_kind,
                content_text,
                payload_json,
                is_final,
                is_visible,
                created_at_ms,
                sequence_no,
                replaces_message_id,
                replaced_by_message_id,
                persona_id,
                reply_to_message_id,
                label_json
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, part0=insert_verb),
            (
                record.message_id,
                record.session_id,
                record.turn_id,
                record.user_id,
                record.role,
                record.message_kind,
                record.content_text,
                record.payload_json,
                1 if record.is_final else 0,
                1 if record.is_visible else 0,
                record.created_at_ms,
                record.sequence_no,
                record.replaces_message_id,
                record.replaced_by_message_id,
                record.persona_id,
                record.reply_to_message_id,
                self._serialize_message_label(record.label),
            ),
        )
        if or_ignore and int(inserted.rowcount or 0) != 1:
            raise ChatMessageConflictError("Message insertion did not claim a new row")
        await self._replace_message_code_delegation_references(
            db,
            record=record,
        )

    @staticmethod
    async def _replace_message_code_delegation_references(
        db: AsyncChatConnection,
        *,
        record: ChatMessageRecord,
    ) -> None:
        await db.execute(
            """
            DELETE FROM chat_message_code_delegation_refs
            WHERE message_id = ?
            """,
            (record.message_id,),
        )
        if not record.is_visible:
            return
        try:
            payload = json.loads(record.payload_json or "{}")
        except (TypeError, ValueError):
            return
        references = normalize_code_agent_delegation_references(
            payload,
            session_id=record.session_id,
        )
        if not references:
            return
        created_at_ms = int(record.created_at_ms)
        await db.executemany(
            """
            INSERT INTO chat_message_code_delegation_refs(
                message_id,
                session_id,
                delegation_id,
                turn_id,
                workspace_path,
                created_at_ms
            )
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    record.message_id,
                    reference.session_id,
                    reference.delegation_id,
                    reference.turn_id,
                    reference.workspace_path,
                    created_at_ms,
                )
                for reference in references
            ],
        )
        await db.executemany(
            statement("""
            INSERT INTO chat_code_delegation_artifacts(
                workspace_path,
                session_id,
                delegation_id,
                turn_id,
                created_at_ms
            )
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(workspace_path, session_id, delegation_id)
            DO UPDATE SET turn_id = excluded.turn_id
            """, mysql="""
            INSERT INTO chat_code_delegation_artifacts(
                workspace_path,
                session_id,
                delegation_id,
                turn_id,
                created_at_ms
            )
            VALUES (?, ?, ?, ?, ?)
            AS incoming ON DUPLICATE KEY UPDATE turn_id = incoming.turn_id
            """),
            [
                (
                    reference.workspace_path,
                    reference.session_id,
                    reference.delegation_id,
                    reference.turn_id,
                    created_at_ms,
                )
                for reference in references
            ],
        )

    @staticmethod
    def _same_completion_identity(
        existing: ChatMessageRecord,
        intended: ChatMessageRecord,
    ) -> bool:
        """Compare source-owned completion fields while preserving first render."""

        return (
            existing.message_id,
            existing.session_id,
            existing.turn_id,
            existing.user_id,
            existing.role,
            existing.message_kind,
            existing.payload_json,
            existing.is_final,
            existing.is_visible,
            existing.created_at_ms,
            existing.replaces_message_id,
            existing.persona_id,
            existing.reply_to_message_id,
        ) == (
            intended.message_id,
            intended.session_id,
            intended.turn_id,
            intended.user_id,
            intended.role,
            intended.message_kind,
            intended.payload_json,
            intended.is_final,
            intended.is_visible,
            intended.created_at_ms,
            intended.replaces_message_id,
            intended.persona_id,
            intended.reply_to_message_id,
        )

    async def mark_message_replaced(self, *, message_id: str, replaced_by_message_id: str) -> None:
        """Mark one message as replaced by another message."""
        await self._connections.initialize()
        async with self._connections.session() as db:
            await db.execute(
                """
                UPDATE chat_messages
                SET replaced_by_message_id = ?
                WHERE message_id = ?
                """,
                (replaced_by_message_id, message_id),
            )
            await db.commit()

    async def get_latest_message_for_turn(
        self,
        turn_id: str,
        *,
        message_kind: str | None = None,
    ) -> ChatMessageRecord | None:
        """Return the latest transcript message for one turn."""
        sql = statement("""
            SELECT {part0}
            FROM chat_messages
            WHERE turn_id = ?
        """, part0=MESSAGE_SELECT_COLUMNS)
        params: tuple[object, ...]
        if message_kind:
            sql += " AND message_kind = ?"
            params = (turn_id, message_kind)
        else:
            params = (turn_id,)
        sql += " ORDER BY created_at_ms DESC, sequence_no DESC LIMIT 1"
        row = await self._connections.fetchone(sql, params)
        if row is None:
            return None
        return self._row_to_message(row)

    async def get_latest_message_for_session(
        self,
        session_id: str,
        *,
        role: str | None = None,
        message_kind: str | None = None,
        exclude_turn_id: str | None = None,
    ) -> ChatMessageRecord | None:
        """Return the latest transcript message for one session."""
        sql = statement("""
            SELECT {part0}
            FROM chat_messages
            WHERE session_id = ?
              AND is_visible = 1
        """, part0=MESSAGE_SELECT_COLUMNS)
        params: list[object] = [session_id]
        if role:
            sql += " AND role = ?"
            params.append(role)
        if message_kind:
            sql += " AND message_kind = ?"
            params.append(message_kind)
        if exclude_turn_id:
            sql += " AND (turn_id IS NULL OR turn_id != ?)"
            params.append(exclude_turn_id)
        sql += " ORDER BY created_at_ms DESC, sequence_no DESC LIMIT 1"
        row = await self._connections.fetchone(sql, tuple(params))
        if row is None:
            return None
        return self._row_to_message(row)

    async def next_sequence_no(self, *, session_id: str) -> int:
        """Return the next display sequence number for one session."""
        row = await self._connections.fetchone(
            """
            SELECT COALESCE(MAX(sequence_no), 0) AS max_sequence_no
            FROM chat_messages
            WHERE session_id = ?
            """,
            (session_id,),
        )
        if row is None:
            return 1
        return int(row["max_sequence_no"] or 0) + 1

    async def get_message(self, message_id: str) -> ChatMessageRecord | None:
        """Return one transcript message by ID."""
        row = await self._connections.fetchone(
            statement("""
            SELECT {part0}
            FROM chat_messages
            WHERE message_id = ?
            """, part0=MESSAGE_SELECT_COLUMNS),
            (message_id,),
        )
        if row is None:
            return None
        return self._row_to_message(row)

    async def list_messages(
        self,
        *,
        session_id: str,
        start_message_id: str | None = None,
    ) -> list[ChatMessageRecord]:
        """List transcript messages from an optional inclusive frontier."""
        await self._connections.initialize()
        async with self._connections.session() as db:

            where_sql = "session_id = ?"
            params: list[object] = [session_id]
            normalized_start = str(start_message_id or "").strip()
            if normalized_start:
                boundary = await self._fetch_message_boundary(
                    db,
                    session_id=session_id,
                    message_id=normalized_start,
                )
                if boundary is not None:
                    frontier_sql, frontier_params = build_inclusive_frontier_filter(
                        boundary,
                        message_id=normalized_start,
                    )
                    where_sql += frontier_sql
                    params.extend(frontier_params)
            cur = await db.execute(
                statement("""
                SELECT {part0}
                FROM chat_messages
                WHERE {part1}
                ORDER BY {part2}
                """, part0=MESSAGE_SELECT_COLUMNS, part1=where_sql, part2=MESSAGE_ORDER_SQL),
                tuple(params),
            )
            rows = await cur.fetchall()
        return [self._row_to_message(row) for row in rows]

    async def list_messages_for_turn(
        self,
        *,
        turn_id: str,
    ) -> list[ChatMessageRecord]:
        """List one turn's transcript rows without scanning its whole session."""

        normalized_turn_id = str(turn_id or "").strip()
        if not normalized_turn_id:
            raise ValueError("Turn ID is required")
        await self._connections.initialize()
        async with self._connections.session() as db:

            cursor = await db.execute(
                statement("""
                SELECT {part0}
                FROM chat_messages
                WHERE turn_id = ?
                ORDER BY {part1}
                """, part0=MESSAGE_SELECT_COLUMNS, part1=MESSAGE_ORDER_SQL),
                (normalized_turn_id,),
            )
            rows = await cursor.fetchall()
        return [self._row_to_message(row) for row in rows]

    async def load_completed_transcripts(
        self, *, user_id: str, session_id: str, turn_ids: tuple[str, ...],
    ) -> dict[str, list[ChatMessageRecord]]:
        """Read transcript evidence and current admission together, including hidden bubbles."""
        if not user_id or not session_id or not turn_ids:
            return {}
        ordered = tuple(dict.fromkeys(turn_ids))
        result: dict[str, list[ChatMessageRecord]] = {}
        await self._connections.initialize()
        async with self._connections.session() as db:
            # Keep larger journal requests within both drivers' bind limits.
            # Each bounded conversational incident fits in one statement.
            for start in range(0, len(ordered), 500):
                batch = ordered[start:start + 500]
                rows = await db.execute_fetchall(
                    statement("""
                    SELECT {columns}
                    FROM chat_messages
                    WHERE turn_id IN (
                        SELECT t.turn_id
                        FROM chat_turns t
                        JOIN chat_sessions s ON s.session_id = t.session_id AND s.user_id = t.user_id
                        WHERE t.user_id = ? AND t.session_id = ? AND t.turn_id IN ({ids})
                          AND s.archived_at_ms IS NULL AND s.deleted_at_ms IS NULL
                          AND t.status = 'completed' AND t.superseded_by_turn_id IS NULL
                    )
                    ORDER BY turn_id, {ordering}
                    """, columns=MESSAGE_SELECT_COLUMNS, ids=", ".join("?" for _ in batch), ordering=MESSAGE_ORDER_SQL),
                    (user_id, session_id, *batch),
                )
                for row in rows:
                    message = self._row_to_message(row)
                    if not message.turn_id or message.turn_id not in batch:
                        return {}
                    if message.user_id != user_id or message.session_id != session_id:
                        return {}
                    result.setdefault(message.turn_id, []).append(message)
        return result

    @staticmethod
    async def _fetch_message_boundary(
        db: AsyncChatConnection,
        *,
        session_id: str,
        message_id: str,
    ) -> ChatRow | None:
        cursor = await db.execute(
            MESSAGE_FRONTIER_SELECT_SQL,
            (session_id, message_id),
        )
        return await cursor.fetchone()

    async def update_message_label(
        self,
        *,
        session_id: str,
        message_id: str,
        label: dict[str, object] | ChatMessageLabel | None,
    ) -> ChatMessageRecord | None:
        """Replace the durable label payload for one message and return the updated row."""
        await self._connections.initialize()
        normalized_label = self._normalize_message_label(label)
        async with self._connections.session() as db:
            await db.execute(
                """
                UPDATE chat_messages
                SET label_json = ?
                WHERE session_id = ?
                  AND message_id = ?
                """,
                (
                    self._serialize_message_label(normalized_label),
                    session_id,
                    message_id,
                ),
            )
            await db.execute(
                """
                UPDATE chat_sessions
                SET history_version = history_version + 1
                WHERE session_id = ?
                """,
                (session_id,),
            )
            await db.commit()
        return await self.get_message(message_id)

    async def hide_message(
        self,
        *,
        session_id: str,
        message_id: str,
    ) -> ChatMessageRecord | None:
        """Soft-delete one transcript message from display history."""
        await self._connections.initialize()
        async with self._connections.session() as db:
            cur = await db.execute(
                """
                UPDATE chat_messages
                SET is_visible = 0
                WHERE session_id = ?
                  AND message_id = ?
                  AND is_visible = 1
                """,
                (
                    session_id,
                    message_id,
                ),
            )
            if int(cur.rowcount or 0) <= 0:
                await db.rollback()
                return None
            await db.execute(
                """
                UPDATE chat_sessions
                SET history_version = history_version + 1
                WHERE session_id = ?
                """,
                (session_id,),
            )
            await db.commit()
        return await self.get_message(message_id)

    @staticmethod
    def _row_to_message(row: ChatRow) -> ChatMessageRecord:
        return row_to_message(row)

    @staticmethod
    def _normalize_message_label(
        label: dict[str, object] | ChatMessageLabel | None,
    ) -> ChatMessageLabel | None:
        return normalize_message_label(label)

    @staticmethod
    def _serialize_message_label(label: ChatMessageLabel | None) -> str | None:
        return serialize_message_label(label)

    @staticmethod
    def _parse_message_label(raw_label_json: object) -> ChatMessageLabel | None:
        return parse_message_label(raw_label_json)
