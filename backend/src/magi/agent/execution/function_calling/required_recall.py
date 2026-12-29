"""Govern retained-record reads inside the owner chat run."""

from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass, replace
from typing import Any
from uuid import uuid4

from magi.control.run_control import RunControl
from magi.core.chat_expression import is_memory_call_text
from magi.llm.provider_bridge.tool_protocol import discard_narration
from magi.i18n import t
from magi.llm.streaming_events import LLMStreamEvent, emit_stream_event, get_stream_sink
from magi.memory.answer_support import FactLimit
from magi.memory.evidence.recall import AMBIGUOUS_PERSON_REFERENCE
from magi.runtime_trace.run_events import AgentRunEventType

from ..evidence import ToolExecutionEvidence
from ..tool_metadata import ToolEffectClass, resolve_tool_capability_metadata
from .run_input import AgentRunRequest
from .step_models import FunctionCallingStepOutcome, FunctionCallingStepState
from .step_tool_batch import FunctionCallingToolBatchExecutor
from .types import ToolCall, ToolCallResult

# Bound the governed read including asynchronous permission checks.
_LOOKUP_BUDGET_SECONDS = 8.0
_TRANSIENT = {"TIMEOUT", "TOOL_TIMEOUT", "TEMPORARILY_UNAVAILABLE"}
_DENIED = {"ACCESS_DENIED", "AUTH_REQUIRED", "PERMISSION_DENIED", "POLICY_BLOCKED", "ROLE_NOT_ALLOWED"}
_UNAVAILABLE = {"CAPABILITY_UNAVAILABLE", "TOOL_NOT_FOUND", "UNKNOWN_TOOL", "TOOL_DISABLED"}


def _message(key: str, *, excerpt: str = "", count: int = 0) -> str:
    return t(f"chat.lookup.{key}", excerpt=excerpt, count=count)


def _recall(result: ToolCallResult) -> dict[str, Any]:
    data = result.data if result.success and isinstance(result.data, dict) else {}
    recall = data.get("recall")
    return recall if isinstance(recall, dict) else {}


def _timeout(result: ToolCallResult) -> bool:
    recall = _recall(result)
    coverage = recall.get("coverage")
    return result.error_code in {"TIMEOUT", "TOOL_TIMEOUT"} or (
        isinstance(coverage, dict) and coverage.get("reason") == "local_retrieval_timeout"
    )


def _lookup_problem(result: ToolCallResult) -> str | None:
    recall = _recall(result)
    coverage = recall.get("coverage")
    if isinstance(coverage, dict) and coverage.get("reason") == AMBIGUOUS_PERSON_REFERENCE:
        return "ambiguous_person"
    if isinstance(coverage, dict) and coverage.get("reason") == "memory_changed":
        return "changed"
    if _timeout(result):
        return "timeout"
    if result.error_code in _DENIED:
        return "denied"
    if result.error_code in _UNAVAILABLE:
        return "unavailable"
    if result.error_code in _TRANSIENT or result.error_code == "EXECUTION_ERROR":
        return "failed"
    if recall.get("status") in {"failed", "error", "invalidated", "incomplete"}:
        return "failed"
    if recall.get("fact_limit") == FactLimit.CONFLICT:
        return "ambiguous"
    return None


def _blocked_lookup(iteration: int, problem: str) -> FunctionCallingStepOutcome:
    return FunctionCallingStepOutcome(
        status="blocked", iteration=iteration, content=_message(problem), failure_reason=f"lookup_{problem}",
    )


async def _replace_stream(text: str) -> None:
    if get_stream_sink() is not None:
        await emit_stream_event(LLMStreamEvent(kind="text_reset", step_label="memory_lookup"))
        await emit_stream_event(LLMStreamEvent(kind="text_delta", text=text))
        await emit_stream_event(LLMStreamEvent(kind="text_flush"))


async def guard_printed_lookup(response: dict[str, Any]) -> None:
    """Sanitize a printed invocation before the transcript, journal and final reply."""
    assistant = response.get("assistant_message")
    content = response.get("content") or (assistant.get("content") if isinstance(assistant, dict) else "")
    if not response.pop("printed_memory_lookup", False) and not (
        isinstance(content, str) and is_memory_call_text(content)
    ):
        return
    # A provider-native call still has to execute through the governed path.
    # Drop any duplicate narration containing its raw arguments.
    text = "" if response.get("tool_calls") else _message("unverified")
    response["content"] = text
    if isinstance(assistant, dict):
        response["assistant_message"] = discard_narration(assistant)
    if text:
        await _replace_stream(text)


async def failed_lookup_step(
    state: FunctionCallingStepState, step: FunctionCallingStepOutcome,
) -> FunctionCallingStepOutcome:
    """Stop a failed lookup before a speculative model turn can infer an answer."""
    if step.status not in {"continue", "failed"} or not state.tool_evidence:
        return step
    if state.tool_evidence[-1].tool_name != "memory_query":
        return step
    failure = None
    supported = False
    for item in state.tool_evidence:
        if item.tool_name in {"find-relevant-tools", "current_time", "environment_query"}:
            continue
        # A mixed operation may need to report other tool outcomes. Do not
        # discard a real answer from an earlier successful lookup in this run.
        if item.tool_name != "memory_query":
            return step
        result = ToolCallResult(
            item.tool_call_id or "", item.tool_name, item.success, data=item.result, error_code=item.error_code,
        )
        recall = _recall(result)
        coverage = recall.get("coverage")
        problem = _lookup_problem(result)
        if problem == "changed":
            failure, supported = problem, False
        elif problem:
            failure = problem
        elif recall.get("findings") or recall.get("structured_results"):
            supported = True
        elif isinstance(coverage, dict) and coverage.get("can_claim_total") is True:
            supported = True
    if supported or not failure:
        return step
    state.message_payload.clear()
    blocked = _blocked_lookup(step.iteration, failure)
    await _replace_stream(blocked.content)
    return blocked


async def _attempt(
    host: Any,
    state: FunctionCallingStepState,
    request: AgentRunRequest,
    control: RunControl,
    call: ToolCall,
    remaining: float,
) -> ToolCallResult:
    try:
        return await asyncio.wait_for(
            FunctionCallingToolBatchExecutor._execute_tool_call_until_cancelled(
                tool_call=call,
                cancel_token=control.abort_token,
                invocation=host._execute_tool_call(
                    tool_call=call,
                    user_message=request.turn.text,
                    user_id=request.user_id,
                    session_id=request.session_id,
                    run_id=request.run_id,
                    run_revision=request.run_revision,
                    reasoning_policy=state.reasoning_policy,
                    reasoning_state=state.reasoning_state,
                    turn_id=request.turn_id,
                    execution_preset=request.execution_preset,
                    execution_agent_id=request.execution_agent_id,
                    iteration=state.iteration,
                    execution_workspace=request.execution_workspace,
                    cancel_token=control.abort_token,
                    recent_messages=state.messages,
                    allow_memory_lookup=state.allow_memory_lookup,
                ),
            ),
            timeout=remaining,
        )
    except asyncio.TimeoutError:
        return ToolCallResult(call.id, call.name, False, error_code="TIMEOUT")
    except Exception:
        # Never copy provider errors, paths or source data into the user reply.
        return ToolCallResult(call.id, call.name, False, error_code="EXECUTION_ERROR")


def read_call_message(call: ToolCall) -> dict[str, Any]:
    """Represent an admitted read in the native paired tool protocol."""
    return {
        "role": "assistant", "content": "",
        "tool_calls": [{
            "id": call.id, "type": "function",
            "function": {"name": call.name, "arguments": json.dumps(call.arguments, ensure_ascii=False)},
        }],
    }


@dataclass(frozen=True, slots=True)
class ReadObservation:
    """Hold the result off the working surface until the owner rechecks control."""

    call: ToolCall
    result: ToolCallResult
    evidence: ToolExecutionEvidence

    def release(
        self, host: Any, state: FunctionCallingStepState, request: AgentRunRequest,
    ) -> FunctionCallingStepOutcome:
        read = request.initial_read
        if read is None or not state.allow_memory_lookup:
            return FunctionCallingStepOutcome(status="cancelled", iteration=state.iteration)
        problem = _lookup_problem(self.result)
        if problem or not _recall(self.result):
            state.tool_evidence.append(self.evidence)
            return _blocked_lookup(state.iteration, problem or "failed")
        if read.respond and state.instruction_version == request.run_revision:
            state.tool_evidence.append(self.evidence)
            answer = read.respond(read.query, _recall(self.result))
            if answer.citations is not None:
                cited = replace(self.result, data={"recall": answer.citations})
                state.message_payload = host._extract_assistant_message_payload_from_tool_results([cited])
            return FunctionCallingStepOutcome(status="completed", iteration=state.iteration, content=answer.text)
        observation = host.postprocessor.project_tool_result(
            tool_name=self.call.name, result=self.result, evidence_ref=self.evidence.evidence_id,
        )
        state.tool_evidence.append(replace(self.evidence, released_records=observation.released_records))
        # Both messages refer to the same call. They enter the working surface together.
        state.messages.extend([read_call_message(self.call), observation.message])
        state.message_payload = host._extract_assistant_message_payload_from_tool_results([self.result])
        return FunctionCallingStepOutcome(status="continue", iteration=state.iteration)


async def execute_initial_read(
    host: Any, state: FunctionCallingStepState, request: AgentRunRequest, control: RunControl,
) -> ReadObservation | FunctionCallingStepOutcome | None:
    """Run one admitted read through normal permissions, dispatch checks and effect accounting."""
    read = request.initial_read
    if (read is None or request.checkpoint is not None or state.iteration or not state.allow_memory_lookup
            or request.execution_preset != "chat" or request.parent_run_id is not None
            or not request.user_id or request.user_id != request.turn.user_id
            or not request.session_id or request.session_id != request.turn.session_id):
        return None
    direct = read.respond is not None and state.instruction_version == request.run_revision
    if not read.query:
        if direct and read.respond:
            state.iteration += 1
            return FunctionCallingStepOutcome(
                status="completed", iteration=state.iteration, content=read.respond("", {}).text,
            )
        return None
    offered = "memory_query" in state.selected_tool_names
    unsupported = any(
        rejection.get("tool_name") == "memory_query"
        and rejection.get("reason_code") == "model_tool_calls_unsupported"
        for rejection in request.capability_resolution.get("rejected_tools", [])
    )
    if not direct and (not offered or state.model_capabilities and not state.model_capabilities.supports_tool_calls):
        return None
    state.iteration += 1
    if "memory_query" in state.suppressed_tool_names or not (offered or direct and unsupported):
        return _blocked_lookup(state.iteration, "unavailable")
    metadata = resolve_tool_capability_metadata(host.tool_registry, "memory_query")
    if metadata.effect_class != ToolEffectClass.READ_ONLY:
        return _blocked_lookup(state.iteration, "unavailable")
    call = ToolCall(uuid4().hex, "memory_query", {"query": read.query, "retrieval_policy": "memory_only"})
    origin = "explicit_lookup" if direct else "personal_fact_check"
    if state.journal:
        await state.journal.append(
            AgentRunEventType.TOOL_CALL_REQUESTED,
            step_index=state.iteration,
            payload={"origin": origin, "tool_calls": [
                {"id": call.id, "name": call.name, "arguments": {"retrieval_policy": "memory_only"}},
            ]},
        )
    if await control.abort_token.is_cancelled():
        return FunctionCallingStepOutcome(status="cancelled", iteration=state.iteration)
    started = time.monotonic()
    result = await _attempt(host, state, request, control, call, _LOOKUP_BUDGET_SECONDS)
    elapsed = time.monotonic() - started
    if await control.abort_token.is_cancelled() or result.error_code == "CANCELLED":
        return FunctionCallingStepOutcome(status="cancelled", iteration=state.iteration)
    if elapsed >= _LOOKUP_BUDGET_SECONDS:
        result = ToolCallResult(call.id, call.name, False, error_code="TIMEOUT")
    evidence = ToolExecutionEvidence(
        tool_name=call.name, tool_call_id=call.id, success=result.success,
        instruction_version=state.instruction_version,
        effect_class=metadata.effect_class.value, replay_policy=metadata.replay_policy.value,
        error_code=result.error_code, result=result.data,
    )
    if state.journal:
        await state.journal.append(
            AgentRunEventType.TOOL_RESULT, step_index=state.iteration,
            payload={**evidence.to_ref().to_dict(), "origin": origin, "elapsed_ms": round(elapsed * 1000)},
        )
    return ReadObservation(call, result, evidence)
