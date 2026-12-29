"""Optional original references committed with today's authored note."""

from __future__ import annotations

from dataclasses import dataclass

import aiosqlite

from ...core.sqlite import sqlite_connection_async, sqlite_transaction_async
from ..application_errors import MemoryApplicationError
from ..history_governance import visibility_revision


@dataclass(frozen=True, slots=True)
class ReflectionTarget:
    owner: str
    event_id: str
    revision: tuple[object, ...]

    async def insert(self, db: aiosqlite.Connection, entry_id: str) -> None:
        if self.revision != await visibility_revision(db):
            raise MemoryApplicationError(reason="conflict", detail="The original changed")
        await db.execute(
            "INSERT INTO timeline_reflections(entry_id,owner_id,event_id) VALUES(?,?,?)",
            (entry_id, self.owner, self.event_id),
        )

    async def matches(self, path: str, entry_id: str) -> bool:
        async with sqlite_connection_async(path, profile="readonly") as db:
            return bool(
                await db.execute_fetchall(
                    "SELECT 1 FROM timeline_reflections WHERE owner_id=? AND entry_id=? AND event_id=?",
                    (self.owner, entry_id, self.event_id),
                )
            )


@dataclass(frozen=True, slots=True)
class ReflectionLink:
    entry_id: str
    original: str
    note: str


async def links(path: str, owner: str, anchor: str) -> list[ReflectionLink]:
    """Return only references to live, fully projected entries."""
    async with sqlite_connection_async(path, profile="readonly") as db:
        rows = await db.execute_fetchall(
            """SELECT r.entry_id,r.event_id,n.l1_event_id FROM timeline_reflections r
               JOIN manual_entries n ON n.entry_id=r.entry_id
               WHERE r.owner_id=? AND (r.event_id=? OR n.l1_event_id=?)
                 AND n.deleted_at IS NULL AND n.delete_requested_at IS NULL
                 AND n.pending_l1_event_id IS NULL AND n.l1_event_id IS NOT NULL
               ORDER BY n.event_at DESC,r.entry_id LIMIT 101""",
            (owner, anchor, anchor),
        )
    return [ReflectionLink(*row) for row in rows]


async def detach(
    path: str, owner: str, entry_id: str, original: str, revision: tuple[object, ...]
) -> None:
    async with sqlite_transaction_async(path) as db:
        await db.execute("BEGIN IMMEDIATE")
        if revision != await visibility_revision(db):
            raise MemoryApplicationError(reason="conflict", detail="The original changed")
        await db.execute(
            "DELETE FROM timeline_reflections WHERE owner_id=? AND entry_id=? AND event_id=?",
            (owner, entry_id, original),
        )
