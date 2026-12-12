"""Read durable deletion, correction and consent barriers for retained evidence."""

from __future__ import annotations

import json

import aiosqlite


async def blocked_source_references(db: aiosqlite.Connection, references: tuple[str, ...]) -> set[str]:
    """Apply source, claim and correction barriers in one authoritative snapshot."""
    candidates = json.dumps(sorted(set(references) | {"*"}))
    async with db.execute(
        """SELECT event_id FROM memory_source_event_tombstones
        WHERE event_id IN (SELECT value FROM json_each(?))
        UNION SELECT event_id FROM memory_projection_blocks
        WHERE event_id IN (SELECT value FROM json_each(?))
        UNION SELECT event_id FROM memory_forget_evidence_events
        WHERE event_id IN (SELECT value FROM json_each(?))
        UNION SELECT evidence.event_id FROM memory_correction_evidence_events evidence
        JOIN memory_corrections correction ON correction.correction_id = evidence.correction_id
        WHERE correction.state = 'active' AND correction.transition_cancelled_at IS NULL
          AND evidence.event_id IN (SELECT value FROM json_each(?))
        UNION SELECT '*' FROM memory_correction_evidence_fail_closed closed
        JOIN memory_corrections correction ON correction.correction_id = closed.correction_id
        WHERE correction.state = 'active' AND correction.transition_cancelled_at IS NULL
        UNION SELECT '*' FROM memory_forget_claim_rules WHERE evidence_fail_closed = 1""",
        (candidates, candidates, candidates, candidates),
    ) as cursor:
        return {str(row[0]) for row in await cursor.fetchall()}


async def source_forget_ranges(db: aiosqlite.Connection) -> list[tuple[float, float]]:
    async with db.execute(
        "SELECT range_start, range_end FROM memory_time_range_forget_barriers"
    ) as cursor:
        return [(float(row[0]), float(row[1])) for row in await cursor.fetchall()]
