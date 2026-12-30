"""Function calling orchestrator host class."""

from __future__ import annotations

import logging
from collections.abc import Awaitable
from contextlib import nullcontext
from contextvars import ContextVar
from dataclasses import dataclass, replace
from typing import Any, Callable, Dict, List, Optional, TYPE_CHECKING, cast

from ..instructions import RunInstructions
from ....llm.base import LLMAdapter
from ....llm.streaming_events import stream_scope
from ....llm.provider_bridge import LLMProviderBridge
from ....llm.provider_bridge.cache_policy import split_on_boundary
from ....runtime_trace import RuntimeTraceStore
from ....utils.model_context_messages import (
    build_launch_context_message,
    build_runtime_world_state_message,
    build_working_context_message,
    is_launch_context_message,
    set_runtime_message_provenance,
)
from ...message_utils import append_latest_user_message
from ....llm.window_budget import ContextWindowUsage, build_context_window_budget
from ....llm.model_context import ModelContextProfile, ResolvedModel, unknown_model_context
from ..model_capabilities import ModelCapabilityProfile
from .child_instructions import revise_child_evidence
from .tool_surface import fit_tool_surface
from ..attachment_resolver import AttachmentResolverPort, NullAttachmentResolver
from ...turn_input import UserTurnInput
from magi.control.run_control import (
    DetachSignal,
    RetractSignal,
    RunControl,
    RunInputReader,
    SuspendSignal,
    bind_detach_signal,
    null_run_control,
)
from ..context_compactor import ContextCompactor
from ..checkpoint import AgentRunCheckpoint
from ..tool_invocation_service import ToolInvocationService
from ..task_budget import (
    DEFAULT_TASK_MAX_LLM_CALLS,
    UNATTENDED_TASK_MAX_LLM_CALLS,
    task_execution_budget_scope,
)
from .guardrails import FunctionCallingGuardrailsMixin
from .context_layers import materialize_dynamic_context_layers
from .llm import FunctionCallingLlmMixin
from .loop_runner import FunctionCallingLoopRunner
from .permission import FunctionCallingPermissionMixin
from .postprocessor import FunctionCallingPostprocessor
from .responses import FunctionCallingResponseMixin, build_final_response_messages
from .run_input import AgentRunRequest
from .step_executor import (
    FunctionCallingStepExecutor,
    FunctionCallingStepState,
)
from .tool_expansion import apply_tool_expansion_from_results
from .tool_execution import FunctionCallingToolExecutionMixin
from .tools import build_tools_parameter
from .tracing import FunctionCallingTracingMixin
from .types import ExecutionOutcome, ToolObservation

if TYPE_CHECKING:
    from ....tools.registry import ToolRegistry

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class _RunModelResources:
    adapter: LLMAdapter | None
    context: ModelContextProfile
    bridge: LLMProviderBridge | None
    compactor: ContextCompactor
    before_dispatch: Callable[[], Awaitable[None]] | None = None
    input_queue: RunInputReader | None = None
    model_audience: tuple[str, str] | None = None


class FunctionCallingOrchestrator:
    """
    Function Calling Orchestrator

    Manages tool execution using LLM's native function calling.
    Supports continuous tool calling with multi-turn conversations.
    """

    _RATE_LIMIT_BACKOFF_SECONDS = (1.0, 2.0, 4.0, 8.0)
    _NON_REPLAN_ERROR_CODES = {
        "AUTH_REQUIRED",
        "NO_PROVIDERS_CONFIGURED",
        "PERMISSION_DENIED",
        "POLICY_BLOCKED",
        "PROVIDER_CHALLENGE",
        "PROVIDER_NOT_CONFIGURED",
        "REPEATED_FAILED_TOOL_CALL",
        "ROLE_NOT_ALLOWED",
        "TOOL_EFFECT_ALREADY_COMPLETED",
        "TOOL_EFFECT_IDENTITY_REQUIRED",
        "TOOL_EFFECT_LEDGER_UNAVAILABLE",
        "TOOL_EFFECT_UNCERTAIN",
    }
    _TERMINAL_TOOL_ERROR_CODES = {
        "TOOL_EFFECT_ALREADY_COMPLETED",
        "TOOL_EFFECT_IDENTITY_REQUIRED",
        "TOOL_EFFECT_LEDGER_UNAVAILABLE",
        "TOOL_EFFECT_UNCERTAIN",
    }
    _SUPPRESS_TOOL_AFTER_ERROR_CODES = {
        "NO_PROVIDERS_CONFIGURED",
        "PROVIDER_CHALLENGE",
        "PROVIDER_NOT_CONFIGURED",
        "TOOL_EFFECT_UNCERTAIN",
    }
    _SLOW_SCAN_WARNING_SECONDS = 5.0

    def __init__(
        self,
        tool_registry: "ToolRegistry",
        llm_adapter: Optional[LLMAdapter] = None,
        active_model_provider: Callable[[], ResolvedModel] | None = None,
        skill_runner=None,
        tool_observer: Callable[[ToolObservation], None] | None = None,
        loop_event_callback=None,
        runtime_trace_store: RuntimeTraceStore | None = None,
        scenario_llm_pool=None,
        permission_gateway: Any = None,
        permission_gateway_provider: Callable[[], Any] | None = None,
        attachment_resolver: AttachmentResolverPort | None = None,
    ):
        """
        Initialize the executor.

        Args:
            llm_adapter: LLM adapter.
            tool_registry: Tool registry.
            skill_runner: Optional skill runner for skill-based tools.
            scenario_llm_pool: ScenarioLLMPool for context compaction summariser.
            active_model_provider: Resolves the adapter and limits for this run.
        """
        self._active_model_provider = active_model_provider
        self._scenario_llm_pool = scenario_llm_pool
        self.postprocessor = FunctionCallingPostprocessor()
        self.tool_registry = tool_registry
        self._tool_invocation_service = ToolInvocationService(tool_registry)
        self.skill_runner = skill_runner
        self.tool_observer = tool_observer
        self.loop_event_callback = loop_event_callback
        self.runtime_trace_store = runtime_trace_store
        self.permission_gateway = permission_gateway
        self._permission_gateway_provider = permission_gateway_provider
        # Resolves managed attachment payloads at message-build time. Chat
        # wires a chat-backed resolver; non-chat callers (workers, sub-agents,
        # background tasks) leave this as a null resolver, preserving their
        # current behavior of never touching a chat read service.
        self._attachment_resolver = attachment_resolver or NullAttachmentResolver()
        self._operations = _FunctionCallingOperations(self)
        self.step_executor = FunctionCallingStepExecutor(self)
        self._loop_runner = FunctionCallingLoopRunner(self)
        self._initial_adapter = llm_adapter
        self._model_resources: ContextVar[_RunModelResources | None] = ContextVar(
            "function_calling_model_resources", default=None,
        )

    def _current_model_resources(self) -> _RunModelResources:
        resources = self._model_resources.get()
        if resources is None:
            adapter = self._initial_adapter
            resources = _RunModelResources(
                adapter=adapter, context=unknown_model_context(adapter),
                bridge=LLMProviderBridge(adapter) if adapter else None,
                compactor=self._new_context_compactor(),
            )
            self._model_resources.set(resources)
        return resources

    def _new_context_compactor(
        self, before_dispatch: Callable[[], Awaitable[None]] | None = None,
        control: RunControl | None = None,
    ) -> ContextCompactor:
        return ContextCompactor(
            scenario_llm_pool=self._scenario_llm_pool,
            budget_provider=lambda: build_context_window_budget(self._active_model_context),
            on_event=self.loop_event_callback,
            before_dispatch=before_dispatch, control=control,
        )

    def instruction_current(self) -> bool:
        """Recheck after an approval wait and immediately before dispatch."""
        queue = self._current_model_resources().input_queue
        return queue is None or queue.is_empty()

    @property
    def dispatch_check(self) -> Callable[[], Awaitable[None]] | None:
        return self._current_model_resources().before_dispatch

    @property
    def llm(self) -> LLMAdapter | None:
        return self._current_model_resources().adapter

    @property
    def provider_bridge(self) -> LLMProviderBridge | None:
        return self._current_model_resources().bridge

    @property
    def _active_model_context(self) -> ModelContextProfile:
        return self._current_model_resources().context

    @_active_model_context.setter
    def _active_model_context(self, context: ModelContextProfile) -> None:
        self._model_resources.set(replace(self._current_model_resources(), context=context))

    @property
    def _context_compactor(self) -> ContextCompactor:
        return self._current_model_resources().compactor

    def __getattr__(self, name: str) -> Any:
        operations = self.__dict__.get("_operations")
        if operations is not None:
            try:
                return object.__getattribute__(operations, name)
            except AttributeError:
                pass
        raise AttributeError(f"{type(self).__name__!s} object has no attribute {name!r}")

    def build_step_state(
        self,
        *,
        turn: UserTurnInput,
        system_prompt: str,
        selected_tools: List[str],
        base_revision: int = 0,
        conversation_history: List[Dict[str, Any]] | None = None,
        session_summary: str | None = None,
        session_origin: str | None = None,
        reply_context: Any | None = None,
        allow_attachment_grounding: bool = False,
        runtime_world_state: str = "",
        working_context: str = "",
        ephemeral_context: str | None = None,
        current_turn_in_model_context: bool = False,
        current_turn_id: str | None = None,
    ) -> FunctionCallingStepState:
        """Build the initial loop state for step-wise function calling."""
        self._resolve_llm()
        self._context_compactor.begin_run()
        normalized_selected_tools = list(dict.fromkeys(selected_tools))
        prompt_parts = split_on_boundary(system_prompt)
        if prompt_parts is not None and prompt_parts[1].strip():
            raise ValueError(
                "Stable system prompt must not contain text after the cache boundary"
            )
        effective_system_prompt = system_prompt
        working_context_text = str(working_context or "").strip()
        messages = append_latest_user_message(
            conversation_history,
            turn,
            resolver=self._attachment_resolver,
            history_token_budget=None,
            session_summary=session_summary,
            session_origin=session_origin,
            reply_context=reply_context,
            latest_turn_already_present=current_turn_in_model_context,
        )
        runtime_message = build_runtime_world_state_message(runtime_world_state)
        working_message = build_working_context_message(working_context_text)
        launch_message = build_launch_context_message(ephemeral_context or "")
        context_emission = materialize_dynamic_context_layers(
            messages=messages,
            current_turn_id=current_turn_id,
            current_turn_text=turn.text,
            runtime_message=runtime_message,
            working_message=working_message,
            launch_message=launch_message,
        )
        logger.info(
            "agent_run.context_layers_materialized runtime_state_emitted=%s "
            "working_context_emitted=%s launch_context_emitted=%s "
            "runtime_state_chars=%d working_context_chars=%d current_turn_restored=%s",
            context_emission.runtime_state,
            context_emission.working_context,
            context_emission.launch_context,
            len(str(runtime_world_state or "")),
            len(working_context_text),
            current_turn_in_model_context,
        )
        return FunctionCallingStepState(
            instructions=RunInstructions(turn.text, base_revision),
            messages=messages,
            effective_system_prompt=effective_system_prompt,
            tools=self._build_tools_parameter(normalized_selected_tools),
            selected_tool_names=normalized_selected_tools,
            allow_attachment_grounding=allow_attachment_grounding,
        )

    def _apply_tool_expansion_from_results(
        self,
        *,
        state: FunctionCallingStepState,
        tool_results: list[Any],
    ) -> list[str]:
        return apply_tool_expansion_from_results(
            self,
            state=state,
            tool_results=tool_results,
        )

    def inject_prepared_attachment_grounding_message(
        self,
        *,
        messages: List[Dict[str, Any]],
        attachments: List[Dict[str, Any]],
        user_id: str | None,
        session_id: str | None,
    ) -> List[Dict[str, Any]]:
        if not attachments:
            return messages
        reminder = (
            "These prepared attachments will be sent with your response. "
            "Keep the text reply brief and confirmation-focused unless the user explicitly asks for commentary. "
            "If you mention them, use only details that are directly visible in the attached images "
            "or already confirmed by tool results. Do not guess location, identity, or scene details."
        )
        return cast(
            List[Dict[str, Any]],
            append_latest_user_message(
                messages,
                UserTurnInput(
                    text=reminder,
                    attachments=list(attachments),
                    user_id=user_id,
                    session_id=session_id,
                ),
                resolver=self._attachment_resolver,
                history_token_budget=None,
                history_limit=max(len(messages), 1) + 1,
            ),
        )

    def _resolve_llm(self) -> LLMAdapter:
        if self._active_model_provider is not None:
            resolved = self._active_model_provider()
            current = self._current_model_resources()
            self._model_resources.set(replace(
                current,
                adapter=resolved.adapter,
                context=resolved.context,
                bridge=(
                    current.bridge if resolved.adapter is current.adapter
                    else LLMProviderBridge(resolved.adapter, before_dispatch=current.before_dispatch)
                ),
            ))
        resources = self._current_model_resources()
        identity = resources.context.provider_id, resources.context.model_id
        if resources.model_audience is not None and identity != resources.model_audience:
            raise PermissionError("The selected model is outside the approved audience")
        if self.llm is None or self.provider_bridge is None:
            raise ValueError("FunctionCallingOrchestrator requires an LLM adapter or llm_pool")
        return self.llm

    async def run(self, request: AgentRunRequest) -> ExecutionOutcome:
        """Run one bounded LLM/tool lifecycle through the only engine entry."""
        # A shared adapter can serve several turns concurrently. Bind any
        # authorization check to this run's bridge, including model switches.
        current = self._current_model_resources()
        bridge = current.bridge
        if current.adapter is not None and request.before_dispatch is not current.before_dispatch:
            bridge = LLMProviderBridge(current.adapter, before_dispatch=request.before_dispatch)
        model_token = self._model_resources.set(replace(
            current, compactor=self._new_context_compactor(request.before_dispatch, request.control),
            bridge=bridge, before_dispatch=request.before_dispatch,
            input_queue=request.control.input_queue if request.control else None,
            model_audience=request.model_audience,
        ))
        try:
            root_limit = DEFAULT_TASK_MAX_LLM_CALLS if request.is_root_chat else UNATTENDED_TASK_MAX_LLM_CALLS
            async with (
                task_execution_budget_scope(max_llm_calls=root_limit, branch_id=request.run_id),
                nullcontext() if request.is_root_chat else stream_scope(None),
            ):
                effective = request.control or null_run_control()
                if not request.is_root_chat and effective.detach_signal is not None:
                    effective = replace(effective, detach_signal=None)
                with bind_detach_signal(effective.detach_signal):
                    return await self._loop_runner.run(request, control=effective)
        finally:
            self._model_resources.reset(model_token)

    async def _prepare_context_for_model(
        self,
        state: FunctionCallingStepState,
        *,
        finalizing: bool = False,
    ) -> ExecutionOutcome | None:
        """Compact and re-measure the full prompt before a provider request."""
        usage = self._measure_context_usage(state, finalizing=finalizing)
        if usage.requires_compaction:
            compacted_tool_messages = self._compact_existing_tool_messages(state)
            if compacted_tool_messages:
                self._context_compactor.invalidate_recorded_usage()
                usage = self._measure_context_usage(state, finalizing=finalizing)
                await self._emit_loop_event(
                    {
                        "stage": "tool_message_context_compacted",
                        "iteration": state.iteration,
                        "message_count": compacted_tool_messages,
                        "estimated_tokens": usage.estimated_tokens,
                    }
                )
            if usage.requires_compaction:
                result = await self._context_compactor.compact(
                    state.messages,
                    reserved_input_tokens=self._measure_context_usage(
                        state, finalizing=finalizing, overhead_only=True,
                    ).estimated_tokens,
                    preserve_user_turns=state.iteration == 0,
                    active_instruction_count=state.instructions.count,
                    decision=state.decision("context_compaction"),
                )
                if result.compacted:
                    state.messages[:] = result.messages
                usage = self._measure_context_usage(state, finalizing=finalizing)

        if usage.fits_input_capacity:
            return None

        removed_tools = (
            [] if finalizing else self._drop_lower_priority_optional_tools_until_fit(state)
        )
        if removed_tools:
            usage = self._measure_context_usage(state)
            await self._emit_loop_event(
                {
                    "stage": "tool_context_reduced",
                    "iteration": state.iteration,
                    "removed_tools": removed_tools,
                    "remaining_tool_count": len(state.selected_tool_names),
                    "estimated_tokens": usage.estimated_tokens,
                }
            )
            if usage.fits_input_capacity:
                return None

        logger.warning(
            "[FunctionCalling] Prompt remains over model input capacity after compaction "
            "(estimated=%d capacity=%d iteration=%d)",
            usage.estimated_tokens,
            usage.input_capacity,
            state.iteration,
        )
        await self._emit_loop_event(
            {
                "stage": "context_window_exceeded",
                "iteration": state.iteration,
                "estimated_tokens": usage.estimated_tokens,
                "input_capacity": usage.input_capacity,
            }
        )
        return ExecutionOutcome(
            status="failed",
            content="",
            failure_reason="context_window_exceeded",
            error_text=(
                f"Prompt estimated at {usage.estimated_tokens} tokens exceeds the "
                f"active model input capacity of {usage.input_capacity} tokens."
            ),
            tool_failures=list(state.tool_failures),
            iterations=state.iteration,
        )

    def _measure_context_usage(
        self,
        state: FunctionCallingStepState,
        *,
        finalizing: bool = False,
        overhead_only: bool = False,
    ) -> ContextWindowUsage:
        messages = [] if overhead_only else state.messages
        return self._context_compactor.measure_usage(
            build_final_response_messages(messages) if finalizing else messages,
            include_observed=not overhead_only,
            prompt_overhead={
                "system_prompt": state.effective_system_prompt,
                "tools": [] if finalizing else state.tools,
            },
        )

    def _compact_existing_tool_messages(self, state: FunctionCallingStepState) -> int:
        compacted_count = 0
        for message in state.messages:
            if message.get("role") not in {"tool", "tool_result"}:
                continue
            compacted, changed = self.postprocessor.compact_tool_message_content(
                message.get("content")
            )
            if changed:
                message["content"] = compacted
                compacted_count += 1
        return compacted_count

    def _tool_context_fits(self, state: FunctionCallingStepState, tools: list[dict[str, Any]]) -> bool:
        """Measure a proposed tool catalog without applying it or mutating usage."""
        usage: ContextWindowUsage = self._context_compactor.measure_usage(
            state.messages,
            prompt_overhead={"system_prompt": state.effective_system_prompt, "tools": tools},
            include_observed=False,
        )
        return usage.fits_input_capacity

    def _drop_lower_priority_optional_tools_until_fit(
        self,
        state: FunctionCallingStepState,
    ) -> list[str]:
        if not state.selected_tool_names:
            return []
        self._context_compactor.invalidate_recorded_usage()
        surface = fit_tool_surface(
            self, state,
            profile=state.model_capabilities or ModelCapabilityProfile.from_model_context(self._active_model_context),
            fits_context=lambda tools: self._tool_context_fits(state, tools),
        )
        return [] if surface.issue else surface.apply(state)

    async def _drop_ephemeral_context(self, state: FunctionCallingStepState) -> None:
        """Remove launch-only context after the first tool iteration."""
        retained_messages = [
            message
            for message in state.messages
            if not is_launch_context_message(message)
        ]
        if len(retained_messages) == len(state.messages):
            return
        state.messages[:] = retained_messages
        await self._emit_loop_event(
            {
                "stage": "ephemeral_context_dropped",
                "iteration": state.iteration,
            }
        )

    async def apply_run_inputs(
        self,
        state: FunctionCallingStepState,
        input_queue: RunInputReader,
    ) -> list[dict[str, Any]]:
        """Drain ``input_queue`` and append each message to ``state.messages``."""
        pending = await input_queue.drain()
        if not pending:
            return []
        injected: list[dict[str, Any]] = []
        for message in pending:
            content = (message.content or "").strip()
            if not content:
                continue
            model_message = {"role": "user", "content": content}
            set_runtime_message_provenance(
                model_message,
                origin_turn_id=str(message.metadata.get("turn_id") or "").strip() or None,
            )
            state.messages.append(model_message)
            state.instructions = state.instructions.append(content)
            injected.append(
                {
                    "reason": message.reason,
                    "metadata": dict(message.metadata),
                    "model_message": model_message,
                    "withdraws_record_access": message.withdraws_record_access,
                }
            )
            logger.info(
                "agent_run.input_injected",
                extra={
                    "run_id": state.run_id,
                    "step_index": state.iteration,
                    "reason": message.reason,
                    "message_chars": len(content),
                    "metadata_keys": sorted(message.metadata),
                },
            )
        if injected:
            revise_child_evidence(state.messages, state.tool_evidence, state.instructions.version)
        return injected

    def _build_detached_outcome(
        self,
        state: FunctionCallingStepState,
        detach_signal: DetachSignal,
    ) -> ExecutionOutcome:
        """Assemble the ``detached`` :class:`ExecutionOutcome` at a boundary."""
        payload = detach_signal.payload
        reason = payload.reason if payload is not None else "detached"
        note = payload.note if payload is not None else ""
        snapshot = self._build_checkpoint(state, reason=reason, note=note)
        logger.info(
            "[FunctionCalling] Detach signal observed at iteration=%s reason=%s",
            state.iteration,
            reason,
        )
        return ExecutionOutcome(
            status="detached",
            content="",
            iterations=state.iteration,
            snapshot=snapshot,
        )

    def _build_retracted_outcome(
        self,
        state: FunctionCallingStepState,
        retract_signal: RetractSignal,
    ) -> ExecutionOutcome:
        """Assemble the ``retracted`` :class:`ExecutionOutcome` at a boundary.

        The snapshot is preserved so the DeliveryRouter can roll back any
        partial output that was streamed to the channel before the retract
        signal was observed.
        """
        payload = retract_signal.payload
        reason = payload.reason if payload is not None else "user_retract"
        note = payload.note if payload is not None else ""
        snapshot = self._build_checkpoint(state, reason=reason, note=note)
        logger.info(
            "[FunctionCalling] Retract signal observed at iteration=%s reason=%s",
            state.iteration,
            reason,
        )
        return ExecutionOutcome(
            status="retracted",
            content="",
            iterations=state.iteration,
            snapshot=snapshot,
        )

    def _build_suspended_outcome(
        self,
        state: FunctionCallingStepState,
        suspend_signal: SuspendSignal,
    ) -> ExecutionOutcome:
        """Assemble the ``suspended`` :class:`ExecutionOutcome` at a boundary.

        The snapshot is preserved so the kernel can persist in-progress state
        and the user can reattach to resume from the same point (Task 8+).
        """
        payload = suspend_signal.payload
        reason = payload.reason if payload is not None else "window_closed"
        note = payload.note if payload is not None else ""
        snapshot = self._build_checkpoint(state, reason=reason, note=note)
        logger.info(
            "[FunctionCalling] Suspend signal observed at iteration=%s reason=%s",
            state.iteration,
            reason,
        )
        return ExecutionOutcome(
            status="suspended",
            content="",
            iterations=state.iteration,
            snapshot=snapshot,
        )

    @staticmethod
    def _build_checkpoint(
        state: FunctionCallingStepState,
        *,
        reason: str,
        note: str,
    ) -> AgentRunCheckpoint:
        if state.reasoning_policy is None or state.reasoning_state is None:
            raise RuntimeError("Agent run reasoning state is unavailable at checkpoint boundary")
        plan = state.run_plan_reader.current() if state.run_plan_reader is not None else None
        return AgentRunCheckpoint(
            run_id=state.run_id,
            user_id=state.owner_id,
            session_id=state.session_id,
            turn_id=state.model_context_turn_id,
            requires_authorization=state.requires_authorization,
            allow_memory_lookup=state.allow_memory_lookup,
            messages=[dict(message) for message in state.messages],
            effective_system_prompt=state.effective_system_prompt,
            iteration=state.iteration,
            reasoning_policy=state.reasoning_policy,
            reasoning_state=state.reasoning_state,
            run_plan_id=plan.plan_id if plan is not None else None,
            run_plan_version=plan.version if plan is not None else 0,
            instructions=state.instructions,
            selected_tool_names=list(state.selected_tool_names),
            required_tool_names=set(state.required_tool_names),
            pending_tool_names=set(state.pending_tool_names),
            repair_iterations=state.repair_iterations,
            tool_evidence=list(state.tool_evidence),
            tool_failures=[dict(item) for item in state.tool_failures],
            chat_attachments=[dict(item) for item in state.chat_attachments],
            message_payload=dict(state.message_payload),
            tool_expansion_count=state.tool_expansion_count,
            step_limit=state.step_limit,
            tool_progress=state.tool_progress.snapshot(),
            all_tools_failed=state.all_tools_failed,
            blocked_attempts=dict(state.blocked_attempts),
            suppressed_tool_names=set(state.suppressed_tool_names),
            reason=reason,
            note=note,
        )

    def _build_tools_parameter(self, selected_tools: List[str]) -> List[Dict]:
        return build_tools_parameter(self.tool_registry, selected_tools)


class _FunctionCallingOperations(
    FunctionCallingGuardrailsMixin,
    FunctionCallingLlmMixin,
    FunctionCallingPermissionMixin,
    FunctionCallingResponseMixin,
    FunctionCallingToolExecutionMixin,
    FunctionCallingTracingMixin,
):
    def __init__(self, host: FunctionCallingOrchestrator) -> None:
        self._host = host

    def __getattribute__(self, name: str) -> Any:
        if name not in {
            "_host",
            "__dict__",
            "__class__",
            "__getattribute__",
            "__getattr__",
        }:
            host = object.__getattribute__(self, "_host")
            override = host.__dict__.get(name)
            if override is not None:
                return override
        return object.__getattribute__(self, name)

    def __getattr__(self, name: str) -> Any:
        host = object.__getattribute__(self, "_host")
        return object.__getattribute__(host, name)


__all__ = ["FunctionCallingOrchestrator"]
