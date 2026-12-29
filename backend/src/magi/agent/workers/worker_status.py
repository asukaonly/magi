"""Worker run status, await, and serialization helpers."""

from __future__ import annotations

import asyncio
import time
from typing import TYPE_CHECKING, Any, Dict, Protocol, cast

from magi_plugin_sdk.tools import ToolErrorCode, ToolResult
from magi.core.tool_context import ToolExecutionContext
from ..background.contracts import BackgroundTask, BackgroundTaskStatus
from ..execution.child_preset import child_preset_policy, parse_child_preset
from ..execution.child_result import ForegroundDelivery
from ..execution.tool_metadata import ToolEffectClass
from .worker_state import WorkerRunState

if TYPE_CHECKING:
    from ..background.manager import BackgroundTaskManager


class _WorkerStatusHostProtocol(Protocol):
    _lock: asyncio.Lock
    _runs: Dict[str, WorkerRunState]
    _background_task_manager: BackgroundTaskManager | None


def foreground_delivery(result: ToolResult, runs: list[WorkerRunState]) -> ToolResult:
    """Hand off observed reads once, only for a successful, wholly read-only group."""
    reads = tuple(read for run in runs for read in run.observed_reads)
    for run in runs:
        run.observed_reads = ()
    if not result.success:
        # A partial report is independent of the changes made by the child.
        if not runs:
            return result.model_copy(update={"operation_status": "uncertain"})
        committed = False
        for run in runs:
            if (run.ownership != "parent" or run.status not in {"completed", "partial", "failed", "cancelled"}
                    or run.settled_effects is None or run.settled_effects.uncertain):
                return result.model_copy(update={"operation_status": "uncertain"})
            committed |= bool(run.settled_effects.applied)
        return result.model_copy(update={
            "metadata": {**result.metadata, "effect_state": "committed" if committed else "none"},
        })
    if not reads or any(
        run.status != "completed" or run.ownership != "parent"
        or child_preset_policy(run.preset).allowed_effects != {ToolEffectClass.READ_ONLY}
        for run in runs
    ):
        return result
    return ForegroundDelivery.completed(result.data, reads)


class WorkerStatusMixin:
    """Resolve worker status, await running tasks, and serialize run state."""

    async def _manage_workers(
        self, action: str, worker_ids: list[str], context: ToolExecutionContext,
        *, single: bool, timeout_seconds: int,
    ) -> ToolResult:
        async def manage(worker_id: str) -> ToolResult:
            host = cast(_WorkerStatusHostProtocol, self)
            async with host._lock:
                state = host._runs.get(worker_id)
            if state is None:
                return await _manage_background(
                    host._background_task_manager, worker_id, action, context, timeout_seconds,
                )
            if state.ownership != "parent" or not _owns_child(
                context, state.user_id, state.session_id, state.owner_run_id, state.allow_memory_lookup,
            ):
                return _not_found(worker_id)
            task = state.task
            if action == "cancel" and state.status == "running":
                if state.cancel_token is not None:
                    state.cancel_token.cancel("targeted_child_cancel")
                if task is not None and not task.done():
                    _, pending = await asyncio.wait([task], timeout=2.0)
                    if pending:
                        task.cancel()
                        await asyncio.gather(task, return_exceptions=True)
            if action == "await" and task is not None and not task.done():
                await asyncio.wait([task], timeout=timeout_seconds)
            await self._refresh_run_state(state)
            data = self._serialize_run_state(state)
            return _await_result(data) if action == "await" else ToolResult(success=True, data=data)

        results = await asyncio.gather(*(manage(worker_id) for worker_id in worker_ids))
        if context.before_dispatch is not None:
            await context.before_dispatch()
        if single:
            return results[0]
        missing = [
            key for key, result in zip(worker_ids, results, strict=True)
            if result.error_code == ToolErrorCode.TOOL_NOT_FOUND.value
        ]
        children = [result.data for result in results if isinstance(result.data, dict)]
        failure = next((result for result in results if not result.success), None)
        return ToolResult(
            success=failure is None,
            data={
                "children": children, "worker_count": len(children), "worker_ids": worker_ids,
                "missing_worker_ids": missing,
            },
            error=failure.error if failure else None,
            error_code=failure.error_code if failure else None,
        )

    async def _refresh_run_state(self, run_state: WorkerRunState) -> None:
        task = run_state.task
        if not task or not task.done():
            return
        if run_state.status != "running":
            return
        if task.cancelled():
            _mark_cancelled_run_state(run_state)
            return
        try:
            task.result()
        except asyncio.CancelledError:
            _mark_cancelled_run_state(run_state)
        except Exception as exc:
            run_state.status = "failed"
            run_state.error = str(exc)
            run_state.updated_at = time.time()
            run_state.completed_at = run_state.updated_at

    def _build_run_result(self, run_state: WorkerRunState) -> ToolResult:
        data = self._serialize_run_state(run_state)
        return foreground_delivery(_await_result(data), [run_state])

    def _serialize_run_state(self, run_state: WorkerRunState) -> Dict[str, Any]:
        return {
            "worker_id": run_state.worker_id,
            "child_run_id": run_state.child_run_id,
            "status": run_state.status,
            "preset": run_state.preset.value,
            "parent_run_id": run_state.parent_run_id,
            "ownership": run_state.ownership,
            "description": run_state.description,
            "turn_id": run_state.turn_id,
            "parent_task_agent_type": run_state.parent_task_agent_type,
            "parent_task_agent_id": run_state.parent_task_agent_id,
            "target_task_agent_type": run_state.target_task_agent_type,
            "target_task_agent_id": run_state.target_task_agent_id,
            "created_at": run_state.created_at,
            "updated_at": run_state.updated_at,
            "completed_at": run_state.completed_at,
            "result": run_state.result,
            "result_preview": run_state.result_preview,
            "error": run_state.error,
            "failure_reason": run_state.failure_reason,
            "evidence": _child_evidence(run_state),
        }

    def _trim_history(self, max_runs: int) -> None:
        host = cast(_WorkerStatusHostProtocol, self)
        if len(host._runs) <= max_runs:
            return
        sorted_runs = sorted(host._runs.values(), key=lambda item: item.created_at)
        to_remove = len(sorted_runs) - max_runs
        for run_state in sorted_runs[:to_remove]:
            if run_state.status == "running":
                continue
            host._runs.pop(run_state.worker_id, None)

    def _compact_value(self, value: Any, limit: int = 500) -> str:
        text = str(value)
        if len(text) <= limit:
            return text
        return text[:limit] + "...(truncated)"


def _mark_cancelled_run_state(run_state: WorkerRunState) -> None:
    run_state.status = "cancelled"
    run_state.error = "Worker cancelled"
    run_state.failure_reason = "CANCELLED"
    run_state.updated_at = time.time()
    run_state.completed_at = run_state.updated_at


def _owns_child(
    context: ToolExecutionContext, user_id: str, session_id: str, parent_run_id: str | None,
    allow_memory_lookup: bool,
) -> bool:
    """A child handle conveys identity only. Authority stays with the live parent."""
    env = context.env_vars
    return bool(
        user_id and session_id and parent_run_id
        and env.get("user_id") == user_id
        and env.get("session_id") == session_id
        and env.get("run_id") == parent_run_id
        and (context.allow_memory_lookup or not allow_memory_lookup)
    )


def _not_found(worker_id: str) -> ToolResult:
    return ToolResult(
        success=False, error=f"Child run not found: {worker_id}",
        error_code=ToolErrorCode.TOOL_NOT_FOUND.value,
    )


def _await_result(data: dict[str, Any]) -> ToolResult:
    status = data["status"]
    if status == "completed":
        return ToolResult(success=True, data=data)
    if status in {"pending", "running", "cancelling"}:
        code, detail = ToolErrorCode.TIMEOUT, "Child is still active. Await the same ID again."
    elif status == "suspended_waiting_user":
        code, detail = ToolErrorCode.POLICY_BLOCKED, "Child requires user input."
    elif status == "cancelled":
        code, detail = ToolErrorCode.CANCELLED, "Child run cancelled."
    elif status == "partial":
        code, detail = ToolErrorCode.EXECUTION_ERROR, "Partial child result. Review gaps before continuing."
    else:
        code, detail = ToolErrorCode.EXECUTION_ERROR, data.get("error") or "Child run failed."
    return ToolResult(success=False, data=data, error=detail, error_code=code.value)


def _child_evidence(run_state: WorkerRunState) -> dict[str, Any] | None:
    if run_state.status not in {"completed", "partial", "failed", "cancelled"}:
        return None
    return {
        "kind": "child_run",
        "evidence_id": f"child:{run_state.child_run_id}",
        "child_run_id": run_state.child_run_id,
        "status": run_state.status,
        "preset": run_state.preset.value,
        "result": run_state.result,
        "failure_reason": run_state.failure_reason,
    }


async def _manage_background(
    manager: BackgroundTaskManager | None, worker_id: str, action: str,
    context: ToolExecutionContext, timeout_seconds: int,
) -> ToolResult:
    if manager is None:
        return _not_found(worker_id)
    task = await manager.get_task(worker_id)
    if task is None:
        return _not_found(worker_id)
    spec = task.spec
    if (
        not spec.execution_preset.startswith("child_")
        or parse_child_preset(spec.execution_preset.removeprefix("child_")) is None
        or not _owns_child(context, spec.user_id, spec.session_id, spec.parent_run_id, spec.allow_memory_lookup)
        or (spec.requires_authorization and context.before_dispatch is None)
    ):
        return _not_found(worker_id)
    if action == "cancel" and not task.status.is_terminal:
        if context.before_dispatch is not None:
            await context.before_dispatch()
        await manager.cancel(worker_id, reason="targeted_child_cancel")
        task = await manager.get_task(worker_id)
    elif action == "await":
        task = await manager.await_terminal(
            worker_id, timeout_seconds=timeout_seconds, return_on_input=True,
        )
    if task is None:
        return _not_found(worker_id)
    data = _serialize_background_child(task)
    return _await_result(data) if action == "await" else ToolResult(success=True, data=data)


def _serialize_background_child(task: BackgroundTask) -> dict[str, Any]:
    status = "completed" if task.status is BackgroundTaskStatus.SUCCEEDED else task.status.value
    preset = task.spec.execution_preset.removeprefix("child_")
    evidence = None
    if task.status.is_terminal:
        evidence = {
            "kind": "child_run",
            "evidence_id": f"child:{task.task_id}",
            "child_run_id": task.task_id,
            "status": status,
            "preset": preset,
            "result": task.result_payload,
            "failure_reason": task.error or task.cancel_reason,
        }
    return {
        "worker_id": task.task_id,
        "child_run_id": task.task_id,
        "status": status,
        "preset": preset,
        "parent_run_id": task.spec.parent_run_id,
        "ownership": "background",
        "description": task.spec.title,
        "created_at": task.created_at,
        "updated_at": task.updated_at,
        "completed_at": task.finished_at,
        "result": task.result_payload if task.status.is_terminal else None,
        "result_preview": task.summary,
        "error": task.error,
        "failure_reason": task.error or task.cancel_reason,
        "retry_count": task.attempt_index,
        "evidence": evidence,
    }
