"""Cross-session full-text message search shared by relational chat readers."""

from __future__ import annotations

import time
from collections.abc import Callable
from hashlib import sha256
from typing import Any

from magi_plugin_sdk.storage_models.chat_reads import ChatMessageSearchHit

from ..relational import ChatReadConnection
from ..statements import ChatSql, statement
from .pagination import decode_page_cursor, encode_page_cursor, read_revision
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


def normalize_search_text(text: str) -> str:
    """Collapse Unicode whitespace and lowercase both sides of literal matches."""
    return " ".join(text.split()).lower()


def _contains_text(phrase: bool) -> ChatSql:
    # Single words need no whitespace normalization. MySQL 8's ICU space
    # class omits the four information separators recognized by str.split().
    mysql_text = "m.content_text"
    if phrase:
        mysql_text = (
            "REGEXP_REPLACE(m.content_text, "
            "CONCAT('[[:space:]', CHAR(28, 29, 30, 31 USING utf8mb4), ']+'), ' ')"
        )
    return statement(
        "instr(magi_chat_search_text(m.content_text), magi_chat_search_text(?)) > 0",
        mysql=f"INSTR(LOWER({mysql_text}), LOWER(?)) > 0",
    )


def _build_snippet(content: str, query: str) -> str:
    collapsed = " ".join(content.split())
    if len(collapsed) <= _MAX_SNIPPET_LENGTH:
        return collapsed
    needle = query.lower()
    lowered = collapsed.lower()
    pos = lowered.find(needle)
    if pos < 0:
        return collapsed[: _MAX_SNIPPET_LENGTH - 1].rstrip() + "…"
    # Unicode lowercasing can expand characters such as İ. Translate the
    # match back to source coordinates before slicing the original text.
    if len(lowered) != len(collapsed):
        offset = 0
        for index, character in enumerate(collapsed):
            offset += len(character.lower())
            if offset > pos:
                pos = index
                break
    half = max(0, (_MAX_SNIPPET_LENGTH - len(needle)) // 2)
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
        before: str | None = None,
        session_id: str | None = None,
    ) -> dict[str, Any]:
        user_id = str(user_id).strip()
        normalized = " ".join(str(query or "").split())
        if not user_id:
            raise ValueError("User ID is required")
        limit = max(1, min(int(limit), 100))
        target_session = session_id.strip() if session_id is not None else None
        if target_session == "":
            raise ValueError("Session ID is required")
        if not normalized:
            return {
                "user_id": user_id,
                "query": "",
                "hits": [],
                "count": 0,
                "has_more": False,
                "next_before": None,
            }
        if not self._is_present():
            raise RuntimeError("Chat storage is unavailable")

        kind_placeholders = ", ".join("?" for _ in _SEARCHABLE_MESSAGE_KINDS)
        sql = statement(
            """
            SELECT m.message_id, m.session_id, s.title AS session_title,
                   m.role, m.message_kind, m.content_text, m.created_at_ms, m.sequence_no
            FROM {messages} m
            JOIN {sessions} s
              ON s.session_id = m.session_id AND s.user_id = m.user_id
            WHERE m.user_id = ?
              AND s.deleted_at_ms IS NULL
              AND s.archived_at_ms IS NULL
              AND m.is_visible = 1
              AND (m.message_kind <> 'assistant_rhythm_segment' OR m.created_at_ms <= ?)
              AND m.replaced_by_message_id IS NULL
              AND m.content_text IS NOT NULL
              AND m.message_kind IN ({kinds})
              AND {contains_text}
            """,
            messages=CHAT_MESSAGES_TABLE,
            sessions=CHAT_SESSIONS_TABLE,
            kinds=kind_placeholders,
            contains_text=_contains_text(" " in normalized),
        )
        params: list[Any] = [user_id, time.time_ns() // 1_000_000, *_SEARCHABLE_MESSAGE_KINDS, normalized]
        if target_session:
            sql += " AND m.session_id = ?"
            params.append(target_session)
        scope = ["search", user_id, target_session or "", sha256(normalized.encode()).hexdigest()]

        conn = self._get_connection()
        conn.begin_read()
        try:
            revision = read_revision(conn, user_id, "")
            boundary = decode_page_cursor(before, scope=scope, revision=revision)
            if boundary is not None:
                sql += " AND (m.created_at_ms, m.sequence_no, m.message_id) < (?, ?, ?)"
                params.extend(boundary)
            sql += " ORDER BY m.created_at_ms DESC, m.sequence_no DESC, m.message_id DESC LIMIT ?"
            params.append(limit + 1)
            rows = conn.execute(sql, params).fetchall()
        finally:
            conn.rollback()

        has_more = len(rows) > limit
        rows = rows[:limit]
        next_before = None
        if has_more:
            last = rows[-1]
            next_before = encode_page_cursor(
                scope, revision, [last["created_at_ms"], last["sequence_no"], last["message_id"]]
            )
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
            "next_before": next_before,
        }
