"""Paired-device timeline reads, before counts, clustering, and presentation."""
from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, Any

from ..memory.personal_history import PersonalHistory

if TYPE_CHECKING:
    from .viewport_builder import ViewportSourceData


async def readable_episodes(history: PersonalHistory, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Resolve all memberships in one batch, independent of the displayed time window."""
    if not rows:
        return []
    members = await history.memory.l2.episodes.event_ids_by_episode([row["episode_id"] for row in rows])
    candidates = [
        {"row": row, "source_event_ids": members.get(row["episode_id"], [])}
        for row in rows if len(members.get(row["episode_id"], [])) >= (row.get("source_event_count") or 0)
    ]
    visible = [item["row"] for item in await history.derivatives(candidates)]
    # A model can repeat a different episode's evidence in any slice of a diary.
    keys = [row["episode_id"] for row in visible if row.get("slice_narrative") or row.get("slice_sensory_detail")]
    if not keys:
        return visible
    store = history.memory.l3
    slices = await store.diary_slice_sources(keys) if store is not None else []
    authorized = {item["episode_id"]: item for item in await history.derivatives(slices)}
    result = []
    for row in visible:
        current = authorized.get(row["episode_id"], {})
        result.append({
            **row,
            "slice_narrative": current.get("slice_narrative") or "",
            "slice_sensory_detail": current.get("slice_sensory_detail") or "",
        })
    return result


async def readable_sources(history: PersonalHistory, sources: ViewportSourceData) -> ViewportSourceData:
    """Rehydrate authorized originals before using even a preview or aggregate."""
    ids = [row["event_id"] for row in sources.events if row.get("event_id")]
    events = await history.originals(ids, include_archived=True) if ids else []
    by_id = {row["event_id"]: row for row in events}
    return replace(
        sources, restricted=True,
        events=[by_id[key] for key in ids if key in by_id],
        hybrid_matched_event_ids=frozenset(sources.hybrid_matched_event_ids.intersection(by_id)),
        episodes=await readable_episodes(history, sources.episodes),
        summaries=await history.derivatives(sources.summaries),
        assertions=await history.derivatives(sources.assertions, field="evidence_events"),
        snapshots=await history.derivatives(sources.snapshots),
    )
