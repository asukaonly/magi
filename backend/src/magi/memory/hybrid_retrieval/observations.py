"""Bind comparable observations to complete original records and trustworthy times."""

from __future__ import annotations

import math
import time
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, Field, ValidationError

from ..fact_literals import literal_span, original_revision
from ..privacy_filter import parse_event_metadata


def observation_timestamp(event: dict[str, Any]) -> float | None:
    """Use comparable occurrence times only, never modification or ingestion time."""
    timestamp = event.get("timestamp")
    if (not isinstance(timestamp, (int, float)) or isinstance(timestamp, bool) or not math.isfinite(timestamp)
            or timestamp <= 0 or timestamp > time.time()):
        return None
    metadata = parse_event_metadata(event.get("metadata") or event.get("metadata_json"))
    snapshot = metadata.get("activity_snapshot")
    provenance = snapshot.get("provenance") if isinstance(snapshot, dict) else None
    basis = provenance.get("capture_time_source") if isinstance(provenance, dict) else None
    if (str(basis or metadata.get("time_basis")) in {"modified", "file_mtime", "unknown", "imported"}
            or str(metadata.get("time_confidence")) in {"low", "unknown"}):
        return None
    return timestamp


@dataclass(frozen=True, slots=True)
class ObservationSelection:
    """A complete comparison can still have no unique latest value."""

    events: list[dict[str, Any]]
    latest: dict[str, Any] | None


class _Reading(BaseModel):
    idx: int
    value: str


class _Series(BaseModel):
    subject: str = Field(min_length=1)
    property: str = Field(min_length=1)
    readings: list[_Reading]


class _Comparison(BaseModel):
    series: list[_Series]
    excluded: list[int]


def bind_observations(
    response: dict[str, Any], events: list[dict[str, Any]], *, content_cap: int,
) -> ObservationSelection | None:
    """Only a complete partition of the visible originals can establish recency."""
    try:
        review = _Comparison.model_validate(response, strict=True)
    except ValidationError:
        return None
    readings = [row for group in review.series for row in group.readings]
    indices = review.excluded + [row.idx for row in readings]
    if sorted(indices) != list(range(1, len(events) + 1)):
        return None
    if any(not isinstance(e.get("content"), str) or len(e["content"]) > content_cap for e in events):
        return None
    matches: list[tuple[float, dict[str, Any], tuple[int, int]]] = []
    for row in readings:
        event = events[row.idx - 1]
        span = literal_span(event["content"], row.value, "text")
        if not span or not isinstance(event.get("event_id"), str) or not event["event_id"]:
            return None
        matches.append((observation_timestamp(event) or 0, event, (span[2], span[3])))

    matches.sort(key=lambda item: item[0], reverse=True)
    originals = [event for _, event, _ in matches]
    if (
        len(review.series) != 1 or not matches or not matches[-1][0]
        or (len(matches) > 1 and matches[0][0] == matches[1][0])
        or len({e["event_id"] for e in originals}) != len(matches)
    ):
        return ObservationSelection(originals, None)
    when, first, (a, b) = matches[0]
    return ObservationSelection(originals, {
        "ref": first["event_id"], "revision": original_revision(first["content"]),
        "timestamp": when, "value": [a, b],
    })


def latest_is_visible(
    anchor: dict[str, Any], events: list[dict[str, Any]], findings: list[dict[str, Any]],
) -> bool:
    """Recheck the winner after merging, paging, truncation and governance."""
    if not anchor or not findings:
        return False
    first = findings[0]
    ref = anchor["ref"]
    matches = [event for event in events if event.get("event_id") == ref]
    if len(matches) != 1 or sum(item.get("memory_ref") == ref for item in findings) != 1:
        return False
    event = matches[0]
    text = event.get("content")
    return (
        first.get("memory_ref") == ref and first.get("kind") == "event" and first.get("origin") == "memory"
        and not first.get("truncated") and isinstance(text, str) and first.get("statement") == text.strip()
        and original_revision(text) == anchor["revision"] and observation_timestamp(event) == anchor["timestamp"]
        and all(row.get("status") not in {"conflicted", "contradicted"}
                and row.get("correction_status") not in {"later_corrected", "unknown"} for row in (event, first))
    )
