"""Validate historical speech against its durable conversation and original recipient."""

from __future__ import annotations

from typing import Any

from ...personality.feature_flags import get_personality_feature_flags
from ...memory.use_context import Participation
from ..contracts import ChatMessageRecord
from ..ports import ChatRepository


async def _transcript(
    store: ChatRepository, event: dict[str, Any],
    *, sessions: dict[tuple[str, str], bool] | None = None,
) -> list[ChatMessageRecord]:
    owner, session, turn_id = event.get("user_id"), event.get("session_id"), event.get("turn_id")
    if not owner or not session or not turn_id:
        return []
    turn = await store.get_turn(turn_id)
    if (
        not turn or turn.turn_id != turn_id or turn.session_id != session or turn.user_id != owner
        or turn.status != "completed" or turn.superseded_by_turn_id
    ):
        return []
    visibility = sessions if sessions is not None else {}
    if (owner, session) not in visibility:
        visibility[owner, session] = await store.is_session_available(user_id=owner, session_id=session)
    if not visibility[owner, session]:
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


async def verified_originals(
    store: ChatRepository, events: list[dict[str, Any]], persona_id: str,
) -> set[str]:
    """Read a turn once for both speakers. Each authorization pass starts from fresh receipts."""
    if not persona_id:
        return set()
    grouped: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
    seen: set[str] = set()
    ambiguous: set[str] = set()
    for event in events:
        ref = event.get("event_id")
        if not ref:
            continue
        if ref in seen:
            ambiguous.add(ref)
            continue
        seen.add(ref)
        if event.get("source") != "chat" or event.get("author_type") not in {"user", "assistant"}:
            continue
        owner, session, turn = event.get("user_id"), event.get("session_id"), event.get("turn_id")
        if owner and session and turn:
            grouped.setdefault((owner, session, turn), []).append(event)

    sessions: dict[tuple[str, str], bool] = {}
    confirmed: set[str] = set()
    for batch in grouped.values():
        messages = await _transcript(store, batch[0], sessions=sessions)
        for event in batch:
            if _matches(messages, event, persona_id=persona_id, role=event["author_type"]):
                confirmed.add(event["event_id"])
    return confirmed - ambiguous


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
