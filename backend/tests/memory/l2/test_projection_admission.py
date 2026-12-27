"""Verify capacity scheduling at the boundary between durable handoff and claim."""

import asyncio
from unittest.mock import AsyncMock

import pytest

from magi.core.operation_barrier import AsyncOperationBarrier
from magi.memory.l2.pipeline import L2Pipeline


@pytest.mark.asyncio
async def test_foreground_wait_keeps_handoffs_live_without_leases_or_clear_locks():
    barrier = AsyncOperationBarrier()
    waiting, drained = asyncio.Event(), asyncio.Event()
    allowed = False

    def delay():
        waiting.set()
        return 0.0 if allowed else 0.02

    async def drain():
        drained.set()
        return 0

    pipeline = L2Pipeline(None, projection_handoff_callback=drain, projection_delay=delay)
    pipeline.set_operation_guard_factory(barrier.operation)
    claim = AsyncMock(return_value=0)
    pipeline.state.projection_consumer.claim = claim
    poll = asyncio.create_task(pipeline.queues._poll_projection_jobs())
    try:
        await asyncio.wait_for(waiting.wait(), timeout=1)
        assert drained.is_set()
        assert not pipeline.state.claim_lock.locked()
        drained.clear()
        pipeline.notify_projection_work()
        await asyncio.wait_for(drained.wait(), timeout=1)
        async with barrier.exclusive():
            assert not poll.done()
            claim.assert_not_called()
            allowed = True
        await asyncio.wait_for(poll, timeout=1)
        claim.assert_awaited_once_with(limit=pipeline.state.extract_queue.maxsize, force=False)
    finally:
        poll.cancel()
        await asyncio.gather(poll, return_exceptions=True)


@pytest.mark.asyncio
async def test_cancelling_a_waiting_poll_leaves_no_claim_and_manual_flush_still_works():
    waiting = asyncio.Event()

    def delay():
        waiting.set()
        return 1.0

    pipeline = L2Pipeline(None, projection_delay=delay)
    claim = AsyncMock(return_value=1)
    pipeline.state.projection_consumer.claim = claim
    poll = asyncio.create_task(pipeline.queues._poll_projection_jobs())
    await asyncio.wait_for(waiting.wait(), timeout=1)
    poll.cancel()
    with pytest.raises(asyncio.CancelledError):
        await poll
    claim.assert_not_called()
    pipeline.state.cognition_store = object()
    assert await pipeline.flush_pending_projection_jobs() == 1
    claim.assert_awaited_once_with(limit=pipeline.state.extract_queue.maxsize, force=True)
