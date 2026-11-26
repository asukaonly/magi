"""Read complete assertion support independently of its bounded display snapshot."""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass

import aiosqlite

from ..corrections.evidence_ledger import ClaimEvidenceRecord


@dataclass(frozen=True)
class AssertionEvidenceSupport:
    records: list[ClaimEvidenceRecord]
    raw_only_ids: list[str]

    @property
    def event_ids(self) -> list[str]:
        return [record.event_id for record in self.records] + self.raw_only_ids


async def link_assertion_evidence(
    db: aiosqlite.Connection, assertion_id: str, claim_fingerprint: str, event_ids: Iterable[str],
) -> None:
    """Keep the row a projection admitted, including evidence observed before materialization."""
    await db.execute(
        """INSERT INTO tom_assertion_evidence_memberships(assertion_id, claim_fingerprint, event_id)
        SELECT ?, ?, value FROM json_each(?) WHERE 1 ON CONFLICT DO NOTHING""",
        (assertion_id, claim_fingerprint, json.dumps(list(event_ids))),
    )


async def assertion_evidence_records(
    db: aiosqlite.Connection, assertion_ids: Iterable[str],
) -> dict[str, list[ClaimEvidenceRecord]]:
    """Read ledger records for the requested assertion rows and their current values."""
    by_assertion: dict[str, list[ClaimEvidenceRecord]] = {}
    async with db.execute(
        """WITH requested AS (
               SELECT assertion_id, claim_fingerprint FROM tom_trait_assertions
               WHERE assertion_id IN (SELECT value FROM json_each(?))
           ), linked AS (
               SELECT m.assertion_id, m.claim_fingerprint, m.event_id
               FROM requested AS a JOIN tom_assertion_evidence_memberships AS m
                 ON m.assertion_id = a.assertion_id AND m.claim_fingerprint = a.claim_fingerprint
               UNION
               SELECT a.assertion_id, a.claim_fingerprint, raw.event_id
               FROM requested AS a JOIN tom_assertion_untracked_evidence AS raw
                 ON raw.assertion_id = a.assertion_id
           )
           SELECT linked.assertion_id, e.event_id, e.observed_at, e.observed_from, e.observed_to,
                  e.observed_at_is_approximate, e.support_withdrawn_at
           FROM linked JOIN memory_claim_evidence_events AS e
             ON e.target_kind = 'assertion' AND e.claim_fingerprint = linked.claim_fingerprint
             AND e.event_id = linked.event_id
           ORDER BY linked.assertion_id, e.observed_at, e.event_id""",
        (json.dumps(list(assertion_ids)),),
    ) as cursor:
        async for identity, event_id, at, start, end, approximate, withdrawn_at in cursor:
            by_assertion.setdefault(identity, []).append(
                ClaimEvidenceRecord(event_id, at, start, end, bool(approximate), withdrawn_at)
            )
    return by_assertion


def active_assertion_evidence(
    records: Iterable[ClaimEvidenceRecord], raw_ids: Iterable[str],
) -> AssertionEvidenceSupport:
    """Honor durable withdrawals even if a display snapshot still carries the ID."""
    snapshot = dict.fromkeys(raw_ids)
    active = []
    for record in records:
        snapshot.pop(record.event_id, None)
        if record.support_withdrawn_at is None:
            active.append(record)
    return AssertionEvidenceSupport(records=active, raw_only_ids=list(snapshot))
