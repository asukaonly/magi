"""Live-registry validation for batch worker tool selections."""

from __future__ import annotations

from magi.core.tool_scope import run_allows_tool

from typing import Any, Protocol


class BatchToolSelectionError(ValueError):
    """Raised when a batch requests an unavailable or disallowed tool."""


class BatchToolRegistry(Protocol):
    """Registry operations needed to validate the provider-facing tool surface."""

    def resolve_tool_name(self, tool_name: str) -> str: ...

    def get_tool(self, tool_name: str) -> Any | None: ...


def default_batch_tool_names() -> tuple[str, ...]:
    """Return the default read and reporting tools for one batch worker run."""
    return (
        "web-search",
        "web-fetch",
        "file_read",
        "file_list",
        "file_info",
        "batch_item_update",
    )


def resolve_batch_tool_names(
    raw_tools: object | None,
    *,
    registry: BatchToolRegistry | None,
) -> list[str]:
    """Bind workers to registered host reads and lease-scoped reporting."""
    if registry is None:
        raise BatchToolSelectionError("batch tool selection requires the live tool registry")

    if raw_tools is None or raw_tools == []:
        requested: list[object] = list(default_batch_tool_names())
    elif isinstance(raw_tools, list):
        requested = raw_tools
    else:
        raise BatchToolSelectionError("handler_config.tools must be an array of tool names")

    resolved: list[str] = []
    for index, raw_name in enumerate(requested):
        if not isinstance(raw_name, str) or not raw_name.strip():
            raise BatchToolSelectionError(
                f"handler_config.tools[{index}] must be a non-empty string"
            )
        requested_name = raw_name.strip()
        canonical_name = registry.resolve_tool_name(requested_name)
        if not run_allows_tool("batch", canonical_name) or registry.get_tool(canonical_name) is None:
            raise BatchToolSelectionError(
                f"batch tool '{requested_name}' is not available for unattended work"
            )
        if canonical_name not in resolved:
            resolved.append(canonical_name)

    if "batch_item_update" not in resolved:
        if registry.get_tool("batch_item_update") is None:
            raise BatchToolSelectionError(
                "required batch tool 'batch_item_update' is not available in the live tool registry"
            )
        resolved.append("batch_item_update")
    return resolved


__all__ = [
    "BatchToolRegistry",
    "BatchToolSelectionError",
    "default_batch_tool_names",
    "resolve_batch_tool_names",
]
