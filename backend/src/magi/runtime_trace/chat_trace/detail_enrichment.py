"""Enrich canonical run-event projections with normalized trace details."""

from __future__ import annotations

from typing import Any

from .builders.rows import build_trace_row_node
from .models import ExecutionTraceNode, ExecutionTraceSnapshot
from .tree import redact_cancelled_response_drafts

_LLM_DETAIL_KEYS = {
    "trace_id",
    "span_id",
    "parent_span_id",
    "attempt_index",
    "retry_count",
    "iteration",
    "duration_ms",
    "execution_agent_id",
    "provider",
    "model",
    "input_tokens",
    "output_tokens",
    "reasoning_tokens",
    "cache_read_tokens",
    "cache_write_tokens",
    "request_preview",
    "response_preview",
    "thinking_content",
    "input",
    "output",
}
_TOOL_DETAIL_KEYS = {
    "trace_id",
    "span_id",
    "parent_span_id",
    "attempt_index",
    "retry_count",
    "iteration",
    "duration_ms",
    "execution_agent_id",
    "tool_call_id",
    "tool_name",
    "arguments",
    "execution_time",
    "result_json",
    "input",
    "output",
}
_DETAIL_OVERRIDE_KEYS = {
    "trace_id",
    "span_id",
    "parent_span_id",
    "iteration",
    "duration_ms",
    "request_preview",
    "response_preview",
    "execution_time",
    "result_json",
    "input",
    "output",
}


def enrich_projected_trace(
    snapshot: ExecutionTraceSnapshot,
    *,
    trace_id: str,
    spans: list[dict[str, Any]],
    llm_calls: list[dict[str, Any]],
    tool_calls: list[dict[str, Any]],
) -> tuple[int, int]:
    """Join only a unique, explicitly referenced observation in this trace."""
    span_rows = _unique_rows(spans)
    details = _unique_rows([*llm_calls, *tool_calls])
    model_ids = {key for item in llm_calls if isinstance(key := item.get("span_id"), str)}
    targets: dict[str, tuple[ExecutionTraceNode, int | None] | None] = {}
    for step in snapshot.root.children:
        index = step.metadata.get("step_index")
        for node in (step, *step.children):
            key = node.source_span_id
            if key:
                targets[key] = None if key in targets else (node, index)

    merged_llm = 0
    merged_tools = 0
    run_id = snapshot.root.metadata.get("run_id")
    for key, target in targets.items():
        span = span_rows.get(key)
        call = details.get(key)
        if target is None or span is None or call is None:
            continue
        node, index = target
        if (
            not trace_id
            or span.get("trace_id") != trace_id or call.get("trace_id") != trace_id
            or span.get("turn_id") != snapshot.turn_id or call.get("turn_id") != snapshot.turn_id
            or span.get("run_id") not in (None, run_id)
            or span.get("iteration") not in (None, index)
        ):
            continue
        if key in model_ids:
            if node.kind != "llm" or span.get("node_type") != "llm_call" or span.get("status") not in ("ok", "completed"):
                continue
            detail = build_trace_row_node(span=span, llm_call=call, tool_call=None)
            _merge_detail(node, detail, allowed_keys=_LLM_DETAIL_KEYS)
            merged_llm += 1
        else:
            if (
                node.kind != "tool" or span.get("node_type") != "tool_call"
                or not call.get("tool_call_id")
                or call.get("tool_call_id") != node.metadata.get("tool_call_id")
                or call.get("tool_name") != (node.metadata.get("tool_name") or node.label)
            ):
                continue
            detail = build_trace_row_node(span=span, llm_call=None, tool_call=call)
            _merge_detail(node, detail, allowed_keys=_TOOL_DETAIL_KEYS)
            merged_tools += 1

    redact_cancelled_response_drafts(snapshot.root)
    return merged_llm, merged_tools


def _unique_rows(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any] | None]:
    index: dict[str, dict[str, Any] | None] = {}
    for row in rows:
        key = row.get("span_id")
        if isinstance(key, str) and key:
            index[key] = None if key in index else row
    return index


def _merge_detail(
    node: ExecutionTraceNode,
    detail: ExecutionTraceNode,
    *,
    allowed_keys: set[str],
) -> None:
    if detail.started_at is not None:
        node.started_at = detail.started_at
    if detail.ended_at is not None:
        node.ended_at = detail.ended_at
    if detail.result_preview:
        node.result_preview = detail.result_preview
    if detail.error and not node.error:
        node.error = detail.error
    for key in allowed_keys:
        value = detail.metadata.get(key)
        if value is None or value == "":
            continue
        current_value = node.metadata.get(key)
        if (
            key in _DETAIL_OVERRIDE_KEYS
            or key not in node.metadata
            or current_value is None
            or current_value == ""
        ):
            node.metadata[key] = value


__all__ = ["enrich_projected_trace"]
