"""Manage agent tasks in the caller's current conversation."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from magi_plugin_sdk.capability_tools import CapabilityContext, CapabilityTool
from magi_plugin_sdk.tools import ToolErrorCode, ToolResult, ToolSchema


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


class ScheduleCommand(_Input):
    action: Literal["list", "get", "add", "update", "remove", "run", "activity"]
    schedule_id: str | None = Field(default=None, min_length=1, max_length=300)
    schedule: _Schedule | None = None
    patch: _Schedule | None = None
    include_disabled: bool = False
    limit: int = Field(default=20, ge=1, le=100)


def parse_command(parameters: dict[str, Any]) -> ScheduleCommand:
    command = ScheduleCommand.model_validate(parameters)
    if command.action in {"get", "update", "remove", "run"} and not (command.schedule_id or "").strip():
        raise ValueError("schedule_id is required")
    if command.action == "add" and not command.schedule:
        raise ValueError("schedule is required")
    if command.action == "update" and not command.patch:
        raise ValueError("patch is required")
    if (command.schedule and command.action != "add") or (command.patch and command.action != "update"):
        raise ValueError("Only add accepts schedule and only update accepts patch")
    return command


class ScheduleTool(CapabilityTool):
    """Expose no system definitions, external actors or user-supplied workspace."""

    def _init_schema(self) -> None:
        self.schema = ToolSchema(
            name="schedule",
            description=(
                "Manage agent schedules in this conversation. Add with schedule.trigger, "
                "schedule.target.prompt and optional schedule.title. Update with patch. No commands, private recall or file changes."
            ),
            category="automation", effect_class="external_write", effect_replay_policy="reconcilable",
            input_schema=ScheduleCommand.model_json_schema(), metadata=self._schema_metadata(),
        )

    @staticmethod
    def _schema_metadata() -> dict[str, Any]:
        return {
            "read_only_actions": ["list", "get", "activity"],
            "task_intents": ["schedule_task", "manage_reminder", "automation"],
            "domains": ["automation", "scheduler"],
            "operations": ["list", "create", "update", "delete", "run"],
            "search_terms": ["定时任务", "周期执行", "重复提醒", "定期运行", "任务调度", "timer", "recurring"],
            "tool_hint": (
                "Use for recurring or automated agent schedules; for simple one-time personal reminders "
                "prefer personal_task_update with remind_at. Do not emulate scheduling with shell sleeps."
            ),
        }

    async def validate_parameters(self, parameters: dict[str, Any]) -> tuple[bool, str | None]:
        try:
            parse_command(parameters)
        except ValidationError as exc:
            issue = exc.errors(include_input=False, include_context=False, include_url=False)[0]
            field = ".".join(map(str, issue["loc"]))
            return False, f"{field}: {issue['msg']}"
        except ValueError as exc:
            return False, str(exc)
        return True, None

    async def perform(self, parameters: dict[str, Any], context: CapabilityContext) -> ToolResult:
        manage = context.services.manage_schedule
        if manage is None:
            return ToolResult(
                success=False, error="A foreground conversation with scheduling is required.",
                error_code=ToolErrorCode.PERMISSION_DENIED.value,
            )
        return await manage()
