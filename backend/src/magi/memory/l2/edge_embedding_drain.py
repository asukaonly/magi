"""Dedicated drain that embeds pending L2 knowledge-graph edges (#86)."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass

import aiosqlite

from ...core.sqlite import sqlite_connection_async
from ..embedding.chunking import ChunkedText
from ..embedding.embedding_service import MemoryEmbeddingService
from ..embedding.ports import EmbeddingRebuildIdentityChangedError, VectorIndex
from ..embedding.sqlite_visibility import sqlite_entity_visibility
from ..embedding.embedding_pipeline import EmbeddingPipelineItem, MemoryEmbeddingPipeline, verify_active_rebuild_profile
from ..embedding.embedding_text_builders import (
    L2_EDGE_EMBEDDING_TEXT_BUILDER_VERSION,
    build_l2_edge_embedding_text,
)
from .embedding_evidence import edge_evidence

_MAX_SQL_IN_PARAMS = 900
_EDGE_SELECT = """
    SELECT kg.rowid AS edge_rowid, kg.triple_id, kg.subject_id, kg.predicate, kg.object_id,
           kg.evidence_text, kg.natural_summary, kg.status, kg.updated_at,
           kg.embedding_status, kg.embedding_profile_id, kg.last_embedded_at,
           sc.canonical_name AS subject_name, oc.canonical_name AS object_name
    FROM knowledge_graph kg
    LEFT JOIN entity_catalog sc ON sc.entity_id = kg.subject_id
    LEFT JOIN entity_catalog oc ON oc.entity_id = kg.object_id
"""


@dataclass(frozen=True, slots=True)
class _EdgeEmbeddingSnapshot:
    triple_id: str
    subject_id: str
    predicate: str
    object_id: str
    evidence_text: str | None
    natural_summary: str | None
    subject_name: str | None
    object_name: str | None
    text: str
    status: str
    updated_at: float
    embedding_status: str
    embedding_profile_id: str | None
    last_embedded_at: float | None


class EdgeEmbeddingDrainer:
    """Embed pending active graph edges after verifying their latest source state."""

    def __init__(
        self,
        *,
        db_path: str,
        embedding_service: MemoryEmbeddingService,
        edge_vector_index: VectorIndex,
        enabled: Callable[[], bool],
    ) -> None:
        self._db_path = db_path
        self._enabled = enabled
        self._embedding_service = embedding_service
        self._edge_vector_index = edge_vector_index

    async def drain_once(self, *, batch_limit: int = 200) -> int:
        """Embed one batch of pending edges. Returns the number of edges embedded."""
        if not self._enabled():
            return 0
        rows = await self._fetch_pending_edges(batch_limit=batch_limit)
        return await self._embed_rows_if_current(rows)

    async def rebuild_embeddings(
        self,
        *,
        batch_size: int = 100,
        progress_callback: Callable[[int], Awaitable[None]] | None = None,
    ) -> int:
        """Process the active edges present at the start of the rebuild."""
        if not self._enabled():
            return 0
        processed = last_rowid = 0
        async with self._edge_vector_index.rebuild_session():
            async with sqlite_connection_async(self._db_path) as db:
                [row] = await db.execute_fetchall(
                    "SELECT COALESCE(MAX(rowid), 0) FROM knowledge_graph WHERE status = 'active'"
                )
            high_water = int(row[0])
            while last_rowid < high_water:
                async with sqlite_connection_async(self._db_path) as db:
                    db.row_factory = aiosqlite.Row
                    rows = list(await db.execute_fetchall(
                        _EDGE_SELECT + " WHERE kg.status = 'active' AND kg.rowid > ? AND kg.rowid <= ?"
                        " ORDER BY kg.rowid ASC LIMIT ?",
                        (last_rowid, high_water, max(1, batch_size)),
                    ))
                if not rows:
                    break
                last_rowid = int(rows[-1]["edge_rowid"])
                self._check_rebuild_policy()
                await self._embed_rows_if_current(rows)
                processed += len(rows)
                if progress_callback is not None:
                    await progress_callback(processed)
            self._check_rebuild_policy()
            await self._edge_vector_index.prune_orphans(
                valid_entity_ids=sqlite_entity_visibility(
                    self._db_path, "SELECT triple_id AS entity_id FROM knowledge_graph WHERE status = 'active'",
                ),
                mutation_guard_factory=self._edge_vector_index.source_write_guard,
            )
            await verify_active_rebuild_profile(
                embedding_service=self._embedding_service,
                vector_index=self._edge_vector_index,
                text_builder_version=L2_EDGE_EMBEDDING_TEXT_BUILDER_VERSION,
            )
        return processed

    def _check_rebuild_policy(self) -> None:
        if not self._enabled():
            raise EmbeddingRebuildIdentityChangedError("L2 vector indexing disabled during rebuild")

    async def _embed_rows_if_current(self, rows: list[aiosqlite.Row]) -> int:
        """Embed source rows that still match their canonical database state."""

        items = self._build_pipeline_items(rows)
        if not items:
            return 0

        return await self._upsert_pending_edges(items)

    async def _fetch_pending_edges(self, *, batch_limit: int) -> list[aiosqlite.Row]:
        async with sqlite_connection_async(self._db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                _EDGE_SELECT + " WHERE kg.embedding_status = 'pending' AND kg.status = 'active' "
                "ORDER BY kg.updated_at DESC LIMIT ?",
                (batch_limit,),
            ) as cur:
                return list(await cur.fetchall())

    def _build_pipeline_items(self, rows: list[aiosqlite.Row]) -> list[EmbeddingPipelineItem]:
        items: list[EmbeddingPipelineItem] = []
        for row in rows:
            snapshot = self._snapshot_for_row(row)
            if not snapshot.text.strip():
                continue
            items.append(
                EmbeddingPipelineItem(
                    parent_id=snapshot.triple_id,
                    chunks=[
                        ChunkedText(
                            chunk_id=snapshot.triple_id,
                            text=snapshot.text,
                            chunk_index=0,
                            char_start=0,
                            char_end=len(snapshot.text),
                            token_estimate=max(1, len(snapshot.text) // 4),
                        )
                    ],
                    metadata={"kind": "edge"},
                    payload=snapshot,
                )
            )
        return items

    @staticmethod
    def _snapshot_for_row(row: aiosqlite.Row) -> _EdgeEmbeddingSnapshot:
        subject_id = str(row["subject_id"])
        predicate = str(row["predicate"])
        object_id = str(row["object_id"])
        evidence_text = row["evidence_text"]
        natural_summary = row["natural_summary"]
        subject_name = row["subject_name"]
        object_name = row["object_name"]
        text = build_l2_edge_embedding_text(
            subject_id=subject_id,
            predicate=predicate,
            object_id=object_id,
            evidence_text=evidence_text,
            natural_summary=natural_summary,
            subject_name=subject_name,
            object_name=object_name,
        )
        return _EdgeEmbeddingSnapshot(
            triple_id=str(row["triple_id"]),
            subject_id=subject_id,
            predicate=predicate,
            object_id=object_id,
            evidence_text=(str(evidence_text) if evidence_text is not None else None),
            natural_summary=(str(natural_summary) if natural_summary is not None else None),
            subject_name=(str(subject_name) if subject_name is not None else None),
            object_name=(str(object_name) if object_name is not None else None),
            text=str(text),
            status=str(row["status"]),
            updated_at=float(row["updated_at"]),
            embedding_status=str(row["embedding_status"] or "pending"),
            embedding_profile_id=(
                str(row["embedding_profile_id"])
                if row["embedding_profile_id"] is not None
                else None
            ),
            last_embedded_at=(
                float(row["last_embedded_at"]) if row["last_embedded_at"] is not None else None
            ),
        )

    async def _upsert_pending_edges(self, items: list[EmbeddingPipelineItem]) -> int:
        expected = {item.parent_id: item.payload for item in items}

        async def evidence(ids: list[str]) -> dict[str, list[str]]:
            lineage = await edge_evidence(self._db_path, ids)
            current = await self._load_edge_snapshots(ids)
            return {key: refs for key, refs in lineage.items() if current.get(key) == expected[key]}

        pipeline = MemoryEmbeddingPipeline(
            embedding_service=self._embedding_service,
            vector_index=self._edge_vector_index,
            text_builder_version=L2_EDGE_EMBEDDING_TEXT_BUILDER_VERSION,
            evidence_reader=evidence,
        )

        results = await pipeline.prepare_items(items)
        async with self._edge_vector_index.source_write_guard():
            if self._edge_vector_index.in_rebuild_session():
                self._check_rebuild_policy()
            elif not self._enabled():
                return 0
            if pipeline.policy_skips:
                skipped = await self._mark_edges_embedded(
                    [(item.payload, None, None) for item in items if item.parent_id in pipeline.policy_skips],
                    status="skipped",
                )
                for key in skipped:
                    await self._edge_vector_index.delete_entity(entity_id=key)
            if not results:
                return 0
            current = await self._load_edge_snapshots([str(result.parent_id) for result in results])
            current_results = [
                result
                for result in results
                if isinstance(result.payload, _EdgeEmbeddingSnapshot)
                and current.get(result.parent_id) == result.payload
            ]
            persisted = await pipeline.persist_results(current_results)
            state_updates: list[tuple[_EdgeEmbeddingSnapshot, str | None, float | None]] = [
                (result.payload, result.profile.profile_id, result.embedded_at) for result in persisted
            ]
            if not state_updates:
                return 0
            updated_ids = await self._mark_edges_embedded(state_updates)
            for result in persisted:
                if result.parent_id in updated_ids:
                    continue
                await self._edge_vector_index.delete_embedding(
                    entity_id=result.parent_id,
                    embedding=result.embeddings[0],
                )
            return len(updated_ids)

    async def _mark_edges_embedded(
        self,
        state_updates: list[tuple[_EdgeEmbeddingSnapshot, str | None, float | None]],
        *, status: str = "ready",
    ) -> set[str]:
        updated_ids: set[str] = set()
        async with sqlite_connection_async(self._db_path) as db:
            for snapshot, profile_id, embedded_at in state_updates:
                cursor = await db.execute(
                    """
                    UPDATE knowledge_graph
                    SET embedding_status = ?, embedding_profile_id = ?, last_embedded_at = ?
                    WHERE triple_id = ?
                      AND subject_id = ?
                      AND predicate = ?
                      AND object_id = ?
                      AND evidence_text IS ?
                      AND natural_summary IS ?
                      AND status = ?
                      AND updated_at = ?
                      AND COALESCE(embedding_status, 'pending') = ?
                      AND embedding_profile_id IS ?
                      AND last_embedded_at IS ?
                      AND (SELECT canonical_name FROM entity_catalog WHERE entity_id = subject_id)
                          IS ?
                      AND (SELECT canonical_name FROM entity_catalog WHERE entity_id = object_id)
                          IS ?
                    """,
                    (
                        status,
                        profile_id,
                        embedded_at,
                        snapshot.triple_id,
                        snapshot.subject_id,
                        snapshot.predicate,
                        snapshot.object_id,
                        snapshot.evidence_text,
                        snapshot.natural_summary,
                        snapshot.status,
                        snapshot.updated_at,
                        snapshot.embedding_status,
                        snapshot.embedding_profile_id,
                        snapshot.last_embedded_at,
                        snapshot.subject_name,
                        snapshot.object_name,
                    ),
                )
                if int(cursor.rowcount) == 1:
                    updated_ids.add(snapshot.triple_id)
            await db.commit()
        return updated_ids

    async def _load_edge_snapshots(
        self,
        triple_ids: list[str],
    ) -> dict[str, _EdgeEmbeddingSnapshot]:
        if not triple_ids:
            return {}
        rows: list[aiosqlite.Row] = []
        async with sqlite_connection_async(self._db_path) as db:
            db.row_factory = aiosqlite.Row
            for start in range(0, len(triple_ids), _MAX_SQL_IN_PARAMS):
                chunk = triple_ids[start : start + _MAX_SQL_IN_PARAMS]
                placeholders = ", ".join("?" for _ in chunk)
                async with db.execute(
                    _EDGE_SELECT + f" WHERE kg.triple_id IN ({placeholders})",
                    tuple(chunk),
                ) as cursor:
                    rows.extend(await cursor.fetchall())
        snapshots = [self._snapshot_for_row(row) for row in rows]
        return {snapshot.triple_id: snapshot for snapshot in snapshots}
