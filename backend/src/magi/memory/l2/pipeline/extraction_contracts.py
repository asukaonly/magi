"""Shared L2 extraction flow contracts."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ...event_contracts import MemoryEvent
from ...evidence import (
    EvidenceClassification,
    PolicyDecision,
    allows_candidate_claim_extraction,
)
from ..models import L2EventWindow, L2HistoryContext, L2ProjectionLease, ResolvedEntityMention
from ..semantic_routing import SemanticRouteDecision


@dataclass(slots=True)
class L2ExtractionEventDecision:
    """One event's evidence classification and L2 write policy."""

    event: MemoryEvent
    classification: EvidenceClassification
    policy: PolicyDecision

    @property
    def is_extraction_eligible(self) -> bool:
        return (
            self.policy.allow_graph_write
            or self.policy.allow_assertion_write
            or allows_candidate_claim_extraction(self.classification)
        )


@dataclass(slots=True)
class L2ExtractionPlan:
    """Prepared event workset for a single L2 extraction batch."""

    decisions: list[L2ExtractionEventDecision]
    eligible_decisions: list[L2ExtractionEventDecision]
    primary: L2ExtractionEventDecision | None
    batch_event_ids: list[str]
    skip_result: dict[str, Any] | None


@dataclass(slots=True)
class _PreparedExtractionBatch:
    attempt_key: str
    batch_key: str
    projection_leases: list[L2ProjectionLease]
    stored_event: MemoryEvent
    classification: EvidenceClassification
    policy: PolicyDecision
    eligible_events: list[tuple[MemoryEvent, EvidenceClassification, PolicyDecision]]
    batch_event_ids: list[str]
    context_messages: list[dict[str, Any]]
    history_contexts: list[L2HistoryContext]
    extraction_profile: Any
    self_entity_id: str | None
    event_window: L2EventWindow
    focal_subject: dict[str, Any]
    existing_entities: list[dict[str, Any]]
    catalog_name_index: dict[str, Any]
    direct_write_candidates: list[dict[str, Any]]
    direct_write_count: int


@dataclass(slots=True)
class _Phase1ExtractionFlow:
    phase1_result: Any
    resolved_mentions: list[ResolvedEntityMention]
    profile_signal_object_refs: set[str]
    semantic_routes: dict[str, SemanticRouteDecision]
    claim_outcomes: list["ClaimProjectionOutcomeDraft"]


@dataclass(frozen=True, slots=True)
class ClaimProjectionOutcomeDraft:
    """One host-owned Claim target result awaiting fenced persistence."""

    claim_id: str
    target_kind: str
    outcome: str
    target_id: str = ""
    target_slot_key: str | None = None
    reason_code: str | None = None
    details: dict[str, Any] | None = None


__all__ = [
    "ClaimProjectionOutcomeDraft",
    "L2ExtractionEventDecision",
    "L2ExtractionPlan",
    "_Phase1ExtractionFlow",
    "_PreparedExtractionBatch",
]


def _structured_only_result(batch: _PreparedExtractionBatch) -> dict[str, Any]:
    return {
        "relation_count": batch.direct_write_count,
        "assertion_count": 0,
        "touched_entity_ids": [],
        "touched_place_ids": [],
        "touched_topic_keys": [],
        "snapshot_refresh_entity_ids": [],
        "skipped": False,
        "evidence_class": batch.classification.evidence_class,
        "profile_id": batch.extraction_profile.profile_id,
        "mention_count": 0,
        "direct_write_count": batch.direct_write_count,
        "graph_candidate_count": 0,
        "materialization_count": 0,
        "rejected_graph_candidate_count": 0,
        "contradiction_hint_count": 0,
        "structured_only": True,
    }


def _empty_phase1_result_payload(
    batch: _PreparedExtractionBatch,
    phase1_flow: _Phase1ExtractionFlow,
) -> dict[str, Any]:
    return {
        "relation_count": batch.direct_write_count,
        "assertion_count": 0,
        "touched_entity_ids": [],
        "touched_place_ids": [],
        "touched_topic_keys": [],
        "snapshot_refresh_entity_ids": [],
        "skipped": False,
        "evidence_class": batch.classification.evidence_class,
        "profile_id": batch.extraction_profile.profile_id,
        "mention_count": len(phase1_flow.phase1_result.entities),
        "direct_write_count": batch.direct_write_count,
        "graph_candidate_count": 0,
        "materialization_count": 0,
        "rejected_graph_candidate_count": 0,
        "contradiction_hint_count": 0,
        "degraded_stages": list(phase1_flow.phase1_result.diagnostics.get("degraded_stages", [])),
    }
