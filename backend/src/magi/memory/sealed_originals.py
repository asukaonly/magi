"""Reversible reading controls, independent of ingestion, deletion and retention."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import aiosqlite

from ..core.sqlite import sqlite_connection_async


@dataclass(frozen=True, slots=True)
class SealedOriginals:
    revision: int = 0
    events: frozenset[str] = frozenset()
    entries: frozenset[str] = frozenset()
    turns: frozenset[tuple[str, str, str]] = frozenset()

    def allows(self, event: dict[str, Any]) -> bool:
        """A chat reply can quote the question. A note can change projection on edit."""
        if event.get("event_id") in self.events:
            return False
        if event.get("source") == "chat" and self.turns:
            turn = (
                str(event.get("user_id") or ""),
                str(event.get("session_id") or ""),
                str(event.get("turn_id") or ""),
            )
            if turn in self.turns:
                return False
        return (
            event.get("source") != "manual_entry" or event.get("source_item_id") not in self.entries
        )


async def read_seals(db: aiosqlite.Connection) -> SealedOriginals:
    """Read reference keys and the cache generation from one snapshot."""
    rows = await db.execute_fetchall("""
        SELECT v.seal_revision, s.event_id,s.entry_id,s.owner_id,s.session_id,s.turn_id
        FROM history_visibility v LEFT JOIN timeline_seals s ON 1=1
        WHERE v.singleton_id=1""")
    return SealedOriginals(
        int(rows[0][0]),
        frozenset(row[1] for row in rows if row[1]),
        frozenset(row[2] for row in rows if row[2]),
        frozenset((row[3], row[4], row[5]) for row in rows if row[5]),
    )


async def snapshot(memory: Any) -> SealedOriginals:
    path = getattr(memory, "memory_db_path", None)
    if not isinstance(path, (str, Path)) or not path:
        return SealedOriginals()
    async with sqlite_connection_async(path, profile="readonly") as db:
        return await read_seals(db)


async def seal_state(memory: Any) -> tuple[int, bool]:
    """Cheap invalidation guard for views that do not need the full set."""
    path = getattr(memory, "memory_db_path", None)
    if not isinstance(path, (str, Path)) or not path:
        return 0, False
    async with sqlite_connection_async(path, profile="readonly") as db:
        (state,) = await db.execute_fetchall(
            "SELECT seal_revision,EXISTS(SELECT 1 FROM timeline_seals) FROM history_visibility WHERE singleton_id=1"
        )
    return int(state[0]), bool(state[1])
