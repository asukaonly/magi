"""Read host-normalized object identities without invoking a source plugin."""

from __future__ import annotations

from typing import Any

from .l2.experiences.curation import digest

Row = dict[str, Any]


def recall_profile(event: Row) -> Row:
    """Corrected observations must not contribute their original grouping hints."""
    if event.get("correction_status", "uncorrected") != "uncorrected":
        return {}
    metadata = event.get("metadata_json")
    projection = metadata.get("projection") if isinstance(metadata, dict) else None
    recall = projection.get("recall") if isinstance(projection, dict) else None
    return recall if isinstance(recall, dict) else {}


def is_page(event: Row) -> bool:
    return recall_profile(event).get("relation") in ("page", "reading", "landing")


def page_scope(event: Row) -> tuple[str, str, str] | None:
    if not is_page(event):
        return None
    scope = recall_profile(event).get("scope")
    connection = event["metadata_json"].get("source_connection_id")
    if not scope or not connection:
        return None
    return event["source"], str(connection), str(scope)


def object_ref(event: Row) -> tuple[str, str] | None:
    """Scope an opaque object key to its originating source and connection."""
    profile = recall_profile(event)
    if not profile or event.get("correction_status") != "uncorrected":
        return None
    connection = event["metadata_json"].get("source_connection_id")
    kind, key = profile.get("kind"), profile.get("key")
    if not connection or not key or kind not in ("url", "track", "github", "object"):
        return None
    scope = profile.get("scope")
    if kind == "url" and not scope:
        return None
    return kind, digest([event["source"], connection, scope, kind, key])
