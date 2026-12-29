"""Path parsing and discovery helpers for system-settings."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal


@dataclass(frozen=True, slots=True)
class SettingsPath:
    """An explicit, unmodified app or tool address."""

    path: str
    scope: Literal["app", "tool"]
    tool_name: str | None
    target_path: str

    @staticmethod
    def belongs_to_app(path: str) -> bool:
        """The app owns skill selection. Registered tools own their own fields."""
        return path == "app.tools.skills" or (
            path.startswith("app.") and path != "app.tools" and not path.startswith("app.tools.")
        )

    @classmethod
    def parse(cls, path: object) -> SettingsPath:
        """Reject implicit scopes, empty components and private attributes."""
        if not isinstance(path, str):
            raise ValueError("Expected a settings path string")
        parts = path.split(".")
        if any(
            not part or part.startswith("_") or not part.isprintable()
            or any(char.isspace() for char in part)
            for part in parts
        ):
            raise ValueError("Settings paths require explicit, nonempty field names")
        if cls.belongs_to_app(path):
            return cls(path, "app", None, ".".join(parts[1:]))
        if parts[0] == "tool" and len(parts) >= 3:
            return cls(path, "tool", parts[1], ".".join(parts[2:]))
        raise ValueError("Use 'app.<path>' or 'tool.<tool_name>.<path>'")


class SystemSettingsPathMixin:
    """Discover configuration fields exposed by registered tools."""

    schema: Any

    def _collect_tool_specs(self) -> list[dict[str, Any]]:
        """Collect tool-scoped config specs from registered tools."""
        from ..registry import tool_registry

        specs: list[dict[str, Any]] = []
        for tool_name in tool_registry.list_tools():
            if tool_name == self.schema.name:
                continue

            tool = tool_registry.get_tool(tool_name)
            if not tool:
                continue

            list_specs = getattr(tool, "list_system_config_specs", None)
            config_specs = list_specs() if callable(list_specs) else tool.list_config_specs()
            for item in config_specs:
                full_path = f"tool.{tool_name}.{item.path}"
                specs.append(
                    {
                        "path": full_path,
                        "type": item.type,
                        "description": item.description,
                        "sensitive": item.sensitive,
                        "read_only": item.read_only,
                        "scope": "tool",
                        "tool": tool_name,
                    }
                )

        return specs


__all__ = ["SystemSettingsPathMixin"]
