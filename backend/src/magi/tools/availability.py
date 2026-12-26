"""One enablement decision for tool discovery, settings and dispatch."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ..config.models import AppConfig


def tool_enabled(name: str, *, config: AppConfig | None = None) -> bool:
    """A configured tool is unavailable when its settings cannot be loaded."""
    try:
        if name == "delegate_to_external_coder":
            from .code_agent.settings import load_settings

            return load_settings().enabled
        if name not in {"bash", "powershell", "web-search", "web-fetch", "weather"}:
            return True

        if config is None:
            from ..config import get_config

            config = get_config()
        return getattr(config.tools, name.replace("-", "_")).enabled is True
    except (OSError, ValueError, AttributeError, RuntimeError):
        return False


__all__ = ["tool_enabled"]
