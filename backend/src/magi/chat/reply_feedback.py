"""Validate a private feedback anchor against the live transcript."""

from __future__ import annotations

from .contracts import ChatMessageRecord
from .ports import ChatRepository


async def resolve_feedback_target(
    store: ChatRepository,
    *,
    user_id: str,
    session_id: str,
    persona_id: str | None,
    message_id: str | None,
) -> ChatMessageRecord | None:
    """Bind only a visible, final, same-persona bubble in a completed native exchange."""
    if not persona_id or not message_id:
        return None
    target = await store.get_message(message_id)
    if not target or not target.turn_id or target.session_id != session_id or target.user_id != user_id:
        return None
    transcripts = await store.load_completed_transcripts(
        user_id=user_id, session_id=session_id, turn_ids=(target.turn_id,),
    )
    messages = transcripts.get(target.turn_id, [])
    selected = None
    original = False
    for row in messages:
        if row.message_kind not in {"user_text", "assistant_final", "assistant_rhythm_segment"}:
            continue
        if (
            row.persona_id != persona_id or row.session_id != session_id or row.user_id != user_id
            or row.turn_id != target.turn_id or not row.is_visible or not row.is_final or row.replaced_by_message_id
        ):
            return None
        if row.message_kind == "user_text":
            if original or row.role != "user":
                return None
            original = True
        elif row.message_id == message_id:
            if selected or row.role != "assistant" or not (row.content_text or "").strip():
                return None
            selected = row
    return selected if original else None
