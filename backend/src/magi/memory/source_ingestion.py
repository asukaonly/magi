"""Authoritative source-event commit boundary for durable memory."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import TYPE_CHECKING

from ..core.sqlite import sqlite_connection_async
from ..events.domain_payloads import SourceEventEmitted
from ..events.events import Event, EventTypes
from ..events.payload_helpers import expect_payload
from .clear_generation import current_memory_clear_state
from .source_event_governance import source_event_tombstone_ids, source_revision_identity
from .source_event_projection import build_source_memory_event

if TYPE_CHECKING:
    from .unified_store import UnifiedMemoryStore


class SourceCommitOutcome(str, Enum):
    """Terminal outcomes accepted by the source sync cursor contract."""

    PERSISTED = "persisted"
    DUPLICATE = "duplicate"
    GOVERNED_SKIP = "governed_skip"


@dataclass(frozen=True, slots=True)
class SourceCommitReceipt:
    """Proof that one source event reached a terminal L1-owned outcome."""

    event_id: str
    outcome: SourceCommitOutcome
    skip_reason: str | None = None


@dataclass(frozen=True, slots=True)
class SourceIngestionBoundary:
    """Clear state captured atomically before one source batch starts."""

    expected_epoch: int
    clear_generation: int
    clear_cutoff_at: float


class SourceCommitDeferredError(RuntimeError):
    """Raised when a source event must be retried before its cursor can advance."""


class SourceEventCommitter:
    """Commit source events synchronously and return an explicit durable receipt."""

    _GOVERNED_SKIP_REASONS = frozenset(
        {
            "memory_clear_epoch_changed",
            "source_event_forgotten",
            "time_range_forgotten",
        }
    )

    def __init__(self, *, unified_memory: UnifiedMemoryStore) -> None:
        self._unified_memory = unified_memory

    async def blocked_source_revisions(
        self, identities: list[tuple[str, str]],
    ) -> set[tuple[str, str]]:
        """Check both permanent object and version barriers before durable staging."""
        if not identities:
            return set()
        revisions = {(obj, version): source_revision_identity(obj, version) for obj, version in identities}
        candidates = {obj for obj, _ in revisions} | set(revisions.values())
        async with self._unified_memory.memory_operation_guard():
            async with sqlite_connection_async(self._unified_memory.memory_db_path) as db:
                blocked = await source_event_tombstone_ids(db, candidates)
        return {key for key, revision in revisions.items() if key[0] in blocked or revision in blocked}

    async def capture_ingestion_boundary(self) -> SourceIngestionBoundary:
        """Capture process and durable clear state in one admitted operation."""

        async with self._unified_memory.memory_operation_guard():
            expected_epoch = int(self._unified_memory.memory_operation_epoch())
            generation, cutoff_at = await current_memory_clear_state(
                str(self._unified_memory.memory_db_path)
            )
        return SourceIngestionBoundary(
            expected_epoch=expected_epoch,
            clear_generation=generation,
            clear_cutoff_at=cutoff_at,
        )

    async def commit(
        self,
        event: Event,
        *,
        expected_epoch: int,
        clear_generation: int,
        clear_cutoff_at: float,
        allow_pre_clear_events: bool,
    ) -> SourceCommitReceipt:
        """Commit one source event or raise without granting cursor progress."""

        if event.type != EventTypes.SOURCE_EVENT_EMITTED:
            raise ValueError(f"Unsupported source commit event type: {event.type}")
        payload = expect_payload(event, SourceEventEmitted)
        memory_event = build_source_memory_event(
            payload,
            event_id=str(event.event_id),
            correlation_id=event.correlation_id,
            causation_id=event.causation_id,
            trace_context=event.trace_context,
        )
        if (
            int(clear_generation) > 0
            and not allow_pre_clear_events
            and float(memory_event.timestamp) <= float(clear_cutoff_at)
        ):
            return SourceCommitReceipt(
                event_id=str(event.event_id),
                outcome=SourceCommitOutcome.GOVERNED_SKIP,
                skip_reason="memory_clear_cutoff",
            )
        result = await self._unified_memory.ingest_event(
            memory_event,
            expected_epoch=int(expected_epoch),
        )
        skip_reason = str(result.get("skip_reason") or "")
        if skip_reason in self._GOVERNED_SKIP_REASONS:
            return SourceCommitReceipt(
                event_id=str(result.get("event_id") or event.event_id),
                outcome=SourceCommitOutcome.GOVERNED_SKIP,
                skip_reason=skip_reason,
            )
        if result.get("skipped"):
            raise SourceCommitDeferredError(
                f"Source memory commit deferred: {skip_reason or 'unknown'}"
            )
        if not bool(result.get("l1_confirmed")):
            raise SourceCommitDeferredError(
                "Source memory commit completed without L1 confirmation"
            )
        return SourceCommitReceipt(
            event_id=str(result.get("event_id") or event.event_id),
            outcome=(
                SourceCommitOutcome.PERSISTED
                if bool(result.get("l1_written"))
                else SourceCommitOutcome.DUPLICATE
            ),
        )


__all__ = [
    "SourceCommitDeferredError",
    "SourceCommitOutcome",
    "SourceCommitReceipt",
    "SourceIngestionBoundary",
    "SourceEventCommitter",
]
