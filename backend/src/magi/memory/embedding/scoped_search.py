"""Rank only eligible vector IDs, spending one candidate slot per parent."""
from __future__ import annotations

from collections.abc import AsyncIterable, AsyncIterator, Awaitable, Callable, Iterable
from dataclasses import dataclass
from heapq import nsmallest
from itertools import islice
from math import isfinite
from typing import Protocol, runtime_checkable

from .embedding_service import EmbeddingResult
from .ports import VectorIndex, VectorSearchHit


@dataclass(frozen=True, slots=True)
class ScopedParents:
    """Single-use eligible child mappings supplied by the source owner.

    Only a reader with a bounded candidate intersection can try a prefix.
    A size hint selects a plan and never limits the subsequent full scan.
    """

    pages: AsyncIterable[dict[str, str]]
    size_hint: int = 0
    intersect: Callable[[list[str]], Awaitable[dict[str, str]]] | None = None

    @classmethod
    def from_mapping(cls, parents: dict[str, str]) -> ScopedParents:
        async def pages() -> AsyncIterator[dict[str, str]]:
            yield parents

        async def intersect(ids: list[str]) -> dict[str, str]:
            return {key: parents[key] for key in ids if key in parents}

        return cls(pages(), len(parents), intersect)


@runtime_checkable
class _ExactDistanceReader(Protocol):
    async def distances(
        self, *, embedding: EmbeddingResult, entity_ids: list[str], partition_value: str | None,
    ) -> list[VectorSearchHit]: ...


@runtime_checkable
class _ScopedNeighborReader(Protocol):
    async def scoped_neighbors(
        self, *, embedding: EmbeddingResult, parents: ScopedParents, limit: int,
        partition_value: str | None, max_distance: float | None,
    ) -> list[VectorSearchHit]: ...


def nearest_parents(
    hits: Iterable[VectorSearchHit], parents: dict[str, str], limit: int, max_distance: float | None,
) -> list[VectorSearchHit]:
    best: dict[str, VectorSearchHit] = {}
    for hit in hits:
        parent = parents.get(hit.entity_id)
        if parent is None or not isfinite(hit.distance):
            continue
        if max_distance is not None and hit.distance > max_distance:
            continue
        current = best.get(parent)
        if current is None or (hit.distance, hit.entity_id) < (current.distance, current.entity_id):
            best[parent] = hit
    return nsmallest(limit, best.values(), key=lambda hit: (hit.distance, hit.entity_id))


async def scan_distances(
    read: Callable[[list[str]], Awaitable[list[VectorSearchHit]]],
    *, parents: ScopedParents, limit: int, max_distance: float | None, batch_size: int,
) -> list[VectorSearchHit]:
    """Carry only winning IDs between pages, even when a parent spans many pages."""
    best: list[VectorSearchHit] = []
    retained: dict[str, str] = {}
    async for page in parents.pages:
        keys = iter(page)
        while batch := list(islice(keys, batch_size)):
            rows = await read(batch)
            retained.update((key, page[key]) for key in batch)
            best = nearest_parents((*best, *rows), retained, limit, max_distance)
            retained = {hit.entity_id: retained[hit.entity_id] for hit in best}
    return best


async def search_scoped_vectors(
    index: VectorIndex, *, embedding: EmbeddingResult, parents: dict[str, str] | ScopedParents, limit: int,
    partition_value: str | None = None, max_distance: float | None = None,
) -> list[VectorSearchHit]:
    """Return each eligible parent's closest child, ordered by distance.

    The caller owns the current child-to-parent mapping and authorizes parents
    again after retrieval. Keep the best parents across *all* local batches.
    Remote readers own their request budgets and projection-journal checks.
    """
    if not parents or limit <= 0:
        return []
    selection = ScopedParents.from_mapping(parents) if isinstance(parents, dict) else parents
    if isinstance(index, _ScopedNeighborReader):
        return await index.scoped_neighbors(
            embedding=embedding, parents=selection, limit=limit,
            partition_value=partition_value, max_distance=max_distance,
        )
    if isinstance(index, _ExactDistanceReader):
        return await scan_distances(
            lambda ids: index.distances(embedding=embedding, entity_ids=ids, partition_value=partition_value),
            parents=selection, limit=limit, max_distance=max_distance, batch_size=2048,
        )
    if isinstance(parents, ScopedParents):
        # An index without an ID-filtered API can only offer a bounded prefix.
        pool = await index.search(
            embedding=embedding, limit=4096, partition_value=partition_value, max_distance=max_distance,
        )
        if parents.intersect is not None:
            allowed = await parents.intersect([hit.entity_id for hit in pool])
        else:
            keys = {hit.entity_id for hit in pool}
            allowed = {}
            async for page in parents.pages:
                allowed.update((key, value) for key, value in page.items() if key in keys)
        return nearest_parents(pool, allowed, limit, max_distance)

    target = min(limit, len(set(parents.values())))
    count = min(4096, max(32, target))
    while True:
        hits = await index.search(
            embedding=embedding, limit=count, partition_value=partition_value,
            max_distance=max_distance,
        )
        best = nearest_parents(hits, parents, target, max_distance)
        if len(best) == target or len(hits) < count or count >= 4096:
            return best
        count = min(4096, count * 2)


async def search_scoped_chunks(
    index: VectorIndex, *, embedding: EmbeddingResult, parents: dict[str, str],
    limit: int, chunk_budget: int, partition_value: str | None = None,
) -> list[VectorSearchHit]:
    """Find distinct parents first, then fill the remaining excerpt budget."""
    hits = await search_scoped_vectors(
        index, embedding=embedding, parents=parents, limit=limit, partition_value=partition_value,
    )
    if not hits or len(hits) >= chunk_budget:
        return hits
    selected = {hit.entity_id for hit in hits}
    winners = {parents[key] for key in selected}
    other = {key: key for key, parent in parents.items() if parent in winners and key not in selected}
    if other:
        hits.extend(await search_scoped_vectors(
            index, embedding=embedding, parents=other, limit=chunk_budget - len(hits),
            partition_value=partition_value,
        ))
        hits.sort(key=lambda hit: (hit.distance, hit.entity_id))
    return hits
