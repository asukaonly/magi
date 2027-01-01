"""Expose a single actor-scoped operation to the schedule capability."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import TYPE_CHECKING, Any

from magi_plugin_sdk.capability_tools import CapabilityServices
from magi_plugin_sdk.tools import ToolErrorCode, ToolResult

from magi.core.tool_context import ToolExecutionContext
from magi.scheduler.contracts import ScheduleConflictError, ScheduleReadbackError
from magi.scheduler.management import ScheduleActorContext, ScheduleManagementService, SchedulePermissionError
from magi.scheduler.provider import require_scheduler_service
from magi.scheduler.service import SchedulerService

from .builtin.schedule_tool import ScheduleCommand, parse_command

if TYPE_CHECKING:
    from .invocation_context import InvocationScope


def active_scheduler() -> SchedulerService | None:
    try:
        return require_scheduler_service()
    except RuntimeError:
        return None


def _status_only(record: dict[str, Any]) -> dict[str, Any]:
    fields = ("schedule_id", "enabled", "execution_id", "status", "started_at", "finished_at", "duration_ms")
    return {key: record[key] for key in fields if key in record}


async def _operate(
    service: ScheduleManagementService, command: ScheduleCommand, *, include_content: bool,
) -> ToolResult:
    schedule_id = (command.schedule_id or "").strip()
    if command.action == "list":
        rows = await service.list_schedules(include_disabled=command.include_disabled)
        return ToolResult(success=True, data={
            "schedules": rows if include_content else [_status_only(item) for item in rows],
        })
    if command.action == "activity":
        data = await service.list_activity(schedule_id=schedule_id or None, limit=command.limit)
        if not include_content:
            data = {"executions": [_status_only(item) for item in data["executions"]]}
        return ToolResult(success=True, data=data)
    if command.action == "remove":
        return ToolResult(success=True, data=await service.remove_user_schedule(schedule_id))
    if command.action == "run":
        data = await service.run_user_schedule(schedule_id)
        result = data["result"]
        if not include_content:
            data = {"schedule_id": schedule_id, "result": {"success": result["success"]}}
        if not result["success"]:
            return ToolResult(
                success=False, data=data, error_code="SCHEDULE_NOT_RUN",
                error=(result.get("message") if include_content else None) or "Schedule execution failed",
            )
        return ToolResult(success=True, data=data)
    if command.action == "get":
        schedule = await service.get_schedule(schedule_id)
    elif command.action == "add" and command.schedule:
        spec = command.schedule.model_dump(exclude_none=True)
        schedule = await service.create_user_agent_task_schedule({**spec, "schedule_id": schedule_id})
    elif command.action == "update" and command.patch:
        schedule = await service.update_user_schedule(schedule_id, command.patch.model_dump(exclude_none=True))
    else:
        raise ValueError("Missing schedule command.")
    response: dict[str, Any] = {"schedule": schedule if include_content else _status_only(schedule)}
    if command.action in {"add", "update"}:
        response["readback_verified"] = True
    return ToolResult(success=True, data=response)


def schedule_service(
    scope: InvocationScope, host: ToolExecutionContext, parameters: dict[str, Any],
) -> CapabilityServices:
    scheduler = active_scheduler()
    user, session = host.caller_user_id, host.caller_session_id
    workspace_raw = str(host.workspace or "").strip()
    if not (scheduler and host.execution_preset == "chat" and user and session):
        return CapabilityServices()
    command = parse_command(parameters)
    workspace = Path(workspace_raw).expanduser() if workspace_raw else None

    async def manage() -> ToolResult:
        try:
            resolved_workspace = (
                str(await asyncio.to_thread(workspace.resolve)) if workspace is not None else None
            )
            actor = ScheduleActorContext(
                agent_id=host.agent_id, user_id=user, session_id=session,
                workspace_path=resolved_workspace,
            )
            if active_scheduler() is not scheduler:
                raise SchedulePermissionError("The scheduler changed before dispatch.")
            return await _operate(
                ScheduleManagementService(scheduler, actor), command, include_content=host.allow_memory_lookup,
            )
        except SchedulePermissionError as exc:
            return ToolResult(success=False, error=str(exc), error_code=ToolErrorCode.PERMISSION_DENIED.value)
        except ScheduleReadbackError as exc:
            return ToolResult(
                success=False, operation_status="uncertain", error=str(exc), error_code="TOOL_EFFECT_UNCERTAIN",
            )
        except ScheduleConflictError as exc:
            return ToolResult(
                success=False, error=str(exc), error_code="SCHEDULE_CONFLICT", metadata={"effect_state": "none"},
            )
        except ValueError as exc:
            return ToolResult(success=False, error=str(exc), error_code=ToolErrorCode.INVALID_PARAMETERS.value)

    return CapabilityServices(manage_schedule=scope.once(manage))
