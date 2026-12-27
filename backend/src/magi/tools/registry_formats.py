"""Tool registry export helpers."""

from __future__ import annotations

import logging
from typing import Any

from .schema import Tool

logger = logging.getLogger(__name__)


class ToolRegistryFormatMixin:
    """Export registered tools in provider-specific formats."""

    def get_tool(self, tool_name: str) -> Tool | None: ...

    def list_tools(self) -> list[str]: ...

    def exported_tool_name(self, name: str) -> str: ...

    def export_to_claude_format(self) -> list[dict[str, Any]]:
        """
        Export all tools in Claude Tool Use API format.

        Only exports tools that are ready (have required configuration).

        Returns:
            List of tools in Claude API format.
        """
        tools = []
        for tool_name in self.list_tools():
            tool = self.get_tool(tool_name)
            if tool and tool.is_ready():
                definition = tool.to_claude_format()
                definition["name"] = self.exported_tool_name(tool_name)
                tools.append(definition)
            elif tool and not tool.is_ready():
                logger.debug(f"Tool {tool_name} not ready (missing configuration), skipping")
        return tools


__all__ = ["ToolRegistryFormatMixin"]
