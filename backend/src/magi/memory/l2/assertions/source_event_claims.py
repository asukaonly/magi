"""Resolve affected assertions from indexed source evidence and correction ownership."""

from __future__ import annotations

import json

import aiosqlite

from ..corrections.fingerprints import assertion_claim_fingerprint, assertion_slot_key
from ..corrections.forget_governance import ForgottenClaim, decode_evidence_event_ids
from ..corrections.ownership import CORRECTION_AUTHORITY_PREFIX


_ASSERTION_CLAIMS = """
    WITH events(event_id) AS (SELECT CAST(value AS TEXT) FROM json_each(?)),
    candidates(assertion_id) AS (
        SELECT member.assertion_id FROM tom_assertion_evidence_memberships AS member
        JOIN tom_trait_assertions AS assertion
          ON assertion.assertion_id = member.assertion_id AND assertion.claim_fingerprint = member.claim_fingerprint
        WHERE member.event_id IN (SELECT event_id FROM events)
        UNION ALL
        -- A pre-membership ledger may still require a first withdrawal even
        -- when none of its historical validity periods has an unambiguous link.
        SELECT assertion_id FROM tom_trait_assertions
        WHERE claim_fingerprint IN (
            SELECT ledger.claim_fingerprint FROM memory_claim_evidence_events AS ledger
            WHERE ledger.event_id IN (SELECT event_id FROM events) AND ledger.target_kind = 'assertion'
              AND ledger.support_withdrawn_at IS NULL AND NOT EXISTS (
                  SELECT 1 FROM tom_assertion_evidence_memberships AS member
                  WHERE member.event_id = ledger.event_id AND member.claim_fingerprint = ledger.claim_fingerprint
              ) AND NOT EXISTS (
                  SELECT 1 FROM tom_assertion_untracked_evidence AS raw
                  JOIN tom_trait_assertions AS owner ON owner.assertion_id = raw.assertion_id
                  WHERE raw.event_id = ledger.event_id AND owner.claim_fingerprint = ledger.claim_fingerprint
              )
        )
        UNION ALL
        SELECT assertion_id FROM tom_assertion_untracked_evidence
        WHERE event_id IN (SELECT event_id FROM events)
        UNION ALL
        SELECT assertion_id FROM tom_trait_assertions WHERE authority_ref IN (
            SELECT 'correction:' || correction_id FROM memory_corrections
            WHERE source_event_id IN (SELECT event_id FROM events)
        )
    )
    SELECT assertion_id, entity_id, entity_type, target_entity_id, trait_name, trait_value,
           slot_key, scope_key, claim_fingerprint, evidence_events, authority_ref
    FROM tom_trait_assertions WHERE assertion_id IN (SELECT assertion_id FROM candidates)
    ORDER BY assertion_id
"""


async def assertion_claims_for_events(
    db: aiosqlite.Connection,
    event_ids: tuple[str, ...],
) -> dict[str, ForgottenClaim]:
    """Resolve assertion records linked by the ledger, snapshot, or correction source."""
    claims: dict[str, ForgottenClaim] = {}
    async with db.execute(_ASSERTION_CLAIMS, (json.dumps(event_ids),)) as cursor:
        async for row in cursor:
            record_id = str(row["assertion_id"])
            slot = str(row["slot_key"] or "") or assertion_slot_key(
                entity_type=str(row["entity_type"] or ""),
                entity_id=str(row["entity_id"] or ""),
                trait_name=str(row["trait_name"] or ""),
                target_entity_id=str(row["target_entity_id"] or ""),
            )
            fingerprint = str(row["claim_fingerprint"] or "") or assertion_claim_fingerprint(
                slot_key_value=slot,
                trait_value=row["trait_value"],
                scope_key_value=str(row["scope_key"] or "global"),
            )
            evidence_ids, _ = decode_evidence_event_ids(row["evidence_events"])
            entity_id = str(row["entity_id"] or "").strip()
            target_id = str(row["target_entity_id"] or "").strip()
            authority = str(row["authority_ref"] or "")
            correction_id = (
                authority.removeprefix(CORRECTION_AUTHORITY_PREFIX)
                if authority.startswith(CORRECTION_AUTHORITY_PREFIX)
                else ""
            )
            claims[record_id] = ForgottenClaim(
                record_id=record_id,
                claim_fingerprint=fingerprint,
                semantic_fingerprint=assertion_claim_fingerprint(
                    slot_key_value=slot, trait_value=row["trait_value"]
                ),
                evidence_event_ids=evidence_ids,
                evidence_fail_closed=False,
                subject_keys=tuple(
                    key for key in (entity_id, target_id if ":" in target_id else "") if key
                ),
                correction_ids=(correction_id,) if correction_id else (),
            )
    return claims
