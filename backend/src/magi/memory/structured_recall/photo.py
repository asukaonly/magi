"""Photo-specific structured recall expansion."""

from __future__ import annotations

from collections import Counter
from datetime import datetime
import re
from typing import Any

from ..archives.ports import ArchiveSearchRepository
from ..hybrid_retrieval.models import RetrievalPayload, RetrievalQuery
from ..hybrid_retrieval.recall_shape import RecallShape
from ..l1.source_facets import (
    extract_source_facets,
    normalize_facet_text,
)
from .facets import facet_coverage, read_facets, scoped_seeds
from .governance import EventIdBlocklist

PHOTO_LOCATION_FACETS = ("photo.primary_location", "photo.location_name", "photo.location_alias")
PHOTO_QUERY_LOCATION_FACETS = (*PHOTO_LOCATION_FACETS, "photo.retrieval_term")


async def expand_photo_structured_recall(
    *,
    l1_store: Any,
    request: RetrievalQuery,
    recall_shape: RecallShape,
    payload: RetrievalPayload,
    event_id_blocklist: EventIdBlocklist | None = None,
    archives: ArchiveSearchRepository | None = None,
) -> dict[str, Any] | None:
    """Expand an authorized location seed into matching photo observations."""
    if recall_shape.domain_hint != "photo" or recall_shape.desired_coverage != "exhaustive":
        return None
    if l1_store is None or not hasattr(l1_store, "find_events_by_source_facets"):
        return None

    aliases = _seed_location_aliases(scoped_seeds(payload.l1_events, request))
    facet_names = list(PHOTO_LOCATION_FACETS)
    if not aliases:
        aliases = _query_location_aliases(request.query)
        facet_names = list(PHOTO_QUERY_LOCATION_FACETS)
    if not aliases:
        return None

    events, incomplete = await read_facets(
        l1_store, request=request, names=facet_names, aliases=aliases,
        archives=archives, trace=payload.trace, event_id_blocklist=event_id_blocklist, multiplier=20,
    )
    if not events:
        return None

    items = [_event_to_item(event) for event in events]
    counts = [item["photo_count"] for item in items if item["photo_count"] is not None]
    by_year = Counter(_year_from_timestamp(item["timestamp"]) for item in items)
    by_year.pop(None, None)

    max_items = max(int(request.limit or 10), 20)
    returned_items = items[:max_items]

    return {
        "domain": "photo",
        "operation": recall_shape.operation,
        "title": "Photo structured recall",
        "coverage": facet_coverage(
            items, returned=len(returned_items), incomplete=incomplete, metric="photo_count",
            scope={"facet_names": facet_names, "alias_count": len(aliases)},
        ),
        "summary": {"photo_count": None} if incomplete else {
            "session_count": len(items),
            "photo_count": sum(counts) if len(counts) == len(items) else None,
            "first_timestamp": min(item["timestamp"] for item in items),
            "last_timestamp": max(item["timestamp"] for item in items),
            "by_year": dict(sorted(by_year.items())),
        },
        "items": returned_items,
    }


def _seed_location_aliases(events: list[dict[str, Any]]) -> set[str]:
    primary: set[str] = set()
    aliases: set[str] = set()
    for event in events:
        for facet in extract_source_facets(event):
            if facet.facet_name not in PHOTO_LOCATION_FACETS:
                continue
            normalized = facet.normalized_text_value or normalize_facet_text(facet.text_value)
            if not normalized:
                continue
            if facet.facet_name == "photo.primary_location":
                primary.add(normalized)
            else:
                aliases.add(normalized)
    if not primary:
        return aliases
    return primary | {alias for alias in aliases if any(alias.startswith(f"{main} ") for main in primary)}


def _query_location_aliases(query: str) -> set[str]:
    aliases: set[str] = set()
    for candidate in _iter_query_location_candidates(query):
        normalized = normalize_facet_text(candidate)
        if not _is_selective_query_alias(normalized):
            continue
        aliases.add(normalized)
    return aliases


def _iter_query_location_candidates(query: str) -> list[str]:
    text = str(query or "").strip()
    if not text:
        return []

    candidates: list[str] = []
    patterns = (
        r"(?:在|去|到|于)\s*([^，。！？?、,]{1,48}?)(?:拍|照|照片|相片|图片|$)",
        r"\b(?:in|at|near|around)\s+([a-z][a-z0-9\s.'-]{1,80}?)(?=\s+(?:photo|photos|picture|pictures|shot|shots|take|took|taken|$))",
    )
    for pattern in patterns:
        candidates.extend(match.group(1).strip() for match in re.finditer(pattern, text, re.I))
    return candidates


def _is_selective_query_alias(alias: str) -> bool:
    if not alias or len(alias) < 2:
        return False
    blocked = {
        "照片",
        "图片",
        "相片",
        "什么",
        "什么照片",
        "photo",
        "photos",
        "picture",
        "pictures",
    }
    return alias not in blocked


def _event_to_item(event: dict[str, Any]) -> dict[str, Any]:
    photo_count = None
    for facet in extract_source_facets(event):
        if facet.facet_name == "photo.count" and facet.numeric_value is not None:
            photo_count = max(int(facet.numeric_value), 0)
            break
    return {
        "event_id": str(event.get("event_id") or ""),
        "timestamp": float(event.get("timestamp") or 0.0),
        "source": str(event.get("source") or ""),
        "content": str(event.get("content") or ""),
        "photo_count": photo_count,
        **({"archived": True} if event.get("archived") else {}),
    }


def _year_from_timestamp(timestamp: float) -> int | None:
    if timestamp <= 0:
        return None
    return datetime.fromtimestamp(timestamp).year


__all__ = ["expand_photo_structured_recall"]
