"""Persist a chat handoff and execute admitted background attempts.

The chat handler owns the user-visible acknowledgement. The launch service
returns the admitted task. The executor restores that task in the shared loop.
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Any, AsyncIterator, Callable

from magi_plugin_sdk.storage_ports.chat import ChatBudgetRepository

from magi.llm.background_budget import attribute_model_work, require_model_capacity
from magi.control.cancel import CancelToken
from ...control.run_control import null_run_control
from ...context.runtime_world_state import build_runtime_world_state
from ..budget_root import TaskBudgetRoot
from ..turn_input import UserTurnInput
from ..execution.child_preset import ChildRunPreset
from ..execution.child_result import child_delivery
from ..execution.checkpoint import AgentRunCheckpoint
from ..execution.function_calling.run_input import AgentRunRequest
from ..execution.reasoning import ReasoningPolicy
from ...skills.allowed_tools_rules import parse_allowed_tools, rules_to_strings
from ..execution.run_plan_port import BoundRunPlanReader
from ..execution.task_budget import (
    UNATTENDED_TASK_MAX_LLM_CALLS,
    TaskExecutionBudgetStore,
    task_execution_budget_scope,
)
from .contracts import (
    BackgroundTask,
    BackgroundTaskSpec,
    BackgroundTaskStatus,
    BackgroundTaskTriggerSource,
)
from .executor import BackgroundTaskRunFn, BackgroundTaskRunResult
from .manager import BackgroundTaskManager

if TYPE_CHECKING:
    from magi_plugin_sdk.run_trigger import RunTrigger

    from ..task_agents.handlers.contracts import PreparedAgentRunRequest

__all__ = [
    "BackgroundLaunchService",
    "build_background_run_fn",
    "build_spec_from_request",
]


def _derive_title(user_message: str) -> str:
    lines = user_message.strip().splitlines()
    text = lines[0].strip() if lines else ""
    if not text:
        return "background task"
    if len(text) <= 80:
        return text
    return text[:77].rstrip() + "..."


def build_spec_from_request(
    request: "PreparedAgentRunRequest",
    *,
    trigger: "RunTrigger",
    checkpoint: AgentRunCheckpoint,
    timeout_seconds: int | None = None,
    max_iterations: int | None = None,
) -> BackgroundTaskSpec:
    """Construct a :class:`BackgroundTaskSpec` from a chat
    :class:`PreparedAgentRunRequest`.

    Chat-derived background work is exclusively a detach handoff. The complete
    unified-loop checkpoint is validated here so retries resume governance state,
    model context, tools, and reasoning policy together.
    """
    context = request.context
    latest_payload = getattr(context, "latest_payload", None)
    turn_id = getattr(latest_payload, "turn_id", None) or ""
    active_run = context.active_run
    if (
        active_run is None or active_run.session_id != context.session_id
        or active_run.run_id != checkpoint.run_id or active_run.run_id != context.session_run_id
        or active_run.revision != context.session_run_revision
        or not turn_id or active_run.root_turn_id != turn_id
    ):
        raise PermissionError("Chat handoff does not match the admitted root run")
    if trigger.requester != context.user_id or trigger != active_run.trigger:
        raise PermissionError("Chat handoff origin changed during execution")
    workspace_path = str(getattr(latest_payload, "workspace_path", "") or "").strip() or None
    user_message = context.latest_user_message or ""
    memory = getattr(getattr(request, "prompt_context", None), "self_memory", None)
    check = getattr(memory, "before_dispatch", None)
    checkpoint.verify_origin(context.user_id, context.session_id, turn_id or None, authorized=check is not None)
    return BackgroundTaskSpec(
        user_id=context.user_id,
        session_id=context.session_id or "",
        origin_turn_id=str(turn_id),
        title=_derive_title(user_message),
        goal=user_message,
        run_id=checkpoint.run_id,
        selected_tools=list(request.capabilities.tools or []),
        skill_preapproval_rules=tuple(
            rules_to_strings(getattr(request, "skill_preapproval_rules", ()))
        ),
        workspace_path=workspace_path,
        trigger_source=BackgroundTaskTriggerSource.from_trigger(trigger),
        trigger=trigger,
        timeout_seconds=timeout_seconds,
        max_iterations=checkpoint.step_limit if max_iterations is None else min(max_iterations, checkpoint.step_limit),
        budget_root=TaskBudgetRoot("chat", turn_id),
        agent_run_checkpoint=checkpoint.to_dict(),
        before_dispatch=check,
        origin_owner_ref=(
            getattr(context, "origin_owner_ref", None)
            if check and trigger.trigger_type == "external_inbound" else None
        ),
        allow_memory_lookup=checkpoint.allow_memory_lookup,
    )


# ---------------------------------------------------------------------
# Launch service
# ---------------------------------------------------------------------


class BackgroundLaunchService:
    """Admit a checkpoint for the exact foreground run and return its durable handle."""

    def __init__(self, manager: BackgroundTaskManager) -> None:
        self._manager = manager

    async def enqueue_from_request(
        self,
        request: "PreparedAgentRunRequest",
        *,
        trigger: "RunTrigger",
        checkpoint: AgentRunCheckpoint,
        cancel_token: CancelToken,
        timeout_seconds: int | None = None,
        max_iterations: int | None = None,
    ) -> BackgroundTask:
        spec = build_spec_from_request(
            request,
            trigger=trigger,
            timeout_seconds=timeout_seconds,
            max_iterations=max_iterations,
            checkpoint=checkpoint,
        )
        return await self._manager.enqueue(spec, cancel_token=cancel_token)


def build_background_run_fn(
    *,
    function_calling_orchestrator: Any,
    chat_task_budget_store: ChatBudgetRepository | None = None,
    background_task_budget_store: TaskExecutionBudgetStore | None = None,
    batch_budget_provider: Callable[[BackgroundTask], TaskExecutionBudgetStore] | None = None,
    run_plan_store: Any,
    execution_agent_id_prefix: str = "background",
    intent_label: str = "background",
) -> BackgroundTaskRunFn:
    """Return a :class:`BackgroundTaskRunFn` bound to ``orchestrator``.

    The closure invokes
    :meth:`FunctionCallingOrchestrator.run` with the
    task's own spec + the provided :class:`CancelToken`, then wraps the
    outcome into :class:`BackgroundTaskRunResult`. Stable prompt rules and
    run-local context remain separate on the task spec; host-owned Runtime
    World State is captured only when an attempt actually starts.

    The ``execution_agent_id`` forwarded to the orchestrator is
    ``f"{execution_agent_id_prefix}:{task.task_id}"`` so runtime-trace
    rows can be filtered back to a single background task per the
    observability requirement in ``docs/dev/background-task-design.md``
    §15.
    """

    async def _run(task: BackgroundTask, cancel_token: CancelToken) -> BackgroundTaskRunResult:
        spec = task.spec
        execution_agent_id = f"{execution_agent_id_prefix}:{task.task_id}"
        checkpoint = (
            AgentRunCheckpoint.from_dict(spec.agent_run_checkpoint)
            if spec.agent_run_checkpoint is not None
            else None
        )
        if checkpoint is not None:
            checkpoint.verify_origin(
                spec.user_id, spec.session_id, spec.origin_turn_id,
                authorized=spec.before_dispatch is not None,
            )
        if spec.unattended_origin:
            await require_model_capacity(attribute_model_work(None))
        async with _background_task_budget_scope(
            task=task,
            chat_store=chat_task_budget_store,
            background_store=background_task_budget_store,
            batch_budget_provider=batch_budget_provider,
        ):
            outcome = await function_calling_orchestrator.run(
                AgentRunRequest.headless(
                    turn=UserTurnInput(
                        text=spec.goal,
                        attachments=[],
                        user_id=spec.user_id,
                        session_id=spec.session_id or None,
                    ),
                    selected_tools=list(spec.selected_tools),
                    system_prompt=spec.system_prompt,
                    user_id=spec.user_id,
                    session_id=spec.session_id or None,
                    run_id=spec.run_id,
                    parent_run_id=spec.parent_run_id,
                    turn_id=spec.origin_turn_id or None,
                    max_iterations=spec.max_iterations,
                    execution_preset=spec.execution_preset or intent_label,
                    execution_agent_id=execution_agent_id,
                    execution_workspace=spec.workspace_path,
                    runtime_world_state=build_runtime_world_state(
                        agent_id=execution_agent_id,
                        agent_type=spec.execution_preset or intent_label,
                        workspace_path=spec.workspace_path,
                    ),
                    working_context=spec.working_context,
                    ephemeral_context=spec.ephemeral_context,
                    before_dispatch=spec.verify_access if spec.requires_authorization or spec.before_dispatch else None,
                    model_audience=spec.model_audience,
                    allow_memory_lookup=spec.allow_memory_lookup,
                    control=_background_run_control(cancel_token),
                    context_sources=spec.context_sources,
                    checkpoint=checkpoint,
                    run_plan_reader=BoundRunPlanReader(
                        store=run_plan_store,
                        session_id=spec.session_id,
                        run_id=spec.run_id,
                    ),
                    reasoning_policy=(
                        ReasoningPolicy.from_dict(spec.reasoning_policy)
                        if spec.reasoning_policy
                        else ReasoningPolicy()
                    ),
                    final_response_json_mode=spec.final_response_json_mode,
                    skill_preapproval_rules=tuple(
                        parse_allowed_tools(spec.skill_preapproval_rules)
                    ),
                )
            )
        summary = (outcome.content or "").strip()
        receipt = outcome.receipt()
        if outcome.status in {"cancelled", "retracted"}:
            task.retain_interrupted_counts(receipt)
            raise asyncio.CancelledError
        if spec.execution_preset.startswith("child_"):
            preset = ChildRunPreset(spec.execution_preset.removeprefix("child_"))
            try:
                child = child_delivery(preset, outcome)
            except ValueError:
                return BackgroundTaskRunResult(
                    status=BackgroundTaskStatus.FAILED, error="INVALID_WORKER_RESULT", result_payload=receipt,
                )
            if child is None:
                return BackgroundTaskRunResult(
                    status=BackgroundTaskStatus.FAILED, error=outcome.rejection_reason, result_payload=receipt,
                )
            return BackgroundTaskRunResult(
                status={
                    "success": BackgroundTaskStatus.SUCCEEDED,
                    "failed": BackgroundTaskStatus.FAILED,
                    "partial": BackgroundTaskStatus.PARTIAL,
                }[child.result_status],
                error=child.failure_reason if child.result_status == "failed" else None,
                summary=child.summary,
                result_payload={**child.to_dict(), **receipt},
            )
        if not (outcome.succeeded or outcome.partially_delivered):
            return BackgroundTaskRunResult(
                status=BackgroundTaskStatus.FAILED, error=outcome.rejection_reason,
                summary=summary or None, result_payload=receipt,
            )
        return BackgroundTaskRunResult(
            status=BackgroundTaskStatus.SUCCEEDED if outcome.succeeded else BackgroundTaskStatus.PARTIAL,
            summary=summary,
            result_payload=outcome.to_dict(),
        )

    return _run


def _background_run_control(cancel_token: CancelToken):
    control = null_run_control()
    control.cancel_token = cancel_token
    return control


@asynccontextmanager
async def _background_task_budget_scope(
    *,
    task: BackgroundTask,
    chat_store: ChatBudgetRepository | None,
    background_store: TaskExecutionBudgetStore | None,
    batch_budget_provider: Callable[[BackgroundTask], TaskExecutionBudgetStore] | None,
) -> AsyncIterator[None]:
    root = task.spec.budget_root
    store: TaskExecutionBudgetStore | None
    if task.spec.execution_preset == "batch":
        if root is not None or batch_budget_provider is None:
            raise PermissionError("Batch execution requires its own manifest budget")
        root = TaskBudgetRoot("background", task.task_id)
        store = batch_budget_provider(task)
    elif root is not None and root.kind == "chat":
        if chat_store is None:
            raise RuntimeError("Chat task budget store is unavailable for background continuation")
        if task.spec.agent_run_checkpoint is not None and not await chat_store.claim_task_continuation(
            root_turn_id=root.key, session_id=task.spec.session_id,
            user_id=task.spec.user_id, run_id=task.spec.run_id,
        ):
            raise PermissionError("Chat continuation is unavailable or already consumed")
        store = chat_store
    else:
        store = background_store
        if root is not None and store is None:
            raise RuntimeError("Parent background task budget store is unavailable")
        if root is None and store is not None:
            root = TaskBudgetRoot("background", task.task_id)
    async with task_execution_budget_scope(
        root=root, branch_id=task.task_id, store=store, max_llm_calls=UNATTENDED_TASK_MAX_LLM_CALLS,
    ):
        yield
