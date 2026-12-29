"""Permission-gateway helpers for function-calling execution."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Dict, Optional, Protocol, cast

from magi.control.permission import PermissionOutcome, ToolOrigin
from magi.core.tool_context import ToolExecutionContext
from magi.core.tool_scope import binds_approval_to_tool
from magi.skills.allowed_tools_rules import ToolRule, any_rule_matches

from ....tools.schema import ToolErrorCode
from ..tool_metadata import resolve_tool_capability_metadata
from .types import ToolCall, ToolCallResult

logger = logging.getLogger(__name__)


class _ToolRegistryProtocol(Protocol):
    def get_tool(self, tool_name: str) -> object | None: ...
    def get_tool_info(self, tool_name: str) -> dict[str, Any] | None: ...


class _PermissionHostProtocol(Protocol):
    permission_gateway: Any
    _permission_gateway_provider: Callable[[], Any] | None
    tool_registry: _ToolRegistryProtocol


@dataclass(slots=True)
class _PermissionGateRequest:
    tool_call: ToolCall
    tool_name: str
    arguments: Dict[str, Any]
    agent_id: str
    session_id: Optional[str]
    turn_id: Optional[str]
    workspace: Optional[str]
    execution_preset: str
    start_time: float


class FunctionCallingPermissionMixin:
    """Resolve and apply control-plane permission gates for tool calls."""

    def _resolve_permission_gateway(self) -> Any:
        host = cast(_PermissionHostProtocol, self)
        if host.permission_gateway is not None:
            return host.permission_gateway
        if host._permission_gateway_provider is None:
            raise RuntimeError("Permission gateway is not configured")
        gateway = host._permission_gateway_provider()
        if gateway is None:
            raise RuntimeError("Permission gateway provider returned no gateway")
        return gateway

    async def _gate_tool_call(
        self,
        *,
        tool_call: ToolCall,
        tool_name: str,
        arguments: Dict[str, Any],
        agent_id: str,
        session_id: Optional[str],
        turn_id: Optional[str],
        workspace: Optional[str],
        execution_preset: str,
        start_time: float,
        skill_preapproval_rules: tuple[ToolRule, ...],
        execution_context: ToolExecutionContext | None = None,
        memory_basis: str | None = None,
    ) -> Optional[ToolCallResult]:
        """Run the permission gateway; return a failure result if blocked."""
        host = cast(_PermissionHostProtocol, self)
        request = _PermissionGateRequest(
            tool_call=tool_call,
            tool_name=tool_name,
            arguments=arguments,
            agent_id=agent_id,
            session_id=session_id,
            turn_id=turn_id,
            workspace=workspace,
            execution_preset=execution_preset,
            start_time=start_time,
        )
        target = host.tool_registry.get_tool(tool_name) if binds_approval_to_tool(tool_name) else None
        if tool_name == "agent" and execution_context is not None:
            from pydantic import ValidationError

            from ..child_context import ChildLaunchContext
            from ...runtime_tools.agent_tool import AgentTool
            from ...workers.handoff import disclosure
            from ...workers.worker_launch_options import parse_worker_request

            tool = host.tool_registry.get_tool(tool_name)
            if isinstance(tool, AgentTool) and isinstance(execution_context, ChildLaunchContext):
                try:
                    transfer = disclosure(tool.coordinator, parse_worker_request(arguments), execution_context)
                except ValidationError:
                    return _permission_error_result(request, ValueError("Invalid assignment"))
                except PermissionError as exc:
                    return _permission_error_result(request, exc)
                if transfer is not None:
                    if execution_context.before_dispatch is not None:
                        try:
                            await execution_context.before_dispatch()
                        except (PermissionError, RuntimeError):
                            return _permission_error_result(request, PermissionError("The handoff source is unavailable"))
                    target, arguments = tool.coordinator, transfer.arguments
        tool_info = host.tool_registry.get_tool_info(tool_name) or {}
        tool_metadata = tool_info.get("metadata") or {}

        try:
            gate = self._resolve_permission_gateway()
            decision = await gate.gate(
                tool_name=tool_name,
                arguments=arguments,
                agent_id=agent_id,
                origin=_tool_origin(execution_preset),
                session_id=session_id,
                turn_id=turn_id,
                workspace=workspace,
                tool_is_dangerous=bool(tool_info.get("dangerous", False)),
                tool_effect_class=resolve_tool_capability_metadata(
                    host.tool_registry, tool_name, arguments=arguments
                ).effect_class.value,
                tool_risk_level=tool_metadata.get("permission_risk"),
                tool_risk_authoritative=bool(
                    tool_metadata.get("permission_risk_authoritative", False)
                ),
                skill_preapproved=any_rule_matches(skill_preapproval_rules, tool_name, arguments),
                memory_basis=memory_basis,
            )
        except Exception as exc:
            logger.error("[FunctionCalling] Permission gateway failed | error_type=%s", type(exc).__name__)
            return _permission_error_result(request, exc)

        if decision.allowed:
            if execution_context is not None and decision.source == "user":
                execution_context.confirm_invocation(tool_name, arguments, target=target)
            return None
        return _blocked_tool_result(request, decision)


def _tool_origin(execution_preset: str) -> ToolOrigin:
    if isinstance(execution_preset, str) and execution_preset.startswith("worker_"):
        return ToolOrigin.SUBAGENT
    if execution_preset.startswith("child_"):
        return ToolOrigin.SUBAGENT
    if execution_preset == "skill":
        return ToolOrigin.SKILL
    if execution_preset in {"background", "batch"}:
        return ToolOrigin.BACKGROUND
    return ToolOrigin.CHAT


def _permission_error_result(
    request: _PermissionGateRequest,
    exc: Exception,
) -> ToolCallResult:
    return ToolCallResult(
        tool_call_id=request.tool_call.id,
        tool_name=request.tool_name,
        success=False,
        error=f"permission gateway error: {exc}",
        error_code=ToolErrorCode.PERMISSION_DENIED.value,
        execution_time=time.time() - request.start_time,
    )


def _blocked_tool_result(
    request: _PermissionGateRequest,
    decision: Any,
) -> ToolCallResult:
    logger.info(
        "[FunctionCalling] permission blocked tool=%s outcome=%s source=%s",
        request.tool_name,
        decision.outcome.value,
        decision.source,
    )
    return ToolCallResult(
        tool_call_id=request.tool_call.id,
        tool_name=request.tool_name,
        success=False,
        error=_blocked_tool_message(decision),
        error_code=ToolErrorCode.PERMISSION_DENIED.value,
        execution_time=time.time() - request.start_time,
    )


def _blocked_tool_message(decision: Any) -> str:
    if decision.outcome is PermissionOutcome.KILL_LISTED:
        return (
            f"This invocation is blocked by the system safety fuse: "
            f"{decision.reason or 'kill-listed pattern'}. Rephrase your "
            f"approach -- do not retry this exact command."
        )
    if decision.outcome is PermissionOutcome.TIMED_OUT:
        return (
            "The user did not respond to the permission prompt in time; "
            "the call was not executed. Ask the user how they want to proceed."
        )
    if decision.outcome is PermissionOutcome.DENIED:
        return _denied_tool_message(decision)
    return f"permission gateway blocked the call ({decision.outcome.value})"


def _denied_tool_message(decision: Any) -> str:
    if decision.source == "plan_mode":
        return decision.reason or "plan mode is active: only read-only tools are allowed"
    return (
        "The user denied this tool invocation"
        + (f": {decision.reason}" if decision.reason else "")
        + ". Respect the decision and choose a different approach."
    )
