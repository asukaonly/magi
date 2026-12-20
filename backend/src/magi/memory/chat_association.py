"""Optional cross-session reference to a closely matching personal conversation."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime
import math
from typing import Any

from ..core.sqlite import sqlite_connection_async
from .chat_turn_links import chat_turn_pairs, governed_chat_ids, is_chat_original
from .clear_generation import memory_clear_generation_on_connection
from .evidence.recall import select_evidence
from .hybrid_retrieval.answerability import extract_query_tokens
from .hybrid_retrieval.retained_scope import RetainedSourceScope, bind_retained_scope, current_retained_scope
from .model_egress import MemoryModelEgress
from .privacy_filter import resolve_privacy_filter_settings

_MIN_COSINE = 0.80
_MIN_LEAD = 0.05
_MAX_CHARS = 240
_Row = dict[str, Any]
ExchangeVerifier = Callable[[str, _Row, _Row], Awaitable[bool]]
_MIN_CORROBORATED_COSINE = 0.65


@dataclass(frozen=True, slots=True, repr=False)
class PreviousExchange:
    """One dated conversation, with the original authors kept separate."""

    started_on: str
    user: str
    your_reply: str


@dataclass(frozen=True, slots=True)
class ChatAssociation:
    """Keep quoted text and its request-local dispatch check inseparable."""

    quotes: tuple[str, ...] = field(repr=False)
    before_dispatch: Callable[[], Awaitable[None]] = field(repr=False)
    exchange: PreviousExchange | None = field(default=None, repr=False)


@dataclass(frozen=True, slots=True)
class _QuoteSource:
    event_id: str
    source_item_id: str
    session_id: str
    turn_id: str
    session_seq: int
    timestamp: float
    text: str = field(repr=False)


def _identity(text: str) -> str:
    return "".join(c for c in text.casefold() if c.isalnum())


def _eligible(row: _Row, user_id: str, egress: MemoryModelEgress) -> bool:
    scope = current_retained_scope()
    return bool(
        row.get("user_id") == user_id and row.get("source") == "chat"
        and row.get("turn_id") and row.get("session_id")
        and row.get("memory_domain") == "user_authored" and row.get("cognition_eligible") is True
        and row.get("l1_retrieval_scope") == "fact_authoritative"
        and row.get("evidence_class") == "user_self_report" and is_chat_original(row, role="user")
        and len(row["content"]) <= _MAX_CHARS and (scope is None or scope.allows(row)) and egress.allows(row)
    )


def _sources(rows: list[_Row], egress: MemoryModelEgress) -> tuple[_QuoteSource, ...]:
    sources = []
    for row in rows:
        prepared = egress.prepare_record(row)
        if not prepared or not prepared["content"].strip() or len(prepared["content"]) > _MAX_CHARS:
            return ()
        sources.append(_QuoteSource(
            row["event_id"], row["source_item_id"], row["session_id"], row["turn_id"],
            row["session_seq"], row["timestamp"], prepared["content"].strip(),
        ))
    return tuple(sources)


async def _authorization(memory: Any, rows: list[_Row]) -> tuple[set[str], int]:
    async with sqlite_connection_async(memory.memory_db_path, profile="readonly") as db:
        await db.execute("BEGIN")
        return await governed_chat_ids(db, rows), await memory_clear_generation_on_connection(db)


def _corroborated(query: str, original: str, rivals: tuple[str, ...] = ()) -> bool:
    """Require independent shared terms, ignoring nested tokens and common time cues."""
    def terms(text: str) -> set[str]:
        return {
            word for word in extract_query_tokens(text, stem_latin=False)
            if len(word) >= (4 if word.isascii() else 2) and not word.isdecimal()
            and word not in {"今天", "明天", "昨天", "最近", "上次", "一个", "这个", "那个", "还是", "已经",
                             "自己", "我们", "你们", "现在", "怎么", "什么", "时候", "感觉", "觉得",
                             "today", "yesterday", "again", "last", "this", "that", "have", "about"}
        }

    tokens = terms(query)
    distinct = {t for t in tokens if not any(t != other and t in other for other in tokens)}
    shared = distinct & terms(original)
    if len(shared) < 2 or 2 * len(shared) < len(distinct):
        return False
    # One repeated compound can split into two tokens in both messages.
    if len(shared) == 2:
        first, second = sorted(shared)
        current, prior = _identity(query), _identity(original)
        if any(phrase in current and phrase in prior for phrase in (first + second, second + first)):
            return False
    return all(len(shared & terms(rival)) < 2 for rival in rivals)


@dataclass(frozen=True, slots=True)
class _Exchange:
    persona_id: str
    verify: ExchangeVerifier

    async def read(
        self, memory: Any, user_id: str, anchor: _QuoteSource,
    ) -> tuple[tuple[_QuoteSource, ...], int] | None:
        """Reconstruct one original turn by ID. Never search by assistant text."""
        ids = await memory.l1.list_active_event_ids_by_chat_sources(
            user_id=user_id, turn_ids=[anchor.turn_id], limit=3,
        )
        if len(ids) != 2:
            return None
        rows = await memory.l1.fetch_events(
            ids, user_id=user_id, session_id=anchor.session_id, source_filters=["chat"],
        )
        pair = chat_turn_pairs(rows, user_id=user_id, session_id=anchor.session_id).get(anchor.turn_id)
        if pair is None:
            return None
        user, reply = pair
        scope = current_retained_scope()
        if (
            user["event_id"] != anchor.event_id or user.get("embedding_status") != "ready"
            or user.get("cognition_eligible") is not True
            or user.get("evidence_class") not in {"user_self_report", "user_question", "user_request"}
            or reply.get("evidence_class") != "assistant_freeform"
            or reply.get("l1_retrieval_scope") != "conversation_only"
            or any(len(r["content"]) > _MAX_CHARS or (scope and not scope.allows(r)) for r in pair)
        ):
            return None
        egress = MemoryModelEgress(is_local=False, settings=resolve_privacy_filter_settings())
        sources = _sources([user, reply], egress)
        if not sources or sources[0] != anchor:
            return None
        allowed, generation = await _authorization(memory, rows)
        if not all(item.event_id in allowed for item in sources):
            return None
        if not await self.verify(self.persona_id, user, reply) or memory.memory_clear_in_progress():
            return None
        return sources, generation


async def _match_exchange(
    memory: Any, user_id: str, candidates: list[_Row], excluded: frozenset[str],
    query: str, egress: MemoryModelEgress, exchange: _Exchange,
) -> ChatAssociation | None:
    scope = current_retained_scope()
    ranked = sorted((
        r for r in candidates if r.get("user_id") == user_id and r.get("source") == "chat"
        and r.get("turn_id") not in excluded and r.get("memory_domain") == "user_authored"
        and is_chat_original(r, role="user") and math.isfinite(r["cosine"])
        and (not scope or scope.allows(r)) and egress.allows(r)
    ), key=lambda r: r["cosine"], reverse=True)
    if not ranked or ranked[0]["cosine"] < _MIN_CORROBORATED_COSINE:
        return None
    best = ranked[0]
    if len(best["content"]) > _MAX_CHARS or _identity(best["content"]) == _identity(query):
        return None
    strong = best["cosine"] >= _MIN_COSINE
    if len(ranked) > 1 and best["cosine"] - ranked[1]["cosine"] < _MIN_LEAD:
        return None
    anchor = _sources([best], egress)
    if not anchor:
        return None
    if not strong:
        rivals = tuple(row["content"][:_MAX_CHARS] for row in ranked[1:])
        if not await asyncio.to_thread(_corroborated, query, anchor[0].text, rivals):
            return None
    # A linked correction or continuation takes priority over the isolated earlier answer.
    links = await memory.linked_chat_events(
        user_id=user_id, event_ids=[best["event_id"]], limit_per_event=1, is_local_llm=egress.is_local,
    )
    if links.get(best["event_id"]):
        return None
    result = await exchange.read(memory, user_id, anchor[0])
    if result is None:
        return None
    sources, generation = result
    return _association(memory, user_id, sources, scope, generation, exchange)


async def _still_authorized(
    memory: Any, user_id: str, expected: tuple[_QuoteSource, ...], generation: int,
    exchange: _Exchange | None,
) -> bool:
    """Re-read exact originals and the selected edge after the provider queue."""
    async with memory.memory_operation_guard():
        if memory.memory_clear_in_progress() or memory.l1 is None:
            return False
        anchor = expected[0]
        if exchange is not None:
            links = await memory.linked_chat_events(
                user_id=user_id, event_ids=[anchor.event_id], limit_per_event=1, is_local_llm=False,
            )
            return not links.get(anchor.event_id) and await exchange.read(memory, user_id, anchor) == (expected, generation)
        rows = await memory.l1.fetch_events(
            [anchor.event_id], user_id=user_id, session_id=anchor.session_id,
            source_filters=["chat"], l1_retrieval_scopes=["fact_authoritative"],
        )
        if len(rows) != 1 or rows[0].get("embedding_status") != "ready":
            return False
        if len(expected) == 2:
            # The linked user may be archived. Reuse the link owner's checks
            # for both complete turns, including the unquoted assistant rows.
            links = await memory.linked_chat_events(
                user_id=user_id, event_ids=[anchor.event_id], limit_per_event=1, is_local_llm=False,
            )
            rows.extend(row for row in links.get(anchor.event_id, []) if row.get("author_type") == "user")
        egress = MemoryModelEgress(is_local=False, settings=resolve_privacy_filter_settings())
        if len(rows) != len(expected) or not all(_eligible(row, user_id, egress) for row in rows):
            return False
        if _sources(select_evidence(rows, "", include_conversation=False), egress) != expected:
            return False
        allowed, current_generation = await _authorization(memory, rows)
        return (generation == current_generation and not memory.memory_clear_in_progress()
                and all(item.event_id in allowed for item in expected))


def _association(
    memory: Any, user_id: str, sources: tuple[_QuoteSource, ...], scope: RetainedSourceScope | None, generation: int,
    exchange: _Exchange | None = None,
) -> ChatAssociation:
    # The callback retains only the selected source identities and the same
    # cloud-safe text that is already in the prompt. It never re-encodes a query.
    async def before_dispatch() -> None:
        current = current_retained_scope()
        effective = current or scope
        if scope and current and current is not scope:
            effective = RetainedSourceScope(
                scope.key + current.key, lambda row: scope.allows(row) and current.allows(row),
            )
        try:
            with bind_retained_scope(effective):
                if await _still_authorized(memory, user_id, sources, generation, exchange):
                    return
        except Exception:
            # Storage exceptions can carry sensitive source details.
            raise RuntimeError("Chat reference authorization unavailable") from None
        raise RuntimeError("Chat reference authorization expired")

    if exchange is not None:
        user, reply = sources
        date = datetime.fromtimestamp(user.timestamp).date().isoformat()
        return ChatAssociation((), before_dispatch, PreviousExchange(date, user.text, reply.text))
    ordered = sorted(sources, key=lambda item: item.session_seq)
    return ChatAssociation(tuple(dict.fromkeys(item.text for item in ordered)), before_dispatch)


async def related_user_quotes(
    memory: Any, *, user_id: str, excluded_turn_ids: frozenset[str], query: str,
    persona_id: str | None = None, verify_exchange: ExchangeVerifier | None = None,
) -> ChatAssociation | None:
    """Return one verified exchange or up to two governed user statements."""
    if (not user_id or not excluded_turn_ids or not query or len(query) > 512 or len(_identity(query)) < 5
            or getattr(memory, "l1", None) is None):
        return None
    async with memory.memory_operation_guard():
        exchange = _Exchange(persona_id, verify_exchange) if persona_id and verify_exchange else None
        candidates = await memory.l1.local_chat_candidates(
            query=query, user_id=user_id, include_dialogue=exchange is not None,
        )
        if not candidates or memory.memory_clear_in_progress():
            return None
        # The receiving adapter is chosen after prompt assembly. Keep even
        # local chat references safe for a cloud recipient at this boundary.
        egress = MemoryModelEgress(is_local=False, settings=resolve_privacy_filter_settings())
        if exchange is not None:
            match = await _match_exchange(memory, user_id, candidates, excluded_turn_ids, query, egress, exchange)
            if match is not None:
                return match
        query_key = _identity(query)

        def eligible(row: _Row) -> bool:
            return (_eligible(row, user_id, egress) and row["turn_id"] not in excluded_turn_ids
                    and _identity(row["content"]) != query_key)

        ranked = sorted(
            (row for row in candidates if math.isfinite(row["cosine"]) and eligible(row)),
            key=lambda row: row["cosine"], reverse=True,
        )
        ranked = select_evidence(ranked, "", include_conversation=False)
        if not ranked or ranked[0]["cosine"] < _MIN_COSINE:
            return None
        allowed, generation = await _authorization(memory, ranked)
        ranked = [row for row in ranked if row["event_id"] in allowed]
        if not ranked or ranked[0]["cosine"] < _MIN_COSINE:
            return None
        anchor = ranked[0]
        links = await memory.linked_chat_events(
            user_id=user_id, event_ids=[anchor["event_id"]], limit_per_event=1, is_local_llm=egress.is_local,
        )
        # The factual path keeps only user statements even when a linked reply framed the topic.
        pair = links.get(anchor["event_id"], [])
        if memory.memory_clear_in_progress() or any(row.get("turn_id") in excluded_turn_ids for row in pair):
            return None
        related = [row for row in pair
                   if row.get("session_id") == anchor["session_id"] and eligible(row)]
        group = [anchor, *select_evidence(related, "", include_conversation=False)[:1]]
        identities = {_identity(row["content"]) for row in group}
        if any(anchor["cosine"] - row["cosine"] < _MIN_LEAD
               and _identity(row["content"]) not in identities for row in ranked[1:]):
            return None
        sources = _sources(group, egress)
        return _association(memory, user_id, sources, current_retained_scope(), generation) if sources else None
