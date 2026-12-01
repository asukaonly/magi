"""Count embedding work from dequeue until the batch has finished."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from typing import Protocol, TypeVar

_Item = TypeVar("_Item")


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
            await process(batch)
        finally:
            state._embedding_active_count -= len(batch)
            for _ in batch:
                queue.task_done()
        if stopping:
            return
