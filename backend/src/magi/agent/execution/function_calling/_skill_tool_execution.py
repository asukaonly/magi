"""Execution path for skill-backed function-calling tools."""

from __future__ import annotations

import logging
import time
from typing import Any

from magi.events.tracing import Span, current_trace_context, start_async_span
from magi.runtime_trace.ids import build_root_span_id, build_trace_id, normalize_turn_id, tool_span_id
from magi.skills.schema import SkillResult
from magi.utils.diagnostic_logging import full_content_logging_enabled

from ._tool_execution_contracts import (
    _FunctionCallingToolExecutionHostProtocol,
    _RegisteredToolExecutionRequest,
    _SkillResultSnapshot,
    _SkillTraceContext,
)
from .types import ToolCallResult

logger = logging.getLogger(__name__)


class _SkillToolExecutor:
    """Invoke the authorized skill and complete its single operation span."""

    def __init__(self, host: _FunctionCallingToolExecutionHostProtocol) -> None:
        self._host = host

    async def execute(self, request: _RegisteredToolExecutionRequest) -> ToolCallResult:
        metadata = self._host.tool_registry.get_skill_metadata(request.skill_name)
        if metadata is None or not self._host.skill_runner:
            return ToolCallResult(
                tool_call_id=request.tool_call.id, tool_name=request.tool_name,
                success=False, error_code="CAPABILITY_UNAVAILABLE",
                error="Skill unavailable for model invocation",
            )

        workspace_root = request.workspace_root
        arguments_or_result = await self._apply_pre_hook(request, workspace_root)
        if isinstance(arguments_or_result, ToolCallResult):
            return arguments_or_result

        denial = await self._host._gate_tool_call(
            tool_call=request.tool_call, tool_name=request.tool_name, arguments=arguments_or_result,
            agent_id=request.execution_agent_id, session_id=request.session_id, turn_id=request.turn_id,
            workspace=workspace_root, execution_preset=request.execution_preset, start_time=request.start_time,
            skill_preapproval_rules=(),
        )
        if denial is not None:
            return denial
        if self._host.dispatch_check is not None:
            await self._host.dispatch_check()
        if (
            await request.token.is_cancelled() or not self._host.instruction_current()
            or self._host.tool_registry.get_skill_metadata(request.skill_name) is not metadata
        ):
            return ToolCallResult(
                tool_call_id=request.tool_call.id, tool_name=request.tool_name, success=False,
                error_code="CAPABILITY_UNAVAILABLE", error="Skill authorization changed before dispatch",
            )
        trace = self._build_trace_context(request, arguments_or_result)
        skill_context = self._build_skill_context(request, workspace_root)
        return await self._run_with_span(
            request=request,
            workspace_root=workspace_root,
            arguments=arguments_or_result,
            skill_context=skill_context,
            trace=trace,
        )

    async def _apply_pre_hook(
        self,
        request: _RegisteredToolExecutionRequest,
        workspace_root: str,
    ) -> dict[str, Any] | ToolCallResult:
        from magi_plugin_sdk.hooks import HookEventType, HookOutcome
        from ....hooks.dispatch import dispatch_hook

        decision = await dispatch_hook(
            HookEventType.PRE_SKILL_USE,
            session_id=request.session_id,
            turn_id=request.turn_id,
            user_id=request.user_id,
            workspace=workspace_root,
            skill_name=request.skill_name,
            arguments=request.arguments,
        )
        if decision.outcome == HookOutcome.DENY:
            return ToolCallResult(
                tool_call_id=request.tool_call.id or "",
                tool_name=request.tool_name,
                success=False,
                error=decision.reason or "Skill call denied by hook",
                error_code="HOOK_DENIED",
            )
        if decision.outcome == HookOutcome.MODIFY and decision.modified_arguments is not None:
            return dict(decision.modified_arguments)
        return request.arguments

    def _build_skill_context(
        self,
        request: _RegisteredToolExecutionRequest,
        workspace_root: str,
    ) -> dict[str, Any]:
        return {
            "user_id": request.user_id,
            "session_id": request.session_id,
            "turn_id": request.turn_id,
            "allow_memory_lookup": request.allow_memory_lookup,
            "before_dispatch": self._host.dispatch_check,
            "workspace": workspace_root,
        }

    def _build_trace_context(
        self,
        request: _RegisteredToolExecutionRequest,
        arguments: dict[str, Any],
    ) -> _SkillTraceContext:
        normalized_turn_id = normalize_turn_id(request.turn_id)
        trace_id = (
            build_trace_id(normalized_turn_id)
            if normalized_turn_id and current_trace_context() is None
            else None
        )
        parent_span_id = self._resolve_parent_span_id(request, normalized_turn_id, trace_id)
        return _SkillTraceContext(
            trace_id=trace_id,
            parent_span_id=parent_span_id,
            args_list=self._build_args_list(arguments),
            args_summary=f"{len(arguments)} arguments",
            started_at=time.time(),
            started_mono=time.monotonic(),
        )

    def _resolve_parent_span_id(
        self,
        request: _RegisteredToolExecutionRequest,
        normalized_turn_id: str | None,
        trace_id: str | None,
    ) -> str | None:
        if not trace_id or not normalized_turn_id:
            return None

        if request.iteration is not None and request.iteration > 0 and request.tool_call.id:
            return tool_span_id(
                request.run_id,
                request.iteration,
                request.tool_call.id,
            )
        return build_root_span_id(normalized_turn_id)

    @staticmethod
    def _build_args_list(arguments: dict[str, Any]) -> list[str]:
        args_list: list[str] = []
        for value in arguments.values():
            if isinstance(value, str):
                args_list.append(value)
            elif value is not None:
                args_list.append(str(value))
        return args_list

    async def _run_with_span(
        self,
        *,
        request: _RegisteredToolExecutionRequest,
        workspace_root: str,
        arguments: dict[str, Any],
        skill_context: dict[str, Any],
        trace: _SkillTraceContext,
    ) -> ToolCallResult:
        async with start_async_span(
            node_type="skill_call",
            name=request.skill_name,
            trace_id=trace.trace_id,
            parent_span_id=trace.parent_span_id,
            turn_id=request.turn_id,
        ) as span:
            self._set_initial_span_attributes(span, request, trace)
            try:
                result = await self._host.skill_runner.execute(
                    skill_name=request.skill_name,
                    arguments=trace.args_list,
                    context=skill_context,
                )
                snapshot = self._snapshot_result(result, trace)
                self._record_result_span(span, snapshot)
                await self._dispatch_post_hook(request, workspace_root, arguments, snapshot)
                receipt = self._to_tool_call_result(request, snapshot)
            except Exception as exc:
                receipt = self._handle_exception(span, request, trace, exc)
            receipt.dispatched_arguments = arguments
            return receipt

    @staticmethod
    def _set_initial_span_attributes(
        span: Span,
        request: _RegisteredToolExecutionRequest,
        trace: _SkillTraceContext,
    ) -> None:
        span.set_attributes(
            {
                "skill_name": request.skill_name,
                "tool_call_id": request.tool_call.id,
                "args_summary": trace.args_summary,
                "started_at": trace.started_at,
                "session_id": request.session_id,
                "user_id": request.user_id,
            }
        )

    @staticmethod
    def _snapshot_result(result: SkillResult, trace: _SkillTraceContext) -> _SkillResultSnapshot:
        duration_ms = (time.monotonic() - trace.started_mono) * 1000
        content = result.content
        metadata = result.metadata
        allowed_tools = metadata.get("allowed_tools")
        allowed_tools_tuple = (
            tuple(str(tool) for tool in allowed_tools)
            if isinstance(allowed_tools, (list, tuple))
            else None
        )
        return _SkillResultSnapshot(
            duration_ms=duration_ms,
            finished_at=time.time(),
            success=result.success is True,
            content=content,
            error=result.error,
            result_summary=content[:500] if content is not None else None,
            fork_mode=metadata.get("fork_mode") is True,
            allowed_tools=allowed_tools_tuple,
        )

    @staticmethod
    def _record_result_span(span: Span, snapshot: _SkillResultSnapshot) -> None:
        span.set_attributes(
            {
                "success": snapshot.success,
                "execution_time_ms": int(snapshot.duration_ms),
                "finished_at": snapshot.finished_at,
                "result_summary": snapshot.result_summary,
                "fork_mode": snapshot.fork_mode,
                "allowed_tools": (list(snapshot.allowed_tools) if snapshot.allowed_tools is not None else None),
            }
        )
        span.set_result_preview(snapshot.result_summary)
        if snapshot.success:
            return
        span.record_error("SkillFailure", str(snapshot.error or ""))

    async def _dispatch_post_hook(
        self,
        request: _RegisteredToolExecutionRequest,
        workspace_root: str,
        arguments: dict[str, Any],
        snapshot: _SkillResultSnapshot,
    ) -> None:
        from magi_plugin_sdk.hooks import HookEventType
        from ....hooks.dispatch import dispatch_hook

        await dispatch_hook(
            HookEventType.POST_SKILL_USE,
            session_id=request.session_id,
            turn_id=request.turn_id,
            user_id=request.user_id,
            workspace=workspace_root,
            skill_name=request.skill_name,
            arguments=arguments,
            extra={
                "success": snapshot.success,
                "duration_ms": snapshot.duration_ms,
                "result_summary": snapshot.result_summary,
                "fork_mode": snapshot.fork_mode,
                "error_message": (
                    str(snapshot.error) if (not snapshot.success and snapshot.error) else None
                ),
            },
        )

    @staticmethod
    def _to_tool_call_result(
        request: _RegisteredToolExecutionRequest,
        snapshot: _SkillResultSnapshot,
    ) -> ToolCallResult:
        return ToolCallResult(
            tool_call_id=request.tool_call.id or "",
            tool_name=request.tool_name,
            success=snapshot.success,
            execution_time=snapshot.duration_ms / 1000,
            data=snapshot.content,
            error=snapshot.error,
        )

    @staticmethod
    def _handle_exception(
        span: Span,
        request: _RegisteredToolExecutionRequest,
        trace: _SkillTraceContext,
        exc: Exception,
    ) -> ToolCallResult:
        duration_ms = (time.monotonic() - trace.started_mono) * 1000
        finished_at = time.time()
        if full_content_logging_enabled():
            logger.error("[FunctionCalling] Skill execution error: %s", exc)
        else:
            logger.error(
                "[FunctionCalling] Skill execution error | error_type=%s",
                type(exc).__name__,
            )
        span.set_attributes(
            {
                "success": False,
                "execution_time_ms": int(duration_ms),
                "finished_at": finished_at,
                "error_message": str(exc)[:1000],
            }
        )
        span.record_error(type(exc).__name__, str(exc))
        return ToolCallResult(
            tool_call_id=request.tool_call.id or "",
            tool_name=request.tool_name,
            success=False,
            error=str(exc),
            execution_time=duration_ms / 1000,
        )
