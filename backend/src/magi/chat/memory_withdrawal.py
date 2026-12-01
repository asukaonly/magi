"""Withdraw a user's original chat evidence for a named personal fact."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Any, Literal

from magi.events.events import EventTypes
from magi.events.explicit_memory import explicit_memory_request
from magi.memory.archives.models import ArchivedL1Evidence
from magi.memory.evidence import EvidenceClass, L1RetrievalScope
from magi.memory.unified_store import UnifiedMemoryStore


@dataclass(frozen=True, slots=True)
class WithdrawalResult:
    status: Literal["withdrawn", "not_found", "ambiguous"]
    event_ids: tuple[str, ...] = ()


def _personal_source(event: dict[str, Any], user_id: str) -> bool:
    return (
        event.get("source") == "chat"
        and event.get("event_type") == EventTypes.USER_MESSAGE
        and event.get("user_id") == user_id
        and bool(event.get("source_item_id"))
        and event.get("evidence_class") == EvidenceClass.USER_SELF_REPORT.label
        and event.get("l1_retrieval_scope") == L1RetrievalScope.FACT_AUTHORITATIVE.label
    )


def _source_match(content: str, topic: str) -> Literal["match", "ambiguous", "unrelated"]:
    """Authorize a whole source only for an unambiguous, single fact."""
    command = explicit_memory_request(content)
    text = (command.statement if command else content).strip().rstrip("。.!！").strip()
    name = re.escape(topic)
    subject = rf"(?:我的\s*{name}|my\s+{name}\b)"
    correction = r"(?:改为|改成|换为|换成|变为|变成|changed\s+to\b|is\s+now\b)"
    head = rf"(?:{subject}\s*(?:{correction}|是|为|在|is\b|was\b)|{name}\s*{correction})"
    match = re.match(head, text, re.I)
    if match:
        value = text[match.end() :].strip()
        # Restrict automatic deletion to one value. Extra details in the same
        # message need a narrower user decision before deleting the original.
        if re.search(r"[哪几誰谁啥吗么呢嘛]|是否|何处|多久|多少|如何", value) or re.fullmatch(
            r"(?:what|which|where|who|when|why|how)", value, re.I
        ):
            return "ambiguous"
        if re.fullmatch(r"[A-Za-z0-9]+(?:[-_][A-Za-z0-9]+)*(?:\s*了)?", value):
            return "match"
        if re.fullmatch(r"[\u4e00-\u9fff]{1,4}", value) and not re.search(
            r"[和或并且也还我他她是有想要能不没]|如果|然后", value
        ):
            return "match"
        return "ambiguous"
    if re.search(subject, text, re.I):
        return "ambiguous"
    # A modifier such as "我之前的" or "新的" can still describe the user's
    # own value. Only explicit possession by another person excludes a row.
    other_person = (
        r"(?:[他她](?:们)?|(?:我的?|我家)?(?:朋友|同事|邻居|爸爸|妈妈|哥哥|姐姐|弟弟|妹妹))"
    )
    other_subject = rf"(?:{other_person}的|(?:his|her|their)\s+){name}"
    if re.fullmatch(
        rf"{other_subject}\s*(?:{correction}|是|为|在|is\b|was\b)\s*[\w-]+", text, re.I
    ):
        return "unrelated"
    # An unrecognized description mentioning this subject might carry another
    # value. Refuse the whole selection instead of withdrawing only its easy rows.
    return "ambiguous" if topic.casefold() in text.casefold() else "unrelated"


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
        filters = dict(
            user_id=user_id,
            source_filters=["chat"],
            event_type=EventTypes.USER_MESSAGE,
            query=topic,
            end_time=before,
            l1_retrieval_scopes=[L1RetrievalScope.FACT_AUTHORITATIVE.label],
        )
        expected = await l1.count_events(**filters)
        events = await l1.query_events(
            **filters,
            limit=expected + 1,
            include_metadata_json=False,
            include_embedding_fields=False,
        )
        if len(events) != expected:
            raise RuntimeError("The chat evidence selection changed during withdrawal")

        events.extend(
            await _archived_chat_sources(memory, user_id=user_id, topic=topic, before=before)
        )

        selected: dict[str, tuple[str, str]] = {}
        for event in events:
            if not _personal_source(event, user_id):
                continue
            decision = _source_match(event["content"], topic)
            if decision == "ambiguous":
                return WithdrawalResult("ambiguous")
            if decision == "match":
                identity = (event["session_id"], event["source_item_id"])
                if selected.setdefault(event["event_id"], identity) != identity:
                    raise RuntimeError("Conflicting identities for a selected chat event")
        if not selected:
            return WithdrawalResult("not_found")

        event_ids = tuple(sorted(selected))
        identities = await l1.get_raw_event_source_identities(list(event_ids))
        for event_id, (session_id, source_item_id) in selected.items():
            identity = identities.get(event_id)
            if identity is None or (
                identity["user_id"],
                identity["session_id"],
                identity["source_item_id"],
                identity["source"],
                identity["event_type"],
            ) != (user_id, session_id, source_item_id, "chat", EventTypes.USER_MESSAGE):
                raise RuntimeError(
                    "Source identity could not be verified for a selected chat event"
                )
        # The durable runner returns after completing barriers and all cleanup.
        # Its numeric return counts hot rows only, so it cannot confirm cold IDs.
        await memory.forget_known_source_events(event_ids, reason="user_withdraw_chat_memory")
        return WithdrawalResult("withdrawn", event_ids)
