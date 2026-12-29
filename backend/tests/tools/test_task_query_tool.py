"""Exercise registered task queries against the real durable task store."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from _shared.capability_tools import invoke_tool
from magi_plugin_sdk.run_trigger import RunTrigger
from magi.agent.background import BackgroundTask, BackgroundTaskSpec, BackgroundTaskStatus, BackgroundTaskStore
from magi.bootstrap.tool_capabilities import build_tool_capabilities, reset_tool_capabilities
from magi.tools.builtin.task_query_tool import TaskQueryTool
from magi.core.tool_context import ToolExecutionContext


@pytest.fixture
def task_context(runtime_paths_with_schema, monkeypatch):
    store = BackgroundTaskStore(db_path=str(runtime_paths_with_schema.background_tasks_db_path))
    monkeypatch.setattr(
        "magi.agent.background.provider.resolve_background_task_manager",
        lambda: SimpleNamespace(store=store),
    )
    reset_tool_capabilities()
    context = ToolExecutionContext(
        agent_id="chat", env_vars={"user_id": "alice", "session_id": "session-a"},
        capabilities=build_tool_capabilities(),
    )
    yield store, context
    reset_tool_capabilities()


async def _task(store, *, user="alice", session="session-a", status=BackgroundTaskStatus.PENDING):
    task = BackgroundTask.new(BackgroundTaskSpec(
        trigger=RunTrigger("agent_self", None, user, "background"),
        user_id=user, session_id=session, origin_turn_id="turn-a", title="Research",
        goal="Prepare a report", system_prompt="PRIVATE SYSTEM PROMPT",
        working_context="PRIVATE RUNTIME CONTEXT",
    ))
    task.status = status
    task.result_payload = {"private": "RAW RUNTIME PAYLOAD"}
    await store.create_task(task)
    return task


@pytest.mark.asyncio
async def test_queries_are_scoped_and_do_not_expose_run_internals(task_context):
    store, context = task_context
    own = await _task(store)
    other_session = await _task(store, session="session-b")
    other_user = await _task(store, user="bob")
    tool = TaskQueryTool()
    result = await invoke_tool(tool, {}, context)
    assert result.success
    assert [task["task_id"] for task in result.data["tasks"]] == [own.task_id]
    assert "PRIVATE" not in str(result.data)
    assert "RAW RUNTIME" not in str(result.data)

    across = await invoke_tool(tool, {"scope": "user"}, context)
    assert {task["task_id"] for task in across.data["tasks"]} == {own.task_id, other_session.task_id}
    for task_id, scope in [(other_user.task_id, "user"), (other_session.task_id, "session"), ("missing", "user")]:
        denied = await invoke_tool(tool, {"task_id": task_id, "scope": scope}, context)
        assert not denied.success
        assert denied.error_code == "TASK_NOT_FOUND"


@pytest.mark.asyncio
async def test_status_pagination_and_live_updates(task_context):
    store, context = task_context
    await _task(store, status=BackgroundTaskStatus.SUCCEEDED)
    running = [await _task(store, status=BackgroundTaskStatus.RUNNING) for _ in range(3)]
    tool = TaskQueryTool()
    partial = await _task(store, status=BackgroundTaskStatus.PARTIAL)
    status = next(p for p in tool.get_schema().parameters if p.name == "status")
    assert set(status.enum) == {state.value for state in BackgroundTaskStatus}
    delivered = await invoke_tool(tool, {"status": "partial"}, context)
    assert [item["task_id"] for item in delivered.data["tasks"]] == [partial.task_id]
    first = await invoke_tool(tool, {"status": "running", "limit": 2}, context)
    assert len(first.data["tasks"]) == 2
    assert first.data["has_more"]
    second = await invoke_tool(tool,
        {"status": "running", "limit": 2, "offset": first.data["next_offset"]}, context
    )
    assert len(second.data["tasks"]) == 1
    assert not second.data["has_more"]
    first_ids = {row["task_id"] for row in first.data["tasks"]}
    second_ids = {row["task_id"] for row in second.data["tasks"]}
    assert first_ids.isdisjoint(second_ids)
    assert first_ids | second_ids == {task.task_id for task in running}
    assert all(row["status"] == "running" for row in first.data["tasks"] + second.data["tasks"])
    task_id = first.data["tasks"][0]["task_id"]
    task = await store.get_task(task_id)
    task.status = BackgroundTaskStatus.SUSPENDED_WAITING_USER
    task.summary = "x" * 3000
    await store.update_task(task)
    updated = await invoke_tool(tool, {"task_id": task_id}, context)
    snapshot = updated.data["tasks"][0]
    assert snapshot["requires_user_input"]
    assert snapshot["status"] == "suspended_waiting_user"
    assert len(snapshot["summary"]) == 2000
    assert snapshot["truncated_fields"] == ["summary"]
    assert "progress" not in snapshot


@pytest.mark.asyncio
@pytest.mark.parametrize("params", [{"user_id": "bob"}, {"limit": 21}, {"offset": -1}, {"status": "complete"}, {"limit": True}])
async def test_invalid_queries_are_rejected(task_context, params):
    _, context = task_context
    result = await invoke_tool(TaskQueryTool(), params, context)
    assert not result.success
    assert result.error_code == "INVALID_PARAMETERS"


@pytest.mark.asyncio
async def test_missing_identity_never_lists_all_users(task_context):
    _, context = task_context
    context.env_vars.clear()
    result = await invoke_tool(TaskQueryTool(), {"scope": "user"}, context)
    assert not result.success
    assert result.error_code == "TASK_SCOPE_UNAVAILABLE"


@pytest.mark.asyncio
async def test_no_cross_session_task_read_when_private_lookup_is_disabled(task_context):
    store, context = task_context
    await _task(store, session="session-b")
    limited = context.model_copy(update={"allow_memory_lookup": False})
    denied = await invoke_tool(TaskQueryTool(), {"scope": "user"}, limited)
    assert not denied.success and denied.error_code == "TASK_SCOPE_UNAVAILABLE"
    own = await _task(store, status=BackgroundTaskStatus.SUCCEEDED)
    own.summary = "UNRELEASED TASK SUMMARY"
    await store.update_task(own)
    for args in ({}, {"task_id": own.task_id}):
        result = await invoke_tool(TaskQueryTool(), args, limited)
        assert result.success
        row, = result.data["tasks"]
        assert row["task_id"] == own.task_id and row["status"] == "succeeded"
        assert {"goal", "title", "summary", "error", "cancel_reason"}.isdisjoint(row)
        assert "UNRELEASED" not in str(result.data)
        unrestricted = await invoke_tool(TaskQueryTool(), args, context)
        assert unrestricted.data["tasks"][0]["summary"] == own.summary


@pytest.mark.asyncio
@pytest.mark.parametrize("preset", ["batch", "child_explore", "skill", "scheduled", "background"])
async def test_queries_do_not_replay_private_or_assembled_instructions(task_context, preset):
    store, context = task_context
    origins = {
        "background": RunTrigger("agent_self", None, "alice", "background"),
        "batch": RunTrigger("batch", "batch", "alice", "background", ["job"], {"lease_owner": "a"}),
        "scheduled": RunTrigger("scheduled", "scheduler", "alice", "background", ["turn-a"]),
        "child_explore": RunTrigger("child_run", None, "alice", "foreground", ["parent"]),
        "skill": RunTrigger("user_command", "commands", "alice", "foreground", ["turn-a"]),
    }
    task = BackgroundTask.new(BackgroundTaskSpec(
        trigger=origins[preset], allow_memory_lookup=preset not in {"batch", "scheduled"},
        parent_run_id="parent" if preset == "child_explore" else None,
        parent_run_revision=0 if preset == "child_explore" else None,
        user_id="alice", session_id="session-a", origin_turn_id="turn-a", title="Research",
        execution_preset=preset, goal="PRIVATE prompt", requires_authorization=preset == "background",
    ), task_id="a")
    task.status = BackgroundTaskStatus.FAILED
    task.error = "PRIVATE raw exception"
    task.summary = "PRIVATE result" if preset in {"batch", "background"} else "Visible findings"
    await store.create_task(task)
    result = await invoke_tool(TaskQueryTool(), {"task_id": task.task_id}, context)
    assert result.success and "PRIVATE" not in str(result.data)
    assert result.data["tasks"][0]["error"] == "failed"
