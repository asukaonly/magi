"""Validate a recalled exchange against the durable chat transcript."""

from __future__ import annotations

from typing import Any

from ...personality.feature_flags import get_personality_feature_flags
from ..ports import ChatRepository


async def owns_exchange(
    store: ChatRepository, persona_id: str, user: dict[str, Any], reply: dict[str, Any],
) -> bool:
    """Accept only the complete visible reply of this persona, including all bubbles."""
    return get_personality_feature_flags().state_memory_enabled and await verified_transcript(
        store, persona_id, user, reply,
    )


async def verified_transcript(
    store: ChatRepository, persona_id: str, user: dict[str, Any], reply: dict[str, Any],
) -> bool:
    """Verify authorship without granting access to any particular memory feature."""
    if not persona_id:
        return False
    owner, session, turn_id = user["user_id"], user["session_id"], user["turn_id"]
    turn = await store.get_turn(turn_id)
    if (
        not turn or turn.turn_id != turn_id or turn.session_id != session or turn.user_id != owner
        or turn.status != "completed" or turn.superseded_by_turn_id
        or not await store.is_session_available(user_id=owner, session_id=session)
    ):
        return False
    messages = await store.list_messages_for_turn(turn_id=turn_id)
    originals = [m for m in messages if m.role == "user" and m.message_kind == "user_text"]
    answers = [
        m for m in messages if m.role == "assistant"
        and m.message_kind in {"assistant_final", "assistant_rhythm_segment"}
    ]
    return bool(
        len(originals) == 1 and answers
        and originals[0].message_id == user["source_item_id"]
        and answers[0].message_id == reply["source_item_id"]
        and all(
            m.is_final and m.is_visible and not m.replaced_by_message_id
            and m.persona_id == persona_id and m.turn_id == turn_id
            and m.user_id == owner and m.session_id == session
            for m in (*originals, *answers)
        )
        and (originals[0].content_text or "").strip() == user["content"].strip()
        and "\n".join((m.content_text or "").strip() for m in answers) == reply["content"].strip()
    )
