"""Bind private retrieval to a single authorized request."""

from __future__ import annotations

from copy import deepcopy
from typing import TYPE_CHECKING, Any

from magi_plugin_sdk.capability_tools import CapabilityServices

from magi.core.tool_context import ToolExecutionContext

if TYPE_CHECKING:
    from .invocation_context import InvocationScope


def memory_service(
    scope: InvocationScope, host: ToolExecutionContext, parameters: dict[str, Any],
) -> CapabilityServices:
    """Capture the requested selectors without granting a reusable search client."""
    capabilities = host.capabilities
    if capabilities is None or capabilities.memory_query is None or capabilities.personal_retrieval is None:
        return CapabilityServices()
    memory, personal = capabilities.memory_query, capabilities.personal_retrieval
    owner = host.caller_user_id
    payload = deepcopy(parameters)
    current = host.env_vars.get("current_user_text") or None
    workspace = host.env_vars.get("memory_context_workspace") or None
    intent = host.env_vars.get("intent") or ""

    async def lookup() -> dict[str, Any]:
        if not owner or not host.allow_memory_lookup or host.caller_user_id != owner:
            raise PermissionError("Memory scope unavailable")
        request = memory.build_query(
            query=payload["query"],
            user_id=owner,
            session_id=None,
            time_range=payload.get("time_range", {}),
            query_mode=payload.get("query_mode"),
            summary_categories=payload.get("summary_categories", []),
            context_signals={
                "workspace_path": workspace,
                "user_text": current or payload["query"],
                "task_category": intent,
            },
            limit=payload.get("limit", 20),
            page_offset=payload.get("page_offset", 0),
            archive_cursor=payload.get("archive_cursor"),
            read_event_id=payload.get("read_event_id"),
            read_offset=payload.get("read_offset", 0),
            exclude_user_text=current,
            conversation_context=list(host.recall_dialogue) or None,
        )
        return await personal.retrieve(
            request, source_scope=payload.get("source_scope", {}),
            retrieval_policy=payload.get("retrieval_policy", "auto"), context=host,
        )

    return CapabilityServices(lookup=scope.once(lookup))
