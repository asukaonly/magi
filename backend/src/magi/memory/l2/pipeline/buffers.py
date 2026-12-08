"""Process-local queues and session review membership for projection workers."""

from __future__ import annotations

import asyncio

import aiosqlite


class EntityReviewQueue(asyncio.Queue[list[str] | None]):
    """Coalesce pending entity IDs while allowing a follow-up for active work."""

    def __init__(self) -> None:
        super().__init__()
        self._pending: set[str] = set()

    def enqueue(self, entity_ids: list[str]) -> bool | None:
        normalized = {value.strip() for value in entity_ids if value and value.strip()}
        if not normalized:
            return None
        added = sorted(normalized - self._pending)
        if not added:
            return False
        self._pending.update(added)
        self.put_nowait(added)
        return True

    def get_nowait(self) -> list[str] | None:
        item = super().get_nowait()
        if item is not None:
            self._pending.difference_update(item)
        return item


class SessionEntityBuffer:
    """Retain exact session-end membership, spilling only after the memory limit."""

    def __init__(self, limit: int = 4096) -> None:
        self._limit = limit
        self._count = 0
        self._recent: dict[str, set[str]] = {}
        self._spill: aiosqlite.Connection | None = None
        self._lock = asyncio.Lock()

    async def add(self, session_id: str, entity_ids: list[str]) -> None:
        async with self._lock:
            if self._spill is None:
                bucket = self._recent.setdefault(session_id, set())
                before = len(bucket)
                bucket.update(entity_ids)
                self._count += len(bucket) - before
                if self._count <= self._limit:
                    return
                # An empty SQLite filename creates a private, automatically deleted temporary DB.
                db = await aiosqlite.connect("")
                try:
                    await db.execute("""
                        CREATE TABLE touches(session TEXT, entity TEXT,
                            PRIMARY KEY(session, entity)) WITHOUT ROWID
                    """)
                    await db.executemany(
                        "INSERT INTO touches VALUES (?, ?)",
                        ((key, entity) for key, ids in self._recent.items() for entity in ids),
                    )
                    await db.commit()
                except BaseException:
                    await db.close()
                    raise
                self._spill = db
                self._recent.clear()
                self._count = 0
                return
            await self._spill.executemany(
                "INSERT OR IGNORE INTO touches VALUES (?, ?)",
                ((session_id, entity) for entity in entity_ids),
            )
            await self._spill.commit()

    async def take(self, session_id: str) -> list[str]:
        async with self._lock:
            if self._spill is None:
                ids = self._recent.pop(session_id, set())
                self._count -= len(ids)
                return sorted(ids)
            async with self._spill.execute(
                "SELECT entity FROM touches WHERE session=? ORDER BY entity", (session_id,),
            ) as cursor:
                rows = await cursor.fetchall()
            if rows:
                await self._spill.execute("DELETE FROM touches WHERE session=?", (session_id,))
                await self._spill.commit()
                async with self._spill.execute("SELECT 1 FROM touches LIMIT 1") as cursor:
                    empty = await cursor.fetchone() is None
                if empty:
                    await self._spill.close()
                    self._spill = None
            return [row[0] for row in rows]

    async def forget_entity(self, entity_id: str) -> None:
        async with self._lock:
            if self._spill is not None:
                await self._spill.execute("DELETE FROM touches WHERE entity=?", (entity_id,))
                await self._spill.commit()
            for session_id, ids in list(self._recent.items()):
                if entity_id in ids:
                    ids.remove(entity_id)
                    self._count -= 1
                    if not ids:
                        del self._recent[session_id]

    async def clear(self) -> None:
        async with self._lock:
            if self._spill is not None:
                await self._spill.close()
                self._spill = None
            self._recent.clear()
            self._count = 0
