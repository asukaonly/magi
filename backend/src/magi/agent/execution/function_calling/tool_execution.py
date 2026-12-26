"""Tool and skill execution helpers for function-calling orchestration."""

from __future__ import annotations

import logging
import time
from typing import Any, cast

from ..plan_evidence import PlanEvidence
from ...cancel import CancelToken, null_cancel_token
from ._registered_tool_execution import _RegisteredToolExecutor
from ._skill_tool_execution import _SkillToolExecutor
from ._tool_execution_contracts import (
    _FunctionCallingToolExecutionHostProtocol,
    _RegisteredToolExecutionRequest,
    _SkillExecutionRequest,
    _cancelled_tool_call_result,
    _failed_tool_call_result,
)
from .types import ToolCall, ToolCallResult
from magi.skills.allowed_tools_rules import ToolRule
from magi.utils.model_context_messages import is_runtime_owned_context_message

logger = logging.getLogger(__name__)


_MEMORY_QUERY_CONTEXT_TURNS = 4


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
        if not isinstance(msg, dict) or is_runtime_owned_context_message(msg):
            continue
        role = str(msg.get("role") or "").strip()
        if not found_current_turn:
            found_current_turn = role == "user"
            continue
        if role not in {"user", "assistant"} or (role == "assistant" and msg.get("tool_calls")):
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
    """Freeze bounded dialogue before awaiting admission. Exclude runtime and tool content."""
    lines: list[str] = []
    remaining = 12_000
    for message in reversed(messages or ()):
        role = message.get("role")
        if (role not in {"user", "assistant"} or message.get("tool_calls")
                or is_runtime_owned_context_message(message)):
            continue
        content = message.get("content")
        if not isinstance(content, (str, list)):
            continue
        text = _coerce_message_text(content)
        if not text:
            continue
        prefix = f"{role}: "
        if remaining <= len(prefix):
            break
        lines.append(prefix + text[-(remaining - len(prefix)):])
        remaining -= len(lines[-1]) + 1
        if remaining <= 0 or len(lines) == 20:
            break
    return "\n".join(reversed(lines))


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
    plan_evidence: PlanEvidence | None = None,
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
        allow_memory_lookup=allow_memory_lookup and tool_name == "agent",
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
        plan_evidence: PlanEvidence | None = None,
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
            allow_memory_lookup=allow_memory_lookup,
            skill_preapproval_rules=skill_preapproval_rules,
        )

        if await request.token.is_cancelled():
            return _cancelled_tool_call_result(request)

        try:
            skill_result = await self._try_execute_skill_tool(request)
            if skill_result is not None:
                return skill_result

            role_result = self._reject_worker_owned_tool(request)
            if role_result is not None:
                return role_result

            return await _RegisteredToolExecutor(host).execute(request)

        except Exception as exc:
            logger.error("[FunctionCalling] Tool execution error: %s", exc)
            return _failed_tool_call_result(request, exc)

    async def _try_execute_skill_tool(
        self,
        request: _RegisteredToolExecutionRequest,
    ) -> ToolCallResult | None:
        if not request.tool_name.startswith("skill_"):
            return None
        skill_name = request.tool_name.removeprefix("skill_")
        return await self._execute_skill(
            skill_name=skill_name,
            arguments=request.arguments,
            user_id=request.user_id,
            execution_workspace=request.execution_workspace,
            session_id=request.session_id,
            turn_id=request.turn_id,
            tool_call_id=request.tool_call.id,
            iteration=request.iteration,
        )

    def _reject_worker_owned_tool(
        self,
        request: _RegisteredToolExecutionRequest,
    ) -> ToolCallResult | None:
        if request.tool_name != "todo_write":
            return None
        if not (
            str(request.execution_preset or "").startswith("worker_")
            or str(request.execution_agent_id or "").startswith("worker_")
        ):
            return None
        return ToolCallResult(
            tool_call_id=request.tool_call.id,
            tool_name=request.tool_name,
            success=False,
            error=(
                "todo_write is owned by the parent task agent; "
                "worker agents must report progress through worker results."
            ),
            error_code="ROLE_NOT_ALLOWED",
            execution_time=time.time() - request.start_time,
        )

    async def _execute_skill(
        self,
        skill_name: str,
        arguments: dict[str, Any],
        user_id: str,
        execution_workspace: str | None = None,
        session_id: str | None = None,
        turn_id: str | None = None,
        tool_call_id: str | None = None,
        iteration: int | None = None,
    ) -> ToolCallResult:
        """Execute a skill-backed tool call.

        Wraps execution in a ``skill_call`` span so the call appears in the
        trace chain alongside tool invocations, and publishes a
        ``SkillInvocationCompleted`` event for memory ingestion.
        """
        host = cast(_FunctionCallingToolExecutionHostProtocol, self)
        return await _SkillToolExecutor(host=host).execute(
            _SkillExecutionRequest(
                skill_name=skill_name,
                arguments=arguments,
                user_id=user_id,
                execution_workspace=execution_workspace,
                session_id=session_id,
                turn_id=turn_id,
                tool_call_id=tool_call_id,
                iteration=iteration,
            )
        )


__all__ = ["FunctionCallingToolExecutionMixin"]
