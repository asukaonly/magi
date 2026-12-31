"""Mixin: monitoring / statistics helpers for UnifiedMemoryStore."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from contextlib import AbstractAsyncContextManager

    from .l0.working_memory import L0WorkingMemoryStore
    from .l1.event_store import L1EventStore
    from .l2.pipeline.runtime import L2Pipeline
    from .l2.store import L2CognitionStore
    from .l3.summary_store import L3SummaryStore
    from .l4.procedural_memory import L4ProceduralMemoryStore


class MonitoringMixin:
    """Read diagnostics from the configured stores and their own workers."""

    l0: L0WorkingMemoryStore | None
    l1: L1EventStore | None
    l2: L2CognitionStore | None
    l2_pipeline: L2Pipeline | None
    l3: L3SummaryStore | None
    l4: L4ProceduralMemoryStore | None

    if TYPE_CHECKING:
        def memory_operation_guard(self) -> AbstractAsyncContextManager[None]: ...

    async def get_runtime_metrics(self) -> dict[str, Any]:
        """Assemble queue diagnostics from layer-owned reads and live workers."""
        async with self.memory_operation_guard():
            backlog = await self.get_l2_projection_backlog()
            l2_pending = int(backlog.get("pending", 0)) + int(backlog.get("claimed", 0))
            layers = {}
            for name, store in (("l1", self.l1), ("l3", self.l3), ("l4", self.l4)):
                stats = store.get_statistics() if store is not None else {}
                layers[name] = {
                    "pending": await store.count_pending_embeddings() if store is not None else 0,
                    "worker_running": bool(stats.get("embedding_worker_running", False)),
                    "vector_enabled": bool(stats.get("vector_enabled", False)),
                    "async_embeddings": bool(stats.get("async_embeddings", False)),
                }
            embedding_pending = sum(layer["pending"] for layer in layers.values())
            return {
                "total_pending": l2_pending + embedding_pending,
                "l2": {"is_running": int(backlog.get("running", 0)) > 0,
                       "extract_pending": l2_pending, "reconcile_pending": 0,
                       "snapshot_pending": 0, "total_pending": l2_pending},
                "embeddings": {"total_pending": embedding_pending, **layers},
            }

    async def get_statistics(self) -> dict[str, Any]:
        """Return per-layer statistics."""
        stats: dict[str, Any] = {}
        if self.l0 is not None:
            stats["l0"] = {"checkpoint_db_path": self.l0.checkpoint_db_path}
        if self.l1 is not None:
            l1_stats = self.l1.get_statistics()
            stats["l1"] = {
                **l1_stats,
                "active_embedding_profile_id": await self.l1.get_active_embedding_profile_id(),
                "event_count": await self.l1.count_events(),
            }
        if self.l2 is not None:
            stats["l2"] = {
                **self.l2.get_statistics(),
                "projection_backlog": await self.l2.get_projection_backlog_stats(),
            }
        if self.l2_pipeline is not None:
            stats["l2_pipeline"] = self.l2_pipeline.get_statistics()
        if self.l3 is not None:
            stats["l3"] = self.l3.get_statistics()
        if self.l4 is not None:
            stats["l4"] = self.l4.get_statistics()
        return stats

    def get_l2_pipeline_stats(self) -> dict[str, Any]:
        """Expose current background L2 pipeline counters."""
        if self.l2_pipeline is None:
            return {
                "is_running": False,
                "extract_enqueued": 0,
                "extract_active": 0,
                "extract_completed": 0,
                "extract_failed": 0,
                "extract_skipped": 0,
                "reconcile_enqueued": 0,
                "reconcile_active": 0,
                "reconcile_completed": 0,
                "reconcile_failed": 0,
                "snapshot_enqueued": 0,
                "snapshot_active": 0,
                "snapshot_completed": 0,
                "snapshot_failed": 0,
                "relations_written": 0,
                "assertions_written": 0,
                "extract_by_evidence_class": {},
                "skip_by_reason": {},
            }
        return self.l2_pipeline.get_statistics()

    async def get_l2_projection_backlog(
        self,
        *,
        source_filter: str | None = None,
    ) -> dict[str, int]:
        """Return durable L2 projection backlog counts."""
        if self.l2 is None:
            return {
                "pending": 0,
                "claimed": 0,
                "completed": 0,
                "failed": 0,
            }
        return await self.l2.get_projection_backlog_stats(source_filter=source_filter)
