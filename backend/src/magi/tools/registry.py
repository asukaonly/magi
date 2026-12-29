"""
Tool registry.

Provides tool registration, lookup, execution, and monitoring.
"""

from __future__ import annotations

import asyncio
import logging
import threading
from collections import defaultdict
from collections.abc import Callable
from contextlib import AbstractContextManager
from typing import TYPE_CHECKING, Any

from magi_plugin_sdk.capability_tools import CapabilityContext, CapabilityTool
from magi_plugin_sdk.tools import Tool

from magi.core.tool_context import ToolExecutionContext

from .registry_execution import ToolRegistryExecutionMixin
from .registry_lookup import ToolRegistryLookupMixin
from .registry_model_names import ToolRegistryModelNamesMixin
from .registry_skills import ToolRegistrySkillMixin
from .registry_stats import ToolExecutionStats

if TYPE_CHECKING:
    from magi.plugins.providers import PluginProviderRegistry
    from ..skills.schema import SkillMetadata

logger = logging.getLogger(__name__)


class ToolRegistry(
    ToolRegistryLookupMixin,
    ToolRegistryModelNamesMixin,
    ToolRegistrySkillMixin,
    ToolRegistryExecutionMixin,
):
    """
    Tool registry.

    Manages tool registration, lookup, execution, and statistics.
    """

    def __init__(self) -> None:
        self._registration_lock = threading.RLock()
        self._tool_package_ids: dict[str, str | None] = {}
        self._tool_providers: dict[str, PluginProviderRegistry] = {}
        self._tool_owners: dict[str, object | None] = {}
        self._tool_registration_tokens: dict[str, object] = {}
        self._tools: dict[str, type[Tool]] = {}
        self._tool_instances: dict[str, Tool] = {}
        self._tool_aliases: dict[str, str] = {
            "ask": "ask_user_question",
        }
        self._category_index: dict[str, list[str]] = defaultdict(list)
        self._tag_index: dict[str, list[str]] = defaultdict(list)
        self._stats: dict[str, ToolExecutionStats] = defaultdict(ToolExecutionStats)
        self._skills: dict[str, "SkillMetadata"] = {}
        self._owned_skills: dict[str, "SkillMetadata"] = {}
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
    ) -> AbstractContextManager[CapabilityContext]:
        from .invocation_context import capability_context

        return capability_context(self, tool, parameters, context)

    def registration_guard(self, tool: Tool) -> Callable[[], bool]:
        """Pin this registration even when the same object is later registered again."""
        name = tool.get_schema().name
        token = self._tool_registration_tokens.get(name)
        return lambda: (
            token is not None and self._tool_registration_tokens.get(name) is token
            and self._tool_instances.get(name) is tool
        )

    def providers_for(self, tool: Tool) -> PluginProviderRegistry | None:
        """Return the host catalog bound to exactly this active registration."""
        name = tool.get_schema().name
        if self._tool_instances.get(name) is not tool:
            return None
        return self._tool_providers.get(name)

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
        """
        Register a tool.

        Args:
            tool_class: Tool class to register.
        """
        temp_instance = tool_instance if tool_instance is not None else tool_class()
        schema = temp_instance.get_schema()

        if registered_name is not None:
            schema = schema.model_copy(update={"name": registered_name})
            temp_instance.schema = schema
        tool_name = schema.name
        token = object()

        with self._registration_lock:
            if tool_name in self._tools or tool_name in self._tool_aliases:
                raise ValueError(f"Tool already registered: {tool_name}")
            if providers is not None:
                from .builtin.delegate_to_external_coder_tool import DelegateToExternalCoderTool
                from .builtin.web_search_tool import WebSearchTool

                if type(temp_instance) is WebSearchTool:
                    self._tool_providers[tool_name] = providers
                elif type(temp_instance) is DelegateToExternalCoderTool:
                    temp_instance.adapter_names = lambda: (
                        tuple(providers.names("external_agent"))
                        if self._tool_registration_tokens.get(tool_name) is token else ()
                    )
                    self._tool_providers[tool_name] = providers
            self._tool_package_ids[tool_name] = plugin_id
            self._tools[tool_name] = tool_class
            self._tool_instances[tool_name] = temp_instance
            self._tool_owners[tool_name] = owner_id
            self._tool_registration_tokens[tool_name] = token
            self._category_index[schema.category].append(tool_name)
            for tag in dict.fromkeys(schema.tags):
                self._tag_index[tag].append(tool_name)
            self._stats[tool_name] = ToolExecutionStats()

        logger.info(f"Registered tool: {tool_name} (category: {schema.category})")

        def dispose() -> None:
            with self._registration_lock:
                if self._tool_registration_tokens.get(tool_name) is token:
                    self.unregister(tool_name, owner_id=owner_id)

        return dispose

    def owned_tool_instances(self, owner_id: object) -> tuple[Tool, ...]:
        """Retain exact instances for cleanup after their owner is unregistered."""
        with self._registration_lock:
            return tuple(
                tool for name, tool in self._tool_instances.items()
                if self._tool_owners[name] == owner_id
            )

    def unregister(self, tool_name: str, *, owner_id: object | None = None) -> bool:
        """
        Unregister a tool.

        Args:
            tool_name: Tool name.

        Returns:
            True if successful.
        """
        with self._registration_lock:
            if tool_name not in self._tools or self._tool_owners[tool_name] != owner_id:
                return False
            schema = self._tool_instances[tool_name].get_schema()
            self._category_index[schema.category].remove(tool_name)
            for tag in dict.fromkeys(schema.tags):
                self._tag_index[tag].remove(tool_name)
            self._tool_providers.pop(tool_name, None)
            del self._tool_package_ids[tool_name]
            del self._tools[tool_name]
            del self._tool_instances[tool_name]
            del self._tool_owners[tool_name]
            del self._tool_registration_tokens[tool_name]
            del self._stats[tool_name]
            self.remove_model_names(tool_name)

        logger.info(f"Unregistered tool: {tool_name}")
        return True


tool_registry = ToolRegistry()


__all__ = ["ToolExecutionStats", "ToolRegistry", "tool_registry"]
