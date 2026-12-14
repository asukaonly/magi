"""Stable object identity for retained history and experience suggestions."""

from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit

from ..events.source_activity_snapshot import activity_snapshot_from_metadata
from .l2.experiences.curation import digest

Row = dict[str, Any]
BROWSERS = ("chrome_history", "edge_history", "firefox_history", "safari_history")


def object_ref(event: Row) -> tuple[str, str] | None:
    """Identify a stable object only from structured, connection-scoped observations."""
    source = event["source"]
    metadata = event.get("metadata_json") or {}
    connection = metadata.get("source_connection_id")
    props = activity_snapshot_from_metadata(metadata).get("provenance")
    if (
        not connection
        or not isinstance(props, dict)
        or event.get("correction_status") != "uncorrected"
    ):
        return None
    scope = [source, connection]
    if source in BROWSERS:
        url = props.get("canonical_url")
        if not isinstance(url, str) or not props.get("profile") or not props.get("visit_id"):
            return None
        try:
            parsed = urlsplit(url)
        except ValueError:
            return None
        if (
            parsed.scheme not in ("https", "http")
            or not parsed.hostname
            or parsed.username
            or not parsed.path.strip("/")
        ):
            return None
        return "url", digest([*scope, props["profile"], url])
    if (
        source == "netease_music"
        and props.get("evidence_type") == "latest_track_update"
        and props.get("track_id")
    ):
        return "track", digest([*scope, str(props["track_id"])])
    if source == "github_activity" and props.get("repository") and props.get("number"):
        kind = props.get("event_kind")
        if kind in ("pull_request", "pull_request_review", "issue"):
            return "github", digest(
                [
                    *scope,
                    props["repository"],
                    "issue" if kind == "issue" else "pr",
                    str(props["number"]),
                ]
            )
    return None
