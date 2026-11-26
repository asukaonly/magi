"""Retract source-event support from the affected relationship periods."""

from __future__ import annotations

import json
import math
from collections import defaultdict
from collections.abc import Mapping

import aiosqlite

from ..corrections.evidence_ledger import (
    append_claim_evidence_event_ids,
    claim_evidence_records_for_claims,
    records_for_segment,
    retained_bounds,
    withdraw_claim_evidence,
)
from ..corrections.forget_governance import ForgottenClaim, decode_evidence_event_ids
from ..corrections.models import CorrectionTargetKind
from ..storage.utils import confidence_after_evidence_removal, max_evidence_event_ids
from .versions import append_knowledge_graph_version


async def remove_relationship_evidence(
    db: aiosqlite.Connection,
    *,
    claims: Mapping[str, ForgottenClaim],
    forgotten_by_claim: Mapping[str, tuple[str, ...]],
    now: float,
) -> int:
    """Reconcile current heads and withdraw ledger links in the caller's transaction."""
    current_claims = {key: claim for key, claim in claims.items() if not key.startswith("history:")}
    evidence_by_claim = await claim_evidence_records_for_claims(
        db,
        target_kind=CorrectionTargetKind.EDGE,
        claim_fingerprints=(claim.claim_fingerprint for claim in current_claims.values()),
    )
    forgotten_by_fingerprint: dict[str, set[str]] = defaultdict(set)
    for key, claim in claims.items():
        forgotten_by_fingerprint[claim.claim_fingerprint].update(forgotten_by_claim.get(key, ()))

    affected = 0
    for claim in current_claims.values():
        forgotten = forgotten_by_fingerprint[claim.claim_fingerprint]
        if not forgotten:
            continue
        async with db.execute(
            """
            SELECT evidence_event_ids, first_observed_at, last_observed_at,
                   confidence, observation_count, valid_from, valid_to
            FROM knowledge_graph WHERE triple_id = ?
              AND (COALESCE(claim_fingerprint, '') = '' OR claim_fingerprint = ?)
            """,
            (claim.record_id, claim.claim_fingerprint),
        ) as cursor:
            row = await cursor.fetchone()
        if row is None:
            continue
        raw, first_observed, last_observed, old_confidence, observations, valid_from, valid_to = row
        raw_ids, malformed = decode_evidence_event_ids(raw)
        records = records_for_segment(
            evidence_by_claim.get(claim.claim_fingerprint, ()),
            raw_event_ids=set(raw_ids),
            segment_start=float(valid_from) if valid_from is not None else float(first_observed),
            segment_end=float(valid_to) if valid_to is not None else math.inf,
        )
        active_records = [record for record in records if record.support_withdrawn_at is None]
        tracked_ids = {record.event_id for record in records}
        raw_only_ids = [event_id for event_id in raw_ids if event_id not in tracked_ids]
        active_ids = [record.event_id for record in active_records] + raw_only_ids
        if not malformed and forgotten.isdisjoint(active_ids) and forgotten.isdisjoint(raw_ids):
            continue
        if raw_only_ids:
            # A direct snapshot may have no ledger entries. Preserve the full set
            # before trimming its display so that a later retraction can find it.
            await append_claim_evidence_event_ids(
                db,
                target_kind=CorrectionTargetKind.EDGE,
                claim_fingerprint=claim.claim_fingerprint,
                event_ids=raw_only_ids,
                created_at=now,
                observed_at=float(last_observed),
                observed_from=float(first_observed),
                observed_to=float(last_observed),
                mark_missing_timestamps_approximate=True,
            )
        retained = [event_id for event_id in active_ids if event_id not in forgotten]
        if malformed:
            # Corrupt attribution cannot establish which support is safe to retain.
            # A later permitted observation may establish its own support again.
            forgotten.update(active_ids)
        if malformed or not retained:
            await db.execute(
                """
                UPDATE knowledge_graph
                SET claim_fingerprint = ?, status = 'archived', status_reason = 'user_forget',
                    evidence_event_ids = '[]', observation_count = 0, confidence = 0,
                    evidence_text = '', natural_summary = '', embedding_status = 'disabled',
                    embedding_profile_id = NULL, last_embedded_at = NULL,
                    authority_ref = CASE WHEN authority_ref IN ('forget:entity', 'forget:time_range')
                                         THEN authority_ref ELSE 'forget:event' END,
                    updated_at = ?
                WHERE triple_id = ?
                """,
                (claim.claim_fingerprint, now, claim.record_id),
            )
        else:
            retained_records = [
                record for record in active_records if record.event_id not in forgotten
            ]
            first_at, last_at = retained_bounds(
                retained_records,
                fallback_from=float(first_observed),
                fallback_to=float(last_observed),
            )
            if any(event_id not in forgotten for event_id in raw_only_ids):
                first_at = min(first_at, float(first_observed))
                last_at = max(last_at, float(last_observed))
            confidence = confidence_after_evidence_removal(
                float(old_confidence),
                original_count=len(active_ids),
                retained_count=len(retained),
            )
            display_ids = retained[-max_evidence_event_ids() :]
            await db.execute(
                """
                UPDATE knowledge_graph
                SET claim_fingerprint = ?, evidence_event_ids = ?, observation_count = ?, confidence = ?,
                    first_observed_at = ?, last_observed_at = ?, last_confirmed_at = ?,
                    evidence_text = '', natural_summary = '', embedding_status = 'pending',
                    updated_at = ? WHERE triple_id = ?
                """,
                (
                    claim.claim_fingerprint,
                    json.dumps(display_ids, ensure_ascii=False),
                    min(int(observations or 0), len(retained)),
                    confidence,
                    first_at,
                    last_at,
                    last_at,
                    now,
                    claim.record_id,
                ),
            )
        await append_knowledge_graph_version(db, triple_id=claim.record_id, created_at=now)
        affected += 1

    for fingerprint, withdrawn_ids in forgotten_by_fingerprint.items():
        await withdraw_claim_evidence(
            db,
            target_kind=CorrectionTargetKind.EDGE, claim_fingerprint=fingerprint,
            event_ids=withdrawn_ids,
            now=now,
        )
    return affected
