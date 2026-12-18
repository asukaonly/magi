"""Embedding and vector-search helpers for the L2 entity catalog."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Optional, Protocol, cast

import aiosqlite

from .....config.embedding_coordination import get_embedding_execution_generation
from .....config.models import EmbeddingBackend, EmbeddingMode
from .....core.sqlite import sqlite_connection_async
from ....embedding.chunking import ChunkedText
from ....embedding.embedding_pipeline import (
    EmbeddingPipelineItem,
    MemoryEmbeddingPipeline,
    verify_active_rebuild_profile,
)
from ....embedding.embedding_service import EmbeddingProfile, MemoryEmbeddingService
from ....embedding.embedding_text_builders import build_l2_entity_embedding_text
from ....embedding.ports import VectorIndex, VectorSearchHit
from ....embedding.scoped_search import ScopedParents, search_scoped_vectors
from ....embedding.sqlite_visibility import sqlite_entity_visibility
from ....embedding.usage import embedding_usage
from ...embedding_evidence import entity_evidence
from .pending_embeddings import PendingEntityEmbeddings
from .query_encoding import encode_entity_query

logger = logging.getLogger("magi.memory.l2.entities.catalog")

EMBEDDING_TEXT_BUILDER_VERSION = "l2_entity_v1"
EMBEDDING_STATUS_READY = "ready"
EMBEDDING_STATUS_DISABLED = "disabled"


@dataclass(frozen=True, slots=True)
class _EntityEmbeddingSnapshot:
    entity_id: str
    canonical_name: str
    entity_type: str
    aliases: tuple[str, ...]
    text: str
    revision: bytes | float
    embedding_status: str
    embedding_profile_id: str | None
    last_embedded_at: float | None


class _EntityCatalogEmbeddingHostProtocol(Protocol):
    db_path: str
    pending_embeddings: PendingEntityEmbeddings
    _embedding_service: MemoryEmbeddingService | None
    _memory_config_getter: Callable[[], Any] | None
    _default_vector_enabled: bool
    _vector_index: VectorIndex | None

    async def initialize(self) -> None: ...

    async def _list_entities(
        self,
        *,
        limit: int,
        offset: int = 0,
        entity_type: Optional[str] = None,
        entity_ids: list[str] | None = None,
        order_by_recency: bool = False,
    ) -> list[dict[str, Any]]: ...


class L2EntityCatalogEmbeddingMixin:
    """Embedding maintenance and semantic search behavior for entity catalogs."""

    async def rebuild_embeddings(
        self,
        *,
        batch_size: int = 100,
        progress_callback: Callable[[int], Awaitable[None]] | None = None,
    ) -> int:
        """Rebuild all L2 entity vectors from canonical catalog rows."""
        host = self._embedding_host()
        await host.initialize()
        normalized_batch_size = max(1, int(batch_size))
        if (
            not self._vectors_enabled()
            or host._embedding_service is None
            or host._vector_index is None
        ):
            return 0

        processed = 0
        last_rowid = 0
        async with host._vector_index.rebuild_session():
            async with sqlite_connection_async(host.db_path) as db:
                async with db.execute(
                    "SELECT COALESCE(MAX(rowid), 0) FROM entity_catalog"
                ) as cursor:
                    high_water_row = await cursor.fetchone()
            high_water_rowid = int(high_water_row[0] or 0) if high_water_row else 0
            while last_rowid < high_water_rowid:
                async with sqlite_connection_async(host.db_path) as db:
                    db.row_factory = aiosqlite.Row
                    async with db.execute(
                        """
                        SELECT rowid AS rebuild_rowid, entity_id
                        FROM entity_catalog
                        WHERE rowid > ? AND rowid <= ?
                        ORDER BY rowid ASC
                        LIMIT ?
                        """,
                        (last_rowid, high_water_rowid, normalized_batch_size),
                    ) as cursor:
                        rows = await cursor.fetchall()
                if not rows:
                    break
                entity_ids = [str(row["entity_id"]) for row in rows]
                last_rowid = int(rows[-1]["rebuild_rowid"])
                await self._embed_entities_if_current(entity_ids)
                processed += len(entity_ids)
                if progress_callback is not None:
                    await progress_callback(processed)
            await host._vector_index.prune_orphans(
                valid_entity_ids=sqlite_entity_visibility(host.db_path, "SELECT entity_id FROM entity_catalog"),
                mutation_guard_factory=self._entity_vector_write_lock,
            )
            await verify_active_rebuild_profile(
                embedding_service=host._embedding_service,
                vector_index=host._vector_index,
                text_builder_version=EMBEDDING_TEXT_BUILDER_VERSION,
            )
        return processed

    def _vectors_enabled(self) -> bool:
        host = self._embedding_host()
        if host._embedding_service is None:
            return False
        config = self._current_memory_config()
        if config is None:
            return host._memory_config_getter is None and host._default_vector_enabled
        if not hasattr(config, "embedding"):
            return False
        return bool(
            getattr(config.embedding, "mode", None) != EmbeddingMode.OFF
            and config.embedding.backend == EmbeddingBackend.SQLITE_VEC
            and config.l2.enabled
            and config.l2.vectors_enabled
        )

    def _current_memory_config(self) -> Any:
        host = self._embedding_host()
        if host._memory_config_getter is None:
            return None
        try:
            return host._memory_config_getter()
        except Exception:
            return None

    async def _active_input_profile_id(self) -> str | None:
        service = self._embedding_host()._embedding_service
        if not self._vectors_enabled() or not isinstance(service, MemoryEmbeddingService):
            return None
        try:
            profile = await service.get_active_profile(text_builder_version=EMBEDDING_TEXT_BUILDER_VERSION)
            return profile.profile_id if profile else None
        except Exception as exc:
            logger.warning("Entity index profile unavailable: %s", type(exc).__name__)
            return None

    async def _publish_pending_entities(self, entity_ids: list[str]) -> int:
        return await self._embed_entities_if_current(entity_ids, pending_only=True)

    async def _maybe_embed_entity(self, entity_id: str) -> bool:
        try:
            return await self._embed_entity_if_current(entity_id)
        except Exception as exc:
            logger.debug("Failed to embed L2 entity: %s", type(exc).__name__)
            return False

    async def _embed_entity_if_current(self, entity_id: str) -> bool:
        return await self._embed_entities_if_current([entity_id]) > 0

    async def _embed_entities_if_current(self, entity_ids: list[str], *, pending_only: bool = False) -> int:
        host = self._embedding_host()
        if not self._vectors_enabled():
            return 0
        vector_index = host._vector_index
        if host._embedding_service is None or vector_index is None:
            return 0
        snapshots = [
            snapshot
            for entity_id in dict.fromkeys(entity_ids)
            if (snapshot := await self._load_entity_embedding_snapshot(entity_id)) is not None
            and (not pending_only or snapshot.embedding_status == "pending")
            and snapshot.text
        ]
        if not snapshots:
            return 0
        expected = {snapshot.entity_id: snapshot for snapshot in snapshots}

        async def evidence(ids: list[str]) -> dict[str, list[str]]:
            lineage = await entity_evidence(host.db_path, ids)
            return {
                key: refs for key, refs in lineage.items()
                if await self._entity_snapshot_matches(expected[key])
            }

        pipeline = MemoryEmbeddingPipeline(
            embedding_service=host._embedding_service,
            vector_index=vector_index,
            text_builder_version=EMBEDDING_TEXT_BUILDER_VERSION,
            evidence_reader=evidence,
        )
        generation = get_embedding_execution_generation()
        with embedding_usage("entity_index"):
            results = await pipeline.prepare_items(
                [
                    EmbeddingPipelineItem(
                        parent_id=snapshot.entity_id,
                        chunks=[
                            ChunkedText(
                                chunk_id=snapshot.entity_id,
                                text=snapshot.text,
                                chunk_index=0,
                                char_start=0,
                                char_end=len(snapshot.text),
                                token_estimate=max(1, len(snapshot.text) // 4),
                            )
                        ],
                        metadata={"kind": "entity"},
                        payload=snapshot,
                    )
                    for snapshot in snapshots
                ]
            )
        if not self._vectors_enabled() or generation != get_embedding_execution_generation():
            return 0
        if pipeline.policy_skips:
            async with self._entity_vector_write_lock():
                for snapshot in snapshots:
                    if snapshot.entity_id not in pipeline.policy_skips:
                        continue
                    if not await self._entity_snapshot_matches(snapshot):
                        continue
                    # A failed deletion must remain recoverable on the next drain.
                    await vector_index.delete_entity(entity_id=snapshot.entity_id)
                    await self._update_entity_embedding_state(
                        snapshot=snapshot, status="skipped", profile_id=None, embedded_at=None,
                        input_profile_id=None, generation=generation,
                    )
        if not results:
            return 0
        async with self._entity_vector_write_lock():
            current_results = [
                result
                for result in results
                if isinstance(result.payload, _EntityEmbeddingSnapshot)
                and await self._entity_snapshot_matches(result.payload)
            ]
            if not current_results:
                return 0
            persisted = await pipeline.persist_results(current_results)
            if not persisted:
                return 0
            updated = 0
            for result in persisted:
                snapshot = result.payload
                if not isinstance(snapshot, _EntityEmbeddingSnapshot):
                    continue
                if not await self._entity_snapshot_matches(snapshot):
                    await vector_index.delete_embedding(
                        entity_id=result.parent_id,
                        embedding=result.embeddings[0],
                    )
                    continue
                profile = self._profile_from_embedding_result(result.embeddings[0])
                if await self._update_entity_embedding_state(
                    snapshot=snapshot,
                    status=EMBEDDING_STATUS_READY,
                    profile_id=profile.profile_id,
                    embedded_at=result.embedded_at,
                    input_profile_id=result.execution_snapshot.profile_id,
                    generation=generation,
                ):
                    updated += 1
                else:
                    await vector_index.delete_embedding(
                        entity_id=result.parent_id,
                        embedding=result.embeddings[0],
                    )
            return updated

    async def _load_entity_embedding_snapshot(
        self,
        entity_id: str,
    ) -> _EntityEmbeddingSnapshot | None:
        host = self._embedding_host()
        async with sqlite_connection_async(host.db_path) as db:
            db.row_factory = aiosqlite.Row
            return await self._load_entity_embedding_snapshot_on_connection(db, entity_id)

    async def _load_entity_embedding_snapshot_on_connection(
        self,
        db: aiosqlite.Connection,
        entity_id: str,
    ) -> _EntityEmbeddingSnapshot | None:
        async with db.execute(
            """
            SELECT entity_id, canonical_name, entity_type, embedding_revision, updated_at,
                   embedding_status, embedding_profile_id, last_embedded_at
            FROM entity_catalog
            WHERE entity_id = ?
            """,
            (entity_id,),
        ) as cursor:
            entity = await cursor.fetchone()
        if entity is None:
            return None
        async with db.execute(
            """
            SELECT alias_text
            FROM entity_aliases
            WHERE entity_id = ?
            ORDER BY normalized_alias ASC
            """,
            (entity_id,),
        ) as cursor:
            alias_rows = await cursor.fetchall()
        aliases = tuple(str(row["alias_text"]) for row in alias_rows)
        canonical_name = str(entity["canonical_name"] or "")
        entity_type = str(entity["entity_type"] or "")
        text = build_l2_entity_embedding_text(
            canonical_name=canonical_name,
            entity_type=entity_type,
            aliases=list(aliases),
        )
        return _EntityEmbeddingSnapshot(
            entity_id=str(entity["entity_id"]),
            canonical_name=canonical_name,
            entity_type=entity_type,
            aliases=aliases,
            text=str(text),
            # Pending rows have a content revision, independent of mention timestamps.
            # Rebuilds of disabled or ready records must still fence source updates.
            revision=entity["embedding_revision"] or float(entity["updated_at"]),
            embedding_status=str(entity["embedding_status"] or EMBEDDING_STATUS_DISABLED),
            embedding_profile_id=(
                str(entity["embedding_profile_id"])
                if entity["embedding_profile_id"] is not None
                else None
            ),
            last_embedded_at=(
                float(entity["last_embedded_at"])
                if entity["last_embedded_at"] is not None
                else None
            ),
        )

    async def _entity_snapshot_matches(self, snapshot: _EntityEmbeddingSnapshot) -> bool:
        current = await self._load_entity_embedding_snapshot(snapshot.entity_id)
        return current == snapshot

    def _entity_vector_write_lock(self) -> AbstractAsyncContextManager[None]:
        index = self._embedding_host()._vector_index
        if index is None:
            raise RuntimeError("L2 entity vector index is unavailable")
        return index.source_write_guard()

    def _profile_from_embedding_result(self, result: Any) -> EmbeddingProfile:
        host = self._embedding_host()
        getter = getattr(host._embedding_service, "profile_from_result", None)
        if callable(getter):
            profile = getter(result, text_builder_version=EMBEDDING_TEXT_BUILDER_VERSION)
            return cast(EmbeddingProfile, profile)
        return EmbeddingProfile.build(
            provider_name="unknown",
            model_name=result.model_name,
            dimension=result.dimension,
            text_builder_version=EMBEDDING_TEXT_BUILDER_VERSION,
        )

    async def _update_entity_embedding_state(
        self,
        *,
        snapshot: _EntityEmbeddingSnapshot,
        status: str,
        profile_id: str | None,
        embedded_at: float | None,
        input_profile_id: str | None,
        generation: int,
    ) -> bool:
        host = self._embedding_host()
        async with sqlite_connection_async(host.db_path) as db:
            db.row_factory = aiosqlite.Row
            await db.execute("BEGIN IMMEDIATE")
            try:
                current = await self._load_entity_embedding_snapshot_on_connection(
                    db,
                    snapshot.entity_id,
                )
                if current != snapshot or generation != get_embedding_execution_generation():
                    await db.rollback()
                    return False
                cursor = await db.execute(
                    """
                    UPDATE entity_catalog
                    SET embedding_status = ?, embedding_profile_id = ?,
                        last_embedded_at = ?, embedding_input_profile_id = ?, embedding_revision = NULL
                    WHERE entity_id = ?
                    """,
                    (status, profile_id, embedded_at, input_profile_id, snapshot.entity_id),
                )
                await db.commit()
                return int(cursor.rowcount) == 1
            except BaseException:
                await asyncio.shield(db.rollback())
                raise

    async def search_entities_semantic(
        self,
        query_text: str,
        *,
        limit: int = 10,
    ) -> list[dict[str, Any]]:
        """Search entities using vector similarity. Returns [] if vectors are disabled."""
        host = self._embedding_host()
        if (
            not self._vectors_enabled()
            or host._embedding_service is None
            or host._vector_index is None
        ):
            return []
        query_text = query_text.strip()
        if not query_text:
            return []
        try:
            # Only an empty catalog can rule out all semantic candidates.
            # Pending entities must still have the opportunity to catch up.
            async with sqlite_connection_async(host.db_path) as db:
                async with db.execute("SELECT 1 FROM entity_catalog LIMIT 1") as cursor:
                    if await cursor.fetchone() is None:
                        return []
            generation = get_embedding_execution_generation()
            embedding = await encode_entity_query(
                host._embedding_service, query_text, text_builder_version=EMBEDDING_TEXT_BUILDER_VERSION,
            )
            if embedding is None:
                return []
            embedding = host._embedding_service.result_for_index(
                embedding,
                text_builder_version=EMBEDDING_TEXT_BUILDER_VERSION,
            )
            profile_id = embedding.index_identity
            if not profile_id:
                return []
            try:
                caught_up = await host.pending_embeddings.catch_up()
            except Exception as exc:
                logger.warning("Entity index catch-up failed: %s", type(exc).__name__)
                caught_up = False
            if not caught_up:
                logger.warning("Entity semantic search has pending vectors; using current rows only")
            if generation != get_embedding_execution_generation() or not self._vectors_enabled():
                return []
            async with self._entity_vector_write_lock():
                hits = await host._vector_index.search(embedding=embedding, limit=limit)
                entities = await self._ready_entities(hits, profile_id)
                if len(entities) < len(hits):
                    # A pending or withdrawn vector must not consume a top-k slot.
                    hits = await search_scoped_vectors(
                        host._vector_index, embedding=embedding, limit=limit,
                        parents=ScopedParents(self._ready_pages(profile_id)),
                    )
                    entities = await self._ready_entities(hits, profile_id)
            if generation != get_embedding_execution_generation():
                return []
            return entities[:limit]
        except Exception as exc:
            logger.debug("L2 entity semantic search failed: %s", type(exc).__name__)
            return []

    async def _ready_pages(self, profile_id: str) -> AsyncIterator[dict[str, str]]:
        after = ""
        while True:
            async with sqlite_connection_async(self._embedding_host().db_path) as db:
                async with db.execute(
                    """SELECT entity_id FROM entity_catalog
                       WHERE embedding_status='ready' AND embedding_profile_id=? AND entity_id>?
                       ORDER BY entity_id LIMIT 2048""", (profile_id, after),
                ) as cursor:
                    ids = [str(row[0]) for row in await cursor.fetchall()]
            if not ids:
                return
            yield {key: key for key in ids}
            after = ids[-1]

    async def _ready_entities(self, hits: list[VectorSearchHit], profile_id: str) -> list[dict[str, Any]]:
        if not hits:
            return []
        distances = {hit.entity_id: hit.distance for hit in hits}
        rows = await self._embedding_host()._list_entities(limit=len(hits), entity_ids=list(distances))
        entities = [
            dict(row, distance=distances[row["entity_id"]]) for row in rows
            if row["embedding_status"] == EMBEDDING_STATUS_READY
            and row["embedding_profile_id"] == profile_id
            and row["entity_id"] in distances
        ]
        return sorted(entities, key=lambda item: item["distance"])

    def _embedding_host(self) -> _EntityCatalogEmbeddingHostProtocol:
        return cast(_EntityCatalogEmbeddingHostProtocol, self)


__all__ = [
    "EMBEDDING_STATUS_DISABLED",
    "EMBEDDING_STATUS_READY",
    "EMBEDDING_TEXT_BUILDER_VERSION",
    "L2EntityCatalogEmbeddingMixin",
]
