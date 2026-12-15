"""Scope L1 vector readers to active, authorized event children."""
from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from dataclasses import replace
from typing import Any

from ...embedding.scoped_search import ScopedParents
from ...event_contracts import MemoryDomain
from ...event_retrieval import EventSearchScope
from ..ports import (
    EventChunkQuery, EventQuery, MemoryEventRecord, event_search_port,
)
from .common import L1EventEmbeddingHostProtocol

Policy = Callable[[dict[str, Any]], bool]
_RECORD_BATCH = 100
_CHUNK_BATCH = 500


async def _authorized(
    host: L1EventEmbeddingHostProtocol, scope: EventSearchScope,
    parents: dict[str, str], allows: Policy | None,
) -> dict[str, str]:
    """Apply host-only source/device policy without exporting it."""
    if allows is None:
        return parents
    eligible: set[str] = set()
    ids = list(dict.fromkeys(parents.values()))
    for start in range(0, len(ids), _RECORD_BATCH):
        records = await host.event_repository.fetch_events(ids[start:start + _RECORD_BATCH], **scope)
        eligible.update(
            record.event.event_id for record in records if allows(host._record_to_dict(record))
        )
    return {chunk: parent for chunk, parent in parents.items() if parent in eligible}


async def eligible_chunks(
    host: L1EventEmbeddingHostProtocol, scope: EventSearchScope, *,
    profile_id: str, allows: Policy | None,
) -> ScopedParents:
    """Stream a fixed high-water selection, including children of long documents."""
    repository = host.event_repository
    search = event_search_port(repository)
    if search is None:
        return ScopedParents(_portable_pages(host, scope, profile_id, allows))
    through = await repository.event_scan_high_water()
    request = EventChunkQuery(scope=scope, profile_id=profile_id, through=through)
    first = await search.search_chunk_parents(request)

    async def pages() -> AsyncIterator[dict[str, str]]:
        page, current = first, request
        while True:
            yield await _authorized(host, scope, page.parents, allows)
            if page.next_position is None:
                break
            if current.after is not None and page.next_position <= current.after:
                raise ValueError("Chunk projection did not advance its seek position")
            current = replace(current, after=page.next_position)
            page = await search.search_chunk_parents(current)

    async def intersect(ids: list[str]) -> dict[str, str]:
        page = await search.search_chunk_parents(replace(request, chunk_ids=tuple(ids)))
        if page.next_position is not None or not set(page.parents).issubset(ids):
            raise ValueError("Invalid candidate intersection")
        return await _authorized(host, scope, page.parents, allows)

    return ScopedParents(
        pages(), size_hint=len(first.parents) + int(first.next_position is not None), intersect=intersect,
    )


async def _visible_batches(
    host: L1EventEmbeddingHostProtocol, rows: list[MemoryEventRecord],
    profile_id: str, allows: Policy | None, *, omit: set[str] | None = None,
) -> AsyncIterator[dict[str, str]]:
    """Bound visibility checks by child count, including within one parent."""
    batch: dict[str, str] = {}
    for row in rows:
        event = row.event
        if event.embedding_status != "ready" or event.embedding_profile_id != profile_id:
            continue
        if allows is not None and not allows(host._record_to_dict(row)):
            continue
        for index in range(row.embedding_chunk_count):
            key = host._chunk_id_for_event(event.event_id, index)
            if omit is not None and key in omit:
                continue
            batch[key] = event.event_id if omit is None else key
            if len(batch) == _CHUNK_BATCH:
                visible = await host.event_repository.visible_embedding_chunk_ids(list(batch))
                yield {key: value for key, value in batch.items() if key in visible}
                batch.clear()
    if batch:
        visible = await host.event_repository.visible_embedding_chunk_ids(list(batch))
        yield {key: value for key, value in batch.items() if key in visible}


async def _portable_pages(
    host: L1EventEmbeddingHostProtocol, scope: EventSearchScope, profile_id: str, allows: Policy | None,
) -> AsyncIterator[dict[str, str]]:
    """Use the provider's portable reader once per page without reloading full records."""
    domains = {MemoryDomain.from_value(value) for value in scope["domain_filters"] or ()}
    types = scope["event_types"]
    query = EventQuery(
        session_id=scope["session_id"], user_id=scope["user_id"], source_filters=scope["source_filters"],
        start_time=scope["time_start"], end_time=scope["time_end"],
        exclude_memory_domain=None if domains else scope["exclude_domain"],
        l1_retrieval_scopes=scope["l1_retrieval_scopes"], limit=_RECORD_BATCH,
        include_metadata_json=allows is not None,
    )
    while rows := await host.event_repository.query_events(query):
        selected = [
            row for row in rows if (not domains or row.event.memory_domain in domains)
            and (not types or row.event.event_type in types)
        ]
        async for batch in _visible_batches(host, selected, profile_id, allows):
            yield batch
        if len(rows) < query.limit:
            break
        query = replace(query, offset=query.offset + len(rows))


async def remaining_excerpts(
    host: L1EventEmbeddingHostProtocol, scope: EventSearchScope, profile_id: str,
    allows: Policy | None, selected: set[str],
) -> AsyncIterator[dict[str, str]]:
    """Revisit only the winning originals when a caller requests extra excerpts."""
    winners = sorted({key.rsplit("::chunk-", 1)[0] for key in selected})
    for start in range(0, len(winners), _RECORD_BATCH):
        rows = await host.event_repository.fetch_events(winners[start:start + _RECORD_BATCH], **scope)
        async for batch in _visible_batches(host, rows, profile_id, allows, omit=selected):
            yield batch
