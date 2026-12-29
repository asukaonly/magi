"""Exercise host admission and SDK projection for a single registered tool."""

from __future__ import annotations

from typing import Any

from magi_plugin_sdk.tools import Tool, ToolResult

from magi.core.tool_context import ToolExecutionContext
from magi.tools.registry import ToolRegistry
from magi.tools.registry_execution import ToolDispatch
from magi.tools.registry_index import ToolRegistration


def bind_fake_registry(registry: Any) -> None:
    """Give a mock registry stable installation identities."""
    entries: dict[str, ToolRegistration] = {}

    def lookup(name: str) -> ToolRegistration:
        if name not in entries:
            entries[name] = ToolRegistration(name, registry.get_tool(name), None, None, None)
        return entries[name]

    registry.lookup_registration.side_effect = lookup


async def dispatch_registered(
    registry: ToolRegistry, tool_name: str, parameters: dict[str, Any], context: ToolExecutionContext,
) -> ToolResult:
    """Exercise the registry layer with an explicit installed target."""
    entry = registry.lookup_registration(tool_name)
    assert entry is not None, tool_name
    return await registry.execute(ToolDispatch(entry, None), parameters, context)


async def invoke_tool(tool: Tool, parameters: dict[str, Any], context: ToolExecutionContext) -> ToolResult:
    registry = ToolRegistry()
    registry.register(type(tool), tool_instance=tool)
    return await dispatch_registered(registry, tool.get_schema().name, parameters, context)
