"""Exercise child admission through the public agent tool and the real SQLite queue."""

from __future__ import annotations

from magi_plugin_sdk.run_trigger import RunTrigger
from magi.agent.child_owner import ChildOwner
from magi.agent.run_triggers import build_user_message_trigger
from magi.agent.task_agents.handlers.run_contracts import AgentRun
from magi.chat.task_agent.run_cleanup import SessionRunCleanup
from magi.control.session_store import ControlSessionStore
from magi.config.models import BackgroundTasksSettings
import asyncio

import pytest

from magi.agent.background import (
    BackgroundTaskManager, BackgroundTaskSpec, BackgroundTaskStatus, BackgroundTaskStore,
)
from magi.agent.background.executor import BackgroundTaskRunResult
from magi.agent.execution.task_budget import task_execution_budget_scope
from magi.agent.runtime_tools.agent_tool import AgentTool
from magi.agent.execution.child_context import ChildLaunchContext


def _pair(manager, *, parallel=False, tool=None):
    tool = tool or AgentTool()
    tool.coordinator._background_task_manager = manager
    return tool.execute(
        {
            "action": "launch", "run_in_background": True, "parallel": parallel,
            "workers": [{"description": f"check {key}", "prompt": key, "preset": "review"} for key in ("A", "B")],
        },
        ChildLaunchContext(
            agent_id="chat:test", workspace=".",
            env_vars={"user_id": "test", "session_id": "demo", "run_id": "parent", "run_revision": "1"},
        ),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("fail", ["budget", "storage"])
async def test_rejected_group_never_dispatches_or_spends_a_slot(runtime_paths_with_schema, monkeypatch, fail):
    store = BackgroundTaskStore(db_path=str(runtime_paths_with_schema.background_tasks_db_path))
    starts = []

    async def run(task, token):
        starts.append(task.task_id)
        return BackgroundTaskRunResult()

    manager = BackgroundTaskManager(store=store, run_fn=run, settings=BackgroundTasksSettings(max_concurrent=2))
    await manager.start()
    original = store._insert_event_row
    inserted = []

    async def fail_second(db, event):
        inserted.append(event.task_id)
        if len(inserted) == 2:
            raise RuntimeError("Second insert rejected")
        await original(db, event)

    if fail == "storage":
        monkeypatch.setattr(store, "_insert_event_row", fail_second)
    try:
        async with task_execution_budget_scope(max_worker_launches=8) as budget:
            used = 7 if fail == "budget" else 6
            await budget.reserve_worker_launches(used)
            if fail == "budget":
                result = await _pair(manager)
                assert not result.success
                assert result.error_code == "POLICY_BLOCKED" and result.data["requested"] == 2
            else:
                with pytest.raises(RuntimeError, match="Second insert rejected"):
                    await _pair(manager)
                assert len(inserted) == 2
                assert not await store.list_events(inserted[0])
            assert budget.worker_launches == used
        assert await store.count_tasks() == 0
        assert starts == []
    finally:
        await manager.stop()


@pytest.mark.asyncio
@pytest.mark.parametrize("parallel", [False, True])
async def test_launch_group_is_manageable_before_first_execution(runtime_paths_with_schema, parallel):
    store = BackgroundTaskStore(db_path=str(runtime_paths_with_schema.background_tasks_db_path))
    starts, visible = [], []
    gates = {name: asyncio.Event() for name in ("A", "B")}
    release = asyncio.Event()

    async def run(task, token):
        visible.append(await store.count_tasks())
        starts.append(task.spec.goal)
        gates[task.spec.goal].set()
        await release.wait()
        return BackgroundTaskRunResult()

    manager = BackgroundTaskManager(store=store, run_fn=run, settings=BackgroundTasksSettings(max_concurrent=2))
    await manager.start()
    try:
        async with task_execution_budget_scope() as budget:
            result = await _pair(manager, parallel=parallel)
            assert budget.worker_launches == 2
        assert result.success and result.data["parallel"] is parallel
        first, second = result.data["worker_ids"]
        assert (await manager.get_task(first)).task_id == first
        assert (await manager.get_task(second)).task_id == second
        await asyncio.wait_for(gates["A"].wait(), 3)
        if parallel:
            await asyncio.wait_for(gates["B"].wait(), 3)
        else:
            assert (await manager.get_task(second)).status is BackgroundTaskStatus.PENDING
            assert starts == ["A"]
        release.set()
        await asyncio.wait_for(gates["B"].wait(), 3)
        assert visible == [2, 2]
        assert (await manager.await_terminal(second, timeout_seconds=3)).status is BackgroundTaskStatus.SUCCEEDED
    finally:
        release.set()
        await manager.stop()


@pytest.mark.asyncio
async def test_serial_order_survives_restart_and_cancelling_a_middle_member(runtime_paths_with_schema):
    store = BackgroundTaskStore(db_path=str(runtime_paths_with_schema.background_tasks_db_path))
    started, release = asyncio.Event(), asyncio.Event()
    order = []

    async def run(task, token):
        order.append(task.spec.goal)
        started.set()
        await release.wait()
        return BackgroundTaskRunResult()

    def spec(goal):
        return BackgroundTaskSpec(trigger=RunTrigger("agent_self", None, "u", "background"), user_id="u", session_id="s", origin_turn_id="t", title=goal, goal=goal)

    manager = BackgroundTaskManager(store=store, run_fn=run, settings=BackgroundTasksSettings(max_concurrent=1))
    await manager.start()
    try:
        await manager.enqueue(spec("blocker"))
        await asyncio.wait_for(started.wait(), 3)
        first, middle, last = await manager.enqueue_group(
            [spec("one"), spec("two"), spec("three")], parallel=False, cancel_token=None,
        )
        assert await manager.cancel(middle.task_id)
    finally:
        await manager.stop()
    started.clear()
    manager = BackgroundTaskManager(store=store, run_fn=run, settings=BackgroundTasksSettings(max_concurrent=3))
    await manager.start()
    try:
        await asyncio.wait_for(started.wait(), 3)
        assert order == ["blocker", "one"]
        assert (await manager.get_task(first.task_id)).status is BackgroundTaskStatus.RUNNING
        assert (await manager.get_task(last.task_id)).status is BackgroundTaskStatus.PENDING
        release.set()
        assert (await manager.await_terminal(last.task_id, timeout_seconds=3)).status is BackgroundTaskStatus.SUCCEEDED
        assert order == ["blocker", "one", "three"]
    finally:
        release.set()
        await manager.stop()


@pytest.mark.asyncio
async def test_stop_during_group_inserts_rolls_back_before_publication(runtime_paths_with_schema, monkeypatch):
    from magi.control.cancel import EventCancelToken
    from unittest.mock import AsyncMock

    store = BackgroundTaskStore(db_path=str(runtime_paths_with_schema.background_tasks_db_path))
    run = AsyncMock()
    token = EventCancelToken()
    manager = BackgroundTaskManager(store=store, run_fn=run)
    await manager.start()
    original = store._insert_event_row

    async def stop(db, event):
        await original(db, event)
        token.cancel()

    monkeypatch.setattr(store, "_insert_event_row", stop)
    try:
        with pytest.raises(asyncio.CancelledError):
            await manager.enqueue_group([
                BackgroundTaskSpec(trigger=RunTrigger("agent_self", None, "u", "background"), user_id="u", session_id="s", origin_turn_id="t", title=goal, goal=goal)
                for goal in ("a", "b")
            ], parallel=True, cancel_token=token)
        assert await store.count_tasks() == 0
        run.assert_not_awaited()
    finally:
        await manager.stop()


@pytest.mark.asyncio
async def test_background_group_cannot_delegate_a_wider_write_authority():
    tool = AgentTool()
    result = await tool.execute(
        {
            "action": "launch", "run_in_background": True,
            "workers": [
                {"description": "read", "prompt": "inspect", "preset": "read_only"},
                {"description": "write", "prompt": "edit", "preset": "workspace_write"},
            ],
        },
        ChildLaunchContext(
            agent_id="background:test", workspace=".", execution_preset="background",
            env_vars={"user_id": "test", "session_id": "demo", "run_id": "parent", "run_revision": "1"},
        ),
    )
    assert not result.success and "workspace edits" in result.error


@pytest.mark.asyncio
async def test_disabled_manager_rejects_child_group_and_returns_reserved_launches(runtime_paths_with_schema):
    from unittest.mock import AsyncMock

    store = BackgroundTaskStore(db_path=str(runtime_paths_with_schema.background_tasks_db_path))
    run = AsyncMock()
    manager = BackgroundTaskManager(store=store, run_fn=run, settings=BackgroundTasksSettings(enabled=False))
    await manager.start()
    try:
        async with task_execution_budget_scope(max_worker_launches=2) as budget:
            result = await _pair(manager)
            assert not result.success and result.error_code == "POLICY_BLOCKED"
            assert budget.worker_launches == 0
        assert not await store.list_tasks()
        run.assert_not_awaited()
    finally:
        await manager.stop()

@pytest.mark.asyncio
async def test_lost_group_commit_ack_never_refunds_admitted_children(runtime_paths_with_schema, monkeypatch):
    store = BackgroundTaskStore(db_path=str(runtime_paths_with_schema.background_tasks_db_path))

    async def run(task, token):
        pytest.fail("Publishing the group did not finish")

    manager = BackgroundTaskManager(store=store, run_fn=run, settings=BackgroundTasksSettings())
    await manager.start()
    persist = store.create_pending_group

    async def lose_ack(*args, **kwargs):
        await persist(*args, **kwargs)
        raise ConnectionError("Lost commit reply")

    monkeypatch.setattr(store, "create_pending_group", lose_ack)
    try:
        async with task_execution_budget_scope(max_worker_launches=2) as budget:
            with pytest.raises(ConnectionError, match="Lost commit reply"):
                await _pair(manager)
            assert await store.count_tasks() == 2
            assert budget.worker_launches == 2
            rejected = await _pair(manager)
            assert not rejected.success and rejected.error_code == "POLICY_BLOCKED"
            assert await store.count_tasks() == 2
    finally:
        await manager.stop()


@pytest.mark.asyncio
@pytest.mark.parametrize("strict", [True, False])
async def test_parent_withdrawal_reaches_only_its_durable_children(runtime_paths_with_schema, strict):
    store = BackgroundTaskStore(db_path=str(runtime_paths_with_schema.background_tasks_db_path))
    started = asyncio.Event()
    release = asyncio.Event()
    dispatched = []

    async def run(task, token):
        dispatched.append(task.task_id)
        started.set()
        waiters = (asyncio.create_task(release.wait()), asyncio.create_task(token.wait()))
        try:
            await asyncio.wait(waiters, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for waiter in waiters:
                waiter.cancel()
            await asyncio.gather(*waiters, return_exceptions=True)
        return BackgroundTaskRunResult(summary="Done")

    manager = BackgroundTaskManager(store=store, run_fn=run, settings=BackgroundTasksSettings(max_concurrent=1))
    await manager.start()
    tool = AgentTool()
    tool.configure(llm_adapter=None, background_task_manager=manager)

    async def launch(parent="parent", *, revision=4):
        result = await tool.execute(
            {
                "action": "launch", "run_in_background": True, "parallel": False,
                "workers": [{"description": f"check {key}", "prompt": key, "preset": "review"} for key in ("A", "B")],
            },
            ChildLaunchContext(
                agent_id="chat:test", workspace=".", env_vars={
                    "user_id": "test", "session_id": "demo", "run_id": parent, "turn_id": "root",
                    "run_revision": str(revision),
                },
            ),
        )
        assert result.success, result.error
        return result.data["worker_ids"]

    try:
        async with task_execution_budget_scope():
            children = await launch()
            await asyncio.wait_for(started.wait(), 3)
            other = [*await launch("other"), *await launch(revision=5)]

        cleanup = SessionRunCleanup(ControlSessionStore(), tool.coordinator)
        cancelled = await cleanup.cancel(AgentRun(
            session_id="demo", run_id="parent", revision=4,
            trigger=build_user_message_trigger(source="api", requester="test", content="work", turn_id="root"),
        ), strict=strict)
        if strict:
            assert set(cancelled) == set(children)
            for task_id in children:
                current = await manager.get_task(task_id)
                assert current.status is BackgroundTaskStatus.CANCELLED
                assert current.cancel_reason == "parent_revoked"
                assert not manager.can_retry(current)
                assert await manager.retry(task_id) is None
            assert children[1] not in dispatched
        else:
            assert cancelled == []
            assert (await manager.get_task(children[0])).status is BackgroundTaskStatus.RUNNING
        for task_id in other:
            assert (await manager.get_task(task_id)).status in {BackgroundTaskStatus.PENDING, BackgroundTaskStatus.RUNNING}
    finally:
        release.set()
        await manager.stop()


@pytest.mark.asyncio
async def test_revoke_group_is_atomic_and_excludes_other_owners(runtime_paths_with_schema, monkeypatch):
    from magi.agent.background.contracts import BackgroundTask

    path = str(runtime_paths_with_schema.background_tasks_db_path)
    store = BackgroundTaskStore(db_path=path)

    def child(*, user="u", session="s", revision=0):
        return BackgroundTask.new(BackgroundTaskSpec(
            user_id=user, session_id=session, origin_turn_id="t", title="Child", goal="Check",
            execution_preset="child_review", parent_run_id="parent", parent_run_revision=revision,
            trigger=RunTrigger(trigger_type="child_run", requester=user, source_channel="agent", priority="foreground", correlation=["parent"]),
        ))

    tasks = [child(), child(), child(user="visitor"), child(session="new"), child(revision=2)]
    await store.create_pending_group(tasks, cancel_token=None, on_committing=None)
    insert = store._insert_event_row
    touched = []

    async def reject_second(db, event):
        touched.append(event.task_id)
        if len(touched) == 2:
            raise OSError("Event failed")
        await insert(db, event)

    owner = ChildOwner("u", "s", "parent", 0)
    with monkeypatch.context() as patch:
        patch.setattr(store, "_insert_event_row", reject_second)
        with pytest.raises(OSError, match="Event failed"):
            await store.cancel_children(owner, reason="parent_revoked", updated_at=1000.0)
    reopened = BackgroundTaskStore(db_path=path)
    assert set(await reopened.list_pending_ids()) == {task.task_id for task in tasks}
    assert await reopened.count_pending_completion_intents() == 0
    cancelled = await reopened.cancel_children(owner, reason="parent_revoked", updated_at=1001.0)
    assert {task.task_id for task in cancelled} == {task.task_id for task in tasks[:2]}
    assert set(await reopened.list_pending_ids()) == {task.task_id for task in tasks[2:]}
    assert not await reopened.cancel_children(owner, reason="parent_revoked", updated_at=1002.0)


@pytest.mark.asyncio
async def test_parent_withdrawal_during_group_insert_prevents_commit(runtime_paths_with_schema, monkeypatch):
    from unittest.mock import AsyncMock

    store = BackgroundTaskStore(db_path=str(runtime_paths_with_schema.background_tasks_db_path))
    run = AsyncMock()
    manager = BackgroundTaskManager(store=store, run_fn=run)
    await manager.start()
    tool = AgentTool()
    cleanup = SessionRunCleanup(ControlSessionStore(), tool.coordinator)
    parent = AgentRun(
        session_id="demo", run_id="parent", revision=1,
        trigger=build_user_message_trigger(source="api", requester="test", content="work", turn_id="root"),
    )
    inserted, revoking = asyncio.Event(), asyncio.Event()
    original = store._insert_event_row
    revoke = manager.revoke_children

    async def pause(db, event):
        await original(db, event)
        inserted.set()
        await asyncio.wait_for(revoking.wait(), 3)

    async def mark(owner):
        revoking.set()
        return await revoke(owner)

    monkeypatch.setattr(store, "_insert_event_row", pause)
    monkeypatch.setattr(manager, "revoke_children", mark)
    try:
        async with task_execution_budget_scope() as budget:
            launch = asyncio.create_task(_pair(manager, tool=tool))
            await asyncio.wait_for(inserted.wait(), 3)
            assert await asyncio.wait_for(cleanup.cancel(parent, strict=True), 3) == []
            for result in (await launch, await _pair(manager, tool=tool)):
                assert not result.success
                assert result.error_code == "POLICY_BLOCKED"
                assert result.metadata["effect_state"] == "none"
            assert budget.worker_launches == 0
        assert await store.count_tasks() == 0
        run.assert_not_awaited()
    finally:
        revoking.set()
        await manager.stop()
