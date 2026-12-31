"""Fail-closed write boundary for derived L1 projections."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any, Literal

from .event_admission import admit_event, admit_events
from .event_contracts import MemoryEvent


class UnifiedGovernedL1WriteMixin:
    """Serialize derived L1 writes with forget barriers and source governance."""

    l1: Any
    memory_db_path: str
    _clear_barrier: Any
    _write_lock: Any

    @asynccontextmanager
    async def governed_l1_write_guard(self) -> AsyncIterator[None]:
        """Serialize a source reservation with durable forget selection."""
        async with self._clear_barrier.operation():
            async with self._write_lock:
                yield

    async def governed_l1_event_rejection_reason(
        self,
        event: MemoryEvent,
    ) -> Literal["time_range", "source_reference"] | None:
        """Return the durable rule that would reject one derived L1 event."""
        async with self.governed_l1_write_guard():
            return await self.governed_l1_event_rejection_reason_guarded(event)

    async def store_governed_l1_event(self, event: MemoryEvent) -> str | None:
        """Persist a derived event, returning None when a forget barrier rejects it."""
        async with self._clear_barrier.operation():
            return await self._store_governed_l1_event_guarded(event)

    async def _store_governed_l1_event_guarded(self, event: MemoryEvent) -> str | None:
        if self.l1 is None:
            raise RuntimeError("L1 memory is unavailable for governed projection")
        async with self._write_lock:
            return await self.store_governed_l1_event_under_write_lock(event)

    async def governed_l1_event_rejection_reason_guarded(
        self,
        event: MemoryEvent,
    ) -> Literal["time_range", "source_reference"] | None:
        return (await admit_event(self.memory_db_path, event)).rejection

    async def store_governed_l1_events_under_write_lock(
        self, events: list[MemoryEvent],
    ) -> list[str | None]:
        """Keep the caller's write lock through admission and the bounded append."""
        if self.l1 is None:
            raise RuntimeError("L1 memory is unavailable for governed projection")
        if len(events) > 100:
            raise ValueError("A governed write batch cannot exceed 100 events")
        decisions = await admit_events(self.memory_db_path, events)
        accepted = [event for event, decision in zip(events, decisions, strict=True) if not decision.rejection]
        stored = iter(await self.l1.store_batch(accepted))
        return [None if decision.rejection else str(next(stored)) for decision in decisions]

    async def store_governed_l1_event_under_write_lock(
        self,
        event: MemoryEvent,
    ) -> str | None:
        """Store one event while the caller holds ``governed_l1_write_guard``."""
        if self.l1 is None:
            raise RuntimeError("L1 memory is unavailable for governed projection")
        rejection_reason = await self.governed_l1_event_rejection_reason_guarded(
            event
        )
        if rejection_reason is not None:
            return None
        return str(await self.l1.store(event))


__all__ = ["UnifiedGovernedL1WriteMixin"]
