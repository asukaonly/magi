"""Read-side service for chat sessions and conversation history."""

from __future__ import annotations

from magi_plugin_sdk.storage_models.chat_cleanup import ChatCleanupPlan
from magi_plugin_sdk.storage_models.chat_client import TurnSnapshot
from magi_plugin_sdk.storage_models.chat_ownership import ChatAssetOwnership
from magi_chat_storage.ownership import read_asset_ownership

from magi_chat_storage.statements import statement

from magi_chat_storage.relational import ChatRow, ChatReadConnection, ChatReadDatabase

import asyncio
from magi_plugin_sdk.async_cleanup import finish_cleanup
from typing import TYPE_CHECKING, Any, Optional, Callable, TypeVar

from logging import getLogger as get_logger


from .host import ChatStorageHost
from magi_plugin_sdk.storage_models.chat_frontier import MESSAGE_FRONTIER_SELECT_SQL, MESSAGE_ORDER_SQL, build_inclusive_frontier_filter
from magi_plugin_sdk.storage_models.chat_reads import ChatAttachmentPage, ChatDisplayMessage, ChatAttachmentLocation, ChatMessageSourceIdentity, ChatSessionRenameResult, ChatSessionSummary, SessionWorkspaceUpdateResult
from magi_chat_storage.relational_read.delivery_operations import ChatDeliveryOperationsMixin
from magi_chat_storage.relational_read.history_cleanup import HistoryCleanup
from magi_chat_storage.relational_read.history_operations import ChatHistoryOperationsMixin
from magi_chat_storage.relational_read.session_cleanup import SessionCleanup
from magi_chat_storage.relational_read.session_operations import ChatSessionOperationsMixin
from magi_chat_storage.relational_read.schema import CHAT_MESSAGES_TABLE, CHAT_TURNS_TABLE
from magi_chat_storage.relational_read.serialization import apply_turn_ux_preferences, build_reply_preview, normalize_workspace_path, parse_label_payload, parse_message_payload_json, parse_turn_ux_preferences, row_to_display_message
from magi_chat_storage.relational_read.message_search import MessageSearchReader
from magi_chat_storage.relational_read.session_summaries import SessionSummaryReader

if TYPE_CHECKING:
    from magi_plugin_sdk.storage_models.chat import ChatContextUsageSnapshot, ChatMessageLabel, ChatUserTurnDeliveryRecord

logger = get_logger(__name__)

ReadResult = TypeVar("ReadResult")

class RelationalChatReadRepository(
    ChatDeliveryOperationsMixin,
    ChatSessionOperationsMixin,
    ChatHistoryOperationsMixin,
):
    """Query chat session and history from persistent storage."""

    def __init__(self, *, database: ChatReadDatabase, host: ChatStorageHost) -> None:
        self.host = host
        self.database = database

        self._conn: Optional[ChatReadConnection] = None

    def _get_conn(self) -> ChatReadConnection:
        """Return a connection owned by the selected read adapter."""
        if self._conn is None:
            self._conn = self.database.open()
        return self._conn

    @property
    def _session_summaries(self) -> SessionSummaryReader:
        return SessionSummaryReader(self.database.is_present, self._get_conn)

    @property
    def _message_search(self) -> MessageSearchReader:
        return MessageSearchReader(self.database.is_present, self._get_conn)

    def prepare_message_cleanup(self, user_id: str, session_id: str, message_id: str) -> ChatCleanupPlan | None:
        return HistoryCleanup(self).prepare_message_cleanup(user_id, session_id, message_id)

    def finish_message_cleanup(self, plan: ChatCleanupPlan) -> None:
        return HistoryCleanup(self).finish_message_cleanup(plan)

    def history_cleanup_scope(self, user_id: str, session_id: str) -> tuple[list[str], list[str]]:
        return HistoryCleanup(self).history_cleanup_scope(user_id, session_id)

    def prepare_history_cleanup(self, user_id: str, session_id: str, message_ids: list[str], turn_ids: list[str]) -> ChatCleanupPlan | None:
        return HistoryCleanup(self).prepare_history_cleanup(user_id, session_id, message_ids, turn_ids)

    def finish_history_cleanup(self, plan: ChatCleanupPlan) -> None:
        return HistoryCleanup(self).finish_history_cleanup(plan)

    def prepare_session_cleanup(self, user_id: str, session_id: str) -> ChatCleanupPlan | None:
        return SessionCleanup(self).prepare_session_cleanup(user_id, session_id)

    def finish_session_cleanup(self, plan: ChatCleanupPlan) -> None:
        return SessionCleanup(self).finish_session_cleanup(plan)

    def prepare_global_cleanup(self) -> ChatCleanupPlan:
        return SessionCleanup(self).prepare_global_cleanup()

    def finish_global_cleanup(self, plan: ChatCleanupPlan) -> None:
        return SessionCleanup(self).finish_global_cleanup(plan)

    def complete_global_clear(self) -> bool:
        return SessionCleanup(self).complete_global_clear()

    def get_interrupted_global_clear_count(self) -> int | None:
        return SessionCleanup(self).get_interrupted_global_clear_count()

    def reset_user_turn_delivery_after_failed_clear(self) -> int:
        return SessionCleanup(self).reset_user_turn_delivery_after_failed_clear()

    def get_active_asset_ownership(self) -> ChatAssetOwnership | None:
        return read_asset_ownership(self.database)

    def close(self) -> None:
        """Close the cached storage connection."""
        if self._conn is not None:
            try:
                self._conn.close()
            except Exception:
                pass
            self._conn = None

    async def acreate_new_session(
        self,
        user_id: str,
        workspace_path: str | None = None,
        idempotency_key: str | None = None,
    ) -> str:
        """Create a session without blocking the event loop."""
        return await self._run_threaded(lambda reader: reader.create_new_session(user_id, workspace_path, idempotency_key))

    def get_session_summary(self, user_id: str, session_id: str) -> ChatSessionSummary | None:
        return self._session_summaries.get(user_id, session_id)

    def get_session_summaries_batch(
        self, user_id: str, session_ids: list[str],
    ) -> dict[str, ChatSessionSummary]:
        return self._session_summaries.get_batch(user_id, session_ids)

    def list_sessions(self, user_id: str, limit: int = 30) -> list[ChatSessionSummary]:
        return self._session_summaries.list_recent(user_id, limit)

    async def aget_session_summary(
        self,
        user_id: str,
        session_id: str,
    ) -> ChatSessionSummary | None:
        """Load one session summary without blocking the event loop."""
        return await self._run_threaded(lambda reader: reader.get_session_summary(user_id, session_id))

    async def aget_session_summaries_batch(
        self,
        user_id: str,
        session_ids: list[str],
    ) -> dict[str, "ChatSessionSummary"]:
        """Fetch multiple session summaries in one query without blocking."""
        return await self._run_threaded(lambda reader: reader.get_session_summaries_batch(user_id, session_ids))

    async def alist_sessions(self, user_id: str, limit: int = 30) -> list[ChatSessionSummary]:
        """List sessions without blocking the event loop."""
        return await self._run_threaded(lambda reader: reader.list_sessions(user_id, limit))

    async def alist_session_page(
        self, user_id: str, limit: int = 50, before: str | None = None,
        known_revision: str | None = None,
    ) -> dict[str, Any]:
        """Read one session page and its revision from the same database snapshot."""
        return await self._run_threaded(lambda reader: reader.list_session_page(user_id, limit, before, known_revision))

    def list_session_page(
        self, user_id: str, limit: int = 50, before: str | None = None,
        known_revision: str | None = None,
    ) -> dict[str, Any]:
        return self._session_summaries.page(user_id, limit, before, known_revision)

    async def asearch_messages(
        self,
        user_id: str,
        query: str,
        limit: int = 30,
        before: str | None = None,
        session_id: str | None = None,
    ) -> dict[str, Any]:
        """Search visible messages across active sessions without blocking."""
        return await self._run_threaded(
            lambda reader: reader.search_messages(user_id, query, limit, before, session_id)
        )

    def search_messages(
        self,
        user_id: str,
        query: str,
        limit: int = 30,
        before: str | None = None,
        session_id: str | None = None,
    ) -> dict[str, Any]:
        return self._message_search.search(user_id, query, limit, before, session_id)

    async def aget_turn_snapshot(self, user_id: str, session_id: str, turn_id: str) -> TurnSnapshot:
        from magi_chat_storage.relational_read.turn_snapshot import turn_snapshot

        return await self._run_threaded(lambda reader: turn_snapshot(reader, user_id, session_id, turn_id))

    async def aget_history_page(
        self, user_id: str, session_id: str, limit: int = 50, before: str | None = None,
        known_revision: str | None = None, turn_id: str | None = None,
    ) -> dict[str, Any]:
        """Read a bounded transcript page without blocking the event loop."""
        return await self._run_threaded(lambda reader: reader.get_history_page(user_id, session_id, limit, before, known_revision, turn_id))

    def get_history_page(
        self, user_id: str, session_id: str, limit: int = 50, before: str | None = None,
        known_revision: str | None = None, turn_id: str | None = None,
    ) -> dict[str, Any]:
        from magi_chat_storage.relational_read.pagination import history_page

        return history_page(self, user_id, session_id, max(1, min(limit, 200)), before, known_revision, turn_id)

    async def alist_workspace_paths(self, user_id: str) -> list[str]:
        """List all non-deleted session workspaces without loading sessions."""
        return await self._run_threaded(lambda reader: reader.list_workspace_paths(user_id))

    async def arename_session(
        self, user_id: str, session_id: str, title: str
    ) -> ChatSessionRenameResult:
        """Rename a session without blocking the event loop."""
        return await self._run_threaded(lambda reader: reader.rename_session(user_id, session_id, title))

    async def aupdate_session_workspace(
        self,
        user_id: str,
        session_id: str,
        workspace_path: str | None,
    ) -> SessionWorkspaceUpdateResult:
        """Update a session workspace path without blocking the event loop."""
        return await self._run_threaded(lambda reader: reader.update_session_workspace(user_id, session_id, workspace_path))


    async def alist_session_turn_ids(self, user_id: str, session_id: str) -> list[str]:
        """Load all source turn identities before deleting a session."""
        return await self._run_threaded(lambda reader: reader.list_session_turn_ids(user_id, session_id))

    async def abackfill_cleared_chat_scopes(
        self,
        session_ids: list[str],
        message_scopes: list[tuple[str, str]],
    ) -> dict[str, int]:
        """Restore durable chat barriers without blocking the event loop."""

        return await self._run_threaded(lambda reader: reader.backfill_cleared_chat_scopes(session_ids, message_scopes))

    async def aget_message_source_identity(
        self,
        user_id: str,
        session_id: str,
        message_id: str,
    ) -> ChatMessageSourceIdentity | None:
        """Resolve one persisted message to its exact memory source identity."""
        return await self._run_threaded(lambda reader: reader.get_message_source_identity(user_id, session_id, message_id))

    async def alist_message_replacement_source_identities(
        self,
        user_id: str,
        session_id: str,
        message_id: str,
    ) -> list[ChatMessageSourceIdentity]:
        """Snapshot every persisted revision of one logical message."""

        return await self._run_threaded(lambda reader: reader.list_message_replacement_source_identities(user_id, session_id, message_id))

    async def alist_session_message_source_identities(
        self,
        user_id: str,
        session_id: str,
    ) -> list[ChatMessageSourceIdentity]:
        """Snapshot message sources before clearing a transcript."""
        return await self._run_threaded(lambda reader: reader.list_session_message_source_identities(user_id, session_id))

    async def aget_conversation_history(
        self,
        user_id: str,
        session_id: str,
        limit: int | None = 200,
    ) -> list[ChatDisplayMessage]:
        """Load conversation history without blocking the event loop."""
        return await self._run_threaded(lambda reader: reader.get_conversation_history(user_id, session_id, limit))

    async def aget_latest_context_usage(
        self,
        user_id: str,
        session_id: str,
    ) -> "ChatContextUsageSnapshot | None":
        """Load the latest durable visible-answer usage without blocking."""

        return await self._run_threaded(lambda reader: reader.get_latest_context_usage(user_id, session_id))

    async def aget_session_attachment_page(
        self, user_id: str, session_id: str, *, limit: int = 40, before: str | None = None,
    ) -> ChatAttachmentPage:
        from .relational_read.attachment_page import attachment_page

        return await self._run_threaded(
            lambda reader: attachment_page(reader, user_id, session_id, limit=limit, before=before)
        )

    async def aget_display_history(
        self,
        user_id: str,
        session_id: str,
        limit: int = 200,
    ) -> list[ChatDisplayMessage]:
        """Load display history without blocking the event loop."""
        return await self._run_threaded(lambda reader: reader.get_display_history(user_id, session_id, limit))

    async def aget_display_message(
        self,
        user_id: str,
        session_id: str,
        message_id: str,
        final_only: bool = False,
    ) -> ChatDisplayMessage | None:
        """Load one visible display message without blocking the event loop."""
        return await self._run_threaded(lambda reader: reader.get_display_message(user_id, session_id, message_id, final_only))

    async def aget_attachment_location(self, user_id: str, session_id: str, attachment_id: str) -> ChatAttachmentLocation | None:
        """Resolve attachment ownership without exposing a database handle to the gateway."""
        return await self._run_threaded(lambda reader: reader.get_attachment_location(user_id, session_id, attachment_id))







    async def acomplete_global_clear(self) -> bool:
        """Release the global barrier after external conversation cleanup."""

        return await self._run_threaded(lambda reader: reader.complete_global_clear())

    async def aget_interrupted_global_clear_count(self) -> int | None:
        """Read the count committed by an interrupted global clear."""

        return await self._run_threaded(lambda reader: reader.get_interrupted_global_clear_count())

    async def areset_user_turn_delivery_after_failed_clear(self) -> int:
        """Make surviving turns replayable after a failed destructive clear."""
        return await self._run_threaded(lambda reader: reader.reset_user_turn_delivery_after_failed_clear())

    async def alist_recoverable_user_turn_deliveries(
        self,
        user_id: str | None = None,
        session_id: str | None = None,
        limit: int = 1000,
        after: "ChatUserTurnDeliveryRecord | None" = None,
    ) -> list["ChatUserTurnDeliveryRecord"]:
        """Load non-terminal runtime envelopes without blocking the event loop."""
        return await self._run_threaded(lambda reader: reader.list_recoverable_user_turn_deliveries(user_id, session_id, limit, after))

    async def abump_nonterminal_user_turn_delivery_attempts(
        self,
        user_id: str,
        session_id: str,
        excluded_turn_ids: list[str],
        updated_at_ms: int,
        bump_survivors: bool = True,
    ) -> list["ChatUserTurnDeliveryRecord"]:
        """Invalidate session-local survivor attempts without blocking."""
        return await self._run_threaded(lambda reader: reader.bump_nonterminal_user_turn_delivery_attempts(user_id, session_id, excluded_turn_ids, updated_at_ms, bump_survivors))







    def _list_chat_snapshot_asset_references(
        self,
        *,
        session_id: str,
        turn_ids: list[str],
        delete_entire_session: bool,
    ) -> list[tuple[str, str]]:
        return self.host.list_snapshot_asset_references(
            session_id=session_id,
            turn_ids=turn_ids,
            delete_entire_session=delete_entire_session,
        )


    def _query_chat_message_rows(
        self,
        *,
        user_id: str,
        session_id: str,
        message_kinds: tuple[str, ...] | None,
        visible_only: bool,
        exclude_replaced: bool,
        start_message_id: str | None = None,
    ) -> list[ChatRow]:
        query = statement("""
            SELECT message_id, session_id, turn_id, user_id, role, message_kind,
                   content_text, payload_json, is_final, is_visible, created_at_ms,
                     sequence_no, replaces_message_id, replaced_by_message_id, persona_id,
                     reply_to_message_id, label_json
            FROM {part0}
            WHERE user_id = ?
              AND session_id = ?
        """, part0=CHAT_MESSAGES_TABLE)
        params: list[Any] = [user_id, session_id]
        if message_kinds:
            query += statement(""" AND message_kind IN ({part0})""", part0=', '.join('?' for _ in message_kinds))
            params.extend(message_kinds)
        if visible_only:
            query += " AND is_visible = 1"
        if exclude_replaced:
            query += " AND replaced_by_message_id IS NULL"
        conn = self._get_conn()
        normalized_start = str(start_message_id or "").strip()
        if normalized_start:
            boundary = conn.execute(
                MESSAGE_FRONTIER_SELECT_SQL,
                (session_id, normalized_start),
            ).fetchone()
            if boundary is not None:
                frontier_sql, frontier_params = build_inclusive_frontier_filter(
                    boundary,
                    message_id=normalized_start,
                )
                query += frontier_sql
                params.extend(frontier_params)
        query += statement(""" ORDER BY {part0}""", part0=MESSAGE_ORDER_SQL)
        return conn.execute(query, params).fetchall()

    def _query_turn_rows(self, *, user_id: str, session_id: str) -> list[ChatRow]:
        conn = self._get_conn()
        return conn.execute(
            statement("""
            SELECT turn_id, session_id, user_id, status, response_mode, execution_mode,
                     ux_plan_json, created_at_ms, updated_at_ms, completed_at_ms,
                     error_text, run_id, run_revision, run_disposition
            FROM {part0}
            WHERE user_id = ?
              AND session_id = ?
            ORDER BY created_at_ms ASC, updated_at_ms ASC
            """, part0=CHAT_TURNS_TABLE),
            (user_id, session_id),
        ).fetchall()

    @staticmethod
    def _parse_turn_ux_preferences(raw_ux_plan_json: str | None) -> dict[str, Any]:
        return parse_turn_ux_preferences(raw_ux_plan_json)

    @staticmethod
    def _apply_turn_ux_preferences(
        message: ChatDisplayMessage,
        preferences: dict[str, Any] | None,
    ) -> None:
        apply_turn_ux_preferences(message, preferences)

    @staticmethod
    def _row_to_display_message(row: ChatRow) -> ChatDisplayMessage | None:
        return row_to_display_message(row)

    @staticmethod
    def _build_reply_preview(target_row: ChatRow | None) -> dict[str, Any] | None:
        return build_reply_preview(target_row)

    def _attach_reply_previews(
        self,
        *,
        rows: list[ChatRow],
        messages: list[ChatDisplayMessage],
    ) -> None:
        rows_by_message_id = {
            str(row["message_id"]): row for row in rows if row["message_id"] is not None
        }
        for row, message in zip(rows, messages, strict=True):
            reply_to_message_id = str(row["reply_to_message_id"] or "").strip()
            if not reply_to_message_id:
                message.reply_to = None
                continue
            target_row = rows_by_message_id.get(reply_to_message_id)
            if target_row is None:
                target_user_id = str(row["user_id"] or "").strip()
                target_session_id = str(row["session_id"] or "").strip()
                target_row = (
                    self._get_conn()
                    .execute(
                        statement("""
                    SELECT message_id, role, message_kind, content_text
                    FROM {part0}
                    WHERE message_id = ?
                      AND user_id = ?
                      AND session_id = ?
                      AND is_visible = 1
                    """, part0=CHAT_MESSAGES_TABLE),
                        (reply_to_message_id, target_user_id, target_session_id),
                    )
                    .fetchone()
                )
            message.reply_to = self._build_reply_preview(target_row)

    @staticmethod
    def _parse_message_payload_json(raw_payload_json: str | None) -> dict[str, Any]:
        return parse_message_payload_json(raw_payload_json)

    @staticmethod
    def _parse_label_payload(raw_label_json: str | None) -> ChatMessageLabel | None:
        return parse_label_payload(raw_label_json)

    @staticmethod
    def _normalize_workspace_path(workspace_path: str | None) -> str | None:
        return normalize_workspace_path(workspace_path)

    async def _run_threaded(self, operation: Callable[[RelationalChatReadRepository], ReadResult]) -> ReadResult:
        return await finish_cleanup(asyncio.to_thread(self._run_isolated, operation))

    def _run_isolated(self, operation: Callable[[RelationalChatReadRepository], ReadResult]) -> ReadResult:
        service = self.fork()
        try:
            return operation(service)
        finally:
            service.close()


    def fork(self) -> RelationalChatReadRepository:
        return RelationalChatReadRepository(
            database=self.database,
            host=self.host,
        )
