"""Build candidate memories with verifiable pairs, before ranking or losing repeats."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from itertools import pairwise
from typing import Literal

from ...memory.l2.experiences.curation import digest
from .observations import Kind, Observation, Stream


Band = Literal["higher", "familiar"]


@dataclass(frozen=True, slots=True)
class Point:
    event_id: str
    timestamp: float
    label: str


@dataclass(frozen=True, slots=True)
class Link:
    relation: Literal["return", "change", "span"]
    first: Point
    last: Point


@dataclass(frozen=True, slots=True)
class Cue:
    kind: Kind
    count: int
    days: int
    distinct: int
    radio: int
    directed: int
    links: tuple[Link, ...]
    # Bind even non-highlighted originals. Never serialize this structure wholesale.
    members: tuple[str, ...]
    revision: str
    strength: int
    baseline: Band | None = None


@dataclass(frozen=True, slots=True)
class Group:
    anchor: Observation
    subject: str
    title: str
    cue: Cue


def _point(row: Observation) -> Point:
    return Point(row.event_id, row.timestamp, row.label)


def _links(rows: list[Observation], kind: Kind) -> tuple[Link, ...]:
    options: list[Link] = []
    if kind in ("music", "genre"):
        tracks: dict[str, list[Observation]] = defaultdict(list)
        for row in rows:
            tracks[row.object_id].append(row)
        # Preserve a return on a later day ahead of repeats inside one session.
        returns = sorted(
            (
                (track[0], track[-1])
                for track in tracks.values()
                if track[0].label == track[-1].label
                and track[-1].timestamp - track[0].timestamp >= 300
            ),
            key=lambda pair: (pair[0].day == pair[1].day, pair[0].timestamp),
        )
        options.extend(Link("return", _point(a), _point(b)) for a, b in returns[:2])
    if kind == "project":
        tagged = [row for row in rows if row.label]
        transitions = [
            (a, b) for a, b in pairwise(tagged) if a.label != b.label and b.timestamp > a.timestamp
        ]
        for a, b in sorted(transitions, key=lambda pair: pair[1].timestamp - pair[0].timestamp)[:2]:
            options.append(Link("change", _point(a), _point(b)))
    first, last = rows[0], rows[-1]
    if not options or (
        first.label and last.label and first.label != last.label and kind in ("music", "genre")
    ):
        options.append(Link("span", _point(first), _point(last)))
    return tuple(options)


def _group(rows: list[Observation], kind: Kind, subject: str, title: str) -> Group | None:
    if len(rows) < 2:
        return None
    rows.sort(key=lambda r: (r.timestamp, r.event_id))
    count = len(rows)
    days = len({r.day for r in rows})
    distinct = len({r.object_id for r in rows})
    radio = sum(r.origin == "radio" for r in rows)
    directed = sum(r.origin in ("artist", "album", "search") for r in rows)
    if rows[-1].timestamp - rows[0].timestamp < 300:
        return None
    links = _links(rows, kind)
    if kind in ("project", "reading"):
        if days < 2 or distinct < 2 or (count < 3 and links[0].relation != "change"):
            return None
    elif kind == "genre":
        if days < 3 or distinct < 3 or count - radio < 3:
            return None
    elif count - radio < 2:
        # Consecutive radio tracks and passive completions are not deliberate choices.
        return None
    elif not (
        days >= 2
        or (distinct >= 3 and directed >= 2)
        or (links[0].relation == "return" and directed >= 1)
    ):
        return None
    strength = (
        4 * (links[0].relation != "span")
        + 2 * min(days, 3)
        + min(directed, 3)
        + min(distinct, 3)
        - (2 if radio * 2 >= count else 0)
    )
    members = tuple(r.event_id for r in rows)
    return Group(
        rows[0],
        subject,
        title,
        Cue(
            kind,
            count,
            days,
            distinct,
            radio,
            directed,
            links,
            members,
            digest([str(r) for r in rows]),
            strength,
        ),
    )


def group_observations(events: list[Observation]) -> list[Group]:
    """Group within a single device-visible source connection and browser profile."""
    subjects: dict[tuple[Stream, Kind, str], list[Observation]] = defaultdict(list)
    unique = {event.event_id: event for event in events}
    for row in unique.values():
        subjects[row.stream, row.kind, row.subject].append(row)
    groups: list[Group] = []
    used: set[str] = set()
    for (_, kind, subject), rows in subjects.items():
        if group := _group(
            rows, kind, subject, min(rows, key=lambda r: (r.timestamp, r.event_id)).title
        ):
            groups.append(group)
            used.update(group.cue.members)
    # Use only an explicit genre declaration. Artist names, aliases and search tags
    # are not genre claims. Exclude rows already represented by a stronger artist.
    genres: dict[tuple[Stream, str], list[Observation]] = defaultdict(list)
    for row in unique.values():
        if row.event_id not in used and row.genre:
            genres[row.stream, row.genre.casefold()].append(row)
    for (_, genre), rows in genres.items():
        if group := _group(rows, "genre", genre, rows[0].genre or genre):
            groups.append(group)
    return sorted(groups, key=lambda g: (g.anchor.timestamp, g.anchor.event_id))
