"""Inspect assistant presentation under the turn's acceptance transaction."""
from __future__ import annotations

from dataclasses import dataclass

from magi_plugin_sdk.storage_models.chat import ChatMessageRecord
from magi_plugin_sdk.storage_models.chat_rhythm import MAX_RHYTHM_SEGMENT_COUNT, complete_visible_rhythm_segments

from magi_chat_storage.messages import MESSAGE_SELECT_COLUMNS
from magi_chat_storage.relational import AsyncChatConnection
from magi_chat_storage.serialization import row_to_message
from magi_chat_storage.statements import statement


@dataclass(frozen=True, slots=True)
class ExistingReply:
    """Classify the existing output once for success and failure finalizers."""

    turn_id: str
    count: int
    has_delivery: bool
    final: ChatMessageRecord | None
    rhythm: list[ChatMessageRecord] | None

    @property
    def complete(self) -> bool:
        return self.final is not None or self.rhythm is not None

    async def retire_incomplete(self, db: AsyncChatConnection) -> None:
        """Retire the whole unpublished fragment set or abort the transaction."""
        if self.complete:
            raise ValueError("Cannot retire a complete reply")
        if not self.count:
            return
        if self.has_delivery:
            raise RuntimeError("Cannot retire an incomplete reply with outbound deliveries")
        hidden = await db.execute(
            """
            UPDATE chat_messages
            SET is_visible = 0
            WHERE turn_id = ? AND role = 'assistant' AND is_visible = 1
              AND message_kind IN ('assistant_final', 'assistant_rhythm_segment')
            """,
            (self.turn_id,),
        )
        if hidden.rowcount != self.count:
            raise RuntimeError("Could not retire the entire incomplete reply")


async def inspect_reply(db: AsyncChatConnection, *, turn_id: str) -> ExistingReply:
    """Read under the caller's write lock before the hide trigger can touch deliveries."""
    rows = await db.execute_fetchall(
        statement("""
            SELECT {columns}, EXISTS (
                SELECT 1 FROM chat_outbound_deliveries AS delivery
                WHERE delivery.message_id = chat_messages.message_id
            ) AS has_delivery
            FROM chat_messages
            WHERE turn_id = ? AND role = 'assistant' AND is_visible = 1
              AND message_kind IN ('assistant_final', 'assistant_rhythm_segment')
            ORDER BY created_at_ms ASC, sequence_no ASC, message_id ASC
            LIMIT ?
        """, columns=MESSAGE_SELECT_COLUMNS),
        (turn_id, MAX_RHYTHM_SEGMENT_COUNT + 1),
    )
    if len(rows) > MAX_RHYTHM_SEGMENT_COUNT:
        raise ValueError("Reply exceeds the maximum number of segments")
    messages = [row_to_message(row) for row in rows]
    return ExistingReply(
        turn_id=turn_id,
        count=len(messages),
        has_delivery=any(row["has_delivery"] for row in rows),
        final=next((m for m in reversed(messages) if m.is_final and m.message_kind == "assistant_final"), None),
        rhythm=complete_visible_rhythm_segments(messages, turn_id=turn_id),
    )
