"""Execute one explicit retained-record lookup inside the owner chat run."""

from __future__ import annotations

import asyncio
import re
import time
from datetime import datetime
from typing import Any
from uuid import uuid4

from magi.control.run_control import RunControl
from magi.i18n import t
from magi.runtime_trace.run_events import AgentRunEventType

from ..evidence import ToolExecutionEvidence
from ..tool_metadata import ToolEffectClass, resolve_tool_capability_metadata
from .run_input import AgentRunRequest
from .step_models import FunctionCallingStepOutcome, FunctionCallingStepState
from .step_tool_batch import FunctionCallingToolBatchExecutor
from .types import ToolCall, ToolCallResult

# An early transient failure gets one more attempt within the same wall clock
# deadline. A task that consumed the entire budget must not start another read.
_LOOKUP_BUDGET_SECONDS = 8.0
_TRANSIENT = {"TIMEOUT", "TOOL_TIMEOUT", "TEMPORARILY_UNAVAILABLE"}
_DENIED = {"ACCESS_DENIED", "AUTH_REQUIRED", "PERMISSION_DENIED", "POLICY_BLOCKED", "ROLE_NOT_ALLOWED"}
_UNAVAILABLE = {"CAPABILITY_UNAVAILABLE", "TOOL_NOT_FOUND", "UNKNOWN_TOOL", "TOOL_DISABLED"}
_PROTOCOL_TEXT = re.compile(
    r"""</?tool(?:_call|_result)?[\s>]|\bmemory_query\b|["'](?:tool_calls?|function|arguments)["']\s*:""",
    re.I,
)


def _message(key: str, **values: object) -> str:
    return str(t(f"chat.lookup.{key}", **values))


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


def _failure(result: ToolCallResult) -> str:
    if _timeout(result):
        return _message("timeout")
    if result.error_code in _DENIED:
        return _message("denied")
    if result.error_code in _UNAVAILABLE:
        return _message("unavailable")
    return _message("failed")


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


def _present(host: Any, result: ToolCallResult, state: FunctionCallingStepState) -> str:
    recall = _recall(result)
    if not recall:
        return _failure(result)
    coverage = recall.get("coverage")
    coverage = coverage if isinstance(coverage, dict) else {}
    reason = coverage.get("reason")
    archive = coverage.get("archive_coverage")
    incomplete = isinstance(archive, dict) and archive.get("status") in {"partial", "failed", "stale"}
    if _timeout(result):
        return _message("timeout")
    if recall.get("status") in {"conflicted", "ambiguous"}:
        return _message("ambiguous")
    if reason in {"unconfirmed_fact_subject", "unconfirmed_fact_attribute"}:
        return _message("incomplete" if incomplete else "missing")
    if recall.get("status") in {"failed", "error", "invalidated"}:
        return _message("failed")
    findings = recall.get("findings")
    if not isinstance(findings, list):
        return _message("failed")
    enough = (
        recall.get("status") == "found"
        and recall.get("answerability") == "sufficient"
        and recall.get("insufficient_evidence") is False
    )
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
                cancel_token=control.cancel_token,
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
                    cancel_token=control.cancel_token,
                    recent_messages=state.messages,
                ),
            ),
            timeout=remaining,
        )
    except asyncio.TimeoutError:
        return ToolCallResult(call.id, call.name, False, error_code="TIMEOUT")
    except Exception:
        # Never copy provider errors, paths or source data into the user reply.
        return ToolCallResult(call.id, call.name, False, error_code="EXECUTION_ERROR")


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
        and (request.user_id and request.user_id == request.turn.user_id)
        and request.session_id == request.turn.session_id
        and ("memory_query" in state.selected_tool_names or unsupported)
    ):
        return complete(_message("unavailable"))
    metadata = resolve_tool_capability_metadata(host.tool_registry, "memory_query")
    if metadata.effect_class != ToolEffectClass.READ_ONLY:
        return complete(_message("unavailable"))

    deadline = time.monotonic() + _LOOKUP_BUDGET_SECONDS
    for attempt in range(2):
        if await control.cancel_token.is_cancelled():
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
            return complete(_message("timeout"))
        result = await _attempt(host, state, request, control, call, deadline - started)
        finished = time.monotonic()
        if await control.cancel_token.is_cancelled() or result.error_code == "CANCELLED":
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
                         "elapsed_ms": round((finished - started) * 1000), "attempt": attempt + 1},
            )
        transient = result.error_code in _TRANSIENT or _timeout(result)
        if not transient or _recall(result).get("findings") or finished >= deadline:
            break
    return complete(_present(host, result, state))
