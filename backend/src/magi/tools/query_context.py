"""Host-authorized views of prior task and execution state."""

from __future__ import annotations

from copy import deepcopy
from typing import TYPE_CHECKING, Any

from magi_plugin_sdk.capability_tools import CapabilityServices

from magi.core.tool_context import ToolExecutionContext
from .builtin.task_query_tool import TaskQuery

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
        if not user_id or (not session_id if current else not include_content):
            raise PermissionError("Task scope unavailable")
        page = await port.query(
            user_id=user_id, session_id=session_id if current else None,
            task_id=request.task_id, status=request.status, limit=request.limit, offset=request.offset,
            include_content=include_content,
        )
        return {**page, "scope": request.scope}

    return CapabilityServices(query_tasks=scope.once(read))
