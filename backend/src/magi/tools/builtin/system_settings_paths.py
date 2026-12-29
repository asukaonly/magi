"""Path parsing and discovery helpers for system-settings."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal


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
