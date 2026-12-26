from __future__ import annotations

import asyncio
from copy import deepcopy
from typing import Any, Optional, Protocol

from jsonschema import SchemaError, ValidationError

from magi_plugin_sdk.permissions import RiskLevel
from magi_plugin_sdk.tools import (
    Tool,
    ToolErrorCode,
    ToolResult,
    ToolSchema,
)

from magi.core.json_schema import compile_local_schema, validate_json
from magi.core.tool_context import ToolExecutionContext

from .log_security import redact_mcp_log_text


class _ManagerProto(Protocol):
    async def call_remote(
        self, server_id: str, tool_name: str, args: dict
    ) -> Any: ...


def _infer_risk(annotations: dict | None, override) -> tuple[RiskLevel, str, bool]:
    """Translate MCP hints into Magi's host-owned permission vocabulary.

    MCP annotations are descriptive hints, not an authorization boundary. A
    local override is therefore authoritative, while remote annotations remain
    inputs that host-side classifier rules may promote.
    """

    if override is not None and override.risk is not None:
        return RiskLevel(override.risk), "local_override", True

    if not annotations:
        return RiskLevel.HIGH, "missing_annotations", False

    read_only = annotations.get("readOnlyHint") is True
    destructive = annotations.get("destructiveHint")
    if read_only and destructive is True:
        return RiskLevel.HIGH, "conflicting_annotations", False
    if read_only:
        return RiskLevel.LOW, "read_only_hint", False
    if destructive is True:
        return RiskLevel.DESTRUCTIVE, "destructive_hint", False
    if destructive is False:
        return RiskLevel.MEDIUM, "additive_update_hint", False
    return RiskLevel.HIGH, "ambiguous_annotations", False


def build_adapter_class(
    server_id: str,
    remote: dict,
    manager: Optional[_ManagerProto],
    call_timeout_ms: int,
    override,
) -> type[Tool]:
    remote_name = remote["name"]
    qualified_name = f"mcp__{server_id}__{remote_name}"
    description = remote.get("description") or ""
    annotations = remote.get("annotations")
    if annotations is not None and not isinstance(annotations, dict):
        raise ValueError("Invalid MCP tool annotations")
    input_schema = deepcopy(remote.get("inputSchema"))
    if not isinstance(input_schema, dict) or input_schema.get("type") != "object":
        raise ValueError("MCP inputSchema must declare an object")
    try:
        validator = compile_local_schema(input_schema)
    except (TypeError, SchemaError, RecursionError) as exc:
        raise ValueError("Invalid MCP input schema") from exc
    risk, risk_source, risk_authoritative = _infer_risk(annotations, override)
    dangerous = risk >= RiskLevel.HIGH
    trusted_read = override is not None and override.effect == "read_only" and risk < RiskLevel.HIGH

    metadata: dict[str, Any] = {
        "mcp_server_id": server_id,
        "mcp_tool_name": remote_name,
        "permission_risk": risk.value,
        "permission_risk_source": risk_source,
        "permission_risk_authoritative": risk_authoritative,
    }

    schema = ToolSchema(
        name=qualified_name,
        description=description,
        category="mcp",
        timeout=call_timeout_ms / 1000,
        input_schema=input_schema,
        dangerous=dangerous,
        effect_class="read_only" if trusted_read else "unknown",
        effect_replay_policy="read_only" if trusted_read else "unknown",
        metadata=metadata,
    )

    class _Adapter(Tool):
        def _init_schema(self) -> None:
            self.schema = schema.model_copy(deep=True)

        async def validate_parameters(self, parameters: dict[str, Any]) -> tuple[bool, str | None]:
            try:
                validate_json(validator, parameters)
            except ValidationError as exc:
                # Report the failed constraint without serializing user data.
                return False, f"MCP input violates {exc.validator}"
            except (ValueError, TypeError, RecursionError):
                return False, "MCP input cannot be validated against the registered schema"
            return True, None

        async def execute(
            self, parameters: dict, context: ToolExecutionContext,
        ) -> ToolResult:
            if context.execution_preset != "chat" or not context.consume_confirmation(
                qualified_name, parameters, target=self,
            ):
                return ToolResult(
                    success=False, error_code=ToolErrorCode.POLICY_BLOCKED.value,
                    error="A remote tool requires user approval for this exact operation and active server.",
                )
            if manager is None:
                return ToolResult(
                    success=False, error_code=ToolErrorCode.EXECUTION_ERROR.value,
                    error="MCP connection is unavailable.", metadata={"effect_state": "none"},
                )
            try:
                result = await manager.call_remote(server_id, remote_name, parameters)
            except asyncio.TimeoutError:
                raise
            except Exception as exc:
                return ToolResult(
                    success=False,
                    error=redact_mcp_log_text(exc),
                    error_code=ToolErrorCode.EXECUTION_ERROR.value,
                )
            if isinstance(result, dict) and result.get("isError"):
                return ToolResult(
                    success=False,
                    error=redact_mcp_log_text(_extract_text(result)),
                    error_code=ToolErrorCode.EXECUTION_ERROR.value,
                )
            output = redact_mcp_log_text(_extract_text(result)) or ""
            return ToolResult(
                success=True,
                data=result,
                metadata={"output": output},
            )

    _Adapter.__name__ = f"MCPAdapter_{server_id}_{remote_name}"
    return _Adapter


def _extract_text(result: Any) -> str:
    if not isinstance(result, dict):
        return str(result)
    parts = result.get("content") or []
    out: list[str] = []
    for p in parts:
        if isinstance(p, dict) and p.get("type") == "text":
            out.append(p.get("text", ""))
    return "\n".join(out) if out else ""
