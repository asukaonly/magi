"""Trace and journal projection for one executed tool batch."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any

from ....core.logger import get_logger
from ....llm.streaming_events import LLMStreamEvent, emit_stream_event
from magi.runtime_trace.ids import tool_span_id
from magi.runtime_trace.run_events import AgentRunEventType
from ..action_binding import RECEIPT_TOOLS
from ..context_fingerprint import stable_hash
from ..tool_progress import BatchProgress
from ..evidence import AUTHORITY_DENIED, ToolExecutionEvidence
from magi.tools.effect_ledger import ToolEffectState
from ..tool_metadata import ToolEffectClass, resolve_tool_capability_metadata
from .child_instructions import child_payloads, current_child_reads, with_instruction_coverage
from .step_models import FunctionCallingStepState, StepExecutionContext
from .types import ToolCall, ToolCallResult

logger = get_logger(__name__)

MAX_RUNTIME_STATUS_CHARS = 2_000


@dataclass(slots=True)
class ToolExecutionRecord:
    """One requested tool call and its normalized execution result."""

    tool_call: ToolCall
    result: ToolCallResult
    fingerprint: str

    @property
    def observed_call(self) -> ToolCall:
        """Inspect the actual dispatch, or the original proposal when no dispatch occurred."""
        arguments = self.result.dispatched_arguments
        if arguments is None:
            return self.tool_call
        return ToolCall(id=self.tool_call.id, name=self.tool_call.name, arguments=arguments)


class FunctionCallingToolBatchJournal:
    """Project model tool requests and tool results to runtime observability."""

    def __init__(self, driver: Any) -> None:
        self._driver = driver

    @staticmethod
    async def record_progress(state: FunctionCallingStepState, *, iteration: int, progress: BatchProgress) -> None:
        if state.journal is not None:
            await state.journal.append(
                AgentRunEventType.TOOL_PROGRESS,
                step_index=iteration,
                payload={
                    "instruction_version": state.instructions.version,
                    "observations": progress.observations,
                    "novel": progress.novel,
                    "unchanged": progress.unchanged,
                    "waiting": progress.waiting,
                    "response": progress.response,
                },
            )

    async def record_request(
        self,
        *,
        state: FunctionCallingStepState,
        tool_calls: list[Any],
        response: dict[str, Any],
        ctx: StepExecutionContext,
        iteration: int,
    ) -> None:
        status_text = _normalize_runtime_status_text(response.get("content"))
        if status_text:
            await emit_stream_event(
                LLMStreamEvent(
                    kind="status_update",
                    text=status_text,
                    step_label="tool_call_narration",
                )
            )
        if state.journal is not None:
            await state.journal.append(
                AgentRunEventType.TOOL_CALL_REQUESTED,
                step_index=iteration,
                payload={
                    "tool_calls": [
                        {
                            "id": tool_call.id,
                            "name": tool_call.name,
                        }
                        for tool_call in tool_calls
                    ]
                },
            )
        logger.info(
            "agent_run.tools_requested",
            run_id=state.run_id,
            step_index=iteration,
            tool_count=len(tool_calls),
            tool_names=[tool_call.name for tool_call in tool_calls],
            execution_preset=ctx.execution_preset,
            execution_agent_id=ctx.execution_agent_id,
        )
        await self._driver._emit_loop_event(
            {
                "stage": "llm_requested_tools",
                "iteration": iteration,
                "tool_names": [tool_call.name for tool_call in tool_calls],
                "tool_count": len(tool_calls),
                "llm_trace": response.get("llm_trace"),
                "context_usage": response.get("context_usage"),
                "user_id": ctx.user_id,
                "session_id": ctx.session_id,
                "turn_id": ctx.turn_id,
                "execution_preset": ctx.execution_preset,
                "execution_agent_id": ctx.execution_agent_id,
            }
        )

    async def record_execution(
        self,
        *,
        state: FunctionCallingStepState,
        record: ToolExecutionRecord,
        ctx: StepExecutionContext,
        iteration: int,
        stopped: bool = False,
    ) -> ToolExecutionEvidence:
        result = record.result
        span_id = tool_span_id(ctx.run_id, iteration, record.tool_call.id)
        if not stopped and record.tool_call.name == "agent" and isinstance(result.data, dict):
            result.data = with_instruction_coverage(
                result.data, state.tool_evidence,
                launching=(record.observed_call.arguments or {}).get("action", "launch") == "launch",
                version=state.instructions.version,
            )
        metadata = result.effect_metadata or resolve_tool_capability_metadata(
            self._driver.tool_registry,
            record.tool_call.name,
        )
        operation_ref = None
        # Rejection by the owner is a decision about the proposed write.
        # A schema error or a superseded proposal is not.
        if (metadata.name in RECEIPT_TOOLS and metadata.effect_class is not ToolEffectClass.READ_ONLY
                and (result.dispatched_arguments is not None or result.error_code in AUTHORITY_DENIED)):
            args = record.observed_call.arguments
            request_id = args.get("request_id") if metadata.name == "personal_task_update" else None
            operation_ref = stable_hash(
                [metadata.name, args.get("action"), args.get("item_id"), request_id]
                if request_id else [metadata.name, args]
            )
        evidence = ToolExecutionEvidence(
            operation_ref=operation_ref,
            tool_name=record.tool_call.name,
            instruction_version=ctx.instructions.version,
            success=(result.effect_state is ToolEffectState.SUCCEEDED) if stopped else result.success,
            effect_state=result.effect_state,
            effect_class=metadata.effect_class.value,
            replay_policy=metadata.replay_policy.value,
            error_code=(
                "TOOL_EFFECT_UNCERTAIN" if result.effect_state is ToolEffectState.UNCERTAIN
                else result.error_code
            ),
            result=None if stopped else (result.data if result.data is not None else result.error),
            tool_call_id=record.tool_call.id,
        )
        if not stopped:
            observation = self._driver.postprocessor.project_tool_result(
                tool_name=record.tool_call.name, result=result, evidence_ref=evidence.evidence_id,
            )
            receipts = observation.receipts
            if result.delegated_reads:
                receipts = current_child_reads(
                    result.delegated_reads, result.data, ctx.execution_workspace,
                )
            evidence = replace(evidence, action_receipts=receipts, released_records=observation.released_records)
            state.observe(evidence, observation.message)
        else:
            state.tool_evidence.append(evidence)
        if not stopped and state.model_context_port is not None:
            await state.model_context_port.commit(
                messages=state.messages,
                turn_id=state.model_context_turn_id,
                run_id=state.run_id,
                step_index=iteration,
            )
        logger.info(
            "agent_run.tool_finished",
            run_id=state.run_id,
            step_index=iteration,
            tool_name=record.tool_call.name,
            tool_call_id=record.tool_call.id,
            success=result.success,
            effect_class=metadata.effect_class.value,
            replay_policy=metadata.replay_policy.value,
            error_code=result.error_code,
            elapsed_ms=round(float(result.execution_time or 0.0) * 1000, 1),
            execution_preset=ctx.execution_preset,
            execution_agent_id=ctx.execution_agent_id,
        )
        if state.journal is not None:
            if result.dispatched_arguments is not None or result.effect_state is not None:
                await state.journal.append(
                    AgentRunEventType.TOOL_EFFECT_ADMITTED,
                    step_index=iteration,
                    payload={
                        "tool_name": record.tool_call.name,
                        "tool_call_id": record.tool_call.id,
                        "effect_class": metadata.effect_class.value,
                        "replay_policy": metadata.replay_policy.value,
                    },
                )
            await state.journal.append(
                AgentRunEventType.TOOL_RESULT,
                step_index=iteration,
                payload={
                    **evidence.to_ref().to_dict(),
                    "span_id": None if stopped else span_id,
                    "call_digest": stable_hash([state.run_id, record.fingerprint]),
                    "observation_chars": 0 if stopped else len(str(state.messages[-1].get("content") or "")),
                    "effect_state": result.effect_state.value if result.effect_state is not None else None,
                },
            )
        if stopped:
            return evidence
        if state.journal is not None:
            if (
                record.tool_call.name == "todo_write"
                and result.success
                and isinstance(result.data, dict)
            ):
                await state.journal.append(
                    AgentRunEventType.PLAN_UPDATED,
                    step_index=iteration,
                    payload={
                        "plan_id": result.data.get("plan_id"),
                        "version": result.data.get("version"),
                    },
                )
            await self._append_child_run_events(
                state=state,
                record=record,
                iteration=iteration,
            )
            if record.tool_call.name == "verify":
                await state.journal.append(
                    AgentRunEventType.VALIDATION_COMPLETED,
                    step_index=iteration,
                    payload={
                        "success": result.success,
                        "evidence": evidence.to_ref().to_dict(),
                    },
                )
        await self._driver._persist_tool_trace(
            span_id=span_id,
            run_id=ctx.run_id,
            turn_id=ctx.turn_id,
            iteration=iteration,
            execution_agent_id=ctx.execution_agent_id,
            tool_call=record.observed_call,
            result=result,
        )
        self._driver._observe_tool_result(
            user_id=ctx.user_id,
            session_id=ctx.session_id,
            turn_id=ctx.turn_id,
            result=result,
        )
        await self._driver._emit_loop_event(
            {
                "stage": "tool_executed",
                "iteration": iteration,
                "tool_name": record.tool_call.name,
                "tool_call_id": record.tool_call.id,
                "success": result.success,
                "error": result.error,
                "execution_time": result.execution_time,
                "user_id": ctx.user_id,
                "session_id": ctx.session_id,
                "turn_id": ctx.turn_id,
                "execution_preset": ctx.execution_preset,
                "execution_agent_id": ctx.execution_agent_id,
            }
        )
        return evidence

    @staticmethod
    async def _append_child_run_events(
        *,
        state: FunctionCallingStepState,
        record: ToolExecutionRecord,
        iteration: int,
    ) -> None:
        if state.journal is None or record.tool_call.name != "agent":
            return
        result = record.result
        action = str((record.observed_call.arguments or {}).get("action") or "launch")
        for payload in child_payloads(result.data):
            child_run_id = str(payload.get("child_run_id") or "").strip()
            if not child_run_id:
                continue
            status = str(payload.get("status") or "").strip()
            event_payload = {
                "child_run_id": child_run_id,
                "worker_id": payload.get("worker_id"),
                "preset": payload.get("preset"),
                "status": status,
                "ownership": payload.get("ownership"),
                "assigned_instruction_version": payload.get("assigned_instruction_version"),
                "parent_instruction_version": state.instructions.version,
                "evidence_id": f"child:{child_run_id}" if payload.get("evidence") else None,
            }
            if action == "launch":
                await state.journal.append(
                    AgentRunEventType.CHILD_STARTED,
                    step_index=iteration,
                    payload=event_payload,
                )
            if status in {"completed", "partial", "failed"}:
                await state.journal.append(
                    AgentRunEventType.CHILD_COMPLETED,
                    step_index=iteration,
                    payload=event_payload,
                )
            elif status == "cancelled":
                await state.journal.append(
                    AgentRunEventType.CHILD_CANCELLED,
                    step_index=iteration,
                    payload=event_payload,
                )


def build_tool_failure_summary(result: ToolCallResult) -> dict[str, Any]:
    """Build the bounded failure payload retained in run state and events."""

    summary: dict[str, Any] = {
        "tool_call_id": result.tool_call_id,
        "tool_name": result.tool_name,
        "error": result.error or "unknown error",
        "error_code": result.error_code,
        "execution_time": round(result.execution_time, 3),
    }
    if isinstance(result.data, dict):
        diagnostic_keys = (
            "next_action",
            "retryable",
            "terminal",
            "requested_provider",
            "actual_provider",
            "available_providers",
            "supported_providers",
            "fallback_reason",
            "retry_after_seconds",
            "config_tool",
        )
        diagnostics = {
            key: result.data[key]
            for key in diagnostic_keys
            if key in result.data and result.data[key] not in (None, "", [], {})
        }
        if diagnostics:
            summary["diagnostics"] = diagnostics
    return summary


def _normalize_runtime_status_text(value: Any) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    if len(text) <= MAX_RUNTIME_STATUS_CHARS:
        return text
    return f"{text[:MAX_RUNTIME_STATUS_CHARS].rstrip()}..."


__all__ = [
    "FunctionCallingToolBatchJournal",
    "ToolExecutionRecord",
    "build_tool_failure_summary",
]
