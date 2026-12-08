import asyncio

import pytest

from magi.core.queue_wakeup import QueueWakeup


@pytest.mark.asyncio
async def test_commit_during_claim_or_cross_thread_wait_is_not_missed():
    wakeup = QueueWakeup()
    generation = wakeup.snapshot()
    wakeup.notify()
    await asyncio.wait_for(wakeup.wait(generation, 60), 1)

    consumers = [asyncio.create_task(wakeup.wait(wakeup.snapshot(), 60)) for _ in range(4)]
    await asyncio.sleep(0)
    await asyncio.to_thread(wakeup.notify)
    await asyncio.wait_for(asyncio.gather(*consumers), 1)
