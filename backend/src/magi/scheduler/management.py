"""Management helpers for user-created scheduler definitions."""

from __future__ import annotations

import asyncio
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from magi.core.tool_scope import requires_scheduled_workspace, scheduled_reads

from .contracts import (
    ScheduleDefinition,
    ScheduledTargetState,
    ScheduledTargetType,
    TriggerDefinition,
    TriggerType,
)
from .repository import ScheduleRepository
from .service import SchedulerService

USER_SCHEDULE_OWNER_KIND = "agent_created"
USER_AGENT_TARGET_KIND = "agent_task"
SCOPE_FIELDS = frozenset({
    "user_id", "session_id", "workspace_path", "created_by_agent", "owner_kind", "allow_memory_lookup",
})
MIN_INTERVAL_SECONDS = 60.0
MAX_PROMPT_LENGTH = 16000


class ScheduleManagementError(ValueError):
    """Raised when a user schedule request is invalid."""


class SchedulePermissionError(PermissionError):
    """Raised when a request tries to mutate a non-user schedule."""


def is_valid_scheduled_workspace(workspace_path: str) -> bool:
    """Return whether a canonical scheduled workspace directory exists unchanged."""
    normalized = str(workspace_path or "").strip()
    if not normalized:
        return False
    root = Path(normalized)
    try:
        return root.is_dir() and str(root.resolve()) == str(root)
    except OSError:
        return False


@dataclass(frozen=True, slots=True)
class ScheduleActorContext:
    """Actor metadata copied into agent-created schedules."""

    agent_id: str
    user_id: str
    session_id: str
    workspace_path: str | None = None

    def __post_init__(self) -> None:
        if not self.user_id or not self.session_id:
            raise SchedulePermissionError("A foreground conversation is required")
        if self.workspace_path is not None and not self.workspace_path.strip():
            raise SchedulePermissionError("Workspace path must be non-empty when present")

    @classmethod
    def origin(cls, schedule: ScheduleDefinition) -> ScheduleActorContext | None:
        """Only the host can attach a conversation to a scheduled execution."""
        metadata = schedule.metadata
        if SCOPE_FIELDS.intersection(schedule.target_payload):
            raise SchedulePermissionError("Execution scope is not a target parameter")
        if not SCOPE_FIELDS.intersection(metadata):
            return None
        raw_workspace = metadata.get("workspace_path")
        if raw_workspace is not None and (not isinstance(raw_workspace, str) or not raw_workspace.strip()):
            raise SchedulePermissionError("A valid schedule origin is required")
        if (
            schedule.target_type is not ScheduledTargetType.USER_AGENT_TASK
            or schedule.schedule_id != schedule.target_key
            or metadata.get("owner_kind") != USER_SCHEDULE_OWNER_KIND
            or not all(isinstance(metadata.get(key), str) and metadata[key].strip()
                       for key in ("user_id", "session_id", "created_by_agent"))
        ):
            raise SchedulePermissionError("A valid schedule origin is required")
        return cls(
            agent_id=metadata["created_by_agent"], user_id=metadata["user_id"],
            session_id=metadata["session_id"], workspace_path=raw_workspace,
        )

    def owns(self, schedule: ScheduleDefinition) -> bool:
        if schedule.target_type is not ScheduledTargetType.USER_AGENT_TASK:
            return False
        try:
            origin = self.origin(schedule)
        except SchedulePermissionError:
            return False
        return bool(
            origin and origin.user_id == self.user_id and origin.session_id == self.session_id
            and origin.workspace_path == self.workspace_path
        )


def _string_value(value: Any, default: str = "") -> str:
    if value is None:
        return default
    text = str(value).strip()
    return text if text else default


def _finite_float(value: Any, *, field_name: str) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ScheduleManagementError(f"{field_name} must be a finite number") from exc
    if not number == number or number in (float("inf"), float("-inf")):
        raise ScheduleManagementError(f"{field_name} must be a finite number")
    return number


class AgentTaskTarget(BaseModel):
    """The same editable payload is checked before saving and before dispatch."""

    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    kind: Literal["agent_task"] = "agent_task"
    prompt: str = Field(min_length=1, max_length=MAX_PROMPT_LENGTH)
    title: str | None = None
    selected_tools: list[str] = Field(default_factory=list)
    timeout_seconds: int | None = Field(default=None, gt=0)
    max_iterations: int | None = Field(default=None, gt=0)

    @field_validator("selected_tools")
    @classmethod
    def unattended_reads(cls, names: list[str]) -> list[str]:
        return scheduled_reads(names)

    @classmethod
    def parse(cls, payload: dict[str, Any]) -> AgentTaskTarget:
        try:
            return cls.model_validate(payload)
        except ValidationError as exc:
            raise ScheduleManagementError(
                "Use a valid agent task prompt, unattended reads, declared fields, and positive integer limits"
            ) from exc


def _parse_run_at(value: Any) -> float:
    if type(value) in {int, float}:
        return _finite_float(value, field_name="run_at")
    text = _string_value(value)
    if not text:
        raise ScheduleManagementError("run_at is required for once schedules")
    normalized = text[:-1] + "+00:00" if text.endswith("Z") else text
    try:
        dt = datetime.fromisoformat(normalized)
    except ValueError as exc:
        raise ScheduleManagementError("run_at must be a Unix timestamp or ISO-8601 datetime") from exc
    if dt.utcoffset() is None:
        raise ScheduleManagementError("ISO-8601 times must include a timezone offset")
    return dt.timestamp()


def _cron_config_from_expression(expr: str, timezone_name: str | None = None) -> dict[str, Any]:
    parts = [part for part in expr.split() if part]
    if len(parts) == 5:
        minute, hour, day, month, day_of_week = parts
        config: dict[str, Any] = {
            "minute": minute,
            "hour": hour,
            "day": day,
            "month": month,
            "day_of_week": day_of_week,
        }
    elif len(parts) == 6:
        second, minute, hour, day, month, day_of_week = parts
        config = {
            "second": second,
            "minute": minute,
            "hour": hour,
            "day": day,
            "month": month,
            "day_of_week": day_of_week,
        }
    else:
        raise ScheduleManagementError("cron expression must have 5 or 6 fields")
    if timezone_name:
        config["timezone"] = timezone_name
    return config


def _normalize_trigger(raw: dict[str, Any]) -> TriggerDefinition:
    trigger = raw.get("trigger") or {}
    try:
        kind = TriggerType(trigger.get("trigger_type"))
    except ValueError as exc:
        raise ScheduleManagementError("trigger_type must be once, interval or cron") from exc
    config = trigger.get("config") or {}
    if kind is TriggerType.ONCE and set(config) == {"run_at"}:
        return TriggerDefinition(kind, {"run_at": _parse_run_at(config["run_at"])})
    if kind is TriggerType.INTERVAL and set(config) == {"seconds"}:
        seconds = _finite_float(config["seconds"], field_name="seconds")
        if seconds < MIN_INTERVAL_SECONDS:
            raise ScheduleManagementError(f"interval schedules must be at least {int(MIN_INTERVAL_SECONDS)} seconds")
        return TriggerDefinition(kind, {"seconds": seconds})
    if kind is TriggerType.CRON and set(config) == {"expr", "timezone"}:
        zone = _string_value(config["timezone"])
        if zone:
            return TriggerDefinition(kind, _cron_config_from_expression(_string_value(config["expr"]), zone))
    raise ScheduleManagementError("Invalid configuration for the selected trigger")


def _normalize_target(
    raw: dict[str, Any], existing: dict[str, Any] | None = None,
) -> dict[str, Any]:
    target = raw.get("target") or {}
    if set(raw) - {"schedule_id", "title", "trigger", "target", "enabled"} or set(target) - {
        "prompt", "kind", "selected_tools", "timeout_seconds", "max_iterations",
    }:
        raise SchedulePermissionError("Only declared schedule fields can be modified")
    merged = {**(existing or {}), **target}
    if "title" in raw:
        merged["title"] = raw["title"]
    return AgentTaskTarget.parse(merged).model_dump()


def serialize_schedule(schedule: ScheduleDefinition, state: ScheduledTargetState | None = None) -> dict[str, Any]:
    metadata = dict(schedule.metadata or {})
    return {
        "schedule_id": schedule.schedule_id,
        "target_type": schedule.target_type.value,
        "target_key": schedule.target_key,
        "trigger": {
            "trigger_type": schedule.trigger.trigger_type.value,
            "config": dict(schedule.trigger.config),
        },
        "target_payload": dict(schedule.target_payload or {}),
        "enabled": schedule.enabled,
        "metadata": metadata,
        "job_id": schedule.job_id,
        "owner_kind": USER_SCHEDULE_OWNER_KIND,
        "target_state": {
            "target_type": state.target_type.value,
            "target_key": state.target_key,
            "running": state.running,
            "last_run_at": state.last_run_at,
            "last_success_at": state.last_success_at,
            "last_error": state.last_error,
            "last_cursor": state.last_cursor,
            "watermark_ts": state.watermark_ts,
            "next_run_at": state.next_run_at,
            "scheduler_job_id": state.scheduler_job_id,
            "updated_at": state.updated_at,
            "stats": state.stats,
        } if state is not None else None,
    }


class ScheduleManagementService:
    """Create and mutate user-owned schedule definitions."""

    def __init__(self, scheduler_service: SchedulerService, actor: ScheduleActorContext) -> None:
        self._scheduler = scheduler_service
        self._actor = actor

    @property
    def repository(self) -> ScheduleRepository:
        return self._scheduler.repository

    async def _owned(self, schedule_id: str) -> ScheduleDefinition:
        await self.repository.initialize()
        schedule = await self.repository.get_schedule(schedule_id)
        if not schedule or not self._actor.owns(schedule):
            raise SchedulePermissionError("Schedule unavailable to this conversation")
        return schedule

    async def _visible(self, include_disabled: bool) -> list[ScheduleDefinition]:
        await self.repository.initialize()
        schedules = await self.repository.list_schedules(enabled_only=not include_disabled)
        return [schedule for schedule in schedules if self._actor.owns(schedule)]

    async def list_schedules(self, *, include_disabled: bool = False) -> list[dict[str, Any]]:
        return [
            serialize_schedule(schedule, await self.repository.get_schedule_runtime_state(schedule))
            for schedule in await self._visible(include_disabled)
        ]

    async def get_schedule(self, schedule_id: str) -> dict[str, Any]:
        schedule = await self._owned(schedule_id)
        return serialize_schedule(schedule, await self.repository.get_schedule_runtime_state(schedule))

    async def _require_valid_workspace(self) -> None:
        if not self._actor.workspace_path or not await asyncio.to_thread(
            is_valid_scheduled_workspace, self._actor.workspace_path
        ):
            raise SchedulePermissionError("A valid existing workspace directory is required")

    async def create_user_agent_task_schedule(self, raw: dict[str, Any]) -> dict[str, Any]:
        actor = self._actor
        title = _string_value(raw.get("title"), "Scheduled agent task")[:120]
        trigger = _normalize_trigger(raw)
        target_payload = _normalize_target({**raw, "title": title})
        if requires_scheduled_workspace(target_payload["selected_tools"]):
            await self._require_valid_workspace()
        schedule_id = _string_value(raw.get("schedule_id")) or f"agent-task:{uuid4().hex[:16]}"
        if not schedule_id.startswith("agent-task:"):
            schedule_id = f"agent-task:{schedule_id}"
        if len(schedule_id) > 300:
            raise ScheduleManagementError("Schedule ID is too long")
        metadata: dict[str, Any] = {
            "owner_kind": USER_SCHEDULE_OWNER_KIND,
            "target_kind": USER_AGENT_TARGET_KIND,
            "display_name": title,
            "created_by_agent": actor.agent_id,
            "user_id": actor.user_id,
            "session_id": actor.session_id,
        }
        if actor.workspace_path is not None:
            metadata["workspace_path"] = actor.workspace_path
        definition = ScheduleDefinition(
            schedule_id=schedule_id,
            target_type=ScheduledTargetType.USER_AGENT_TASK,
            target_key=schedule_id,
            trigger=trigger,
            target_payload=target_payload,
            enabled=bool(raw.get("enabled", True)),
            metadata=metadata,
        )
        saved = await self._scheduler.schedule(definition, create_only=True)
        if not self._actor.owns(saved):
            raise SchedulePermissionError("Schedule unavailable to this conversation")
        # Use get_schedule_runtime_state to populate next_run_at from jobstore (#89).
        state = await self.repository.get_schedule_runtime_state(saved)
        return serialize_schedule(saved, state)

    async def update_user_schedule(self, schedule_id: str, patch: dict[str, Any]) -> dict[str, Any]:
        existing = await self._owned(schedule_id)
        if not patch:
            raise ScheduleManagementError("A non-empty patch is required")
        trigger = _normalize_trigger(patch) if "trigger" in patch else existing.trigger
        target_payload = _normalize_target(patch, existing=existing.target_payload)
        metadata = dict(existing.metadata or {})
        title = _string_value(patch.get("title"))
        if title:
            metadata["display_name"] = title[:120]
            target_payload["title"] = title[:120]
        next_enabled = bool(patch.get("enabled")) if patch.get("enabled") is not None else existing.enabled
        if next_enabled and requires_scheduled_workspace(target_payload["selected_tools"]):
            await self._require_valid_workspace()
        next_schedule = ScheduleDefinition(
            schedule_id=existing.schedule_id,
            target_type=existing.target_type,
            target_key=existing.target_key,
            trigger=trigger,
            target_payload=target_payload,
            enabled=next_enabled,
            metadata=metadata,
            job_id=existing.job_id,
        )
        saved = await self._scheduler.schedule(next_schedule, expected_revision=existing.revision)
        # Use get_schedule_runtime_state to populate next_run_at from jobstore (#89).
        state = await self.repository.get_schedule_runtime_state(saved)
        return serialize_schedule(saved, state)

    async def remove_user_schedule(self, schedule_id: str) -> dict[str, Any]:
        existing = await self._owned(schedule_id)
        await self._scheduler.unschedule(schedule_id, expected_revision=existing.revision)
        return {"removed": True, "schedule_id": schedule_id}

    async def run_user_schedule(self, schedule_id: str) -> dict[str, Any]:
        existing = await self._owned(schedule_id)
        target = AgentTaskTarget.parse(existing.target_payload)
        if requires_scheduled_workspace(target.selected_tools):
            await self._require_valid_workspace()
        result = await self._scheduler.execute_schedule(
            schedule_id, manual=True, expected_revision=existing.revision,
        )
        return {"schedule_id": schedule_id, "result": asdict(result)}

    async def list_activity(self, *, schedule_id: str | None = None, limit: int = 20) -> dict[str, Any]:
        allowed = [await self._owned(schedule_id)] if schedule_id else await self._visible(include_disabled=True)
        return {"executions": await self.repository.list_executions(
            schedule_id=schedule_id, limit=max(1, min(int(limit), 100)),
            allowed_agent_schedules=[schedule.schedule_id for schedule in allowed],
        )}
