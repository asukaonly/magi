"""Resolve concrete provider fields against the owner-published settings surface."""

from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit

from magi_plugin_sdk.tools import Tool, ToolConfigSpec

from .builtin.weather_tool import WeatherTool
from .builtin.web_fetch_tool import WebFetchTool
from .builtin.web_search_tool import WebSearchTool


def published_specs(tool: Tool) -> list[ToolConfigSpec]:
    """Only the concrete owners can publish fields in center configuration."""
    if type(tool) not in (WeatherTool, WebSearchTool):
        return []
    return tool.list_config_specs()


def provider_setting(tool: Tool, path: str) -> ToolConfigSpec:
    """Templates grant access only to providers named on that specification."""
    for spec in published_specs(tool):
        if "{provider}" not in spec.path:
            if path == spec.path:
                return spec
        elif any(path == spec.path.replace("{provider}", name) for name in spec.providers or ()):
            return spec
    raise ValueError("Unknown tool setting.")


def provider_value(spec: ToolConfigSpec, path: str, value: object) -> str:
    if spec.read_only or not isinstance(value, str) or (spec.enum and value not in spec.enum):
        raise ValueError("Invalid tool setting.")
    if path == "providers.qweather.base_url":
        parsed = urlsplit(value if "://" in value else f"//{value}")
        if parsed.username or parsed.password or (value and not parsed.hostname):
            raise ValueError("Invalid weather API host.")
        return parsed.netloc
    return value


def tool_updates(tool: Tool, updates: dict[str, Any]) -> dict[str, object]:
    """The product settings flow additionally owns fetch network policy."""
    result: dict[str, object] = {}
    for path, value in updates.items():
        if type(tool) is WebFetchTool:
            if path in {"allow_private_network", "allow_rfc2544_benchmark_range"} and isinstance(value, bool):
                result[path] = value
            elif path == "private_network_allowlist" and isinstance(value, list) and all(
                isinstance(item, str) for item in value
            ):
                result[path] = value
            else:
                raise ValueError("Invalid web fetch network setting.")
        else:
            result[path] = provider_value(provider_setting(tool, path), path, value)
    return result
