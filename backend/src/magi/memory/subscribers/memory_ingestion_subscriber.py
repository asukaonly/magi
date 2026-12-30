"""Process translated memory events in admission order on a bounded background queue."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING

from magi.events.backend import MessageBusBackend
from magi.events.events import Event, EventTypes, published_memory_epoch
from magi.memory.event_contracts import MemoryEvent
from magi.memory.event_translation import translate

if TYPE_CHECKING:
    from magi.memory import UnifiedMemoryStore

logger = logging.getLogger(__name__)


_SUBSCRIBED_EVENT_TYPES = (
    EventTypes.TOOL_INVOCATION_COMPLETED,
    EventTypes.SPAN_COMPLETED,
    EventTypes.USER_MESSAGE_RECEIVED,
    EventTypes.ASSISTANT_RESPONSE_PRODUCED,
    EventTypes.TASK_STARTED,
    EventTypes.TASK_COMPLETED,
    EventTypes.TASK_FAILED,
    EventTypes.SKILL_INVOCATION_COMPLETED,
)


@dataclass(slots=True)
class _Counters:
    events_received: int = 0
    events_processed: int = 0
    events_skipped: int = 0
    events_failed: int = 0
    l1_stored: int = 0
    l1_filtered: int = 0
    l4_skills_updated: int = 0


class MemoryIngestionSubscriber:
    def __init__(self, *, event_bus: MessageBusBackend, unified_memory: UnifiedMemoryStore) -> None:
        self._counters = _Counters()
        self._bus = event_bus
        self._unified = unified_memory
        self._sub_ids: list[str] = []
        self._queue: asyncio.Queue[tuple[MemoryEvent, int]] = asyncio.Queue(maxsize=128)
        self._worker: asyncio.Task[None] | None = None
        self._admission_lock = asyncio.Lock()
        self._stopped = False

    def statistics(self) -> dict[str, int]:
        """Report actual subscriber outcomes independently of projection workers."""
        return {**asdict(self._counters), "subscription_count": len(self._sub_ids)}

    async def start(self) -> None:
        if self._sub_ids:
            return
        self._stopped = False
        try:
            for event_type in _SUBSCRIBED_EVENT_TYPES:
                sid = await self._bus.subscribe(event_type, self._on_event, allow_backpressure=True)
                self._sub_ids.append(sid)
        except (Exception, asyncio.CancelledError):
            await self.stop()
            raise

    async def stop(self) -> None:
        for sid in list(self._sub_ids):
            try:
                await self._bus.unsubscribe(sid)
            except Exception:
                logger.exception("memory ingestion subscriber unsubscribe failed")
        self._sub_ids.clear()
        async with self._admission_lock:
            self._stopped = True
        await self.drain()

    async def drain(self) -> None:
        await self._queue.join()

    async def _on_event(self, event: Event) -> None:
        self._counters.events_received += 1
        expected_epoch = published_memory_epoch(event)
        if expected_epoch is None:
            self._counters.events_failed += 1
            logger.error(
                "memory ingest rejected event without a valid publication epoch: " "event_type=%s",
                event.type,
            )
            return
        try:
            memory_event = translate(event)
        except Exception:
            self._counters.events_failed += 1
            raise
        if memory_event is None:
            self._counters.events_skipped += 1
            return
        async with self._admission_lock:
            if self._stopped:
                self._counters.events_skipped += 1
                return
            await self._queue.put((memory_event, expected_epoch))
            if self._worker is None or self._worker.done():
                self._worker = asyncio.create_task(self._consume_ready())

    async def _consume_ready(self) -> None:
        while not self._queue.empty():
            event, epoch = self._queue.get_nowait()
            try:
                await self._safe_ingest(event, epoch)
            finally:
                self._queue.task_done()

    async def _safe_ingest(self, memory_event: MemoryEvent, expected_epoch: int) -> None:
        try:
            receipt = await self._unified.ingest_event(memory_event, expected_epoch=expected_epoch)
            if receipt.get("skipped"):
                self._counters.events_skipped += 1
                return
            if receipt["l1_written"]:
                self._counters.l1_stored += 1
            else:
                self._counters.l1_filtered += 1
            if receipt["l4_skill_id"]:
                self._counters.l4_skills_updated += 1
            self._counters.events_processed += 1
        except Exception:
            self._counters.events_failed += 1
            logger.exception("Memory ingest failed for event_type=%s", memory_event.event_type)
