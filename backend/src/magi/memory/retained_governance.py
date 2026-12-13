"""Read durable deletion, correction and consent barriers for retained evidence."""

from __future__ import annotations

import json
from typing import Any

import aiosqlite

from .source_event_governance import (
    business_source_references, chat_session_source_reference,
    plugin_object_identity, plugin_revision_identity,
)


async def blocked_source_references(db: aiosqlite.Connection, references: tuple[str, ...]) -> set[str]:
    """Apply source, claim and correction barriers in one authoritative snapshot."""
    blocked = await withdrawn_source_references(db, references)
    candidates = json.dumps(sorted(set(references) | {"*"}))
    async with db.execute(
        """SELECT evidence.event_id FROM memory_correction_evidence_events evidence
        JOIN memory_corrections correction ON correction.correction_id = evidence.correction_id
        WHERE correction.state = 'active' AND correction.transition_cancelled_at IS NULL
          AND evidence.event_id IN (SELECT value FROM json_each(?))
        UNION SELECT '*' FROM memory_correction_evidence_fail_closed closed
        JOIN memory_corrections correction ON correction.correction_id = closed.correction_id
        WHERE correction.state = 'active' AND correction.transition_cancelled_at IS NULL""",
        (candidates,),
    ) as cursor:
        return blocked.union(str(row[0]) for row in await cursor.fetchall())


async def withdrawn_source_references(db: aiosqlite.Connection, references: tuple[str, ...]) -> set[str]:
    """Keep withdrawal absolute even for historical reads of corrected records."""
    candidates = json.dumps(sorted(set(references) | {"*"}))
    async with db.execute(
        """SELECT event_id FROM memory_source_event_tombstones
        WHERE event_id IN (SELECT value FROM json_each(?))
        UNION SELECT event_id FROM memory_projection_blocks
        WHERE event_id IN (SELECT value FROM json_each(?))
        UNION SELECT event_id FROM memory_forget_evidence_events
        WHERE event_id IN (SELECT value FROM json_each(?))
        UNION SELECT '*' FROM memory_forget_claim_rules WHERE evidence_fail_closed = 1""",
        (candidates, candidates, candidates),
    ) as cursor:
        return {str(row[0]) for row in await cursor.fetchall()}


async def source_forget_ranges(db: aiosqlite.Connection) -> list[tuple[float, float]]:
    async with db.execute(
        "SELECT range_start, range_end FROM memory_time_range_forget_barriers"
    ) as cursor:
        return [(float(row[0]), float(row[1])) for row in await cursor.fetchall()]


def history_references(payload: dict[str, Any]) -> tuple[str, ...]:
    """Use the same source, revision and session barriers for active and archived rows."""
    references = [str(payload["event_id"])]
    if plugin_object_identity(payload.get("source_item_id")):
        references.append(payload["source_item_id"])
        if plugin_revision_identity(payload.get("idempotency_key")):
            references.append(payload["idempotency_key"])
    if payload.get("turn_id"):
        references.append(str(payload["turn_id"]))
    if payload.get("user_id") and payload.get("session_id"):
        references.append(chat_session_source_reference(
            user_id=str(payload["user_id"]), session_id=str(payload["session_id"]),
        ))
    references.extend(business_source_references(
        source=str(payload["source"]), event_type=str(payload["event_type"]),
        source_item_id=payload.get("source_item_id"), idempotency_key=payload.get("idempotency_key"),
    ))
    return tuple(references)
