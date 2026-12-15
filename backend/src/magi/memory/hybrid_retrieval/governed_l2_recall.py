"""Correction-aware L2 claim view used by product recall."""

from __future__ import annotations

import time
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any

from .models import TimeRange

EdgeFilter = Callable[[list[dict[str, Any]]], Awaitable[list[dict[str, Any]]]]


@dataclass(frozen=True)
class GovernedTemporalBounds:
    """One normalized point/range contract for governed claim reads."""

    effective_at: float
    effective_range: tuple[float | None, float | None] | None
    include_history: bool


def governed_temporal_bounds(
    time_range: TimeRange | None,
    *,
    now: float | None = None,
) -> GovernedTemporalBounds:
    """Normalize a product ``TimeRange`` once for L2 and graph retrieval."""
    current = float(now if now is not None else time.time())
    if time_range is None:
        return GovernedTemporalBounds(current, None, False)
    if time_range.as_of is not None:
        return GovernedTemporalBounds(float(time_range.as_of), None, True)
    if time_range.start is not None and time_range.end is not None:
        start = float(time_range.start)
        end = float(time_range.end)
        return GovernedTemporalBounds(end, (start, end), True)
    if time_range.start is not None:
        start = float(time_range.start)
        if start > current:
            return GovernedTemporalBounds(start, (start, None), True)
        return GovernedTemporalBounds(current, (start, current), True)
    if time_range.end is not None:
        end = float(time_range.end)
        return GovernedTemporalBounds(end, (None, end), True)
    return GovernedTemporalBounds(current, None, False)


class GovernedL2RecallView:
    """Expose only correction-aware assertion and relationship reads.

    Low-level hybrid retrievers keep their query-shaping responsibilities, but
    every product claim read crosses this view before ranking or prompt assembly.
    Administrative/raw store APIs are deliberately not exposed here.
    """

    def __init__(
        self,
        store: Any,
        *,
        context_scope: Mapping[str, Any] | None,
        effective_at: float,
        effective_range: tuple[float | None, float | None] | None = None,
        include_relationship_history: bool = False,
    ) -> None:
        self._store = store
        self._context_scope = dict(context_scope or {})
        self._effective_at = float(effective_at)
        self._effective_range = effective_range
        self._include_relationship_history = bool(include_relationship_history)

    async def iter_tom_assertions(
        self,
        *,
        entity_ids: list[str] | None = None,
        trait_families: list[str] | None = None,
        validation_states: list[str] | None = None,
        target_entity_id: str | None = None,
        page_size: int = 64,
    ) -> AsyncIterator[list[dict[str, Any]]]:
        """Page governed facts, preserving each slot's current/history winner."""
        async for page in self._store.iter_current_assertions(
            entity_ids=entity_ids, trait_families=trait_families,
            validation_states=validation_states, target_entity_id=target_entity_id,
            context_scope=self._context_scope, effective_at=self._effective_at,
            effective_range=self._effective_range,
            committed_only=not self._include_relationship_history,
            page_size=page_size,
        ):
            yield [self._mark_governed(item) for item in page]

    async def list_tom_assertions(
        self,
        *,
        entity_id: str | None = None,
        entity_type: str | None = None,
        trait_families: list[str] | None = None,
        validation_states: list[str] | None = None,
        include_expired: bool = False,
        include_inactive: bool = False,
        include_superseded: bool = False,
        target_entity_id: str | None = None,
        limit: int = 100,
        offset: int = 0,
        temporal_clause: tuple[str, list[Any]] | None = None,
        query: str | None = None,
    ) -> list[dict[str, Any]]:
        """Return governed assertions; raw lifecycle flags cannot widen recall."""
        del include_expired, include_inactive, include_superseded, offset, temporal_clause, query
        assertions = await self._store.list_current_assertions(
            entity_id=entity_id,
            entity_type=entity_type,
            trait_families=trait_families,
            validation_states=validation_states,
            target_entity_id=target_entity_id,
            context_scope=self._context_scope,
            effective_at=self._effective_at,
            effective_range=self._effective_range,
            committed_only=not self._include_relationship_history,
            limit=limit,
        )
        return [self._mark_governed(item) for item in assertions]

    async def batch_list_tom_assertions(
        self,
        *,
        entity_ids: list[str],
        entity_type: str | None = None,
        trait_families: list[str] | None = None,
        validation_states: list[str] | None = None,
        include_expired: bool = False,
        include_inactive: bool = False,
        include_superseded: bool = False,
        target_entity_id: str | None = None,
        limit_per_entity: int = 100,
        temporal_clause: tuple[str, list[Any]] | None = None,
    ) -> dict[str, list[dict[str, Any]]]:
        """Batch governed assertions and preserve per-entity result limits."""
        del include_expired, include_inactive, include_superseded, temporal_clause
        unique_ids = list(dict.fromkeys(str(item) for item in entity_ids if item))
        if not unique_ids:
            return {}
        per_entity = await self._store.batch_list_current_assertions(
            entity_ids=unique_ids,
            entity_type=entity_type,
            trait_families=trait_families,
            validation_states=validation_states,
            target_entity_id=target_entity_id,
            context_scope=self._context_scope,
            effective_at=self._effective_at,
            effective_range=self._effective_range,
            committed_only=not self._include_relationship_history,
            limit_per_entity=limit_per_entity,
        )
        return {
            entity_id: [self._mark_governed(item) for item in per_entity.get(entity_id, [])]
            for entity_id in unique_ids
        }

    async def get_relationships(
        self,
        *,
        subject_id: str | None = None,
        object_id: str | None = None,
        status: str = "active",
        status_filters: list[str] | None = None,
        predicates: list[str] | None = None,
        object_types: list[str] | None = None,
        limit: int = 100,
        offset: int = 0,
        temporal_clause: tuple[str, list[Any]] | None = None,
        evidence_classes: list[str] | None = None,
        query: str | None = None,
    ) -> list[dict[str, Any]]:
        """Return governed relationships; raw status filters cannot widen recall."""
        del status, status_filters, offset, temporal_clause, query
        relationships = await self._store.list_current_relationships(
            subject_id=subject_id,
            object_id=object_id,
            predicates=predicates,
            object_types=object_types,
            evidence_classes=evidence_classes,
            context_scope=self._context_scope,
            effective_at=self._effective_at,
            effective_range=self._effective_range,
            include_history=self._include_relationship_history,
            committed_only=not self._include_relationship_history,
            limit=limit,
        )
        return [self._mark_governed(item) for item in relationships]

    async def batch_get_relationships(
        self,
        *,
        entity_ids: list[str],
        direction: str = "outgoing",
        status: str = "active",
        status_filters: list[str] | None = None,
        predicates: list[str] | None = None,
        target_object_id: str | None = None,
        object_types: list[str] | None = None,
        limit_per_entity: int = 100,
        temporal_clause: tuple[str, list[Any]] | None = None,
        evidence_classes: list[str] | None = None,
    ) -> dict[str, list[dict[str, Any]]]:
        """Batch governed relationships and preserve direction-aware buckets."""
        del status, status_filters, temporal_clause
        unique_ids = list(dict.fromkeys(str(item) for item in entity_ids if item))
        if not unique_ids:
            return {}
        per_entity = await self._store.batch_list_current_relationships(
            entity_ids=unique_ids,
            direction=direction,
            object_id=target_object_id,
            predicates=predicates,
            object_types=object_types,
            evidence_classes=evidence_classes,
            context_scope=self._context_scope,
            effective_at=self._effective_at,
            effective_range=self._effective_range,
            include_history=self._include_relationship_history,
            committed_only=not self._include_relationship_history,
            limit_per_entity=limit_per_entity,
        )
        return {
            entity_id: [self._mark_governed(item) for item in per_entity.get(entity_id, [])]
            for entity_id in unique_ids
        }

    async def search_edges_by_embedding(
        self,
        vector_index: Any,
        embedding: Any,
        limit: int,
        status_filters: list[str] | None = None,
        predicates: list[str] | None = None,
        filter_edges: EdgeFilter | None = None,
    ) -> list[dict[str, Any]]:
        """Apply lifecycle, time and ownership before scoring and recheck after."""
        del status_filters
        if limit <= 0:
            return []

        async def eligible_ids(keys: list[str]) -> set[str]:
            rows = await self._governed_edges(keys, predicates)
            if filter_edges:
                rows = await filter_edges(rows)
            return {row["triple_id"] for row in rows}

        candidates = await self._store.search_edges_by_embedding(
            vector_index=vector_index,
            embedding=embedding,
            limit=limit,
            status_filters=["active", "deprecated"],
            predicates=predicates,
            eligible_ids=eligible_ids,
        )
        keys = list(dict.fromkeys(str(row["triple_id"]) for row in candidates if row.get("triple_id")))
        if not keys:
            return []
        governed = await self._governed_edges(keys, predicates)
        if filter_edges:
            governed = await filter_edges(governed)
        by_id: dict[str, list[dict[str, Any]]] = {}
        for edge in governed:
            by_id.setdefault(edge["triple_id"], []).append(edge)
        results = []
        for candidate in candidates:
            for row in by_id.get(candidate["triple_id"], []):
                # The authoritative read wins over potentially stale vector metadata.
                results.append({**candidate, **row})
                if len(results) >= limit:
                    return results
        return results

    async def _governed_edges(
        self, keys: list[str], predicates: list[str] | None
    ) -> list[dict[str, Any]]:
        rows = await self._store.list_current_relationships(
            triple_ids=keys,
            predicates=predicates,
            context_scope=self._context_scope,
            effective_at=self._effective_at,
            effective_range=self._effective_range,
            include_history=self._include_relationship_history,
            committed_only=not self._include_relationship_history,
            limit=len(keys),
        )
        return [self._mark_governed(row) for row in rows]

    def _mark_governed(self, item: Mapping[str, Any]) -> dict[str, Any]:
        result = dict(item)
        result["_governed_valid_at"] = self._effective_at
        return result


__all__ = [
    "GovernedL2RecallView",
    "GovernedTemporalBounds",
    "governed_temporal_bounds",
]
