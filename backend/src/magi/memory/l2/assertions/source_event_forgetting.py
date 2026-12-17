"""Reconcile assertion evidence and user authority during source deletion."""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable, Collection, Iterable, Mapping

import aiosqlite

from ..corrections.evidence_ledger import (
    append_claim_evidence_event_ids,
    retained_bounds,
    withdraw_claim_evidence,
)
from ..corrections.forget_governance import ForgottenClaim, decode_evidence_event_ids
from ..corrections.models import CorrectionTargetKind
from ..storage.utils import max_evidence_event_ids
from .state_machine import ACTIVE_VALIDATION_STATES, compute_confidence, derive_validation_state
from .support import active_assertion_evidence, assertion_evidence_records, link_assertion_evidence


async def has_independent_assertion_authority(
    db: aiosqlite.Connection,
    *,
    authority_ref: object,
    user_feedback: object,
    forgotten_event_ids: Iterable[str] = (),
) -> bool:
    authority = str(authority_ref or "").strip()
    if authority.startswith("correction:"):
        correction_id = authority.removeprefix("correction:").strip()
        if not correction_id:
            return False
        async with db.execute(
            """
            SELECT state, source_event_id
            FROM memory_corrections
            WHERE correction_id = ?
            """,
            (correction_id,),
        ) as cursor:
            row = await cursor.fetchone()
        if row is None or str(row[0] or "").strip().casefold() != "active":
            return False
        forgotten = {str(event_id).strip() for event_id in forgotten_event_ids}
        source_event_id = str(row[1] or "").strip()
        return not source_event_id or source_event_id not in forgotten
    if str(user_feedback or "").strip().casefold() == "confirmed":
        return True
    if not authority or authority.startswith("forget:"):
        return False
    return True


async def remove_assertion_evidence(
    db: aiosqlite.Connection,
    *,
    claims: Mapping[str, ForgottenClaim],
    forgotten_by_claim: Mapping[str, tuple[str, ...]],
    now: float,
    resolve_independent_evidence_keys: Callable[[list[str]], Awaitable[dict[str, str]]],
    preserve_lifecycle_for: Collection[str] = (),
) -> set[str]:
    """Recompute each affected assertion from its complete surviving independent support."""
    evidence = await assertion_evidence_records(db, (claim.record_id for claim in claims.values()))
    affected: set[str] = set()
    for key, claim in claims.items():
        forgotten = set(forgotten_by_claim.get(key, ()))
        if not forgotten:
            continue
        async with db.execute(
            """
            SELECT evidence_events, first_inferred_at, last_validated_at, confidence_score,
                   validation_state, status, trait_name, user_feedback, authority_ref,
                   source_domain, inference_depth
            FROM tom_trait_assertions WHERE assertion_id = ?
              AND (COALESCE(claim_fingerprint, '') = '' OR claim_fingerprint = ?)
            """,
            (claim.record_id, claim.claim_fingerprint),
        ) as cursor:
            row = await cursor.fetchone()
        if row is None:
            continue

        raw_ids, malformed = decode_evidence_event_ids(row["evidence_events"])
        first_at = float(row["first_inferred_at"])
        last_at = float(row["last_validated_at"])
        records = evidence.get(claim.record_id, ())
        # A sibling period can already have withdrawn the shared ledger event in an
        # earlier phase. This row still needs reconciliation while its link exists.
        if not malformed and forgotten.isdisjoint(raw_ids) and forgotten.isdisjoint(r.event_id for r in records):
            continue
        support = active_assertion_evidence(records, raw_ids)
        active_ids = support.event_ids
        if support.raw_only_ids:
            await link_assertion_evidence(db, claim.record_id, claim.claim_fingerprint, support.raw_only_ids)
            await append_claim_evidence_event_ids(
                db,
                target_kind=CorrectionTargetKind.ASSERTION,
                claim_fingerprint=claim.claim_fingerprint,
                event_ids=support.raw_only_ids,
                observed_at=last_at,
                observed_from=first_at,
                observed_to=last_at,
                created_at=now,
                mark_missing_timestamps_approximate=True,
            )

        await db.execute(
            """DELETE FROM tom_assertion_evidence_memberships
               WHERE assertion_id = ? AND claim_fingerprint = ?
                 AND event_id IN (SELECT value FROM json_each(?))""",
            (claim.record_id, claim.claim_fingerprint, json.dumps(sorted(forgotten))),
        )
        retained = [event_id for event_id in active_ids if event_id not in forgotten]
        # A standing chat instruction is authoritative for use, but is not a
        # separate settings edit or manual confirmation of its source evidence.
        feedback = row["user_feedback"]
        if (
            feedback == "confirmed"
            and row["source_domain"] == "user_authored"
            and row["inference_depth"] == "explicit"
            and not retained
        ):
            feedback = None
            await db.execute(
                """UPDATE tom_trait_assertions SET user_feedback = NULL, user_feedback_at = NULL
                   WHERE assertion_id = ?""", (claim.record_id,),
            )
        if claim.record_id in preserve_lifecycle_for and row["status"] in ACTIVE_VALIDATION_STATES:
            # The routed materializer owns scoring from its contributing Claims in this transaction.
            if not await has_independent_assertion_authority(
                db, authority_ref=row["authority_ref"], user_feedback=feedback,
                forgotten_event_ids=forgotten,
            ):
                await db.execute(
                    """UPDATE tom_trait_assertions SET claim_fingerprint = ?, evidence_events = ?,
                       updated_at = ? WHERE assertion_id = ?""",
                    (claim.claim_fingerprint, json.dumps(retained[-max_evidence_event_ids():]),
                     now, claim.record_id),
                )
                affected.add(claim.record_id)
                continue
        keys = await resolve_independent_evidence_keys(retained) if retained and not malformed else {}
        if not keys:
            independent = await has_independent_assertion_authority(
                db,
                authority_ref=row["authority_ref"],
                user_feedback=feedback,
                forgotten_event_ids=forgotten,
            )
            status = row["status"] if independent else "archived"
            authority_ref = row["authority_ref"]
            if not independent and authority_ref != "forget:entity":
                authority_ref = "forget:event"
            await db.execute(
                """
                UPDATE tom_trait_assertions SET claim_fingerprint = ?, evidence_events = '[]',
                    status = ?, authority_ref = ?, updated_at = ?
                WHERE assertion_id = ?
                """,
                (claim.claim_fingerprint, status, authority_ref, now, claim.record_id),
            )
        else:
            surviving_records = [record for record in support.records if record.event_id in keys]
            start, end = retained_bounds(surviving_records, fallback_from=first_at, fallback_to=last_at)
            if any(event_id in keys for event_id in support.raw_only_ids):
                start, end = min(start, first_at), max(end, last_at)
            independent_count = len(set(keys.values()))
            validation_state, confidence, _ = derive_validation_state(
                current_state=row["validation_state"] or "tentative",
                current_confidence=min(float(row["confidence_score"]), compute_confidence(independent_count)),
                evidence_count=independent_count,
                time_span_hours=max(0.0, (end - start) / 3600.0),
                trait_name=row["trait_name"],
                user_feedback=feedback,
            )
            status = validation_state if row["status"] in ACTIVE_VALIDATION_STATES else row["status"]
            display_ids = [event_id for event_id in retained if event_id in keys][-max_evidence_event_ids():]
            await db.execute(
                """
                UPDATE tom_trait_assertions SET claim_fingerprint = ?, evidence_events = ?,
                    first_inferred_at = ?, last_validated_at = ?, confidence_score = ?,
                    validation_state = ?, status = ?, updated_at = ? WHERE assertion_id = ?
                """,
                (claim.claim_fingerprint, json.dumps(display_ids), start, end, confidence,
                 validation_state, status, now, claim.record_id),
            )
        affected.add(claim.record_id)

    # A fingerprint can cover several validity periods. Reconcile every period
    # against the same prior ledger before recording the withdrawal once.
    withdrawn: dict[str, set[str]] = {}
    for key, claim in claims.items():
        withdrawn.setdefault(claim.claim_fingerprint, set()).update(forgotten_by_claim.get(key, ()))
    for fingerprint, event_ids in withdrawn.items():
        await withdraw_claim_evidence(
            db, target_kind=CorrectionTargetKind.ASSERTION,
            claim_fingerprint=fingerprint, event_ids=event_ids, now=now,
        )
    return affected
