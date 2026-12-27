"""One answer-only decision after the tool loop stops."""

from __future__ import annotations

from typing import Any, Protocol

from magi.config.models import ThinkingDepth
from magi.control.run_control import RunControl
from magi.llm.cancellable_client import CancellationRaised, RetractRaised, pre_poll_run_control
from magi.runtime_trace.run_events import AgentRunEventType

from ..context_fingerprint import effective_context_fingerprint
from ..failures import execution_failure_code
from ..model_attempt import ModelDecision
from ..model_context_port import ModelContextRunClosedError
from .required_recall import guard_printed_lookup
from .responses import build_final_response_messages, terminal_step_outcome
from .run_input import AgentRunRequest
from .step_models import FunctionCallingStepOutcome, FunctionCallingStepState
from .types import ExecutionOutcome


class FallbackHostProtocol(Protocol):
    async def _emit_loop_event(self, payload: dict[str, Any]) -> None: ...

    async def _call_llm_without_tools(
        self,
        system_prompt: str,
        messages: list[dict[str, Any]],
        thinking_depth: ThinkingDepth = ThinkingDepth.NONE,
        json_mode: bool = False,
        timeout_seconds: float | None = None,
        session_id: str | None = None,
        turn_id: str | None = None,
        execution_preset: str = "unknown",
        execution_agent_id: str = "chat_agent",
        iteration: int | None = None,
        control: RunControl | None = None,
        decision: ModelDecision | None = None,
    ) -> dict[str, Any]: ...

    async def _complete_iteration_trace(
        self,
        *,
        turn_id: str | None,
        iteration: int,
        execution_agent_id: str,
        started_at_ms: int | None,
        status: str,
        result_preview: str | None = None,
        error_text: str | None = None,
    ) -> None: ...

    def _classify_final_failure(
        self,
        tool_failures: list[dict[str, Any]],
        all_tools_failed: bool,
    ) -> str: ...


def _event(request: AgentRunRequest, stage: str, **fields: Any) -> dict[str, Any]:
    return {
        "stage": stage,
        "user_id": request.user_id,
        "session_id": request.session_id,
        "turn_id": request.turn_id,
        "execution_preset": request.execution_preset,
        "execution_agent_id": request.execution_agent_id,
        **fields,
    }


async def _request_answer(
    host: FallbackHostProtocol,
    state: FunctionCallingStepState,
    request: AgentRunRequest,
    *,
    control: RunControl,
    reason: str,
    thinking_depth: ThinkingDepth,
) -> dict[str, Any]:
    messages = build_final_response_messages(state.messages)
    system_prompt = state.effective_system_prompt
    if state.model_context_port is not None:
        await state.model_context_port.commit(
            messages=messages,
            turn_id=state.model_context_turn_id,
            run_id=state.run_id,
            step_index=state.iteration,
            system_prompt=system_prompt,
            tools=[],
            boundary_kind="fallback_finalization",
            request_options={
                "reasoning_depth": thinking_depth.value,
                "timeout_seconds": request.llm_timeout_seconds,
                "json_mode": request.final_response_json_mode,
            },
        )
    if state.journal is not None:
        requested = state.reasoning_state.requested_depth if state.reasoning_state is not None else thinking_depth
        await state.journal.append(
            AgentRunEventType.CONTEXT_PREPARED,
            step_index=state.iteration,
            payload=effective_context_fingerprint(
                mode="fallback_finalization",
                system_prompt=system_prompt,
                messages=messages,
                tools=[],
                reasoning_state={"requested_depth": requested.value, "effective_depth": thinking_depth.value},
            ),
        )
    response = await host._call_llm_without_tools(
        system_prompt=system_prompt,
        messages=messages,
        thinking_depth=thinking_depth,
        json_mode=request.final_response_json_mode,
        timeout_seconds=request.llm_timeout_seconds,
        session_id=request.session_id,
        turn_id=request.turn_id,
        execution_preset=request.execution_preset,
        execution_agent_id=request.execution_agent_id,
        iteration=state.iteration,
        control=control,
        decision=state.decision(reason),
    )
    await pre_poll_run_control(control)
    if request.execution_preset == "chat" and not request.final_response_json_mode:
        await guard_printed_lookup(response)
    if state.journal is not None:
        await state.journal.append(
            AgentRunEventType.MODEL_OUTPUT,
            step_index=state.iteration,
            payload={
                "mode": "fallback_finalization",
                "content_chars": len(str(response.get("content") or "")),
                "tool_call_count": 0,
                "llm_trace": dict(response.get("llm_trace") or {}),
            },
        )
    return response


async def execute_fallback_response(
    host: FallbackHostProtocol,
    state: FunctionCallingStepState,
    request: AgentRunRequest,
    *,
    control: RunControl,
    reason: str,
    thinking_depth: ThinkingDepth,
) -> ExecutionOutcome:
    """Produce a single candidate for the same completion gate as a normal answer."""
    step = FunctionCallingStepOutcome(status="failed", iteration=state.iteration)
    await pre_poll_run_control(control)
    await host._emit_loop_event(_event(request, reason, iteration=state.iteration))
    try:
        response = await _request_answer(
            host, state, request, control=control, reason=reason, thinking_depth=thinking_depth,
        )
    except (ModelContextRunClosedError, CancellationRaised, RetractRaised):
        raise
    except Exception as exc:
        step.failure_reason = step.error_text = execution_failure_code(exc)
    else:
        if isinstance(response.get("context_usage"), dict):
            state.latest_context_usage = dict(response["context_usage"])
        await host._emit_loop_event(_event(request, "fallback_final_response", llm_trace=response.get("llm_trace")))
        await pre_poll_run_control(control)
        if not control.input_queue.is_empty():
            # Leave late input for the session completion handoff.
            step.status = "blocked"
            step.failure_reason = "instruction_changed"
        elif (content := str(response.get("content") or "")).strip():
            step.status = "completed"
            step.content = content
        else:
            step.failure_reason = host._classify_final_failure(state.tool_failures, state.all_tools_failed)
    await host._complete_iteration_trace(
        turn_id=request.turn_id,
        iteration=state.iteration,
        execution_agent_id=request.execution_agent_id,
        started_at_ms=None,
        status=step.status,
        error_text=step.failure_reason,
    )
    return terminal_step_outcome(state, step)
