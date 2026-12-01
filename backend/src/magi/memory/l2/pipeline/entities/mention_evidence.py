"""Keep candidate identity, cached resolutions and mention evidence scoped to their sources."""

from __future__ import annotations

import unicodedata
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from ....event_contracts import MemoryEvent
from ...models import L2BatchEvent, L2Phase1Entity
from ...storage.utils import normalize_event_ids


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
    matched_event_ids: list[str] = []
    mention_candidates = {
        unicodedata.normalize("NFKC", str(text)).strip().casefold()
        for text in (mention_text, normalized_surface)
        if str(text or "").strip()
    }
    for evidence_event in evidence_events or []:
        content = unicodedata.normalize(
            "NFKC",
            str(getattr(evidence_event, "content", "") or ""),
        ).casefold()
        if any(candidate in content for candidate in mention_candidates):
            event_id = str(getattr(evidence_event, "event_id", "") or "").strip()
            if event_id:
                matched_event_ids.append(event_id)
    if matched_event_ids:
        return normalize_event_ids(matched_event_ids)
    normalized_fallback_ids = normalize_event_ids(fallback_event_ids)
    if evidence_events is None:
        return normalized_fallback_ids
    return []
