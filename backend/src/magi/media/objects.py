"""Stable timeline image references derived from host-bound source evidence."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
import hashlib
import json
import re
from typing import Any, Protocol, TypeGuard

from magi_plugin_sdk.objects import ObjectData

_REF = re.compile(r"source-object://([A-Za-z0-9_-]{1,128})\.([a-f0-9]{64})")


def _valid_identity(parts: tuple[object, ...]) -> TypeGuard[tuple[str, str, str, str, str, str, str, str]]:
    return len(parts) == 8 and all(isinstance(value, str) and value for value in parts)


@dataclass(frozen=True)
class EventImage:
    """One projected image. The public locator conveys no storage authority."""

    event_id: str
    source_type: str
    plugin_id: str
    connection_id: str
    source_id: str
    object_id: str
    version: str
    evidence_id: str
    occurred_at: float
    location: str = ""

    @classmethod
    def from_event(cls, event: dict[str, Any]) -> EventImage | None:
        metadata = event.get("metadata_json") or event.get("metadata")
        if not isinstance(metadata, dict):
            return None
        image = metadata.get("media_object")
        evidence = metadata.get("source_evidence_ref")
        if not isinstance(image, dict) or image.get("kind") != "image" or not isinstance(evidence, dict):
            return None
        identity = (
            event.get("event_id"), event.get("source"), metadata.get("source_plugin_id"),
            metadata.get("source_connection_id"), metadata.get("source_id"),
            metadata.get("source_object_id"), metadata.get("source_object_version"), evidence.get("resource_id"),
        )
        if not _valid_identity(identity):
            return None
        if (evidence.get("connection_id") != metadata["source_connection_id"]
                or evidence.get("version") != metadata["source_object_version"]
                or event.get("correction_status", "uncorrected") != "uncorrected"):
            return None
        if not isinstance(event.get("timestamp"), (int, float)):
            return None
        location = image.get("location")
        return cls(*identity, occurred_at=event["timestamp"], location=location if isinstance(location, str) else "")

    @property
    def asset_ref(self) -> str:
        values = (self.source_type, self.plugin_id, self.connection_id, self.source_id,
                  self.object_id, self.version, self.evidence_id)
        digest = hashlib.sha256(json.dumps(values, separators=(",", ":")).encode()).hexdigest()
        return f"source-object://{self.event_id}.{digest}"

    @staticmethod
    def event_for_ref(asset_ref: str) -> str | None:
        match = _REF.fullmatch(asset_ref)
        return match[1] if match else None


ImageTransform = Callable[[ObjectData], Awaitable[ObjectData | None]]


class SourceImageReader(Protocol):
    """Hold the source grant through any transformation and recheck it before return."""

    async def read(
        self, image: EventImage, *, transform: ImageTransform | None = None,
    ) -> ObjectData | None: ...
