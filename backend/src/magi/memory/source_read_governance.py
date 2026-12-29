"""Apply durable memory boundaries to transient source evidence without ingesting it."""
from __future__ import annotations

from bisect import bisect_left
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
import math
from typing import Any

import aiosqlite

from ..core.sqlite import sqlite_connection_async
from .clear_generation import memory_clear_state_on_connection
from .retained_governance import withdrawn_source_references
from .sealed_originals import read_seals
from .source_event_governance import (
    business_source_references, matching_time_range_forget_barriers, plugin_object_identity,
    source_revision_identity,
)


@dataclass(frozen=True)
class ReadBoundary:
    epoch: int
    generation: int
    cutoff_at: float
    forget_signature: tuple[int, float]
    visibility: tuple[Any, ...] = field(compare=False)
    seal_revision: int = 0


@dataclass(frozen=True, slots=True)
class EvidenceRead:
    """The identities and occurrence time of one independently governed record."""

    source_type: str
    source_item_id: str
    occurred_at: float | None
    event_ids: tuple[str, ...]
    historical: bool = False
    source_version: str | None = None

    def references(self) -> tuple[str, ...]:
        refs = list(business_source_references(
            source=self.source_type, event_type="SOURCE_EVENT", source_item_id=self.source_item_id,
        ))
        if plugin_object_identity(self.source_item_id):
            refs.append(self.source_item_id)
        if self.source_item_id and self.source_version:
            refs.append(source_revision_identity(self.source_item_id, self.source_version))
        return (*self.event_ids, *refs)


async def _has_time_barrier(db: aiosqlite.Connection, times: list[float | None]) -> bool:
    if None in times:
        # An undated record could fall inside any forget interval.
        rows = await db.execute_fetchall("SELECT 1 FROM memory_time_range_forget_barriers LIMIT 1")
        return bool(rows)
    ordered = sorted({time for time in times if time is not None})
    if not ordered:
        return False
    barriers = await matching_time_range_forget_barriers(
        db, observed_from=ordered[0], observed_to=ordered[-1],
    )
    for barrier in barriers:
        # Only actual occurrences count. A barrier between two dates is safe.
        pos = bisect_left(ordered, barrier.range_start)
        if pos < len(ordered) and ordered[pos] <= barrier.range_end:
            return True
    return False


class SourceReadGovernance:
    def __init__(self, memory: Any) -> None:
        self.memory = memory

    async def _boundary(self, db: aiosqlite.Connection) -> ReadBoundary:
        from .history_governance import visibility_revision

        generation, cutoff = await memory_clear_state_on_connection(db)
        rows = await db.execute_fetchall(
            """SELECT COUNT(*), COALESCE(MAX(updated_at), 0),
                      (SELECT seal_revision FROM history_visibility WHERE singleton_id=1)
               FROM memory_forget_operations"""
        )
        return ReadBoundary(self.memory.memory_operation_epoch(), generation, cutoff,
                            (int(rows[0][0]), float(rows[0][1])), await visibility_revision(db),
                            seal_revision=int(rows[0][2]))

    async def capture(self) -> ReadBoundary:
        async with self.memory.memory_operation_guard():
            async with sqlite_connection_async(self.memory.memory_db_path) as db:
                return await self._boundary(db)

    async def unchanged(self, boundary: ReadBoundary) -> bool:
        current = await self.capture()
        return current == boundary

    async def visible(
        self, boundary: ReadBoundary, *, source_type: str, source_item_id: str,
        occurred_at: float | None, event_ids: list[str],
        historical: bool = False, source_version: str | None = None,
    ) -> bool:
        """Check one live source result independently of unrelated live results."""
        read = EvidenceRead(
            source_type, source_item_id, occurred_at, tuple(event_ids), historical, source_version,
        )
        return await self.all_visible(boundary, [read])

    async def all_visible(
        self, boundary: ReadBoundary, reads: Sequence[EvidenceRead], *, derived: bool = False,
    ) -> bool:
        """Invalidate the whole retained result if any original or neighbor is blocked."""
        times = [read.occurred_at for read in reads]
        if any(time is not None and not math.isfinite(time) for time in times):
            return False
        if boundary.generation and any(time is None or time <= boundary.cutoff_at for time in times):
            return False
        async with self.memory.memory_operation_guard():
            async with sqlite_connection_async(self.memory.memory_db_path) as db:
                current = await self._boundary(db)
                if current != boundary or (derived and current.visibility != boundary.visibility):
                    return False
                references = tuple(ref for read in reads for ref in read.references())
                seals = await read_seals(db)
                if not seals.events.isdisjoint(references) or any(
                    read.source_type == "manual_entry" and read.source_item_id in seals.entries for read in reads
                ):
                    return False
                if await withdrawn_source_references(db, references) or await _has_time_barrier(db, times):
                    return False

        current_ids: set[str] = set()
        event_ids: list[str] = []
        for read in reads:
            event_ids.extend(read.event_ids)
            if not read.historical:
                current_ids.update(event_id.strip() for event_id in read.event_ids)
        if event_ids:
            from .hybrid_retrieval.correction_evidence_governance import decide_l1_correction_evidence

            decision = await decide_l1_correction_evidence(self.memory, event_ids)
            if decision.drop_all or decision.missing_event_id_count:
                return False
            if current_ids.intersection(decision.blocked_event_ids):
                return False
        current = await self.capture()
        return current == boundary and (not derived or current.visibility == boundary.visibility)


class ReadDependencies:
    """One turn's non-serializable release checks, shared by nested reads and live grants."""

    def __init__(self) -> None:
        self._origin: tuple[SourceReadGovernance, ReadBoundary] | None = None
        self._private_read = False
        self._checks: list[Callable[[], Awaitable[None]]] = []
        self._derived = False
        self._reads: set[EvidenceRead] = set()
        self._bindings: dict[tuple[str, str], Callable[[], Any]] = {}

    @property
    def bound(self) -> bool:
        """Whether new private working material relies on this live grant."""
        return self._private_read or self._origin is not None

    def protect_private_read(self, check: Callable[[], Awaitable[None]] | None = None) -> None:
        """Keep tool material out of replay and revalidate governed results on release."""
        self._private_read = True
        if check is not None:
            self._checks.append(check)

    def include(
        self, governance: SourceReadGovernance, boundary: ReadBoundary, reads: Sequence[EvidenceRead],
        bindings: dict[tuple[str, str], Callable[[], Any]], *, derived: bool = False,
    ) -> None:
        """Keep the original identities, never private text or a previous allow decision."""
        if self._origin is None:
            self._origin = (governance, boundary)
        elif self._origin[1] != boundary:
            raise RuntimeError("Memory changed during the current turn")
        self._derived |= derived
        self._reads.update(reads)
        for key, verify in bindings.items():
            self._bindings.setdefault(key, verify)

    async def recheck(self) -> None:
        """Revalidate every contributed source before releasing the combined result."""
        checked = 0
        while True:
            while checked < len(self._checks):
                await self._checks[checked]()
                checked += 1
            if self._origin is None:
                return
            governance, boundary = self._origin
            reads, derived = tuple(self._reads), self._derived
            if not await governance.all_visible(boundary, reads, derived=derived):
                raise RuntimeError("Retrieved evidence is no longer available")
            # Parallel reads share this turn. Include any finished during the await.
            if (len(reads) == len(self._reads) and derived == self._derived
                    and checked == len(self._checks)):
                break
        for verify in tuple(self._bindings.values()):
            verify()
