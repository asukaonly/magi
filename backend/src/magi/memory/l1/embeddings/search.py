"""Vector search and ranked event retrieval helpers for L1 embeddings."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, cast

from ...archives.vectors import RetainedVectors
from ...evidence.policy import DIALOGUE_SCOPES, FACT_CANDIDATE_SCOPES
from ...embedding.embedding_service import EmbeddingResult
from ...embedding.ports import LocalVector, LocalVectorReader, VectorSearchHit
from ..embedding_contracts import EventChunkRecord
from ..ports import MemoryEventRecord
from .history import HistoryScoringMixin, HistoryVectorSession, local_profile, visible_chunks
from .retained import retained_vectors
from .common import (
    EMBEDDING_STATUS_READY,
    EMBEDDING_TEXT_BUILDER_VERSION,
    L1EventEmbeddingHostProtocol,
    logger,
)


@dataclass(slots=True)
class _RankedEventChunks:
    event_id_order: list[str] = field(default_factory=list)
    chunks_by_event: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    best_distance_by_event: dict[str, float] = field(default_factory=dict)


class L1EventEmbeddingSearchMixin(HistoryScoringMixin):
    """Own semantic search over L1 event chunks and ranked event hydration."""

    async def local_chat_candidates(
        self, *, query: str, user_id: str, include_dialogue: bool = False, include_owner_records: bool = False,
    ) -> list[dict[str, Any]]:
        """Probe a fixed local KNN prefix and score only visible single-chunk originals."""
        host = cast(L1EventEmbeddingHostProtocol, self)
        service, index = host._embedding_service, host._vector_index
        if (
            not user_id or not query.strip() or not host._vectors_enabled() or service is None
            or not isinstance(index, LocalVectorReader) or index.local_vector_reads is not True
            or getattr(index, "user_search_ready", False) is not True or not service.local_query_ready()
        ):
            return []
        state = HistoryVectorSession(query)
        profile = await local_profile(host, state)
        if profile is None or not profile.dimension or not state.encoded:
            return []
        hits = await index.search(
            embedding=EmbeddingResult(
                model_name=profile.model_name, dimension=profile.dimension,
                vector=state.encoded, index_identity=profile.profile_id,
            ),
            limit=24, partition_value=user_id,
        )
        sources = ["chat", "manual_entry", "history_import"] if include_owner_records else ["chat"]
        rows = await self._fetch_ranked_events(
            hits=hits, session_id=None, user_id=user_id, event_type=None, source_filters=sources,
            domain_filters=None, limit=24,
            l1_retrieval_scopes=list(DIALOGUE_SCOPES if include_dialogue else FACT_CANDIDATE_SCOPES),
        )
        eligible = [row for row in rows if (
            row["embedding_profile_id"] == profile.profile_id and row["embedding_status"] == EMBEDDING_STATUS_READY
            and row["embedding_chunk_count"] == 1 and row.get("author_type") == "user"
        )]
        if not eligible:
            return []
        # sqlite-vec orders by L2. Reuse the single query vector for exact cosine
        # in the selected profile, including a fresh check of chunk visibility.
        scored = await self.score_history_batch(eligible, session=state)
        if (not scored or scored[1] != "available" or not host._vectors_enabled()
                or getattr(index, "user_search_ready", False) is not True):
            return []
        return [{**row, "cosine": scored[0][row["event_id"]]} for row in eligible]

    async def snapshot_local_vectors(self, events: list[dict[str, Any]]) -> RetainedVectors | None:
        """Transfer complete local projections without invoking a document encoder."""
        ready = [row for row in events if row.get("embedding_chunk_count") and not row.get("archived")]
        if not ready:
            return None
        state = HistoryVectorSession("")
        vectors, _ = await self.history_vectors(ready, session=state)
        if not state.identity:
            return None
        documents = {
            row["event_id"]: vectors[row["event_id"]] for row in ready
            if len(vectors.get(row["event_id"], ())) == row["embedding_chunk_count"]
            and row.get("embedding_profile_id") == state.identity[0]
        }
        return RetainedVectors(*state.identity, documents) if documents else None

    async def history_vectors(
        self, events: list[dict[str, Any]], *, query: str = "", session: HistoryVectorSession | None = None,
        encode_missing: bool = True,
    ) -> tuple[dict[str, list[LocalVector]], list[float] | None]:
        """Read only the authorized chunks, before any similarity cutoff.

        Select one index identity. Never send a query or event IDs to an
        embedding provider or remote index from an owner reading surface.
        """
        host = cast(L1EventEmbeddingHostProtocol, self)
        index = host._vector_index
        if not events or not isinstance(index, LocalVectorReader) or index.local_vector_reads is not True:
            return {}, None
        state = session or HistoryVectorSession(query)
        if state.query != query:
            return {}, None
        profile = await local_profile(host, state)
        if profile is None or not profile.dimension:
            return {}, None
        vectors: dict[str, list[LocalVector]] = {}
        async for chunks in visible_chunks(host, events):
            if chunks:
                raw = await index.get_local_vectors(
                    entity_ids=list(chunks), model_key=profile.profile_id, dimension=profile.dimension,
                )
                for key, parent in chunks.items():
                    if key in raw and len(raw[key]) == profile.dimension:
                        vectors.setdefault(parent, []).append(raw[key])
        archived = [event for event in events if event.get("archived")]
        if archived and host._retained_vectors is not None:
            revisions = {row["event_id"]: row["archived_at"] for row in archived if "archived_at" in row}
            vectors.update(await host._retained_vectors.read_vectors(
                revisions, profile_id=profile.profile_id, dimension=profile.dimension,
            ))
            archived = [row for row in archived if row["event_id"] not in vectors]
        if archived and encode_missing:
            start = time.monotonic()
            saved = await retained_vectors(
                host, archived, profile=profile, deadline=start + state.archive_seconds,
            ) if state.archive_seconds > 0 else {}
            state.archive_seconds -= time.monotonic() - start
            state.archive_incomplete |= len(saved) != len(archived)
            vectors.update(saved)
        return vectors, state.encoded

    async def vector_search(
        self,
        *,
        query: str,
        limit: int = 100,
        user_id: Optional[str] = None,
    ) -> list[VectorSearchHit]:
        """Semantic vector search over L1 event chunks."""
        return await self._semantic_search_event_hits(
            query=query,
            limit=limit,
            user_id=user_id,
        )

    async def _semantic_search_event_hits(
        self, *, query: str, limit: int, user_id: str | None = None
    ) -> list[VectorSearchHit]:
        host = cast(L1EventEmbeddingHostProtocol, self)
        if (
            not host._vectors_enabled()
            or host._embedding_service is None
            or host._vector_index is None
            or not query.strip()
        ):
            return []
        embedding = await host._embedding_service.embed_text(query)
        if embedding is None:
            return []
        embedding = host._embedding_service.result_for_index(
            embedding,
            text_builder_version=EMBEDDING_TEXT_BUILDER_VERSION,
        )
        try:
            return cast(
                list[VectorSearchHit],
                await host._vector_index.search(
                    embedding=embedding, limit=limit, partition_value=user_id
                ),
            )
        except Exception as exc:
            logger.warning("Failed semantic search over L1 events: %s", exc)
            return []

    async def _fetch_ranked_events(
        self,
        *,
        hits: list[VectorSearchHit],
        session_id: Optional[str],
        user_id: Optional[str],
        event_type: Optional[str],
        source_filters: Optional[List[str]],
        domain_filters: Optional[List[str]],
        limit: int,
        l1_retrieval_scopes: Optional[List[str]] = None,
    ) -> List[Dict[str, Any]]:
        host = cast(L1EventEmbeddingHostProtocol, self)
        if not hits:
            return []
        ranked_chunks = await self._ranked_event_chunks(host, hits)
        if not ranked_chunks.event_id_order:
            return []

        records = await host.event_repository.fetch_events(
            ranked_chunks.event_id_order, session_id=session_id, user_id=user_id,
            event_types=[event_type] if event_type else None, source_filters=source_filters,
            domain_filters=domain_filters, l1_retrieval_scopes=l1_retrieval_scopes,
        )
        return _rank_event_records(host, records, ranked_chunks, limit=limit)

    async def _ranked_event_chunks(
        self,
        host: L1EventEmbeddingHostProtocol,
        hits: list[VectorSearchHit],
    ) -> _RankedEventChunks:
        chunk_rows = await host._fetch_chunk_rows_by_ids([hit.entity_id for hit in hits])
        chunk_by_id = {str(row["chunk_id"]): row for row in chunk_rows}
        ranked = _RankedEventChunks()
        for hit in hits:
            _add_ranked_hit_chunk(ranked, hit=hit, row=chunk_by_id.get(hit.entity_id))
        return ranked


def _add_ranked_hit_chunk(
    ranked: _RankedEventChunks,
    *,
    hit: VectorSearchHit,
    row: EventChunkRecord | None,
) -> None:
    if row is None:
        return
    event_id = str(row["event_id"])
    if event_id not in ranked.chunks_by_event:
        ranked.event_id_order.append(event_id)
        ranked.chunks_by_event[event_id] = []
        ranked.best_distance_by_event[event_id] = hit.distance
    ranked.best_distance_by_event[event_id] = min(
        ranked.best_distance_by_event[event_id], hit.distance
    )
    ranked.chunks_by_event[event_id].append(
        {
            "chunk_id": str(row["chunk_id"]),
            "chunk_index": int(row["chunk_index"]),
            "text": str(row["chunk_text"]),
            "char_start": int(row["char_start"]),
            "char_end": int(row["char_end"]),
            "distance": hit.distance,
        }
    )


def _rank_event_records(
    host: L1EventEmbeddingHostProtocol,
    records: list[MemoryEventRecord],
    ranked_chunks: _RankedEventChunks,
    *,
    limit: int,
) -> List[Dict[str, Any]]:
    events_by_id = {record.event.event_id: host._record_to_dict(record) for record in records}
    ranked: list[Dict[str, Any]] = []
    for event_id in ranked_chunks.event_id_order:
        event = events_by_id.get(event_id)
        if event is None:
            continue
        event["distance"] = ranked_chunks.best_distance_by_event[event_id]
        event["matched_chunks"] = ranked_chunks.chunks_by_event.get(event_id, [])
        ranked.append(event)
        if len(ranked) >= limit:
            break
    return ranked
