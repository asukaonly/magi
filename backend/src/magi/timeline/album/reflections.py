"""Owner-authored comments live today, only their removable links point back."""

from __future__ import annotations

import time
from typing import Any

from ...memory.history_governance import governance_revision
from ...memory.l2.experiences.curation import unavailable
from ...memory.manual_entries.application import ManualEntryDependencies, create_manual_entry
from ...memory.manual_entries.commands import ManualEntryCreateBody
from ...memory.manual_entries.reflections import ReflectionTarget, detach, links
from ...memory.personal_history import HistoryChanged, PersonalHistory


async def reflect(
    history: PersonalHistory,
    services: ManualEntryDependencies,
    *,
    original_id: str,
    entry_id: str,
    text: str,
) -> dict[str, Any]:
    revision = await governance_revision(history.memory)
    originals = await history.originals([original_id], include_archived=True)
    if (
        not originals
        or originals[0]["timestamp"] > time.time()
        or originals[0]["correction_status"] != "uncorrected"
        or services.memory is not history.memory
        or str(services.store.db_path) != str(history.memory.memory_db_path)
    ):
        raise unavailable()
    if revision != await governance_revision(history.memory):
        raise HistoryChanged
    receipt = await create_manual_entry(
        body=ManualEntryCreateBody(entry_id=entry_id, body=text, exclude_from_llm=True),
        services=services,
        reflection=ReflectionTarget(history.user_id, original_id, revision[1:]),
    )
    return {key: receipt[key] for key in ("entry_id", "event_at", "memory_status")}


async def related_notes(history: PersonalHistory, event_id: str) -> dict[str, Any]:
    revision = await governance_revision(history.memory)
    path = history.memory.memory_db_path
    rows = await links(path, history.user_id, event_id)
    ids = {event_id}
    for row in rows:
        ids.update([row.original, row.note])
    originals = {
        row["event_id"]: row
        for row in await history.originals(sorted(ids), include_archived=True)
        if row["correction_status"] == "uncorrected"
    }
    if event_id not in originals:
        raise unavailable()
    items = []
    for row in rows[:100]:
        note = originals.get(row.note)
        source = originals.get(row.original)
        if (
            not note
            or not source
            or note["source"] != "manual_entry"
            or note.get("source_item_id") != row.entry_id
        ):
            continue
        items.append(
            {
                "entry_id": row.entry_id,
                "original_id": row.original,
                "note_id": row.note,
                "original_at": source["timestamp"],
                "note_at": note["timestamp"],
                "comment": note["content"] if row.original == event_id else None,
            }
        )
    if rows != await links(
        path, history.user_id, event_id
    ) or revision != await governance_revision(history.memory):
        raise HistoryChanged
    return {"items": items, "partial": len(rows) > 100}


async def unlink_reflection(history: PersonalHistory, entry_id: str, original_id: str) -> None:
    """Remove a link only if the caller can still read its original."""
    revision = await governance_revision(history.memory)
    if not await history.originals([original_id], include_archived=True):
        raise unavailable()
    if revision != await governance_revision(history.memory):
        raise HistoryChanged
    await detach(
        history.memory.memory_db_path, history.user_id, entry_id, original_id, revision[1:]
    )
