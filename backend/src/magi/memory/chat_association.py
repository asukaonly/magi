"""Optional cross-session reference to a closely matching personal conversation."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime
import math
from typing import Any

from ..core.sqlite import sqlite_connection_async
from .chat_turn_links import ExchangeVerifier, OriginalVerifier, is_chat_original, read_active_dialogue
from .clear_generation import memory_clear_generation_on_connection
from .evidence.recall import select_evidence
from .hybrid_retrieval.answerability import extract_query_tokens
from .hybrid_retrieval.retained_scope import RetainedSourceScope, bind_retained_scope, current_retained_scope
from .model_egress import MemoryModelEgress
from .privacy_filter import resolve_privacy_filter_settings
from .retained_governance import governed_original_ids
from .statements import private_statement
from .use_context import UseContext, current_use, native_chat, private_original

_MIN_COSINE = 0.80
_MIN_LEAD = 0.05
_MAX_CHARS = 240
_Row = dict[str, Any]
_MIN_CORROBORATED_COSINE = 0.65


@dataclass(frozen=True, slots=True, repr=False)
class ExchangeTurn:
    """One dated conversation turn with its original authors."""

    started_on: str
    user: str
    your_reply: str


@dataclass(frozen=True, slots=True, repr=False)
class PreviousExchange(ExchangeTurn):
    """Keep verified feedback in chronological order without inferring agreement."""

    following: tuple[ExchangeTurn, ...] = ()

    @property
    def user_statements(self) -> tuple[str, ...]:
        return (self.user, *(turn.user for turn in self.following))


@dataclass(frozen=True, slots=True, repr=False)
class OwnerRecord:
    """An authorized passage the owner wrote outside this conversation."""

    recorded_on: str
    source: str
    memory_ref: str
    passage: str


@dataclass(frozen=True, slots=True)
class ChatAssociation:
    """Keep quoted text and its request-local dispatch check inseparable."""

    quotes: tuple[str, ...] = field(repr=False)
    before_dispatch: Callable[[], Awaitable[None]] = field(repr=False)
    exchange: PreviousExchange | None = field(default=None, repr=False)
    record: OwnerRecord | None = field(default=None, repr=False)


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


def _visible_chat(row: _Row, user_id: str) -> bool:
    use = current_use()
    return bool(row.get("user_id") == user_id and native_chat(row)
                and private_original(row, user_id) and (not use or use.allows_event(row)))


def _eligible(row: _Row, user_id: str, egress: MemoryModelEgress) -> bool:
    scope = current_retained_scope()
    return bool(
        _visible_chat(row, user_id)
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
        return await governed_original_ids(db, rows), await memory_clear_generation_on_connection(db)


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
    ) -> tuple[tuple[_QuoteSource, ...], int, tuple[str, ...]] | None:
        """Match an entire verified incident. Never select it by assistant text."""
        dialogue = await read_active_dialogue(
            memory, user_id=user_id, session_id=anchor.session_id, turn_id=anchor.turn_id, event_id=anchor.event_id,
        )
        if dialogue is None:
            return None
        scope = current_retained_scope()
        egress = MemoryModelEgress(is_local=False, settings=resolve_privacy_filter_settings())
        rows = [row for pair in dialogue.turns for row in pair]
        if any(
            not _visible_chat(row, user_id) or len(row["content"]) > _MAX_CHARS
            or (scope and not scope.allows(row)) for row in rows
        ) or sum(len(row["content"]) for row in rows) > 2 * _MAX_CHARS:
            return None
        sources = _sources(rows, egress)
        if not sources or anchor not in sources[::2]:
            return None
        for user, reply in dialogue.turns:
            if (
                (user["event_id"] == anchor.event_id and user.get("embedding_status") != "ready")
                or user.get("cognition_eligible") is not True
                or user.get("evidence_class") not in {"user_self_report", "user_question", "user_request"}
                or reply.get("evidence_class") != "assistant_freeform"
                or reply.get("l1_retrieval_scope") != "conversation_only"
            ):
                return None
        if not await self.verify(self.persona_id, dialogue.turns) or memory.memory_clear_in_progress():
            return None
        return sources, dialogue.generation, dialogue.relations


@dataclass(frozen=True, slots=True)
class _ExchangeProof:
    reader: _Exchange
    anchor: _QuoteSource
    relations: tuple[str, ...]


async def _match_exchange(
    memory: Any, user_id: str, candidates: list[_Row], excluded: frozenset[str],
    query: str, egress: MemoryModelEgress, exchange: _Exchange,
) -> ChatAssociation | None:
    scope = current_retained_scope()
    ranked = sorted((
        r for r in candidates if _visible_chat(r, user_id)
        and r.get("turn_id") not in excluded and r.get("memory_domain") == "user_authored"
        and is_chat_original(r, role="user") and math.isfinite(r["cosine"])
        and (not scope or scope.allows(r)) and egress.allows(r)
    ), key=lambda r: r["cosine"], reverse=True)
    if not ranked or ranked[0]["cosine"] < _MIN_CORROBORATED_COSINE:
        return None
    best = ranked[0]
    if len(best["content"]) > _MAX_CHARS or _identity(best["content"]) == _identity(query):
        return None
    anchor = _sources([best], egress)
    if not anchor:
        return None
    result = await exchange.read(memory, user_id, anchor[0])
    if result is None:
        return None
    sources, generation, relations = result
    if any(source.turn_id in excluded for source in sources):
        return None
    # The user's own follow-up is part of this incident, not competing evidence.
    members = {(s.event_id, s.source_item_id, s.session_id, s.turn_id) for s in sources[::2]}
    rivals = [
        row for row in ranked[1:]
        if (row["event_id"], row["source_item_id"], row["session_id"], row["turn_id"]) not in members
    ]
    if rivals and best["cosine"] - rivals[0]["cosine"] < _MIN_LEAD:
        return None
    if best["cosine"] < _MIN_COSINE:
        other_texts = tuple(row["content"][:_MAX_CHARS] for row in rivals)
        user_text = "\n".join(source.text for source in sources[::2])
        if not await asyncio.to_thread(_corroborated, query, user_text, other_texts):
            return None
    return _association(
        memory, user_id, sources, scope, generation, _ExchangeProof(exchange, anchor[0], relations),
    )


@dataclass(frozen=True, slots=True)
class _QuoteProof:
    persona_id: str
    verify: OriginalVerifier
    linked_ids: tuple[str, ...]

    async def accepts(self, rows: list[_Row]) -> bool:
        for row in rows:
            if not await self.verify(row, self.persona_id):
                return False
        return True


async def _still_authorized(
    memory: Any, user_id: str, expected: tuple[_QuoteSource, ...], generation: int,
    exchange: _ExchangeProof | None, quotes: _QuoteProof | None,
) -> bool:
    """Re-read exact originals and the selected edge after the provider queue."""
    async with memory.memory_operation_guard():
        if memory.memory_clear_in_progress() or memory.l1 is None:
            return False
        if exchange is not None:
            return await exchange.reader.read(memory, user_id, exchange.anchor) == (
                expected, generation, exchange.relations,
            )
        anchor = expected[0]
        rows = await memory.l1.fetch_events(
            [anchor.event_id], user_id=user_id, session_id=anchor.session_id,
            source_filters=["chat"], l1_retrieval_scopes=["fact_authoritative"],
        )
        if len(rows) != 1 or rows[0].get("embedding_status") != "ready":
            return False
        if quotes or len(expected) == 2:
            # The linked user may be archived. Reuse the link owner's checks
            # for both complete turns, including the unquoted assistant rows.
            links = await memory.linked_chat_events(
                user_id=user_id, event_ids=[anchor.event_id], limit_per_event=1, is_local_llm=False,
            )
            linked = links.get(anchor.event_id, [])
            if quotes and tuple(row["event_id"] for row in linked) != quotes.linked_ids:
                return False
            if len(expected) == 2:
                rows.extend(row for row in linked if row.get("author_type") == "user")
        egress = MemoryModelEgress(is_local=False, settings=resolve_privacy_filter_settings())
        if len(rows) != len(expected) or not all(_eligible(row, user_id, egress) for row in rows):
            return False
        if quotes and not await quotes.accepts(rows):
            return False
        if _sources(select_evidence(rows, "", include_conversation=False), egress) != expected:
            return False
        allowed, current_generation = await _authorization(memory, rows)
        return (generation == current_generation and not memory.memory_clear_in_progress()
                and all(item.event_id in allowed for item in expected))


def _association(
    memory: Any, user_id: str, sources: tuple[_QuoteSource, ...], scope: RetainedSourceScope | None, generation: int,
    exchange: _ExchangeProof | None = None, quotes: _QuoteProof | None = None,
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
                if await _still_authorized(memory, user_id, sources, generation, exchange, quotes):
                    return
        except Exception:
            # Storage exceptions can carry sensitive source details.
            raise RuntimeError("Chat reference authorization unavailable") from None
        raise RuntimeError("Chat reference authorization expired")

    if exchange is not None:
        first, *following = (
            ExchangeTurn(datetime.fromtimestamp(user.timestamp).date().isoformat(), user.text, reply.text)
            for user, reply in zip(sources[::2], sources[1::2], strict=True)
        )
        previous = PreviousExchange(first.started_on, first.user, first.your_reply, tuple(following))
        return ChatAssociation((), before_dispatch, previous)
    ordered = sorted(sources, key=lambda item: item.session_seq)
    return ChatAssociation(tuple(dict.fromkeys(item.text for item in ordered)), before_dispatch)


async def related_user_quotes(
    memory: Any, *, user_id: str, excluded_turn_ids: frozenset[str], query: str,
    persona_id: str | None = None, verify_exchange: ExchangeVerifier | None = None,
    verify_original: OriginalVerifier | None = None,
) -> ChatAssociation | None:
    """Return one verified exchange or up to two governed user statements."""
    if (not user_id or not excluded_turn_ids or not query or len(query) > 512 or len(_identity(query)) < 5
            or getattr(memory, "l1", None) is None):
        return None
    use = current_use()
    if use and (use.purpose != "chat" or not use.permits_private(user_id, persona_id)):
        return None
    async with memory.memory_operation_guard():
        exchange = _Exchange(persona_id, verify_exchange) if persona_id and verify_exchange else None
        candidates = await memory.l1.local_chat_candidates(
            query=query, user_id=user_id, include_dialogue=exchange is not None,
            include_owner_records=bool(use and use.allows_external),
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
            if use and use.allows_external:
                return await _match_record(memory, use, query, candidates, egress)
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
        # A foreign conversation must not return via the user-only fallback.
        # Explicit owner search and independently authorized facts are separate surfaces.
        actor = persona_id or (use.persona_id if use else None)
        proof = (_QuoteProof(actor, verify_original, tuple(row["event_id"] for row in pair))
                 if actor and verify_original else None)
        if (use or actor) and (not proof or not await proof.accepts(group)):
            return None
        sources = _sources(group, egress)
        return _association(
            memory, user_id, sources, current_retained_scope(), generation, quotes=proof,
        ) if sources else None


def _owner_record(
    row: _Row, use: UseContext, egress: MemoryModelEgress, scope: RetainedSourceScope | None,
) -> OwnerRecord | None:
    metadata = row.get("metadata_json") or {}
    if (
        not use.allows_external or not use.allows_event(row) or not isinstance(metadata, dict)
        or row.get("memory_domain") != "user_authored" or row.get("author_type") != "user"
        or row.get("cognition_eligible") is not True or row.get("deleted_at") is not None
        or row.get("l1_retrieval_scope") != "fact_authoritative"
        or row.get("evidence_class") != "user_self_report"
        or row.get("embedding_status") != "ready" or row.get("embedding_chunk_count") != 1
        or not row.get("source_item_id") or metadata.get("source_connection_id")
        or (scope and not scope.allows(row))
    ):
        return None
    if row["source"] == "history_import":
        source = private_statement(row, owner_id=use.owner_id)
        if not source or source.author_role != "owner":
            return None
    elif row["source"] == "manual_entry" and row.get("event_type") == "manual_entry.note":
        note = metadata.get("manual_entry")
        if not isinstance(note, dict) or note.get("entry_id") != row["source_item_id"] or note.get("exclude_from_llm"):
            return None
    else:
        return None
    prepared = egress.prepare_record(row)
    text = str((prepared or {}).get("content") or "").strip()
    if not text or len(text) > _MAX_CHARS:
        return None
    return OwnerRecord(datetime.fromtimestamp(row["timestamp"]).date().isoformat(),
                       row["source"], row["event_id"], text)


def _record_cues(query: str, passage: str) -> bool:
    if _corroborated(query, passage):
        return True
    # Segmentation can attach a possessive pronoun to a short name. Only
    # accept this cue alongside a separate, longer lexical anchor.
    words = set(extract_query_tokens(query, stem_latin=False))
    prior = set(extract_query_tokens(passage, stem_latin=False))
    return any(
        len(word) == 2 and word.startswith("我") and word[1] in prior
        and any(not token.isascii() and len(token) >= 3 and word[1] not in token for token in words & prior)
        for word in words
    )


async def _match_record(
    memory: Any, use: UseContext, query: str, candidates: list[_Row], egress: MemoryModelEgress,
) -> ChatAssociation | None:
    """A single opt-in source passage can fill an otherwise unused association slot."""
    scope = current_retained_scope()
    matches = []
    for row in candidates:
        score = row["cosine"]
        if math.isfinite(score) and score >= _MIN_CORROBORATED_COSINE - _MIN_LEAD:
            record = _owner_record(row, use, egress, scope)
            if record and _identity(record.passage) != _identity(query):
                matches.append((score, record, row))
    if not matches:
        return None
    matches.sort(key=lambda item: item[0], reverse=True)
    score, best, original = matches[0]
    if score < _MIN_CORROBORATED_COSINE or (len(matches) > 1 and score - matches[1][0] < _MIN_LEAD):
        return None
    if score < _MIN_COSINE and not await asyncio.to_thread(_record_cues, query, best.passage):
        return None
    allowed, generation = await _authorization(memory, [original])
    if best.memory_ref not in allowed or memory.memory_clear_in_progress():
        return None
    source_item_id = original["source_item_id"]
    timestamp = original["timestamp"]

    async def before_dispatch() -> None:
        await use.recheck()
        active = current_use()
        if active and active.cache_partition != use.cache_partition:
            raise RuntimeError("Owner record audience changed")
        async with memory.memory_operation_guard():
            if memory.l1 is None or memory.memory_clear_in_progress():
                raise RuntimeError("Owner record unavailable")
            rows = await memory.l1.fetch_events([best.memory_ref], user_id=use.owner_id)
            guard = MemoryModelEgress(is_local=False, settings=resolve_privacy_filter_settings())
            current = current_retained_scope()
            if (len(rows) != 1 or rows[0].get("source_item_id") != source_item_id
                    or rows[0].get("timestamp") != timestamp or (current and not current.allows(rows[0]))
                    or _owner_record(rows[0], use, guard, scope) != best
                    or await _authorization(memory, rows) != (allowed, generation)):
                raise RuntimeError("Owner record authorization expired")
        await use.recheck()

    return ChatAssociation((), before_dispatch, record=best)
