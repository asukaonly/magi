"""Behavior tests for the task-agent fact queue boundary."""

from __future__ import annotations

import asyncio

import pytest

from magi.agent.runtime.contracts import FactRecord
from magi.agent.runtime.task_agent import FactQueue


def _fact(name: str) -> FactRecord:
    return FactRecord(
        agent_id="chat:test",
        agent_type="chat",
        agent_instance_id="test",
        event_type=name,
        payload={"name": name},
    )


def test_fact_queue_exposes_ordered_peek_snapshot_and_filtering() -> None:
    queue = FactQueue(maxsize=3)
    first = _fact("first")
    second = _fact("second")
    third = _fact("third")

    queue.put_nowait(first)
    queue.put_nowait(second)
    queue.put_nowait(third)

    assert queue.full() is True
    assert queue.peek_nowait() is first
    assert queue.snapshot() == (first, second, third)
    assert queue.remove_if(lambda fact: fact is second) == (second,)
    assert queue.snapshot() == (first, third)
    assert queue.get_nowait() is first
    assert queue.get_nowait() is third
    assert queue.empty() is True

    with pytest.raises(asyncio.QueueEmpty):
        queue.peek_nowait()


def _factories():
    from magi.agent.task_agents.factory import create_default_agent_factory
    from magi.chat.task_agent.factory import create_chat_agent_factory
    from magi.control.session_store import ControlSessionStore
    from magi.config.models import AppConfig

    config = AppConfig.model_validate({"agent": {"runtime": {
        "task_agent_queue_maxsize": 1, "task_agent_enqueue_timeout_ms": 20,
    }}})
    chat = create_chat_agent_factory(
        llm_adapter=None, llm_pool=None, memory=None, unified_memory=None, post_turn_understanding_service=None,
        hybrid_retrieval_service=None, skill_runner=None, runtime_trace_store=None,
        chat_store=None, chat_read_service_factory=lambda: None, config=config, run_plan_store=ControlSessionStore(), child_runs=None,
    )
    other = create_default_agent_factory(
        config=config, unified_memory=None, plugin_manager=None, source_registry=None,
        source_ingestion_gateway=None, build_timeline_handler=lambda *args, **kw: None,
    )
    config.agent.runtime.task_agent_queue_maxsize = 20
    return chat, other


@pytest.mark.asyncio
async def test_agent_factories_apply_queue_settings_at_runtime_start():
    from unittest.mock import AsyncMock
    from magi.agent.runtime import TaskAgentManager, TaskAgentType

    chat, other = _factories()
    manager = TaskAgentManager(create_chat_agent=chat, create_default_agent=other)
    await manager.start_all(event_emitter=None)
    try:
        for kind, name in (
            (TaskAgentType.CHAT, "default"), (TaskAgentType.CHAT, "dynamic"),
            (TaskAgentType.TIMELINE, "timeline"), ("custom", "other"),
        ):
            agent = await manager.ensure_agent(kind, name)
            assert agent.get_stats()["queue_maxsize"] == 1
            assert agent.get_stats()["enqueue_timeout_ms"] == 20
        agent = manager.get_agent("custom", "other")
        started, release, finished = asyncio.Event(), asyncio.Event(), asyncio.Event()
        received = []

        async def handle(context, request):
            received.append(context.latest_fact.event_type)
            if len(received) == 1:
                started.set()
                await release.wait()
            else:
                finished.set()
            return request

        agent.execute_request = handle
        assert await manager.add_fact_to_agent("custom", "other", _fact("one"))
        await asyncio.wait_for(started.wait(), 2)
        assert await manager.add_fact_to_agent("custom", "other", _fact("two"))
        admit = AsyncMock(return_value=True)
        result = await asyncio.wait_for(agent.add_fact_with_admission(_fact("three"), admit=admit), 1)
        assert not result.queued and not result.superseded
        assert agent.get_stats()["enqueue_rejected"] == 1
        admit.assert_not_called()
        release.set()
        await asyncio.wait_for(finished.wait(), 2)
        assert received == ["one", "two"]
    finally:
        await manager.stop_all()


@pytest.mark.asyncio
async def test_capacity_wait_expires_behind_an_inflight_admission_without_losing_the_commit():
    from unittest.mock import AsyncMock

    _, factory = _factories()
    agent = factory("custom", "test")
    committing, release = asyncio.Event(), asyncio.Event()

    async def commit():
        committing.set()
        await release.wait()
        return True

    first = asyncio.create_task(agent.add_fact_with_admission(_fact("first"), admit=commit))
    await asyncio.wait_for(committing.wait(), timeout=2)
    first.cancel()
    blocked = AsyncMock(return_value=True)
    try:
        result = await asyncio.wait_for(agent.add_fact_with_admission(_fact("late"), admit=blocked), 1)
        assert not result.queued and not result.superseded
        blocked.assert_not_called()
    finally:
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await first
    assert [fact.event_type for fact in await agent._take_next_batch()] == ["first"]
    assert (await agent.add_fact_with_admission(_fact("retry"), admit=blocked)).queued
    blocked.assert_awaited_once()


@pytest.mark.asyncio
async def test_admission_error_is_not_misclassified_as_queue_pressure():
    from unittest.mock import AsyncMock

    _, factory = _factories()
    agent = factory("custom", "test")
    with pytest.raises(asyncio.TimeoutError, match="durable store"):
        await agent.add_fact_with_admission(
            _fact("one"), admit=AsyncMock(side_effect=asyncio.TimeoutError("durable store")),
        )
    assert agent.get_stats()["enqueue_rejected"] == 0
    assert await agent.add_fact(_fact("two"))
    waiter = asyncio.create_task(agent.add_fact(_fact("three")))
    await asyncio.sleep(0)
    assert not waiter.done()
    assert [fact.event_type for fact in await agent._take_next_batch()] == ["two"]
    assert await waiter
    assert [fact.event_type for fact in await agent._take_next_batch()] == ["three"]
