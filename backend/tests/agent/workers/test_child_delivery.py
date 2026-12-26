"""Exercise the child contract across the tool, dispatcher, storage and outreach."""

from __future__ import annotations

import asyncio
import json

import pytest

from magi.agent.background import BackgroundTaskManager, BackgroundTaskStore, build_background_run_fn
from magi.agent.execution.function_calling.types import ExecutionOutcome
from magi.agent.runtime_tools.agent_tool import AgentTool
from magi.outreach.producers.background_completion import task_to_intent
from magi.tools.schema import ToolExecutionContext


class ChildLoop:
    def __init__(self):
        self.release = asyncio.Event()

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
        return ExecutionOutcome(status="completed", content=json.dumps(body))


def context(**changes):
    return ToolExecutionContext(
        agent_id="chat:test", workspace=".",
        env_vars={"user_id": "test", "session_id": "demo", "run_id": "parent", "run_revision": "1", **changes},
    )


@pytest.fixture
async def children(runtime_paths_with_schema):
    loop = ChildLoop()
    manager = BackgroundTaskManager(
        store=BackgroundTaskStore(db_path=str(runtime_paths_with_schema.background_tasks_db_path)),
        run_fn=build_background_run_fn(function_calling_orchestrator=loop, run_plan_store=None),
        max_concurrent=2,
    )
    tool = AgentTool()
    tool._manager._background_task_manager = manager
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
        assert not task.result_payload
    else:
        assert task.result_payload["records"] == [{"part": "first"}]
        assert task.summary == f"report {reported}"
    assert (await manager.store.list_events(task_id))[-1].to_status == task.status
    intent = task_to_intent(task)
    assert intent.kind.value == kind
    assert intent.payload["background_task_status"] == stored
    assert (error or task.summary) == intent.facts
