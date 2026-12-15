"""Aggregate visible originals across storage tiers under one owner snapshot."""
from __future__ import annotations

from bisect import bisect_right
from collections import Counter, defaultdict
from dataclasses import replace

from ..core.persistence_errors import PersistenceUnavailableError
from ..events.source_activity_snapshot import activity_snapshot_from_metadata
from .history_governance import governance_revision, needs_withdrawal_checks
from .history_scan import HistoryScan
from .hybrid_retrieval.retained_scope import current_retained_scope
from .l1.overview_contracts import EventOverview, EventOverviewCount, EventOverviewPreview, EventOverviewQuery
from .l1.ports import EventHistoryQuery
from .personal_history import Event, HistoryChanged, PersonalHistory


def _priority(item: EventOverviewPreview) -> tuple[float, float, str]:
    return -item.importance_score, -item.timestamp, item.event_id


class _Window:
    """Retain a small source-diverse sample and exact counts independently."""

    def __init__(self, query: EventOverviewQuery) -> None:
        self.query = query
        self.counts: Counter[tuple[int, str]] = Counter()
        self.top: dict[tuple[int, str], list[EventOverviewPreview]] = defaultdict(list)
        self.groups = [tuple(term.casefold() for term in group) for group in query.term_groups if group]

    def _offer(self, candidate: EventOverviewPreview) -> None:
        entries = self.top[candidate.bucket, candidate.source]
        entries.append(candidate)
        entries.sort(key=_priority)
        del entries[self.query.previews_per_bucket:]

    def merge(self, active: EventOverview) -> None:
        for count in active.counts:
            self.counts[count.bucket, count.source] += count.count
        for row in active.previews:
            self._offer(row)

    def add(self, event: Event) -> None:
        if event["l1_retrieval_scope"] not in self.query.retrieval_scopes:
            return
        if self.groups:
            text = (event["content"] + " " + event["source"]).casefold()
            if not all(any(term in text for term in group) for group in self.groups):
                return
        bucket = bisect_right(self.query.boundaries, event["timestamp"]) - 1
        if not 0 <= bucket < len(self.query.boundaries) - 1:
            return
        self.counts[bucket, event["source"]] += 1
        if not self.query.previews_per_bucket:
            return
        snapshot = activity_snapshot_from_metadata(event.get("metadata_json"))
        self._offer(EventOverviewPreview(
            bucket, event["event_id"], event["timestamp"], event["source"],
            str(snapshot.get("title") or "")[:160], str(snapshot.get("summary") or event["content"])[:400],
            event.get("importance_score") or 0.0,
        ))

    def result(self, partial: bool) -> EventOverview:
        result = EventOverview(
            counts=[EventOverviewCount(*key, count) for key, count in sorted(self.counts.items())],
            partial=partial,
        )
        ranked: dict[int, list[tuple[int, EventOverviewPreview]]] = defaultdict(list)
        for (bucket, _source), entries in self.top.items():
            ranked[bucket].extend(enumerate(entries))
        for bucket in sorted(ranked):
            candidates = sorted(ranked[bucket], key=lambda pair: (pair[0], _priority(pair[1])))
            result.previews.extend(item for _, item in candidates[:self.query.previews_per_bucket])
        return result


async def readable_overviews(
    history: PersonalHistory, queries: list[EventOverviewQuery], *, include_archived: bool = True,
) -> list[EventOverview]:
    """Aggregate adjacent windows under one owner snapshot and optional archive pass."""
    if not queries:
        return []
    starts = [query.boundaries[0] for query in queries]
    if any(left.boundaries[-1] != right for left, right in zip(queries[:-1], starts[1:], strict=True)):
        raise ValueError("History overview windows must be contiguous")
    end = queries[-1].boundaries[-1]
    scope = EventHistoryQuery(history.user_id, watermark=0, start=starts[0], end=end)
    scan = HistoryScan(history, scope, archived=include_archived, store=None)
    windows = [_Window(query) for query in queries]
    memory = history.memory
    try:
        revision = await governance_revision(memory)
        await scan.pin()
        aggregate = (
            scan.generation is not None and history.client_id == "local-owner"
            and current_retained_scope() is None and memory.l1.supports_owner_overview()
            and not await needs_withdrawal_checks(memory, starts[0], end)
        )
        if aggregate:
            for window in windows:
                active = await memory.l1.read_event_overview(replace(
                    window.query, owner_id=history.user_id, watermark=scan.scope.watermark,
                ))
                window.merge(active)
                scan.partial |= active.partial
        async for row in scan.overview_rows(include_active=not aggregate):
            windows[bisect_right(starts, row["timestamp"]) - 1].add(row)
        await scan.verify()
        if revision != await governance_revision(memory):
            raise HistoryChanged
    except (HistoryChanged, NotImplementedError, PersistenceUnavailableError):
        # Never release unverified counts after a concurrent clear or owner failure.
        return [EventOverview(partial=True) for _ in windows]
    return [window.result(scan.partial) for window in windows]
