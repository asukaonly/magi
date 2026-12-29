"""Choose distinct leads for individual factual questions without collapsing events."""

from __future__ import annotations

import re
import unicodedata
from typing import Any

from ..answer_support import requested_fact
from ..privacy_filter import parse_event_metadata
from .models import RetrievalPayload

# Only strip conventional copy labels. Amounts, dates, versions, and other
# changes inside the event text must remain distinct.
_COPY_LABEL = re.compile(r"\s+\(\d{1,3}\)$")
_HISTORY = re.compile(
    r"最近|最新|最早|每次|历次|所有|几次|多少次|第一次|最后一次|过去一周"
    r"|\b(?:latest|recent|earliest|every|first|last|all|how many|how often|history|compare)\b", re.I,
)


def is_single_fact(question: str, payload: RetrievalPayload) -> bool:
    """Leave event lists, temporal anchors and exhaustive operations in their original order."""
    trace = payload.trace
    shape = trace.get("recall_shape") or {}
    return (
        payload.resolved_mode == "exact_fact"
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


def has_strong_match(event: dict[str, Any]) -> bool:
    """Recognize a title hit or first-place agreement with substantial text overlap."""
    signals = event.get("retrieval_trace") or {}
    return bool(signals.get("quoted_phrase_hits")) or (
        signals.get("vector_rank") == signals.get("bm25_rank") == 1
        and float(signals.get("token_overlap") or 0) >= 0.5
    )


def _corroborated_neighbor(event: dict[str, Any]) -> bool:
    """Ranking only. The two paths must agree within the same reviewed variant."""
    if (
        event.get("reranker_backend") != "heuristic" or event.get("correction_status")
        or event.get("status") in {"conflicted", "contradicted"}
    ):
        return False
    signals = event.get("retrieval_trace") or {}
    return (signals.get("bm25_rank"), signals.get("vector_rank")) in ((1, 1), (1, 2), (2, 1))


def select_fact_leads(
    events: list[dict[str, Any]], question: str, payload: RetrievalPayload,
) -> list[dict[str, Any]]:
    """Prefer evidence of the requested field within the reviewed set.

    Semantic matches can justify inclusion, never an unconditional answer.
    Preserve reviewed/unreviewed boundaries and the original provenance.
    """
    if not is_single_fact(question, payload):
        return events
    trace = payload.trace
    requirement = requested_fact(question, trace)
    if requirement is None or not (requirement.field or requirement.attribute):
        return distinct_leads(events)
    slots = [
        i for i, item in enumerate(events)
        if item.get("reranker_backend") in {"heuristic", "cross_encoder"}
    ]
    levels = {i: requirement.assess(events[i]) for i in slots}
    trace["l1_support_counts"] = {
        k: sum(level == k for level in levels.values())
        for k in ("direct", "conditional", "contextual", "insufficient")
    }

    def priority(index: int) -> int:
        if levels[index] == "direct":
            return 0
        signals = events[index].get("retrieval_trace") or {}
        # A broad field cue (e.g. "in") in another event must not displace
        # a title match or a strong agreement between primary channels.
        if has_strong_match(events[index]):
            return 1
        if trace.get("query_expansion_count") and _corroborated_neighbor(events[index]):
            return 2
        if levels[index] == "conditional" and (signals.get("vector_rank") or 100) <= 10:
            return 2
        return 3

    order = sorted(slots, key=priority)
    if order != slots:
        selected = events.copy()
        for index, source in zip(slots, order, strict=True):
            selected[index] = events[source]
        events = selected
    return distinct_leads(events)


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
