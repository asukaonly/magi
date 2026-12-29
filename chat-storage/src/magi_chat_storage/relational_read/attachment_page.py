"""Keyset pagination over visible, managed message attachments."""

from __future__ import annotations

from hashlib import sha256
import json
from typing import TYPE_CHECKING, Any

from magi_plugin_sdk.storage_models.chat_reads import ChatAttachmentPage

from ..statements import statement
from .pagination import decode_ordered_key, encode_page_cursor
from .schema import CHAT_ATTACHMENTS_TABLE, CHAT_MESSAGES_TABLE, CHAT_SESSIONS_TABLE

if TYPE_CHECKING:
    from ..relational_reader import RelationalChatReadRepository


# A message may span pages. Use the original array ordinal, even when
# adjacent files have identical names or opaque, unordered identifiers.
_EXPAND = statement(
    "JOIN json_each(m.payload_json, '$.attachments') AS item ON item.type = 'object'",
    mysql="""JOIN JSON_TABLE(m.payload_json, '$.attachments[*]' COLUMNS (
        item_pos FOR ORDINALITY, attachment_id VARCHAR(1024) PATH '$.attachment_id',
        parse_status VARCHAR(128) PATH '$.parse_status',
        page_count BIGINT PATH '$.page_count', character_count BIGINT PATH '$.character_count'
    )) AS item ON TRUE""",
)
_POSITION = statement("item.key", mysql="(item.item_pos - 1)")
_ID = statement("json_extract(item.value, '$.attachment_id')", mysql="item.attachment_id")
_ATTRIBUTES = statement(
    """json_extract(item.value, '$.parse_status') AS parse_status,
       json_extract(item.value, '$.page_count') AS page_count,
       json_extract(item.value, '$.character_count') AS character_count""",
    mysql="item.parse_status, item.page_count, item.character_count",
)
_FIELDS = ("attachment_id", "turn_id", "kind", "original_name", "page_count", "character_count", "parse_status")


def attachment_page(
    reader: RelationalChatReadRepository, user_id: str, session_id: str, *, limit: int, before: str | None,
) -> ChatAttachmentPage:
    """Reapply visibility on every page, independent of the anchor's continued existence."""
    if not user_id.strip() or not session_id.strip():
        raise ValueError("Attachment listing requires a user and a session")
    scope = ["attachment", sha256(json.dumps([user_id, session_id]).encode()).hexdigest()]
    key = decode_ordered_key(before, scope=scope, revision="live", fields=4) if before is not None else []
    if not reader.database.is_present():
        return ChatAttachmentPage([])
    size = min(max(limit, 1), 200)
    seek = statement(
        "AND (m.created_at_ms, m.sequence_no, m.message_id, {position}) < (?, ?, ?, ?)",
        position=_POSITION,
    ) if key else ""
    rows = reader._get_conn().execute(
        statement("""
            SELECT a.attachment_id, a.turn_id, a.kind, a.original_name, {attributes},
                   m.created_at_ms, m.sequence_no, m.message_id, {position} AS item_position
            FROM {messages} AS m
            JOIN {sessions} AS s ON s.session_id = m.session_id AND s.user_id = m.user_id
            {expand}
            JOIN {attachments} AS a ON a.message_id = m.message_id
                 AND a.attachment_id = {identity} AND a.turn_id = m.turn_id
                 AND a.session_id = m.session_id AND a.user_id = m.user_id
            WHERE m.user_id = ? AND m.session_id = ? AND s.deleted_at_ms IS NULL
              AND m.is_visible = 1 AND m.replaced_by_message_id IS NULL {seek}
            ORDER BY m.created_at_ms DESC, m.sequence_no DESC, m.message_id DESC, item_position DESC
            LIMIT ?
        """, messages=CHAT_MESSAGES_TABLE, sessions=CHAT_SESSIONS_TABLE, attachments=CHAT_ATTACHMENTS_TABLE,
            position=_POSITION, attributes=_ATTRIBUTES, expand=_EXPAND, identity=_ID, seek=seek),
        (user_id, session_id, *key, size + 1),
    ).fetchall()
    continuation = None
    if len(rows) > size:
        anchor = rows[size - 1]
        continuation = encode_page_cursor(scope, "live", [
            anchor["created_at_ms"], anchor["sequence_no"], anchor["message_id"], anchor["item_position"],
        ])
    references: list[dict[str, Any]] = [
        {field: row[field] for field in _FIELDS if row[field] is not None} for row in reversed(rows[:size])
    ]
    return ChatAttachmentPage(references, continuation)
