"""Relationship source evidence within the caller's shared-memory transaction."""

from __future__ import annotations

import json
import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

import aiosqlite

from ..corrections.evidence_ledger import (
    ClaimEvidenceRecord,
    append_claim_evidence_event_ids,
    claim_evidence_records,
    records_for_segment,
    restore_claim_evidence,
    withdraw_claim_evidence,
)
from ..corrections.forget_governance import FilteredCandidateEvidence
from ..corrections.models import CorrectionTargetKind
from ..storage.utils import accumulate_confidence, max_evidence_event_ids


@dataclass(frozen=True)
class RelationshipPeriodSupport:
    active_records: list[ClaimEvidenceRecord]
    untracked_event_ids: list[str]

    @property
    def event_ids(self) -> list[str]:
        return [record.event_id for record in self.active_records] + self.untracked_event_ids


def relationship_period_end(relationship: Mapping[str, Any]) -> float | None:
    ends = [
        float(relationship[field])
        for field in ("valid_to", "expires_at", "deprecated_at")
        if relationship[field] is not None
    ]
    return min(ends, default=None)


def active_period_evidence(
    head: Mapping[str, Any] | aiosqlite.Row,
    raw_ids: Iterable[str],
    records: Iterable[ClaimEvidenceRecord],
) -> RelationshipPeriodSupport:
    """Resolve a relationship period's ledger support and any snapshot-only source IDs."""
    snapshot = dict.fromkeys(raw_ids)
    start = head["valid_from"] if head["valid_from"] is not None else head["first_observed_at"]
    end = head["valid_to"]
    period_records = records_for_segment(
        records, raw_event_ids=set(snapshot), segment_start=float(start),
        segment_end=float(end) if end is not None else math.inf,
    )
    active = []
    for record in period_records:
        snapshot.pop(record.event_id, None)
        if record.support_withdrawn_at is None:
            active.append(record)
    return RelationshipPeriodSupport(active, list(snapshot))


async def record_candidate_evidence(
    db: aiosqlite.Connection, *, fingerprint: str, filtered: FilteredCandidateEvidence, now: float,
) -> tuple[ClaimEvidenceRecord, ...]:
    """Remember source identities and return their state before this observation."""
    prior = await claim_evidence_records(
        db, target_kind=CorrectionTargetKind.EDGE,
        claim_fingerprint=fingerprint, event_ids=filtered.retained_event_ids,
    )
    await append_claim_evidence_event_ids(
        db,
        target_kind=CorrectionTargetKind.EDGE,
        claim_fingerprint=fingerprint,
        event_ids=filtered.retained_event_ids,
        observed_at=filtered.fallback_observed_at,
        created_at=now,
        event_timestamps=filtered.resolved_timestamps,
        observed_from=filtered.fallback_observed_from,
        observed_to=filtered.fallback_observed_to,
        mark_missing_timestamps_approximate=True,
    )
    return tuple(prior)


async def apply_projection_admission(
    db: aiosqlite.Connection,
    *,
    fingerprint: str,
    offered: Iterable[str],
    admitted: Iterable[str],
    prior: tuple[ClaimEvidenceRecord, ...],
    now: float,
) -> None:
    """Keep rejected observations traceable while activating only admitted period evidence."""
    admitted_ids = set(admitted)
    previous_ids = {record.event_id for record in prior}
    await withdraw_claim_evidence(
        db, target_kind=CorrectionTargetKind.EDGE, claim_fingerprint=fingerprint,
        event_ids=set(offered) - admitted_ids - previous_ids, now=now,
    )
    await restore_claim_evidence(
        db, target_kind=CorrectionTargetKind.EDGE, claim_fingerprint=fingerprint,
        event_ids=(record.event_id for record in prior
                   if record.support_withdrawn_at is not None and record.event_id in admitted_ids),
    )


@dataclass(frozen=True)
class MergedEdgeEvidence:
    event_ids: list[str]
    observation_count: int
    confidence: float
    first_observed_at: float
    last_observed_at: float


def bounded_evidence_ids(evidence_ids: set[str]) -> list[str]:
    """Return the stable display sample for a relationship observation."""
    return sorted(evidence_ids)[-max_evidence_event_ids():]


def merge_evidence(
    *,
    existing: Mapping[str, Any],
    new_event_ids: list[str],
    prior_support: tuple[ClaimEvidenceRecord, ...],
    new_confidence: float,
    observed_at: float,
) -> MergedEdgeEvidence:
    existing_evidence = set(json.loads(existing["evidence_event_ids"] or "[]"))
    merged_set = existing_evidence.union(new_event_ids)
    event_ids = bounded_evidence_ids(merged_set)

    # A replay can contain sources older than the bounded display sample (#137).
    support = active_period_evidence(existing, existing_evidence, prior_support)
    known_support = existing_evidence.union(record.event_id for record in support.active_records)
    evidence_grew = not known_support.issuperset(new_event_ids)
    old_confidence = float(existing["confidence"])
    if evidence_grew:
        observation_count = int(existing["observation_count"]) + 1
        accumulated_confidence = accumulate_confidence(old_confidence, new_confidence)
    else:
        observation_count = int(existing["observation_count"])
        accumulated_confidence = old_confidence

    return MergedEdgeEvidence(
        event_ids=event_ids,
        observation_count=observation_count,
        confidence=accumulated_confidence,
        first_observed_at=min(float(existing["first_observed_at"]), observed_at),
        last_observed_at=max(float(existing["last_observed_at"]), observed_at),
    )
