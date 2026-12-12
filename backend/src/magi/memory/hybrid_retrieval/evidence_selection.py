"""Choose distinct leads for individual factual questions without collapsing events."""

from __future__ import annotations

import re
import unicodedata
from typing import Any

from ..privacy_filter import parse_event_metadata

# Only strip conventional copy labels. Amounts, dates, versions, and other
# changes inside the event text must remain distinct.
_COPY_LABEL = re.compile(r"\s+\(\d{1,3}\)$")
_HISTORY = re.compile(
    r"最近|最新|最早|每次|历次|所有|几次|多少次|第一次|最后一次|过去一周"
    r"|\b(?:latest|recent|earliest|every|first|last|all|how many|how often|history|compare)\b", re.I,
)


def is_single_fact(question: str, trace: dict[str, Any]) -> bool:
    """Leave event lists, temporal anchors and exhaustive operations in their original order."""
    shape = trace.get("recall_shape") or {}
    return (
        trace.get("query_mode") == "exact_fact"
        and shape.get("operation", "search") == "search"
        and shape.get("desired_coverage") != "exhaustive"
        and shape.get("freshness") != "current"
        and not trace.get("indexical_resolved")
        and not _HISTORY.search(question)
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
