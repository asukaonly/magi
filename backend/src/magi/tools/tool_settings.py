"""Resolve concrete provider fields against the owner-published settings surface."""

from __future__ import annotations

from typing import Any, Literal, Optional
from urllib.parse import urlsplit

from pydantic import BaseModel, Field
from magi_plugin_sdk.tools import Tool

from magi.plugins.providers import PluginProviderRegistry
from .providers.catalog import ProviderCatalog, provider_catalog

from .builtin.weather_tool import WeatherTool
from .builtin.web_fetch_tool import WebFetchTool
from .builtin.web_search_tool import WebSearchTool


class ToolConfigSpec(BaseModel):
    """A published center-owned tool setting."""
    path: str = Field(..., description="Config path (relative to tool namespace)")
    type: Literal["string", "integer", "float", "boolean", "array", "object"] = Field(
        default="string", description="Config value type"
    )
    description: str = Field(default="", description="Config item description")
    sensitive: bool = Field(default=False, description="Can be set but not read")
    read_only: bool = Field(default=False, description="Cannot be changed")
    required: bool = Field(default=False, description="Whether this config is required")
    default: Optional[Any] = Field(default=None, description="Default value")
    enum: Optional[list[Any]] = Field(default=None, description="Enum values for selection")
    placeholder: Optional[str] = Field(default=None, description="Input placeholder hint")
    providers: Optional[list[str]] = Field(default=None, description="Providers that this spec applies to")


def published_specs(tool: Tool, catalog: ProviderCatalog | None) -> list[ToolConfigSpec]:
    """Only native owners can publish fields. Connection settings stay with the plugin."""
    if type(tool) not in (WeatherTool, WebSearchTool) or catalog is None:
        return []
    weather = type(tool) is WeatherTool
    return [
        ToolConfigSpec(
            path="default_provider", required=True, enum=list(catalog.names),
            description="Default weather provider" if weather else "Default web search provider",
        ),
        ToolConfigSpec(
            path="providers.{provider}.api_key", description="Provider API key", required=True, sensitive=True,
            providers=["qweather"] if weather else ["brave", "perplexity", "tavily"],
        ),
        ToolConfigSpec(
            path="providers.{provider}.base_url",
            description="Provider base URL override" if weather else "Search endpoint override or self-hosted instance URL",
            providers=["qweather"] if weather else ["duckduckgo", "searxng"],
        ),
    ]


def provider_setting(tool: Tool, path: str, catalog: ProviderCatalog | None) -> ToolConfigSpec:
    """Templates grant access only to providers named on that specification."""
    for spec in published_specs(tool, catalog):
        if "{provider}" not in spec.path:
            if path == spec.path:
                return spec
        elif any(path == spec.path.replace("{provider}", name) for name in spec.providers or ()):
            return spec
    raise ValueError("Unknown tool setting.")


def provider_value(spec: ToolConfigSpec, path: str, value: object) -> str:
    if spec.read_only or not isinstance(value, str) or (spec.enum is not None and value not in spec.enum):
        raise ValueError("Invalid tool setting.")
    if path.endswith(".base_url") and value:
        weather_host = path == "providers.qweather.base_url"
        parsed = urlsplit(f"//{value}" if weather_host and "://" not in value else value)
        if (
            not parsed.hostname or parsed.username is not None or parsed.query or parsed.fragment
            or any(char.isspace() for char in value) or parsed.port == 0
            or (parsed.scheme not in {"http", "https"} and not (weather_host and not parsed.scheme))
        ):
            raise ValueError("Expected an HTTP endpoint without embedded credentials.")
        if weather_host:
            return parsed.netloc
    return value


def tool_updates(
    tool: Tool, updates: dict[str, Any], *, plugins: PluginProviderRegistry | None,
) -> dict[str, object]:
    """The product settings flow additionally owns fetch network policy."""
    catalog = provider_catalog(tool, plugins=plugins) if type(tool) in (WeatherTool, WebSearchTool) else None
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
            result[path] = provider_value(provider_setting(tool, path, catalog), path, value)
    return result
