"""Discovery and diagnostics over the live registration index."""

from __future__ import annotations

from typing import Any

from magi.core.tool_context import ToolExecutionContext
from magi.core.tool_scope import run_allows_tool

from .registry_index import RegistryIndex, skill_tool_name


class ToolRegistryLookup(RegistryIndex):
    """Read permissions and filters from the installed schema."""

    def list_tools(
        self,
        category: str | None = None,
        tags: list[str] | None = None,
        enabled_features: list[str] | None = None,
    ) -> list[str]:
        """Return enabled model-callable tools in registration order."""
        enabled = set(enabled_features) if enabled_features is not None else None
        requested = set(tags or ())
        names = []
        with self._registration_lock:
            entries = tuple(self._registrations.values())
        for entry in entries:
            if not self._is_tool_enabled(entry.name):
                continue
            schema = entry.tool.get_schema()
            triggers = schema.metadata.get("invocation_triggers")
            if triggers is not None and "model" not in triggers:
                continue
            if category and category != schema.category:
                continue
            if requested and not requested.issubset(schema.tags):
                continue
            if enabled is not None and not enabled.issuperset(schema.feature_flags):
                continue
            names.append(entry.name)
        return names

    def requestable_names(self, context: ToolExecutionContext) -> set[str]:
        """Current candidates before ranking. No permissions are granted here."""
        names = set()
        role = context.env_vars.get("role", "guest")
        permitted = context.may_request_tool

        def in_scope(name: str) -> bool:
            return run_allows_tool(context.execution_preset, name, memory=context.allow_memory_lookup)

        for name in self.list_tools(enabled_features=context.enabled_features):
            tool = self.get_tool(name)
            if tool is None:
                continue
            roles = tool.get_schema().allowed_roles
            if roles and role not in roles:
                continue
            if in_scope(name) and (permitted is None or permitted(name)):
                names.add(name)
        for skill in self._skills:
            canonical = skill_tool_name(skill)
            if in_scope(canonical) and (permitted is None or permitted(canonical)):
                names.add(canonical)
        return names

    def get_tool_info(self, tool_name: str) -> dict[str, Any] | None:
        """Describe the same registration that owns these statistics."""
        from .catalog_context import describe_tool

        entry = self.lookup_registration(tool_name)
        if entry is None or not self._is_tool_enabled(entry.name):
            return None
        info = describe_tool(entry.tool)
        info["stats"] = entry.stats.get_stats()
        return info

    def get_all_tools_info(self, enabled_features: list[str] | None = None) -> list[dict[str, Any]]:
        """Include model-callable tools and skills only."""
        tools_info = [
            info for name in self.list_tools(enabled_features=enabled_features)
            if (info := self.get_tool_info(name)) is not None
        ]
        for skill_metadata in self._skills.values():
            tools_info.append(
                {
                    "name": skill_metadata.name,
                    "description": skill_metadata.description,
                    "category": skill_metadata.category or "skill",
                    "type": "skill",
                    "argument_hint": skill_metadata.argument_hint,
                    "user_invocable": skill_metadata.user_invocable,
                    "context": skill_metadata.context,
                    "agent": skill_metadata.agent,
                    "tags": skill_metadata.tags,
                    "parameters": [],
                    "examples": [],
                }
            )

        return tools_info

    def get_stats(self, tool_name: str | None = None) -> dict[str, Any]:
        """Return execution statistics for active registrations."""
        if tool_name:
            entry = self.lookup_registration(tool_name)
            return {entry.name: entry.stats.get_stats()} if entry else {}
        with self._registration_lock:
            return {name: entry.stats.get_stats() for name, entry in self._registrations.items()}
