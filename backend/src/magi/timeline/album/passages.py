"""Original-only reading units. The editor may group records but cannot add facts."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from .material import Original

MAX_PASSAGES = 10
MAX_MEMBERS = 5
Passage = tuple[Original, ...]
Passages = tuple[Passage, ...]


def _day(row: Original, zone: ZoneInfo) -> str:
    return datetime.fromtimestamp(row.timestamp, zone).date().isoformat()


def _worth_reading(group: Passage, zone: ZoneInfo) -> bool:
    if any(row.family != "music" for row in group):
        return True
    # A one-off play or an autoplay queue cannot carry a standalone passage.
    first: dict[str, Original] = {}
    for row in group:
        fact = row.fact
        if fact.weak:
            continue
        for key in (fact.object_key, fact.artist_key):
            if key:
                start = first.setdefault(key, row)
                if row.timestamp - start.timestamp >= 300 and _day(row, zone) != _day(start, zone):
                    return True
    return False


def problems(raw: dict[str, Any], *, count: int) -> list[str]:
    """Never include user input or model output in validation or repair text."""
    groups = raw.get("passages")
    if set(raw) != {"passages"} or not isinstance(groups, list) or len(groups) > MAX_PASSAGES:
        return ['Use only the "passages" key with zero to ten arrays.']
    used: set[int] = set()
    for group in groups:
        if not isinstance(group, list) or not 1 <= len(group) <= MAX_MEMBERS:
            return ["Each passage must contain one to five references."]
        for ref in group:
            if type(ref) is not int or not 1 <= ref <= count or ref in used:
                return ["Use each given positive integer reference at most once."]
            used.add(ref)
    return []


def resolve(raw: dict[str, Any], rows: Passage, zone: ZoneInfo) -> Passages:
    """Keep the requested passage order and show the original chronology within each."""
    if problems(raw, count=len(rows)):
        raise ValueError("Invalid review references")
    groups = (tuple(rows[index - 1] for index in sorted(refs)) for refs in raw["passages"])
    return tuple(group for group in groups if _worth_reading(group, zone))


def _spread(rows: list[Original], zone: ZoneInfo) -> Passage:
    first_per_day: dict[str, Original] = {}
    for row in rows:
        first_per_day.setdefault(_day(row, zone), row)
    samples = list(first_per_day.values())
    if len(samples) > MAX_MEMBERS:
        return tuple(
            samples[round(i * (len(samples) - 1) / (MAX_MEMBERS - 1))] for i in range(MAX_MEMBERS)
        )
    return tuple(samples)


def local_passages(rows: Passage, zone: ZoneInfo) -> Passages:
    """A small offline index of owner words and verified returns, without a model."""
    buckets: dict[tuple[str, str], list[Original]] = defaultdict(list)
    for row in rows:
        fact = row.fact
        if fact.weak:
            continue
        if fact.kind == "words":
            key = fact.text.casefold()
        else:
            key = fact.object_key or row.event_id
        buckets[row.family, key].append(row)

    ranked: list[tuple[int, Passage]] = []
    artists: dict[str, list[Original]] = defaultdict(list)
    for bucket in buckets.values():
        group = _spread(bucket, zone)
        first = group[0]
        if not _worth_reading(group, zone):
            for row in bucket:
                if row.fact.artist_key:
                    artists[row.fact.artist_key].append(row)
            continue
        if first.family in ("notes", "chat"):
            priority = 0 if len(group) > 1 else 1
        elif len(group) > 1 or first.fact.kind in ("directions", "search"):
            priority = 2
        elif first.family == "git" and first.fact.detail:
            priority = 3
        else:
            continue
        ranked.append((priority, group))
    # Prefer the track if it returned. Remaining tracks may show a return
    # to one verified artist without reusing any of those originals.
    for tracks in artists.values():
        group = _spread(sorted(tracks, key=lambda row: row.timestamp), zone)
        if _worth_reading(group, zone):
            ranked.append((2, group))
    ranked.sort(key=lambda pair: (pair[0], -pair[1][-1].timestamp))
    return tuple(
        sorted((group for _, group in ranked[:MAX_PASSAGES]), key=lambda g: g[0].timestamp)
    )


def views(groups: Passages) -> list[list[dict[str, Any]]]:
    """Expose just the authorized labels and day links. Never serialize private keys."""
    return [
        [
            {
                "event_id": row.event_id,
                "timestamp": row.timestamp,
                "source": row.source,
                "kind": row.fact.kind,
                "text": row.fact.text,
                "detail": row.fact.detail,
                "origin": row.fact.origin,
                "album": row.fact.album,
            }
            for row in group
        ]
        for group in groups
    ]
