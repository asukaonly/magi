"""Read governed originals for a local calendar interval, independent of preview sampling."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from .personal_history import Event, PersonalHistory


@dataclass(frozen=True, slots=True)
class ReviewPeriod:
    """A half-open interval. Local dates, not a number of seconds, set the boundaries."""

    start: float
    end: float
    zone: ZoneInfo
    rolling: bool = False

    @classmethod
    def between(cls, first: date, stop: date, zone: ZoneInfo) -> ReviewPeriod:
        start = datetime.combine(first, time.min, zone).timestamp()
        end = datetime.combine(stop, time.min, zone).timestamp()
        if end <= start:
            raise ValueError("Review requires at least one local day")
        return cls(start, end, zone)

    @classmethod
    def month(cls, day: date, zone: ZoneInfo) -> ReviewPeriod:
        first = day.replace(day=1)
        stop = date(day.year + (day.month == 12), day.month % 12 + 1, 1)
        return cls.between(first, stop, zone)

    @classmethod
    def recent(cls, today: date, zone: ZoneInfo) -> ReviewPeriod:
        interval = cls.between(today - timedelta(days=29), today + timedelta(days=1), zone)
        return replace(interval, rolling=True)

    def current(self, now: float) -> bool:
        return not self.rolling or self == self.recent(
            datetime.fromtimestamp(now, self.zone).date(), self.zone
        )


@dataclass(frozen=True, slots=True)
class SourceCoverage:
    scanned: int
    partial: bool


async def read_source_period(
    history: PersonalHistory,
    period: ReviewPeriod,
    *,
    source: str,
    cutoff: float,
    pages: int,
    consume: Callable[[Event], None],
    connection: str | None = None,
) -> SourceCoverage:
    """Stream a bounded source independently through the owner's archive and device gates.

    Callers fence the entire multi-source read with the current governance revision.
    The consumer projects each original immediately so raw payloads do not accumulate.
    """
    if not source.strip() or pages < 1 or (connection is not None and not connection.strip()):
        raise ValueError("A source and a positive page budget are required")
    end = min(period.end, cutoff)
    if end <= period.start:
        return SourceCoverage(0, False)
    cursor = None
    seen: set[str] = set()
    partial = False
    for _ in range(pages):
        records, cursor, incomplete = await history.page(
            start=period.start,
            end=end,
            source_type=source,
            source_connection_id=connection,
            limit=100,
            cursor=cursor,
            include_archived=True,
        )
        partial |= incomplete
        for record in records:
            key = record["event_id"]
            if key in seen:
                continue
            if record["source"] != source or not period.start <= record["timestamp"] < end:
                partial = True
                continue
            if connection is not None:
                metadata = record.get("metadata_json")
                if (
                    not isinstance(metadata, dict)
                    or metadata.get("source_connection_id") != connection
                ):
                    partial = True
                    continue
            seen.add(key)
            consume(record)
        if not cursor:
            break
    return SourceCoverage(len(seen), partial or bool(cursor))
