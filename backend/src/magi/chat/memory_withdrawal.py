"""Withdraw a user's original chat evidence for a named personal fact."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Any, Literal, TypedDict

from magi.events.events import EventTypes
from magi.events.explicit_memory import remember_input
from magi.memory.archives.models import ArchivedL1Evidence
from magi.memory.chat_turn_links import is_chat_original
from magi.memory.use_context import current_use, native_chat, private_original
from magi.memory.evidence.policy import FACT_CANDIDATE_SCOPES, is_user_fact_candidate
from magi.memory.unified_store import UnifiedMemoryStore


class _OriginalSelection(TypedDict):
    """Identical filters for counting and reading the complete set of originals."""

    user_id: str
    source_filters: list[str]
    event_type: str
    query: str
    end_time: float
    l1_retrieval_scopes: list[str]


@dataclass(frozen=True, slots=True)
class WithdrawalResult:
    status: Literal["withdrawn", "not_found", "ambiguous"]
    event_ids: tuple[str, ...] = ()
    review_sources: tuple[tuple[str, float], ...] = ()


def _personal_source(event: dict[str, Any], user_id: str) -> bool:
    return (
        event.get("source") == "chat"
        and event.get("event_type") == EventTypes.USER_MESSAGE
        and event.get("user_id") == user_id
        and bool(event.get("source_item_id"))
        and is_user_fact_candidate(event)
    )


def _source_match(content: str, topic: str) -> Literal["owned", "update", "ambiguous", "unrelated"]:
    """Require a literal field assignment to a single identifier containing a digit."""
    if topic.casefold() not in content.casefold():
        return "unrelated"
    command = remember_input(content)
    statement = command.statement if command else content.strip()
    # The owner supplies the field, not an expression or a synonym. A bare
    # update still needs an earlier, explicitly owned assignment.
    match = re.fullmatch(
        rf"(?P<owner>我的[ \t]*|my[ \t]+)?{re.escape(topic)}"
        r"(?:(?P<change>[ \t]*(?:改为|改成|换为|换成|变为|变成)|[ \t]+changed[ \t]+to\b)"
        r"|[ \t]*(?:是|为|在)|[ \t]+(?:is(?:[ \t]+now)?|was)\b)"
        r"[ \t]*(?P<code>[A-Z0-9]+(?:[-_][A-Z0-9]+)*)(?:[ \t]*了)?[。.!！]?",
        statement, re.IGNORECASE | re.ASCII,
    )
    if not match or not any(char.isdecimal() for char in match["code"]):
        return "ambiguous"
    if match["owner"]:
        return "owned"
    return "update" if match["change"] else "ambiguous"


async def _archived_chat_sources(
    memory: UnifiedMemoryStore,
    *,
    user_id: str,
    topic: str,
    before: float,
) -> list[dict[str, Any]]:
    def accept(event: dict[str, Any]) -> bool:
        return _personal_source(event, user_id) and topic.casefold() in event["content"].casefold()

    sources: dict[str, dict[str, Any]] = {}
    offset = 0
    expected_total: int | None = None
    while True:
        page = await memory.archives.search(
            query=topic,
            layer="l1",
            source_filters=("chat",),
            end_time=before,
            accept_l1=accept,
            limit=100,
            offset=offset,
        )
        if page.partial or page.total > 10100:
            raise RuntimeError("Archived chat evidence could not be checked completely")
        if expected_total is None:
            expected_total = page.total
        if page.total != expected_total or len(page.items) != min(100, expected_total - offset):
            raise RuntimeError("The archived chat evidence selection changed during withdrawal")
        for item in page.items:
            if not isinstance(item, ArchivedL1Evidence) or item.record_id in sources:
                raise RuntimeError("Archived chat evidence has an inconsistent identity")
            sources[item.record_id] = item.event
        offset += len(page.items)
        if offset == expected_total:
            return list(sources.values())


async def withdraw_chat_memory(
    memory: UnifiedMemoryStore, *, user_id: str, topic: str, before: float
) -> WithdrawalResult:
    """Resolve active and archived originals and await their durable ID-based forget."""
    topic = topic.strip()
    if not user_id.strip() or not topic or not math.isfinite(before) or before <= 0:
        return WithdrawalResult("ambiguous")
    l1 = memory.l1
    if l1 is None:
        raise RuntimeError("The chat evidence store is unavailable")
    async with memory.chat_forget_operation_guard():
        # Read the complete matching set in one provider query, including ties and
        # old values, without treating a ranked or truncated page as authorization.
        filters = _OriginalSelection(
            user_id=user_id,
            source_filters=["chat"],
            event_type=EventTypes.USER_MESSAGE,
            query=topic,
            end_time=before,
            l1_retrieval_scopes=list(FACT_CANDIDATE_SCOPES),
        )
        expected = await l1.count_events(**filters)
        events = await l1.query_events(
            **filters,
            limit=expected + 1,
            include_embedding_fields=False,
        )
        if len(events) != expected:
            raise RuntimeError("The chat evidence selection changed during withdrawal")

        active = {row["event_id"]: row["timestamp"] for row in events}
        events.extend(
            await _archived_chat_sources(memory, user_id=user_id, topic=topic, before=before)
        )

        selected: dict[str, tuple[str, str, str]] = {}
        review = False
        first_owner = math.inf
        first_update = math.inf
        for event in events:
            if not _personal_source(event, user_id):
                continue
            decision = _source_match(event["content"], topic)
            if decision == "unrelated":
                continue
            if (
                not native_chat(event) or not private_original(event, user_id)
                or not is_chat_original(event, role="user") or not event.get("turn_id") or not event.get("session_id")
                or not math.isfinite(event["timestamp"]) or event["timestamp"] >= before
            ):
                return WithdrawalResult("ambiguous")
            if decision == "ambiguous" or (event.get("metadata_json") or {}).get("standalone_owner_turn") is not True:
                review = True
            elif decision == "owned":
                first_owner = min(first_owner, event["timestamp"])
            else:
                first_update = min(first_update, event["timestamp"])
            origin = (event["session_id"], event["turn_id"], event["source_item_id"])
            if selected.setdefault(event["event_id"], origin) != origin:
                raise RuntimeError("Conflicting identities for a selected chat event")
        if not selected:
            return WithdrawalResult("not_found")

        event_ids = tuple(sorted(selected))
        identities = await l1.get_raw_event_source_identities(list(event_ids))
        for event_id, (session_id, turn_id, source_item_id) in selected.items():
            identity = identities.get(event_id)
            if identity is None or (
                identity["user_id"],
                identity["session_id"],
                identity["turn_id"],
                identity["source_item_id"],
                identity["idempotency_key"],
                identity["source"],
                identity["event_type"],
            ) != (user_id, session_id, turn_id, source_item_id, source_item_id, "chat", EventTypes.USER_MESSAGE):
                raise RuntimeError(
                    "Source identity could not be verified for a selected chat event"
                )
        use = current_use()
        if use is not None:
            await use.recheck()
        if review or first_update <= first_owner:
            # Individual record actions are available only for active originals.
            refs = [(key, active[key]) for key in event_ids if key in active]
            refs.sort(key=lambda ref: ref[1], reverse=True)
            return WithdrawalResult("ambiguous", review_sources=tuple(refs))
        # The durable runner returns after completing barriers and all cleanup.
        # Its numeric return counts hot rows only, so it cannot confirm cold IDs.
        await memory.forget_known_source_events(event_ids, reason="user_withdraw_chat_memory")
        return WithdrawalResult("withdrawn", event_ids)
