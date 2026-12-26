"""Single-step execution for function-calling loops."""

from __future__ import annotations

from typing import Any, cast

from magi.runtime_trace.run_events import AgentRunEventType

from ....config.models import ThinkingDepth
from ....llm.cancellable_client import CancellationRaised, RetractRaised
from ....llm.streaming_events import LLMStreamEvent, emit_stream_event
from magi.control.cancel import CancelToken, null_cancel_token
from ..action_receipts import receipt_gap
from ..model_context_port import ModelContextRunClosedError
from magi.control.run_control import RunControl
from magi.skills.allowed_tools_rules import ToolRule
from .required_recall import guard_printed_lookup, personal_fact_call
from .step_models import (
    FunctionCallingStepOutcome,
    FunctionCallingStepState,
    StepExecutionContext,
)
from .step_tool_batch import FunctionCallingToolBatchExecutor


class FunctionCallingStepExecutor:
    """Execute one LLM decision and at most one tool batch."""

    def __init__(self, driver: Any) -> None:
        self._driver = driver
        self._tool_batch_executor = FunctionCallingToolBatchExecutor(driver)

    async def execute_step(
        self,
        *,
        state: FunctionCallingStepState,
        user_message: str,
        requested_thinking_depth: ThinkingDepth | None = None,
        thinking_depth: ThinkingDepth = ThinkingDepth.NONE,
        user_id: str,
        session_id: str | None,
        run_id: str,
        run_revision: int = 0,
        turn_id: str | None,
        execution_preset: str,
        execution_agent_id: str,
        execution_workspace: str | None = None,
        llm_timeout_seconds: float | None = None,
        cancel_token: CancelToken | None = None,
        control: RunControl | None = None,
        skill_preapproval_rules: tuple[ToolRule, ...] = (),
    ) -> FunctionCallingStepOutcome:
        """Run one bounded loop iteration and return control to the caller."""
        token = cancel_token if cancel_token is not None else null_cancel_token()
        ctx = StepExecutionContext(
            user_message=user_message,
            user_id=user_id,
            session_id=session_id,
            run_id=run_id,
            run_revision=run_revision,
            turn_id=turn_id,
            execution_preset=execution_preset,
            execution_agent_id=execution_agent_id,
            execution_workspace=execution_workspace,
            skill_preapproval_rules=skill_preapproval_rules,
        )
        return await self._execute_step_with_context(
            state=state,
            ctx=ctx,
            requested_thinking_depth=requested_thinking_depth or thinking_depth,
            thinking_depth=thinking_depth,
            llm_timeout_seconds=llm_timeout_seconds,
            cancel_token=token,
            control=control,
        )

    async def _execute_step_with_context(
        self,
        *,
        state: FunctionCallingStepState,
        ctx: StepExecutionContext,
        requested_thinking_depth: ThinkingDepth,
        thinking_depth: ThinkingDepth,
        llm_timeout_seconds: float | None,
        cancel_token: CancelToken,
        control: RunControl | None,
    ) -> FunctionCallingStepOutcome:
        state.iteration += 1
        iteration = state.iteration
        if state.journal is not None:
            if state.repair_iterations:
                await state.journal.append(
                    AgentRunEventType.REPAIR_STEP_STARTED,
                    step_index=iteration,
                    payload={"repair_iteration": state.repair_iterations},
                )
            await state.journal.append(
                AgentRunEventType.STEP_STARTED,
                step_index=iteration,
                payload={
                    "requested_reasoning_depth": requested_thinking_depth.value,
                    "effective_reasoning_depth": thinking_depth.value,
                },
            )
        iteration_started_at_ms = await self._start_iteration(ctx, iteration)
        lookup = personal_fact_call(self._driver, state, ctx.user_message)
        if lookup is not None:
            if await cancel_token.is_cancelled() or (control and control.retract_signal.is_requested()):
                return FunctionCallingStepOutcome(status="aborted", iteration=iteration)
            # Keep the paired call/result in model context, never attribute a host
            # decision to the provider or emit speculative text before permission.
            state.messages.append(lookup["assistant_message"])
            return await self._tool_batch_executor.handle_tool_call_response(
                state=state, response=lookup, ctx=ctx, iteration=iteration,
                iteration_started_at_ms=iteration_started_at_ms, cancel_token=cancel_token,
                host_fact_check=True,
            )
        response, terminal_outcome = await self._call_llm_for_step(
            state=state,
            ctx=ctx,
            iteration=iteration,
            iteration_started_at_ms=iteration_started_at_ms,
            thinking_depth=thinking_depth,
            llm_timeout_seconds=llm_timeout_seconds,
            control=control,
        )
        if terminal_outcome is not None:
            return terminal_outcome
        if response is None:  # pragma: no cover - helper contract guard
            return FunctionCallingStepOutcome(status="aborted", iteration=iteration)
        if control is not None and not control.input_queue.is_empty():
            # This decision predates pending user input. It owns no tool effect,
            # assistant history entry or deliverable. The loop owns the drain.
            await emit_stream_event(LLMStreamEvent(kind="text_reset", step_label="instruction_changed"))
            return FunctionCallingStepOutcome(status="aborted", iteration=iteration)
        if isinstance(response.get("context_usage"), dict):
            state.latest_context_usage = dict(response["context_usage"])

        if ctx.execution_preset == "chat":
            await guard_printed_lookup(response)
        # Keep a rejected assertion out of model history. The completion gate
        # still sees the original candidate and records a blocked outcome.
        if not response.get("tool_calls") and receipt_gap(
            ctx.user_message, str(response.get("content") or ""), state.tool_evidence
        ):
            return FunctionCallingStepOutcome(status="completed", iteration=iteration, content=response["content"])
        assistant_message = response.get("assistant_message")
        if state.journal is not None:
            await state.journal.append(
                AgentRunEventType.MODEL_OUTPUT,
                step_index=iteration,
                payload={
                    "content_chars": len(str(response.get("content") or "")),
                    "tool_call_count": len(response.get("tool_calls") or []),
                    "llm_trace": dict(response.get("llm_trace") or {}),
                },
            )
        if assistant_message:
            state.messages.append(assistant_message)
            if state.model_context_port is not None:
                await state.model_context_port.commit(
                    messages=state.messages,
                    turn_id=state.model_context_turn_id,
                    run_id=state.run_id,
                    step_index=iteration,
                )

        if response.get("tool_calls"):
            return await self._tool_batch_executor.handle_tool_call_response(
                state=state,
                response=response,
                ctx=ctx,
                iteration=iteration,
                iteration_started_at_ms=iteration_started_at_ms,
                cancel_token=cancel_token,
            )

        return await self._handle_non_tool_response(
            response=response,
            ctx=ctx,
            iteration=iteration,
            iteration_started_at_ms=iteration_started_at_ms,
        )

    async def _start_iteration(self, ctx: StepExecutionContext, iteration: int) -> int | None:
        started_at_ms = await self._driver._start_iteration_trace(
            turn_id=ctx.turn_id,
            iteration=iteration,
            execution_agent_id=ctx.execution_agent_id,
        )
        await self._driver._emit_loop_event(
            {
                "stage": "iteration_started",
                "iteration": iteration,
                "user_id": ctx.user_id,
                "session_id": ctx.session_id,
                "turn_id": ctx.turn_id,
                "execution_preset": ctx.execution_preset,
                "execution_agent_id": ctx.execution_agent_id,
            }
        )
        return cast(int | None, started_at_ms)

    async def _call_llm_for_step(
        self,
        *,
        state: FunctionCallingStepState,
        ctx: StepExecutionContext,
        iteration: int,
        iteration_started_at_ms: int | None,
        thinking_depth: ThinkingDepth,
        llm_timeout_seconds: float | None,
        control: RunControl | None,
    ) -> tuple[dict[str, Any] | None, FunctionCallingStepOutcome | None]:
        try:
            if state.model_context_port is not None:
                await state.model_context_port.commit(
                    messages=state.messages,
                    turn_id=state.model_context_turn_id,
                    run_id=state.run_id,
                    step_index=iteration,
                    system_prompt=state.effective_system_prompt,
                    tools=state.tools,
                    boundary_kind="tool_loop",
                    request_options={
                        "reasoning_depth": thinking_depth.value,
                        "timeout_seconds": llm_timeout_seconds,
                        "json_mode": False,
                    },
                )
            response = await self._driver._call_llm_with_tools(
                system_prompt=state.effective_system_prompt,
                messages=state.messages,
                tools=state.tools,
                thinking_depth=thinking_depth,
                timeout_seconds=llm_timeout_seconds,
                session_id=ctx.session_id,
                turn_id=ctx.turn_id,
                execution_preset=ctx.execution_preset,
                execution_agent_id=ctx.execution_agent_id,
                iteration=iteration,
                control=control,
                decision=state.decision("repair" if state.repair_iterations else "tool_decision"),
            )
        except (ModelContextRunClosedError, CancellationRaised, RetractRaised):
            raise
        except Exception as exc:
            failure_reason = self._driver._classify_exception_failure(exc)
            error_text = self._driver._format_exception_trace_text(exc)
            await self._driver._complete_iteration_trace(
                turn_id=ctx.turn_id,
                iteration=iteration,
                execution_agent_id=ctx.execution_agent_id,
                started_at_ms=iteration_started_at_ms,
                status="failed",
                error_text=error_text,
            )
            return None, FunctionCallingStepOutcome(
                status="failed",
                iteration=iteration,
                failure_reason=failure_reason,
                error_text=error_text,
            )

        if control is not None:
            if control.retract_signal.is_requested() or await control.cancel_token.is_cancelled():
                return None, FunctionCallingStepOutcome(status="aborted", iteration=iteration)
        # A real model decision consumed the new schemas. A host-only
        # observation or a suspended step must leave this protection intact.
        state.pending_tool_names.clear()
        return response, None

    async def _handle_non_tool_response(
        self,
        *,
        response: dict[str, Any],
        ctx: StepExecutionContext,
        iteration: int,
        iteration_started_at_ms: int | None,
    ) -> FunctionCallingStepOutcome:
        if response.get("content"):
            return await self._handle_final_response(
                response=response,
                ctx=ctx,
                iteration=iteration,
                iteration_started_at_ms=iteration_started_at_ms,
            )
        return await self._handle_unexpected_response(
            ctx=ctx,
            iteration=iteration,
            iteration_started_at_ms=iteration_started_at_ms,
        )

    async def _handle_final_response(
        self,
        *,
        response: dict[str, Any],
        ctx: StepExecutionContext,
        iteration: int,
        iteration_started_at_ms: int | None,
    ) -> FunctionCallingStepOutcome:
        final_content = str(response["content"])
        if not final_content.strip():
            return FunctionCallingStepOutcome(
                status="failed",
                iteration=iteration,
                failure_reason="Empty final response",
            )
        await self._record_final_response(
            response=response,
            final_content=final_content,
            ctx=ctx,
            iteration=iteration,
            iteration_started_at_ms=iteration_started_at_ms,
        )
        return FunctionCallingStepOutcome(
            status="completed",
            iteration=iteration,
            content=final_content,
        )

    async def _record_final_response(
        self,
        *,
        response: dict[str, Any],
        final_content: str,
        ctx: StepExecutionContext,
        iteration: int,
        iteration_started_at_ms: int | None,
    ) -> None:
        await self._driver._persist_llm_trace(
            turn_id=ctx.turn_id,
            iteration=iteration,
            stage="final_response",
            execution_agent_id=ctx.execution_agent_id,
            llm_trace=response.get("llm_trace"),
            response_preview=final_content,
        )
        await self._driver._emit_loop_event(
            {
                "stage": "final_response",
                "iteration": iteration,
                "response_preview": final_content[:500],
                "llm_trace": response.get("llm_trace"),
                "context_usage": response.get("context_usage"),
                "user_id": ctx.user_id,
                "session_id": ctx.session_id,
                "turn_id": ctx.turn_id,
                "execution_preset": ctx.execution_preset,
                "execution_agent_id": ctx.execution_agent_id,
            }
        )
        await self._driver._complete_iteration_trace(
            turn_id=ctx.turn_id,
            iteration=iteration,
            execution_agent_id=ctx.execution_agent_id,
            started_at_ms=iteration_started_at_ms,
            status="completed",
            result_preview=final_content[:240],
        )

    async def _handle_unexpected_response(
        self,
        *,
        ctx: StepExecutionContext,
        iteration: int,
        iteration_started_at_ms: int | None,
    ) -> FunctionCallingStepOutcome:
        await self._driver._complete_iteration_trace(
            turn_id=ctx.turn_id,
            iteration=iteration,
            execution_agent_id=ctx.execution_agent_id,
            started_at_ms=iteration_started_at_ms,
            status="failed",
            error_text="Unexpected function-calling response",
        )
        return FunctionCallingStepOutcome(
            status="failed",
            iteration=iteration,
            failure_reason="Unexpected function-calling response",
        )
