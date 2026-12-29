"""Exercise the child contract across the tool, dispatcher, storage and outreach."""

from __future__ import annotations

from magi_plugin_sdk.run_trigger import RunTrigger
from magi.config.models import BackgroundTasksSettings
import asyncio
import json

import pytest

from magi.agent.background import BackgroundTaskManager, BackgroundTaskStore, build_background_run_fn
from magi.agent.execution.function_calling.postprocessor import FunctionCallingPostprocessor
from magi.agent.execution.function_calling.types import ExecutionOutcome, ToolCallResult
from magi.agent.runtime_tools.agent_tool import AgentTool
from magi.outreach.producers.background_completion import task_to_intent
from magi.agent.execution.child_context import ChildLaunchContext


class ChildLoop:
    def __init__(self):
        self.release = asyncio.Event()
        self.delivery_status = "completed"

    async def run(self, request):
        await self.release.wait()
        status = request.turn.text
        body = dict(
            result_status=status, summary=f"report {status}", findings=[], evidence=[],
            records=[{"part": "first"}], gaps=["missing"] if status == "partial" else [],
            next_steps=["verify"] if status == "partial" else [],
        )
        if status == "failed":
            body["failure_reason"] = "NO_SOURCE"
        return ExecutionOutcome(
            status="completed", content=json.dumps(body), delivery_status=self.delivery_status,
            stop_reason="no_tool_progress" if self.delivery_status == "partial" else "completed",
        )


def context(**changes):
    return ChildLaunchContext(
        agent_id="chat:test", workspace=".",
        env_vars={"user_id": "test", "session_id": "demo", "run_id": "parent", "run_revision": "1", **changes},
    )


@pytest.fixture
async def children(runtime_paths_with_schema):
    loop = ChildLoop()
    manager = BackgroundTaskManager(
        store=BackgroundTaskStore(db_path=str(runtime_paths_with_schema.background_tasks_db_path)),
        run_fn=build_background_run_fn(function_calling_orchestrator=loop, run_plan_store=None),
        settings=BackgroundTasksSettings(max_concurrent=2),
    )
    tool = AgentTool()
    tool.coordinator._background_task_manager = manager
    await manager.start()
    try:
        yield tool, manager, loop
    finally:
        loop.release.set()
        await manager.stop()


async def launch(tool, status):
    result = await tool.execute(
        {"action": "launch", "description": f"check {status}", "prompt": status, "run_in_background": True},
        context(),
    )
    assert result.success
    return result.data["worker_id"]


@pytest.mark.asyncio
@pytest.mark.parametrize(("reported", "stored", "kind", "error"), [
    ("success", "succeeded", "task_completed", None),
    ("partial", "partial", "task_partial", None),
    ("failed", "failed", "task_failed", "NO_SOURCE"),
    ("invalid", "failed", "task_failed", "INVALID_WORKER_RESULT"),
])
async def test_terminal_status_includes_business_result(children, reported, stored, kind, error):
    tool, manager, loop = children
    task_id = await launch(tool, reported)
    loop.release.set()
    task = await manager.await_terminal(task_id, timeout_seconds=5)
    assert task.status.is_terminal and task.status.value == stored
    assert task.error == error
    if reported == "invalid":
        assert task.result_payload["status"] == "completed"
        assert "records" not in task.result_payload
    else:
        assert task.result_payload["records"] == [{"part": "first"}]
        assert task.summary == f"report {reported}"
    assert (await manager.store.list_events(task_id))[-1].to_status == task.status
    intent = task_to_intent(task)
    assert intent.kind.value == kind
    assert intent.payload["background_task_status"] == stored
    if error:
        # A model-defined failure reason is available to the parent via
        # task status, never as trusted wording for a new notification.
        assert not intent.facts
        assert error not in str(intent.to_dict())
    else:
        assert intent.facts == task.summary


def observation(result):
    call = ToolCallResult(
        "test", "agent", result.success, result.data, result.error, result.error_code,
        model_text=result.model_text,
    )
    message = FunctionCallingPostprocessor().project_tool_result("agent", call, evidence_ref="test").message
    return json.loads(message["content"])


@pytest.mark.asyncio
async def test_batch_handles_survive_partial_failure_and_missing_id(children):
    tool, manager, loop = children
    result = await tool.execute(
        {"action": "launch", "run_in_background": True, "parallel": False,
         "workers": [{"description": "case", "prompt": v} for v in ("success", "partial", "failed")]},
        context(),
    )
    data = observation(result)["data"]
    ids = data["worker_ids"]
    assert data["needs_await"] and [row["worker_id"] for row in data["children"]] == ids
    assert all(row["needs_await"] for row in data["children"])
    loop.release.set()
    response = await tool.execute(
        {"action": "await", "worker_ids": [*ids, "unknown"], "timeout_seconds": 5}, context(),
    )
    assert not response.success
    visible = observation(response)["data"]
    assert visible["missing_worker_ids"] == ["unknown"]
    assert [row["status"] for row in visible["children"]] == ["completed", "partial", "failed"]
    assert visible["children"][1]["child_result"]["gaps"] == ["missing"]
    assert visible["children"][2]["failure_reason"] == "NO_SOURCE"
    assert not visible["needs_await"]
    status = await tool.execute({"action": "status", "worker_ids": ids}, context())
    assert observation(status)["data"]["children"] == visible["children"]
    assert (await manager.get_task(ids[1])).status.value == "partial"


@pytest.mark.asyncio
async def test_cancel_and_read_require_original_owner_and_lineage(children):
    from magi.agent.background import BackgroundTaskSpec

    tool, manager, loop = children
    key = await launch(tool, "success")
    other = await manager.enqueue(BackgroundTaskSpec(
        trigger=RunTrigger("agent_self", None, "test", "background"),
        user_id="test", session_id="demo", origin_turn_id="root", parent_run_id="parent",
        goal="PRIVATE", title="PRIVATE",
    ))
    for action in ("status", "await", "cancel"):
        for handle, caller in [
            (key, context(user_id="foreign")), (key, context(session_id="foreign")),
            (key, context(run_id="foreign")), (other.task_id, context()),
            (key, context(run_revision="2")), (key, context(run_revision="invalid")),
        ]:
            result = await tool.execute({"action": action, "worker_id": handle}, caller)
            assert not result.success and result.error_code == "TOOL_NOT_FOUND"
            assert result.data is None
    assert (await manager.get_task(key)).status.value in {"pending", "running"}
    cancel = await tool.execute({"action": "cancel", "worker_id": key}, context())
    assert cancel.success and cancel.data["status"] in {"cancelling", "cancelled"}
    loop.release.set()
    delivered = await tool.execute({"action": "await", "worker_id": key, "timeout_seconds": 5}, context())
    assert not delivered.success and delivered.error_code == "CANCELLED"
    assert observation(delivered)["data"]["status"] == "cancelled"
    assert not (await manager.get_task(key)).result_payload


@pytest.mark.asyncio
async def test_user_input_interrupts_wait_and_cancellation_wins_at_commit(children, monkeypatch):
    tool, manager, loop = children
    key = await launch(tool, "success")
    for _ in range(100):
        if await manager.suspend_waiting_user(key, request_id="ask-1"):
            break
        await asyncio.sleep(0.01)
    else:
        pytest.fail("Did not reach user input")
    result = await asyncio.wait_for(tool.execute(
        {"action": "await", "worker_id": key, "timeout_seconds": 10}, context(),
    ), 2)
    data = observation(result)["data"]
    assert not result.success and data["status"] == "suspended_waiting_user"
    assert data["requires_user_input"] and not data["needs_await"]
    assert await manager.resume_from_wait(key, request_id="ask-1")
    terminal = manager.store.persist_terminal_transition

    async def cancel_before_commit(task, event):
        assert await manager.cancel(key, reason="late")
        return await terminal(task, event)

    monkeypatch.setattr(manager.store, "persist_terminal_transition", cancel_before_commit)
    loop.release.set()
    task = await manager.await_terminal(key, timeout_seconds=5)
    assert task.status.value == "cancelled" and task.cancel_reason == "late"
    assert not task.result_payload and not task.summary
    assert (await manager.store.list_events(key))[-1].to_status == task.status


@pytest.mark.asyncio
async def test_stale_wait_cannot_replace_cancellation(children, monkeypatch):
    tool, manager, loop = children
    key = await launch(tool, "success")
    original = manager.store.persist_attempt_transition

    async def intercept(task, event):
        if task.status.value == "suspended_waiting_user":
            assert await manager.cancel(key)
        return await original(task, event)

    monkeypatch.setattr(manager.store, "persist_attempt_transition", intercept)
    for _ in range(100):
        if (await manager.get_task(key)).status.value == "running":
            break
        await asyncio.sleep(0.01)
    assert not await manager.suspend_waiting_user(key, request_id="ask-1")
    loop.release.set()
    task = await manager.await_terminal(key, timeout_seconds=5)
    assert task.status.value == "cancelled"
    assert [event.to_status.value for event in await manager.store.list_events(key)] == [
        "pending", "running", "cancelling", "cancelled",
    ]

@pytest.mark.asyncio
@pytest.mark.parametrize(("host", "expected"), [
    ("partial", "partial"), ("none", "failed"), ("unknown", "failed"), ("uncertain", "failed"),
])
async def test_reported_child_success_cannot_promote_incomplete_delivery(children, host, expected):
    tool, manager, loop = children
    loop.delivery_status = host
    task_id = await launch(tool, "success")
    loop.release.set()
    task = await manager.await_terminal(task_id, timeout_seconds=5)
    assert task.status.value == expected
    assert task.result_payload["delivery_status"] == host
    if host == "partial":
        assert task.result_payload["result_status"] == "partial"
        assert task.result_payload["records"] == [{"part": "first"}]
        assert task.result_payload["stop_reason"] == "no_tool_progress"
    else:
        assert not task.summary
        assert "records" not in task.result_payload
    if host == "uncertain":
        assert task.needs_reconciliation and not manager.can_retry(task)

@pytest.mark.asyncio
async def test_background_gap_without_delivery_survives_await_as_a_failure(children):
    tool, manager, loop = children
    loop.delivery_status = "none"
    key = await launch(tool, "partial")
    loop.release.set()
    task = await manager.await_terminal(key, timeout_seconds=5)
    assert task.status.value == "failed"
    assert task.result_payload["delivery_status"] == "none"
    assert task.result_payload["result_status"] == "failed"
    assert task.result_payload["records"] == []
    assert task.summary == "missing"
    result = await tool.execute({"action": "await", "worker_id": key}, context())
    assert not result.success
    report = result.data["result"]
    assert report["gaps"] == ["missing"] and report["next_steps"] == ["verify"]
