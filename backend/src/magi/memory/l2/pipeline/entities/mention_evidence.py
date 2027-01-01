"""Keep candidate identity, cached resolutions and mention evidence scoped to their sources."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field

from ...models import L2Phase1Entity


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
    local_mention_key: str = ""
    allocation_key: str = field(default_factory=lambda: uuid.uuid4().hex)
    had_invalid_resolved_id: bool = False
    had_catalog_candidates: bool = False
    referenced_by_claim: bool = False

    @property
    def cache_key(self) -> tuple[str, str | None]:
        surface = self.mention_text.strip().casefold()
        surface = ":".join(self.source_event_ids) + ":" + self.local_mention_key + ":" + surface
        return (surface, self.entity_type)

    @property
    def unresolved(self) -> bool:
        return self.resolved_entity_id is None and self.resolved_confidence is None
