from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest

from _shared.entity_mentions import cited_entities

from magi.memory.l2.batch_models import L2BatchJob
from magi.memory.l2.pipeline import L2Pipeline
from magi.memory.operation_barrier import AsyncOperationBarrier


class _CognitionStore:
    @property
    def projection_jobs(self) -> _CognitionStore:
        return self

    @asynccontextmanager
    async def memory_correction_job_guard(self):
        yield

    async def recover_foreign_projection_jobs(self, *, consumer_name: str) -> int:
        _ = consumer_name
        return 0

    async def reconcile_entity(self, **_kwargs):
        return [SimpleNamespace(changed=True)]


@pytest.mark.asyncio
async def test_reconcile_callback_can_reenter_guard_while_clear_waits(monkeypatch) -> None:
    barrier = AsyncOperationBarrier()
    callback_entered = asyncio.Event()
    release_callback = asyncio.Event()
    clear_entered = asyncio.Event()
    writes: list[str] = []
    order = []
    clear_waiting = asyncio.Event()
    original_wait = barrier._condition.wait_for

    async def observe_wait(predicate):
        if barrier._exclusive_waiters and barrier._active_operations:
            clear_waiting.set()
        return await original_wait(predicate)

    monkeypatch.setattr(barrier._condition, "wait_for", observe_wait)

    async def state_change_callback(_entity_id, _entity_type, _outcomes) -> None:
        callback_entered.set()
        await release_callback.wait()
        async with barrier.operation():
            writes.append("insight")
            order.append("callback")

    pipeline = L2Pipeline(
        _CognitionStore(),  # type: ignore[arg-type]
        entity_catalog=object(),  # type: ignore[arg-type]
        llm_service=object(),  # type: ignore[arg-type]
        state_change_callback=state_change_callback,
    )
    pipeline.set_operation_guard_factory(barrier.operation)

    async def evidence_timestamps(_entity_id: str) -> dict[str, float]:
        return {}

    pipeline.workers._load_evidence_timestamps = evidence_timestamps  # type: ignore[method-assign]
    worker = asyncio.create_task(pipeline.workers.run_reconcile_worker())
    await pipeline.state.reconcile_queue.put(["user:test"])
    await pipeline.state.reconcile_queue.put(None)
    await asyncio.wait_for(callback_entered.wait(), timeout=1)

    async def clear() -> None:
        async with barrier.exclusive():
            order.append("clear")
            clear_entered.set()
            writes.clear()

    clear_task = asyncio.create_task(clear())
    try:
        await asyncio.wait_for(clear_waiting.wait(), timeout=2)
        assert not clear_entered.is_set()
    finally:
        release_callback.set()
        await asyncio.wait_for(asyncio.gather(clear_task, worker), timeout=2)

    assert order == ["callback", "clear"]
    assert writes == []


@pytest.mark.asyncio
async def test_pipeline_abort_drops_job_waiting_behind_clear() -> None:
    barrier = AsyncOperationBarrier()
    pipeline = L2Pipeline(
        _CognitionStore(),  # type: ignore[arg-type]
        entity_catalog=object(),  # type: ignore[arg-type]
        llm_service=object(),  # type: ignore[arg-type]
        batch_flush_interval_seconds=0,
    )
    pipeline.set_operation_guard_factory(barrier.operation)
    processed = asyncio.Event()

    async def process(_job) -> None:
        processed.set()

    pipeline.workers._process_extract_job_locked = process  # type: ignore[method-assign]
    await pipeline.start()
    job = L2BatchJob(
        job_id="old-job",
        bucket_key="old-bucket",
        events=[
            {
                "event_id": "event-old",
                "event_type": "USER_MESSAGE",
                "timestamp": 1.0,
            }
        ],
        flush_reason="test",
        estimated_tokens=0,
    )

    async with barrier.exclusive():
        await pipeline.state.extract_queue.put(job)
        await asyncio.sleep(0)
        await asyncio.wait_for(pipeline.abort_for_clear(), timeout=1)

    assert not processed.is_set()
    await pipeline.reset_after_clear()
    assert pipeline.state.extract_queue.empty()


@pytest.mark.asyncio
async def test_pipeline_reset_discards_resolution_cache_and_session_state(tmp_path) -> None:
    from magi.memory.l2.entities.catalog import L2EntityCatalog
    from magi.memory.l2.models import L2BatchEvent, L2Phase1Entity, L2Phase1Result

    catalog = L2EntityCatalog(db_path=str(tmp_path / "memory.db"), vector_enabled=False)
    pipeline = L2Pipeline(None, entity_catalog=catalog)
    event = L2BatchEvent("event-new", "Private")
    key = ("event-new:0:private", "person")
    pipeline.state.remember_resolution(key, "person:old", 0.99)
    assert pipeline.state.cached_resolution(key) == ("person:old", 0.99)
    await pipeline.state.session_entities.add("session-old", ["person:old"])
    pipeline.state.stats.extract_completed = 3
    await pipeline.state.extract_queue.put(
        L2BatchJob(
            job_id="old-job",
            bucket_key="old-bucket",
            events=[
                {
                    "event_id": "event-old",
                    "event_type": "USER_MESSAGE",
                    "timestamp": 1.0,
                }
            ],
            flush_reason="test",
            estimated_tokens=0,
        )
    )

    await pipeline.reset_after_clear()
    assert pipeline.state.cached_resolution(key) is None
    mentions = await pipeline.entities.resolve_phase1_entities(
        *cited_entities([event], L2Phase1Result(entities=[L2Phase1Entity(surface="Private", entity_type="person", confidence=0.95)]), "E1.S1"),
    )
    assert len(mentions) == 1
    fresh_id = mentions[0].resolved_entity_id
    assert fresh_id and fresh_id != "person:old"
    assert pipeline.state.cached_resolution(key) == (fresh_id, 0.95)
    assert [row["entity_id"] for row in await catalog.list_entities()] == [fresh_id]
    assert await pipeline.state.session_entities.take("session-old") == []
    assert pipeline.state.stats.extract_completed == 0
    assert pipeline.state.extract_queue.empty()


@pytest.mark.asyncio
async def test_full_clear_discards_spilled_session_membership() -> None:
    from magi.memory.l2.pipeline.buffers import SessionEntityBuffer

    pipeline = L2Pipeline(None)
    buffer = SessionEntityBuffer(limit=1)
    pipeline.state.session_entities = buffer
    try:
        await buffer.add("one", ["a", "b"])
        await buffer.add("two", ["c", "c"])
        assert await buffer.take("one") == ["a", "b"]
        await pipeline.reset_after_clear()
        assert await buffer.take("two") == []
    finally:
        await buffer.clear()


@pytest.mark.asyncio
async def test_pending_review_ids_coalesce_and_inflight_updates_are_kept() -> None:
    pipeline = L2Pipeline(None)
    pipeline.state.cognition_store = object()
    for queue, enqueue in (
        (pipeline.state.reconcile_queue, pipeline.queues.enqueue_entities),
        (pipeline.state.snapshot_queue, pipeline.queues.enqueue_snapshot_refresh),
    ):
        assert await enqueue(["user:one", "user:two"])
        assert await enqueue(["user:two"])
        assert queue.qsize() == 1
        assert await queue.get() == ["user:one", "user:two"]
        assert await enqueue(["user:one"])
        queue.task_done()
        assert await queue.get() == ["user:one"]
        queue.task_done()
        assert queue.empty()


@pytest.mark.asyncio
async def test_entity_locks_release_on_cancellation_and_disappear_after_use() -> None:
    pipeline = L2Pipeline(None)
    state = pipeline.state
    holder = await state.acquire_entity_locks(["b", "b"])
    waiter = asyncio.create_task(state.acquire_entity_locks(["a", "b"]))
    await asyncio.sleep(0)
    assert state.entity_locks["a"].locked()
    waiter.cancel()
    with pytest.raises(asyncio.CancelledError):
        await waiter
    holder.pop().release()
    for entity_id in ("a", "b"):
        locks = await asyncio.wait_for(state.acquire_entity_locks([entity_id]), 1)
        locks.pop().release()
    del waiter
    await asyncio.sleep(0)
    import gc
    gc.collect()
    assert not state.entity_locks
