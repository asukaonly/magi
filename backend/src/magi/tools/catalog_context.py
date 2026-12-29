"""Render deployment-specific tool descriptions from current host projections."""

from __future__ import annotations

from typing import Any

from magi_plugin_sdk.tools import Tool, ToolSchema

from magi.plugins.provider import resolve_plugin_projection_service
from .builtin.image_generation_tool import ImageGenerationTool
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


def execution_schema(tool: Tool) -> ToolSchema:
    """Project dynamic limits without mutating a tool shared by concurrent runs."""
    schema = tool.get_schema()
    if type(tool) is ImageGenerationTool:
        from .image_context import image_target

        target = image_target()
        if target is not None:
            return schema.model_copy(update={"timeout": target.timeout})
    return schema


def describe_tool(tool: Tool) -> dict[str, Any]:
    """Look up live, public catalog values only for their owning implementation."""
    if type(tool) is MemoryQueryTool:
        return tool.catalog_schema(_summary_categories()).as_info()
    if type(tool) is ImageGenerationTool:
        return execution_schema(tool).as_info()
    return tool.get_info()


def tool_ready(tool: Tool) -> bool:
    """Report host readiness without exporting service locators to capabilities."""
    from .builtin.schedule_tool import ScheduleTool
    from .schedule_context import active_scheduler

    if type(tool) is ScheduleTool:
        return active_scheduler() is not None
    return tool.is_ready()
