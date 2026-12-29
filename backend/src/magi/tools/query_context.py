"""Host-authorized views of prior task and execution state."""

from __future__ import annotations

from collections.abc import Iterator
from copy import deepcopy
from typing import TYPE_CHECKING, Any

from magi_plugin_sdk.capability_tools import CapabilityServices, TraceDetails

from magi.core.tool_context import ToolExecutionContext
from magi.core.tool_capabilities import TracePort
from .builtin.task_query_tool import TaskQuery
from .builtin.trace_query_tool import TraceQueryTool

if TYPE_CHECKING:
    from .invocation_context import InvocationScope


def task_service(
    scope: InvocationScope, host: ToolExecutionContext, parameters: dict[str, Any],
) -> CapabilityServices:
    """Keep user, session and disclosure decisions out of the tool's arguments."""
    port = host.capabilities.task_query if host.capabilities else None
    if port is None:
        return CapabilityServices()
    payload = deepcopy(parameters)
    user_id, session_id = host.caller_user_id, host.caller_session_id
    include_content = host.allow_memory_lookup

    async def read() -> dict[str, Any]:
        request = TaskQuery.model_validate(payload)
        current = request.scope == "session"
        if not user_id or (current and not session_id) or (not current and not include_content):
            raise PermissionError("Task scope unavailable")
        page = await port.query(
            user_id=user_id, session_id=session_id if current else None,
            task_id=request.task_id, status=request.status, limit=request.limit, offset=request.offset,
            include_content=include_content,
        )
        return {**page, "scope": request.scope}

    return CapabilityServices(query_tasks=scope.once(read))


def trace_service(
    scope: InvocationScope, host: ToolExecutionContext, parameters: dict[str, Any],
) -> CapabilityServices:
    """Only the selected turn and explicitly requested fields reach the tool."""
    port = host.capabilities.trace if host.capabilities else None
    if port is None or not host.allow_memory_lookup:
        return CapabilityServices()
    user_id, session_id = host.caller_user_id, host.caller_session_id
    current = host.env_vars.get("turn_id", "").strip()
    selection = str(parameters.get("scope") or TraceQueryTool.SCOPE_PREVIOUS)
    requested = str(parameters.get("turn_id") or "").strip()
    tool_filter = str(parameters.get("tool_name") or "").strip()
    show_args = parameters.get("include_arguments", True)
    show_data = parameters.get("include_result_json", False)

    async def read() -> TraceDetails | None:
        if not user_id or not session_id:
            raise PermissionError("Trace scope unavailable")
        turn_id = requested or await _select_turn(port, user_id, session_id, selection, current)
        if not turn_id:
            return None
        snapshot = await port.get_trace_snapshot(user_id=user_id, session_id=session_id, turn_id=turn_id)
        if snapshot is None:
            return None
        summary = snapshot.get("summary")
        if not isinstance(summary, dict):
            summary = {}
        calls = _collect_tool_calls(
            snapshot.get("root"), tool_name_filter=tool_filter,
            include_arguments=show_args, include_result_json=show_data,
        )
        return TraceDetails(
            turn_id=turn_id, scope=selection,
            headline=str(summary.get("headline") or ""),
            status=str(summary.get("status") or snapshot.get("status") or "unknown"),
            duration_seconds=summary.get("duration_seconds"), tool_calls=tuple(calls),
        )

    return CapabilityServices(read_trace=scope.once(read))


async def _select_turn(port: TracePort, user: str, session: str, selection: str, current: str) -> str | None:
    if selection == TraceQueryTool.SCOPE_CURRENT:
        return current or None
    return await port.latest_turn_id(
        user_id=user, session_id=session,
        before_turn_id=(current or None) if selection == TraceQueryTool.SCOPE_PREVIOUS else None,
    )


def _collect_tool_calls(
    root: Any,
    *,
    tool_name_filter: str,
    include_arguments: bool,
    include_result_json: bool,
) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for node in _walk_nodes(root):
        if node.get("kind") != "tool":
            continue
        metadata = node.get("metadata")
        if not isinstance(metadata, dict):
            metadata = {}
        tool_name = str(metadata.get("tool_name") or node.get("label") or "unknown").strip()
        if tool_name_filter and tool_name != tool_name_filter:
            continue
        item: dict[str, Any] = {
            "tool_name": tool_name,
            "status": str(node.get("status") or "unknown"),
            "duration_ms": metadata.get("execution_time") if metadata.get("execution_time") is not None else metadata.get("duration_ms"),
            "result_preview": str(node.get("result_preview") or "").strip(),
            "error": str(node.get("error") or "").strip() or None,
        }
        if include_arguments:
            arguments = metadata.get("arguments")
            if isinstance(arguments, dict) and arguments:
                item["arguments"] = arguments
        if include_result_json:
            result_json = metadata.get("result_json")
            if result_json is not None:
                item["result_json"] = result_json
        if item["error"]:
            item["error_code"] = _extract_error_code(item["error"])
        results.append(item)
    return results


def _walk_nodes(root: Any) -> Iterator[dict[str, Any]]:
    pending = [root]
    while pending:
        node = pending.pop()
        if isinstance(node, dict):
            yield node
            children = node.get("children")
            if isinstance(children, list):
                pending.extend(reversed(children))


def _extract_error_code(error_text: str) -> str | None:
    text = str(error_text or "").strip()
    if not text:
        return None
    head = text.split(":", 1)[0].strip()
    if head and head.isupper() and len(head) <= 40:
        return head
    return None
