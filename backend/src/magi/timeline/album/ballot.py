"""Make a private ballot of bounded evidence choices and reconcile reordered votes."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime
import json
from typing import Any
from zoneinfo import ZoneInfo

from .groups import Link, Point
from .selection import LIMIT, Pick, for_model, ranked

# The candidate count alone cannot bound a prompt with multiple pairs of original labels.
_BYTE_BUDGET = 7_200


@dataclass(frozen=True)
class Ballot:
    payload: str
    refs: dict[str, Pick]


def rounds(choices: list[Pick]) -> int:
    if len(choices) > LIMIT or any(
        p.cue and (len(choices) > 1 or len(p.cue.links) > 1) for p in choices
    ):
        return 2
    return 1


def _point(point: Point, zone: ZoneInfo) -> dict[str, str]:
    value = {"at": datetime.fromtimestamp(point.timestamp, zone).strftime("%m-%d %H:%M")}
    if point.label:
        value["label"] = point.label
    if point.section:
        value["page"] = point.section
    return value


def _option(row: Pick, link: Link, zone: ZoneInfo) -> Pick:
    if not row.cue or link not in row.cue.links:
        raise ValueError("Unverified album evidence")
    return replace(
        row,
        timestamp=link.first.timestamp,
        event_id=link.first.event_id,
        day=datetime.fromtimestamp(link.first.timestamp, zone).date(),
        cue=replace(row.cue, links=(link,)),
    )


def _card(
    row: Pick, ref: str, zone: ZoneInfo, refs: dict[str, Pick], *, reverse: bool
) -> dict[str, Any]:
    cue = row.cue
    card: dict[str, Any] = {
        "ref": ref,
        "source": row.source,
        "text": row.text,
        "kind": cue.kind if cue else row.lane,
    }
    if not cue:
        refs[ref] = row
        card["day"] = row.day.strftime("%m-%d")
        return card
    card.update(records=cue.count, days=cue.days)
    if cue.kind in ("music", "genre"):
        card.update(tracks=cue.distinct, radio=cue.radio, search_artist_album=cue.directed)
    else:
        card["pages"] = cue.distinct
    if cue.baseline:
        card["frequency"] = cue.baseline
    pairs = cue.links[::-1] if reverse else cue.links
    for index, pair in enumerate(pairs):
        suffix = ("", "b", "c")[index]
        key = ref + suffix
        refs[key] = _option(row, pair, zone)
        evidence = {
            "relation": pair.relation,
            "first": _point(pair.first, zone),
            "last": _point(pair.last, zone),
        }
        if not suffix:
            card.update(evidence)
        else:
            card.setdefault("alternatives", []).append({"ref": key, **evidence})
    return card


def _encode(data: object) -> str:
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def shortlist(items: list[Pick], zone: ZoneInfo) -> list[Pick]:
    """Budget complete cards, never cut a pair or silently drop rows after consent."""
    eligible = for_model(items)
    costs = {
        row.event_id: 1 + len(_encode(_card(row, "R80", zone, {}, reverse=False)).encode())
        for row in eligible
    }
    if sum(costs.values()) + 2 <= _BYTE_BUDGET:
        return eligible
    # Interleave strong activities with personal records even when most of the latter
    # are near the maximum excerpt length. Keep chronological order in the result.
    priority = ranked(eligible, limit=len(eligible), shortlist=True, chronological=False)
    personal = [row for row in priority if row.lane != "activity"]
    activity = [row for row in priority if row.lane == "activity"]
    order: list[Pick] = []
    while personal or activity:
        order.extend(personal[:3])
        del personal[:3]
        if activity:
            order.append(activity.pop(0))
    remaining = _BYTE_BUDGET - 2
    accepted = set()
    for row in order:
        cost = costs[row.event_id]
        if cost <= remaining:
            accepted.add(row.event_id)
            remaining -= cost
    return [row for row in eligible if row.event_id in accepted]


def ballot(choices: list[Pick], zone: ZoneInfo, *, reverse: bool) -> Ballot:
    """Reassign IDs on every order, including alternatives within an activity."""
    ordered = choices[::-1] if reverse else choices
    if reverse and len(ordered) > 1 and len(ordered) % 2:
        # Simple reversal leaves the middle element at exactly the same index.
        m = len(ordered) // 2
        ordered[m], ordered[m + 1] = ordered[m + 1], ordered[m]
    refs: dict[str, Pick] = {}
    cards = [_card(row, f"R{i}", zone, refs, reverse=reverse) for i, row in enumerate(ordered, 1)]
    return Ballot(_encode(cards), refs)


def reconcile(choices: list[Pick], votes: list[list[Pick]]) -> list[Pick]:
    """Require a vote in every order. Never insert a selection the model did not make."""
    indexes: list[dict[tuple[str, ...], Pick]] = []
    for vote in votes:
        index: dict[tuple[str, ...], Pick] = {}
        for pick in vote:
            index.setdefault(pick.evidence, pick)
        indexes.append(index)
    if not indexes:
        return []
    result = []
    for row in choices:
        if not all(row.evidence in index for index in indexes):
            continue
        if row.cue:
            # Both views chose the subject. Resolve a focus tie by the precomputed
            # evidence order, strictly among the pairs that were actually chosen.
            voted = [index[row.evidence] for index in indexes]
            result.append(
                min(
                    voted,
                    key=lambda p: row.cue.links.index(p.cue.links[0]) if row.cue and p.cue else 0,
                )
            )
        else:
            result.append(row)
    return ranked(result, limit=LIMIT)
