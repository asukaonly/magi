"""Edge embedding helpers for the L2 cognition store."""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from typing import Any, Dict, List, Optional

import aiosqlite

from ....core.logger import get_logger
from ....core.sqlite import sqlite_connection_async
from ...embedding.scoped_search import search_scoped_vectors
from ..storage.database import CognitionDatabase
from ..storage.rows import relation_row_to_dict

logger = get_logger(__name__)
_EDGE_BATCH_SIZE = 256


class EdgeEmbeddingRepository:
    """Manage edge embedding readiness and vector-backed edge lookups."""

    def __init__(self, database: CognitionDatabase) -> None:
        self._database = database

    async def get_pending_edge_embeddings(self, *, limit: int = 200) -> List[Dict[str, Any]]:
        """Return active edges whose embedding_status is 'pending'."""
        await self._database.initialize()
        async with sqlite_connection_async(self._database.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                "SELECT * FROM knowledge_graph WHERE embedding_status = 'pending' AND status = 'active' "
                "ORDER BY updated_at DESC LIMIT ?",
                (limit,),
            ) as cursor:
                rows = await cursor.fetchall()
        return [relation_row_to_dict(row) for row in rows]

    async def update_edge_embedding_status(
        self,
        *,
        triple_ids: List[str],
        status: str = "ready",
    ) -> int:
        """Mark edges as embedded or failed."""
        if not triple_ids:
            return 0
        await self._database.initialize()
        placeholders = ", ".join("?" for _ in triple_ids)
        async with sqlite_connection_async(self._database.db_path) as db:
            cursor = await db.execute(
                f"UPDATE knowledge_graph SET embedding_status = ? WHERE triple_id IN ({placeholders})",
                (status, *triple_ids),
            )
            await db.commit()
            return int(cursor.rowcount)

    async def search_edges_by_embedding(
        self,
        *,
        vector_index: Any,
        embedding: Any,
        limit: int = 20,
        status_filters: Optional[List[str]] = None,
        predicates: Optional[List[str]] = None,
        eligible_ids: Callable[[list[str]], Awaitable[set[str]]] | None = None,
    ) -> List[Dict[str, Any]]:
        """Rank ready edges within the caller's governed scope, then re-read them."""
        if vector_index is None or embedding is None or limit <= 0:
            return []
        await self._database.initialize()
        where = "embedding_status = 'ready' AND status IN (SELECT value FROM json_each(?))"
        args = [json.dumps([str(s).strip() for s in (status_filters or ["active"])])]
        if predicates:
            where += " AND predicate IN (SELECT value FROM json_each(?))"
            args.append(json.dumps([str(p).strip().upper() for p in predicates]))

        # Page IDs, not embeddings. The governance reader also resolves corrected
        # versions, whose validity or context can differ from the current row.
        parents: dict[str, str] = {}
        async with sqlite_connection_async(self._database.db_path) as db:
            async with db.execute(
                f"SELECT triple_id FROM knowledge_graph WHERE {where} ORDER BY triple_id", args
            ) as cursor:
                while batch := await cursor.fetchmany(_EDGE_BATCH_SIZE):
                    keys = [str(row[0]) for row in batch]
                    allowed = await eligible_ids(keys) if eligible_ids else set(keys)
                    parents.update((key, key) for key in keys if key in allowed)

        try:
            hits = await search_scoped_vectors(
                vector_index, embedding=embedding, parents=parents, limit=limit
            )
        except Exception as exc:
            logger.debug("Edge vector search failed: %s", exc)
            return []
        if not hits:
            return []

        async with sqlite_connection_async(self._database.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                f"SELECT * FROM knowledge_graph WHERE {where} AND triple_id IN (SELECT value FROM json_each(?))",
                (*args, json.dumps([hit.entity_id for hit in hits])),
            ) as cursor:
                rows = {str(row["triple_id"]): relation_row_to_dict(row) for row in await cursor.fetchall()}
        return [
            {**rows[hit.entity_id], "vector_distance": hit.distance}
            for hit in hits if hit.entity_id in rows
        ]


__all__ = ["EdgeEmbeddingRepository"]
