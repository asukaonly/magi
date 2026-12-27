"""Host-owned, read-only projections of governed source records."""

from __future__ import annotations

import re
from typing import Any, Literal
from urllib.parse import urlsplit

from magi.core.client_models import ClientModel
from magi.events.source_presentation import source_facts


class SourceRecordImage(ClientModel):
    event_id: str
    source: str
    connection_id: str
    asset_ref: str


class SourcePresentation(ClientModel):
    kind: Literal["photo", "music", "browser"]
    title: str | None = None
    artist: str | None = None
    album: str | None = None
    location: str | None = None
    photo_count: int | None = None
    visit_count: int | None = None
    domain: str | None = None
    open_url: str | None = None
    image: SourceRecordImage | None = None


class SourceRecord(ClientModel):
    event_id: str
    timestamp: float
    event_type: str
    source: str
    content: str
    memory_domain: str
    retention_class: str
    importance_score: float
    cognition_eligible: bool
    correction_status: Literal["uncorrected", "later_corrected", "unknown"]
    metadata_json: dict[str, str]
    presentation: SourcePresentation | None


class SourceRecordsPage(ClientModel):
    items: list[SourceRecord]
    next_cursor: str | None
    partial: bool


_HOST = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}")


def _open_url(navigation: object, domain: str | None) -> str | None:
    """Check the exact destination separately from the canonical grouping URL."""
    value = navigation.get("url") if isinstance(navigation, dict) else None
    if not isinstance(value, str) or len(value) > 4096 or not value.startswith("https://"):
        return None
    if not domain or not _HOST.fullmatch(domain):
        return None
    if domain.endswith((".local", ".localhost", ".internal")) or any(
        char.isspace() or not char.isprintable() or char == "\\" for char in value
    ):
        return None
    try:
        page = urlsplit(value)
    except ValueError:
        return None
    if page.netloc.lower() not in {domain, f"www.{domain}"} or "=" in page.fragment:
        return None
    return value


def _presentation(event: dict[str, Any]) -> SourcePresentation | None:
    facts = source_facts(event)
    if facts is None:
        return None
    fields: dict[str, str | int | SourceRecordImage | None] = {
        "kind": facts.kind, "title": facts.title, "artist": facts.artist, "album": facts.album,
        "location": facts.location, "photo_count": facts.photo_count,
        "domain": facts.domain, "visit_count": facts.visit_count,
    }
    if facts.kind == "browser":
        fields["open_url"] = _open_url(event["metadata_json"].get("browser_navigation"), facts.domain)
    if image := facts.image:
        fields["image"] = SourceRecordImage(
            event_id=image.event_id, source=image.source_type, connection_id=image.connection_id, asset_ref=image.asset_ref,
        )
    return SourcePresentation.model_validate({key: value for key, value in fields.items() if value is not None})


def source_record(event: dict[str, Any]) -> SourceRecord:
    """Project one visible original. A locator is never a grant to read image bytes."""
    metadata = event.get("metadata_json") or {}
    connection = metadata.get("source_connection_id")
    binding = {"source_connection_id": connection} if isinstance(connection, str) and connection.strip() else {}
    return SourceRecord(
        event_id=event["event_id"], timestamp=event["timestamp"], event_type=event["event_type"],
        source=event["source"], content=event["content"], memory_domain=event["memory_domain"],
        retention_class=event["retention_class"], importance_score=event["importance_score"],
        cognition_eligible=event["cognition_eligible"], correction_status=event["correction_status"],
        metadata_json=binding,
        presentation=_presentation(event) if binding else None,
    )
