"""Host batch runtime-control tools (L12).

These tools are part of the agent *runtime*, not plugin-contributed
capabilities: their ``execute()`` orchestrates host machinery (the batch
store/driver and the background task manager) — something a sandboxable plugin
must never do. Like ``magi.agent.runtime_tools.agent_tool``, they therefore
live above the L8 tool registry inside the agent layer and are registered into
the runtime ``tool_registry`` from the composition root — see
``magi.bootstrap.runtime_tools`` — rather than via the plugin surface.
"""

from __future__ import annotations

from ..tool_selection import BatchToolRegistry
from .batch_control_tool import BatchControlTool
from .batch_create_tool import BatchCreateTool
from .batch_item_update_tool import BatchItemUpdateTool
from .batch_review_tool import BatchReviewTool


def build_batch_tools(
    registry: BatchToolRegistry,
) -> tuple[BatchCreateTool, BatchControlTool, BatchItemUpdateTool, BatchReviewTool]:
    """Construct only the foreground orchestrators with inventory access."""
    return BatchCreateTool(registry), BatchControlTool(registry), BatchItemUpdateTool(), BatchReviewTool(registry)


__all__ = [
    "build_batch_tools",
    "BatchControlTool",
    "BatchCreateTool",
    "BatchItemUpdateTool",
    "BatchReviewTool",
]
