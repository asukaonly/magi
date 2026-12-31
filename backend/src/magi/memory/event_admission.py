"""Resolve one projected occurrence against a single durable governance snapshot."""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal

import aiosqlite

from ..core.sqlite import sqlite_transaction_async
from .event_contracts import MemoryEvent
from .source_event_governance import (
    TimeRangeGovernanceDecision,
    govern_source_events_by_time_range,
    memory_event_source_references,
    source_event_tombstone_ids,
    source_turn_cutoffs,
)


@dataclass(frozen=True, slots=True)
class EventAdmission:
    time_range: TimeRangeGovernanceDecision
    source_withdrawn: bool

    @property
    def rejection(self) -> Literal["time_range", "source_reference"] | None:
        if self.time_range.delete_l1_event:
            return "time_range"
        return "source_reference" if self.source_withdrawn else None

    @property
    def blocks_derivations(self) -> bool:
        return self.time_range.blocks_derivations or self.source_withdrawn


async def source_reference_withdrawn(
    db: aiosqlite.Connection,
    references: Iterable[str],
    *,
    turn_id: str | None,
    accepted_at: float,
) -> bool:
    """A replay after turn withdrawal needs a provably newer acceptance."""
    if await source_event_tombstone_ids(db, references):
        return True
    identity = (turn_id or "").strip()
    if not identity:
        return False
    cutoff = (await source_turn_cutoffs(db, (identity,))).get(identity)
    if cutoff is None:
        return False
    return not math.isfinite(accepted_at) or accepted_at <= cutoff


async def admit_event(memory_db_path: str, event: MemoryEvent) -> EventAdmission:
    """Check original and derivation eligibility under the caller's write lock."""
    return (await admit_events(memory_db_path, [event]))[0]


async def admit_events(memory_db_path: str, events: list[MemoryEvent]) -> list[EventAdmission]:
    """Check each event independently using one snapshot under the write lock."""
    decisions = []
    async with sqlite_transaction_async(memory_db_path) as db:
        await db.execute("BEGIN IMMEDIATE")
        for event in events:
            time_range = await govern_source_events_by_time_range(
                db, event_ids=(event.event_id, event.turn_id), observed_from=event.timestamp,
            )
            source_withdrawn = await source_reference_withdrawn(
                db, memory_event_source_references(event),
                turn_id=event.turn_id, accepted_at=event.created_at,
            )
            decisions.append(EventAdmission(time_range, source_withdrawn))
    return decisions
