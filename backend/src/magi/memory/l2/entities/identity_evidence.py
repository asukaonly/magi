"""Event-scoped identity fences for interpretations of original evidence."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable
from typing import Any

import aiosqlite

from ..corrections.forget_governance import decode_evidence_event_ids


def _digest(event_id: str) -> str:
    return hashlib.sha256(event_id.encode()).hexdigest()


async def record_identity_evidence(
    db: aiosqlite.Connection, state: dict[str, Any], operation_id: str,
) -> None:
    """Capture both sides before rekeying. An empty key attests complete coverage."""
    ids: set[str] = set()
    for collection, field in (
        ("relationships", "evidence_event_ids"), ("assertions", "evidence_events"),
        ("mentions", "evidence_event_ids"), ("reviews", "evidence_event_ids"),
    ):
        for row in state[collection]:
            evidence, malformed = decode_evidence_event_ids(row[field])
            if malformed:
                # An unscoped operation must retain the global fence.
                return
            ids.update(evidence)
    for collection in ("names", "entity_links"):
        ids.update(row["event_id"] for row in state[collection])
    if state["claims"]:
        claims = [row["claim_id"] for row in state["claims"]]
        evidence_rows = await db.execute_fetchall(
            "SELECT DISTINCT event_id FROM l2_claim_evidence WHERE claim_id IN (SELECT value FROM json_each(?))",
            (json.dumps(claims),),
        )
        ids.update(row[0] for row in evidence_rows)
    if any(not isinstance(key, str) or not key.strip() for key in ids):
        return
    await db.executemany(
        "INSERT INTO entity_identity_evidence(operation_id, event_digest) VALUES (?, ?)",
        [(operation_id, ""), *((operation_id, _digest(key)) for key in ids)],
    )


async def identity_revisions(db: aiosqlite.Connection, event_ids: Iterable[str]) -> dict[str, list[str]]:
    """Bind every affected original to a deterministic list, including repeated decisions."""
    keys = {_digest(key): key for key in event_ids}
    if not keys:
        return {}
    rows = await db.execute_fetchall(
        """SELECT event_digest, operation_id FROM entity_identity_evidence
           WHERE event_digest IN (SELECT value FROM json_each(?)) ORDER BY event_digest, operation_id""",
        (json.dumps(list(keys)),),
    )
    changes: dict[str, list[str]] = {}
    for key, operation in rows:
        changes.setdefault(keys[key], []).append(operation)
    return changes
