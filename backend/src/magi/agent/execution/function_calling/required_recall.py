"""Govern retained-record reads inside the owner chat run."""

from __future__ import annotations

import asyncio
import json
import re
import time
from dataclasses import replace
from datetime import datetime
from typing import Any
from uuid import uuid4

from magi.control.run_control import RunControl
from magi.core.chat_expression import is_memory_call_text
from magi.llm.provider_bridge.tool_protocol import discard_narration
from magi.i18n import t
from magi.llm.streaming_events import LLMStreamEvent, emit_stream_event, get_stream_sink
from magi.memory.answer_support import FactLimit
from magi.memory.evidence.recall import AMBIGUOUS_PERSON_REFERENCE, requests_prior_reply
from magi.memory.fact_delivery import FactDelivery, delivered_fact_guidance, verified_reply_original
from magi.runtime_trace.run_events import AgentRunEventType

from ..evidence import ToolExecutionEvidence
from ..tool_metadata import ToolEffectClass, resolve_tool_capability_metadata
from .run_input import AgentRunRequest
from .step_models import FunctionCallingStepOutcome, FunctionCallingStepState
from .step_tool_batch import FunctionCallingToolBatchExecutor
from .types import ToolCall, ToolCallResult

# The entire authorized lookup shares one deadline. Only the retained read
# owner can repeat an early timeout without repeating a source request.
_LOOKUP_BUDGET_SECONDS = 8.0
_TRANSIENT = {"TIMEOUT", "TOOL_TIMEOUT", "TEMPORARILY_UNAVAILABLE"}
_DENIED = {"ACCESS_DENIED", "AUTH_REQUIRED", "PERMISSION_DENIED", "POLICY_BLOCKED", "ROLE_NOT_ALLOWED"}
_UNAVAILABLE = {"CAPABILITY_UNAVAILABLE", "TOOL_NOT_FOUND", "UNKNOWN_TOOL", "TOOL_DISABLED"}
_PROTOCOL_TEXT = re.compile(
    r"""</?tool(?:_call|_result)?[\s>]|\bmemory_query\b|["'](?:tool_calls?|function|arguments)["']\s*:""",
    re.I,
)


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
    if recall.get("status") in {"failed", "error", "invalidated"}:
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


def _quote(finding: dict[str, Any]) -> str:
    """Quote a whole short statement as inert text, never an executable command."""
    raw = finding.get("statement")
    if not isinstance(raw, str) or not raw.strip() or len(raw) > 480 or _PROTOCOL_TEXT.search(raw):
        return ""
    # Keep markdown, HTML, links and attachment syntax inert in the chat body.
    line = " ".join(raw.split())
    if "://" in line or "<" in line or ">" in line or "`" in line:
        return ""
    date = ""
    timestamp = finding.get("occurred_at")
    if isinstance(timestamp, (int, float)) and 0 < timestamp < 253402214400:
        date = datetime.fromtimestamp(timestamp).date().isoformat() + " "
    return f"{date}`{line}`"


def _present_fact(
    host: Any, result: ToolCallResult, state: FunctionCallingStepState, guidance: FactDelivery,
) -> str:
    """Use only the bound originals for an explicit lookup with no generation turn."""
    limits = {*guidance.missing, *(fact["limitation"] for fact in guidance.facts)}
    if guidance.strategy == "abstain":
        return _message("unconfirmed")
    if guidance.strategy == "clarify" or "conflicting_records" in limits:
        return _message("ambiguous" if "conflicting_records" in limits else "clarify_identity")

    recall = _recall(result)
    records = {
        item.get("memory_ref"): item for item in recall["findings"]
        if isinstance(item, dict) and isinstance(item.get("memory_ref"), str)
    }
    refs = list(dict.fromkeys(
        fact["memory_ref"] for fact in guidance.facts
        if fact["support"] == "direct" and not fact["limitation"]
    ))
    if not refs and guidance.strategy == "qualify":
        refs = list(dict.fromkeys(fact["memory_ref"] for fact in guidance.facts))
    if not refs:
        return _message("unconfirmed")

    # The quoted record must also be the one the user can reopen or correct.
    bound = [records[ref] for ref in refs]
    cited = replace(result, data={"recall": {
        "findings": bound,
        "asset_refs": [item for item in recall.get("asset_refs") or [] if item.get("event_id") in refs],
    }})
    state.message_payload = host._extract_assistant_message_payload_from_tool_results([cited])
    excerpt = _quote(bound[0])
    answer = _message("found", excerpt=excerpt) if excerpt else _message("inspect")
    if guidance.strategy == "qualify":
        constraint = next((key for key in (
            "identity_uncertain", "outcome_unconfirmed", "historical_only",
        ) if key in limits), "detail_missing")
        answer += " " + _message(constraint)
    return answer


def _present(host: Any, result: ToolCallResult, state: FunctionCallingStepState, *, query: str) -> str:
    recall = _recall(result)
    coverage = recall.get("coverage")
    coverage = coverage if isinstance(coverage, dict) else {}
    limit = recall.get("fact_limit")
    archive = coverage.get("archive_coverage")
    incomplete = isinstance(archive, dict) and archive.get("status") in {"partial", "failed", "stale", "skipped"}
    if recall.get("status") in {"conflicted", "ambiguous"}:
        return _message("ambiguous")
    findings = recall.get("findings")
    if not isinstance(findings, list):
        return _message("failed")
    guidance = delivered_fact_guidance(recall, findings)
    enough = (
        recall.get("status") == "found"
        and recall.get("answerability") == "sufficient"
        and recall.get("insufficient_evidence") is False
        and not limit
    )
    if requests_prior_reply(query):
        # A matching user message alone never answers "what did you say?".
        reply = verified_reply_original(findings) if enough and guidance is None else None
        if reply is None:
            return _message("incomplete" if incomplete else "unconfirmed")
        bound = replace(result, data={"recall": {"findings": [reply]}})
        state.message_payload = host._extract_assistant_message_payload_from_tool_results([bound])
        excerpt = _quote(reply)
        answer = _message("prior_reply", excerpt=excerpt) if excerpt else _message("inspect")
        return f"{answer}\n\n{_message('incomplete')}" if incomplete else answer
    if guidance is not None:
        answer = _present_fact(host, result, state, guidance)
        return f"{answer}\n\n{_message('incomplete')}" if incomplete else answer
    if limit in {"unconfirmed_fact_subject", "unconfirmed_fact_attribute"}:
        return _message("incomplete" if incomplete else "missing")
    total = coverage.get("total_count")
    if (
        enough and not incomplete and coverage.get("can_claim_total") is True
        and isinstance(total, int) and not isinstance(total, bool) and total >= 0
    ):
        state.message_payload = host._extract_assistant_message_payload_from_tool_results([result])
        return _message("count", count=total)
    if not findings:
        return _message("incomplete" if incomplete else "missing")
    # Reuse the existing clickable, reauthorizable citation projection. Do not
    # promote partial candidates or unresolved subject matches into answer text.
    state.message_payload = host._extract_assistant_message_payload_from_tool_results([result])
    if not enough:
        return _message("incomplete" if incomplete else "partial")
    first = findings[0]
    excerpt = _quote(first) if isinstance(first, dict) else ""
    answer = _message("found", excerpt=excerpt) if excerpt else _message("inspect")
    return f"{answer}\n\n{_message('incomplete')}" if incomplete else answer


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


def personal_fact_call(
    host: Any, state: FunctionCallingStepState, question: str,
) -> dict[str, Any] | None:
    """Pair one host-initiated read with a normal model-facing tool result."""
    if (
        not state.verify_personal_fact or state.iteration != 1 or state.tool_evidence
        or "memory_query" not in state.selected_tool_names or "memory_query" in state.suppressed_tool_names
        or (state.model_capabilities is not None and not state.model_capabilities.supports_tool_calls)
        or resolve_tool_capability_metadata(host.tool_registry, "memory_query").effect_class != ToolEffectClass.READ_ONLY
    ):
        return None
    call = ToolCall(uuid4().hex, "memory_query", {"query": question, "retrieval_policy": "memory_only"})
    return {
        "tool_calls": [call],
        "assistant_message": {
            "role": "assistant", "content": "",
            "tool_calls": [{
                "id": call.id, "type": "function",
                "function": {"name": call.name, "arguments": json.dumps(call.arguments, ensure_ascii=False)},
            }],
        },
    }


async def execute_required_recall(
    host: Any, state: FunctionCallingStepState, request: AgentRunRequest, control: RunControl,
) -> FunctionCallingStepOutcome:
    """Use the actual invocation/permission stack without synthesizing an LLM turn."""
    def complete(text: str) -> FunctionCallingStepOutcome:
        return FunctionCallingStepOutcome(status="completed", iteration=state.iteration, content=text)

    state.iteration += 1
    query = request.required_memory_query
    if not query:
        return complete(_message("clarify"))
    unsupported = any(
        rejection.get("tool_name") == "memory_query"
        and rejection.get("reason_code") == "model_tool_calls_unsupported"
        for rejection in request.capability_resolution.get("rejected_tools", [])
    )
    if not (
        request.execution_preset == "chat" and request.parent_run_id is None and request.checkpoint is None
        and request.allow_memory_lookup and "memory_query" not in state.suppressed_tool_names
        and (request.user_id and request.user_id == request.turn.user_id)
        and request.session_id == request.turn.session_id
        and ("memory_query" in state.selected_tool_names or unsupported)
    ):
        return _blocked_lookup(state.iteration, "unavailable")
    metadata = resolve_tool_capability_metadata(host.tool_registry, "memory_query")
    if metadata.effect_class != ToolEffectClass.READ_ONLY:
        return _blocked_lookup(state.iteration, "unavailable")

    deadline = time.monotonic() + _LOOKUP_BUDGET_SECONDS
    if await control.abort_token.is_cancelled():
        return FunctionCallingStepOutcome(status="cancelled", iteration=state.iteration)
    call = ToolCall(uuid4().hex, "memory_query", {"query": query, "retrieval_policy": "memory_only"})
    if state.journal:
        await state.journal.append(
            AgentRunEventType.TOOL_CALL_REQUESTED,
            step_index=state.iteration,
            payload={"origin": "explicit_lookup", "tool_calls": [
                {"id": call.id, "name": call.name, "arguments": {"retrieval_policy": "memory_only"}},
            ]},
        )
    started = time.monotonic()
    if started >= deadline:
        return _blocked_lookup(state.iteration, "timeout")
    result = await _attempt(host, state, request, control, call, deadline - started)
    finished = time.monotonic()
    if await control.abort_token.is_cancelled() or result.error_code == "CANCELLED":
        return FunctionCallingStepOutcome(status="cancelled", iteration=state.iteration)
    if finished >= deadline:
        result = ToolCallResult(call.id, call.name, False, error_code="TIMEOUT")
    evidence = ToolExecutionEvidence(
        tool_name=call.name, tool_call_id=call.id, success=result.success,
        effect_class=metadata.effect_class.value, replay_policy=metadata.replay_policy.value,
        error_code=result.error_code, result={"status": _recall(result).get("status")},
    )
    state.tool_evidence.append(evidence)
    if state.journal:
        await state.journal.append(
            AgentRunEventType.TOOL_RESULT, step_index=state.iteration,
            payload={**evidence.to_ref().to_dict(), "origin": "explicit_lookup",
                     "elapsed_ms": round((finished - started) * 1000)},
        )
    problem = _lookup_problem(result)
    if problem or not _recall(result):
        return _blocked_lookup(state.iteration, problem or "failed")
    return complete(_present(host, result, state, query=query))
