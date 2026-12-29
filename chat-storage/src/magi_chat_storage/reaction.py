"""Persist a validated reaction on the user message that owns a delivery."""

from __future__ import annotations

from magi_plugin_sdk.storage_models.chat import ChatMessageLabel

from magi_chat_storage.relational import AsyncChatConnection
from magi_chat_storage.serialization import serialize_message_label
from magi_chat_storage.user_turn_delivery_rows import fetch_user_turn_delivery_record_row


async def apply_reaction(
    db: AsyncChatConnection, *, turn_id: str, session_id: str, user_id: str, emoji: str,
) -> None:
    """Require the original, still visible user input in the outcome transaction."""
    source = await fetch_user_turn_delivery_record_row(db, turn_id=turn_id)
    if source is None or source["user_id"] != user_id or source["session_id"] != session_id:
        raise ValueError("Reaction has no matching user input")
    label = ChatMessageLabel(
        kind="emoji", text=emoji, applied_by="assistant", source="reaction_only",
        created_at_ms=int(source["created_at_ms"]),
    )
    result = await db.execute(
        """
        UPDATE chat_messages
        SET label_json = ?
        WHERE message_id = ? AND turn_id = ? AND session_id = ? AND user_id = ?
          AND role = 'user' AND message_kind = 'user_text' AND is_visible = 1
        """,
        (serialize_message_label(label), source["message_id"], turn_id, session_id, user_id),
    )
    if result.rowcount != 1:
        raise ValueError("Reaction requires the visible user input")
