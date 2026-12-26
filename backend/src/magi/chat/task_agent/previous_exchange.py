"""Validate historical speech against its durable conversation and original recipient."""

from __future__ import annotations

from typing import Any

from ...personality.feature_flags import get_personality_feature_flags
from ...memory.use_context import Participation
from ..contracts import ChatMessageRecord
from ..ports import ChatRepository


async def _transcript(
    store: ChatRepository, event: dict[str, Any],
) -> list[ChatMessageRecord]:
    owner, session, turn_id = event.get("user_id"), event.get("session_id"), event.get("turn_id")
    if not owner or not session or not turn_id:
        return []
    turn = await store.get_turn(turn_id)
    if (
        not turn or turn.turn_id != turn_id or turn.session_id != session or turn.user_id != owner
        or turn.status != "completed" or turn.superseded_by_turn_id
        or not await store.is_session_available(user_id=owner, session_id=session)
    ):
        return []
    return await store.list_messages_for_turn(turn_id=turn_id)


def _matches(
    messages: list[ChatMessageRecord], event: dict[str, Any], *, persona_id: str, role: str,
) -> bool:
    kinds = {"user_text"} if role == "user" else {"assistant_final", "assistant_rhythm_segment"}
    parts = [m for m in messages if m.role == role and m.message_kind in kinds]
    return bool(
        persona_id and parts and (role != "user" or len(parts) == 1)
        and parts[0].message_id == event.get("source_item_id")
        and all(
            m.is_final and m.is_visible and not m.replaced_by_message_id
            and m.persona_id == persona_id and m.turn_id == event.get("turn_id")
            and m.user_id == event.get("user_id") and m.session_id == event.get("session_id")
            for m in parts
        )
        and "\n".join((m.content_text or "").strip() for m in parts) == (event.get("content") or "").strip()
    )


async def original_participation(
    store: ChatRepository, event: dict[str, Any], persona_id: str | None,
) -> Participation | None:
    """Distinguish a readable record of another persona from a missing or revoked original."""
    role = event.get("author_type")
    if event.get("source") != "chat" or role not in {"user", "assistant"}:
        return None
    messages = await _transcript(store, event)
    source = next((m for m in messages if m.message_id == event.get("source_item_id")), None)
    if not source or not source.persona_id or not _matches(messages, event, persona_id=source.persona_id, role=role):
        return None
    return "current_persona" if source.persona_id == persona_id else "archive_only"


async def verified_original(
    store: ChatRepository, event: dict[str, Any], persona_id: str,
) -> bool:
    """Match a user statement or a complete reply to its original visible messages."""
    return bool(persona_id and await original_participation(store, event, persona_id) == "current_persona")


async def verified_transcript(
    store: ChatRepository, persona_id: str, user: dict[str, Any], reply: dict[str, Any],
) -> bool:
    """Verify authorship without granting access to any particular memory feature."""
    if not persona_id:
        return False
    messages = await _transcript(store, user)
    return (
        _matches(messages, user, persona_id=persona_id, role="user")
        and _matches(messages, reply, persona_id=persona_id, role="assistant")
    )


async def owns_exchange(
    store: ChatRepository, persona_id: str, user: dict[str, Any], reply: dict[str, Any],
) -> bool:
    """Accept only the complete visible reply of this persona, including all bubbles."""
    return get_personality_feature_flags().state_memory_enabled and await verified_transcript(
        store, persona_id, user, reply,
    )
