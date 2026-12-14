"""Bounded owner-only retrieval over the configured history and local embeddings."""
from __future__ import annotations

import asyncio
from collections import Counter
from dataclasses import replace
from itertools import pairwise
from math import log
import re
import sqlite3
from typing import Any

from ..core.persistence_errors import PersistenceUnavailableError
from .evidence import USER_VISIBLE_L1_RETRIEVAL_SCOPES
from .evidence.recall import CONVERSATION_SOURCES
from .history_governance import governance_revision, governed_history
from .history_signals import ESTABLISHED, Similarities, linked_pairs, memberships, read_vectors
from .hybrid_retrieval.answerability import extract_query_tokens
from .hybrid_retrieval.handler_base import rrf_fuse
from .l1.ports import EventHistoryQuery
from .l2.experiences.organization import OrganizationStore
from .personal_history import Event, HistoryChanged, PersonalHistory, _key, _matches, _title, history_event

# Bound interactive reads independently of result count. Indexed lexical anchors
# and explicit time filters still reach older originals outside the recent sample.
_SCAN_LIMIT = 4000
_MAX_SEEDS = 8
Ranked = list[tuple[str, tuple[str, ...]]]


class AnchorUnavailable(ValueError):
    """The requested event is not an active, readable and uncorrected anchor."""


async def lexical_ids(l1: Any, query: str, scope: EventHistoryQuery) -> list[str]:
    hits = await l1.bm25_search(
        query, limit=500, user_id=scope.user_id, start_time=scope.start, end_time=scope.end,
        l1_retrieval_scopes=list(USER_VISIBLE_L1_RETRIEVAL_SCOPES),
    )
    return [key for key, _ in hits]


async def _sample(
    history: PersonalHistory, scope: EventHistoryQuery, archived: bool,
) -> tuple[list[Event], bool]:
    if archived:
        # Let the archive owner mask shadow copies and fence its own revision.
        rows: list[Event] = []
        token = None
        partial = False
        while len(rows) < _SCAN_LIMIT:
            page, token, missing = await history.page(
                start=scope.start, end=scope.end, source_type=scope.source_type,
                source_connection_id=scope.source_connection_id, limit=100, cursor=token, include_archived=True,
            )
            rows.extend(page)
            partial |= missing
            if not token:
                break
        return rows, partial or bool(token)

    # Keep the provider's keyset contract but batch correction/withdrawal checks
    # across pages. Do not populate or consume the reader's continuation tokens.
    l1 = history.memory.l1
    generation, watermark = await l1.history_watermark()
    page_query = replace(scope, watermark=watermark, limit=100)
    accepted: list[Event] = []
    for _ in range(0, _SCAN_LIMIT, 100):
        batch = await l1.query_event_history(page_query)
        accepted.extend(row for row in batch if history.allowed(row) and _matches(row, page_query))
        if len(batch) < page_query.limit:
            break
        key = _key(batch[-1])
        if page_query.seek and key >= page_query.seek:
            raise HistoryChanged
        page_query = replace(page_query, seek=key)
    if generation != (await l1.history_watermark())[0]:
        raise HistoryChanged
    return await governed_history(history.memory, accepted), len(batch) == page_query.limit


def _rank(
    rows: list[Event], query: str, indexed: list[str], semantic: dict[str, float],
) -> Ranked:
    """Fuse the in-scope lexical, literal and chunk rankings, keeping exact names."""
    text = query.casefold()
    ordered = [word for word in extract_query_tokens(text, stem_latin=False) if len(word) > 1 and not word.isdecimal()]
    tokens = set(ordered)
    documents = {row["event_id"]: (_title(row) + "\n" + row["content"]).casefold() for row in rows}
    latin = [re.compile(r"(?<![a-z0-9])" + re.escape(word) + r"(?![a-z0-9])")
             for word in sorted(tokens) if word.isascii()]
    other = [word for word in tokens if not word.isascii()]
    hits = {key: ({word for word in other if word in value}
                  | {match.group() for expression in latin if (match := expression.search(value))})
            for key, value in documents.items()}
    frequency = Counter(token for words in hits.values() for token in words)
    weight = {word: log((len(rows) + 1) / count) for word, count in frequency.items()}
    literal = [key for key, value in documents.items() if text in value]
    # An isolated token from a long description needs independent support.
    distribution = sorted(semantic.values(), reverse=True)
    background = distribution[len(distribution) // 100] if len(distribution) >= 100 else 0.
    support = max(.50, max(semantic.values(), default=0.0) * .80, background + .03)
    # A pair of distinguishing terms remains useful with no usable vector.
    # Require roughly one occurrence per hundred documents on geometric
    # average. Tiny windows have too few records to estimate specificity.
    distinctive = 2 * log(min(100, (len(rows) + 1) / 2))
    phrases = [(a, b, re.compile(re.escape(a) + r"[\W_]*" + re.escape(b)))
               for a, b in pairwise(ordered) if a != b]
    lexical = {}
    for key, words in hits.items():
        if not words:
            continue
        evidence = sum(weight[w] for w in sorted(words))
        if len(tokens) > 1 and len(words) < 2 and semantic.get(key, 0) < max(support, min(.70, background + .08)):
            continue
        if len(tokens) >= 4 and semantic.get(key, 0) < support:
            # An explicit multi-word name can span punctuation or scripts.
            if not any(a in words and b in words and pattern.search(documents[key])
                       and (len(a) + len(b) >= 5 or evidence >= distinctive)
                       for a, b, pattern in phrases):
                continue
        lexical[key] = evidence
    by_terms = sorted(lexical, key=lambda key: -lexical[key])
    bm25 = [key for key in indexed if key in lexical or key in literal]
    # A flat nearest-neighbor distribution (e.g. an unknown token) supplies
    # little evidence. Do not fill a page just because a vector exists.
    floor = max(.55, distribution[0] * .90, min(.75, background + .08)) if distribution else 1.0
    vectors = sorted((key for key, score in semantic.items() if score >= floor), key=lambda key: -semantic[key])
    vector_ids = set(vectors)
    literal_ids = set(literal)
    fused = rrf_fuse([literal, by_terms, bm25, vectors], [2.0, 1.0, .65, 1.35], k=10)
    return [(key, tuple(reason for reason, applies in (
        ("terms", key in lexical or key in literal_ids), ("semantic", key in vector_ids),
    ) if applies)) for key, _ in fused]


async def _rank_related(
    history: PersonalHistory, rows: list[Event], query: str, anchor: str | None, indexed: list[str],
    unrelated: set[tuple[str, str]],
) -> tuple[Ranked, str]:
    raw, encoded, coverage = await read_vectors(history, rows, query)
    vectors = await asyncio.to_thread(Similarities.build, raw)
    ranked: Ranked = []
    if not anchor:
        ranked = await asyncio.to_thread(_rank, rows, query, indexed, vectors.scores(query=encoded))
    # Mentions in a transcript can enumerate many independent activities.
    # A matching conversation is readable evidence, never a bridge to all of them.
    sources = {row["event_id"]: row["source"] for row in rows}
    seeds = [anchor] if anchor else [
        key for key, _ in ranked[:_MAX_SEEDS] if sources[key] not in CONVERSATION_SOURCES
    ]
    if not seeds:
        return ranked, coverage
    links = await memberships(history, [row["event_id"] for row in rows if not row.get("archived")])
    pairs = await asyncio.to_thread(
        linked_pairs, rows, links, vectors, anchors=seeds, unrelated=unrelated, explicit_anchor=bool(anchor),
    )
    if anchor:
        return [(key, reasons) for _, key, reasons, _ in pairs], coverage
    # Expand one hop only. A result related to an anchor must not recursively
    # recruit its own neighbors. Preserve independent direct matches.
    direct = dict(ranked)
    extra: dict[str, tuple[str, ...]] = {}
    for _, key, reasons, score in pairs:
        if (key not in direct and score >= .78 and (
            "object" in reasons or "experience" in reasons or
            ("terms" in reasons and ("nearby" in reasons or "entity" in reasons or "semantic" in reasons))
        )):
            extra.setdefault(key, reasons)
    return ranked[:_MAX_SEEDS] + list(extra.items())[:5] + ranked[_MAX_SEEDS:], coverage


async def ranked_originals(
    history: PersonalHistory, *, query: str = "", anchor_event_id: str | None = None,
    start: float | None = None, end: float | None = None, source_type: str | None = None,
    source_connection_id: str | None = None, include_archived: bool = False, limit: int = 20,
) -> tuple[list[tuple[Event, tuple[str, ...]]], str, str]:
    """Read, rank, then reauthorize originals. No model answer policy or draft writes."""
    revision = await governance_revision(history.memory)
    spec = EventHistoryQuery(
        user_id=history.user_id, watermark=0, start=start, end=end, source_type=source_type,
        source_connection_id=source_connection_id,
    )
    anchor = None
    if anchor_event_id:
        originals = await history.originals([anchor_event_id])
        if (not originals or originals[0]["correction_status"] != "uncorrected"
                or not _matches(originals[0], spec)):
            raise AnchorUnavailable
        anchor = originals[0]
    try:
        rows, partial = await _sample(history, spec, include_archived)
    except (NotImplementedError, PersistenceUnavailableError):
        rows, partial = [], True
    indexed: list[str] = []
    if query:
        try:
            indexed = await lexical_ids(history.memory.l1, query, spec)
        except (NotImplementedError, PersistenceUnavailableError, sqlite3.Error):
            partial = True
    if partial:
        present = {row["event_id"] for row in rows}
        missing = [key for key in indexed if key not in present]
        if missing:
            rows.extend(await history.originals(missing))
        if anchor and anchor_event_id not in present:
            nearby, _, _ = await history.page(
                start=max(start if start is not None else -float("inf"), anchor["timestamp"] - 1800),
                end=min(end if end is not None else float("inf"), anchor["timestamp"] + 1800),
                source_type=source_type, source_connection_id=source_connection_id, limit=100,
            )
            rows.extend(nearby)
    if anchor:
        rows.append(anchor)
    by_id = {row["event_id"]: row for row in rows if row["correction_status"] == "uncorrected" and _matches(row, spec)}
    store = None
    if getattr(history.memory.l2, "db_path", None):
        store = OrganizationStore(history.memory.l2.db_path, history.user_id)
        for key in await store.omitted_previews(list(by_id), calendar=False):
            if key != anchor_event_id:
                by_id.pop(key, None)
    if anchor_event_id and anchor_event_id not in by_id:
        raise AnchorUnavailable
    unrelated = await store.unrelated_pairs(list(by_id)) if store else set()
    ranked, vectors = await _rank_related(history, list(by_id.values()), query, anchor_event_id, indexed, unrelated)
    selected = dict(ranked[:limit])
    verify = [*selected, *([anchor_event_id] if anchor_event_id else [])]
    fresh = {row["event_id"]: row for row in await history.originals(verify, include_archived=include_archived)
             if row["correction_status"] == "uncorrected" and _matches(row, spec)}
    if (fresh.keys() != set(verify) or (store and await store.omitted_previews(list(selected), calendar=False))
            or (store and unrelated != await store.unrelated_pairs(list(by_id)))
            or revision != await governance_revision(history.memory)):
        raise HistoryChanged
    return [(fresh[key], reasons) for key, reasons in selected.items()], "partial" if partial else "complete", vectors


async def discover(history: PersonalHistory, **kwargs: Any) -> dict[str, Any]:
    """Return safe reader projections for ranked candidates, separate from exact paging."""
    rows, coverage, vectors = await ranked_originals(history, **kwargs)
    can_reject = bool(kwargs.get("anchor_event_id") and getattr(history.memory.l2, "db_path", None))
    return {
        "candidates": [
            {"event": history_event(row), "reasons": list(reasons),
             "can_reject": can_reject and not row.get("archived") and ESTABLISHED.isdisjoint(reasons)}
            for row, reasons in rows
        ],
        "coverage": coverage, "vectors": vectors,
    }
