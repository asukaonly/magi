"""Bounded historical references for a single accepted conversation batch."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from ..events.events import EventTypes
from .chat_turn_links import ExchangeVerifier, Pair, chat_turn_pairs
from .chat_learning import chat_learning_scope
from .use_context import native_chat, private_original
from .history_governance import governed_history
from .privacy_filter import should_exclude_event_from_llm

_MAX_PAIRS = 5
_WINDOW_RADIUS = 15


@dataclass(frozen=True, slots=True)
class PostTurnHistory:
    """Keep chat identities out of the model's reference namespace."""

    current: tuple[str, ...]
    earlier: tuple[Pair, ...]
    recheck: Callable[[bool, frozenset[str]], Awaitable[None]] | None = None

    def permitted(self, *, local: bool) -> tuple[Pair, ...]:
        return tuple(
            pair for pair in self.earlier
            if not any(should_exclude_event_from_llm(row, is_local_provider=local) for row in pair)
        )


async def load_post_turn_history(
    memory: Any, *, user_id: str, session_id: str, current: tuple[str, ...], cutoff: float | None,
    persona_id: str | None, verify: ExchangeVerifier | None,
) -> PostTurnHistory | None:
    """Anchor the window to the batch start, even during delayed outbox recovery."""
    l1 = getattr(memory, "l1", None)
    if (
        l1 is None or not user_id or not session_id or not current
        or not all(current) or len(set(current)) != len(current)
    ):
        return None
    if not persona_id or not verify:
        return PostTurnHistory(current, ())
    ids = await l1.list_active_event_ids_by_chat_sources(
        user_id=user_id, turn_ids=[current[0]], limit=9,
    )
    if not ids or len(ids) >= 9:
        return None
    anchors = await l1.fetch_events(
        ids, user_id=user_id, session_id=session_id, event_types=[EventTypes.USER_MESSAGE],
    )
    anchors = [
        row for row in anchors if row.get("source") == "chat" and row.get("turn_id") == current[0]
        and row.get("user_id") == user_id and row.get("session_id") == session_id
    ]
    if len(anchors) != 1 or not isinstance(anchors[0].get("session_seq"), int):
        return None
    first = anchors[0]
    seq = first["session_seq"]
    if seq <= 1:
        return PostTurnHistory(current, ())
    # Exact upper bound seq - 1. Do not use the most recent turns in the database.
    radius = min(_WINDOW_RADIUS, seq // 2)
    rows = await l1.query_session_event_window(
        user_id=user_id, session_id=session_id, center_session_seq=seq - 1 - radius,
        window=radius, include_metadata_json=True, include_embedding_fields=False,
    )
    pairs = chat_turn_pairs(rows, user_id=user_id, session_id=session_id)
    prior = sorted(
        (pair for key, pair in pairs.items() if key not in current
         and chat_learning_scope(pair[0].get("metadata_json")) is None
         and pair[1]["session_seq"] < seq and pair[1]["timestamp"] <= first["timestamp"]
         and (cutoff is None or pair[0]["timestamp"] > cutoff)),
        key=lambda pair: pair[0]["session_seq"],
    )[-_MAX_PAIRS:]
    visible = {
        row["event_id"] for row in await governed_history(memory, [r for pair in prior for r in pair])
        if row["correction_status"] == "uncorrected"
    }
    selected = []
    for pair in prior:
        if (all(row["event_id"] in visible and native_chat(row) and private_original(row, user_id)
                for row in pair) and await verify(persona_id, (pair,))):
            selected.append(pair)
    eligible = tuple(selected)
    epoch = memory.memory_operation_epoch()

    async def recheck(local: bool, targets: frozenset[str]) -> None:
        # Waits for a model slot or its response must not pin the memory clear barrier.
        async with memory.memory_operation_guard():
            if memory.memory_operation_epoch() != epoch:
                raise RuntimeError("Post-turn history epoch changed")
            originals = {
                row["event_id"]: row for pair in eligible for row in pair if row["turn_id"] in targets
            }
            fresh = await l1.fetch_events(list(originals), user_id=user_id, session_id=session_id)
            valid = {
                row["event_id"] for row in await governed_history(memory, fresh)
                if row["correction_status"] == "uncorrected"
                and row["event_id"] in originals
                and not should_exclude_event_from_llm(row, is_local_provider=local)
                and all(row.get(key) == originals[row["event_id"]].get(key) for key in (
                    "content", "turn_id", "source_item_id", "author_type", "metadata_json",
                ))
            }
            if valid != originals.keys():
                raise RuntimeError("Post-turn history is no longer available")
            selected = tuple(pair for pair in eligible if pair[0]["turn_id"] in targets)
            if selected and not await verify(persona_id, selected):
                raise RuntimeError("Post-turn transcript authorization expired")

    return PostTurnHistory(current, eligible, recheck)
