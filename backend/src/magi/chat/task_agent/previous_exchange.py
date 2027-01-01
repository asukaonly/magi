"""Validate historical speech against its durable conversation and original recipient."""

from __future__ import annotations

import json
from typing import Any

from ...events.reply_feedback import REPLY_FEEDBACK_FIELDS
from ...personality.feature_flags import get_personality_feature_flags
from ...memory.use_context import Participation
from ...memory.chat_turn_links import Pair
from ...memory.chat_learning import chat_learning_scope
from ..contracts import ChatMessageRecord
from ..ports import ChatRepository


async def _transcript(store: ChatRepository, event: dict[str, Any]) -> list[ChatMessageRecord]:
    owner, session, turn_id = event.get("user_id"), event.get("session_id"), event.get("turn_id")
    if not owner or not session or not turn_id:
        return []
    transcripts = await store.load_completed_transcripts(
        user_id=owner, session_id=session, turn_ids=(turn_id,),
    )
    return transcripts.get(turn_id, [])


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


def _journal_receipt(messages: list[ChatMessageRecord], event: dict[str, Any]) -> bool:
    """Check user choices and attach ephemeral bubble boundaries to verified assistant rows."""
    if event["author_type"] == "assistant":
        parts = [m for m in messages if m.role == "assistant"
                 and m.message_kind in {"assistant_final", "assistant_rhythm_segment"}]
        bubbles = {m.message_id: (m.content_text or "").strip() for m in parts}
        if len(bubbles) != len(parts):
            return False
        event["_journal_reply_parts"] = bubbles
        return True
    original = next(m for m in messages if m.message_id == event["source_item_id"])
    try:
        payload = json.loads(original.payload_json or "{}")
    except (TypeError, ValueError):
        return False
    metadata = event.get("metadata_json") or {}
    if not isinstance(payload, dict) or not isinstance(metadata, dict):
        return False
    scope = chat_learning_scope(metadata)
    if scope is None and chat_learning_scope(payload) is None:
        return True
    return (
        scope in ("relationship", "user")
        and original.reply_to_message_id == metadata.get("feedback_target_message_id")
        and all(payload.get(k) == metadata[k] for k in REPLY_FEEDBACK_FIELDS)
    )


async def verified_originals(
    store: ChatRepository, events: list[dict[str, Any]], persona_id: str,
) -> set[str]:
    """Read each session once for both speakers. Each authorization pass starts from fresh receipts."""
    if not persona_id:
        return set()
    grouped: dict[tuple[str, str], list[dict[str, Any]]] = {}
    seen: set[str] = set()
    ambiguous: set[str] = set()
    for event in events:
        event.pop("_journal_reply_parts", None)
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
            grouped.setdefault((owner, session), []).append(event)

    confirmed: set[str] = set()
    for (owner, session), batch in grouped.items():
        transcripts = await store.load_completed_transcripts(
            user_id=owner, session_id=session, turn_ids=tuple(dict.fromkeys(event["turn_id"] for event in batch)),
        )
        for event in batch:
            messages = transcripts.get(event["turn_id"], [])
            if (_matches(messages, event, persona_id=persona_id, role=event["author_type"])
                    and _journal_receipt(messages, event)):
                confirmed.add(event["event_id"])
    return confirmed - ambiguous


async def verified_original(
    store: ChatRepository, event: dict[str, Any], persona_id: str,
) -> bool:
    """Match a user statement or a complete reply to its original visible messages."""
    return bool(persona_id and await original_participation(store, event, persona_id) == "current_persona")


async def verified_transcript(
    store: ChatRepository, persona_id: str, turns: tuple[Pair, ...],
) -> bool:
    """Recheck an entire same-session incident from a fresh repository snapshot."""
    if not persona_id or not turns:
        return False
    first = turns[0][0]
    owner, session = first.get("user_id"), first.get("session_id")
    if not owner or not session:
        return False
    ids: list[str] = []
    for user, reply in turns:
        turn_id = user.get("turn_id")
        if not turn_id or turn_id in ids or any(
            event.get("user_id") != owner or event.get("session_id") != session or event.get("turn_id") != turn_id
            for event in (user, reply)
        ):
            return False
        ids.append(turn_id)
    transcripts = await store.load_completed_transcripts(user_id=owner, session_id=session, turn_ids=tuple(ids))
    return all(
        _matches(transcripts.get(turn_id, []), user, persona_id=persona_id, role="user")
        and _matches(transcripts.get(turn_id, []), reply, persona_id=persona_id, role="assistant")
        for turn_id, (user, reply) in zip(ids, turns, strict=True)
    )


async def owns_exchange(
    store: ChatRepository, persona_id: str, turns: tuple[Pair, ...],
) -> bool:
    """Accept only the complete visible reply of this persona, including all bubbles."""
    return get_personality_feature_flags().state_memory_enabled and await verified_transcript(
        store, persona_id, turns,
    )
