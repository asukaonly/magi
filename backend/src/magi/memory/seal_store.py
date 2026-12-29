"""Store reversible references to originals without duplicating titles or excerpts."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

from ..core.sqlite import sqlite_connection_async, sqlite_transaction_async
from .archives.ports import ArchiveGovernanceUnavailable
from .context_scope.cache_epoch import invalidate_context_caches
from .history_governance import governance_revision, visibility_revision
from .l2.experiences.curation import unavailable
from .personal_history import HistoryChanged, PersonalHistory
from .seal_members import turn_members


class SealStore:
    def __init__(self, history: PersonalHistory) -> None:
        self.history = history
        self.owner = history.user_id
        self.path = history.memory.memory_db_path

    async def seal(self, event_id: str) -> str:
        return (await self.seal_selection([event_id]))[0]

    async def chat_seal(
        self, session_id: str, message_id: str, *, seal: bool | None, handle: str | None = None
    ) -> str | None:
        """Check the current turn without accepting a caller-supplied event or turn ID."""
        target = await self.history.chat_seal_target(session_id, message_id)
        if not target:
            raise unavailable()
        event_id, active = target
        if seal is None:
            return active
        if seal:
            return active or await self.seal(event_id)
        if not handle or active != handle:
            raise HistoryChanged
        await self.release(handle)
        return None

    async def seal_selection(self, event_ids: list[str]) -> list[str]:
        """Verify every original before changing any. A paired turn needs one handle."""
        if not 1 <= len(event_ids) <= 50 or len(set(event_ids)) != len(event_ids):
            raise unavailable()
        async with self.history.memory.governed_l1_write_guard():
            return await self._seal_under_guard(event_ids)

    async def _seal_under_guard(self, event_ids: list[str]) -> list[str]:
        revision = await governance_revision(self.history.memory)
        events = await self.history.originals(event_ids, include_archived=True)
        if not events and len(event_ids) == 1:
            # A retry may only recover an existing handle that still resolves for this device.
            async with sqlite_connection_async(self.path, profile="readonly") as db:
                rows = await db.execute_fetchall(
                    "SELECT seal_id FROM timeline_seals WHERE owner_id=? AND event_id=?",
                    (self.owner, event_ids[0]),
                )
            if not rows or not await self.history.sealed_originals([rows[0][0]]):
                raise unavailable()
            return [str(rows[0][0])]
        if {event["event_id"] for event in events} != set(event_ids):
            raise unavailable()
        identities = {
            (row["session_id"], row["turn_id"])
            for row in events
            if row["source"] == "chat" and row.get("session_id") and row.get("turn_id")
        }
        try:
            members = await turn_members(self.history.memory, self.owner, identities)
        except (ArchiveGovernanceUnavailable, OSError) as exc:
            raise HistoryChanged from exc
        turns: set[tuple[str, str]] = set()
        handles: list[str] = []
        async with sqlite_transaction_async(self.path) as db:
            await db.execute("BEGIN IMMEDIATE")
            if revision[1:] != await visibility_revision(db):
                raise HistoryChanged
            for event in sorted(events, key=lambda row: row.get("author_type") != "user"):
                event_id = event["event_id"]
                entry = turn = session = None
                if event["source"] == "chat" and event.get("session_id") and event.get("turn_id"):
                    session, turn = event["session_id"], event["turn_id"]
                    if (session, turn) in turns:
                        continue
                    turns.add((session, turn))
                if event["source"] == "manual_entry":
                    entry = event.get("source_item_id")
                    if not await db.execute_fetchall(
                        """SELECT 1 FROM manual_entries WHERE entry_id=? AND l1_event_id=?
                           AND pending_l1_event_id IS NULL AND deleted_at IS NULL AND delete_requested_at IS NULL""",
                        (entry, event_id),
                    ):
                        raise unavailable()
                seal_id = uuid4().hex
                await db.execute(
                    """INSERT INTO timeline_seals(seal_id,owner_id,event_id,entry_id,session_id,turn_id)
                       VALUES(?,?,?,?,?,?)""",
                    (seal_id, self.owner, event_id, entry, session, turn),
                )
                if session and turn:
                    await db.executemany(
                        "INSERT INTO timeline_seal_members(event_id,seal_id) VALUES (?,?)",
                        [(ref, seal_id) for ref in members[session, turn] | {event_id}],
                    )
                handles.append(seal_id)
        invalidate_context_caches(self.path)
        return handles

    async def page(self, before: str | None) -> dict[str, Any]:
        """A shelf lists dates and source types. A separate explicit action reveals text."""
        revision = await governance_revision(self.history.memory)
        items = []
        while len(items) <= 50:
            async with sqlite_connection_async(self.path, profile="readonly") as db:
                rows = await db.execute_fetchall(
                    """SELECT seal_id FROM timeline_seals WHERE owner_id=?
                       AND (? IS NULL OR position<(SELECT position FROM timeline_seals WHERE owner_id=? AND seal_id=?))
                       ORDER BY position DESC LIMIT 51""",
                    (self.owner, before, self.owner, before),
                )
            keys = [row[0] for row in rows]
            live = await self.history.sealed_originals(keys)
            items.extend(
                {"seal_id": key, "timestamp": live[key]["timestamp"], "source": live[key]["source"]}
                for key in keys
                if key in live
            )
            if len(keys) < 51:
                break
            before = keys[-1]
        if revision != await governance_revision(self.history.memory):
            raise HistoryChanged
        return {
            "items": items[:50],
            "next_cursor": items[49]["seal_id"] if len(items) > 50 else None,
        }

    async def review(self, seal_id: str) -> dict[str, Any]:
        live = await self.history.sealed_originals([seal_id])
        if seal_id not in live:
            raise unavailable()
        row = live[seal_id]
        return {
            "seal_id": seal_id,
            "timestamp": row["timestamp"],
            "source": row["source"],
            "content": row["content"],
            "correction_status": row["correction_status"],
        }

    async def release(self, seal_id: str) -> None:
        revision = await governance_revision(self.history.memory)
        await self.review(seal_id)
        async with sqlite_transaction_async(self.path) as db:
            await db.execute("BEGIN IMMEDIATE")
            if revision[1:] != await visibility_revision(db):
                raise HistoryChanged
            await db.execute(
                "DELETE FROM timeline_seals WHERE owner_id=? AND seal_id=?", (self.owner, seal_id)
            )
        invalidate_context_caches(self.path)
