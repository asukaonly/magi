"""Count embedding work from dequeue until the batch has finished."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from typing import Protocol, TypeVar

EMBEDDING_BATCH_SIZE = 32
EMBEDDING_BATCH_WAIT_SECONDS = 0.1

_Item = TypeVar("_Item")
logger = logging.getLogger(__name__)


class _BatchState(Protocol):
    _embedding_active_count: int
    _embedding_batch_size: int
    _embedding_batch_wait_seconds: float


async def run_embedding_batch_worker(
    state: _BatchState,
    queue: asyncio.Queue[_Item | None] | None,
    process: Callable[[list[_Item]], Awaitable[None]],
) -> None:
    if queue is None:
        return

    async def take(batch: list[_Item]) -> bool:
        item = await queue.get()
        if item is None:
            queue.task_done()
            return False
        batch.append(item)
        state._embedding_active_count += 1
        return True

    while True:
        batch: list[_Item] = []
        stopping = False
        try:
            if not await take(batch):
                return
            deadline = time.monotonic() + state._embedding_batch_wait_seconds
            while len(batch) < state._embedding_batch_size:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                try:
                    if not await asyncio.wait_for(take(batch), timeout=remaining):
                        stopping = True
                        break
                except asyncio.TimeoutError:
                    break
            for attempt in range(2):
                try:
                    await process(batch)
                    break
                except Exception as exc:
                    logger.warning(
                        "Embedding batch failed: attempt=%d size=%d error_type=%s",
                        attempt + 1, len(batch), type(exc).__name__,
                    )
                    if attempt == 0:
                        await asyncio.sleep(0.25)
        finally:
            state._embedding_active_count -= len(batch)
            for _ in batch:
                queue.task_done()
        if stopping:
            return
