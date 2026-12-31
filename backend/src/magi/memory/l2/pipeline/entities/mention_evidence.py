"""Keep candidate identity, cached resolutions and mention evidence scoped to their sources."""

from __future__ import annotations

import unicodedata
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from ....event_contracts import MemoryEvent
from ...models import L2BatchEvent, L2Phase1Entity


@dataclass(slots=True)
class PendingEntityResolution:
    entity: L2Phase1Entity
    mention_text: str
    normalized_surface: str
    entity_type: str | None
    mention_confidence: float
    resolved_entity_id: str | None = None
    resolved_confidence: float | None = None
    llm_mention_key: str | None = None
    source_event_ids: tuple[str, ...] = ()
    candidate_ids: tuple[str, ...] = ()
    local_mention_key: str = ""
    allocation_key: str = field(default_factory=lambda: uuid.uuid4().hex)

    @property
    def cache_key(self) -> tuple[str, str | None]:
        surface = self.mention_text.strip().casefold()
        surface = ":".join(self.source_event_ids) + ":" + self.local_mention_key + ":" + surface
        return (surface, self.entity_type)

    @property
    def unresolved(self) -> bool:
        return self.resolved_entity_id is None and self.resolved_confidence is None

    def unresolved_mention_payload(self) -> dict[str, Any]:
        return {
            "mention_text": self.mention_text,
            "canonical_name_hint": self.normalized_surface,
            "alias_signals": self.entity.alias_signals,
            "is_new": self.entity.is_new,
            "allocation_key": self.allocation_key,
        }


def mention_evidence_event_ids(
    *,
    mention_text: str,
    normalized_surface: str,
    evidence_events: Sequence[MemoryEvent | L2BatchEvent] | None,
    fallback_event_ids: list[str],
) -> list[str]:
    if evidence_events is None:
        return list(fallback_event_ids)
    candidates = {
        unicodedata.normalize("NFKC", text.strip()).casefold()
        for text in (mention_text, normalized_surface) if text.strip()
    }
    matched = []
    for event in evidence_events:
        content = unicodedata.normalize("NFKC", event.content).casefold()
        if any(candidate in content for candidate in candidates):
            matched.append(event.event_id)
    return matched
