"""Render deployment-specific tool descriptions from current host projections."""

from __future__ import annotations

from typing import Any

from magi_plugin_sdk.tools import Tool

from magi.plugins.provider import resolve_plugin_projection_service
from .builtin.memory_query_tool import MemoryQueryTool


def _summary_categories() -> tuple[str, ...]:
    try:
        service = resolve_plugin_projection_service()
    except RuntimeError:
        # The projection binding is unavailable during registration and teardown.
        return ()
    return tuple(dict.fromkeys(
        profile.summary_category for profile in service.iter_merged_summary_profiles()
        if profile.summary_category
    ))


def describe_tool(tool: Tool) -> dict[str, Any]:
    """Look up live, public catalog values only for their owning implementation."""
    if type(tool) is MemoryQueryTool:
        return tool.catalog_schema(_summary_categories()).as_info()
    return tool.get_info()
