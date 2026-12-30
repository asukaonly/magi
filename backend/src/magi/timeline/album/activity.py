"""Independent bounded history reads for aggregate-only sources."""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from ...memory.l2.experiences.organization import OrganizationStore
from ...memory.personal_history import PersonalHistory
from .baseline import comparable, compare_groups, history_start
from .groups import Group, group_observations
from .observations import Observation, observation
from .selection import Pick

_PAGES_PER_SOURCE = 48
_SOURCES = 12


async def collect_observations(
    history: PersonalHistory,
    store: OrganizationStore,
    source: str,
    zone: ZoneInfo,
    start: float,
    end: float,
    *,
    web: bool,
) -> tuple[list[Observation], bool]:
    """Do not infer frequencies from the calendar sample or collapse repeat IDs by title."""
    entries: dict[str, Observation] = {}
    cursor = None
    partial = False
    for _ in range(_PAGES_PER_SOURCE):
        rows, cursor, incomplete = await history.page(
            start=start,
            end=end,
            source_type=source,
            limit=100,
            cursor=cursor,
            include_archived=True,
        )
        partial |= incomplete
        for row in rows:
            if row["source"] == source and start <= row["timestamp"] < end:
                if item := observation(row, zone, web=web):
                    entries[item.event_id] = item
        if not cursor:
            break
    omitted = await store.omitted_previews(list(entries))
    return [item for key, item in entries.items() if key not in omitted], partial or bool(cursor)


def as_pick(group: Group, zone: ZoneInfo) -> Pick:
    point = group.cue.links[0].first
    return Pick(
        event_id=point.event_id,
        source=group.anchor.stream[0],
        timestamp=point.timestamp,
        day=datetime.fromtimestamp(point.timestamp, zone).date(),
        lane="activity",
        text=group.title,
        model_allowed=True,
        cue=group.cue,
    )


async def activity_groups(
    history: PersonalHistory,
    store: OrganizationStore,
    sources: set[str],
    zone: ZoneInfo,
    start: float,
    end: float,
    *,
    web: bool,
    compare_history: bool,
) -> tuple[list[Pick], bool]:
    partial = len(sources) > _SOURCES
    picks: list[Pick] = []
    for source in sorted(sources)[:_SOURCES]:
        events, incomplete = await collect_observations(
            history, store, source, zone, start, end, web=web
        )
        partial |= incomplete
        groups = group_observations(events)
        if compare_history and groups and not incomplete and comparable(events, groups):
            since = history_start(start, zone)
            if since is not None:
                earlier, truncated = await collect_observations(
                    history, store, source, zone, since, start, web=web
                )
                partial |= truncated
                if not truncated:
                    groups = compare_groups(groups, events, earlier)
        picks.extend(as_pick(group, zone) for group in groups)
    return picks, partial
