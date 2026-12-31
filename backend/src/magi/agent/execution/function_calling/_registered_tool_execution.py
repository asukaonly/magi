"""Execution path for registry-backed function-calling tools."""

from __future__ import annotations

import asyncio
import logging
import time
from functools import partial
from dataclasses import replace
from pathlib import Path
from typing import Any

from magi_plugin_sdk.tools import ToolResult
from magi_plugin_sdk.workspace_paths import resolve_path_from_workspace

from magi.control.permission.contracts import PermissionEvidence
from magi.core.tool_context import ToolExecutionContext
from magi.runtime_trace.ids import tool_span_id
from magi.tools.capabilities import build_tool_capabilities
from magi.utils.diagnostic_logging import full_content_logging_enabled
from ..action_receipts import observed_file_reads
from ..memory_proposal import InputBasis, UnverifiedInput, verify_proposal
from ..child_context import ChildLaunchContext
from ..child_result import ForegroundDelivery
from magi.agent.execution.action_binding import ToolEffectReceipt
from magi.tools.effect_ledger import ToolEffectState
from ..tool_metadata import resolve_tool_capability_metadata

from ._tool_execution_contracts import (
    _FunctionCallingToolExecutionHostProtocol,
    _RegisteredToolExecutionRequest,
)
from .types import ToolCallResult

logger = logging.getLogger(__name__)
_SCAN_TOOLS = frozenset({"glob", "grep"})


def _execution_task_id(request: _RegisteredToolExecutionRequest) -> str | None:
    agent_id = str(request.execution_agent_id or "").strip()
    prefix = "background:"
    if agent_id.startswith(prefix):
        return agent_id[len(prefix) :].strip() or None
    return None


class _RegisteredToolExecutor:
    """Execute non-skill tools through the shared invocation service."""

    def __init__(self, host: _FunctionCallingToolExecutionHostProtocol) -> None:
        self._host = host

    async def execute(self, request: _RegisteredToolExecutionRequest) -> ToolCallResult:
        context = self._build_execution_context(request)
        receipt = ToolEffectReceipt()
        try:
            invocation_result = await self._invoke_tool(request, context, receipt)
        except asyncio.CancelledError:
            if receipt.state is None or not await request.token.is_cancelled():
                raise
            return ToolCallResult(
                tool_call_id=request.tool_call.id,
                tool_name=request.tool_name,
                success=receipt.state is ToolEffectState.SUCCEEDED,
                effect_state=receipt.state,
                effect_metadata=receipt.metadata,
            )
        result = self._to_tool_call_result(request, receipt.dispatched_arguments, invocation_result)
        result.effect_state = receipt.state
        result.effect_metadata = receipt.metadata
        metadata = getattr(invocation_result, "metadata", None)
        if request.tool_name in {"file_edit", "file_write", "file_read"} and isinstance(metadata, dict):
            scope = metadata.get("file_read_scope")
            if isinstance(scope, str) and scope:
                result.file_read_scope = scope
        result.action_receipts = receipt.actions
        if request.tool_name == "agent" and result.success and isinstance(invocation_result, ForegroundDelivery):
            result.delegated_reads = invocation_result.observed_reads
        return result

    def _apply_worker_guardrails(
        self, request: _RegisteredToolExecutionRequest
    ) -> dict[str, Any] | ToolCallResult:
        guarded = self._host._apply_execution_guardrails(
            execution_preset=request.execution_preset,
            tool_name=request.tool_name,
            arguments=request.arguments,
            execution_workspace=request.execution_workspace,
        )
        if isinstance(guarded, dict):
            return guarded

        logger.warning(
            "[FunctionCalling] Guardrail rejected tool=%s preset=%s code=%s",
            request.tool_name,
            request.execution_preset,
            guarded.code.value,
        )
        return ToolCallResult(
            tool_call_id=request.tool_call.id,
            tool_name=request.tool_name,
            success=False,
            error=guarded.message,
            error_code=guarded.code.value,
            execution_time=time.time() - request.start_time,
        )

    def _build_execution_context(self, request: _RegisteredToolExecutionRequest) -> ToolExecutionContext:

        tool_info = self._host.tool_registry.get_tool_info(request.tool_name)
        permissions = ["authenticated"]
        if tool_info and tool_info.get("dangerous", False):
            permissions.append("dangerous_tools")

        normalized_session_id = str(request.session_id or "").strip()
        normalized_turn_id = str(request.turn_id or "").strip()
        target_task_agent_id = normalized_session_id or request.user_id
        trace_parent_span_id = (
            tool_span_id(
                request.run_id,
                request.iteration,
                request.tool_call.id,
            )
            if normalized_turn_id and request.iteration is not None and request.iteration > 0
            else ""
        )
        context_type: type[ToolExecutionContext] = ToolExecutionContext
        private: dict[str, Any] = {}
        if request.tool_name == "agent":
            context_type = ChildLaunchContext
            private = {
                "parent_dialogue": request.parent_dialogue,
                "instruction_version": request.instructions.version,
                "restricted_material": any(
                    item.tool_name in {"memory_query", "read_chat_attachment", "trace_query"}
                    for item in request.evidence
                ),
                "parent_state": request.reasoning_state,
            }
            if request.reasoning_policy is not None:
                private["parent_policy"] = request.reasoning_policy
        return context_type(
            **private,
            agent_id=request.execution_agent_id,
            task_id=_execution_task_id(request),
            workspace=request.workspace_root,
            env_vars={
                "user_id": request.user_id,
                "session_id": request.session_id or "",
                "turn_id": request.turn_id or "",
                "run_id": request.run_id,
                "run_revision": str(request.run_revision),
                "target_task_agent_type": "chat",
                "target_task_agent_id": target_task_agent_id,
                "trace_id": f"trace:{normalized_turn_id}" if normalized_turn_id else "",
                "trace_parent_span_id": trace_parent_span_id,
                "trace_tool_call_id": request.tool_call.id,
                "current_user_text": request.instructions.text,
                "memory_context_workspace": request.execution_workspace or "",
            },
            execution_preset=request.execution_preset,
            discovery_exclusions=request.discovery_exclusions,
            may_request_tool=(
                partial(self._host._resolve_permission_gateway().may_request_tool, session_id=request.session_id)
                if request.tool_name in {"find-relevant-tools", "get-capabilities"} else None
            ),
            bind_plan_target=request.bind_plan_target,
            before_dispatch=self._host.dispatch_check,
            allow_memory_lookup=request.allow_memory_lookup,
            recall_dialogue=request.recall_dialogue,
            permissions=permissions,
            cancellation=request.token,
            capabilities=build_tool_capabilities(),
        )

    async def _bind_memory_input(
        self, request: _RegisteredToolExecutionRequest, guarded: dict[str, Any], context: ToolExecutionContext,
    ) -> InputBasis | None:
        def assess() -> InputBasis | None:
            return verify_proposal(
                request.tool_name, guarded,
                effect=resolve_tool_capability_metadata(
                    self._host.tool_registry, request.tool_name, arguments=guarded,
                ).effect_class,
                instructions=request.instructions,
                evidence=request.evidence, source=request.input_source,
            )

        basis = assess()
        if basis is None:
            return None

        def current() -> bool:
            try:
                return self._host.instruction_current() and assess() == basis
            except UnverifiedInput:
                return False

        if context.before_dispatch is None:
            raise UnverifiedInput("The original cannot be revalidated in this run.")
        await context.before_dispatch()
        if not current():
            raise UnverifiedInput("The instruction or its original has changed.")
        context.protect_input(request.tool_name, guarded, current)
        return basis

    @staticmethod
    def _unverified_destination(request: _RegisteredToolExecutionRequest, arguments: dict[str, Any]) -> bool:
        """Raise risk for destinations absent from both owner input and observed reads."""
        if request.tool_name != "file_write":
            return False
        path = arguments.get("path")
        if not isinstance(path, str) or not path:
            return False
        root = request.workspace_root
        file = Path(path)
        spellings = {path, file.as_posix()}
        if file.is_absolute() and file.is_relative_to(root):
            relative = file.relative_to(root)
            spellings.update((str(relative), relative.as_posix()))
        inputs = (request.instructions.initial, *request.instructions.follow_ups)
        if any(value in message for message in inputs for value in spellings):
            return False
        resolved = resolve_path_from_workspace(path, workspace=root)
        return not any(row.target == resolved for row in observed_file_reads(request.evidence))

    async def _check_permission_gateway(
        self,
        *,
        request: _RegisteredToolExecutionRequest,
        arguments: dict[str, Any],
        context: ToolExecutionContext,
        basis: InputBasis | None,
    ) -> ToolCallResult | None:
        return await self._host._gate_tool_call(
            tool_call=request.tool_call,
            tool_name=request.tool_name,
            arguments=arguments,
            agent_id=request.execution_agent_id,
            session_id=request.session_id,
            turn_id=request.turn_id,
            workspace=context.workspace,
            execution_context=context,
            evidence=PermissionEvidence(
                memory_basis=basis.preview() if basis else None,
                unverified_destination=self._unverified_destination(request, arguments),
            ),
            execution_preset=request.execution_preset,
            start_time=request.start_time,
            skill_preapproval_rules=request.skill_preapproval_rules,
        )

    def _log_tool_start(
        self,
        request: _RegisteredToolExecutionRequest,
        arguments: dict[str, Any],
    ) -> None:
        if not full_content_logging_enabled():
            logger.info(
                "[FunctionCalling] Executing: %s | argument_names=%s",
                request.tool_name,
                sorted(arguments),
            )
            return
        if request.tool_name in _SCAN_TOOLS:
            logger.info(
                "[FunctionCalling] Executing scan tool: %s | workspace=%s | path=%s | args=%s",
                request.tool_name,
                request.workspace_root,
                self._host._resolve_scan_root_path(
                    arguments.get("path"), request.execution_workspace
                ),
                arguments,
            )
            return
        logger.info(
            "[FunctionCalling] Executing: %s with args: %s",
            request.tool_name,
            arguments,
        )

    async def _invoke_tool(
        self,
        request: _RegisteredToolExecutionRequest,
        context: ToolExecutionContext,
        receipt: ToolEffectReceipt,
    ) -> ToolResult:
        from ....events.domain_payloads import TaskContext
        from ...execution.tool_invocation_service import (
            InvocationContext,
            ToolCall as _ServiceToolCall,
        )

        async def authorize_final_call(
            call: _ServiceToolCall, context: ToolExecutionContext,
        ) -> ToolResult | None:
            final_request = replace(request, arguments=dict(call.args))
            guarded = self._apply_worker_guardrails(final_request)
            if isinstance(guarded, ToolCallResult):
                return ToolResult(success=False, error=guarded.error, error_code=guarded.error_code)
            try:
                basis = await self._bind_memory_input(request, guarded, context)
            except UnverifiedInput as exc:
                return ToolResult(
                    success=False,
                    error_code="UNVERIFIED_INPUT", error=str(exc),
                )
            denied = await self._check_permission_gateway(
                request=final_request,
                arguments=guarded,
                context=context, basis=basis,
            )
            if denied is not None:
                return ToolResult(success=False, error=denied.error, error_code=denied.error_code)
            # Permission prompts can outlive the original audience or a source grant.
            if self._host.dispatch_check:
                await self._host.dispatch_check()
            call.args = dict(guarded)
            self._log_tool_start(request, guarded)
            return None

        return await self._host._tool_invocation_service.invoke(
            _ServiceToolCall(name=request.tool_name, args=request.arguments),
            InvocationContext(
                tool_category="external_tool",
                task_context=TaskContext(
                    session_id=request.session_id,
                    turn_id=request.turn_id,
                    task_id=getattr(context, "task_id", None),
                    user_id=request.user_id,
                ),
                execution_context=context,
                authorize_call=authorize_final_call,
                effect_receipt=receipt,
                instruction_current=self._host.instruction_current,
            ),
        )

    def _to_tool_call_result(
        self,
        request: _RegisteredToolExecutionRequest,
        arguments: dict[str, Any] | None,
        result: ToolResult,
    ) -> ToolCallResult:
        execution_time = time.time() - request.start_time
        if not result.success:
            if full_content_logging_enabled():
                logger.warning(
                    "[FunctionCalling] Tool failed: %s | error=%s | code=%s",
                    request.tool_name,
                    result.error,
                    result.error_code,
                )
            else:
                logger.warning(
                    "[FunctionCalling] Tool failed: %s | error_chars=%d | code=%s",
                    request.tool_name,
                    len(str(result.error or "")),
                    result.error_code,
                )
        if arguments is not None:
            self._log_slow_scan(request, arguments, execution_time)
        return ToolCallResult(
            tool_call_id=request.tool_call.id,
            dispatched_arguments=arguments,
            tool_name=request.tool_name,
            success=result.success,
            data=result.data,
            model_text=result.model_text,
            error=result.error,
            error_code=getattr(result, "error_code", None),
            execution_time=execution_time,
        )

    def _log_slow_scan(
        self,
        request: _RegisteredToolExecutionRequest,
        arguments: dict[str, Any],
        execution_time: float,
    ) -> None:
        if (
            request.tool_name not in _SCAN_TOOLS
            or execution_time < self._host._SLOW_SCAN_WARNING_SECONDS
        ):
            return
        if not full_content_logging_enabled():
            logger.warning(
                "[FunctionCalling] Slow scan tool: %s | elapsed_ms=%.1f | " "argument_names=%s",
                request.tool_name,
                execution_time * 1000,
                sorted(arguments),
            )
            return
        logger.warning(
            "[FunctionCalling] Slow scan tool: %s | workspace=%s | path=%s | elapsed_ms=%.1f | args=%s",
            request.tool_name,
            request.workspace_root,
            self._host._resolve_scan_root_path(arguments.get("path"), request.execution_workspace),
            execution_time * 1000,
            arguments,
        )
