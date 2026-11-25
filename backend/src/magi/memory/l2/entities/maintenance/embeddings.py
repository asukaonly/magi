"""Knowledge-graph edge embedding helpers for L2 entity maintenance."""

from __future__ import annotations

from typing import Any, Protocol

from .....core.sqlite import sqlite_connection_async
from ...graph.edge_vector_cleanup import clean_invalidated_edge_vectors


class _EmbeddingMaintenanceStatsProtocol(Protocol):
    edge_embeddings_cleaned: int
    errors: list[str]


class _EmbeddingMaintenanceHostProtocol(Protocol):
    _db_path: str
    _edge_vector_index: Any | None


class L2EntityEmbeddingMaintenanceMixin:
    """Maintain vector embeddings for active L2 knowledge-graph edges."""

    async def _clean_non_active_edge_embeddings(
        self,
        stats: _EmbeddingMaintenanceStatsProtocol,
    ) -> None:
        """Remove vector embeddings for edges that are no longer 'active'."""
        host = self._embedding_maintenance_host()
        if host._edge_vector_index is None:
            return
        async with sqlite_connection_async(host._db_path) as db:
            async with db.execute("""
                SELECT triple_id FROM knowledge_graph
                WHERE status != 'active' AND COALESCE(embedding_status, '') != 'disabled'
                LIMIT 500
                """) as cur:
                rows = await cur.fetchall()
        stats.edge_embeddings_cleaned = await clean_invalidated_edge_vectors(
            host._db_path, host._edge_vector_index, (str(row[0]) for row in rows),
        )

    def _embedding_maintenance_host(self) -> _EmbeddingMaintenanceHostProtocol:
        return self  # type: ignore[return-value]
