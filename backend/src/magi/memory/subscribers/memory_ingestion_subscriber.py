"""Process translated memory events in admission order on a bounded background queue."""

from __future__ import annotations
import asyncio
import logging
from magi.memory.event_contracts import MemoryEvent

from magi.events.events import Event, EventTypes, published_memory_epoch
from magi.memory.event_translation import translate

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


class MemoryIngestionSubscriber:
    def __init__(self, *, event_bus, unified_memory):
        self._bus = event_bus
        self._unified = unified_memory
        self._sub_ids: list[str] = []
        self._queue: asyncio.Queue[tuple[MemoryEvent, int]] = asyncio.Queue(maxsize=128)
        self._worker: asyncio.Task[None] | None = None
        self._admission_lock = asyncio.Lock()
        self._stopped = False

    async def start(self) -> None:
        self._stopped = False
        for event_type in _SUBSCRIBED_EVENT_TYPES:
            sid = await self._bus.subscribe(event_type, self._on_event, allow_backpressure=True)
            self._sub_ids.append(sid)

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
        expected_epoch = published_memory_epoch(event)
        if expected_epoch is None:
            logger.error(
                "memory ingest rejected event without a valid publication epoch: " "event_type=%s",
                event.type,
            )
            return
        memory_event = translate(event)
        if memory_event is None:
            return
        async with self._admission_lock:
            if self._stopped:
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

    async def _safe_ingest(self, memory_event, expected_epoch: int) -> None:
        try:
            await self._unified.ingest_event(
                memory_event,
                expected_epoch=expected_epoch,
            )
        except Exception:
            logger.exception("memory ingest failed for event_type=%s", memory_event.event_type)
