"""Choose distinct leads for individual factual questions without collapsing events."""

from __future__ import annotations

import re
import unicodedata
from typing import Any

from ..privacy_filter import parse_event_metadata
from .models import RetrievalPayload

# Only strip conventional copy labels. Amounts, dates, versions, and other
# changes inside the event text must remain distinct.
_COPY_LABEL = re.compile(r"\s+\(\d{1,3}\)$")


def is_single_fact(payload: RetrievalPayload) -> bool:
    """Leave event lists, temporal anchors and exhaustive operations in their original order."""
    trace = payload.trace
    shape = trace.get("recall_shape") or {}
    return (
        payload.resolved_mode == "exact_fact"
        and shape.get("operation", "search") == "search"
        and shape.get("desired_coverage") != "exhaustive"
        and shape.get("freshness") != "current"
        and not trace.get("indexical_resolved")
    )


def _group_key(event: dict[str, Any]) -> tuple[str, ...] | None:
    source = str(event.get("source") or "")
    if not source or source == "chat" or event.get("session_id") or event.get("correction_status"):
        return None
    content = " ".join(unicodedata.normalize("NFKC", str(event.get("content") or "")).split())
    if not content:
        return None
    meta = parse_event_metadata(event.get("metadata_json") or event.get("metadata"))
    return (
        source, str(meta.get("source_connection_id") or ""), str(meta.get("source_id") or ""),
        str(meta.get("source_object_version") or ""), _COPY_LABEL.sub("", content),
    )


def has_strong_match(event: dict[str, Any]) -> bool:
    """Recognize a title hit or first-place agreement with substantial text overlap."""
    signals = event.get("retrieval_trace") or {}
    return bool(signals.get("quoted_phrase_hits")) or (
        signals.get("vector_rank") == signals.get("bm25_rank") == 1
        and float(signals.get("token_overlap") or 0) >= 0.5
    )


def distinct_leads(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Promote one representative per source/text group within reviewed slots.

    Unreviewed hits keep their position. The full tail remains available for
    subsequent pages and for evidence checks on the individual originals.
    """
    groups: set[tuple[str, ...]] = set()
    slots: list[int] = []
    representatives: list[dict[str, Any]] = []
    repeats: list[dict[str, Any]] = []
    for index, event in enumerate(events):
        if event.get("reranker_backend") in (None, "noop"):
            continue
        key = _group_key(event)
        if not key:
            continue
        slots.append(index)
        if key in groups:
            repeats.append(event)
        else:
            groups.add(key)
            representatives.append(event)
    if not repeats:
        return events
    result = events.copy()
    for index, item in zip(slots, representatives + repeats, strict=True):
        result[index] = item
    return result
