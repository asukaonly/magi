"""Optional cross-session reference to a closely matching personal conversation."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
import math
from typing import Any

from ..core.sqlite import sqlite_connection_async
from .chat_turn_links import governed_chat_ids, is_chat_original
from .clear_generation import memory_clear_generation_on_connection
from .evidence.recall import select_evidence
from .hybrid_retrieval.retained_scope import RetainedSourceScope, bind_retained_scope, current_retained_scope
from .model_egress import MemoryModelEgress
from .privacy_filter import resolve_privacy_filter_settings

_MIN_COSINE = 0.80
_MIN_LEAD = 0.05
_MAX_CHARS = 240
_Row = dict[str, Any]


@dataclass(frozen=True, slots=True)
class ChatAssociation:
    """Keep quoted text and its request-local dispatch check inseparable."""

    quotes: tuple[str, ...] = field(repr=False)
    before_dispatch: Callable[[], Awaitable[None]] = field(repr=False)


@dataclass(frozen=True, slots=True)
class _QuoteSource:
    event_id: str
    source_item_id: str
    session_id: str
    turn_id: str
    session_seq: int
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
            row["session_seq"], prepared["content"].strip(),
        ))
    return tuple(sources)


async def _authorization(memory: Any, rows: list[_Row]) -> tuple[set[str], int]:
    async with sqlite_connection_async(memory.memory_db_path, profile="readonly") as db:
        await db.execute("BEGIN")
        return await governed_chat_ids(db, rows), await memory_clear_generation_on_connection(db)


async def _still_authorized(
    memory: Any, user_id: str, expected: tuple[_QuoteSource, ...], generation: int,
) -> bool:
    """Re-read exact originals and the selected edge after the provider queue."""
    async with memory.memory_operation_guard():
        if memory.memory_clear_in_progress() or memory.l1 is None:
            return False
        anchor = expected[0]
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
                if await _still_authorized(memory, user_id, sources, generation):
                    return
        except Exception:
            # Storage exceptions can carry sensitive source details.
            raise RuntimeError("Chat reference authorization unavailable") from None
        raise RuntimeError("Chat reference authorization expired")

    ordered = sorted(sources, key=lambda item: item.session_seq)
    return ChatAssociation(tuple(dict.fromkeys(item.text for item in ordered)), before_dispatch)


async def related_user_quotes(
    memory: Any, *, user_id: str, excluded_turn_ids: frozenset[str], query: str,
) -> ChatAssociation | None:
    """Return at most two past user statements with an authorization check."""
    if (not user_id or not excluded_turn_ids or not query or len(query) > 512 or len(_identity(query)) < 5
            or getattr(memory, "l1", None) is None):
        return None
    async with memory.memory_operation_guard():
        candidates = await memory.l1.local_chat_candidates(query=query, user_id=user_id)
        if not candidates or memory.memory_clear_in_progress():
            return None
        # The receiving adapter is chosen after prompt assembly. Keep even
        # local chat references safe for a cloud recipient at this boundary.
        egress = MemoryModelEgress(is_local=False, settings=resolve_privacy_filter_settings())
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
        # The link store authorizes both complete turns. Only user statements can
        # reach an ordinary prompt, even when the paired assistant framed the topic.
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
