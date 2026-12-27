"""Portable normalization of explicitly declared structured observation fields."""

from __future__ import annotations

import json
import math
import re
import time
import unicodedata
from dataclasses import dataclass
from typing import Any

from .events import MemoryEvent

# Candidate fields for a source browser. The host rechecks the actual presentation after governance.
SOURCE_LABEL_FACETS = (
    "music.track", "music.artist", "music.album", "browser.title", "browser.domain",
    "photo.primary_location", "photo.location_name",
)

_MAX_FACETS = 128
_MAX_VALUE = 4096


@dataclass(frozen=True)
class SourceFacet:
    event_id: str
    source: str
    facet_name: str
    text_value: str | None = None
    normalized_text_value: str | None = None
    numeric_value: float | None = None
    timestamp_value: float | None = None
    json_value: str | None = None
    created_at: float = 0.0


def normalize_facet_text(value: str | None) -> str:
    """Normalize source text for exact-ish facet lookup."""
    if value is None:
        return ""
    text = unicodedata.normalize("NFKC", str(value)).casefold()
    text = re.sub(r"[^\w\s\u4e00-\u9fff]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def extract_source_facets(event: MemoryEvent | dict[str, Any]) -> list[SourceFacet]:
    """Extract rebuildable source facets from an L1 event."""
    return _dedupe_facets(declared_source_facets(event))


def declared_source_facets(event: MemoryEvent | dict[str, Any]) -> list[SourceFacet]:
    """Read bounded declarations before retrieval normalization collapses distinct text."""
    event_dict = event.to_dict() if isinstance(event, MemoryEvent) else dict(event)
    event_id = str(event_dict.get("event_id") or "").strip()
    if not event_id:
        return []
    metadata = _metadata_from_event_dict(event_dict)
    source = str(event_dict.get("source") or metadata.get("source") or "").strip()
    created_at = time.time()
    return _extract_contract_source_facets(
        event_id=event_id,
        source=source,
        metadata=metadata,
        created_at=created_at,
    )


def _extract_contract_source_facets(
    *,
    event_id: str,
    source: str,
    metadata: dict[str, Any],
    created_at: float,
) -> list[SourceFacet]:
    raw_facets = metadata.get("source_facets")
    if isinstance(raw_facets, dict):
        raw_facets = [raw_facets]
    if not isinstance(raw_facets, list):
        return []

    facets: list[SourceFacet] = []
    for raw in raw_facets[:_MAX_FACETS]:
        if not isinstance(raw, dict):
            continue
        facet_name = _clean_text(raw.get("name") or raw.get("facet_name"))
        if not facet_name or not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_.-]{0,95}", facet_name):
            continue
        text_value = _clean_text(raw.get("text") if "text" in raw else raw.get("text_value"))
        numeric_value = _coerce_float(
            raw.get("numeric") if "numeric" in raw else raw.get("numeric_value")
        )
        timestamp_value = _coerce_float(
            raw.get("timestamp") if "timestamp" in raw else raw.get("timestamp_value")
        )
        json_value = raw.get("json") if "json" in raw else raw.get("json_value")
        if json_value is not None and not isinstance(json_value, str):
            try:
                json_value = json.dumps(json_value, ensure_ascii=False, sort_keys=True, allow_nan=False)
            except (TypeError, ValueError):
                json_value = None
        json_text = _clean_text(json_value)
        if (
            text_value is None
            and numeric_value is None
            and timestamp_value is None
            and json_text is None
        ):
            continue
        facets.append(
            SourceFacet(
                event_id=event_id,
                source=source,
                facet_name=facet_name,
                text_value=text_value,
                normalized_text_value=normalize_facet_text(text_value) or None,
                numeric_value=numeric_value,
                timestamp_value=timestamp_value,
                json_value=json_text,
                created_at=created_at,
            )
        )
    return facets


def _metadata_from_event_dict(event: dict[str, Any]) -> dict[str, Any]:
    metadata = event.get("metadata_json")
    if metadata is None:
        metadata = event.get("metadata")
    if isinstance(metadata, str):
        try:
            parsed = json.loads(metadata)
            return parsed if isinstance(parsed, dict) else {}
        except json.JSONDecodeError:
            return {}
    return metadata if isinstance(metadata, dict) else {}


def _clean_text(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    return text if 0 < len(text) <= _MAX_VALUE else None


def _coerce_float(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _dedupe_facets(facets: list[SourceFacet]) -> list[SourceFacet]:
    seen: set[tuple[Any, ...]] = set()
    unique: list[SourceFacet] = []
    for facet in facets:
        key = (
            facet.event_id,
            facet.source,
            facet.facet_name,
            facet.normalized_text_value,
            facet.numeric_value,
            facet.timestamp_value,
            facet.json_value,
        )
        if key in seen:
            continue
        seen.add(key)
        unique.append(facet)
    return unique
