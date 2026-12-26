"""Tool-batch execution for one function-calling step."""

from __future__ import annotations

import asyncio
import re
from contextlib import suppress
from typing import Any, Coroutine

from ....core.logger import get_logger
from ....utils.model_context_messages import build_working_context_message
from magi.control.cancel import CancelToken
from ..plan_evidence import PlanEvidence
from ..tool_effects import ToolEffectReplayPolicy
from ..tool_metadata import ToolEffectClass
from magi.runtime_trace.run_events import AgentRunEventType
from .step_models import (
    FunctionCallingStepOutcome,
    FunctionCallingStepState,
    StepExecutionContext,
)
from .tool_batch_journal import (
    FunctionCallingToolBatchJournal,
    ToolExecutionRecord,
    build_tool_failure_summary,
)
from .types import ToolCallResult

logger = get_logger(__name__)


class FunctionCallingToolBatchExecutor:
    """Execute and record tool calls requested by one LLM step."""

    def __init__(self, driver: Any) -> None:
        self._driver = driver
        self._journal = FunctionCallingToolBatchJournal(driver)

    async def handle_tool_call_response(
        self,
        *,
        state: FunctionCallingStepState,
        response: dict[str, Any],
        ctx: StepExecutionContext,
        iteration: int,
        iteration_started_at_ms: int | None,
        cancel_token: CancelToken,
        host_fact_check: bool = False,
    ) -> FunctionCallingStepOutcome:
        tool_calls = response["tool_calls"]
        await self._journal.record_request(
            state=state, tool_calls=tool_calls, response=response,
            ctx=ctx, iteration=iteration, host_fact_check=host_fact_check,
        )
        records, terminal_outcome = await self._execute_tool_batch(
            state=state,
            tool_calls=tool_calls,
            ctx=ctx,
            iteration=iteration,
            iteration_started_at_ms=iteration_started_at_ms,
            cancel_token=cancel_token,
        )
        if terminal_outcome is not None:
            return terminal_outcome

        tool_results = [record.result for record in records]
        await self._apply_tool_batch_side_effects(
            state=state,
            tool_results=tool_results,
            ctx=ctx,
            iteration=iteration,
        )
        assistant_message = response.get("assistant_message")
        draft = assistant_message.get("content") if isinstance(assistant_message, dict) else None
        if isinstance(draft, str) and draft.strip():
            guidance = build_working_context_message(
                "Presentation boundary: the assistant text emitted with the preceding tool calls "
                "may appear as a temporary progress note and be collapsed when you finish. "
                "Include the actual requested draft, important findings, completed actions, and results "
                "in the final answer; do not refer to them as 'above' or assume they were read. A persistent progress "
                "record stores only the content passed to its tool, not the accompanying assistant text. "
                "If you saved only an announcement or summary instead of the requested draft, "
                "save the usable draft before replying."
            )
            if guidance is not None:
                state.messages.append(guidance)
                if state.model_context_port is not None:
                    await state.model_context_port.commit(
                        messages=state.messages,
                        turn_id=state.model_context_turn_id,
                        run_id=state.run_id,
                        step_index=iteration,
                    )
        return await self._finish_tool_batch(
            state=state,
            tool_results=tool_results,
            ctx=ctx,
            iteration=iteration,
            iteration_started_at_ms=iteration_started_at_ms,
        )

    async def _emit_tool_recovery_guidance_if_needed(
        self,
        *,
        state: FunctionCallingStepState,
        iteration: int,
    ) -> None:
        if state.tool_recovery_guidance_emitted:
            return
        builder = getattr(self._driver, "_build_tool_recovery_guidance", None)
        if not callable(builder):
            return
        guidance = build_working_context_message(builder())
        if guidance is None:
            return
        state.tool_recovery_guidance_emitted = True
        state.messages.append(guidance)
        if state.model_context_port is not None:
            await state.model_context_port.commit(
                messages=state.messages,
                turn_id=state.model_context_turn_id,
                run_id=state.run_id,
                step_index=iteration,
            )

    async def _finish_tool_batch(
        self,
        *,
        state: FunctionCallingStepState,
        tool_results: list[ToolCallResult],
        ctx: StepExecutionContext,
        iteration: int,
        iteration_started_at_ms: int | None,
    ) -> FunctionCallingStepOutcome:
        if all(not result.success for result in tool_results):
            return await self._handle_all_tools_failed(
                state=state,
                tool_results=tool_results,
                ctx=ctx,
                iteration=iteration,
                iteration_started_at_ms=iteration_started_at_ms,
            )

        if any(not result.success for result in tool_results):
            await self._emit_tool_recovery_guidance_if_needed(
                state=state,
                iteration=iteration,
            )

        return await self._complete_successful_tool_batch(
            state=state,
            tool_count=len(tool_results),
            ctx=ctx,
            iteration=iteration,
            iteration_started_at_ms=iteration_started_at_ms,
        )

    async def _complete_successful_tool_batch(
        self,
        *,
        state: FunctionCallingStepState,
        tool_count: int,
        ctx: StepExecutionContext,
        iteration: int,
        iteration_started_at_ms: int | None,
    ) -> FunctionCallingStepOutcome:
        state.consecutive_failed_tool_iterations = 0
        await self._driver._complete_iteration_trace(
            turn_id=ctx.turn_id,
            iteration=iteration,
            execution_agent_id=ctx.execution_agent_id,
            started_at_ms=iteration_started_at_ms,
            status="completed",
            result_preview=f"Executed {tool_count} tool call(s)",
        )
        return FunctionCallingStepOutcome(status="continue", iteration=iteration)

    async def _execute_tool_batch(
        self,
        *,
        state: FunctionCallingStepState,
        tool_calls: list[Any],
        ctx: StepExecutionContext,
        iteration: int,
        iteration_started_at_ms: int | None,
        cancel_token: CancelToken,
    ) -> tuple[list[ToolExecutionRecord], FunctionCallingStepOutcome | None]:
        records: list[ToolExecutionRecord] = []
        for tool_call in tool_calls:
            if await cancel_token.is_cancelled():
                return records, await self._cancel_tool_batch(
                    ctx=ctx,
                    iteration=iteration,
                    iteration_started_at_ms=iteration_started_at_ms,
                    error_text="Run cancelled before tool execution",
                )
            record = await self._execute_one_tool_call(
                state=state,
                tool_call=tool_call,
                ctx=ctx,
                iteration=iteration,
                cancel_token=cancel_token,
            )
            records.append(record)
            terminal_outcome = await self._record_tool_execution(
                state=state,
                record=record,
                ctx=ctx,
                iteration=iteration,
                iteration_started_at_ms=iteration_started_at_ms,
                cancel_token=cancel_token,
            )
            if terminal_outcome is not None:
                return records, terminal_outcome
            await self._apply_reasoning_depth_request(
                state=state, record=record, iteration=iteration,
            )
        return records, None

    @staticmethod
    async def _apply_reasoning_depth_request(
        *,
        state: FunctionCallingStepState,
        record: ToolExecutionRecord,
        iteration: int,
    ) -> None:
        result = record.result
        if (
            record.tool_call.name != "request_reasoning_depth"
            or not result.success
            or not isinstance(result.data, dict)
        ):
            return
        reason = str(result.data.get("reason") or "task_complexity")
        reasoning_state = state.reasoning_state
        reasoning_policy = state.reasoning_policy
        previous_depth = (
            reasoning_state.effective_depth.value if reasoning_state is not None else None
        )
        approved = bool(
            reasoning_state is not None
            and reasoning_policy is not None
            and reasoning_state.escalate(
                reasoning_policy,
                reason=f"model_request:{reason}",
            )
        )
        denial_reason = None if approved else "policy_or_budget_limit"
        result.data = {
            **result.data,
            "status": "approved" if approved else "denied",
            "approved": approved,
            "requested_depth": (
                reasoning_state.requested_depth.value if reasoning_state is not None else None
            ),
            "maximum_depth": (
                reasoning_policy.maximum_depth.value if reasoning_policy is not None else None
            ),
            "escalation_count": (
                reasoning_state.escalation_count if reasoning_state is not None else 0
            ),
            "escalation_step": (
                reasoning_policy.escalation_step if reasoning_policy is not None else None
            ),
            "denial_reason": denial_reason,
            "visibility": "runtime_internal",
            "next_action": (
                "continue_with_approved_depth"
                if approved
                else "continue_at_current_depth"
            ),
        }
        logger.info(
            "agent_run.reasoning_escalation",
            run_id=state.run_id,
            step_index=iteration,
            source="model",
            reason=reason,
            approved=approved,
            previous_depth=previous_depth,
            requested_depth=result.data["requested_depth"],
            maximum_depth=result.data["maximum_depth"],
            escalation_step=result.data["escalation_step"],
            escalation_count=result.data["escalation_count"],
            denial_reason=denial_reason,
        )
        if approved and reasoning_state is not None and state.journal is not None:
            await state.journal.append(
                AgentRunEventType.REASONING_DEPTH_CHANGED,
                step_index=iteration,
                payload={
                    "previous_depth": previous_depth,
                    "request_source": "model",
                    "request_reason": reason,
                    **reasoning_state.to_dict(),
                },
            )

    async def _execute_one_tool_call(
        self,
        *,
        state: FunctionCallingStepState,
        tool_call: Any,
        ctx: StepExecutionContext,
        iteration: int,
        cancel_token: CancelToken,
    ) -> ToolExecutionRecord:
        raw_arguments = tool_call.arguments if isinstance(tool_call.arguments, dict) else {}
        fingerprint = self._driver._tool_call_fingerprint(tool_call.name, raw_arguments)
        if tool_call.name in state.suppressed_tool_names:
            repeated_blocker = tool_call.name in state.repeated_blocker_tool_names
            return ToolExecutionRecord(
                tool_call=tool_call,
                fingerprint=fingerprint,
                result=ToolCallResult(
                    tool_call_id=tool_call.id,
                    tool_name=tool_call.name,
                    success=False,
                    error=(
                        "Tool blocked after the same non-transient failure occurred "
                        "multiple times in this run. Choose a different tool or finish "
                        "with the evidence already gathered."
                        if repeated_blocker
                        else "Tool is unavailable for this run. Use only the evidence already gathered."
                    ),
                    error_code=("REPEATED_TOOL_BLOCKER" if repeated_blocker else "TOOL_SUPPRESSED"),
                ),
            )
        # Compare the provider name as sent, before resolving aliases. The
        # registry may contain many more tools than this driver's surface.
        if not any(tool["function"]["name"] == tool_call.name for tool in state.tools):
            return ToolExecutionRecord(
                tool_call=tool_call,
                fingerprint=fingerprint,
                result=ToolCallResult(
                    tool_call_id=tool_call.id,
                    tool_name=tool_call.name,
                    success=False,
                    error=(
                        "This function was not offered for the current decision. "
                        "Use a supplied function or request discovery first."
                    ),
                    error_code="TOOL_NOT_OFFERED",
                ),
            )
        if fingerprint in state.failed_tool_call_fingerprints:
            return ToolExecutionRecord(
                tool_call=tool_call,
                fingerprint=fingerprint,
                result=ToolCallResult(
                    tool_call_id=tool_call.id,
                    tool_name=tool_call.name,
                    success=False,
                    error=(
                        "Repeated failed tool call blocked: choose corrected arguments, "
                        "a narrower scope, or a different tool."
                    ),
                    error_code="REPEATED_FAILED_TOOL_CALL",
                ),
            )

        result = await self._execute_tool_call_until_cancelled(
            tool_call=tool_call,
            cancel_token=cancel_token,
            invocation=self._driver._execute_tool_call(
                tool_call=tool_call,
                user_message=ctx.user_message,
                user_id=ctx.user_id,
                session_id=ctx.session_id,
                run_id=ctx.run_id,
                run_revision=ctx.run_revision,
                reasoning_policy=state.reasoning_policy,
                reasoning_state=state.reasoning_state,
                turn_id=ctx.turn_id,
                execution_preset=ctx.execution_preset,
                execution_agent_id=ctx.execution_agent_id,
                iteration=iteration,
                execution_workspace=ctx.execution_workspace,
                cancel_token=cancel_token,
                recent_messages=state.messages,
                allow_memory_lookup=state.allow_memory_lookup,
                discovery_exclusions=frozenset(state.selected_tool_names) | state.suppressed_tool_names,
                plan_evidence=(
                    PlanEvidence.for_dispatch(state.tool_evidence, ctx.user_message or "")
                    if tool_call.name == "todo_write" else None
                ),
                skill_preapproval_rules=ctx.skill_preapproval_rules,
            ),
        )
        return ToolExecutionRecord(
            tool_call=tool_call,
            fingerprint=fingerprint,
            result=result,
        )

    @staticmethod
    async def _execute_tool_call_until_cancelled(
        *,
        tool_call: Any,
        cancel_token: CancelToken,
        invocation: Coroutine[Any, Any, ToolCallResult],
    ) -> ToolCallResult:
        tool_task = asyncio.create_task(
            invocation,
            name=f"function-calling-tool:{tool_call.name}:{tool_call.id}",
        )
        cancel_task = asyncio.create_task(
            cancel_token.wait(),
            name=f"function-calling-tool-cancel:{tool_call.id}",
        )
        try:
            done, _ = await asyncio.wait(
                {tool_task, cancel_task},
                return_when=asyncio.FIRST_COMPLETED,
            )
            if tool_task in done:
                return await tool_task
            tool_task.cancel()
            with suppress(asyncio.CancelledError):
                return await tool_task
            return ToolCallResult(
                tool_call_id=tool_call.id,
                tool_name=tool_call.name,
                success=False,
                error=cancel_token.reason or "Run cancelled during tool execution",
                error_code="CANCELLED",
            )
        finally:
            if not cancel_task.done():
                cancel_task.cancel()
            with suppress(asyncio.CancelledError, Exception):
                await cancel_task
            if not tool_task.done():
                tool_task.cancel()
                with suppress(asyncio.CancelledError, Exception):
                    await tool_task

    async def _record_tool_execution(
        self,
        *,
        state: FunctionCallingStepState,
        record: ToolExecutionRecord,
        ctx: StepExecutionContext,
        iteration: int,
        iteration_started_at_ms: int | None,
        cancel_token: CancelToken,
    ) -> FunctionCallingStepOutcome | None:
        result = record.result
        if result.error_code == "CANCELLED" or await cancel_token.is_cancelled():
            if result.effect_state is not None:
                await self._journal.record_execution(
                    state=state, record=record, ctx=ctx, iteration=iteration, stopped=True,
                )
            return await self._cancel_tool_batch(
                ctx=ctx,
                iteration=iteration,
                iteration_started_at_ms=iteration_started_at_ms,
                error_text=result.error or "Run cancelled during tool execution",
            )
        if not result.success:
            self._record_tool_failure(state, record)
        elif result.effect_metadata is not None and result.effect_metadata.effect_class is not ToolEffectClass.READ_ONLY:
            # A successful mutation can repair the preconditions of earlier failures.
            # Authorization and the effect ledger still govern every new invocation.
            state.failed_tool_call_fingerprints.clear()
            state.failure_signature_counts.clear()
            state.suppressed_tool_names.difference_update(state.repeated_blocker_tool_names)
            state.repeated_blocker_tool_names.clear()
        await self._journal.record_execution(
            state=state,
            record=record,
            ctx=ctx,
            iteration=iteration,
        )
        return None

    async def _apply_tool_batch_side_effects(
        self,
        *,
        state: FunctionCallingStepState,
        tool_results: list[ToolCallResult],
        ctx: StepExecutionContext,
        iteration: int,
    ) -> None:
        new_chat_attachments = self._driver._extract_chat_attachments_from_tool_results(
            tool_results
        )
        state.chat_attachments.extend(new_chat_attachments)
        if new_chat_attachments and state.allow_attachment_grounding:
            state.messages = self._driver.inject_prepared_attachment_grounding_message(
                messages=state.messages,
                attachments=new_chat_attachments,
                user_id=ctx.user_id,
                session_id=ctx.session_id,
            )
        state.message_payload = self._driver._merge_assistant_message_payload(
            state.message_payload,
            self._driver._extract_assistant_message_payload_from_tool_results(tool_results),
        )
        expanded_tools = self._driver._apply_tool_expansion_from_results(
            state=state,
            tool_results=tool_results,
        )
        await self._emit_suppression_and_expansion_events(
            state=state,
            tool_results=tool_results,
            expanded_tools=expanded_tools,
            ctx=ctx,
            iteration=iteration,
        )

    async def _emit_suppression_and_expansion_events(
        self,
        *,
        state: FunctionCallingStepState,
        tool_results: list[ToolCallResult],
        expanded_tools: list[str],
        ctx: StepExecutionContext,
        iteration: int,
    ) -> None:
        newly_suppressed = {
            result.tool_name
            for result in tool_results
            if result.tool_name in state.suppressed_tool_names
        }
        if newly_suppressed:
            await self._emit_tool_suppression_event(
                state=state,
                tool_results=tool_results,
                newly_suppressed=newly_suppressed,
                ctx=ctx,
                iteration=iteration,
            )
        if expanded_tools:
            if state.journal is not None:
                await state.journal.append(
                    AgentRunEventType.CAPABILITIES_EXPANDED,
                    step_index=iteration,
                    payload={
                        "dynamically_discovered_tools": list(expanded_tools),
                        "effective_tool_catalog": list(state.selected_tool_names),
                    },
                )
            await self._emit_tool_expansion_event(
                state=state,
                expanded_tools=expanded_tools,
                ctx=ctx,
                iteration=iteration,
            )

    async def _emit_tool_suppression_event(
        self,
        *,
        state: FunctionCallingStepState,
        tool_results: list[ToolCallResult],
        newly_suppressed: set[str],
        ctx: StepExecutionContext,
        iteration: int,
    ) -> None:
        state.tools = [
            tool
            for tool in state.tools
            if str(tool.get("function", {}).get("name", "")) not in state.suppressed_tool_names
        ]
        state.selected_tool_names = [
            name for name in state.selected_tool_names if name not in state.suppressed_tool_names
        ]
        await self._driver._emit_loop_event(
            {
                "stage": (
                    "tools_suppressed_after_repeated_blocker"
                    if newly_suppressed & state.repeated_blocker_tool_names
                    else "tools_suppressed_after_terminal_error"
                ),
                "iteration": iteration,
                "tool_names": sorted(newly_suppressed),
                "error_codes": self._suppressed_error_codes(tool_results, newly_suppressed),
                "user_id": ctx.user_id,
                "session_id": ctx.session_id,
                "turn_id": ctx.turn_id,
                "execution_preset": ctx.execution_preset,
                "execution_agent_id": ctx.execution_agent_id,
            }
        )

    async def _emit_tool_expansion_event(
        self,
        *,
        state: FunctionCallingStepState,
        expanded_tools: list[str],
        ctx: StepExecutionContext,
        iteration: int,
    ) -> None:
        await self._driver._emit_loop_event(
            {
                "stage": "toolset_expanded",
                "iteration": iteration,
                "append_tools": list(expanded_tools),
                "tool_count": len(state.selected_tool_names),
                "user_id": ctx.user_id,
                "session_id": ctx.session_id,
                "turn_id": ctx.turn_id,
                "execution_preset": ctx.execution_preset,
                "execution_agent_id": ctx.execution_agent_id,
            }
        )

    def _suppressed_error_codes(
        self,
        tool_results: list[ToolCallResult],
        newly_suppressed: set[str],
    ) -> list[str]:
        return sorted(
            {
                str(result.error_code or "").strip()
                for result in tool_results
                if result.tool_name in newly_suppressed and str(result.error_code or "").strip()
            }
        )

    async def _handle_all_tools_failed(
        self,
        *,
        state: FunctionCallingStepState,
        tool_results: list[ToolCallResult],
        ctx: StepExecutionContext,
        iteration: int,
        iteration_started_at_ms: int | None,
    ) -> FunctionCallingStepOutcome:
        state.consecutive_failed_tool_iterations += 1
        repeated_blocker_detected = any(
            result.tool_name in state.repeated_blocker_tool_names for result in tool_results
        )
        replan_allowed = self._driver._should_allow_replan_after_failed_iteration(
            tool_results,
            consecutive_failed_tool_iterations=state.consecutive_failed_tool_iterations,
            available_tools=state.tools,
        )
        if repeated_blocker_detected and not state.tools:
            replan_allowed = False
        await self._emit_all_tools_failed_event(
            state=state,
            tool_results=tool_results,
            replan_allowed=replan_allowed,
            repeated_blocker_detected=repeated_blocker_detected,
            ctx=ctx,
            iteration=iteration,
        )
        if replan_allowed:
            await self._emit_tool_recovery_guidance_if_needed(
                state=state,
                iteration=iteration,
            )
            return await self._continue_after_all_tools_failed(
                ctx=ctx,
                iteration=iteration,
                iteration_started_at_ms=iteration_started_at_ms,
            )

        return await self._fail_after_all_tools_failed(
            state=state,
            ctx=ctx,
            iteration=iteration,
            iteration_started_at_ms=iteration_started_at_ms,
            repeated_blocker_detected=repeated_blocker_detected,
        )

    async def _emit_all_tools_failed_event(
        self,
        *,
        state: FunctionCallingStepState,
        tool_results: list[ToolCallResult],
        replan_allowed: bool,
        repeated_blocker_detected: bool,
        ctx: StepExecutionContext,
        iteration: int,
    ) -> None:
        await self._driver._emit_loop_event(
            {
                "stage": "iteration_all_tools_failed",
                "iteration": iteration,
                "replan_allowed": replan_allowed,
                "consecutive_failed_iterations": state.consecutive_failed_tool_iterations,
                "repeated_blocker_detected": repeated_blocker_detected,
                "details": [build_tool_failure_summary(result) for result in tool_results],
                "user_id": ctx.user_id,
                "session_id": ctx.session_id,
                "turn_id": ctx.turn_id,
                "execution_preset": ctx.execution_preset,
                "execution_agent_id": ctx.execution_agent_id,
            }
        )

    async def _continue_after_all_tools_failed(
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
            status="completed",
            result_preview="All requested tools failed",
        )
        return FunctionCallingStepOutcome(status="continue", iteration=iteration)

    async def _fail_after_all_tools_failed(
        self,
        *,
        state: FunctionCallingStepState,
        ctx: StepExecutionContext,
        iteration: int,
        iteration_started_at_ms: int | None,
        repeated_blocker_detected: bool,
    ) -> FunctionCallingStepOutcome:
        state.all_tools_failed = True
        await self._driver._complete_iteration_trace(
            turn_id=ctx.turn_id,
            iteration=iteration,
            execution_agent_id=ctx.execution_agent_id,
            started_at_ms=iteration_started_at_ms,
            status="failed",
            error_text=(
                "Repeated tool blocker detected"
                if repeated_blocker_detected
                else "All requested tools failed"
            ),
        )
        return FunctionCallingStepOutcome(
            status="failed",
            iteration=iteration,
            failure_reason=(
                "REPEATED_TOOL_BLOCKER"
                if repeated_blocker_detected
                else self._driver._classify_final_failure(
                    state.tool_failures,
                    state.all_tools_failed,
                )
            ),
        )

    async def _cancel_tool_batch(
        self,
        *,
        ctx: StepExecutionContext,
        iteration: int,
        iteration_started_at_ms: int | None,
        error_text: str,
    ) -> FunctionCallingStepOutcome:
        await self._driver._complete_iteration_trace(
            turn_id=ctx.turn_id,
            iteration=iteration,
            execution_agent_id=ctx.execution_agent_id,
            started_at_ms=iteration_started_at_ms,
            status="cancelled",
            error_text=error_text,
        )
        return FunctionCallingStepOutcome(status="cancelled", iteration=iteration)

    def _record_tool_failure(
        self,
        state: FunctionCallingStepState,
        record: ToolExecutionRecord,
    ) -> None:
        if record.result.error_code == "TOOL_NOT_OFFERED":
            # A later decision may legitimately request the same target and
            # arguments after discovery. No execution has failed here.
            state.tool_failures.append(build_tool_failure_summary(record.result))
            return
        metadata = record.result.effect_metadata
        error_code = str(record.result.error_code or "").strip().upper()
        details = record.result.data if isinstance(record.result.data, dict) else {}
        retryable_read = (
            error_code in self._driver._TRANSIENT_BLOCKER_ERROR_CODES
            and error_code != "CANCELLED"
            and metadata is not None
            and metadata.effect_class is ToolEffectClass.READ_ONLY
            and metadata.replay_policy is ToolEffectReplayPolicy.READ_ONLY
            and details.get("retryable") is not False
            and details.get("terminal") is not True
        )
        if not retryable_read:
            state.failed_tool_call_fingerprints.add(record.fingerprint)
        state.tool_failures.append(build_tool_failure_summary(record.result))
        terminal_error_code = str(record.result.error_code or "").strip()
        if terminal_error_code in self._driver._SUPPRESS_TOOL_AFTER_ERROR_CODES:
            state.suppressed_tool_names.add(record.result.tool_name)
        self._record_repeated_blocker(state, record.result)

    def _record_repeated_blocker(
        self,
        state: FunctionCallingStepState,
        result: ToolCallResult,
    ) -> None:
        error_code = str(result.error_code or "").strip().upper()
        # Invalid arguments do not make the tool unavailable. Exact failed-call
        # fingerprints and the failed-iteration budget still bound repair attempts.
        if error_code == "INVALID_PARAMETERS":
            return
        if error_code in self._driver._TRANSIENT_BLOCKER_ERROR_CODES or error_code in {
            "REPEATED_FAILED_TOOL_CALL",
            "REPEATED_TOOL_BLOCKER",
            "TOOL_SUPPRESSED",
        }:
            return
        signature = self._failure_signature(result)
        count = state.failure_signature_counts.get(signature, 0) + 1
        state.failure_signature_counts[signature] = count
        if count < self._driver._REPEATED_BLOCKER_LIMIT:
            return
        state.repeated_blocker_tool_names.add(result.tool_name)
        state.suppressed_tool_names.add(result.tool_name)

    @classmethod
    def _failure_signature(cls, result: ToolCallResult) -> str:
        error_code = str(result.error_code or "UNKNOWN").strip().upper() or "UNKNOWN"
        failure_reason = ""
        if isinstance(result.data, dict):
            failure_reason = str(result.data.get("failure_reason") or "").strip().upper()
        detail = failure_reason or cls._normalize_failure_text(result.error)
        return f"{result.tool_name.strip().lower()}|{error_code}|{detail}"

    @staticmethod
    def _normalize_failure_text(value: Any) -> str:
        text = " ".join(str(value or "unknown error").lower().split())
        text = re.sub(
            r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b",
            "<id>",
            text,
        )
        text = re.sub(r"\b[0-9a-f]{16,}\b", "<id>", text)
        return text[:240]
