"""Validate and normalize child worker launch options."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List

from ...tools.schema import ToolErrorCode, ToolResult
from .worker_state import (
    DEFAULT_WORKER_MAX_ITERATIONS,
    MAX_WORKER_MAX_ITERATIONS,
)


@dataclass(frozen=True, slots=True)
class _WorkerBatchOptions:
    run_in_background: bool
    parallel: bool
    default_max_iterations: Any


def _validated_batch_workers(parameters: Dict[str, Any]) -> List[Any] | ToolResult:
    workers = parameters.get("workers")
    if isinstance(workers, list) and workers:
        return workers
    return ToolResult(
        success=False,
        error="workers must be a non-empty array",
        error_code=ToolErrorCode.INVALID_PARAMETERS.value,
    )


def _resolve_batch_options(parameters: Dict[str, Any]) -> _WorkerBatchOptions:
    return _WorkerBatchOptions(
        run_in_background=bool(parameters.get("run_in_background", False)),
        parallel=bool(parameters.get("parallel", True)),
        default_max_iterations=parameters.get("max_iterations"),
    )


def _build_batch_worker_params(
    worker: Any,
    parameters: Dict[str, Any],
    options: _WorkerBatchOptions,
) -> Dict[str, Any]:
    worker_params = dict(parameters)
    worker_params.update(worker)
    if isinstance(worker, dict) and "max_iterations" in worker:
        worker_params["max_iterations"] = worker["max_iterations"]
    elif options.default_max_iterations is not None:
        worker_params["max_iterations"] = options.default_max_iterations
    return worker_params


def _resolve_max_iterations(value: Any) -> int | ToolResult:
    if value is None:
        return DEFAULT_WORKER_MAX_ITERATIONS
    if isinstance(value, bool) or not isinstance(value, int):
        return _invalid_start_spec("max_iterations must be an integer")
    if not 1 <= value <= MAX_WORKER_MAX_ITERATIONS:
        return _invalid_start_spec(
            f"max_iterations must be between 1 and {MAX_WORKER_MAX_ITERATIONS}"
        )
    return value


def _resolve_retry_count(value: Any) -> int | ToolResult:
    if value is None:
        return 0
    if isinstance(value, bool) or not isinstance(value, int):
        return _invalid_start_spec("retry_count must be an integer")
    if not 0 <= value <= 3:
        return _invalid_start_spec("retry_count must be between 0 and 3")
    return value


def _invalid_start_spec(message: str) -> ToolResult:
    return ToolResult(
        success=False,
        error=message,
        error_code=ToolErrorCode.INVALID_PARAMETERS.value,
    )
