"""Durable invalidation and removal of graph vectors after their evidence changes."""

from __future__ import annotations

import json
from collections.abc import Iterable

import aiosqlite

from ....core.logger import get_logger
from ....core.sqlite import sqlite_connection_async
from ...embedding.ports import VectorIndex

logger = get_logger(__name__)


async def stage_edge_vector_cleanup(db: aiosqlite.Connection, *, updated_since: float) -> list[str]:
    """Keep retired edges retryable until their vector deletion has succeeded."""
    async with db.execute(
        """
        UPDATE knowledge_graph
        SET embedding_status = CASE WHEN status = 'active' THEN embedding_status ELSE 'pending' END
        WHERE updated_at >= ? AND (status != 'active' OR COALESCE(embedding_status, '') != 'ready')
        RETURNING triple_id
        """,
        (updated_since,),
    ) as cursor:
        return [str(row[0]) for row in await cursor.fetchall()]


async def clean_invalidated_edge_vectors(
    db_path: str,
    index: VectorIndex | None,
    triple_ids: Iterable[str],
    *,
    raise_on_error: bool = False,
) -> int:
    """Remove obsolete vectors under the publisher guard and acknowledge successful retirements."""
    ids = tuple(triple_ids)
    if index is None or not ids:
        return 0
    # The drainer publishes a replacement under the same guard.
    async with index.source_write_guard(), sqlite_connection_async(db_path) as db:
        async with db.execute(
            """
            SELECT triple_id FROM knowledge_graph WHERE triple_id IN (SELECT value FROM json_each(?))
              AND ((status = 'active' AND COALESCE(embedding_status, '') != 'ready')
                OR (status != 'active' AND COALESCE(embedding_status, '') != 'disabled'))
            """,
            (json.dumps(ids),),
        ) as cursor:
            stale_ids = [str(row[0]) for row in await cursor.fetchall()]
        cleaned_ids: list[str] = []
        for triple_id in stale_ids:
            try:
                await index.delete_entity(entity_id=triple_id)
            except Exception as exc:
                if raise_on_error:
                    raise
                logger.warning("Failed to delete stale edge vector", triple_id=triple_id, error=str(exc))
            else:
                cleaned_ids.append(triple_id)
        if cleaned_ids:
            await db.execute(
                """
                UPDATE knowledge_graph SET embedding_status = 'disabled',
                    embedding_profile_id = NULL, last_embedded_at = NULL
                WHERE status != 'active' AND triple_id IN (SELECT value FROM json_each(?))
                """,
                (json.dumps(cleaned_ids),),
            )
            await db.commit()
        return len(cleaned_ids)
