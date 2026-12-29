"""Run user-invocable commands and persist them in the chat timeline.

An accepted invocation produces two transcript messages.

1. A ``user`` message with ``message_kind="command_invocation"`` carrying the
   original ``/cmd k=v`` text in ``content_text`` and the parsed call shape
   (tool name, arguments) in ``payload_json["command"]``.
2. A ``message_kind="command_result"`` message with the tool output in
   ``content_text`` and metadata in ``payload_json["command_result"]``
   (success, error_code, execution_time, invoked_command).

The shared invocation service admits effects and runs the permission check
on the final arguments. Commands carry no implicit approval.
"""

from __future__ import annotations

import json
import logging
import time
import uuid
from dataclasses import dataclass, replace
from typing import Any, Awaitable, Callable, Protocol

from magi_plugin_sdk.tools import (
    ToolErrorCode,
    ToolResult,
)

from magi.agent.execution.invocation_permission import authorize_tool
from magi.agent.execution.tool_effects import ToolEffectReceipt, ToolEffectState
from magi.agent.execution.tool_invocation_service import (
    InvocationContext,
    ToolCall,
    ToolEffectLedgerError,
    ToolInvocationService,
)
from magi.control.permission import ToolOrigin
from magi.events.domain_payloads import TaskContext
from magi.chat.provider import require_chat_surface_write_service
from ..core.tool_context import ToolExecutionContext
from ..tools.capabilities import build_tool_capabilities
from ..tools.registry import ToolRegistry
from .resolver import UserInvocableResolver, get_default_resolver

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class CommandRunResult:
    success: bool
    message_id: str
    invocation_message_id: str
    output_text: str
    error: str | None = None
    error_code: str | None = None
    execution_time_ms: int = 0


@dataclass(frozen=True, slots=True)
class _CommandCall:
    user_id: str
    session_id: str
    tool_name: str
    arguments: dict[str, Any]
    invocation_text: str
    agent_id: str
    workspace: str | None
    turn_id: str
    invocation_message_id: str


class CommandTranscriptWriter(Protocol):
    async def append_command_invocation(
        self,
        *,
        user_id: str,
        session_id: str,
        turn_id: str,
        tool_name: str,
        arguments: dict[str, Any],
        invocation_text: str,
    ) -> str: ...

    async def append_command_result(
        self,
        *,
        user_id: str,
        session_id: str,
        turn_id: str,
        invocation_message_id: str,
        tool_name: str,
        arguments: dict[str, Any],
        output_text: str,
        success: bool,
        error: str | None,
        error_code: str | None,
        execution_time_ms: int,
        invocation_text: str | None = None,
    ) -> str: ...


class CommandRunner:
    def __init__(
        self,
        *,
        registry: ToolRegistry,
        resolver: UserInvocableResolver | None = None,
        permission_gateway_provider: Callable[[], Any] | None = None,
        transcript_writer: CommandTranscriptWriter | None = None,
    ) -> None:
        self._registry = registry
        self._service = ToolInvocationService(registry, require_effect_ledger=True)
        self._resolver = resolver or get_default_resolver()
        self._permission_gateway_provider = permission_gateway_provider
        self._transcript_writer = transcript_writer

    async def run_tool_command(
        self,
        *,
        user_id: str,
        session_id: str,
        tool_name: str,
        arguments: dict[str, Any],
        invocation_text: str,
        agent_id: str | None = None,
        workspace: str | None = None,
    ) -> CommandRunResult:
        preflight_failure = await self._preflight_tool_command(
            user_id=user_id,
            session_id=session_id,
            tool_name=tool_name,
            arguments=arguments,
            invocation_text=invocation_text,
        )
        if preflight_failure is not None:
            return preflight_failure

        turn_id = f"cmd_{uuid.uuid4().hex[:16]}"
        invocation_message_id = await self._append_invocation_message(
            user_id=user_id,
            session_id=session_id,
            turn_id=turn_id,
            tool_name=tool_name,
            arguments=arguments,
            invocation_text=invocation_text,
        )
        call = _CommandCall(
            user_id=user_id,
            session_id=session_id,
            tool_name=tool_name,
            arguments=arguments,
            invocation_text=invocation_text,
            agent_id=agent_id or user_id,
            workspace=workspace,
            turn_id=turn_id,
            invocation_message_id=invocation_message_id,
        )

        return await self._execute_and_record(call)

    async def _preflight_tool_command(
        self,
        *,
        user_id: str,
        session_id: str,
        tool_name: str,
        arguments: dict[str, Any],
        invocation_text: str,
    ) -> CommandRunResult | None:
        if not self._resolver.is_user_invocable(self._registry, tool_name):
            return await self._record_failure(
                user_id=user_id,
                session_id=session_id,
                tool_name=tool_name,
                arguments=arguments,
                invocation_text=invocation_text,
                error=f"Tool {tool_name!r} is not user-invocable.",
                error_code=ToolErrorCode.PERMISSION_DENIED.value,
            )
        if self._registry.get_tool_info(tool_name) is None:
            return await self._record_failure(
                user_id=user_id,
                session_id=session_id,
                tool_name=tool_name,
                arguments=arguments,
                invocation_text=invocation_text,
                error=f"Tool {tool_name!r} is unavailable.",
                error_code=ToolErrorCode.TOOL_NOT_FOUND.value,
            )
        return None

    def _execution_context(
        self,
        call: _CommandCall,
        before_dispatch: Callable[[], Awaitable[None]],
    ) -> ToolExecutionContext:
        return ToolExecutionContext(
            agent_id=call.agent_id,
            execution_preset="chat",
            before_dispatch=before_dispatch,
            workspace=call.workspace or "",
            env_vars={
                "role": "user", "user_id": call.user_id,
                "session_id": call.session_id, "turn_id": call.turn_id,
                "trace_tool_call_id": call.invocation_message_id,
            },
            permissions=["authenticated", "dangerous_tools"],
            enabled_features=[],
            capabilities=build_tool_capabilities(),
        )

    async def _authorize(
        self, call: _CommandCall, context: ToolExecutionContext,
    ) -> ToolResult | None:
        try:
            gateway = self._permission_gateway_provider() if self._permission_gateway_provider else None
            if gateway is None:
                return _denied("Permission gateway unavailable.")
            decision = await authorize_tool(
                gateway, self._registry,
                tool_name=call.tool_name,
                arguments=call.arguments,
                agent_id=call.agent_id,
                origin=ToolOrigin.CHAT,
                session_id=call.session_id,
                turn_id=call.turn_id,
                workspace=call.workspace,
                context=context,
            )
        except Exception as exc:
            logger.warning("Command permission check failed error_type=%s", type(exc).__name__)
            return _denied("Permission check failed.")
        return None if decision.allowed else _denied(decision.reason or "Permission denied.")

    async def _execute_and_record(self, call: _CommandCall) -> CommandRunResult:
        started = time.monotonic()
        target = self._registry.get_tool(call.tool_name)
        receipt = ToolEffectReceipt()
        effective = call

        def still_available() -> bool:
            return (
                target is not None
                and self._registry.get_tool(call.tool_name) is target
                and self._resolver.is_user_invocable(self._registry, call.tool_name)
                and self._registry.get_tool_info(call.tool_name) is not None
            )

        async def recheck() -> None:
            if not still_available():
                raise PermissionError("The command is no longer available")

        async def authorize(request: ToolCall) -> ToolResult | None:
            nonlocal effective
            if not still_available():
                return _denied("The command is no longer available.")
            effective = replace(call, tool_name=request.name, arguments=dict(request.args))
            return await self._authorize(effective, context)

        context = self._execution_context(call, recheck)
        try:
            result = await self._service.invoke(
                ToolCall(name=call.tool_name, args=call.arguments),
                InvocationContext(
                    tool_category="external_tool",
                    task_context=TaskContext(
                        session_id=call.session_id, turn_id=call.turn_id,
                        user_id=call.user_id, task_id=None,
                    ),
                    execution_context=context,
                    authorize_call=authorize,
                    effect_receipt=receipt,
                    trigger="user",
                ),
            )
        except Exception as exc:
            logger.error("Command failed tool=%s error_type=%s", call.tool_name, type(exc).__name__)
            result = ToolResult(
                success=False,
                error="Command could not be completed.",
                error_code=ToolErrorCode.EXECUTION_ERROR.value,
            )
            if isinstance(exc, ToolEffectLedgerError):
                receipt.state = ToolEffectState.UNCERTAIN
        if receipt.state is ToolEffectState.UNCERTAIN or result.error_code == "TOOL_EFFECT_UNCERTAIN":
            result = ToolResult(
                success=False, error="Command outcome is unknown. Check the target before trying again.",
                error_code="TOOL_EFFECT_UNCERTAIN",
            )
        return await self._append_call_result(
            effective,
            output_text=_extract_text(result),
            success=result.success,
            error=result.error,
            error_code=result.error_code,
            execution_time_ms=int((time.monotonic() - started) * 1000),
        )

    async def _append_call_result(
        self,
        call: _CommandCall,
        *,
        output_text: str,
        success: bool,
        error: str | None,
        error_code: str | None,
        execution_time_ms: int,
    ) -> CommandRunResult:
        return await self._append_result_message(
            user_id=call.user_id,
            session_id=call.session_id,
            turn_id=call.turn_id,
            invocation_message_id=call.invocation_message_id,
            tool_name=call.tool_name,
            arguments=call.arguments,
            output_text=output_text,
            success=success,
            error=error,
            error_code=error_code,
            execution_time_ms=execution_time_ms,
        )

    async def _append_invocation_message(
        self,
        *,
        user_id: str,
        session_id: str,
        turn_id: str,
        tool_name: str,
        arguments: dict[str, Any],
        invocation_text: str,
    ) -> str:
        return await self._writer().append_command_invocation(
            user_id=user_id,
            session_id=session_id,
            turn_id=turn_id,
            tool_name=tool_name,
            arguments=arguments,
            invocation_text=invocation_text,
        )

    async def _append_result_message(
        self,
        *,
        user_id: str,
        session_id: str,
        turn_id: str,
        invocation_message_id: str,
        tool_name: str,
        arguments: dict[str, Any],
        output_text: str,
        success: bool,
        error: str | None,
        error_code: str | None,
        execution_time_ms: int,
        invocation_text: str | None = None,
    ) -> CommandRunResult:
        message_id = await self._writer().append_command_result(
            user_id=user_id,
            session_id=session_id,
            turn_id=turn_id,
            invocation_message_id=invocation_message_id,
            tool_name=tool_name,
            arguments=arguments,
            output_text=output_text,
            success=success,
            error=error,
            error_code=error_code,
            execution_time_ms=execution_time_ms,
            invocation_text=invocation_text,
        )
        return CommandRunResult(
            success=success,
            message_id=message_id,
            invocation_message_id=invocation_message_id,
            output_text=output_text,
            error=error,
            error_code=error_code,
            execution_time_ms=execution_time_ms,
        )

    async def _record_failure(
        self,
        *,
        user_id: str,
        session_id: str,
        tool_name: str,
        arguments: dict[str, Any],
        invocation_text: str,
        error: str,
        error_code: str,
    ) -> CommandRunResult:
        # Failure cases write only the result message (no invocation row,
        # because tool wasn't actually started). The frontend chip can still
        # show the attempted call from payload_json.
        turn_id = f"cmd_{uuid.uuid4().hex[:16]}"
        return await self._append_result_message(
            user_id=user_id,
            session_id=session_id,
            turn_id=turn_id,
            invocation_message_id="",
            tool_name=tool_name,
            arguments=arguments,
            output_text=error,
            success=False,
            error=error,
            error_code=error_code,
            execution_time_ms=0,
            invocation_text=invocation_text,
        )

    def _writer(self) -> CommandTranscriptWriter:
        if self._transcript_writer is None:
            self._transcript_writer = require_chat_surface_write_service()
        return self._transcript_writer


def _extract_text(result: ToolResult) -> str:
    if result is None:
        return ""
    if not result.success and result.error:
        return result.error
    data = getattr(result, "data", None)
    if isinstance(data, str):
        return data
    if isinstance(data, dict):
        # Common Magi pattern: data["output"] or data["text"].
        for key in ("output", "text", "content"):
            value = data.get(key)
            if isinstance(value, str) and value:
                return value
        try:
            return json.dumps(data, ensure_ascii=False, indent=2)
        except (TypeError, ValueError):
            return str(data)
    if isinstance(data, list):
        try:
            return json.dumps(data, ensure_ascii=False, indent=2)
        except (TypeError, ValueError):
            return str(data)
    metadata_output = (result.metadata or {}).get("output")
    if isinstance(metadata_output, str) and metadata_output:
        return metadata_output
    return ""


def _denied(reason: str) -> ToolResult:
    return ToolResult(success=False, error=reason, error_code=ToolErrorCode.PERMISSION_DENIED.value)
