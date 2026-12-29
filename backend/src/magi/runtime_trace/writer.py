"""Semantic write facade for runtime trace persistence."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from typing import Any

from magi_plugin_sdk.storage_models.chat_terminal import TERMINAL_CHAT_STATUSES

from magi.events.domain_payloads import SpanCompleted
from .ids import build_root_span_id, build_trace_id

from .contracts import (
    TraceLlmCallRecord,
    TraceSpanRecord,
    TraceToolRecord,
    TraceTurnRecord,
)


class RuntimeTraceWriter:
    """Centralize runtime trace row construction and persistence.

    Runtime code can still create live running spans, but all writes should pass
    through this facade instead of calling RuntimeTraceStore upsert methods from
    business modules directly.
    """

    def __init__(self, trace_store: Any) -> None:
        self._store = trace_store
        self._dispatch: dict[str, Callable[[SpanCompleted], Awaitable[None]]] = {
            "tool_invocation": self._record_tool_call_from_span,
            "llm_call": self._record_llm_call_from_span,
        }

    async def project_span_completed(self, payload: SpanCompleted) -> None:
        """Project a SpanCompleted event into canonical runtime trace rows."""
        if payload.node_type == "turn":
            await self._record_turn_from_span(payload)
            return
        await self.record_span(self._span_record_from_payload(payload))
        handler = self._dispatch.get(payload.node_type)
        if handler is not None:
            await handler(payload)

    async def record_turn(self, record: TraceTurnRecord) -> None:
        await self._store.upsert_turn(record)

    async def record_span(self, record: TraceSpanRecord) -> None:
        await self._store.upsert_span(record)

    async def record_llm_call(self, record: TraceLlmCallRecord) -> None:
        await self._store.upsert_llm_call(record)

    async def record_tool_call(self, record: TraceToolRecord) -> None:
        await self._store.upsert_tool_call(record)

    @staticmethod
    def _int_attr(attrs: Mapping[str, Any], *keys: str, default: int = 0) -> int:
        for key in keys:
            value = attrs.get(key)
            if value is None:
                continue
            try:
                return int(value)
            except (TypeError, ValueError):
                continue
        return default

    @staticmethod
    def _bool_attr(attrs: Mapping[str, Any], *keys: str, default: bool = False) -> bool:
        for key in keys:
            value = attrs.get(key)
            if value is None:
                continue
            if isinstance(value, bool):
                return value
            if isinstance(value, (int, float)):
                return bool(value)
            if isinstance(value, str):
                normalized = value.strip().lower()
                if normalized in {"1", "true", "yes", "y", "on", "ok", "success", "completed"}:
                    return True
                if normalized in {
                    "0",
                    "false",
                    "no",
                    "n",
                    "off",
                    "error",
                    "failed",
                    "failure",
                    "cancelled",
                }:
                    return False
        return default

    def _span_record_from_payload(self, payload: SpanCompleted) -> TraceSpanRecord:
        attrs = payload.attributes or {}
        model = payload.node_type == "llm_call"
        attempt = self._int_attr(attrs, "attempt" if model else "attempt_index", default=1)
        return TraceSpanRecord(
            span_id=payload.span_id,
            trace_id=payload.trace_id,
            turn_id=payload.turn_id or "",
            parent_span_id=payload.parent_span_id,
            node_type=payload.node_type,
            name=payload.name,
            status=payload.status,
            attempt_index=attempt,
            retry_count=max(0, attempt - 1) if model else self._int_attr(attrs, "retry_count"),
            iteration=attrs.get("step_index" if model else "iteration"),
            execution_agent_id=attrs.get("agent_id" if model else "execution_agent_id"),
            result_preview=payload.result_preview,
            error_text=(payload.error.message if payload.error else None),
            input_preview=attrs.get("input_preview") or attrs.get("request_preview"),
            output_preview=attrs.get("output_preview") or attrs.get("response_preview"),
            run_id=attrs.get("branch_id" if model else "run_id"),
            run_revision=self._int_attr(attrs, "run_revision"),
            started_at_ms=payload.started_at_ms,
            ended_at_ms=payload.ended_at_ms,
            duration_ms=payload.duration_ms,
            created_at_ms=payload.started_at_ms,
            updated_at_ms=payload.ended_at_ms,
        )

    async def _record_tool_call_from_span(self, payload: SpanCompleted) -> None:
        attrs = payload.attributes or {}
        if not attrs.get("tool_name"):
            return
        await self.record_tool_call(
            TraceToolRecord(
                span_id=payload.span_id,
                trace_id=payload.trace_id,
                turn_id=payload.turn_id or "",
                tool_name=str(attrs.get("tool_name") or payload.name),
                tool_call_id=attrs.get("tool_call_id"),
                arguments_json=str(attrs.get("arguments_json") or "{}"),
                success=self._bool_attr(
                    attrs,
                    "success",
                    default=payload.status in {"ok", "completed", "success"},
                ),
                execution_time_ms=attrs.get("execution_time_ms"),
                error_code=attrs.get("error_code"),
                error_message=attrs.get("error_message")
                or (payload.error.message if payload.error else None),
                result_preview=attrs.get("result_preview") or payload.result_preview,
                result_json=attrs.get("result_json"),
            )
        )

    async def _record_llm_call_from_span(self, payload: SpanCompleted) -> None:
        attrs = payload.attributes or {}
        if not attrs.get("model") and not attrs.get("provider"):
            return
        await self.record_llm_call(
            TraceLlmCallRecord(
                span_id=payload.span_id,
                trace_id=payload.trace_id,
                turn_id=payload.turn_id or "",
                provider=str(attrs.get("provider") or ""),
                model=str(attrs.get("model") or payload.name),
                input_tokens=self._int_attr(attrs, "input_tokens", "prompt_tokens"),
                output_tokens=self._int_attr(attrs, "output_tokens", "completion_tokens"),
                reasoning_tokens=self._int_attr(attrs, "reasoning_tokens"),
                cache_read_tokens=self._int_attr(attrs, "cache_read_tokens"),
                cache_write_tokens=self._int_attr(attrs, "cache_write_tokens"),
                thinking_enabled=self._bool_attr(attrs, "thinking_enabled"),
                thinking_depth=str(attrs.get("thinking_depth", "none")),
                request_preview=attrs.get("request_preview"),
                response_preview=attrs.get("response_preview"),
                thinking_content=attrs.get("thinking_content"),
            )
        )

    async def _record_turn_from_span(self, payload: SpanCompleted) -> None:
        attrs = payload.attributes
        turn_id = payload.turn_id
        user_id, session_id, mode = attrs.get("user_id"), attrs.get("session_id"), attrs.get("mode")
        terminal = payload.status in TERMINAL_CHAT_STATUSES
        if (
            not turn_id or payload.trace_id != build_trace_id(turn_id)
            or payload.span_id != build_root_span_id(turn_id) or payload.parent_span_id is not None
            or not isinstance(user_id, str) or not user_id
            or not isinstance(session_id, str) or not session_id
            or not isinstance(mode, str) or not mode
            or not (terminal or payload.status == "running")
        ):
            raise ValueError("Invalid turn trace identity or status")
        await self.record_turn(TraceTurnRecord(
            trace_id=payload.trace_id, turn_id=turn_id, user_id=user_id, session_id=session_id,
            status=payload.status, mode=mode,
            started_at_ms=payload.started_at_ms,
            ended_at_ms=payload.ended_at_ms if terminal else None,
            duration_ms=payload.duration_ms if terminal else None,
            user_message_preview=attrs.get("user_message_preview"),
            response_preview=payload.result_preview if terminal else None,
            error_summary=attrs.get("error_summary"),
            run_id=attrs.get("run_id"), run_revision=self._int_attr(attrs, "run_revision"),
            continued_from_turn_id=attrs.get("continued_from_turn_id"),
            continued_from_trace_id=attrs.get("continued_from_trace_id"),
            superseded_by_turn_id=attrs.get("superseded_by_turn_id"),
            supersession_reason=attrs.get("supersession_reason"),
            created_at_ms=payload.started_at_ms, updated_at_ms=payload.ended_at_ms,
        ))


__all__ = ["RuntimeTraceWriter"]
