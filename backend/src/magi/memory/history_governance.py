"""Current deletion and correction decisions for the owner's historical originals."""
from __future__ import annotations

from dataclasses import dataclass
import json
from typing import TYPE_CHECKING, Any

import aiosqlite

from ..core.sqlite import sqlite_connection_async
from .l2.corrections.repository import get_subject_revision_generation
from .retained_governance import history_references, source_forget_ranges, withdrawn_source_references
from .sealed_originals import read_seals


if TYPE_CHECKING:
    from .l2.experiences.organization import OrganizationStore
    from .unified_store import UnifiedMemoryStore


_SOURCE_BARRIERS = """EXISTS(SELECT 1 FROM memory_source_event_tombstones)
    OR EXISTS(SELECT 1 FROM timeline_seals)
    OR EXISTS(SELECT 1 FROM memory_projection_blocks)
    OR EXISTS(SELECT 1 FROM memory_forget_evidence_events)
    OR EXISTS(SELECT 1 FROM memory_forget_claim_rules WHERE evidence_fail_closed = 1)"""


@dataclass(frozen=True, slots=True)
class SearchVisibility:
    """Revision and the independent checks required by this owner's discovery pass."""

    revision: int
    sources: bool
    ranges: bool
    corrections: bool
    omissions: bool


async def needs_withdrawal_checks(memory: Any, start: float, end: float) -> bool:
    """A count without lineage is safe only in the absence of withdrawal barriers."""
    async with sqlite_connection_async(memory.memory_db_path, profile="readonly") as db:
        (state,) = await db.execute_fetchall(
            f"""SELECT {_SOURCE_BARRIERS}
                OR EXISTS(SELECT 1 FROM memory_time_range_forget_barriers
                          WHERE range_start < ? AND range_end >= ?)""",
            (end, start),
        )
    return bool(state[0])


async def evidence_revision(memory: UnifiedMemoryStore) -> tuple[int | None, ...]:
    """Fence derived text against equal-count replacements and local projection writes."""
    async with sqlite_connection_async(memory.memory_db_path, profile="readonly") as db:
        async with db.execute(
            """SELECT c.generation, v.revision
               FROM memory_clear_state c JOIN history_visibility v USING (singleton_id)
               WHERE c.singleton_id = 1"""
        ) as cursor:
            row = await cursor.fetchone()
    if row is None or memory.memory_clear_in_progress():
        raise RuntimeError("Memory visibility unavailable")
    return (
        int(row[0]), int(row[1]), memory.memory_operation_epoch(), get_subject_revision_generation(),
        memory.l1.mutation_version if memory.l1 else None,
        memory.l3.mutation_version if memory.l3 else None,
    )


async def governance_revision(memory: Any) -> tuple[Any, ...]:
    """Fence continuations against clears, source withdrawals and correction changes."""
    async with sqlite_connection_async(memory.memory_db_path, profile="readonly") as db:
        return (memory.memory_operation_epoch(), *await visibility_revision(db))


async def visibility_revision(db: aiosqlite.Connection) -> tuple[Any, ...]:
    """Fence aggregate results that do not carry individual source identities."""
    (state,) = await db.execute_fetchall(
        """SELECT generation,
            (SELECT seal_revision FROM history_visibility WHERE singleton_id=1),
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
    return (get_subject_revision_generation(), *state)


async def governed_history(
    memory: Any, events: list[dict[str, Any]], *, reviewing: frozenset[str] = frozenset(),
) -> list[dict[str, Any]]:
    """Reject withdrawn material and mark corrections without promoting it to a current fact."""
    return await govern_batch(memory, [dict(event) for event in events], None, reviewing=reviewing)


async def govern_batch(
    memory: Any, events: list[dict[str, Any]], visibility: SearchVisibility | None,
    *, reviewing: frozenset[str] = frozenset(),
) -> list[dict[str, Any]]:
    """Govern owned rows in place, keeping their validated storage projections."""
    if not events:
        return []
    if visibility and not (visibility.sources or visibility.ranges or visibility.corrections):
        for event in events:
            event.update(correction_status="uncorrected", correction_event_id=None)
        return events

    corrections: dict[str, str | None] = {}
    unknown = False
    async with sqlite_connection_async(memory.memory_db_path, profile="readonly") as db:
        await db.execute("BEGIN")
        if visibility is None or visibility.sources:
            seals = await read_seals(db)
            if seals.events:
                events = [row for row in events if row["event_id"] in reviewing or seals.allows(row)]
            references = [history_references(event) for event in events]
            blocked = await withdrawn_source_references(db, tuple(ref for refs in references for ref in refs))
            if "*" in blocked:
                return []
            if blocked:
                events = [event for event, refs in zip(events, references, strict=True) if blocked.isdisjoint(refs)]
        if visibility is None or visibility.ranges:
            ranges = await source_forget_ranges(db)
            if ranges:
                events = [
                    event for event in events
                    if not any(start <= event["timestamp"] <= end for start, end in ranges)
                ]
        if visibility is None or visibility.corrections:
            unknown = bool(await db.execute_fetchall(
                """SELECT 1 FROM memory_correction_evidence_fail_closed closed
                   JOIN memory_corrections c USING(correction_id)
                   WHERE c.state = 'active' AND c.transition_cancelled_at IS NULL LIMIT 1"""
            ))
            rows = await db.execute_fetchall(
                """SELECT e.event_id, c.source_event_id
                   FROM memory_correction_evidence_events e JOIN memory_corrections c USING(correction_id)
                   WHERE c.state = 'active' AND c.transition_cancelled_at IS NULL
                     AND e.event_id IN (SELECT value FROM json_each(?))
                   ORDER BY c.created_at, c.correction_id""",
                (json.dumps([event["event_id"] for event in events]),),
            )
            corrections = {str(row[0]): row[1] for row in rows}
    for event in events:
        identity = event["event_id"]
        status = "later_corrected" if identity in corrections else "unknown" if unknown else "uncorrected"
        event.update(correction_status=status, correction_event_id=corrections.get(identity))
    return events


async def search_visibility(memory: Any, store: OrganizationStore | None) -> SearchVisibility:
    """Pin the eligibility checks and their shared revision in one read transaction."""
    async with sqlite_connection_async(memory.memory_db_path, profile="readonly") as db:
        await db.execute("BEGIN")
        (state,) = await db.execute_fetchall(
            f"""SELECT revision, {_SOURCE_BARRIERS},
                       EXISTS(SELECT 1 FROM memory_time_range_forget_barriers),
                       EXISTS(SELECT 1 FROM memory_corrections
                              WHERE state = 'active' AND transition_cancelled_at IS NULL)
                FROM history_visibility WHERE singleton_id=1"""
        )
        omissions = store is not None and await store.has_discovery_omissions(db)
    return SearchVisibility(int(state[0]), bool(state[1]), bool(state[2]), bool(state[3]), omissions)
