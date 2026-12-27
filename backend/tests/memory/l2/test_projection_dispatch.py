"""Exercise L2 after capacity admission with the real worker, SQLite and SDK transport."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace

import httpx
import pytest

from _shared.memory_model_transport import summary_transport
from magi.config.memory_models import PrivacyFilterSettings
from magi.core.operation_barrier import AsyncOperationBarrier
from magi.memory import model_egress
from magi.memory.l2.corrections.cache_signals import mark_subject_changed
from magi.memory.l2.llm_service import L2LLMService

from .test_llm_projection_retry import _claim_job, _make_retry_due, _row
from .test_pipeline import _build_pipeline, _make_memory_event

_BODY = '{"entities": [], "resolved_refs": [], "fact_claims": []}'
_EVIDENCE = "I like the lighthouse reading club."


class _Admission:
    """Pause a specific transport attempt after preparation but before dispatch."""

    def __init__(self, pause: str) -> None:
        self.pause = pause
        self.attempt = 2 if pause in {"json-repair", "rate-limit"} else 1
        self.waiting = asyncio.Event()
        self.resume = asyncio.Event()
        self.released = asyncio.Event()

    async def run_with_limit(self, _key, operation, **_options):
        self.attempt -= 1
        if self.attempt != 0:
            return await operation()
        response = await operation() if self.pause == "response" else None
        self.waiting.set()
        try:
            await self.resume.wait()
            return response if response is not None else await operation()
        finally:
            self.released.set()


async def _enqueue(pipeline):
    store = pipeline.state.cognition_store
    job = await _claim_job(store, pipeline)
    event = _make_memory_event(event_id=job.event_ids[0], content=_EVIDENCE)
    job.events = [event.to_dict()]
    await pipeline.queues.enqueue_extract_job(job)


@asynccontextmanager
async def _queued(tmp_path, monkeypatch, *, pause="initial"):
    pipeline = await _build_pipeline(temp_dir=str(tmp_path))
    barrier = AsyncOperationBarrier()
    pipeline.set_operation_guard_factory(barrier.operation)
    capacity = _Admission(pause)
    monkeypatch.setattr("magi.llm.provider_bridge.get_llm_concurrency_limiter", lambda: capacity)
    rules = PrivacyFilterSettings()
    monkeypatch.setattr(model_egress, "resolve_privacy_filter_settings", lambda: rules)
    replies = (["not JSON"] if pause == "json-repair" else []) + [_BODY]
    async with summary_transport(replies=replies) as (pool, bodies):
        if pause == "rate-limit":
            receive = httpx.MockTransport.handle_async_request

            async def throttled(transport, request):
                response = await receive(transport, request)
                if len(bodies) == 1:
                    # Return the 429 to L2 without an SDK-internal retry.
                    return httpx.Response(429, headers={"x-should-retry": "false"}, json={"error": "busy"})
                return response

            monkeypatch.setattr(httpx.MockTransport, "handle_async_request", throttled)
            monkeypatch.setattr("magi.memory.l2.llm_json_client._RATE_LIMIT_BACKOFF_SECONDS", (0,))
        pipeline.state.llm_service = L2LLMService(pool)
        store = pipeline.state.cognition_store
        try:
            await pipeline.start()
            assert await store.enqueue_projection_job(
                event_id="first", source="chat", event_type="UserMessage",
            )
            await _enqueue(pipeline)
            await asyncio.wait_for(capacity.waiting.wait(), timeout=3)
            assert (await _row(store))["status"] == "running"
            yield SimpleNamespace(
                pipeline=pipeline, store=store, pool=pool, bodies=bodies,
                capacity=capacity, barrier=barrier, rules=rules,
            )
        finally:
            capacity.resume.set()
            await asyncio.wait_for(pipeline.shutdown(), timeout=3)
            await pipeline.state.entity_catalog.close()


@pytest.mark.parametrize("change", ["privacy", "recipient", "correction", "regrant"])
async def test_queued_change_defers_without_sending_or_spending_an_attempt(tmp_path, monkeypatch, change):
    async with _queued(tmp_path, monkeypatch) as run:
        original = run.pool.get
        if change == "privacy":
            run.rules.blocked_path_patterns.append("*.new-private-rule")
        elif change == "regrant":
            renewed = SimpleNamespace(agent=object())
            monkeypatch.setattr("magi.memory.l2.model_egress.get_config", lambda: renewed)
        elif change == "recipient":
            run.pool.get = lambda _scenario: object()
        else:
            async with run.store.memory_correction_job_guard():
                mark_subject_changed(run.store.db_path, "user:u1")
        run.capacity.resume.set()
        await asyncio.wait_for(run.pipeline.state.extract_queue.join(), timeout=3)
        row = await _row(run.store)
        assert run.bodies == []
        assert (row["status"], row["attempt_count"], row["last_error"]) == (
            "pending", 0, "projection_inputs_changed",
        )
        assert run.pipeline.state.stats.extract_failed == 0
        run.pool.get = original
        await _make_retry_due(run.store)
        await _enqueue(run.pipeline)
        await asyncio.wait_for(run.pipeline.state.extract_queue.join(), timeout=3)
        assert len(run.bodies) == 1 and _EVIDENCE in run.bodies[0]
        assert (await _row(run.store))["status"] == "completed"


@pytest.mark.parametrize("pause", ["initial", "json-repair", "rate-limit", "response"])
async def test_withdrawal_fences_queued_dispatch_and_writeback(tmp_path, monkeypatch, pause):
    async with _queued(tmp_path, monkeypatch, pause=pause) as run:
        assert await asyncio.wait_for(
            run.store.tombstone_source_events(["first"], reason="user_request"), timeout=2,
        ) == 1
        run.capacity.resume.set()
        await asyncio.wait_for(run.pipeline.state.extract_queue.join(), timeout=3)
        assert len(run.bodies) == int(pause != "initial")
        row = await _row(run.store)
        assert row["last_error"] == "source_event_forgotten"
        assert await run.store.request_projection_replay("first") is False
        assert run.pipeline.state.stats.extract_completed == 0


async def test_a_new_owner_fences_dispatch_and_preserves_its_new_lease(tmp_path, monkeypatch):
    async with _queued(tmp_path, monkeypatch) as run:
        assert await run.store.recover_foreign_projection_jobs(consumer_name="replacement") == 1
        [replacement] = await run.store.claim_projection_jobs(consumer_name="replacement", limit=1)
        run.capacity.resume.set()
        await asyncio.wait_for(run.pipeline.state.extract_queue.join(), timeout=3)
        assert run.bodies == []
        row = await _row(run.store)
        assert row["status"] == "queued"
        assert row["lease_token"] == replacement["lease_token"]


@pytest.mark.parametrize("pause", ["initial", "json-repair"])
async def test_busy_guard_yields_capacity_without_repeating_paid_work(tmp_path, monkeypatch, pause):
    async with _queued(tmp_path, monkeypatch, pause=pause) as run:
        prior_calls = int(pause == "json-repair")
        async with run.store.memory_correction_job_guard():
            run.capacity.resume.set()
            await asyncio.wait_for(run.capacity.released.wait(), timeout=2)
            assert len(run.bodies) == prior_calls
            assert run.capacity.attempt == 0
        await asyncio.wait_for(run.pipeline.state.extract_queue.join(), timeout=3)
        assert len(run.bodies) == prior_calls + 1
        assert run.capacity.attempt == -1
        if prior_calls:
            assert "Output correction" in run.bodies[-1]
        row = await _row(run.store)
        assert (row["status"], row["attempt_count"]) == ("completed", 1)


async def test_pending_clear_does_not_invert_provider_and_operation_locks(tmp_path, monkeypatch):
    async with _queued(tmp_path, monkeypatch) as run:
        async def interrupt():
            async with run.barrier.exclusive():
                await run.pipeline.abort_for_clear()

        # This shared caller needs the only model slot before it can finish.
        async with run.barrier.operation():
            pending = asyncio.create_task(interrupt())
            await asyncio.sleep(0)
            run.capacity.resume.set()
            await asyncio.wait_for(run.capacity.released.wait(), timeout=2)
        await asyncio.wait_for(pending, timeout=2)
        assert run.bodies == []
        row = await _row(run.store)
        assert (row["status"], row["attempt_count"]) == ("pending", 0)


@pytest.mark.parametrize(("clear", "pause"), [(True, "initial"), (True, "response"), (False, "initial")])
async def test_exclusive_owner_aborts_projection_without_waiting(tmp_path, monkeypatch, clear, pause):
    async with _queued(tmp_path, monkeypatch, pause=pause) as run:
        async def interrupt():
            async with run.barrier.exclusive():
                await run.pipeline.abort_for_clear()
                if clear:
                    await run.store.clear()
                    await run.pipeline.reset_after_clear()

        await asyncio.wait_for(interrupt(), timeout=3)
        assert not run.capacity.resume.is_set()
        assert len(run.bodies) == int(pause == "response")
        assert not run.pipeline.workers.active_attempts
        await run.pipeline.start()
        if clear:
            assert await run.store.claim_projection_jobs(consumer_name="checker", limit=1) == []
        else:
            row = await _row(run.store)
            assert (row["status"], row["attempt_count"]) == ("pending", 0)
            run.capacity.resume.set()
            await _enqueue(run.pipeline)
            await asyncio.wait_for(run.pipeline.state.extract_queue.join(), timeout=3)
            assert len(run.bodies) == 1
            assert (await _row(run.store))["status"] == "completed"


async def test_cancellation_while_acquiring_dispatch_guard_is_not_a_timeout(tmp_path, monkeypatch):
    monkeypatch.setattr("magi.memory.l2.pipeline.model_window._DISPATCH_GUARD_WAIT_SECONDS", 60)
    async with _queued(tmp_path, monkeypatch) as run:
        waiting = asyncio.get_running_loop().create_future()

        @asynccontextmanager
        async def observed_guard():
            task = asyncio.current_task()
            if task in run.pipeline.state.extract_workers and not waiting.done():
                waiting.set_result(task)
            async with run.barrier.operation():
                yield

        run.pipeline.set_operation_guard_factory(observed_guard)
        async with run.barrier.exclusive():
            run.capacity.resume.set()
            owner = await asyncio.wait_for(waiting, timeout=2)
            await asyncio.wait_for(run.pipeline.abort_for_clear(), timeout=2)
        assert owner.cancelled()
        assert run.capacity.released.is_set()
        assert run.bodies == []
        assert run.pipeline.state.stats.extract_failed == 0
        assert run.pipeline.state.stats.extract_completed == 0
        row = await _row(run.store)
        assert (row["status"], row["attempt_count"]) == ("pending", 0)
