"""Host-owned, read-only projections of governed source records."""

from __future__ import annotations

import re
from typing import Any, Literal
from urllib.parse import urlsplit

from magi.core.client_models import ClientModel
from magi.media.objects import EventImage
from magi.memory.l1.source_facets import extract_source_facets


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


def _label(value: str | None) -> str | None:
    return value if value and value.isprintable() and len(value) <= 512 else None


def _presentation(event: dict[str, Any]) -> SourcePresentation | None:
    labels: dict[str, str] = {}
    counts: dict[str, int] = {}
    for facet in extract_source_facets(event):
        if facet.text_value:
            labels.setdefault(facet.facet_name, facet.text_value)
        number = facet.numeric_value
        if number is not None and number.is_integer() and 0 < number <= 2**31 - 1:
            counts.setdefault(facet.facet_name, int(number))

    photo = EventImage.from_event(event)
    image = None
    if photo and EventImage.event_for_ref(ref := photo.asset_ref) == event["event_id"]:
        image = SourceRecordImage(
            event_id=photo.event_id, source=photo.source_type, connection_id=photo.connection_id, asset_ref=ref,
        )

    track = _label(labels.get("music.track"))
    domain = _label(labels.get("browser.domain"))
    title = _label(labels.get("browser.title"))
    location = _label(labels.get("photo.primary_location")) or _label(labels.get("photo.location_name"))
    if sum((bool(track), bool(domain or title), bool(location or "photo.count" in counts))) > 1:
        return None
    fields: dict[str, str | int | SourceRecordImage | None]
    if track:
        fields = {
            "kind": "music", "title": track, "artist": _label(labels.get("music.artist")),
            "album": _label(labels.get("music.album")), "image": image,
        }
    elif domain or title:
        fields = {
            "kind": "browser", "title": title, "domain": domain, "visit_count": counts.get("browser.visit_count"),
            "open_url": _open_url(event["metadata_json"].get("browser_navigation"), domain),
        }
    elif image or location or "photo.count" in counts:
        fields = {
            "kind": "photo", "image": image, "photo_count": counts.get("photo.count"),
            "location": location or (_label(photo.location) if image and photo else None),
        }
    else:
        return None
    return SourcePresentation.model_validate({key: value for key, value in fields.items() if value is not None})


def source_record(event: dict[str, Any]) -> SourceRecord:
    """Project one visible original. A locator is never a grant to read image bytes."""
    metadata = event.get("metadata_json") or {}
    connection = metadata.get("source_connection_id")
    binding = {"source_connection_id": connection} if isinstance(connection, str) and connection.strip() else {}
    present = binding and event["correction_status"] == "uncorrected" and event.get("deleted_at") is None
    return SourceRecord(
        event_id=event["event_id"], timestamp=event["timestamp"], event_type=event["event_type"],
        source=event["source"], content=event["content"], memory_domain=event["memory_domain"],
        retention_class=event["retention_class"], importance_score=event["importance_score"],
        cognition_eligible=event["cognition_eligible"], correction_status=event["correction_status"],
        metadata_json=binding,
        presentation=_presentation(event) if present else None,
    )
