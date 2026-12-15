"""Current deletion and correction decisions for the owner's historical originals."""
from __future__ import annotations

import json
from typing import Any

from ..core.sqlite import sqlite_connection_async
from .l2.corrections.repository import get_subject_revision_generation
from .retained_governance import history_references, source_forget_ranges, withdrawn_source_references


async def needs_withdrawal_checks(memory: Any, start: float, end: float) -> bool:
    """A count without lineage is safe only in the absence of withdrawal barriers."""
    async with sqlite_connection_async(memory.memory_db_path, profile="readonly") as db:
        (state,) = await db.execute_fetchall(
            """SELECT EXISTS(SELECT 1 FROM memory_source_event_tombstones)
                OR EXISTS(SELECT 1 FROM memory_projection_blocks)
                OR EXISTS(SELECT 1 FROM memory_forget_evidence_events)
                OR EXISTS(SELECT 1 FROM memory_forget_claim_rules WHERE evidence_fail_closed = 1)
                OR EXISTS(SELECT 1 FROM memory_time_range_forget_barriers
                          WHERE range_start < ? AND range_end >= ?)""",
            (end, start),
        )
    return bool(state[0])


async def governance_revision(memory: Any) -> tuple[Any, ...]:
    """Fence continuations against clears, source withdrawals and correction changes."""
    async with sqlite_connection_async(memory.memory_db_path, profile="readonly") as db:
        (state,) = await db.execute_fetchall(
            """SELECT generation,
                (SELECT COUNT(*) FROM memory_source_event_tombstones),
                (SELECT COUNT(*) FROM memory_projection_blocks),
                (SELECT COUNT(*) FROM memory_time_range_forget_barriers),
                (SELECT COUNT(*) FROM memory_forget_evidence_events),
                (SELECT MAX(updated_at) FROM memory_forget_operations),
                (SELECT COUNT(*) FROM memory_correction_evidence_events),
                (SELECT COUNT(*) FROM memory_corrections
                 WHERE state = 'active' AND transition_cancelled_at IS NULL)
               FROM memory_clear_state WHERE singleton_id=1"""
        )
    return (memory.memory_operation_epoch(), get_subject_revision_generation(), *state)


async def governed_history(memory: Any, events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Reject withdrawn material and mark corrections without promoting it to a current fact."""
    if not events:
        return []
    references = {event["event_id"]: history_references(event) for event in events}
    async with sqlite_connection_async(memory.memory_db_path, profile="readonly") as db:
        await db.execute("BEGIN")
        blocked = await withdrawn_source_references(db, tuple(ref for refs in references.values() for ref in refs))
        if "*" in blocked:
            return []
        ranges = await source_forget_ranges(db)
        unknown = await db.execute_fetchall(
            """SELECT 1 FROM memory_correction_evidence_fail_closed closed
               JOIN memory_corrections c USING(correction_id)
               WHERE c.state = 'active' AND c.transition_cancelled_at IS NULL LIMIT 1"""
        )
        rows = await db.execute_fetchall(
            """SELECT e.event_id, c.source_event_id
               FROM memory_correction_evidence_events e JOIN memory_corrections c USING(correction_id)
               WHERE c.state = 'active' AND c.transition_cancelled_at IS NULL
                 AND e.event_id IN (SELECT value FROM json_each(?))
               ORDER BY c.created_at, c.correction_id""",
            (json.dumps(list(references)),),
        )
    corrections = {str(row[0]): row[1] for row in rows}
    kept = []
    for event in events:
        identity = event["event_id"]
        if blocked.intersection(references[identity]):
            continue
        if any(start <= event["timestamp"] <= end for start, end in ranges):
            continue
        status = "later_corrected" if identity in corrections else "unknown" if unknown else "uncorrected"
        kept.append({**event, "correction_status": status, "correction_event_id": corrections.get(identity)})
    return kept


async def search_visibility(memory: Any) -> tuple[int, bool]:
    """Pin discovery feedback and prove when no per-record checks can exclude a row."""
    async with sqlite_connection_async(memory.memory_db_path, profile="readonly") as db:
        (state,) = await db.execute_fetchall(
            """SELECT revision,
                   EXISTS(SELECT 1 FROM memory_source_event_tombstones)
                OR EXISTS(SELECT 1 FROM memory_projection_blocks)
                OR EXISTS(SELECT 1 FROM memory_forget_evidence_events)
                OR EXISTS(SELECT 1 FROM memory_forget_claim_rules WHERE evidence_fail_closed = 1)
                OR EXISTS(SELECT 1 FROM memory_time_range_forget_barriers)
                OR EXISTS(SELECT 1 FROM memory_corrections
                          WHERE state = 'active' AND transition_cancelled_at IS NULL)
                OR EXISTS(SELECT 1 FROM experience_feedback)
                OR EXISTS(SELECT 1 FROM experience_members)
               FROM history_visibility WHERE singleton_id=1"""
        )
    return int(state[0]), not bool(state[1])
