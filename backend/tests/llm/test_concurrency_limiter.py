"""Tests for shared LLM concurrency limiting."""

from __future__ import annotations

import asyncio

import pytest

from magi.core.model_priority import LLMRequestPriority
from magi.llm.concurrency_limiter import LLMConcurrencyLimiter


def test_build_limit_key_normalizes_base_url_host_and_request_family() -> None:
    limiter = LLMConcurrencyLimiter()

    first = limiter.build_key(
        provider_name="OpenAI",
        model_name="gpt-5.2",
        request_family="chat",
        base_url="https://api.openai.com/v1",
    )
    second = limiter.build_key(
        provider_name="openai",
        model_name="gpt-5.2",
        request_family="chat",
        base_url="https://api.openai.com/v1beta",
    )

    assert first == second
    assert first == "openai::openai::api::api.openai.com::gpt-5.2::chat"


@pytest.mark.parametrize(
    "change",
    [
        {"provider_instance_id": "dashscope-personal"},
        {"provider_plan": None},
        {"request_family": "embedding"},
    ],
)
def test_concurrency_bucket_isolates_accounts_plans_and_request_families(change):
    limiter = LLMConcurrencyLimiter()
    base = dict(
        provider_name="dashscope",
        provider_instance_id="dashscope-work",
        provider_plan="codeplan",
        model_name="qwen3.7-plus",
        request_family="chat",
        base_url="https://coding.dashscope.aliyuncs.com/v1",
    )
    assert limiter.build_key(**base) != limiter.build_key(**{**base, **change})


@pytest.mark.asyncio
async def test_run_with_limit_serializes_same_key_requests() -> None:
    limiter = LLMConcurrencyLimiter(default_limit=1)
    key = limiter.build_key(
        provider_name="openai",
        model_name="gpt-5.2",
        request_family="chat",
        base_url="https://api.openai.com/v1",
    )

    entered: list[str] = []
    release_first = asyncio.Event()
    first_has_entered = asyncio.Event()

    async def first_operation() -> str:
        entered.append("first")
        first_has_entered.set()
        await release_first.wait()
        return "first"

    async def second_operation() -> str:
        entered.append("second")
        return "second"

    first_task = asyncio.create_task(
        limiter.run_with_limit(key, first_operation, limit=1)
    )
    await first_has_entered.wait()

    second_task = asyncio.create_task(
        limiter.run_with_limit(key, second_operation, limit=1)
    )
    await asyncio.sleep(0)

    assert entered == ["first"]
    assert limiter.get_stats(key).active == 1
    assert limiter.get_stats(key).waiting == 1

    release_first.set()

    assert await first_task == "first"
    assert await second_task == "second"
    assert entered == ["first", "second"]
    assert limiter.get_stats(key).active == 0
    assert limiter.get_stats(key).waiting == 0


@pytest.mark.asyncio
async def test_run_with_limit_releases_waiter_on_cancellation() -> None:
    limiter = LLMConcurrencyLimiter(default_limit=1)
    key = limiter.build_key(
        provider_name="openai",
        model_name="gpt-5.2",
        request_family="chat",
    )

    release_first = asyncio.Event()
    first_has_entered = asyncio.Event()

    async def first_operation() -> str:
        first_has_entered.set()
        await release_first.wait()
        return "first"

    async def second_operation() -> str:
        return "second"

    first_task = asyncio.create_task(limiter.run_with_limit(key, first_operation, limit=1))
    await first_has_entered.wait()

    second_task = asyncio.create_task(limiter.run_with_limit(key, second_operation, limit=1))
    await asyncio.sleep(0)
    assert limiter.get_stats(key).waiting == 1

    second_task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await second_task

    release_first.set()
    assert await first_task == "first"
    assert limiter.get_stats(key).active == 0
    assert limiter.get_stats(key).waiting == 0


@pytest.mark.asyncio
async def test_run_with_limit_updates_existing_key_limit_for_later_refresh() -> None:
    limiter = LLMConcurrencyLimiter(default_limit=1)
    key = limiter.build_key(
        provider_name="openai",
        model_name="gpt-5.2",
        request_family="chat",
        base_url="https://api.openai.com/v1",
    )

    release_first = asyncio.Event()
    first_has_entered = asyncio.Event()
    second_has_entered = asyncio.Event()
    release_second = asyncio.Event()

    async def first_operation() -> str:
        first_has_entered.set()
        await release_first.wait()
        return "first"

    async def second_operation() -> str:
        second_has_entered.set()
        await release_second.wait()
        return "second"

    first_task = asyncio.create_task(limiter.run_with_limit(key, first_operation, limit=1))
    await first_has_entered.wait()

    second_task = asyncio.create_task(limiter.run_with_limit(key, second_operation, limit=2))
    await asyncio.wait_for(second_has_entered.wait(), timeout=1.0)

    stats = limiter.get_stats(key)
    assert stats.limit == 2
    assert stats.active == 2

    release_second.set()

    release_first.set()

    assert await first_task == "first"
    assert await second_task == "second"
    assert limiter.get_stats(key).active == 0
    assert limiter.get_stats(key).waiting == 0


@pytest.mark.asyncio
async def test_low_priority_requests_leave_capacity_for_high_priority_work() -> None:
    limiter = LLMConcurrencyLimiter(default_limit=3)
    key = limiter.build_key(
        provider_name="openai",
        model_name="gpt-5.2",
        request_family="chat",
    )

    entered: list[str] = []
    release_low = asyncio.Event()
    low_started = [asyncio.Event(), asyncio.Event()]

    async def low_operation(index: int) -> str:
        entered.append(f"low-{index}")
        low_started[index].set()
        await release_low.wait()
        return f"low-{index}"

    first_low = asyncio.create_task(
        limiter.run_with_limit(
            key,
            lambda: low_operation(0),
            limit=3,
            priority=LLMRequestPriority.LOW,
        )
    )
    second_low = asyncio.create_task(
        limiter.run_with_limit(
            key,
            lambda: low_operation(1),
            limit=3,
            priority=LLMRequestPriority.LOW,
        )
    )

    await asyncio.wait_for(low_started[0].wait(), timeout=1.0)
    await asyncio.wait_for(low_started[1].wait(), timeout=1.0)

    third_low_started = asyncio.Event()

    async def third_low_operation() -> str:
        entered.append("low-2")
        third_low_started.set()
        return "low-2"

    third_low = asyncio.create_task(
        limiter.run_with_limit(
            key,
            third_low_operation,
            limit=3,
            priority=LLMRequestPriority.LOW,
        )
    )
    await asyncio.sleep(0)

    assert not third_low_started.is_set()
    assert limiter.get_stats(key).active == 2
    assert limiter.get_stats(key).waiting == 1

    high_started = asyncio.Event()

    async def high_operation() -> str:
        entered.append("high")
        high_started.set()
        return "high"

    high_task = asyncio.create_task(
        limiter.run_with_limit(
            key,
            high_operation,
            limit=3,
            priority=LLMRequestPriority.HIGH,
        )
    )

    assert await high_task == "high"
    assert high_started.is_set()
    assert not third_low_started.is_set()
    assert entered == ["low-0", "low-1", "high"]

    release_low.set()

    assert await first_low == "low-0"
    assert await second_low == "low-1"
    assert await third_low == "low-2"


@pytest.mark.asyncio
async def test_high_priority_waiter_runs_before_queued_low_priority_work() -> None:
    limiter = LLMConcurrencyLimiter(default_limit=1)
    key = limiter.build_key(
        provider_name="openai",
        model_name="gpt-5.2",
        request_family="chat",
    )

    entered: list[str] = []
    release_running = asyncio.Event()
    running_started = asyncio.Event()

    async def running_operation() -> str:
        entered.append("running")
        running_started.set()
        await release_running.wait()
        return "running"

    running_task = asyncio.create_task(
        limiter.run_with_limit(
            key,
            running_operation,
            limit=1,
            priority=LLMRequestPriority.LOW,
        )
    )
    await running_started.wait()

    async def low_operation() -> str:
        entered.append("low")
        return "low"

    async def high_operation() -> str:
        entered.append("high")
        return "high"

    low_task = asyncio.create_task(
        limiter.run_with_limit(
            key,
            low_operation,
            limit=1,
            priority=LLMRequestPriority.LOW,
        )
    )
    await asyncio.sleep(0)

    high_task = asyncio.create_task(
        limiter.run_with_limit(
            key,
            high_operation,
            limit=1,
            priority=LLMRequestPriority.HIGH,
        )
    )
    await asyncio.sleep(0)
    release_running.set()

    assert await running_task == "running"
    assert await high_task == "high"
    assert await low_task == "low"
    assert entered == ["running", "high", "low"]


async def test_local_queue_preserves_capacity_for_successive_interactive_calls() -> None:
    limiter = LLMConcurrencyLimiter(default_limit=4)
    entered: list[str] = []

    async def record(name: str) -> None:
        entered.append(name)

    def submit(name: str, priority: str) -> asyncio.Task[None]:
        return asyncio.create_task(
            limiter.run_with_limit(
                "local", lambda: record(name), priority=priority, defer_background=True
            )
        )

    async with limiter.limit("local", priority="low", defer_background=True):
        history = submit("history", "low")
        opening = submit("opening", "medium")
        intent = submit("intent", "high")
        await asyncio.sleep(0)
        assert limiter.get_stats("local").waiting == 3
        assert not entered

    await asyncio.wait_for(intent, 1)
    await asyncio.sleep(0)
    assert entered == ["intent"]
    await submit("expansion", "high")
    await asyncio.wait_for(asyncio.gather(history, opening), 1)
    assert entered == ["intent", "expansion", "opening", "history"]


@pytest.mark.parametrize("priority", ["high", "medium"])
async def test_oldest_background_job_gets_a_turn_without_draining_the_backlog(priority: str) -> None:
    limiter = LLMConcurrencyLimiter(default_limit=4)
    entered: list[str] = []

    async def record(name: str) -> None:
        entered.append(name)

    def submit(name: str, level: str) -> asyncio.Task[None]:
        return asyncio.create_task(
            limiter.run_with_limit(
                "local", lambda: record(name), priority=level, defer_background=True
            )
        )

    async with limiter.limit("local", priority="low", defer_background=True):
        tasks = [submit("oldest", "low"), submit("second", "low")]
        tasks += [submit(f"next-{index}", priority) for index in range(10)]
        await asyncio.sleep(0)
    await asyncio.wait_for(asyncio.gather(*tasks), 2)
    assert entered == [
        *(f"next-{index}" for index in range(8)),
        "oldest", "next-8", "next-9", "second",
    ]


async def test_cancelling_one_waiter_keeps_other_jobs_of_same_priority() -> None:
    limiter = LLMConcurrencyLimiter(default_limit=4)
    entered: list[int] = []

    async def record(index: int) -> None:
        entered.append(index)

    async with limiter.limit("local", priority="low", defer_background=True):
        tasks = [
            asyncio.create_task(limiter.run_with_limit(
                "local", lambda i=index: record(i), priority="medium", defer_background=True
            ))
            for index in range(3)
        ]
        await asyncio.sleep(0)
        tasks[1].cancel()
        with pytest.raises(asyncio.CancelledError):
            await tasks[1]
    await asyncio.wait_for(asyncio.gather(tasks[0], tasks[2]), 1)
    assert entered == [0, 2]
    assert limiter.get_stats("local").waiting == 0
