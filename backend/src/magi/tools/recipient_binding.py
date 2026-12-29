"""Keep permission decisions bound to the selected implementation and provider."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Protocol

from magi_plugin_sdk.tools import Tool

from magi.core.tool_context import ToolExecutionContext
from magi.plugins.providers import PluginProviderRegistry


class RecipientRegistry(Protocol):
    def get_tool(self, tool_name: str) -> object | None: ...
    def registration_guard(self, tool: Tool) -> Callable[[], bool]: ...
    def providers_for(self, tool: Tool) -> PluginProviderRegistry | None: ...


def pin_recipient(
    registry: RecipientRegistry, name: str, arguments: dict[str, Any], host: ToolExecutionContext,
) -> None:
    """Record dynamic recipients before approval and revalidate at consumption."""
    if name in {"weather", "web-fetch", "web-search"}:
        from .providers.catalog import INFORMATION_TOOLS, provider_catalog

        tool = registry.get_tool(name)
        if isinstance(tool, Tool) and type(tool) in INFORMATION_TOOLS:
            current = registry.registration_guard(tool)
            catalog = provider_catalog(tool, plugins=registry.providers_for(tool))
            host.protect_input(name, arguments, lambda: current() and catalog.current())
    elif name == "delegate_to_external_coder":
        from .delegation_context import pin_delegation

        pin_delegation(registry, name, arguments, host)
    elif name == "image-generation":
        from .builtin.image_generation_tool import ImageGenerationTool
        from .image_context import image_target

        tool = registry.get_tool(name)
        if type(tool) is ImageGenerationTool:
            current = registry.registration_guard(tool)
            selected = image_target()
            host.protect_input(name, arguments, lambda: current() and selected == image_target())
