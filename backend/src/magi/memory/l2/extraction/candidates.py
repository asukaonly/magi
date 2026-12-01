"""Rule-based candidate extraction helpers for the L2 cognition store."""

from __future__ import annotations

from ...event_contracts import MemoryEvent
from ..models import L2KnowledgeEdgeWrite


def extract_graph_candidates(event: MemoryEvent) -> list[L2KnowledgeEdgeWrite]:
    content = event.content.lower()
    if " like " not in f" {content} ":
        return []
    if not event.user_id:
        return []
    return [
        L2KnowledgeEdgeWrite(
            subject_id=f"user:{event.user_id}",
            subject_type="user",
            predicate="LIKES",
            object_id="topic:mentioned_preference",
            object_type="topic",
            evidence_event_ids=[event.event_id],
            confidence=0.7,
            observed_at=event.timestamp,
            source_type=event.source,
            extraction_method="keyword_rule",
        )
    ]
