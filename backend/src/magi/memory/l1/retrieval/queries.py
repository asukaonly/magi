"""Read and semantic-ranking service for the canonical L1 event owner."""

from __future__ import annotations

import logging
from dataclasses import fields
from typing import Any, Dict, List, Literal, Optional, cast

from ...event_contracts import MemoryDomain, MemoryEvent
from ...event_retrieval import EventSearchScope
from ..ports import (
    HISTORY_SCAN_SIZE, EventHistoryQuery, EventQuery, EventEvidenceReference,
    EventSourceIdentity, LocalHistoryReader, event_search_port, local_history_port,
)
from ..overview_contracts import EventOverview, EventOverviewQuery
from .common import L1EventQueryHostProtocol
from .idempotency import L1EventIdempotencyMixin
from .maintenance import L1EventMaintenanceQueryMixin
from .timeline import L1TimelineQueryMixin

logger = logging.getLogger(__name__)


class L1EventQueryMixin(
    L1EventIdempotencyMixin, L1EventMaintenanceQueryMixin, L1TimelineQueryMixin,
):
    """Apply memory-facing presentation and ranking to repository results."""

    async def search_events(
        self,
        *,
        query: str,
        session_id: Optional[str] = None,
        user_id: Optional[str] = None,
        event_type: Optional[str] = None,
        source_filters: Optional[List[str]] = None,
        domain_filters: Optional[List[str]] = None,
        l1_retrieval_scopes: Optional[List[str]] = None,
        limit: int = 10,
    ) -> List[Dict[str, Any]]:
        """Search L1 events using the vector index and keyword matching."""
        if limit <= 0:
            return []
        host = cast(L1EventQueryHostProtocol, self)
        scope = EventSearchScope(
            session_id=session_id, user_id=user_id, event_types=[event_type] if event_type else None,
            source_filters=source_filters, domain_filters=domain_filters,
            exclude_domain=None if domain_filters else MemoryDomain.RUNTIME_TELEMETRY.label,
            time_start=None, time_end=None, l1_retrieval_scopes=l1_retrieval_scopes,
        )
        try:
            semantic_hits = await host.scoped_vector_search(
                query=query, limit=limit, scope=scope, chunk_budget=max(limit * 5, 20),
            )
        except Exception as exc:
            logger.warning("L1 semantic search failed, using keyword search (%s)", type(exc).__name__)
            semantic_hits = []
        if semantic_hits:
            ranked_events = await host._fetch_ranked_events(
                hits=semantic_hits,
                session_id=session_id,
                user_id=user_id,
                event_type=event_type,
                source_filters=source_filters,
                domain_filters=domain_filters,
                l1_retrieval_scopes=l1_retrieval_scopes,
                limit=limit,
            )
            if ranked_events:
                return ranked_events

        allowed_domains = {MemoryDomain.from_value(value).label for value in domain_filters or []}
        query_tokens = query.lower().split()
        # SQLite LOWER only folds ASCII. Keep the full Unicode check in Python.
        required = max((t for t in query_tokens if t.lower() == t.upper() or t.isascii()), key=len, default=None)
        filtered: list[Dict[str, Any]] = []
        page_size, offset = min(max(limit, 100), 500), 0
        while len(filtered) < limit:
            events = await self.query_events(
                session_id=session_id, user_id=user_id, event_type=event_type, source_filters=source_filters,
                l1_retrieval_scopes=l1_retrieval_scopes, exclude_memory_domain=scope["exclude_domain"],
                query=required, limit=page_size, offset=offset,
            )
            filtered.extend(
                event for event in events
                if (not allowed_domains or event["memory_domain"] in allowed_domains)
                and all(token in event["content"].lower() for token in query_tokens)
            )
            if len(events) < page_size:
                break
            offset += len(events)
        return filtered[:limit]


    async def get_event(self, event_id: str) -> Optional[Dict[str, Any]]:
        """Fetch a single event by id, including a soft-deleted event.

        This raw reader exists for deletion retries and maintenance workflows.
        Product-facing callers must use :meth:`get_user_visible_event`.
        """
        return await self._get_event_by_id(event_id)


    async def get_active_event(self, event_id: str) -> Optional[Dict[str, Any]]:
        """Fetch a single event only while it has not been soft-deleted."""
        return await self._get_event_by_id(event_id, active_only=True)


    async def get_active_events(self, event_ids: list[str]) -> list[dict[str, Any]]:
        """Read active event snapshots for a bounded retention batch."""
        host = cast(L1EventQueryHostProtocol, self)
        await host.initialize()
        try:
            profile_id, _ = await host._resolve_active_embedding_profile_id()
        except Exception:
            profile_id = None
        records = await host.event_repository.fetch_events(event_ids)
        return [host._record_to_dict(record, active_embedding_profile_id=profile_id) for record in records]

    async def get_user_visible_event(self, event_id: str) -> Optional[Dict[str, Any]]:
        """Fetch an active event that is allowed on user-facing surfaces."""
        return await self._get_event_by_id(
            event_id,
            active_only=True,
            user_visible_only=True,
        )


    async def _get_event_by_id(
        self,
        event_id: str,
        *,
        active_only: bool = False,
        user_visible_only: bool = False,
    ) -> Optional[Dict[str, Any]]:
        host = cast(L1EventQueryHostProtocol, self)
        await host.initialize()
        try:
            active_embedding_profile_id, _ = await host._resolve_active_embedding_profile_id()
        except Exception:
            active_embedding_profile_id = None
        record = await host.event_repository.get(
            event_id,
            visibility="user_visible" if user_visible_only else "active" if active_only else "raw",
        )
        return (
            host._record_to_dict(record, active_embedding_profile_id=active_embedding_profile_id)
            if record is not None else None
        )


    async def get_memory_event(self, event_id: str) -> Optional[MemoryEvent]:
        """Fetch a single event as the canonical MemoryEvent contract."""
        host = cast(L1EventQueryHostProtocol, self)
        await host.initialize()
        record = await host.event_repository.get(event_id)
        return host._record_to_memory_event(record) if record is not None else None


    async def get_active_memory_events(self, event_ids: list[str]) -> dict[str, MemoryEvent]:
        """Read current canonical inputs in bounded batches across storage providers."""
        if not event_ids:
            return {}
        host = cast(L1EventQueryHostProtocol, self)
        await host.initialize()
        records = {}
        ids = list(dict.fromkeys(event_ids))
        for offset in range(0, len(ids), 500):
            for record in await host.event_repository.fetch_events(ids[offset:offset + 500]):
                event = host._record_to_memory_event(record)
                records[event.event_id] = event
        return records

    async def get_event_timestamps(self, event_ids: List[str]) -> Dict[str, float]:
        host = cast(L1EventQueryHostProtocol, self)
        await host.initialize()
        return await host.event_repository.get_event_timestamps(event_ids)

    async def get_evidence_records(self, event_ids: List[str]) -> dict[str, EventEvidenceReference]:
        host = cast(L1EventQueryHostProtocol, self)
        await host.initialize()
        return await host.event_repository.get_evidence_records(event_ids)

    async def get_raw_event_turn_ids(self, event_ids: List[str]) -> Dict[str, str]:
        host = cast(L1EventQueryHostProtocol, self)
        await host.initialize()
        return await host.event_repository.get_raw_event_turn_ids(event_ids)

    async def get_raw_event_source_identities(
        self,
        event_ids: List[str],
    ) -> dict[str, EventSourceIdentity]:
        host = cast(L1EventQueryHostProtocol, self)
        await host.initialize()
        return await host.event_repository.get_raw_event_source_identities(event_ids)

    async def get_raw_event_active_states(
        self,
        event_ids: List[str],
    ) -> Dict[str, bool]:
        """Return visibility-at-read for raw rows, including soft-deleted events."""
        identities = await self.get_raw_event_source_identities(event_ids)
        return {
            event_id: bool(identity.get("was_active"))
            for event_id, identity in identities.items()
        }


    async def get_event_vectors(
        self,
        event_ids: List[str],
    ) -> Dict[str, List[float]]:
        """Return embedding vectors for the given event IDs.

        For each event, returns the chunk-0 embedding (primary chunk).
        Events without embeddings are silently omitted.
        """
        host = cast(L1EventQueryHostProtocol, self)
        if not event_ids or host._vector_index is None:
            return {}
        try:
            active_profile_id, _ = await host._resolve_active_embedding_profile_id()
        except Exception:
            return {}
        if active_profile_id is None:
            return {}
        chunk_ids = [host._chunk_id_for_event(eid, 0) for eid in event_ids]
        raw = await host._vector_index.get_vectors(
            entity_ids=chunk_ids,
            model_key=active_profile_id,
        )
        result: Dict[str, List[float]] = {}
        for eid in event_ids:
            cid = host._chunk_id_for_event(eid, 0)
            if cid in raw:
                result[eid] = raw[cid]
        return result


    async def fetch_events(
        self,
        event_ids: List[str],
        *,
        session_id: Optional[str] = None,
        user_id: Optional[str] = None,
        event_types: Optional[List[str]] = None,
        source_filters: Optional[List[str]] = None,
        domain_filters: Optional[List[str]] = None,
        exclude_domain: Optional[str] = None,
        time_start: Optional[float] = None,
        time_end: Optional[float] = None,
        l1_retrieval_scopes: Optional[List[str]] = None,
    ) -> List[Dict[str, Any]]:
        """Hydrate filtered events in caller order through their storage owner."""
        host = cast(L1EventQueryHostProtocol, self)
        await host.initialize()
        records = await host.event_repository.fetch_events(
            event_ids, session_id=session_id, user_id=user_id, event_types=event_types,
            source_filters=source_filters, domain_filters=domain_filters,
            exclude_domain=exclude_domain, time_start=time_start, time_end=time_end,
            l1_retrieval_scopes=l1_retrieval_scopes,
        )
        return [host._record_to_dict(record) for record in records]

    async def list_events(
        self, *, limit: int = 100, event_type: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        """List the newest events, optionally constrained by event type."""
        return await self.query_events(event_type=event_type, limit=limit)


    async def history_watermark(self) -> tuple[int, int]:
        host = cast(L1EventQueryHostProtocol, self)
        await host.initialize()
        return await host.event_repository.history_watermark()

    async def query_event_history(self, query: EventHistoryQuery) -> list[dict[str, Any]]:
        """Read owner-visible records without resolving models or embedding profiles."""
        host = cast(L1EventQueryHostProtocol, self)
        await host.initialize()
        records = await host.event_repository.query_event_history(query)
        return [host._record_to_dict(record, include_embedding_fields=False) for record in records]

    def local_history_reader(self) -> LocalHistoryReader | None:
        host = cast(L1EventQueryHostProtocol, self)
        return local_history_port(host.event_repository)

    async def scan_history_batch(
        self, scope: EventHistoryQuery, *, full_records: bool,
    ) -> tuple[list[dict[str, Any]], bool]:
        """Read ranking inputs. An arbitrary host predicate may require every field."""
        host = cast(L1EventQueryHostProtocol, self)
        await host.initialize()
        if not full_records and (reader := self.local_history_reader()) is not None:
            inputs, more = await reader.scan_history_inputs(scope)
            if len(inputs) > HISTORY_SCAN_SIZE or (more and not inputs):
                raise ValueError("Invalid local history batch")
            if any(row["id"] > scope.watermark or row.payload_bytes < 0 for row in inputs):
                raise ValueError("Invalid local history projection")
            return list(inputs), more
        search = event_search_port(host.event_repository)
        if search is None or full_records:
            rows = await self.query_event_history(scope)
            return rows, len(rows) == scope.limit
        batch = await search.scan_event_history(scope)
        if any(row.id > scope.watermark for row in batch.rows):
            raise ValueError("History projection exceeded its event watermark")
        return [row._asdict() for row in batch.rows], batch.more

    async def read_event_overview(self, query: EventOverviewQuery) -> EventOverview:
        """Read counts and bounded previews without loading raw event payloads."""
        host = cast(L1EventQueryHostProtocol, self)
        await host.initialize()
        if query.owner_id is not None and not self.supports_owner_overview():
            raise NotImplementedError("Storage session cannot aggregate owner history")
        return await host.event_repository.read_event_overview(query)

    def supports_owner_overview(self) -> bool:
        """An unscoped provider aggregate must never supply an owner's counts."""
        host = cast(L1EventQueryHostProtocol, self)
        return event_search_port(host.event_repository) is not None

    async def query_events(
        self,
        *,
        session_id: Optional[str] = None,
        user_id: Optional[str] = None,
        memory_domain: Optional[str] = None,
        event_id: Optional[str] = None,
        event_type: Optional[str] = None,
        exclude_event_types: Optional[List[str]] = None,
        query: Optional[str] = None,
        source_filters: Optional[List[str]] = None,
        source_item_id: Optional[str] = None,
        idempotency_key: Optional[str] = None,
        cognition_eligible: Optional[bool] = None,
        start_time: Optional[float] = None,
        end_time: Optional[float] = None,
        exclude_memory_domain: Optional[str] = None,
        exclude_retention_class: Optional[str] = None,
        l1_retrieval_scopes: Optional[List[str]] = None,
        limit: int = 100,
        offset: int = 0,
        include_metadata_json: bool = True,
        include_embedding_fields: bool = True,
        order_by: Literal[
            "timestamp_desc", "timestamp_asc", "importance_desc", "created_at_desc"
        ] = "timestamp_desc",
    ) -> List[Dict[str, Any]]:
        """Query filtered events without exposing driver values to callers."""
        host = cast(L1EventQueryHostProtocol, self)
        await host.initialize()
        values = locals()
        query_spec = EventQuery(**{field.name: values[field.name] for field in fields(EventQuery)})
        records = await host.event_repository.query_events(query_spec)
        active_profile = (await host._resolve_active_embedding_profile_id())[0] if include_embedding_fields else None
        return [host._record_to_dict(
            record, include_embedding_fields=include_embedding_fields,
            active_embedding_profile_id=active_profile,
        ) for record in records]

    async def query_session_event_window(
        self,
        *,
        session_id: str,
        center_session_seq: int,
        window: int,
        user_id: Optional[str] = None,
        limit: int | None = None,
        include_metadata_json: bool = True,
        include_embedding_fields: bool = True,
    ) -> List[Dict[str, Any]]:
        """Read a bounded window in the owning session's sequence order."""
        host = cast(L1EventQueryHostProtocol, self)
        await host.initialize()
        records = await host.event_repository.query_session_event_window(
            session_id=session_id, center_session_seq=center_session_seq, window=window,
            user_id=user_id, limit=limit, include_metadata_json=include_metadata_json,
        )
        active_profile = (await host._resolve_active_embedding_profile_id())[0] if include_embedding_fields else None
        return [host._record_to_dict(
            record, include_embedding_fields=include_embedding_fields,
            active_embedding_profile_id=active_profile,
        ) for record in records]

    async def query_session_events_by_seqs(
        self,
        *,
        session_id: str,
        session_seqs: List[int],
        user_id: Optional[str] = None,
        include_metadata_json: bool = True,
        include_embedding_fields: bool = True,
    ) -> List[Dict[str, Any]]:
        """Read active session events matching exact session_seq values."""
        host = cast(L1EventQueryHostProtocol, self)
        await host.initialize()
        records = await host.event_repository.query_session_events_by_seqs(
            session_id=session_id,
            session_seqs=session_seqs,
            user_id=user_id,
            include_metadata_json=include_metadata_json,
        )
        active_profile = (await host._resolve_active_embedding_profile_id())[0] if include_embedding_fields else None
        return [host._record_to_dict(
            record, include_embedding_fields=include_embedding_fields,
            active_embedding_profile_id=active_profile,
        ) for record in records]

    async def query_session_events_by_history_message_keys(
        self,
        *,
        session_id: str,
        message_keys: List[str],
        user_id: Optional[str] = None,
        include_metadata_json: bool = True,
        include_embedding_fields: bool = True,
    ) -> List[Dict[str, Any]]:
        """Read active session events matching history_import.message_key values."""
        host = cast(L1EventQueryHostProtocol, self)
        await host.initialize()
        records = await host.event_repository.query_session_events_by_history_message_keys(
            session_id=session_id,
            message_keys=message_keys,
            user_id=user_id,
            include_metadata_json=include_metadata_json,
        )
        active_profile = (await host._resolve_active_embedding_profile_id())[0] if include_embedding_fields else None
        return [host._record_to_dict(
            record, include_embedding_fields=include_embedding_fields,
            active_embedding_profile_id=active_profile,
        ) for record in records]
