"""Entity, asset, and plugin recall reference projection helpers."""

from __future__ import annotations

from collections import Counter
from typing import Any

from magi.events.source_activity_snapshot import activity_snapshot_from_metadata

from .entity_display import resolve_entity_label
from .hybrid_retrieval.models import RetrievalPayload


def build_entity_refs(
    payload: RetrievalPayload,
    *,
    plugin_entity_refs: list[dict[str, Any]] | None = None,
    canonical_names: dict[str, str],
) -> list[dict[str, Any]]:
    """Project catalog, card and plugin references through one label policy."""
    refs: list[dict[str, Any]] = []
    trace = payload.trace.get("l2_query_trace")
    resolved_entities = trace.get("resolved_entities") if isinstance(trace, dict) else None
    for group in (resolved_entities, payload.l2_entity_cards, plugin_entity_refs):
        if not isinstance(group, list):
            continue
        for item in group:
            normalized = normalize_entity_ref(item, canonical_names=canonical_names)
            if normalized is not None:
                refs.append(normalized)

    return dedupe_records(refs, primary_key="entity_id")


def selected_originals(
    events: list[dict[str, Any]], findings: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Only one original can own the attachment or plugin input for a released event."""
    released = {
        row["memory_ref"] for row in findings
        if row.get("kind") == "event" and row.get("memory_ref")
    }
    selected = [
        event for event in events
        if isinstance(event, dict) and isinstance(event.get("event_id"), str) and event["event_id"] in released
    ]
    counts = Counter(event["event_id"] for event in selected)
    return [event for event in selected if counts[event["event_id"]] == 1]


def build_asset_refs(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    refs: list[dict[str, Any]] = []
    for event in events:
        normalized = normalize_asset_ref(event)
        if normalized is not None:
            refs.append(normalized)

    return dedupe_records(refs, primary_key="asset_ref_id")


def normalize_entity_ref(
    item: Any,
    *,
    canonical_names: dict[str, str],
) -> dict[str, Any] | None:
    """Keep the identifier for lookup only when the reference has a display name."""
    if not isinstance(item, dict):
        return None
    entity_id = str(item.get("entity_id") or item.get("resolved_entity_id") or "").strip()
    if not entity_id:
        return None
    entity_type = str(item.get("entity_type") or _type_from_entity_id(entity_id) or "").strip() or None
    label = resolve_entity_label(
        entity_id, canonical_names, item.get("canonical_name"), item.get("name"), item.get("label"),
    )
    if label is None:
        return None

    match_source = str(item.get("match_source") or "").strip() or None
    normalized: dict[str, Any] = {"entity_id": entity_id}
    if entity_type is not None:
        normalized["entity_type"] = entity_type
    normalized["canonical_name"] = label.text
    if match_source is not None:
        normalized["match_source"] = match_source
    return normalized


def normalize_asset_ref(item: Any) -> dict[str, Any] | None:
    if not isinstance(item, dict):
        return None
    metadata = item.get("metadata_json")
    activity_snapshot = activity_snapshot_from_metadata(metadata if isinstance(metadata, dict) else {})
    provenance = activity_snapshot.get("provenance")
    if not isinstance(provenance, dict):
        provenance = {}

    source_type = str(activity_snapshot.get("source_type") or item.get("source") or "").strip()
    source_item_id = str(
        activity_snapshot.get("source_item_id")
        or item.get("source_item_id")
        or item.get("idempotency_key")
        or ""
    ).strip()
    asset_ref_id = str(
        activity_snapshot.get("asset_ref_id")
        or source_item_id
        or item.get("event_id")
        or ""
    ).strip()
    media_path = str(item.get("media_path") or "").strip()
    if not asset_ref_id and not media_path:
        return None

    kind = str(
        activity_snapshot.get("kind")
        or provenance.get("kind")
        or item.get("content_type")
        or ("file" if media_path else "")
    ).strip()
    if not kind or kind == "text":
        return None

    normalized: dict[str, Any] = {
        "asset_ref_id": asset_ref_id or media_path,
        "kind": kind,
        "event_id": str(item.get("event_id") or "").strip() or None,
        "source_type": source_type or None,
        "source_item_id": source_item_id or None,
        "original_name": str(
            provenance.get("filename")
            or activity_snapshot.get("original_name")
            or activity_snapshot.get("title")
            or ""
        ).strip() or None,
        "display_name": str(
            activity_snapshot.get("title")
            or provenance.get("filename")
            or item.get("content")
            or ""
        ).strip() or None,
        "captured_at": (
            provenance.get("captured_at")
            or activity_snapshot.get("captured_at")
            or item.get("timestamp")
        ),
        "occurred_at": item.get("timestamp") or item.get("created_at"),
    }
    attributes = safe_asset_attributes(activity_snapshot, provenance)
    if attributes:
        normalized["attributes"] = attributes
    return {key: value for key, value in normalized.items() if value is not None}


def safe_asset_attributes(*mappings: Any) -> dict[str, Any]:
    blocked_keys = {
        "asset_ref_id",
        "source_type",
        "source_item_id",
        "event_id",
        "title",
        "summary",
        "content",
        "kind",
        "filename",
        "original_name",
        "file_path",
        "storage_path",
        "media_path",
        "resolver_tool",
        "captured_at",
        "occurred_at",
    }
    attributes: dict[str, Any] = {}
    for mapping in mappings:
        if not isinstance(mapping, dict):
            continue
        for key, value in mapping.items():
            normalized_key = str(key or "").strip()
            if not normalized_key or normalized_key in blocked_keys:
                continue
            safe_value = coerce_safe_attribute_value(value)
            if safe_value is None:
                continue
            attributes.setdefault(normalized_key, safe_value)
    return attributes


def coerce_safe_attribute_value(value: Any) -> Any | None:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value
    if isinstance(value, str):
        normalized = value.strip()
        if not normalized:
            return None
        return normalized[:200]
    if isinstance(value, list):
        items: list[Any] = []
        for entry in value[:8]:
            coerced = coerce_safe_attribute_value(entry)
            if coerced is not None:
                items.append(coerced)
        return items or None
    return None


def dedupe_records(items: list[dict[str, Any]], *, primary_key: str) -> list[dict[str, Any]]:
    merged: dict[str, dict[str, Any]] = {}
    ordered_keys: list[str] = []
    for item in items:
        key = str(item.get(primary_key) or "").strip()
        if not key:
            continue
        if key not in merged:
            merged[key] = dict(item)
            ordered_keys.append(key)
            continue
        merged[key].update({name: value for name, value in item.items() if value not in (None, "", [], {})})
    return [merged[key] for key in ordered_keys]


def _type_from_entity_id(entity_id: str) -> str | None:
    normalized = str(entity_id or "").strip()
    if ":" not in normalized:
        return None
    prefix, _, _ = normalized.partition(":")
    return prefix or None
