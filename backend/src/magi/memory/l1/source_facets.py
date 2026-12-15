"""L1 source facet extraction and query helpers."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import asdict, replace
import json
from typing import Any, Protocol, cast

from ..event_retrieval import EventSearchScope
from ..retrieval_budget import ReadMeter
from .ports import FACET_PAGE_SIZE, EventFacetQuery, MemoryEventRecord, MemoryEventRepository, event_search_port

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


async def scan_source_facets(
    store: Any,
    *,
    scope: EventSearchScope,
    names: list[str],
    aliases: set[str],
    consume: Callable[[list[dict[str, Any]]], Awaitable[bool]],
) -> str | None:
    """Feed bounded pages to a host authorization step. Return any gap in coverage."""
    repository = getattr(store, "event_repository", None)
    search = event_search_port(repository) if repository is not None else None
    if search is None:
        # A base port cannot continue past its first page, even at a tied timestamp.
        rows = await store.find_events_by_source_facets(
            sources=scope["source_filters"], facet_names=names, normalized_text_values=sorted(aliases),
            user_id=scope["user_id"], time_start=scope["time_start"], time_end=scope["time_end"],
            limit=FACET_PAGE_SIZE + 1,
        )
        complete = await consume(rows[:FACET_PAGE_SIZE])
        return None if complete and len(rows) <= FACET_PAGE_SIZE else "facet_window_limit"

    generation, through = await store.history_watermark()
    query = EventFacetQuery(scope, tuple(names), tuple(sorted(aliases)), through)
    meter = ReadMeter()
    scanned = 0
    reason = None
    while True:
        page = await search.scan_source_facets(query)
        if page.oversized:
            reason = "facet_record_oversized"
        rows = []
        for record in page.records:
            if record.event.id is None or record.event.id > through:
                raise ValueError("Facet page exceeded its event watermark")
            meter.charge(record.event.content)
            if record.event.metadata_json:
                meter.charge(json.dumps(record.event.metadata_json, ensure_ascii=False))
            rows.append(store._record_to_dict(record, include_embedding_fields=False))
        if not await consume(rows):
            reason = "facet_window_limit"
            break
        if not page.next_position:
            break
        if query.after and page.next_position <= query.after:
            raise ValueError("Facet provider did not advance its position")
        scanned += max(1, len(page.records))
        if scanned >= meter.budget.max_records or meter.exhausted():
            reason = "facet_scan_budget"
            break
        query = replace(query, after=page.next_position)
    if (await store.history_watermark())[0] != generation:
        raise ValueError("History changed during a facet scan")
    return reason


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
    "scan_source_facets",
]
