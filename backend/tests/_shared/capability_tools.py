"""Exercise host admission and SDK projection for a single registered tool."""

from __future__ import annotations

from typing import Any

from magi_plugin_sdk.tools import Tool, ToolResult

from magi.core.tool_context import ToolExecutionContext
from magi.tools.registry import ToolRegistry


async def invoke_tool(tool: Tool, parameters: dict[str, Any], context: ToolExecutionContext) -> ToolResult:
    registry = ToolRegistry()
    registry.register(type(tool), tool_instance=tool)
    return await registry.execute(tool.get_schema().name, parameters, context)
