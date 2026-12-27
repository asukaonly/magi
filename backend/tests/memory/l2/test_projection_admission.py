"""Verify capacity scheduling at the boundary between durable handoff and claim."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from magi.core.operation_barrier import AsyncOperationBarrier
from magi.memory.l2.pipeline import L2Pipeline
from magi.memory.l2.pipeline import queueing


@pytest.mark.asyncio
async def test_slow_handoffs_do_not_restart_the_preclaim_wait(monkeypatch):
    now = 0.0
    interval = queueing.DEFAULT_L2_FLUSH_POLL_INTERVAL_SECONDS
    monkeypatch.setattr(queueing, "time", SimpleNamespace(monotonic=lambda: now))

    async def drain():
        nonlocal now
        now += interval * 0.6
        pipeline.notify_projection_work()
        return 1

    pipeline = L2Pipeline(None, projection_handoff_callback=drain, projection_delay=lambda: 0.001)
    claim = AsyncMock(return_value=0)
    pipeline.state.projection_consumer.claim = claim
    await asyncio.wait_for(pipeline.queues._poll_projection_jobs(), timeout=1)
    claim.assert_awaited_once_with(limit=pipeline.state.extract_queue.maxsize, force=False)
    # The initial drain and two subsequent notifications span one poll interval.
    assert now == pytest.approx(interval * 1.8)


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


@pytest.mark.asyncio
async def test_stopping_flush_worker_cannot_reclaim_after_waiting_for_capacity():
    waiting = asyncio.Event()

    def delay():
        waiting.set()
        return 0.01

    pipeline = L2Pipeline(None, projection_delay=delay)
    claim = AsyncMock(return_value=0)
    state = pipeline.state
    state.projection_consumer.claim = claim
    state.stats.is_running = True
    worker = state.flush_worker = asyncio.create_task(pipeline.queues.run_flush_worker())
    try:
        await asyncio.wait_for(waiting.wait(), timeout=1)
        state.stats.is_running = False
        pipeline.notify_projection_work()
        await asyncio.wait_for(worker, timeout=1)
        claim.assert_not_called()
    finally:
        worker.cancel()
        await asyncio.gather(worker, return_exceptions=True)
