"""Paired-device timeline reads, before counts, clustering, and presentation."""
from __future__ import annotations

from bisect import bisect_right
from collections import Counter, defaultdict
from dataclasses import replace
from typing import TYPE_CHECKING, Any

from ..events.source_activity_snapshot import activity_snapshot_from_metadata
from ..memory.l1.overview_contracts import EventOverview, EventOverviewCount, EventOverviewPreview, EventOverviewQuery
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
    return [item["row"] for item in await history.derivatives(candidates)]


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


async def readable_overview(history: PersonalHistory, query: EventOverviewQuery) -> EventOverview:
    """The storage aggregate has no lineage. Count authorized rows and retain bounded previews."""
    counts: Counter[tuple[int, str]] = Counter()
    previews: dict[tuple[int, str], list[dict[str, Any]]] = defaultdict(list)
    cursor = None
    while True:
        rows, cursor, _ = await history.page(
            start=query.boundaries[0], end=query.boundaries[-1], cursor=cursor, limit=100,
        )
        for row in rows:
            text = (row["content"] + " " + row["source"]).casefold()
            if not all(any(term.casefold() in text for term in group) for group in query.term_groups if group):
                continue
            bucket = bisect_right(query.boundaries, row["timestamp"]) - 1
            counts[bucket, row["source"]] += 1
            top = previews[bucket, row["source"]]
            top.append(row)
            top.sort(key=lambda item: (-(item.get("importance_score") or 0), -item["timestamp"], item["event_id"]))
            del top[query.previews_per_bucket:]
        if cursor is None:
            break
    result = EventOverview(counts=[EventOverviewCount(*key, count) for key, count in counts.items()])
    ranked: dict[int, list[tuple[int, dict[str, Any]]]] = defaultdict(list)
    for (bucket, _source), entries in previews.items():
        ranked[bucket].extend(enumerate(entries))
    for bucket, candidates in ranked.items():
        candidates.sort(key=lambda pair: (
            pair[0], -(pair[1].get("importance_score") or 0), -pair[1]["timestamp"], pair[1]["event_id"]
        ))
        for _, row in candidates[:query.previews_per_bucket]:
            snapshot = activity_snapshot_from_metadata(row.get("metadata_json"))
            result.previews.append(EventOverviewPreview(
                bucket, row["event_id"], row["timestamp"], row["source"],
                str(snapshot.get("title") or "")[:160], str(snapshot.get("summary") or row["content"])[:400],
            ))
    return result
