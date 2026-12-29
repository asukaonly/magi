"""Index references to sealed chat originals, including late or archived replies."""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from ..core.sqlite import sqlite_connection_async, sqlite_transaction_async
from .archives.models import ArchivedL1Evidence
from .archives.ports import ArchiveGovernanceUnavailable
from .event_contracts import MemoryEvent
from .evidence import USER_VISIBLE_L1_RETRIEVAL_SCOPES
from .history_governance import governed_history
from .l1.ports import EventHistoryQuery

Turn = tuple[str, str]
Members = dict[Turn, set[str]]


async def turn_members(
    memory: Any, owner: str, turns: set[Turn], *, archives: bool = True
) -> Members:
    """Use the full server-owned turn identity. Only shelf reads can reveal content."""
    members: Members = {turn: set() for turn in turns}
    if not turns:
        return members

    def matches(row: dict[str, Any]) -> bool:
        return (
            row.get("source") == "chat"
            and row.get("user_id") == owner
            and (row.get("session_id"), row.get("turn_id")) in turns
        )

    # The provider's session selector is disjunctive. Filter on exact pairs after retrieval.
    turn_ids = sorted({turn for _, turn in turns})
    after = ""
    while True:
        ids = await memory.l1.list_active_event_ids_by_chat_sources(
            user_id=owner, turn_ids=turn_ids, after_event_id=after, limit=500
        )
        if not ids:
            break
        rows = await memory.l1.fetch_events(
            ids, user_id=owner, l1_retrieval_scopes=list(USER_VISIBLE_L1_RETRIEVAL_SCOPES)
        )
        for row in await governed_history(memory, rows, reviewing=frozenset(ids)):
            if matches(row) and row["event_id"] in ids:
                members[row["session_id"], row["turn_id"]].add(row["event_id"])
        if len(ids) < 500:
            break
        after = ids[-1]

    archive = getattr(memory, "archives", None)
    if not archives or archive is None or await archive.is_empty():
        return members
    seek = None
    while True:
        page = await archive.search(
            layer="l1",
            accept_l1=matches,
            owner_history=EventHistoryQuery(
                user_id=owner, watermark=0, source_type="chat", seek=seek, limit=100
            ),
            limit=100,
        )
        if page.partial:
            raise ArchiveGovernanceUnavailable("Incomplete sealed turn membership")
        for item in page.items:
            if isinstance(item, ArchivedL1Evidence) and matches(item.event):
                members[item.event["session_id"], item.event["turn_id"]].add(item.record_id)
        if len(page.items) < 100:
            break
        last = page.items[-1]
        seek = last.occurred_at, last.record_id
    return members


async def record_sealed_reply(path: str, event: MemoryEvent, stored_id: str) -> None:
    """Join a newly committed chat projection to a seal while holding the L1 write guard."""
    if event.source != "chat" or not event.turn_id or not event.session_id or not event.user_id:
        return
    async with sqlite_transaction_async(path) as db:
        await db.execute(
            """INSERT INTO timeline_seal_members(event_id,seal_id)
               SELECT ?,seal_id FROM timeline_seals
               WHERE owner_id=? AND session_id=? AND turn_id=?
               ON CONFLICT(event_id) DO NOTHING""",
            (stored_id, event.user_id, event.session_id, event.turn_id),
        )


async def repair_sealed_turns(memory: Any) -> None:
    """Index pre-existing seals and reconcile a crash between L1 and shared commits."""
    async with sqlite_connection_async(memory.memory_db_path, profile="readonly") as db:
        rows = await db.execute_fetchall(
            """SELECT s.owner_id,s.session_id,s.turn_id,s.seal_id,
                      NOT EXISTS(SELECT 1 FROM timeline_seal_members m WHERE m.seal_id=s.seal_id)
               FROM timeline_seals s WHERE s.turn_id IS NOT NULL"""
        )
    owners: dict[str, dict[Turn, str]] = defaultdict(dict)
    pending: set[str] = set()
    for owner, session, turn, handle, missing in rows:
        owners[owner][session, turn] = handle
        if missing:
            pending.add(owner)
    for owner, handles in owners.items():
        members = await turn_members(memory, owner, set(handles), archives=owner in pending)
        async with sqlite_transaction_async(memory.memory_db_path) as db:
            await db.executemany(
                """INSERT INTO timeline_seal_members(event_id,seal_id) VALUES (?,?)
                   ON CONFLICT(event_id) DO NOTHING""",
                [(ref, handles[key]) for key, refs in members.items() for ref in refs],
            )
