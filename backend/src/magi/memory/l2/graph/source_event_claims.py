"""Find current and historical relationship claims supported by source events."""

from __future__ import annotations

import json
from typing import Any, Mapping

import aiosqlite

from ..corrections.fingerprints import relationship_claim_fingerprint, relationship_slot_key
from ..corrections.forget_governance import ForgottenClaim, decode_evidence_event_ids


def _candidate_query(*, history: bool) -> str:
    table = "knowledge_graph_versions" if history else "knowledge_graph"
    record_id = "version_id" if history else "triple_id"
    governed = "governance_complete = 1 AND" if history else ""
    authority = "correction_id" if history else "authority_ref"
    correction_ref = "correction_id" if history else "'correction:' || correction_id"
    history_columns = ", version_id, correction_id" if history else ""
    ordering = "created_at, version_id" if history else "triple_id"
    return f"""
        WITH events(event_id) AS (SELECT CAST(value AS TEXT) FROM json_each(?)),
        candidates(record_id) AS (
            SELECT {record_id} FROM {table}
            WHERE {governed} claim_fingerprint IN (
                SELECT claim_fingerprint FROM memory_claim_evidence_events
                WHERE event_id IN (SELECT event_id FROM events) AND target_kind = 'edge'
            )
            UNION ALL
            SELECT {record_id} FROM {table}_untracked_evidence
            WHERE event_id IN (SELECT event_id FROM events)
            UNION ALL
            SELECT {record_id} FROM {table}
            WHERE {governed} {authority} IN (
                SELECT {correction_ref} FROM memory_corrections
                WHERE source_event_id IN (SELECT event_id FROM events)
            )
        )
        SELECT triple_id, subject_id, predicate, object_id, slot_key, scope_key,
               claim_fingerprint, evidence_event_ids{history_columns}
        FROM {table}
        WHERE {record_id} IN (SELECT record_id FROM candidates)
        ORDER BY {ordering}
    """


_CURRENT_CLAIMS = _candidate_query(history=False)
_HISTORICAL_CLAIMS = _candidate_query(history=True)


async def relationship_claims_for_events(
    db: aiosqlite.Connection,
    event_ids: tuple[str, ...],
) -> dict[str, ForgottenClaim]:
    """Resolve source evidence, including raw snapshot and correction-only provenance."""
    params = (json.dumps(event_ids, ensure_ascii=False, separators=(",", ":")),)
    claims: dict[str, ForgottenClaim] = {}
    async with db.execute(_CURRENT_CLAIMS, params) as cursor:
        async for row in cursor:
            _add_relationship_claim(claims, key=str(row["triple_id"]), row=row)
    async with db.execute(_HISTORICAL_CLAIMS, params) as cursor:
        async for row in cursor:
            _add_relationship_claim(
                claims,
                key=f"history:{row['version_id']}",
                row=row,
                correction_id=str(row["correction_id"] or ""),
            )
    return claims


def _add_relationship_claim(
    claims: dict[str, ForgottenClaim],
    *,
    key: str,
    row: Mapping[str, Any],
    correction_id: str = "",
) -> None:
    record_id = str(row["triple_id"])
    slot = str(row["slot_key"] or "") or relationship_slot_key(
        subject_id=str(row["subject_id"] or ""),
        predicate=str(row["predicate"] or ""),
        object_id=str(row["object_id"] or ""),
    )
    fingerprint = str(row["claim_fingerprint"] or "") or relationship_claim_fingerprint(
        slot_key_value=slot,
        subject_id=str(row["subject_id"] or ""),
        predicate=str(row["predicate"] or ""),
        object_id=str(row["object_id"] or ""),
        scope_key_value=str(row["scope_key"] or "global"),
    )
    evidence_ids, _ = decode_evidence_event_ids(row["evidence_event_ids"])
    subject_id = str(row["subject_id"] or "").strip()
    object_id = str(row["object_id"] or "").strip()
    claims[key] = ForgottenClaim(
        record_id=record_id,
        claim_fingerprint=fingerprint,
        semantic_fingerprint=relationship_claim_fingerprint(
            slot_key_value=slot,
            subject_id=subject_id,
            predicate=str(row["predicate"] or ""),
            object_id=object_id,
        ),
        evidence_event_ids=evidence_ids,
        evidence_fail_closed=False,
        subject_keys=tuple(
            key for key in (subject_id, object_id if ":" in object_id else "") if key
        ),
        correction_ids=((correction_id,) if correction_id else ()),
    )
