"""Cross-session full-text message search shared by relational chat readers."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from magi_plugin_sdk.storage_models.chat_reads import ChatMessageSearchHit

from ..relational import ChatReadConnection
from ..statements import statement
from .schema import CHAT_MESSAGES_TABLE, CHAT_SESSIONS_TABLE

_SEARCHABLE_MESSAGE_KINDS = (
    "user_text",
    "ask_response",
    "command_invocation",
    "assistant_final",
    "assistant_interim",
    "assistant_reaction",
    "assistant_rhythm_segment",
    "ask_request",
)

_MAX_SNIPPET_LENGTH = 180


def _escape_like(value: str) -> str:
    return value.replace("!", "!!").replace("%", "!%").replace("_", "!_")


def _build_snippet(content: str, query: str) -> str:
    collapsed = " ".join(content.split())
    if len(collapsed) <= _MAX_SNIPPET_LENGTH:
        return collapsed
    needle = query.lower()
    pos = collapsed.lower().find(needle)
    if pos < 0:
        return collapsed[: _MAX_SNIPPET_LENGTH - 1].rstrip() + "…"
    half = max(20, (_MAX_SNIPPET_LENGTH - len(needle)) // 2)
    start = max(0, pos - half)
    end = min(len(collapsed), start + _MAX_SNIPPET_LENGTH)
    if end == len(collapsed):
        start = max(0, end - _MAX_SNIPPET_LENGTH)
    segment = collapsed[start:end].strip()
    if start > 0:
        segment = "…" + segment
    if end < len(collapsed):
        segment = segment + "…"
    return segment


class MessageSearchReader:
    """Search visible, active conversation messages across sessions."""

    def __init__(
        self,
        is_present: Callable[[], bool],
        get_connection: Callable[[], ChatReadConnection],
    ) -> None:
        self._is_present = is_present
        self._get_connection = get_connection

    def search(
        self,
        user_id: str,
        query: str,
        limit: int = 30,
        offset: int = 0,
        session_id: str | None = None,
    ) -> dict[str, Any]:
        user_id = str(user_id).strip()
        normalized = " ".join(str(query or "").split())
        if not user_id:
            raise ValueError("User ID is required")
        limit = max(1, min(int(limit), 100))
        offset = max(0, int(offset))
        if not normalized:
            return {
                "user_id": user_id,
                "query": "",
                "hits": [],
                "count": 0,
                "has_more": False,
                "next_offset": None,
            }
        if not self._is_present():
            raise RuntimeError("Chat storage is unavailable")

        pattern = f"%{_escape_like(normalized.lower())}%"
        kind_placeholders = ", ".join("?" for _ in _SEARCHABLE_MESSAGE_KINDS)
        sql = statement(
            """
            SELECT m.message_id, m.session_id, s.title AS session_title,
                   m.role, m.message_kind, m.content_text, m.created_at_ms
            FROM {messages} m
            JOIN {sessions} s
              ON s.session_id = m.session_id AND s.user_id = m.user_id
            WHERE m.user_id = ?
              AND s.deleted_at_ms IS NULL
              AND s.archived_at_ms IS NULL
              AND m.is_visible = 1
              AND m.replaced_by_message_id IS NULL
              AND m.content_text IS NOT NULL
              AND m.message_kind IN ({kinds})
              AND LOWER(m.content_text) LIKE ? ESCAPE '!'
            """,
            messages=CHAT_MESSAGES_TABLE,
            sessions=CHAT_SESSIONS_TABLE,
            kinds=kind_placeholders,
        )
        params: list[Any] = [user_id, *_SEARCHABLE_MESSAGE_KINDS, pattern]
        target_session = str(session_id or "").strip()
        if target_session:
            sql += " AND m.session_id = ?"
            params.append(target_session)
        sql += " ORDER BY m.created_at_ms DESC, m.sequence_no DESC, m.message_id DESC LIMIT ? OFFSET ?"
        params.extend([limit + 1, offset])

        conn = self._get_connection()
        conn.begin_read()
        try:
            rows = conn.execute(sql, params).fetchall()
        finally:
            conn.rollback()

        has_more = len(rows) > limit
        rows = rows[:limit]
        hits = [
            ChatMessageSearchHit(
                message_id=str(row["message_id"]),
                session_id=str(row["session_id"]),
                session_title=str(row["session_title"] or ""),
                role=str(row["role"] or ""),
                message_kind=str(row["message_kind"] or ""),
                snippet=_build_snippet(str(row["content_text"] or ""), normalized),
                timestamp=int(row["created_at_ms"] or 0),
            ).to_dict()
            for row in rows
        ]
        return {
            "user_id": user_id,
            "query": normalized,
            "hits": hits,
            "count": len(hits),
            "has_more": has_more,
            "next_offset": (offset + limit) if has_more else None,
        }
