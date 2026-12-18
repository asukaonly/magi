"""Recoverable entity indexing. Only catalog rows are durable work items."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable

import aiosqlite

from .....core.sqlite import sqlite_connection_async
from ...embedding_worker import L2EmbeddingWorker

logger = logging.getLogger(__name__)
_PAGE_SIZE = 64


class PendingEntityEmbeddings:
    """Coalesce writes by identity and share each drain with semantic readers."""

    def __init__(
        self, *, db_path: str, enabled: Callable[[], bool],
        publish: Callable[[list[str]], Awaitable[int]],
    ) -> None:
        self._path = db_path
        self._enabled = enabled
        self._publish = publish
        self._lock = asyncio.Lock()
        self._after = ""
        self.worker = L2EmbeddingWorker(drainer=self, batch_limit=_PAGE_SIZE, coalesce_seconds=0.1)

    async def enqueue(
        self, db: aiosqlite.Connection, entity_id: str, *, profile_id: str | None,
    ) -> bool:
        """Run inside the source transaction. Triggers already invalidate changed inputs."""
        if not self._enabled():
            return False
        await db.execute(
            """
            UPDATE entity_catalog SET embedding_status='pending', embedding_revision=randomblob(16),
                embedding_profile_id=NULL, last_embedded_at=NULL
            WHERE entity_id=? AND (embedding_status IN ('disabled', 'skipped') OR (
                embedding_status='ready' AND ? IS NOT NULL
                AND embedding_input_profile_id IS NOT ?
            ))
            """, (entity_id, profile_id, profile_id),
        )
        async with db.execute(
            "SELECT 1 FROM entity_catalog WHERE entity_id=? AND embedding_status='pending'",
            (entity_id,),
        ) as cursor:
            return await cursor.fetchone() is not None

    async def committed(self, entity_id: str) -> None:
        """Synchronous owners have no background lifecycle to deliver their writes."""
        if self.worker.running:
            self.worker.wake()
            return
        try:
            async with self._lock:
                await self._publish([entity_id])
        except Exception as exc:
            logger.warning("Entity index update deferred: %s", type(exc).__name__)

    async def _page(self, after: str, limit: int) -> list[str]:
        async with sqlite_connection_async(self._path) as db:
            async with db.execute(
                """SELECT entity_id FROM entity_catalog
                   WHERE embedding_status='pending' AND entity_id>?
                   ORDER BY entity_id LIMIT ?""", (after, limit),
            ) as cursor:
                return [str(row[0]) for row in await cursor.fetchall()]

    async def drain_once(self, *, batch_limit: int, raise_on_error: bool = True) -> int:
        """Visit a full page even if some rows are rejected or temporarily unavailable."""
        if not self._enabled():
            return 0
        async with self._lock:
            ids = await self._page(self._after, batch_limit)
            self._after = ids[-1] if len(ids) == batch_limit else ""
            if ids:
                try:
                    await self._publish(ids)
                except Exception:
                    if raise_on_error:
                        raise
                    return 0
            return len(ids)

    async def catch_up(self) -> bool:
        """Drain the pending set once, bounded by its initial size, before ranking."""
        async with self._lock:
            async with sqlite_connection_async(self._path) as db:
                async with db.execute(
                    "SELECT COUNT(*) FROM entity_catalog WHERE embedding_status='pending'"
                ) as cursor:
                    row = await cursor.fetchone()
                    count = int(row[0]) if row else 0
            if not count:
                return True
            after = ""
            while count > 0 and self._enabled():
                ids = await self._page(after, min(count, _PAGE_SIZE))
                if not ids:
                    break
                await self._publish(ids)
                after = ids[-1]
                count -= len(ids)
            return not await self._page("", 1)
