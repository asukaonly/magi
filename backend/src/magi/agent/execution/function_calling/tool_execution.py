"""Tool and skill execution helpers for function-calling orchestration."""

from __future__ import annotations

from magi.core.tool_scope import run_allows_tool

import json
import logging
import time
from typing import Any, cast

from ..evidence import ToolExecutionEvidence
from ..plan_evidence import PlanEvidence
from magi.control.cancel import CancelToken, null_cancel_token
from ._registered_tool_execution import _RegisteredToolExecutor
from ._skill_tool_execution import _SkillToolExecutor
from ._tool_execution_contracts import (
    _FunctionCallingToolExecutionHostProtocol,
    _RegisteredToolExecutionRequest,
    _cancelled_tool_call_result,
    _failed_tool_call_result,
)
from .types import ToolCall, ToolCallResult
from magi.skills.allowed_tools_rules import ToolRule
from magi.utils.model_context_messages import is_dialogue_message

logger = logging.getLogger(__name__)


_MEMORY_QUERY_CONTEXT_TURNS = 4
_PARENT_DIALOGUE_MAX_MESSAGES = 20
_PARENT_DIALOGUE_MAX_CHARS = 12_000


def _coerce_message_text(content: Any) -> str:
    """Best-effort flatten LLM message content into a plain string.

    Conversation history may carry either ``str`` content or a list of
    structured blocks (text / image). The indexical resolver only needs
    the textual portion so we join text blocks and drop the rest.
    """
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if not isinstance(block, dict):
                continue
            if str(block.get("type") or "").strip() != "text":
                continue
            text_value = str(block.get("text") or "").strip()
            if text_value:
                parts.append(text_value)
        return "\n".join(parts).strip()
    return str(content or "").strip()


def _inject_memory_query_context(
    tool_name: str,
    parameters: dict[str, Any],
    recent_messages: list[dict[str, Any]] | None,
) -> dict[str, Any]:
    """Anchor indexical recall in prior dialogue without mutating the tool call."""
    if tool_name != "memory_query":
        return parameters
    if parameters.get("conversation_context"):
        return parameters
    if not recent_messages:
        return parameters

    # Runtime layers use the user role and can also follow the current
    # question during a retry. Ignore them before locating the cutoff.
    found_current_turn = False
    enriched_turns: list[dict[str, Any]] = []
    for msg in reversed(recent_messages):
        if not isinstance(msg, dict) or not is_dialogue_message(msg):
            continue
        role = str(msg.get("role") or "").strip()
        if not found_current_turn:
            found_current_turn = role == "user"
            continue
        text = _coerce_message_text(msg.get("content"))
        if not text:
            continue
        timestamp_raw = msg.get("timestamp", 0.0)
        try:
            timestamp_value = float(timestamp_raw)
        except (TypeError, ValueError):
            timestamp_value = 0.0
        enriched_turns.append(
            {
                "role": role,
                "content": text,
                "timestamp": timestamp_value,
            }
        )
        if len(enriched_turns) == _MEMORY_QUERY_CONTEXT_TURNS:
            break

    if not enriched_turns:
        return parameters

    enriched = dict(parameters)
    enriched["conversation_context"] = enriched_turns[::-1]
    return enriched


def _parent_dialogue(messages: list[dict[str, Any]] | None) -> str:
    """Freeze a suffix of complete, attributed dialogue without expanding child access."""
    records: list[str] = []
    remaining = _PARENT_DIALOGUE_MAX_CHARS - 2  # Array brackets.
    complete_count = 0
    for message in reversed(messages or ()):
        if not is_dialogue_message(message):
            continue
        role = message["role"]
        content = message.get("content")
        text = _coerce_message_text(content) if isinstance(content, (str, list)) else ""
        if not text:
            if role == "user":
                break
            continue
        record = json.dumps({"role": role, "content": text}, ensure_ascii=False, separators=(",", ":"))
        remaining -= len(record) + (1 if records else 0)
        if remaining < 0:
            break
        records.append(record)
        if role == "user":
            complete_count = len(records)
        if len(records) == _PARENT_DIALOGUE_MAX_MESSAGES:
            break
    return "[" + ",".join(reversed(records[:complete_count])) + "]" if complete_count else ""


def _prepare_registered_tool_execution_request(
    *,
    host: _FunctionCallingToolExecutionHostProtocol,
    tool_call: ToolCall,
    user_id: str,
    session_id: str | None,
    turn_id: str | None,
    execution_preset: str,
    execution_agent_id: str,
    execution_workspace: str | None,
    run_id: str,
    run_revision: int,
    reasoning_policy: Any = None,
    reasoning_state: Any = None,
    user_message: str | None,
    iteration: int | None,
    cancel_token: CancelToken | None,
    recent_messages: list[dict[str, Any]] | None,
    skill_preapproval_rules: tuple[ToolRule, ...],
    discovery_exclusions: frozenset[str] = frozenset(),
    plan_evidence: PlanEvidence | None = None,
    evidence: tuple[ToolExecutionEvidence, ...] = (),
    instruction_version: int = 0,
    allow_memory_lookup: bool = False,
) -> _RegisteredToolExecutionRequest:
    start_time = time.time()
    token = cancel_token if cancel_token is not None else null_cancel_token()
    tool_name = tool_call.name
    resolver = getattr(host.tool_registry, "resolve_tool_name", None)
    canonical = resolver(tool_name) if callable(resolver) else tool_name
    if isinstance(canonical, str):
        tool_name = canonical
    arguments = tool_call.arguments if isinstance(tool_call.arguments, dict) else {}
    arguments = _inject_memory_query_context(tool_name, arguments, recent_messages)
    return _RegisteredToolExecutionRequest(
        discovery_exclusions=discovery_exclusions,
        allow_memory_lookup=allow_memory_lookup,
        evidence=evidence,
        instruction_version=instruction_version,
        verify_plan_item=plan_evidence if tool_name == "todo_write" else None,
        parent_dialogue=_parent_dialogue(recent_messages) if tool_name == "agent" else "",
        tool_call=tool_call,
        tool_name=tool_name,
        arguments=arguments,
        user_id=user_id,
        session_id=session_id,
        turn_id=turn_id,
        execution_preset=execution_preset,
        execution_agent_id=execution_agent_id,
        execution_workspace=execution_workspace,
        run_id=run_id,
        run_revision=run_revision,
        reasoning_policy=reasoning_policy,
        reasoning_state=reasoning_state,
        user_message=user_message,
        iteration=iteration,
        start_time=start_time,
        token=token,
        workspace_root=host._resolve_execution_workspace(execution_workspace),
        skill_preapproval_rules=skill_preapproval_rules,
    )


class FunctionCallingToolExecutionMixin:
    """Execute concrete tool calls and skill-backed tools."""

    async def _execute_tool_call(
        self,
        tool_call: ToolCall,
        user_id: str,
        session_id: str | None,
        turn_id: str | None,
        execution_preset: str,
        execution_agent_id: str,
        execution_workspace: str | None,
        run_id: str,
        run_revision: int = 0,
        reasoning_policy: Any = None,
        reasoning_state: Any = None,
        user_message: str | None = None,
        iteration: int | None = None,
        cancel_token: CancelToken | None = None,
        recent_messages: list[dict[str, Any]] | None = None,
        skill_preapproval_rules: tuple[ToolRule, ...] = (),
        discovery_exclusions: frozenset[str] = frozenset(),
        plan_evidence: PlanEvidence | None = None,
        evidence: tuple[ToolExecutionEvidence, ...] = (),
        instruction_version: int = 0,
        allow_memory_lookup: bool = False,
    ) -> ToolCallResult:
        """Execute a single tool call."""
        host = cast(_FunctionCallingToolExecutionHostProtocol, self)
        request = _prepare_registered_tool_execution_request(
            host=host,
            tool_call=tool_call,
            user_id=user_id,
            session_id=session_id,
            turn_id=turn_id,
            execution_preset=execution_preset,
            execution_agent_id=execution_agent_id,
            execution_workspace=execution_workspace,
            run_id=run_id,
            run_revision=run_revision,
            reasoning_policy=reasoning_policy,
            reasoning_state=reasoning_state,
            user_message=user_message,
            iteration=iteration,
            cancel_token=cancel_token,
            recent_messages=recent_messages,
            plan_evidence=plan_evidence,
            evidence=evidence,
            instruction_version=instruction_version,
            discovery_exclusions=discovery_exclusions,
            allow_memory_lookup=allow_memory_lookup,
            skill_preapproval_rules=skill_preapproval_rules,
        )

        if await request.token.is_cancelled():
            return _cancelled_tool_call_result(request)

        try:
            if not run_allows_tool(request.execution_preset, request.tool_name, memory=allow_memory_lookup):
                return ToolCallResult(
                    tool_call_id=request.tool_call.id,
                    tool_name=request.tool_name,
                    success=False,
                    error=f"{request.tool_name} is not available in this run.",
                    error_code="ROLE_NOT_ALLOWED",
                    execution_time=time.time() - request.start_time,
                )
            if request.tool_name.startswith("skill_"):
                return await _SkillToolExecutor(host).execute(request)

            return await _RegisteredToolExecutor(host).execute(request)

        except Exception as exc:
            logger.error("[FunctionCalling] Tool execution error | error_type=%s", type(exc).__name__)
            return _failed_tool_call_result(request, exc)


__all__ = ["FunctionCallingToolExecutionMixin"]
