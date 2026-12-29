"""Content-free, owner-scoped timeline keeps for messages selected in chat."""

from __future__ import annotations

from ....core.sqlite import sqlite_connection_async
from .curation import CurationStore, verify_refs


class KeepStore(CurationStore):
    async def window(self, start: float, end: float, *, limit: int) -> list[str]:
        async with sqlite_connection_async(self.path, profile="readonly") as db:
            rows = await db.execute_fetchall(
                """SELECT event_id FROM timeline_keeps
                   WHERE owner_id=? AND occurred_at>=? AND occurred_at<?
                   ORDER BY occurred_at DESC, event_id LIMIT ?""",
                (self.owner, start, end, limit),
            )
        return [row[0] for row in rows]

    async def apply(self, event_id: str, when: float, keep: bool | None) -> bool:
        args = (self.owner, event_id)
        if keep is None:
            async with sqlite_connection_async(self.path, profile="readonly") as db:
                return bool(
                    await db.execute_fetchall(
                        "SELECT 1 FROM timeline_keeps WHERE owner_id=? AND event_id=?", args
                    )
                )
        async with self.transaction() as db:
            if keep:
                await verify_refs(db, [event_id])
                await db.execute(
                    """INSERT INTO timeline_keeps(owner_id, event_id, occurred_at)
                       VALUES(?,?,?) ON CONFLICT(owner_id, event_id) DO NOTHING""",
                    (*args, when),
                )
            else:
                await db.execute("DELETE FROM timeline_keeps WHERE owner_id=? AND event_id=?", args)
        return keep
