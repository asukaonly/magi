"""L1 source facet extraction and query helpers."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any, Protocol, cast

from .ports import MemoryEventRecord, MemoryEventRepository

from magi_plugin_sdk.storage_models.source_facets import (
    SourceFacet,
    extract_source_facets,
    normalize_facet_text,
)


class _L1SourceFacetHostProtocol(Protocol):
    event_repository: MemoryEventRepository

    async def initialize(self) -> None: ...

    def _record_to_dict(self, record: MemoryEventRecord, **kwargs: Any) -> dict[str, Any]: ...

    async def _resolve_active_embedding_profile_id(self) -> tuple[str | None, dict[str, Any]]: ...


class L1SourceFacetMixin:
    """Extract facets in memory policy and delegate persistence to its owner."""

    async def list_source_facets(
        self,
        *,
        event_id: str | None = None,
        source: str | None = None,
        sources: list[str] | None = None,
        facet_names: list[str] | None = None,
        normalized_text_values: list[str] | None = None,
        limit: int = 1000,
    ) -> list[dict[str, Any]]:
        host = cast(_L1SourceFacetHostProtocol, self)
        await host.initialize()
        facets = await host.event_repository.list_source_facets(event_id=event_id, source=source, sources=sources, facet_names=facet_names, normalized_text_values=normalized_text_values, limit=limit)
        return [asdict(facet) for facet in facets]

    async def count_source_facets(
        self,
        *,
        source: str | None = None,
        sources: list[str] | None = None,
        facet_names: list[str] | None = None,
    ) -> int:
        host = cast(_L1SourceFacetHostProtocol, self)
        await host.initialize()
        return await host.event_repository.count_source_facets(source=source, sources=sources, facet_names=facet_names)

    async def find_events_by_source_facets(
        self,
        *,
        source: str | None = None,
        sources: list[str] | None = None,
        facet_names: list[str],
        normalized_text_values: list[str],
        user_id: str | None = None,
        time_start: float | None = None,
        time_end: float | None = None,
        limit: int = 1000,
    ) -> list[dict[str, Any]]:
        host = cast(_L1SourceFacetHostProtocol, self)
        await host.initialize()
        records = await host.event_repository.find_events_by_source_facets(source=source, sources=sources, facet_names=facet_names, normalized_text_values=normalized_text_values, user_id=user_id, time_start=time_start, time_end=time_end, limit=limit)
        try:
            active_profile = (await host._resolve_active_embedding_profile_id())[0]
        except Exception:
            active_profile = None
        return [host._record_to_dict(record, active_embedding_profile_id=active_profile) for record in records]

    async def rebuild_source_facets(
        self,
        *,
        source_filter: str | None = None,
        batch_size: int = 500,
        limit: int | None = None,
    ) -> dict[str, int]:
        host = cast(_L1SourceFacetHostProtocol, self)
        await host.initialize()
        return await host.event_repository.rebuild_source_facets(source_filter=source_filter, batch_size=batch_size, limit=limit)


__all__ = [
    "L1SourceFacetMixin",
    "SourceFacet",
    "extract_source_facets",
    "normalize_facet_text",
]
