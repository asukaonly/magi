"""Rank authorized history in bounded batches, then reauthorize selected originals."""
from __future__ import annotations

import asyncio
from collections.abc import Coroutine
from contextlib import aclosing
from dataclasses import dataclass
import sqlite3
from typing import Any, TypeVar

import numpy as np

from ..core.read_session import read_session
from ..core.persistence_errors import PersistenceUnavailableError
from .history_anchor import related_to
from .history_blocks import SearchBlock
from .history_governance import governance_revision
from .history_index import HistoryIndex, search_blocks
from .history_ranking import HistoryRanking, Ranked
from .history_scan import HistoryScan
from .history_signals import ESTABLISHED, Similarities, Vectors, read_vectors
from .l1.embeddings.search import HistoryVectorSession
from .l1.ports import EventHistoryQuery
from .l2.experiences.organization import OrganizationStore
from .personal_history import Event, HistoryChanged, PersonalHistory, _matches, history_event


@dataclass(frozen=True, slots=True)
class RankedHistory:
    rows: list[tuple[Event, tuple[str, ...]]]
    coverage: str
    vectors: str
    writable_anchor: bool = False


class AnchorUnavailable(ValueError):
    """The requested event is not a readable and uncorrected anchor."""


async def lexical_ids(l1: Any, query: str, scope: EventHistoryQuery) -> list[str]:
    hits = await l1.bm25_search(query, limit=500, scope=scope)
    return [key for key, _ in hits]


def _similarities(vectors: Vectors, encoded: list[float] | None) -> dict[str, float]:
    return Similarities.build(vectors).scores(query=encoded) if encoded else {}


def _score(ranking: HistoryRanking, events: list[Event], vectors: Vectors, encoded: list[float] | None) -> None:
    ranking.add(events, _similarities(vectors, encoded))


_T = TypeVar("_T")


async def _ranking_step(work: Coroutine[Any, Any, _T]) -> _T:
    """Keep the scan slot and work file until the current thread stops using them."""
    worker = asyncio.create_task(work)
    cancellation = None
    while not worker.done():
        try:
            # Waiting never cancels the underlying thread. A second request to
            # cancel must not close the file during the same batch either.
            await asyncio.wait({worker})
        except asyncio.CancelledError as exc:
            cancellation = exc
    if cancellation is not None:
        if not worker.cancelled():
            worker.exception()
        raise cancellation
    return worker.result()


async def _rank_batch(
    scan: HistoryScan, session: HistoryVectorSession, ranking: HistoryRanking, rows: list[Event],
) -> str:
    """Prefer owner-scoped exact scores. Retained or unsupported batches use local vectors."""
    if scan.history:
        try:
            result: tuple[dict[str, float], str] | None = await scan.history.memory.l1.score_history_batch(rows, session=session)
        except (OSError, RuntimeError, ValueError, sqlite3.Error, PersistenceUnavailableError):
            result = None
        if result is not None:
            scores, state = result
            await _ranking_step(asyncio.to_thread(ranking.add, rows, scores))
            return state
    raw, encoded, state = await read_vectors(scan.history, rows, session.query, session=session)
    await _ranking_step(asyncio.to_thread(_score, ranking, rows, raw, encoded))
    return state


async def _rank_block(
    scan: HistoryScan, session: HistoryVectorSession, ranking: HistoryRanking, block: SearchBlock,
) -> str:
    l1 = scan.history.memory.l1
    result = None
    if scan.vector_revision:
        try:
            if block.children.singles:
                result = await l1.score_visible_history_singles(block.text.keys, session=session)
                if (result is not None and result[1] == "available" and session.identity == scan.vector_revision[:2]
                        and len(result[0]) == len(block.text.keys) and np.isfinite(result[0]).all()):
                    block.coverage.complete_at = scan.vector_revision
            if result is None:
                parents = block.children.select(l1, block.text.keys)
                result = await l1.score_visible_history_chunks(parents, session=session)
        except (OSError, RuntimeError, ValueError, sqlite3.Error, PersistenceUnavailableError):
            result = None
    if result is None:
        # The existing local reader only needs event identity and expected
        # children for active records. Retained records use the merged path.
        rows = block.children.records(block.text.keys)
        raw, encoded, state = await read_vectors(scan.history, rows, session.query, session=session)
        scores = await asyncio.to_thread(_similarities, raw, encoded)
    else:
        scores, state = result
    if result is not None and state == "available" and len(scores) != len(block.text.keys):
        state = "partial"
    await _ranking_step(asyncio.to_thread(ranking.add_segment, block.text, scores))
    return state


async def _query(
    scan: HistoryScan, session: HistoryVectorSession, limit: int, separate_literals: bool,
) -> tuple[Ranked, set[str]]:
    indexed = None
    if not scan.archived:
        try:
            indexed = await lexical_ids(scan.history.memory.l1, session.query, scan.scope)
        except (NotImplementedError, PersistenceUnavailableError, sqlite3.Error):
            indexed = []
            scan.partial = True
    ranking = HistoryRanking(session.query, indexed)
    coverage: set[str] = set()
    try:
        blocks = search_blocks(scan) if isinstance(scan, HistoryScan) and scan.reader else scan.batches()
        async with aclosing(blocks):
            async for item in blocks:
                if isinstance(item, SearchBlock):
                    coverage.add(await _rank_block(scan, session, ranking, item))
                else:
                    coverage.add(await _rank_batch(scan, session, ranking, item))
        ranked = await _ranking_step(asyncio.to_thread(ranking.finish))
    finally:
        ranking.close()
    if separate_literals:
        ranked = _reader_window(ranked, ranking, limit)
    return ranked[:limit], coverage


def _reader_window(ranked: Ranked, ranking: HistoryRanking, limit: int) -> Ranked:
    """Keep a few nonliteral results visible when the reader hides exact hits."""
    if len(ranked) <= limit or limit < 2:
        return ranked[:limit]
    extra: set[str] = set()
    for key, _ in ranked:
        if not ranking.matches[key].literal:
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
) -> RankedHistory:
    """Read, rank, then reauthorize originals. No model answer policy or draft writes."""
    index: HistoryIndex = history.memory.history_index
    async with index.foreground(history.memory.history_search_slots), read_session():
        revision = await governance_revision(history.memory)
        spec = EventHistoryQuery(
            user_id=history.user_id, watermark=0, start=start, end=end, source_type=source_type,
            source_connection_id=source_connection_id,
        )
        store = OrganizationStore(history.memory.l2.db_path, history.user_id) if getattr(history.memory.l2, "db_path", None) else None
        scan = HistoryScan(history, spec, include_archived, store)
        await scan.pin_discovery()
        session = HistoryVectorSession(query)
        if anchor_event_id:
            originals = await history.originals([anchor_event_id], include_archived=include_archived)
            if (not originals or originals[0]["correction_status"] != "uncorrected"
                    or not _matches(originals[0], spec)):
                raise AnchorUnavailable
            ranked, states = await related_to(scan, session, originals[0], limit)
        else:
            if scan.reader is not None:
                index.bind(scan)
            results = index.results
            key, cached = await results.lookup(scan, session, limit, separate_literals)
            if cached is not None:
                ranked, states = cached, {"available"}
            else:
                ranked, states = await _query(scan, session, limit, separate_literals)
                await results.publish(scan, session, key, ranked, states)
    selected = dict(ranked)
    vectors = "partial"
    if states == {"available"}:
        vectors = "available"
    elif not states or states == {"unavailable"}:
        vectors = "unavailable"
    if session.archive_incomplete:
        vectors = "archive_partial"
    verify = [*selected, *([anchor_event_id] if anchor_event_id else [])]
    fresh = {row["event_id"]: row for row in await history.originals(verify, include_archived=include_archived)
             if row["correction_status"] == "uncorrected" and _matches(row, spec)}
    await scan.verify()
    if (fresh.keys() != set(verify) or (store and await store.omitted_previews(list(selected), calendar=False))
            or revision != await governance_revision(history.memory)):
        raise HistoryChanged
    return RankedHistory(
        [(fresh[key], reasons) for key, reasons in selected.items()],
        "partial" if scan.partial else "complete", vectors,
        writable_anchor=bool(store and anchor_event_id and not fresh[anchor_event_id].get("archived")),
    )


async def discover(history: PersonalHistory, **kwargs: Any) -> dict[str, Any]:
    """Return safe reader projections for ranked candidates, separate from exact paging."""
    page = await ranked_originals(history, separate_literals=True, **kwargs)
    return {
        "candidates": [
            {"event": history_event(row), "reasons": list(reasons),
             "can_reject": page.writable_anchor and not row.get("archived") and ESTABLISHED.isdisjoint(reasons)}
            for row, reasons in page.rows
        ],
        "coverage": page.coverage, "vectors": page.vectors,
    }
