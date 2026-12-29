"""
Tool registry.

Provides tool registration, lookup, execution, and monitoring.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from contextlib import AbstractContextManager
from typing import TYPE_CHECKING, Any

from magi_plugin_sdk.capability_tools import CapabilityContext, CapabilityTool
from magi_plugin_sdk.tools import Tool

from magi.core.tool_context import ToolExecutionContext

from .registry_execution import ToolRegistryExecutionMixin
from .registry_index import ToolRegistration
from .registry_lookup import ToolRegistryLookup

if TYPE_CHECKING:
    from magi.plugins.providers import PluginProviderRegistry

logger = logging.getLogger(__name__)


class ToolRegistry(
    ToolRegistryLookup,
    ToolRegistryExecutionMixin,
):
    """
    Tool registry.

    Manages tool registration, lookup, execution, and statistics.
    """

    def __init__(self) -> None:
        super().__init__()
        self._user_content_clear_condition = asyncio.Condition()
        self._user_content_clear_active = False
        self._active_tool_invocations = 0
        self._active_tool_invocation_lineages: dict[str, int] = {}
        self._tool_effect_ledger = None
        self._tool_effect_ledger_required = False

    def bind_tool_effect_ledger(self, ledger, *, required: bool = True) -> None:
        """Bind durable effect governance to canonical tool invocations."""
        self._tool_effect_ledger = ledger
        self._tool_effect_ledger_required = bool(required)

    def unbind_tool_effect_ledger(self) -> None:
        """Remove the runtime-owned effect ledger during shutdown."""
        self._tool_effect_ledger = None
        self._tool_effect_ledger_required = False

    def resolve_tool_effect_ledger(self):
        """Return the bound ledger and whether effect calls require it."""
        return self._tool_effect_ledger, self._tool_effect_ledger_required

    def _bind_capability(
        self, tool: CapabilityTool, parameters: dict[str, Any], context: ToolExecutionContext,
    ) -> AbstractContextManager[CapabilityContext | None]:
        from .invocation_context import capability_context

        return capability_context(self, tool, parameters, context)

    def register(
        self,
        tool_class: type[Tool],
        *,
        owner_id: object | None = None,
        tool_instance: Tool | None = None,
        registered_name: str | None = None,
        plugin_id: str | None = None,
        providers: PluginProviderRegistry | None = None,
    ) -> Callable[[], None]:
        """Install one atomic registration and return its owner-bound disposer."""
        tool = tool_instance if tool_instance is not None else tool_class()
        schema = tool.get_schema()
        name = registered_name if registered_name is not None else schema.name

        with self._registration_lock:
            if name in self._registrations or name in self._model_names:
                raise ValueError(f"Tool already registered: {name}")
            if any(existing.tool is tool for existing in self._registrations.values()):
                raise ValueError("Tool instance already registered")
            if registered_name is not None:
                tool.schema = schema.model_copy(update={"name": name})
            if providers is not None:
                from .builtin.delegate_to_external_coder_tool import DelegateToExternalCoderTool
                from .builtin.web_search_tool import WebSearchTool

                if type(tool) not in (WebSearchTool, DelegateToExternalCoderTool):
                    providers = None
            entry = ToolRegistration(name, tool, owner_id, plugin_id, providers)
            if providers is not None and type(tool) is DelegateToExternalCoderTool:
                tool.adapter_names = lambda: (
                    tuple(providers.names("external_agent"))
                    if self._registrations.get(name) is entry else ()
                )
            self._registrations[name] = entry

        logger.info("Registered tool: %s (category: %s)", name, schema.category)

        def dispose() -> None:
            with self._registration_lock:
                if self._registrations.get(name) is entry:
                    self.unregister(name, owner_id=owner_id)

        return dispose

    def unregister(self, tool_name: str, *, owner_id: object | None = None) -> bool:
        """Revoke the registration and its model exports together."""
        with self._registration_lock:
            entry = self._registrations.get(tool_name)
            if entry is None or entry.owner != owner_id:
                return False
            del self._registrations[tool_name]
            self._remove_exports(entry)

        logger.info("Unregistered tool: %s", tool_name)
        return True


tool_registry = ToolRegistry()


__all__ = ["ToolRegistry", "tool_registry"]
