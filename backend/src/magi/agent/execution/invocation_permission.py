"""Shared permission inputs for direct commands and model-proposed tool calls."""

from __future__ import annotations

from typing import Any, Protocol

from magi.control.permission import PermissionDecision, PermissionGateway, ToolOrigin
from magi.control.permission.contracts import EMPTY_PERMISSION_EVIDENCE, PermissionEvidence
from magi.core.tool_context import ToolExecutionContext
from magi.core.tool_scope import binds_approval_to_tool
from magi.tools.recipient_binding import RecipientRegistry, pin_recipient

from .tool_metadata import resolve_tool_capability_metadata


class PermissionToolRegistry(RecipientRegistry, Protocol):
    def get_tool_info(self, tool_name: str) -> dict[str, Any] | None: ...


async def authorize_tool(
    gateway: PermissionGateway,
    registry: PermissionToolRegistry,
    *,
    tool_name: str,
    arguments: dict[str, Any],
    agent_id: str,
    origin: ToolOrigin,
    session_id: str | None,
    turn_id: str | None,
    workspace: str | None,
    context: ToolExecutionContext | None,
    target: object | None = None,
    skill_preapproved: bool = False,
    evidence: PermissionEvidence = EMPTY_PERMISSION_EVIDENCE,
) -> PermissionDecision:
    """Evaluate the final arguments and bind fresh approval to the actual recipient."""
    if target is None and (binds_approval_to_tool(tool_name, arguments) or tool_name in {"bash", "powershell"}):
        target = registry.get_tool(tool_name)
    if context is not None:
        pin_recipient(registry, tool_name, arguments, context)
    info = registry.get_tool_info(tool_name) or {}
    metadata = info.get("metadata") or {}
    decision = await gateway.gate(
        tool_name=tool_name,
        arguments=arguments,
        agent_id=agent_id,
        origin=origin,
        session_id=session_id,
        turn_id=turn_id,
        workspace=workspace,
        tool_is_dangerous=bool(info.get("dangerous", False)),
        tool_effect_class=resolve_tool_capability_metadata(
            registry, tool_name, arguments=arguments,
        ).effect_class.value,
        tool_risk_level=metadata.get("permission_risk"),
        tool_risk_authoritative=bool(metadata.get("permission_risk_authoritative", False)),
        skill_preapproved=skill_preapproved,
        evidence=evidence,
    )
    if context is not None and decision.allowed and decision.source == "user":
        context.confirm_invocation(tool_name, arguments, target=target)
    return decision
