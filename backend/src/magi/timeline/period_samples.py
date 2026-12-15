"""Bounded morning, afternoon and evening samples with exact daily source counts."""

from __future__ import annotations

from collections import Counter
from dataclasses import replace
from datetime import datetime, time
from itertools import pairwise
from typing import Any
from zoneinfo import ZoneInfo

from ..memory.history_overview import readable_overviews
from ..memory.l1.overview_contracts import EventOverview, EventOverviewCount, EventOverviewPreview, EventOverviewQuery
from ..memory.personal_history import PersonalHistory


def sample_windows(
    boundaries: tuple[float, ...],
    cutoff: float,
    zone: ZoneInfo,
) -> list[tuple[tuple[float, ...], list[int]]]:
    """Keep at most 32 buckets per provider request, using civil times even across DST."""
    windows = []
    edges = [boundaries[0]]
    days: list[int] = []
    for day, (start, end) in enumerate(pairwise(boundaries)):
        if start >= cutoff:
            break
        date = datetime.fromtimestamp(start, zone).date()
        for hour in (12, 18):
            stamp = datetime.combine(date, time(hour), zone).timestamp()
            if start < stamp < min(end, cutoff):
                edges.append(stamp)
                days.append(day)
        edges.append(min(end, cutoff))
        days.append(day)
        if len(days) > 29:
            windows.append((tuple(edges), days))
            edges, days = [edges[-1]], []
    if days:
        windows.append((tuple(edges), days))
    return windows


async def period_samples(
    l1: Any,
    history: PersonalHistory | None,
    spec: EventOverviewQuery,
    *,
    cutoff: float,
    timezone: str | None,
) -> EventOverview:
    """Fold bounded samples back into day buckets without counting an original twice."""
    if cutoff <= spec.boundaries[0]:
        return EventOverview()
    if history is None or spec.term_groups:
        edges = tuple(stamp for stamp in spec.boundaries if stamp < cutoff) + (cutoff,)
        windows = [(edges, list(range(len(edges) - 1)))]
    else:
        windows = sample_windows(spec.boundaries, cutoff, ZoneInfo(timezone or "UTC"))
    counts: Counter[tuple[int, str]] = Counter()
    previews: list[EventOverviewPreview] = []
    queries = [replace(spec, boundaries=boundaries) for boundaries, _ in windows]
    if history is not None:
        overviews = await readable_overviews(history, queries)
    elif l1 is not None:
        overviews = [await l1.read_event_overview(query) for query in queries]
    else:
        return EventOverview(partial=True)
    for (boundaries, days), overview in zip(windows, overviews, strict=True):
        for row in overview.counts:
            counts[days[row.bucket], row.source] += row.count
        previews.extend(
            replace(row, bucket=days[row.bucket])
            for row in overview.previews
            if boundaries[0] <= row.timestamp < boundaries[-1]
        )
    return EventOverview(
        counts=[EventOverviewCount(day, source, count) for (day, source), count in counts.items()],
        previews=previews,
        partial=any(overview.partial for overview in overviews),
    )
