"""Bounded owner-only retrieval over the configured history and local embeddings."""
from __future__ import annotations

import asyncio
from dataclasses import replace
import sqlite3
from typing import Any

from ..core.persistence_errors import PersistenceUnavailableError
from .evidence import USER_VISIBLE_L1_RETRIEVAL_SCOPES
from .evidence.recall import CONVERSATION_SOURCES
from .history_governance import governance_revision, governed_history
from .history_ranking import Ranked, rank as _rank
from .history_signals import ESTABLISHED, Pair, Similarities, linked_pairs, memberships, read_vectors
from .l1.ports import EventHistoryQuery
from .l2.experiences.organization import OrganizationStore
from .personal_history import Event, HistoryChanged, PersonalHistory, _key, _matches, _title, history_event

# Bound interactive reads independently of result count. Indexed lexical anchors
# and explicit time filters still reach older originals outside the recent sample.
_SCAN_LIMIT = 4000
_MAX_SEEDS = 8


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


def _anchor_matches(pairs: list[Pair]) -> Ranked:
    """Keep a busy activity window from crowding out other connections."""
    direct: Ranked = []
    context: Ranked = []
    clues: Ranked = []
    for _, key, reasons, _ in pairs:
        if "possible" in reasons:
            clues.append((key, reasons))
        elif "episode" in reasons and set(reasons) <= {"episode", "nearby", "semantic"}:
            context.append((key, reasons))
        else:
            direct.append((key, reasons))
    return direct + context[:3] + clues[:5]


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
    clues = [(key, why) for key, why in ranked if "possible" in why]
    ranked = [(key, why) for key, why in ranked if "possible" not in why]
    seeds = [anchor] if anchor else [
        key for key, _ in ranked[:_MAX_SEEDS] if sources[key] not in CONVERSATION_SOURCES
    ]
    if not seeds:
        return ranked + clues, coverage
    links = await memberships(history, [row["event_id"] for row in rows if not row.get("archived")])
    pairs = await asyncio.to_thread(
        linked_pairs, rows, links, vectors, anchors=seeds, unrelated=unrelated, explicit_anchor=bool(anchor),
    )
    if anchor:
        return _anchor_matches(pairs), coverage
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
            if len(extra) == 5:
                break
    # An independently established edge outranks a tentative query match.
    clues = [(key, why) for key, why in clues if key not in extra]
    return ranked[:_MAX_SEEDS] + list(extra.items()) + ranked[_MAX_SEEDS:] + clues, coverage


def _reader_window(ranked: Ranked, events: dict[str, Event], query: str, limit: int) -> Ranked:
    """Keep a few nonliteral results visible when the reader hides exact hits."""
    if not query or len(ranked) <= limit or limit < 2:
        return ranked[:limit]
    text = query.casefold()
    extra: set[str] = set()
    for key, _ in ranked:
        row = events[key]
        if text not in _title(row).casefold() and text not in row["content"].casefold():
            extra.add(key)
            if len(extra) == min(5, limit // 2):
                break
    window: Ranked = []
    for hit in ranked:
        if hit[0] in extra or len(window) + len(extra) < limit:
            window.append(hit)
            extra.discard(hit[0])
        if len(window) == limit:
            break
    return window


async def ranked_originals(
    history: PersonalHistory, *, query: str = "", anchor_event_id: str | None = None,
    start: float | None = None, end: float | None = None, source_type: str | None = None,
    source_connection_id: str | None = None, include_archived: bool = False, limit: int = 20,
    separate_literals: bool = False,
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
    selected = dict(_reader_window(ranked, by_id, query, limit) if separate_literals else ranked[:limit])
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
    rows, coverage, vectors = await ranked_originals(history, separate_literals=True, **kwargs)
    can_reject = bool(kwargs.get("anchor_event_id") and getattr(history.memory.l2, "db_path", None))
    return {
        "candidates": [
            {"event": history_event(row), "reasons": list(reasons),
             "can_reject": can_reject and not row.get("archived") and ESTABLISHED.isdisjoint(reasons)}
            for row, reasons in rows
        ],
        "coverage": coverage, "vectors": vectors,
    }
