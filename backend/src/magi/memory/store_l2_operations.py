"""L2 control-plane operations for the unified memory store."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Literal

from ..core.sqlite import sqlite_connection_async

if TYPE_CHECKING:
    from .l2.entities.catalog import L2EntityCatalog
    from .l2.pipeline.runtime import L2Pipeline
    from .l2.store import L2CognitionStore

class UnifiedMemoryL2OperationsMixin:
    """Coordinate pending projections, failure recovery, and graph writes."""

    l2: L2CognitionStore | None
    l2_pipeline: L2Pipeline | None
    l2_entity_catalog: L2EntityCatalog | None

    async def retry_failed_l2_extractions(
        self, *, limit: int = 100, event_ids: list[str] | None = None
    ) -> dict[str, int]:
        """Resume terminal failures under the same boundary as memory clear."""
        async with self.memory_operation_guard():  # type: ignore[attr-defined]
            if self.l2 is None or self.l2_pipeline is None:
                raise RuntimeError("Memory extraction is unavailable")
            result = await self.l2.retry_failed_projection_jobs(limit=limit, event_ids=event_ids)
            if result["queued_count"]:
                await self.l2_pipeline.flush_pending_projection_jobs()
            return result

    async def set_l2_failure_disposition(
        self, *, action: Literal["ignore", "restore"], selections: list[dict[str, Any]],
    ) -> dict[str, int]:
        """Persist a user disposition under the memory clear boundary."""
        async with self.memory_operation_guard():  # type: ignore[attr-defined]
            if self.l2 is None:
                raise RuntimeError("Memory extraction is unavailable")
            return await self.l2.set_projection_failure_disposition(action=action, selections=selections)

    async def flush_l2_projection_jobs(self) -> int:
        """Claim all pending durable L2 projection jobs for extraction."""
        async with self.memory_operation_guard():  # type: ignore[attr-defined]
            if self.l2_pipeline is None:
                return 0
            return await self.l2_pipeline.flush_pending_projection_jobs()

    async def drain_l2_edge_embeddings(
        self,
        *,
        batch_limit: int = 200,
        max_batches: int = 1000,
    ) -> int:
        """Synchronously embed pending L2 knowledge-graph edges."""
        async with self.memory_operation_guard():  # type: ignore[attr-defined]
            if self.l2_entity_catalog is None or self.l2_entity_catalog.pending_edges is None:
                return 0
            drainer = self.l2_entity_catalog.pending_edges
            total = 0
            normalized_limit = max(1, int(batch_limit))
            for _ in range(max(1, int(max_batches))):
                count = await drainer.drain_once(batch_limit=normalized_limit)
                total += count
                if count < normalized_limit:
                    break
            return total

    async def get_l2_edge_embedding_backlog(self) -> dict[str, int]:
        """Return pending L2 edge embedding counts."""
        if self.l2 is None:
            return {"pending": 0}
        async with sqlite_connection_async(self.l2.db_path) as db:
            async with db.execute("""
                SELECT COUNT(*)
                FROM knowledge_graph
                WHERE embedding_status = 'pending'
                  AND status = 'active'
                """) as cursor:
                row = await cursor.fetchone()
        return {"pending": int(row[0] if row is not None else 0)}

    async def on_session_end(self, session_id: str) -> list[str]:
        """Enqueue touched-entity reconciliation at session end."""
        async with self.memory_operation_guard():  # type: ignore[attr-defined]
            if not session_id or self.l2_pipeline is None:
                return []
            return await self.l2_pipeline.flush_session(session_id)


__all__ = ["UnifiedMemoryL2OperationsMixin"]
