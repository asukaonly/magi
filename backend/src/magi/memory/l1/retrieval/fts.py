"""Lexical retrieval through the event repository boundary."""

from __future__ import annotations

import math
from dataclasses import replace
from typing import List, Protocol, Tuple, cast, runtime_checkable

from ..ports import EventHistoryQuery, MemoryEventRepository
from ...event_contracts import MemoryEvent
from ...event_retrieval import EventSearchScope
from ...evidence import USER_VISIBLE_L1_RETRIEVAL_SCOPES
from .search_text import get_search_text


class _L1EventFtsHostProtocol(Protocol):
    event_repository: MemoryEventRepository

    async def initialize(self) -> None: ...


@runtime_checkable
class _ScopedLexicalReader(Protocol):
    async def bm25_in_scope(
        self, query: str, *, limit: int, strict: bool, scope: EventSearchScope | EventHistoryQuery,
    ) -> list[tuple[str, float]]: ...


async def _history_keys(repository: MemoryEventRepository, scope: EventHistoryQuery) -> set[str]:
    """Resolve owner and connection constraints through the structured provider."""
    page = replace(scope, limit=100)
    ids: set[str] = set()
    while rows := await repository.query_event_history(page):
        ids.update(record.event.event_id for record in rows)
        last = rows[-1].event
        seek = (last.timestamp, last.event_id)
        if seek == page.seek:
            raise ValueError("History provider did not advance its seek position")
        page = replace(page, seek=seek)
    return ids


async def _provider_search(
    repository: MemoryEventRepository, query: str, *, limit: int, strict: bool,
    scope: EventSearchScope | EventHistoryQuery,
) -> list[tuple[str, float]]:
    """Replenish filtered candidates when the provider owns FTS phase selection."""
    if isinstance(scope, EventHistoryQuery):
        user, start = scope.user_id, scope.start
        end = math.nextafter(scope.end, -math.inf) if scope.end is not None else None
        scopes = list(USER_VISIBLE_L1_RETRIEVAL_SCOPES)
        allowed = await _history_keys(repository, scope)
        if not allowed:
            return []
    else:
        user, start, end = scope["user_id"], scope["time_start"], scope["time_end"]
        scopes = scope["l1_retrieval_scopes"]
        allowed = set()
    count = limit
    while True:
        hits = await repository.bm25_search(
            query, limit=count, strict=strict, user_id=user, start_time=start,
            end_time=end, l1_retrieval_scopes=scopes,
        )
        if not isinstance(scope, EventHistoryQuery):
            for offset in range(0, len(hits), 500):
                keys = [key for key, _ in hits[offset:offset + 500]]
                allowed.update(row.event.event_id for row in await repository.fetch_events(keys, **scope))
        visible = [hit for hit in hits if hit[0] in allowed][:limit]
        if len(visible) == limit or len(hits) < count:
            return visible
        count *= 2


class L1EventFtsMixin:
    """Query and rebuild the lexical index owned by the event repository."""

    async def bm25_search(
        self,
        query: str,
        *,
        limit: int = 20,
        user_id: str | None = None,
        start_time: float | None = None,
        end_time: float | None = None,
        strict: bool = False,
        l1_retrieval_scopes: list[str] | None = None,
        scope: EventSearchScope | EventHistoryQuery | None = None,
    ) -> List[Tuple[str, float]]:
        host = cast(_L1EventFtsHostProtocol, self)
        await host.initialize()
        if limit <= 0:
            return []
        repository = host.event_repository
        if scope is None:
            return await repository.bm25_search(
                query, limit=limit, user_id=user_id, start_time=start_time, end_time=end_time,
                strict=strict, l1_retrieval_scopes=l1_retrieval_scopes,
            )
        if any(value is not None for value in (user_id, start_time, end_time, l1_retrieval_scopes)):
            raise ValueError("Use either the event scope or individual BM25 filters")
        if isinstance(repository, _ScopedLexicalReader):
            return await repository.bm25_in_scope(query, limit=limit, strict=strict, scope=scope)
        return await _provider_search(repository, query, limit=limit, strict=strict, scope=scope)

    async def backfill_fts(self, *, batch_size: int = 500) -> int:
        host = cast(_L1EventFtsHostProtocol, self)
        await host.initialize()
        return await host.event_repository.backfill_fts(batch_size=batch_size)

    def get_search_text(self, event: MemoryEvent) -> str:
        return get_search_text(event)
