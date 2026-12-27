"""The authenticated task view excludes the inputs required for recovery."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

from .contracts import BackgroundTask, BackgroundTaskEvent, BackgroundTaskStatus, BackgroundTaskTriggerSource

TaskProblem = Literal["timeout", "backend_restart", "uncertain", "failed"]
TaskCancellation = Literal["authorization_expired", "background_disabled", "cancelled"]


def display_goal(task: BackgroundTask) -> str:
    """An assembled batch, child or skill prompt is not a user-facing goal."""
    spec = task.spec
    if spec.requires_authorization or spec.execution_preset != "background":
        return ""
    return spec.goal


def task_problem(task: BackgroundTask) -> TaskProblem | None:
    if task.status != BackgroundTaskStatus.FAILED:
        return None
    if task.error in {"timeout", "WORKER_TIMEOUT"}:
        return "timeout"
    if task.error == "backend_restart":
        return "backend_restart"
    if task.needs_reconciliation:
        return "uncertain"
    return "failed"


def task_cancellation(task: BackgroundTask) -> TaskCancellation | None:
    if task.status not in {BackgroundTaskStatus.CANCELLED, BackgroundTaskStatus.CANCELLING}:
        return None
    if task.cancel_reason == "authorization_expired":
        return "authorization_expired"
    if task.cancel_reason == "background_disabled":
        return "background_disabled"
    return "cancelled"


class BackgroundTaskDetails(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: str
    session_id: str
    origin_turn_id: str
    title: str
    goal: str
    selected_tools: list[str]
    trigger_source: BackgroundTaskTriggerSource
    priority: int
    max_iterations: int | None
    timeout_seconds: int | None


class BackgroundExecutionCounts(BaseModel):
    model_config = ConfigDict(extra="forbid")

    iterations: int | None
    tool_failures: int
    attachments: int

    @classmethod
    def from_result(cls, result: dict[str, Any]) -> BackgroundExecutionCounts | None:
        iterations = result.get("iterations")
        failures = result.get("tool_failures")
        attachments = result.get("attachments")
        if type(iterations) is not int or iterations < 0:
            iterations = None
        failed = len(failures) if isinstance(failures, list) else 0
        attached = len(attachments) if isinstance(attachments, list) else 0
        if iterations is None and not failed and not attached:
            return None
        return cls(iterations=iterations, tool_failures=failed, attachments=attached)


class BackgroundTaskView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    task_id: str
    spec: BackgroundTaskDetails
    status: BackgroundTaskStatus
    attempt_index: int
    can_retry: bool
    summary: str | None
    execution: BackgroundExecutionCounts | None
    error: TaskProblem | None
    cancel_reason: TaskCancellation | None
    created_at: float
    started_at: float | None
    finished_at: float | None
    updated_at: float

    @classmethod
    def from_task(cls, task: BackgroundTask, *, can_retry: bool) -> BackgroundTaskView:
        spec = task.spec
        return cls(
            task_id=task.task_id,
            spec=BackgroundTaskDetails(
                user_id=spec.user_id, session_id=spec.session_id, origin_turn_id=spec.origin_turn_id,
                title=spec.title, goal=display_goal(task), selected_tools=spec.selected_tools,
                trigger_source=spec.trigger_source, priority=int(spec.model_priority), max_iterations=spec.max_iterations,
                timeout_seconds=spec.timeout_seconds,
            ),
            status=task.status, attempt_index=task.attempt_index, can_retry=can_retry,
            summary=task.summary if spec.execution_preset != "batch" else None,
            execution=BackgroundExecutionCounts.from_result(task.result_payload),
            error=task_problem(task), cancel_reason=task_cancellation(task),
            created_at=task.created_at, started_at=task.started_at, finished_at=task.finished_at,
            updated_at=task.updated_at,
        )


class BackgroundTaskEventView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_id: str
    task_id: str
    attempt_index: int
    event_type: str
    from_status: BackgroundTaskStatus | None
    to_status: BackgroundTaskStatus | None
    message: str
    created_at: float

    @classmethod
    def from_event(cls, event: BackgroundTaskEvent) -> BackgroundTaskEventView:
        return cls(
            event_id=event.event_id, task_id=event.task_id, attempt_index=event.attempt_index,
            event_type=event.event_type, from_status=event.from_status, to_status=event.to_status,
            message=event.message if event.event_type == "progress" else "", created_at=event.created_at,
        )
