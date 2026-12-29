"""A parked question cannot occupy or duplicate background execution capacity."""

from __future__ import annotations

import asyncio

import pytest

from magi_plugin_sdk.run_trigger import RunTrigger
from magi.agent.background import BackgroundTaskManager, BackgroundTaskSpec, BackgroundTaskStatus, BackgroundTaskStore
from magi.agent.background.executor import BackgroundTaskRunResult
from magi.config.models import BackgroundTasksSettings


def _spec(key):
    return BackgroundTaskSpec(trigger=RunTrigger("agent_self", None, "owner", "background"), user_id="owner", session_id=key, origin_turn_id="", title=key, goal=key)


@pytest.mark.asyncio
@pytest.mark.parametrize("cancel", [False, True])
async def test_wait_yields_the_only_slot_then_requires_readmission_and_the_exact_question(
    runtime_paths_with_schema, cancel,
):
    store = BackgroundTaskStore(db_path=str(runtime_paths_with_schema.background_tasks_db_path))
    started = {key: asyncio.Event() for key in ("one", "two", "three")}
    finish = {key: asyncio.Event() for key in started}
    parked = asyncio.Event()
    answer = asyncio.Event()
    queued = asyncio.Event()
    resumed = asyncio.Event()

    async def run(task, token):
        key = task.spec.goal
        started[key].set()
        if key == "one":
            assert await manager.suspend_waiting_user(task.task_id, request_id="question-a")
            parked.set()
            await answer.wait()
            queued.set()
            if not await manager.resume_from_wait(task.task_id, request_id="question-a"):
                raise asyncio.CancelledError
            resumed.set()
        await finish[key].wait()
        return BackgroundTaskRunResult(summary=key)

    manager = BackgroundTaskManager(store=store, run_fn=run, settings=BackgroundTasksSettings(max_concurrent=1))
    await manager.start()
    try:
        first = await manager.enqueue(_spec("one"))
        await asyncio.wait_for(parked.wait(), 4)
        await manager.enqueue(_spec("two"))
        await asyncio.wait_for(started["two"].wait(), 4)
        assert not await manager.resume_from_wait(first.task_id, request_id="old-question")
        answer.set()
        await asyncio.wait_for(queued.wait(), 4)
        assert not await asyncio.wait_for(manager.resume_from_wait(first.task_id, request_id="question-a"), 2)
        assert not resumed.is_set()
        assert (await store.get_task(first.task_id)).status is BackgroundTaskStatus.SUSPENDED_WAITING_USER
        if cancel:
            assert await manager.cancel(first.task_id)
            for _ in range(300):
                if (await store.get_task(first.task_id)).status is BackgroundTaskStatus.CANCELLED:
                    break
                await asyncio.sleep(0.01)
            assert (await store.get_task(first.task_id)).status is BackgroundTaskStatus.CANCELLED
            assert not resumed.is_set()
        finish["two"].set()
        if not cancel:
            await asyncio.wait_for(resumed.wait(), 4)
            assert not await manager.resume_from_wait(first.task_id, request_id="question-a")
            assert (await store.get_task(first.task_id)).status is BackgroundTaskStatus.RUNNING
        await manager.enqueue(_spec("three"))
        if not cancel:
            assert not started["three"].is_set()
        finish["one"].set()
        await asyncio.wait_for(started["three"].wait(), 4)
        assert resumed.is_set() != cancel
    finally:
        answer.set()
        for event in finish.values():
            event.set()
        await manager.stop()

@pytest.mark.asyncio
@pytest.mark.parametrize("stop", ["expired", "revoked"])
async def test_queued_answer_cannot_outlive_attempt_or_revoked_grant(runtime_paths_with_schema, stop):
    store = BackgroundTaskStore(db_path=str(runtime_paths_with_schema.background_tasks_db_path))
    parked = asyncio.Event()
    occupied = asyncio.Event()
    release = asyncio.Event()
    proceeded = asyncio.Event()
    revoked = asyncio.Event()
    checked = asyncio.Event()

    async def verify():
        if revoked.is_set():
            checked.set()
            raise PermissionError("No longer authorized")

    async def run(task, token):
        if task.spec.goal == "one":
            assert await manager.suspend_waiting_user(task.task_id, request_id="exact")
            parked.set()
            await occupied.wait()
            if await manager.resume_from_wait(task.task_id, request_id="exact"):
                proceeded.set()
        else:
            occupied.set()
            await release.wait()
        return BackgroundTaskRunResult(summary=task.spec.goal)

    manager = BackgroundTaskManager(store=store, run_fn=run, settings=BackgroundTasksSettings(max_concurrent=1))
    await manager.start()
    try:
        task = await manager.enqueue(BackgroundTaskSpec(
            trigger=RunTrigger("agent_self", None, "owner", "background"),
            user_id="owner", session_id="one", origin_turn_id="", title="one", goal="one",
            timeout_seconds=2 if stop == "expired" else 20, before_dispatch=verify,
        ))
        await asyncio.wait_for(parked.wait(), timeout=5)
        await manager.enqueue(_spec("two"))
        await asyncio.wait_for(occupied.wait(), timeout=5)
        if stop == "revoked":
            revoked.set()
            release.set()
            await asyncio.wait_for(checked.wait(), timeout=5)
        for _ in range(300):
            latest = await store.get_task(task.task_id)
            if latest.status in BackgroundTaskStatus.terminal():
                break
            await asyncio.sleep(0.02)
        assert latest.status is BackgroundTaskStatus.FAILED
        if stop == "expired":
            assert latest.error == "timeout"
        assert not proceeded.is_set()
        assert not await manager.resume_from_wait(task.task_id, request_id="exact")
    finally:
        release.set()
        await manager.stop()
