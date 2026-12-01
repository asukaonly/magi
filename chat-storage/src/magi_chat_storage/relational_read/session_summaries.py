"""Active session summary queries shared by the relational chat readers."""

from __future__ import annotations

from collections.abc import Callable
from logging import getLogger
from typing import Any

from magi_plugin_sdk.storage_models.chat_reads import ChatSessionSummary

from ..relational import ChatReadConnection
from .pagination import decode_page_cursor, encode_page_cursor, read_revision
from .serialization import row_to_session_summary

logger = getLogger(__name__)

_VISIBLE_SESSION_SELECT = """
    SELECT session_id, title, title_overridden, last_message_preview,
           last_user_message_preview, workspace_path, updated_at_ms, created_at_ms,
           last_message_at_ms, message_count, history_version
    FROM chat_sessions
    WHERE user_id = ? AND deleted_at_ms IS NULL AND archived_at_ms IS NULL
"""


class SessionSummaryReader:
    """Read the same visible session projection through an adapter-owned connection."""

    def __init__(
        self,
        is_present: Callable[[], bool],
        get_connection: Callable[[], ChatReadConnection],
    ) -> None:
        self._is_present = is_present
        self._get_connection = get_connection

    def get(self, user_id: str, session_id: str) -> ChatSessionSummary | None:
        user_id, session_id = str(user_id).strip(), str(session_id).strip()
        if not user_id or not session_id:
            raise ValueError("User ID and session ID are required")
        if not self._is_present():
            return None
        row = self._get_connection().execute(
            _VISIBLE_SESSION_SELECT + " AND session_id = ?", (user_id, session_id)
        ).fetchone()
        return row_to_session_summary(row) if row is not None else None

    def get_batch(self, user_id: str, session_ids: list[str]) -> dict[str, ChatSessionSummary]:
        user_id = str(user_id).strip()
        if not user_id or not session_ids or not self._is_present():
            return {}
        ids = [str(sid).strip() for sid in session_ids if str(sid).strip()]
        if not ids:
            return {}
        placeholders = ", ".join("?" for _ in ids)
        rows = self._get_connection().execute(
            _VISIBLE_SESSION_SELECT + f" AND session_id IN ({placeholders})", (user_id, *ids)
        ).fetchall()
        return {str(row["session_id"]): row_to_session_summary(row) for row in rows}

    def list_recent(self, user_id: str, limit: int) -> list[ChatSessionSummary]:
        limit = max(1, min(limit, 200))
        if not self._is_present():
            return []
        try:
            rows = self._get_connection().execute(
                _VISIBLE_SESSION_SELECT + " ORDER BY updated_at_ms DESC, created_at_ms DESC LIMIT ?",
                (user_id, limit),
            ).fetchall()
        except Exception:
            logger.exception("Failed to query session list")
            raise
        return [row_to_session_summary(row) for row in rows]

    def page(
        self, user_id: str, limit: int, before: str | None, known_revision: str | None,
    ) -> dict[str, Any]:
        """Read the revision, page and continuation cursor in one snapshot."""
        limit = max(1, min(limit, 200))
        if not self._is_present():
            raise RuntimeError("Chat storage is unavailable")
        conn = self._get_connection()
        conn.begin_read()
        try:
            revision = read_revision(conn, user_id, "")
            scope = ["sessions", user_id]
            boundary = decode_page_cursor(before, scope=scope, revision=revision)
            result: dict[str, Any] = {
                "user_id": user_id,
                "sessions": [],
                "count": 0,
                "revision": revision,
                "not_modified": False,
                "has_more": False,
                "next_before": None,
            }
            if before is None and known_revision == revision:
                result["not_modified"] = True
                return result
            query = _VISIBLE_SESSION_SELECT
            params: list[Any] = [user_id]
            if boundary is not None:
                query += " AND (updated_at_ms, created_at_ms, session_id) < (?, ?, ?)"
                params.extend(boundary)
            query += " ORDER BY updated_at_ms DESC, created_at_ms DESC, session_id DESC LIMIT ?"
            params.append(limit + 1)
            rows = conn.execute(query, params).fetchall()
            result["has_more"] = len(rows) > limit
            rows = rows[:limit]
            result["sessions"] = [row_to_session_summary(row).to_dict() for row in rows]
            result["count"] = len(rows)
            if result["has_more"]:
                row = rows[-1]
                result["next_before"] = encode_page_cursor(
                    scope, revision, [row["updated_at_ms"], row["created_at_ms"], row["session_id"]]
                )
            return result
        finally:
            conn.rollback()
