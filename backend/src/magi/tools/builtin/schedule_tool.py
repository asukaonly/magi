"""Manage agent tasks in the caller's current conversation."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from magi.core.tool_scope import run_allows_tool
from magi.scheduler.contracts import ScheduleConflictError
from magi.scheduler.management import (
    ScheduleActorContext,
    ScheduleManagementError,
    ScheduleManagementService,
    SchedulePermissionError,
)
from magi.scheduler.provider import require_scheduler_service
from ..schema import Tool, ToolErrorCode, ToolExecutionContext, ToolResult, ToolSchema


class _Input(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class _Trigger(_Input):
    trigger_type: Literal["once", "interval", "cron"]
    config: dict[str, Any] = Field(description=(
        "once: run_at (Unix seconds or ISO with offset). interval: seconds >= 60. "
        "cron: expr (5 or 6 fields), timezone (IANA)."
    ))


class _Target(_Input):
    kind: Literal["agent_task"] = "agent_task"
    prompt: str | None = Field(default=None, max_length=16000)
    selected_tools: list[str] | None = Field(default=None, description="Unattended reads only. No private recall.")
    max_iterations: int | None = Field(default=None, gt=0)
    timeout_seconds: int | None = Field(default=None, gt=0)


class _Schedule(_Input):
    trigger: _Trigger | None = None
    target: _Target | None = None
    title: str | None = None
    enabled: bool | None = None


class _Command(_Input):
    action: Literal["list", "get", "add", "update", "remove", "run", "activity"]
    schedule_id: str | None = Field(default=None, min_length=1, max_length=300)
    schedule: _Schedule | None = None
    patch: _Schedule | None = None
    include_disabled: bool = False
    limit: int = Field(default=20, ge=1, le=100)


def _command(parameters: dict[str, Any]) -> _Command:
    command = _Command.model_validate(parameters)
    if command.action in {"get", "update", "remove", "run"} and not (command.schedule_id or "").strip():
        raise ScheduleManagementError("schedule_id is required")
    if command.action == "add" and not command.schedule:
        raise ScheduleManagementError("schedule is required")
    if command.action == "update" and not command.patch:
        raise ScheduleManagementError("patch is required")
    if (command.schedule and command.action != "add") or (command.patch and command.action != "update"):
        raise ScheduleManagementError("Only add accepts schedule and only update accepts patch")
    spec = command.schedule or command.patch
    if spec and spec.target and spec.target.selected_tools is not None:
        if any(not run_allows_tool("scheduled", name, memory=False) for name in spec.target.selected_tools):
            raise SchedulePermissionError("Scheduled tasks only support unattended reads without private recall")
    return command


class ScheduleTool(Tool):
    """Expose no system definitions, external actors or user-supplied workspace."""

    def _init_schema(self) -> None:
        self.schema = ToolSchema(
            name="schedule",
            description=(
                "Manage agent schedules in this conversation. Add requires schedule.trigger and "
                "schedule.target.prompt. Update uses patch. No commands, private recall or file changes."
            ),
            category="automation", effect_class="external_write", effect_replay_policy="reconcilable",
            input_schema=_Command.model_json_schema(), metadata=self._schema_metadata(),
        )

    @staticmethod
    def _schema_metadata() -> dict[str, Any]:
        return {
            "read_only_actions": ["list", "get", "activity"],
            "task_intents": ["schedule_task", "manage_reminder", "automation"],
            "domains": ["automation", "scheduler"],
            "operations": ["list", "create", "update", "delete", "run"],
            "search_terms": ["定时任务", "周期执行", "重复提醒", "定期运行", "任务调度", "timer", "recurring"],
            "tool_hint": "Use for reminders and recurring agent tasks; do not emulate scheduling with shell sleeps.",
        }

    async def validate_parameters(self, parameters: dict[str, Any]) -> tuple[bool, str | None]:
        try:
            _command(parameters)
        except ValidationError:
            return False, "Use the declared schedule fields and types"
        except (ScheduleManagementError, SchedulePermissionError) as exc:
            return False, str(exc)
        return True, None

    async def execute(self, parameters: dict[str, Any], context: ToolExecutionContext) -> ToolResult:
        try:
            if context.execution_preset != "chat" or not context.workspace:
                raise SchedulePermissionError("A foreground conversation is required")
            command = _command(parameters)
            actor = ScheduleActorContext(
                agent_id=context.agent_id, user_id=context.caller_user_id, session_id=context.caller_session_id,
                workspace_path=str(await asyncio.to_thread(Path(context.workspace).resolve)),
            )
            service = ScheduleManagementService(require_scheduler_service(), actor)
            schedule_id = (command.schedule_id or "").strip()
            if command.action == "list":
                schedules = await service.list_schedules(include_disabled=command.include_disabled)
                return ToolResult(success=True, data={"schedules": schedules})
            if command.action == "activity":
                data = await service.list_activity(schedule_id=schedule_id or None, limit=command.limit)
                return ToolResult(success=True, data=data)
            if command.action == "get":
                return ToolResult(success=True, data={"schedule": await service.get_schedule(schedule_id)})
            if command.action == "add" and command.schedule:
                spec = command.schedule.model_dump(exclude_none=True)
                schedule = await service.create_user_agent_task_schedule({**spec, "schedule_id": schedule_id})
                return ToolResult(success=True, data={"schedule": schedule})
            if command.action == "update" and command.patch:
                schedule = await service.update_user_schedule(schedule_id, command.patch.model_dump(exclude_none=True))
                return ToolResult(success=True, data={"schedule": schedule})
            if command.action == "remove":
                return ToolResult(success=True, data=await service.remove_user_schedule(schedule_id))
            if command.action == "run":
                data = await service.run_user_schedule(schedule_id)
                if not data["result"]["success"]:
                    return ToolResult(
                        success=False, data=data, error=data["result"]["message"] or "Schedule execution failed",
                        error_code="SCHEDULE_NOT_RUN",
                    )
                return ToolResult(success=True, data=data)
            raise ScheduleManagementError("Missing schedule command")
        except SchedulePermissionError as exc:
            return ToolResult(success=False, error=str(exc), error_code=ToolErrorCode.PERMISSION_DENIED.value)
        except ScheduleConflictError as exc:
            return ToolResult(success=False, error=str(exc), error_code="SCHEDULE_CONFLICT",
                              metadata={"effect_state": "none"})
        except ValidationError:
            return ToolResult(success=False, error="Use the declared schedule fields and types",
                              error_code=ToolErrorCode.INVALID_PARAMETERS.value)
        except ValueError as exc:
            return ToolResult(success=False, error=str(exc), error_code=ToolErrorCode.INVALID_PARAMETERS.value)

    def is_ready(self) -> bool:
        try:
            require_scheduler_service()
        except RuntimeError:
            return False
        return True
