"""Resolve host-supported facts consistently for source cards and local search."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from magi_plugin_sdk.storage_models.source_facets import SOURCE_LABEL_FACETS, declared_source_facets

from magi.media.objects import EventImage

_LABELS = frozenset(SOURCE_LABEL_FACETS) - {"photo.location_name"}
_COUNTS = {"browser.visit_count", "photo.count"}
_IMAGE_ROLES = {"photo": "photo", "music": "album_art"}


@dataclass(frozen=True)
class SourceFacts:
    """Displayable facts from one revision, without provider metadata or actions."""

    kind: Literal["photo", "music", "browser"]
    title: str | None = None
    artist: str | None = None
    album: str | None = None
    location: str | None = None
    photo_count: int | None = None
    visit_count: int | None = None
    domain: str | None = None
    image: EventImage | None = None

    @property
    def image_role(self) -> str | None:
        return _IMAGE_ROLES.get(self.kind) if self.image else None


def _label(value: str | None) -> str | None:
    return value if value and value.isprintable() and len(value) <= 512 else None


def source_facts(event: dict[str, Any]) -> SourceFacts | None:
    """Require one unambiguous set of facts from a visible source record."""
    metadata = event.get("metadata_json") or event.get("metadata")
    if not isinstance(metadata, dict) or event.get("deleted_at") is not None:
        return None
    connection = metadata.get("source_connection_id")
    if not isinstance(connection, str) or not connection.strip():
        return None
    if event.get("correction_status", "uncorrected") != "uncorrected":
        return None

    labels: dict[str, str] = {}
    counts: dict[str, int] = {}
    locations: set[str] = set()
    for facet in declared_source_facets(event):
        name = facet.facet_name
        if name in _LABELS:
            text = _label(facet.text_value)
            if text is None or labels.get(name, text) != text:
                return None
            labels[name] = text
        elif name in _COUNTS:
            number = facet.numeric_value
            if number is None or not number.is_integer() or not 0 < number <= 2**31 - 1:
                return None
            if name in counts and counts[name] != number:
                return None
            counts[name] = int(number)
        elif name == "photo.location_name" and (location := _label(facet.text_value)):
            locations.add(location)

    families = {name.partition(".")[0] for name in (*labels, *counts)}
    if locations:
        families.add("photo")
    if len(families) > 1:
        return None
    if "browser" in families:
        if "browser.domain" not in labels and "browser.title" not in labels:
            return None
        return SourceFacts(
            kind="browser", title=labels.get("browser.title"), domain=labels.get("browser.domain"),
            visit_count=counts.get("browser.visit_count"),
        )

    image = EventImage.from_event(event)
    if image and EventImage.event_for_ref(image.asset_ref) != event["event_id"]:
        image = None
    if image:
        # Typed facts constrain an optional role. An image alone is not a personal photo.
        family = next(iter(families), None)
        declared = metadata["media_object"]
        if family is None:
            if declared.get("role") != "photo":
                return None
        elif "role" in declared and declared["role"] != _IMAGE_ROLES[family]:
            return None
    if "music" in families:
        if "music.track" not in labels:
            return None
        return SourceFacts(
            kind="music", title=labels["music.track"], artist=labels.get("music.artist"),
            album=labels.get("music.album"), image=image,
        )

    place = labels.get("photo.primary_location")
    if not place and len(locations) == 1:
        place = next(iter(locations))
    if image or place or "photo.count" in counts:
        return SourceFacts(
            kind="photo", image=image, photo_count=counts.get("photo.count"),
            location=place or (_label(image.location) if image else None),
        )
    return None


def source_photo(event: dict[str, Any]) -> EventImage | None:
    """Only personal photos may represent a timeline interval or experience."""
    metadata = event.get("metadata_json") or event.get("metadata")
    if not isinstance(metadata, dict) or not metadata.get("media_object"):
        return None
    facts = source_facts(event)
    return facts.image if facts and facts.image_role == "photo" else None
