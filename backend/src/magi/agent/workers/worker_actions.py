"""Public action dispatch for child runs."""

from __future__ import annotations

from typing import Any, Protocol, cast

from pydantic import ValidationError

from ...tools.schema import ToolErrorCode, ToolExecutionContext, ToolResult
from ..execution.task_budget import TaskBudgetExceeded
from .worker_launch_options import LaunchGroup, LaunchWorker, ManageWorkers, parse_worker_request, request_error


class _WorkerActionHostProtocol(Protocol):
    async def _manage_workers(
        self, action: str, worker_ids: list[str], context: ToolExecutionContext,
        *, single: bool, timeout_seconds: int,
    ) -> ToolResult: ...

    async def _launch_workers_batch(self, options: LaunchGroup, context: ToolExecutionContext) -> ToolResult: ...

    async def _launch_worker(self, request: LaunchWorker, context: ToolExecutionContext) -> ToolResult: ...


class WorkerActionMixin:
    """Bind the final request at the execution boundary before reserving resources."""

    async def execute(self, parameters: dict[str, Any], context: ToolExecutionContext) -> ToolResult:
        host = cast(_WorkerActionHostProtocol, self)
        try:
            request = parse_worker_request(parameters)
        except ValidationError as exc:
            return ToolResult(
                success=False, error=request_error(exc), error_code=ToolErrorCode.INVALID_PARAMETERS.value,
            )
        if isinstance(request, ManageWorkers):
            return await host._manage_workers(
                request.action, request.targets(), context, single=request.worker_id is not None,
                timeout_seconds=request.timeout_seconds,
            )
        try:
            if isinstance(request, LaunchGroup):
                return await host._launch_workers_batch(request, context)
            return await host._launch_worker(request, context)
        except TaskBudgetExceeded as exc:
            return ToolResult(
                success=False,
                data={
                    "reason": "task_budget_exceeded",
                    "resource": exc.resource,
                    "limit": exc.limit,
                    "used": exc.used,
                    "requested": exc.requested,
                },
                error=str(exc),
                error_code=ToolErrorCode.POLICY_BLOCKED.value,
            )
