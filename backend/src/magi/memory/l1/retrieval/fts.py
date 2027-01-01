"""Lexical retrieval through the event repository boundary."""

from __future__ import annotations

import math
from dataclasses import replace
from typing import List, Protocol, Tuple, cast

from ..ports import (
    SEARCH_PAGE_SIZE, EventHistoryQuery, EventLexicalQuery, EventSearchOperations,
    MemoryEventRepository, event_search_port,
)
from ...event_contracts import MemoryEvent
from ...event_retrieval import EventSearchScope, LexicalAuthorization, LexicalWindowIncomplete
from ...evidence import USER_VISIBLE_L1_RETRIEVAL_SCOPES
from ...retrieval_budget import ReadMeter
from .search_text import get_search_text


class _L1EventFtsHostProtocol(Protocol):
    event_repository: MemoryEventRepository

    async def initialize(self) -> None: ...


async def _history_keys(
    repository: MemoryEventRepository, scope: EventHistoryQuery, candidates: set[str], meter: ReadMeter,
) -> set[str]:
    """Intersect a finite set of lexical matches with the portable history reader."""
    if not candidates:
        return set()
    page = replace(scope, limit=100)
    ids: set[str] = set()
    scanned = 0
    while rows := await repository.query_event_history(page):
        scanned += len(rows)
        for record in rows:
            meter.charge(record.event.content)
        ids.update(record.event.event_id for record in rows if record.event.event_id in candidates)
        if len(ids) == len(candidates) or len(rows) < page.limit:
            break
        if scanned >= meter.budget.max_records or meter.exhausted():
            raise LexicalWindowIncomplete("lexical_history_budget", [])
        last = rows[-1].event
        seek = (last.timestamp, last.event_id)
        if seek == page.seek:
            raise ValueError("History provider did not advance its seek position")
        page = replace(page, seek=seek)
    return ids


async def _provider_search(
    repository: MemoryEventRepository, query: str, *, limit: int, strict: bool,
    scope: EventSearchScope | EventHistoryQuery,
    authorize: LexicalAuthorization | None = None,
) -> list[tuple[str, float]]:
    """Bound the base port's prefix reads. It has no offset or phase selector."""
    user: str | None
    scopes: list[str] | None
    if isinstance(scope, EventHistoryQuery):
        user, start = scope.user_id, scope.start
        end = math.nextafter(scope.end, -math.inf) if scope.end is not None else None
        scopes = list(USER_VISIBLE_L1_RETRIEVAL_SCOPES)
    else:
        user, start, end = scope["user_id"], scope["time_start"], scope["time_end"]
        scopes = scope["l1_retrieval_scopes"]
    count = min(limit, SEARCH_PAGE_SIZE)
    meter = ReadMeter()
    while True:
        hits = await repository.bm25_search(
            query, limit=count, strict=strict, user_id=user, start_time=start,
            end_time=end, l1_retrieval_scopes=scopes,
        )
        if len(hits) > count:
            raise ValueError("Storage provider exceeded its lexical prefix")
        if isinstance(scope, EventHistoryQuery):
            allowed = await _history_keys(repository, scope, {key for key, _ in hits}, meter)
        elif authorize is not None:
            allowed = await authorize([key for key, _ in hits])
        else:
            allowed = set()
            for offset in range(0, len(hits), 500):
                keys = [key for key, _ in hits[offset:offset + 500]]
                allowed.update(row.event.event_id for row in await repository.fetch_events(keys, **scope))
        visible = [hit for hit in hits if hit[0] in allowed][:limit]
        if len(visible) == limit:
            return visible
        if len(hits) < count:
            if hits and not visible:
                raise LexicalWindowIncomplete("lexical_phase_unavailable", [])
            return visible
        if count == SEARCH_PAGE_SIZE or meter.exhausted():
            raise LexicalWindowIncomplete("lexical_prefix_budget", visible)
        count = min(SEARCH_PAGE_SIZE, count * 2)


async def _scoped_search(
    search: EventSearchOperations, query: str, *, limit: int, offset: int, strict: bool,
    scope: EventSearchScope | EventHistoryQuery, authorize: LexicalAuthorization | None,
) -> list[tuple[str, float]]:
    """Fill a recall window in lexical priority order, preserving single-stage exact and history reads."""
    phase = 0
    position = offset if authorize is None else 0
    skip = offset if authorize is not None else 0
    seen: set[str] = set()
    matches: list[tuple[str, float]] = []
    while len(matches) < limit:
        size = min(limit - len(matches), SEARCH_PAGE_SIZE)
        if authorize is not None:
            size = min(500, max(32, size))
        page = await search.bm25_in_scope(EventLexicalQuery(
            text=query, limit=size, offset=position, strict=strict, phase=phase,
            scope=None if isinstance(scope, EventHistoryQuery) else scope,
            history=scope if isinstance(scope, EventHistoryQuery) else None,
        ))
        if len(page.hits) > size or page.phase < phase:
            raise ValueError("Invalid provider lexical page")
        hits = page.hits
        if authorize is not None and hits:
            remaining = [key for key, _ in hits if key not in seen]
            allowed = await authorize(remaining) if remaining else set()
            hits = [hit for hit in hits if hit[0] in allowed]
            seen.update(allowed)
        if hits:
            matches.extend(hits[skip:limit - len(matches) + skip])
            skip = max(0, skip - len(hits))
        if len(page.hits) == size:
            phase = page.phase
            position += size
        elif authorize is None or page.next_phase is None or (strict and seen):
            break
        else:
            phase, position = page.next_phase, 0
    return matches


class L1EventFtsMixin:
    """Query and rebuild the lexical index owned by the event repository."""

    async def bm25_search(
        self,
        query: str,
        *,
        limit: int = 20,
        offset: int = 0,
        user_id: str | None = None,
        start_time: float | None = None,
        end_time: float | None = None,
        strict: bool = False,
        l1_retrieval_scopes: list[str] | None = None,
        scope: EventSearchScope | EventHistoryQuery | None = None,
        authorize: LexicalAuthorization | None = None,
    ) -> List[Tuple[str, float]]:
        host = cast(_L1EventFtsHostProtocol, self)
        await host.initialize()
        if limit <= 0:
            return []
        repository = host.event_repository
        if offset < 0:
            raise ValueError("Invalid lexical offset")
        if authorize is not None and (scope is None or isinstance(scope, EventHistoryQuery)):
            raise ValueError("Host lexical authorization requires an event search scope")
        if scope is None:
            hits = await repository.bm25_search(
                query, limit=limit + offset, user_id=user_id, start_time=start_time, end_time=end_time,
                strict=strict, l1_retrieval_scopes=l1_retrieval_scopes,
            )
            return hits[offset:]
        if any(value is not None for value in (user_id, start_time, end_time, l1_retrieval_scopes)):
            raise ValueError("Use either the event scope or individual BM25 filters")
        search = event_search_port(repository)
        if search is None:
            try:
                hits = await _provider_search(
                    repository, query, limit=limit + offset, strict=strict, scope=scope, authorize=authorize,
                )
            except LexicalWindowIncomplete as exc:
                raise LexicalWindowIncomplete(exc.reason, exc.hits[offset:]) from exc
            return hits[offset:]
        return await _scoped_search(
            search, query, limit=limit, offset=offset, strict=strict, scope=scope, authorize=authorize,
        )

    async def backfill_fts(self, *, batch_size: int = 500) -> int:
        host = cast(_L1EventFtsHostProtocol, self)
        await host.initialize()
        return await host.event_repository.backfill_fts(batch_size=batch_size)

    def get_search_text(self, event: MemoryEvent) -> str:
        return get_search_text(event)
