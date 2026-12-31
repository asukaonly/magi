"""Shared embedding write pipeline for memory layers."""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Any

from ...config.embedding_coordination import (
    get_embedding_execution_generation,
    get_embedding_publication_lock,
)
from ..event_contracts import MemoryEvent
from .chunking import ChunkedText
from .egress import EmbeddingRecipient, EvidenceReader
from .embedding_service import EmbeddingProfile, EmbeddingResult, MemoryEmbeddingService
from .embedding_text_builders import build_l1_embedding_text
from .ports import EmbeddingRebuildIdentityChangedError, VectorIndex

logger = logging.getLogger(__name__)


class EmbeddingPipelineIncompleteError(RuntimeError):
    """Raised when a strict rebuild cannot produce every requested vector."""


@dataclass(slots=True)
class EmbeddingPipelineItem:
    """One parent object and its chunk texts ready for vector upsert."""

    parent_id: str
    chunks: list[ChunkedText]
    metadata: dict[str, Any] = field(default_factory=dict)
    payload: Any = None
    source_event_ids: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class _EmbeddingExecutionSnapshot:
    generation: int
    profile_id: str | None = None
    dimension: int | None = None


def partition_embedding_pipeline_items(
    items: list[EmbeddingPipelineItem],
) -> tuple[list[EmbeddingPipelineItem], list[EmbeddingPipelineItem]]:
    """Split items with canonical text from items that cannot be embedded."""
    embeddable: list[EmbeddingPipelineItem] = []
    unembeddable: list[EmbeddingPipelineItem] = []
    for item in items:
        (embeddable if item.chunks else unembeddable).append(item)
    return embeddable, unembeddable


@dataclass(slots=True)
class EmbeddingPipelineResult:
    """Prepared chunks and embeddings for one parent, without a publication claim."""

    parent_id: str
    chunks: list[ChunkedText]
    embeddings: list[EmbeddingResult]
    metadata: dict[str, Any]
    payload: Any
    embedded_at: float
    execution_snapshot: _EmbeddingExecutionSnapshot


@dataclass(slots=True)
class PublishedEmbedding(EmbeddingPipelineResult):
    """The profile stamped on every chunk at index publication."""

    profile: EmbeddingProfile


class MemoryEmbeddingPipeline:
    """Embed prepared chunk texts and persist them through one vector index."""

    def __init__(
        self,
        *,
        embedding_service: MemoryEmbeddingService,
        vector_index: VectorIndex,
        text_builder_version: str,
        evidence_reader: EvidenceReader | None = None,
    ) -> None:
        self._embedding_service = embedding_service
        self._vector_index = vector_index
        self._text_builder_version = text_builder_version
        self._evidence_reader = evidence_reader
        self.policy_skips: set[str] = set()

    async def prepare_items(
        self,
        items: list[EmbeddingPipelineItem],
    ) -> list[EmbeddingPipelineResult]:
        """Compute embeddings without mutating the vector index."""
        self.policy_skips.clear()
        prepared_items, _ = partition_embedding_pipeline_items(items)
        if not prepared_items:
            return []

        execution_snapshot = await self._capture_execution_snapshot()
        texts = [chunk.text for item in prepared_items for chunk in item.chunks]
        remote_storage = self._vector_index.requires_cloud_privacy
        recipient = self._embedding_service.recipient(remote_storage=remote_storage)
        parents = [item for item in prepared_items for _ in item.chunks]

        async def authorize(positions: list[int]) -> list[int]:
            # This runs inside the provider concurrency limiter, after queueing.
            current = EmbeddingRecipient.resolve(
                native=recipient.native, adapter=recipient.adapter, remote_storage=remote_storage,
            )
            if not current.policy.is_local:
                group = {parents[i].parent_id: parents[i] for i in positions}
                await self._check_sources(list(group.values()), current)
            return [i for i in positions if parents[i].parent_id not in self.policy_skips]

        embeddings = await self._embedding_service.embed_for_recipient(
            texts, recipient, authorize=authorize,
        )
        rebuilding = self._vector_index.in_rebuild_session()
        if not embeddings:
            if rebuilding:
                raise EmbeddingPipelineIncompleteError(
                    "Embedding rebuild returned no vectors for prepared items"
                )
            return []
        if rebuilding and len(embeddings) != len(texts):
            raise EmbeddingPipelineIncompleteError(
                "Embedding rebuild returned a mismatched vector count"
            )
        if not await self._execution_snapshot_is_current(execution_snapshot):
            if rebuilding:
                raise EmbeddingRebuildIdentityChangedError(
                    "Embedding identity changed while vectors were being generated"
                )
            logger.info("Discarding memory embeddings generated by an inactive identity")
            return []
        results = self._build_successful_results(
            items=prepared_items,
            embeddings=embeddings,
            embedded_at=time.time(),
            execution_snapshot=execution_snapshot,
        )
        if rebuilding and len(results) + len(self.policy_skips) != len(prepared_items):
            raise EmbeddingPipelineIncompleteError(
                "Embedding rebuild returned incomplete vectors for prepared items"
            )
        return results

    async def _check_sources(
        self, items: list[EmbeddingPipelineItem], recipient: EmbeddingRecipient,
    ) -> None:
        """Require every original before sending even the first chunk of a parent."""
        lineage = {
            item.parent_id: [item.payload.event_id] if isinstance(item.payload, MemoryEvent)
            else list(item.source_event_ids)
            for item in items
        }
        if self._evidence_reader is not None:
            lineage = await self._evidence_reader(list(lineage))
        approved = await recipient.approved_sources(
            self._embedding_service.source_reader, (key for group in lineage.values() for key in group),
        )
        for item in items:
            evidence = lineage.get(item.parent_id)
            if not evidence or any(key not in approved for key in evidence):
                self.policy_skips.add(item.parent_id)
                continue
            if isinstance(item.payload, MemoryEvent):
                stored = approved[item.payload.event_id]
                if (
                    not recipient.allows_source(item.payload)
                    or build_l1_embedding_text(stored) != build_l1_embedding_text(item.payload)
                ):
                    self.policy_skips.add(item.parent_id)
                    continue
            if not all(recipient.allows_text(chunk.text) for chunk in item.chunks):
                self.policy_skips.add(item.parent_id)

    def _for_index(self, result: EmbeddingPipelineResult) -> PublishedEmbedding:
        profiles = [
            self._embedding_service.profile_from_result(embedding, text_builder_version=self._text_builder_version)
            for embedding in result.embeddings
        ]
        profile = profiles[0]
        if any(other.profile_id != profile.profile_id or other.dimension != profile.dimension for other in profiles):
            raise EmbeddingPipelineIncompleteError("Chunks of one parent require the same embedding profile")
        return PublishedEmbedding(
            parent_id=result.parent_id, chunks=result.chunks,
            embeddings=[embedding.with_profile(profile) for embedding in result.embeddings],
            metadata=result.metadata, payload=result.payload, embedded_at=result.embedded_at,
            execution_snapshot=result.execution_snapshot, profile=profile,
        )

    async def persist_results(
        self,
        results: list[EmbeddingPipelineResult],
    ) -> list[PublishedEmbedding]:
        """Persist previously computed results through the vector index."""
        if not results:
            return []
        async with get_embedding_publication_lock():
            snapshot = results[0].execution_snapshot
            if (
                any(result.execution_snapshot != snapshot for result in results)
                or not await self._execution_snapshot_is_current(snapshot)
            ):
                if self._vector_index.in_rebuild_session():
                    raise EmbeddingRebuildIdentityChangedError(
                        "Embedding identity changed before vector publication"
                    )
                logger.info("Discarding prepared memory embeddings from an inactive identity")
                return []
            indexed_results = [self._for_index(result) for result in results]
            try:
                await self._vector_index.upsert_many(self._batch_vector_items(indexed_results))
            except EmbeddingRebuildIdentityChangedError:
                raise
            except Exception as exc:
                if self._vector_index.in_rebuild_session():
                    raise
                # Remote indexes can already have journaled the entire operation.
                logger.warning("Vector batch publication failed: %s", type(exc).__name__)
                return []
            return indexed_results

    def _build_successful_results(
        self,
        *,
        items: list[EmbeddingPipelineItem],
        embeddings: list[EmbeddingResult | None],
        embedded_at: float,
        execution_snapshot: _EmbeddingExecutionSnapshot,
    ) -> list[EmbeddingPipelineResult]:
        results: list[EmbeddingPipelineResult] = []
        embedding_index = 0
        for item in items:
            chunk_embeddings = embeddings[embedding_index : embedding_index + len(item.chunks)]
            embedding_index += len(item.chunks)
            typed_embeddings = self._typed_chunk_embeddings(item, chunk_embeddings)
            if typed_embeddings is None:
                continue
            results.append(
                EmbeddingPipelineResult(
                    parent_id=item.parent_id,
                    chunks=item.chunks,
                    embeddings=typed_embeddings,
                    metadata=dict(item.metadata),
                    payload=item.payload,
                    embedded_at=embedded_at,
                    execution_snapshot=execution_snapshot,
                )
            )
        return results

    def _typed_chunk_embeddings(
        self,
        item: EmbeddingPipelineItem,
        chunk_embeddings: list[EmbeddingResult | None],
    ) -> list[EmbeddingResult] | None:
        if len(chunk_embeddings) != len(item.chunks):
            return None
        typed_embeddings: list[EmbeddingResult] = []
        for embedding in chunk_embeddings:
            if embedding is None:
                return None
            typed_embeddings.append(embedding)
        return typed_embeddings

    def _batch_vector_items(
        self,
        results: list[PublishedEmbedding],
    ) -> list[dict[str, Any]]:
        vector_items: list[dict[str, Any]] = []
        for result in results:
            for chunk, embedding in zip(result.chunks, result.embeddings, strict=True):
                metadata = dict(result.metadata)
                metadata.setdefault("chunk_index", chunk.chunk_index)
                vector_items.append(
                    {
                        "entity_id": self._vector_entity_id(result.parent_id, chunk),
                        "embedding": embedding,
                        "metadata": metadata,
                    }
                )
        return vector_items

    def _vector_entity_id(self, parent_id: str, chunk: ChunkedText) -> str:
        if chunk.chunk_id == parent_id or "::" in chunk.chunk_id:
            return chunk.chunk_id
        return f"{parent_id}::{chunk.chunk_id}"

    async def _capture_execution_snapshot(self) -> _EmbeddingExecutionSnapshot:
        generation = get_embedding_execution_generation()
        profile = await self._embedding_service.get_active_profile(text_builder_version=self._text_builder_version)
        if profile is None:
            return _EmbeddingExecutionSnapshot(generation)
        return _EmbeddingExecutionSnapshot(generation, profile.profile_id, profile.dimension)

    async def _execution_snapshot_is_current(self, snapshot: _EmbeddingExecutionSnapshot) -> bool:
        if snapshot.generation != get_embedding_execution_generation():
            return False
        current = await self._capture_execution_snapshot()
        return current == snapshot and snapshot.generation == get_embedding_execution_generation()


async def verify_active_rebuild_profile(
    *,
    embedding_service: MemoryEmbeddingService,
    vector_index: VectorIndex,
    text_builder_version: str,
) -> None:
    """Compare the current service identity with the just-written rebuild."""
    profile = await embedding_service.get_active_profile(text_builder_version=text_builder_version)
    vector_index.verify_rebuild_target(
        model_key=profile.profile_id if profile else None,
        dimension=profile.dimension if profile else None,
    )


__all__ = [
    "EmbeddingPipelineItem",
    "EmbeddingPipelineIncompleteError",
    "EmbeddingPipelineResult",
    "PublishedEmbedding",
    "MemoryEmbeddingPipeline",
    "partition_embedding_pipeline_items",
    "verify_active_rebuild_profile",
]
