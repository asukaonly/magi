"""Validated launch and management requests for the public agent tool."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from ..execution.child_preset import ChildRunPreset
from .worker_state import (
    DEFAULT_WORKER_AWAIT_TIMEOUT_SECONDS,
    DEFAULT_WORKER_MAX_ITERATIONS,
    MAX_WORKER_AWAIT_TIMEOUT_SECONDS,
    MAX_WORKER_MAX_ITERATIONS,
)


class _Request(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True, frozen=True)


class _LaunchDefaults(_Request):
    preset: ChildRunPreset = Field(default=ChildRunPreset.DEFAULT, strict=False)
    max_iterations: int = Field(default=DEFAULT_WORKER_MAX_ITERATIONS, ge=1, le=MAX_WORKER_MAX_ITERATIONS)
    inherit_context: bool = False


class WorkerAssignment(_LaunchDefaults):
    description: str = Field(min_length=1)
    prompt: str = Field(min_length=1)


class LaunchWorker(WorkerAssignment):
    action: Literal["launch"] = "launch"
    run_in_background: bool = False


class LaunchGroup(_LaunchDefaults):
    action: Literal["launch"] = "launch"
    run_in_background: bool = False
    parallel: bool = True
    workers: list[WorkerAssignment] = Field(min_length=1)

    def assignments(self) -> list[WorkerAssignment]:
        """Apply group defaults only when the child left a field unspecified."""
        return [
            worker.model_copy(update={
                key: getattr(self, key)
                for key in _LaunchDefaults.model_fields
                if key not in worker.model_fields_set
            })
            for worker in self.workers
        ]


ManagementAction = Literal["status", "await", "cancel"]
_WorkerId = Annotated[str, Field(min_length=1)]


class ManageWorkers(_Request):
    action: ManagementAction
    worker_id: _WorkerId | None = None
    worker_ids: list[_WorkerId] | None = Field(default=None, min_length=1)
    timeout_seconds: int = Field(
        default=DEFAULT_WORKER_AWAIT_TIMEOUT_SECONDS, ge=1, le=MAX_WORKER_AWAIT_TIMEOUT_SECONDS,
    )

    @model_validator(mode="after")
    def _require_target(self) -> "ManageWorkers":
        if (self.worker_id is None) == (self.worker_ids is None):
            raise ValueError("Supply either worker_id or worker_ids")
        if self.action != "await" and "timeout_seconds" in self.model_fields_set:
            raise ValueError("Only the await action accepts timeout_seconds")
        return self

    def targets(self) -> list[str]:
        if self.worker_id is not None:
            return [self.worker_id]
        return list(dict.fromkeys(self.worker_ids or ()))


def parse_worker_request(parameters: dict[str, Any]) -> LaunchWorker | LaunchGroup | ManageWorkers:
    """Use the same contract during validation and after invocation hooks."""
    if parameters.get("action", "launch") != "launch":
        return ManageWorkers(**parameters)
    if "workers" in parameters:
        return LaunchGroup(**parameters)
    return LaunchWorker(**parameters)


def request_error(exc: ValidationError) -> str:
    """Describe the failed constraint without reflecting assignment text."""
    first = exc.errors(include_input=False, include_context=False, include_url=False)[0]
    field = ".".join(str(item) for item in first["loc"]) or "action"
    return f"Invalid worker request ({field}): {first['msg']}"
