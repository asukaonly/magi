"""Compare observed-day shares within a source account, with no cross-month text projection."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from zoneinfo import ZoneInfo

from ...memory.l2.experiences.curation import digest
from .groups import Band, Group
from .observations import Kind, Observation, Stream

_MIN_DAYS = 7
_MIN_SPAN = 14
Subject = tuple[Kind, str]


def history_start(start: float, zone: ZoneInfo) -> float | None:
    """Start of the preceding three calendar months in the reader's time zone."""
    current = datetime.fromtimestamp(start, zone)
    year = current.year - (current.month <= 3)
    if year < 1:
        return None
    return datetime(year, (current.month - 4) % 12 + 1, 1, tzinfo=zone).timestamp()


@dataclass
class _Month:
    days: set[date] = field(default_factory=set)
    subjects: dict[Subject, set[date]] = field(default_factory=lambda: defaultdict(set))
    evidence: list[str] = field(default_factory=list)

    def add(self, row: Observation) -> None:
        self.days.add(row.day)
        self.subjects[row.kind, row.subject].add(row.day)
        if row.genre:
            self.subjects["genre", row.genre.casefold()].add(row.day)
        self.evidence.append(str(row))

    def sufficient(self) -> bool:
        return len(self.days) >= _MIN_DAYS and (max(self.days) - min(self.days)).days >= _MIN_SPAN


def _months(rows: list[Observation]) -> dict[tuple[Stream, date], _Month]:
    months: dict[tuple[Stream, date], _Month] = defaultdict(_Month)
    for row in rows:
        if row.origin != "radio":
            months[row.stream, row.day.replace(day=1)].add(row)
    return months


def comparable(rows: list[Observation], groups: list[Group]) -> bool:
    """Avoid reading history when the current period cannot support a comparison."""
    streams = {group.anchor.stream for group in groups}
    return any(
        stream in streams and month.sufficient() for (stream, _), month in _months(rows).items()
    )


def _band(subject: Subject, current: _Month, previous: list[_Month]) -> Band | None:
    recent = len(current.subjects.get(subject, ()))
    if recent < 2:
        return None
    history = [len(month.subjects.get(subject, ())) for month in previous]
    now = recent / len(current.days)
    before = sum(history) / sum(len(month.days) for month in previous)
    # A burst of requests on a single day must not drive the comparison.
    if now >= 2 * before and now - before >= 0.10:
        return "higher"
    if sum(n > 0 for n in history) >= 2 and sum(history) >= 4:
        return "familiar"
    return None


def compare_groups(
    groups: list[Group], current: list[Observation], previous: list[Observation]
) -> list[Group]:
    """Change rank only with two well-covered prior months in the same stream."""
    now = _months(current)
    history = _months(previous)
    qualified: dict[Stream, list[_Month]] = defaultdict(list)
    for (stream, _), prior_month in history.items():
        if prior_month.sufficient():
            qualified[stream].append(prior_month)
    revisions: dict[Stream, str] = {}
    results: list[Group] = []
    for group in groups:
        stream = group.anchor.stream
        month = now.get((stream, group.anchor.day.replace(day=1)))
        prior = qualified[stream]
        if not month or not month.sufficient() or len(prior) < 2:
            results.append(group)
            continue
        if stream not in revisions:
            revisions[stream] = digest(sorted(row for m in [month, *prior] for row in m.evidence))
        cue = group.cue
        band = _band((cue.kind, group.subject), month, prior)
        adjustment = {"higher": 3, "familiar": -1}.get(band, 0) if band else 0
        updated = replace(
            cue,
            baseline=band,
            revision=digest([cue.revision, revisions[stream]]),
            strength=cue.strength + adjustment,
        )
        results.append(replace(group, cue=updated))
    return results
