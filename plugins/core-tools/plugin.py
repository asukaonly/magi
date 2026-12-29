"""Official built-in tools plugin."""
from __future__ import annotations

from magi_plugin_sdk import Plugin
from magi.tools.builtin.catalog import CORE_TOOL_CLASSES


class CoreToolsPlugin(Plugin):
    """Registers the bundled capabilities through the plugin runtime."""

    def get_tools(self) -> list[type]:
        return list(CORE_TOOL_CLASSES)
