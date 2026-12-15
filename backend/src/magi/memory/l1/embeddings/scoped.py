"""Scope L1 vector readers to active, authorized event children."""
from __future__ import annotations

from collections.abc import Callable
from typing import Any, Protocol, runtime_checkable

from ...event_retrieval import EventSearchScope
from ..ports import EventQuery
from .common import L1EventEmbeddingHostProtocol


@runtime_checkable
class _ChunkProjection(Protocol):
    async def search_chunk_parents(
        self, scope: EventSearchScope, *, profile_id: str,
    ) -> dict[str, str]: ...


async def eligible_chunks(
    host: L1EventEmbeddingHostProtocol,
    scope: EventSearchScope,
    *,
    profile_id: str,
    allows: Callable[[dict[str, Any]], bool] | None,
) -> dict[str, str]:
    """Apply host-only source/device policy before ranking without exporting it."""
    repository = host.event_repository
    if isinstance(repository, _ChunkProjection):
        parents = await repository.search_chunk_parents(scope, profile_id=profile_id)
        if not allows:
            return parents
        eligible: set[str] = set()
        ids = list(dict.fromkeys(parents.values()))
        for start in range(0, len(ids), 500):
            records = await repository.fetch_events(ids[start:start + 500], **scope)
            eligible.update(
                record.event.event_id for record in records if allows(host._record_to_dict(record))
            )
        return {chunk: parent for chunk, parent in parents.items() if parent in eligible}

    # Structured providers and vector indexes may live in different databases.
    # Use the portable event port when a lightweight chunk projection is unavailable.
    parents = {}
    offset = 0
    while True:
        rows = await repository.query_events(EventQuery(
            session_id=scope["session_id"], user_id=scope["user_id"], source_filters=scope["source_filters"],
            start_time=scope["time_start"], end_time=scope["time_end"], exclude_memory_domain=scope["exclude_domain"],
            l1_retrieval_scopes=scope["l1_retrieval_scopes"], limit=500, offset=offset, include_metadata_json=False,
        ))
        if not rows:
            break
        offset += len(rows)
        records = await repository.fetch_events([row.event.event_id for row in rows], **scope)
        chunks = {
            host._chunk_id_for_event(row.event.event_id, i): row.event.event_id
            for row in records
            if row.event.embedding_status == "ready" and row.event.embedding_profile_id == profile_id
            and (allows is None or allows(host._record_to_dict(row)))
            for i in range(row.embedding_chunk_count)
        }
        visible = await repository.visible_embedding_chunk_ids(list(chunks))
        parents.update((key, chunks[key]) for key in visible if key in chunks)
    return parents
