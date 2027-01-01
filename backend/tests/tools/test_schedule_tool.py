from __future__ import annotations

from dataclasses import replace
import time

import pytest

from _shared.capability_tools import invoke_tool
from magi.scheduler import (
    ScheduledExecutionContext,
    ScheduledExecutionResult,
    ScheduledTargetType,
    TriggerType,
)
from magi.scheduler.service import SchedulerService
from magi.tools import schedule_context
from magi.tools.builtin.schedule_tool import ScheduleTool
from magi_plugin_sdk.tools import ToolErrorCode
from magi.core.tool_context import ToolExecutionContext


def _context(tmp_path) -> ToolExecutionContext:
    return ToolExecutionContext(
        agent_id="chat:test",
        task_id="turn-1",
        workspace=str(tmp_path),
        env_vars={"user_id": "user-1", "session_id": "session-1"},
    )


@pytest.mark.asyncio
async def test_schedule_validation_reports_the_invalid_field_without_echoing_values():
    tool = ScheduleTool()
    for fields, location in [
        ({"title": "private"}, "title"),
        ({"schedule": {"target": {"kind": "private"}}}, "schedule.target.kind"),
    ]:
        valid, message = await tool.validate_parameters({"action": "add", **fields})
        assert not valid and message.startswith(location + ":")
        assert "private" not in message
    assert (await tool.validate_parameters({
        "action": "add",
        "schedule": {
            "title": "private", "target": {"prompt": "private"},
            "trigger": {"trigger_type": "once", "config": {"run_at": 4_000_000_000}},
        },
    })) == (True, None)


@pytest.mark.asyncio
async def test_schedule_tool_adds_lists_and_runs_agent_task_schedule(tmp_path, monkeypatch) -> None:

    db_path = tmp_path / "scheduler.db"
    runtime_dir = tmp_path / "runtime"
    runtime_dir.mkdir()
    service = SchedulerService(db_path=db_path, runtime_dir=runtime_dir)
    handled: list[str] = []

    async def handler(context: ScheduledExecutionContext) -> ScheduledExecutionResult:
        handled.append(context.schedule.target_payload["prompt"])
        return ScheduledExecutionResult(success=True, message="ran", stats={"handled": True})

    service.register_handler(ScheduledTargetType.USER_AGENT_TASK, handler)
    await service.start()
    monkeypatch.setattr(schedule_context, "require_scheduler_service", lambda: service)

    tool = ScheduleTool()
    add_result = await invoke_tool(tool,
        {
            "action": "add",
            "schedule_id": "daily-summary",
            "schedule": {
                "trigger": {"trigger_type": "interval", "config": {"seconds": 120}},
                "target": {"prompt": "Summarize project files.", "selected_tools": ["file_read"]},
                "title": "Daily project summary",
            },
        },
        _context(tmp_path),
    )

    assert add_result.success is True
    schedule = add_result.data["schedule"]
    assert schedule["schedule_id"] == "agent-task:daily-summary"
    assert schedule["target_type"] == "user_agent_task"
    assert schedule["owner_kind"] == "agent_created"
    assert schedule["target_payload"]["selected_tools"] == ["file_read"]
    assert schedule["metadata"]["user_id"] == "user-1"
    assert schedule["metadata"]["session_id"] == "session-1"

    list_result = await invoke_tool(tool,
        {"action": "list"},
        _context(tmp_path),
    )
    assert list_result.success is True
    assert [item["schedule_id"] for item in list_result.data["schedules"]] == ["agent-task:daily-summary"]

    run_result = await invoke_tool(tool,
        {"action": "run", "schedule_id": "agent-task:daily-summary"},
        _context(tmp_path),
    )

    assert run_result.success is True
    assert run_result.data["result"]["message"] == "ran"
    assert handled == ["Summarize project files."]

    await service.stop()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "parameters,error_code",
    [
        ({"action": "remove", "schedule_id": "l2-maintenance"}, ToolErrorCode.PERMISSION_DENIED),
        (
            {"action": "add", "schedule": {
                "trigger": {"trigger_type": "interval", "config": {"seconds": 10}},
                "target": {"prompt": "Run far too often"},
            }},
            ToolErrorCode.INVALID_PARAMETERS,
        ),
    ],
)
async def test_rejected_schedule_mutations_preserve_persisted_definitions(
    tmp_path, monkeypatch, parameters, error_code
):

    service = SchedulerService(db_path=tmp_path / "scheduler.db", runtime_dir=tmp_path)
    await service.start()
    try:
        await service.schedule_interval(
            schedule_id="l2-maintenance",
            target_type=ScheduledTargetType.MEMORY_L2_MAINTENANCE,
            target_key="global",
            seconds=300,
            target_payload={"control": "preserve"},
        )
        monkeypatch.setattr(schedule_context, "require_scheduler_service", lambda: service)
        before = await service._repository.list_schedules()
        assert [row.schedule_id for row in before] == ["l2-maintenance"]
        result = await invoke_tool(ScheduleTool(), parameters, _context(tmp_path))
        assert not result.success
        assert result.error_code == error_code.value
        assert await service._repository.list_schedules() == before
    finally:
        await service.stop()


@pytest.mark.asyncio
async def test_schedule_tool_accepts_iso_once_schedule_object(tmp_path, monkeypatch) -> None:

    db_path = tmp_path / "scheduler.db"
    runtime_dir = tmp_path / "runtime"
    runtime_dir.mkdir()
    service = SchedulerService(db_path=db_path, runtime_dir=runtime_dir)
    service.register_handler(
        ScheduledTargetType.USER_AGENT_TASK,
        lambda context: ScheduledExecutionResult(
            success=True, message=context.schedule.schedule_id
        ),
    )
    await service.start()
    monkeypatch.setattr(schedule_context, "require_scheduler_service", lambda: service)

    from datetime import datetime, timedelta, timezone

    expected_instant = int(time.time()) + 600
    iso_time = datetime.fromtimestamp(expected_instant, timezone(timedelta(hours=8))).isoformat()
    result = await invoke_tool(ScheduleTool(),
        {
            "action": "add",
            "schedule": {
                "title": "One shot",
                "trigger": {
                    "trigger_type": "once",
                    "config": {"run_at": iso_time},
                },
                "target": {
                    "kind": "agent_task",
                    "prompt": "Check the plugin registry.",
                },
            },
        },
        _context(tmp_path),
    )

    assert result.success is True
    assert result.data["schedule"]["trigger"]["trigger_type"] == "once"

    assert result.data["schedule"]["trigger"]["config"] == {"run_at": expected_instant}
    persisted = await service.get_schedule(result.data["schedule"]["schedule_id"])
    assert persisted.trigger.trigger_type is TriggerType.ONCE
    assert persisted.trigger.config == {"run_at": expected_instant}
    assert persisted.target_payload["prompt"] == "Check the plugin registry."
    await service.stop()


@pytest.mark.asyncio
async def test_schedule_commands_cannot_cross_conversations_or_workers(tmp_path, monkeypatch):
    from unittest.mock import AsyncMock

    service = SchedulerService(db_path=tmp_path / "scheduler.db", runtime_dir=tmp_path)
    await service.start(paused=True)
    monkeypatch.setattr(schedule_context, "require_scheduler_service", lambda: service)
    handler = AsyncMock(return_value=ScheduledExecutionResult(success=True, message="private-status"))
    service.register_handler(ScheduledTargetType.USER_AGENT_TASK, handler)
    owner = _context(tmp_path)
    tool = ScheduleTool()
    command = {
        "action": "add", "schedule_id": "one", "schedule": {
            "trigger": {"trigger_type": "interval", "config": {"seconds": 3600}},
            "target": {"prompt": "private-plan"},
        },
    }
    try:
        created = await invoke_tool(tool, command, owner)
        assert created.success
        schedule_id = created.data["schedule"]["schedule_id"]
        assert (await invoke_tool(tool, {"action": "run", "schedule_id": schedule_id}, owner)).success
        for kwargs in (
            {"user_id": "other"}, {"session_id": "other"}, {"session_id": ""}, {"user_id": ""},
            {"workspace": str(tmp_path / "other")}, {"execution_preset": "background"},
        ):
            attrs = dict(kwargs)
            foreign = ToolExecutionContext(
                agent_id=owner.agent_id, workspace=attrs.pop("workspace", owner.workspace),
                execution_preset=attrs.pop("execution_preset", "chat"), env_vars={**owner.env_vars, **attrs},
            )
            for action in ("list", "activity"):
                result = await invoke_tool(tool, {"action": action}, foreign)
                assert not result.success or list(result.data.values()) == [[]]
            for action in ("get", "update", "remove", "run", "activity", "add"):
                request = {"action": action, "schedule_id": schedule_id}
                if action == "update":
                    request["patch"] = {"enabled": False}
                result = await invoke_tool(tool, command if action == "add" else request, foreign)
                assert not result.success and "private" not in str(result.data)
        assert handler.await_count == 1
        assert (await invoke_tool(tool, {"action": "list"}, owner)).data["schedules"][0]["enabled"]
        row, = (await invoke_tool(tool, {"action": "activity"}, owner)).data["executions"]
        assert row["result_message"] == "private-status"
        restricted = owner.model_copy(update={"allow_memory_lookup": False})
        for operation in ("list", "activity", "get", "update", "run"):
            request = {"action": operation}
            if operation != "list":
                request["schedule_id"] = schedule_id
            if operation == "update":
                request["patch"] = {"title": "private-title"}
            response = await invoke_tool(tool, request, restricted)
            assert response.success and schedule_id in str(response.data)
            assert "private" not in str(response.data)
            assert "workspace_path" not in str(response.data)
        assert (await invoke_tool(tool, {"action": "get", "schedule_id": schedule_id}, owner)).data[
            "schedule"
        ]["target_payload"]["prompt"] == "private-plan"
        assert handler.await_count == 2
        rejected = await service.execute_schedule(schedule_id, manual=True, override_payload={"user_id": "other"})
        assert not rejected.success and rejected.message == "agent_task_override_forbidden"
        assert not (await service.execute_schedule_async(
            schedule_id, manual=True, override_payload={"workspace_path": "/"},
        )).success
        assert (await invoke_tool(tool, {
            "action": "update", "schedule_id": schedule_id, "patch": {"enabled": False},
        }, owner)).success
        assert not (await invoke_tool(tool, {"action": "run", "schedule_id": schedule_id}, owner)).success
        assert handler.await_count == 2
        assert (await invoke_tool(tool, {"action": "remove", "schedule_id": schedule_id}, owner)).success
        assert not (await invoke_tool(tool, command, owner)).success
    finally:
        await service.stop()


@pytest.mark.asyncio
async def test_reject_undeclared_and_inaccessible_schedule_inputs(tmp_path, monkeypatch):

    service = SchedulerService(db_path=tmp_path / "scheduler.db", runtime_dir=tmp_path)
    await service.start(paused=True)
    monkeypatch.setattr(schedule_context, "require_scheduler_service", lambda: service)
    tool = ScheduleTool()
    owner = _context(tmp_path)
    spec = {
        "trigger": {"trigger_type": "once", "config": {"run_at": "2099-03-21T18:00:00+08:00"}},
        "target": {"prompt": "Review the project"},
    }
    try:
        command = {"action": "add", "schedule": spec}
        assert (await tool.validate_parameters(command))[0]
        for field in ("user_id", "session_id", "workspace_path", "allow_memory_lookup"):
            for bad in (
                {**command, field: "other"},
                {**command, "schedule": {**spec, field: "other"}},
                {**command, "schedule": {**spec, "target": {**spec["target"], field: "other"}}},
                {"action": "update", "schedule_id": "one", "patch": {"target": {field: "other"}}},
            ):
                assert not (await tool.validate_parameters(bad))[0]
                assert not (await invoke_tool(tool, bad, owner)).success
        for name in ("memory_query", "read_chat_attachment", "bash", "file_edit", "unknown"):
            bad = {"action": "add", "schedule": {**spec, "target": {**spec["target"], "selected_tools": [name]}}}
            assert not (await invoke_tool(tool, bad, owner)).success
        for bad in (
            {"prompt": "flat", "seconds": 600},
            {"schedule": {**spec, "trigger": {"trigger_type": "once", "config": {"run_at": "2099-05-10T08:00"}}}},
            {"schedule": {**spec, "trigger": {"trigger_type": "interval", "config": {"seconds": 10}}}},
        ):
            assert not (await invoke_tool(tool, {"action": "add", **bad}, owner)).success
        assert not await service.repository.list_schedules()
    finally:
        await service.stop()


@pytest.mark.asyncio
@pytest.mark.parametrize("fault", ["missing", "time", "origin", "prompt", "enabled", "removal"])
async def test_schedule_confirms_persisted_state_before_privacy_projection(tmp_path, monkeypatch, fault):
    service = SchedulerService(db_path=tmp_path / "scheduler.db", runtime_dir=tmp_path)
    await service.start(paused=True)
    monkeypatch.setattr(schedule_context, "require_scheduler_service", lambda: service)
    tool = ScheduleTool()
    context = _context(tmp_path).model_copy(update={"allow_memory_lookup": False})
    get = service.repository.get_schedule
    request = {
        "action": "add", "schedule_id": "proof", "schedule": {
            "trigger": {"trigger_type": "once", "config": {"run_at": 4_000_000_000}},
            "target": {"prompt": "private task"},
        },
    }

    async def changed(identity):
        row = await get(identity)
        if not row or fault == "missing":
            return None
        if fault == "time":
            return replace(row, trigger=replace(row.trigger, config={"run_at": 4_000_000_001}))
        if fault == "origin":
            return replace(row, metadata={**row.metadata, "user_id": "someone-else"})
        if fault == "prompt":
            return replace(row, target_payload={**row.target_payload, "prompt": "another task"})
        return replace(row, enabled=False)

    try:
        if fault == "removal":
            assert (await invoke_tool(tool, request, context)).success
            request = {"action": "remove", "schedule_id": "agent-task:proof"}

            async def skip_delete(*args, **kwargs):
                pass

            monkeypatch.setattr(service.repository, "delete_schedule", skip_delete)
        else:
            monkeypatch.setattr(service.repository, "get_schedule", changed)
        result = await invoke_tool(tool, request, context)
        assert not result.success and result.operation_status == "uncertain"
        assert result.error_code == "TOOL_EFFECT_UNCERTAIN" and "private task" not in str(result)
        assert await get("agent-task:proof") is not None
    finally:
        await service.stop()


@pytest.mark.asyncio
async def test_schedule_tool_rejects_missing_workspace_for_workspace_tools_but_allows_non_workspace_and_cleanup(
    tmp_path, monkeypatch
):
    from unittest.mock import AsyncMock

    service = SchedulerService(db_path=tmp_path / "scheduler.db", runtime_dir=tmp_path)
    await service.start(paused=True)
    monkeypatch.setattr(schedule_context, "require_scheduler_service", lambda: service)
    handler = AsyncMock(return_value=ScheduledExecutionResult(success=True, message="ran"))
    service.register_handler(ScheduledTargetType.USER_AGENT_TASK, handler)
    tool = ScheduleTool()
    missing_workspace = tmp_path / "missing-workspace"
    workspace_spec = {
        "trigger": {"trigger_type": "once", "config": {"run_at": 4_000_000_000}},
        "target": {"prompt": "Review project files.", "selected_tools": ["file_read"]},
    }
    reminder_spec = {
        "trigger": {"trigger_type": "once", "config": {"run_at": 4_000_000_000}},
        "target": {"prompt": "Remind me to drink water."},
    }
    try:
        # Workspace-tool schedule fails fast when workspace does not exist or is unset.
        for ctx in (
            _context(missing_workspace),
            ToolExecutionContext(
                agent_id="chat:test", task_id="turn-1", workspace="",
                env_vars={"user_id": "user-1", "session_id": "session-1"},
            ),
        ):
            rejected = await invoke_tool(tool, {"action": "add", "schedule": workspace_spec}, ctx)
            assert not rejected.success
            assert rejected.error_code == ToolErrorCode.PERMISSION_DENIED.value
        assert not await service.repository.list_schedules()

        # Non-workspace reminder succeeds even in a workspace-less conversation.
        no_workspace_ctx = ToolExecutionContext(
            agent_id="chat:test", task_id="turn-1", workspace="",
            env_vars={"user_id": "user-1", "session_id": "session-1"},
        )
        reminder = await invoke_tool(
            tool, {"action": "add", "schedule_id": "water-noworkspace", "schedule": reminder_spec}, no_workspace_ctx
        )
        assert reminder.success
        assert "workspace_path" not in reminder.data["schedule"]["metadata"]
        ran_reminder = await invoke_tool(
            tool, {"action": "run", "schedule_id": "agent-task:water-noworkspace"}, no_workspace_ctx
        )
        assert ran_reminder.success
        assert handler.await_count == 1

        # Workspace-tool schedule created on an existing directory blocks active mutations after deletion,
        # while read, pause, and removal remain available for cleanup.
        workspace = tmp_path / "project-workspace"
        workspace.mkdir()
        owner = _context(workspace)
        created = await invoke_tool(
            tool, {"action": "add", "schedule_id": "files", "schedule": workspace_spec}, owner
        )
        assert created.success
        schedule_id = created.data["schedule"]["schedule_id"]

        workspace.rmdir()

        run_rejected = await invoke_tool(tool, {"action": "run", "schedule_id": schedule_id}, owner)
        assert not run_rejected.success
        assert run_rejected.error_code == ToolErrorCode.PERMISSION_DENIED.value
        assert handler.await_count == 1

        enabled_update = await invoke_tool(
            tool, {"action": "update", "schedule_id": schedule_id, "patch": {"title": "Updated"}}, owner
        )
        assert not enabled_update.success
        assert enabled_update.error_code == ToolErrorCode.PERMISSION_DENIED.value

        listed = await invoke_tool(tool, {"action": "list"}, owner)
        assert listed.success and [item["schedule_id"] for item in listed.data["schedules"]] == [schedule_id]

        paused = await invoke_tool(
            tool, {"action": "update", "schedule_id": schedule_id, "patch": {"enabled": False}}, owner
        )
        assert paused.success and paused.data["schedule"]["enabled"] is False

        removed = await invoke_tool(tool, {"action": "remove", "schedule_id": schedule_id}, owner)
        assert removed.success and removed.data["removed"] is True
    finally:
        await service.stop()
