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
from copy import deepcopy
from dataclasses import replace
from typing import Any, Awaitable, Callable

from magi_plugin_sdk.tools import (
    ToolErrorCode,
    ToolResult,
)

from magi.agent.execution.invocation_permission import authorize_tool
from magi.agent.execution.action_binding import ToolEffectReceipt
from magi.tools.effect_ledger import ToolEffectState
from magi.agent.execution.tool_invocation_service import (
    InvocationContext,
    ToolCall,
    ToolEffectLedgerError,
    ToolInvocationService,
)
from magi.control.permission import ToolOrigin
from magi.events.domain_payloads import TaskContext
from magi.chat.command_transcript import CommandSubmission, CommandTranscript
from magi.chat.errors import ChatMessageConflictError, ChatTurnConflictError
from magi.core.command_models import CommandConflict, CommandRunResult
from ..core.tool_context import ToolExecutionContext
from ..tools.capabilities import build_tool_capabilities
from ..tools.registry import ToolRegistry
from ..tools.registry_index import ToolRegistration
from .resolver import UserInvocableResolver, get_default_resolver

logger = logging.getLogger(__name__)


class CommandRunner:
    def __init__(
        self,
        *,
        registry: ToolRegistry,
        resolver: UserInvocableResolver | None = None,
        permission_gateway_provider: Callable[[], Any] | None = None,
        transcript: CommandTranscript,
    ) -> None:
        self._registry = registry
        self._service = ToolInvocationService(registry)
        self._resolver = resolver or get_default_resolver()
        self._permission_gateway_provider = permission_gateway_provider
        self._transcript = transcript

    async def run_tool_command(
        self,
        *,
        idempotency_key: str,
        user_id: str,
        session_id: str,
        tool_name: str,
        arguments: dict[str, Any],
        invocation_text: str,
        agent_id: str | None = None,
        workspace: str | None = None,
    ) -> CommandRunResult:
        command = CommandSubmission(
            user_id=user_id, session_id=session_id, idempotency_key=idempotency_key,
            tool_name=tool_name, arguments=deepcopy(arguments), invocation_text=invocation_text,
            agent_id=agent_id or user_id, workspace=workspace,
        )
        try:
            target = self._registry.lookup_registration(command.tool_name)
            recorded = await self._transcript.claim(command, self._preflight(command))
            if recorded is not None:
                return recorded
            return await self._execute_and_record(command, target)
        except (ChatMessageConflictError, ChatTurnConflictError) as exc:
            raise CommandConflict("Command identity or session is no longer available") from exc

    def _preflight(self, call: CommandSubmission) -> CommandRunResult | None:
        if not self._resolver.is_user_invocable(self._registry, call.tool_name):
            reason = f"Tool {call.tool_name!r} is not user-invocable."
            code = ToolErrorCode.PERMISSION_DENIED
        elif self._registry.get_tool_info(call.tool_name) is None:
            reason = f"Tool {call.tool_name!r} is unavailable."
            code = ToolErrorCode.TOOL_NOT_FOUND
        else:
            return None
        return CommandRunResult(
            success=False, message_id=call.entry_id, invocation_message_id=None, output=reason,
            error=reason, error_code=code.value, execution_time_ms=0,
        )

    def _execution_context(
        self,
        call: CommandSubmission,
        before_dispatch: Callable[[], Awaitable[None]],
    ) -> ToolExecutionContext:
        return ToolExecutionContext(
            agent_id=call.agent_id,
            execution_preset="chat", call_trigger="user",
            before_dispatch=before_dispatch,
            workspace=call.workspace or "",
            env_vars={
                "role": "user", "user_id": call.user_id,
                "session_id": call.session_id, "turn_id": call.turn_id,
                "trace_tool_call_id": call.entry_id,
            },
            permissions=["authenticated", "dangerous_tools"],
            enabled_features=[],
            capabilities=build_tool_capabilities(),
        )

    async def _authorize(
        self, call: CommandSubmission, context: ToolExecutionContext,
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

    async def _execute_and_record(
        self, call: CommandSubmission, target: ToolRegistration | None,
    ) -> CommandRunResult:
        started = time.monotonic()
        receipt = ToolEffectReceipt()
        effective = call

        def still_available() -> bool:
            return (
                target is not None
                and self._registry.lookup_registration(call.tool_name) is target
                and self._resolver.is_user_invocable(self._registry, call.tool_name)
                and self._registry.get_tool_info(call.tool_name) is not None
            )

        async def recheck() -> None:
            await self._transcript.require_current(call)
            if not still_available():
                raise PermissionError("The command is no longer available")

        async def authorize(request: ToolCall, context: ToolExecutionContext) -> ToolResult | None:
            nonlocal effective
            if not still_available():
                return _denied("The command is no longer available.")
            effective = replace(call, tool_name=request.name, arguments=deepcopy(dict(request.args)))
            return await self._authorize(effective, context)

        context = self._execution_context(call, recheck)

        async def invoke() -> ToolResult:
            if not still_available():
                return _denied("The command is no longer available.")
            return await self._service.invoke(
                ToolCall(name=call.tool_name, args=deepcopy(call.arguments)),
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
        try:
            result = await invoke()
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
        outcome = CommandRunResult(
            message_id=call.result_id, invocation_message_id=call.entry_id,
            output=_extract_text(result), success=result.success,
            error=result.error, error_code=result.error_code,
            execution_time_ms=int((time.monotonic() - started) * 1000),
        )
        return await self._transcript.finish(call, outcome, effective.arguments)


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
