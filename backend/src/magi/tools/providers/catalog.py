"""Select native transports and active connection providers on the host."""

from __future__ import annotations

from dataclasses import dataclass, field
from hashlib import blake2b
import json
from secrets import token_bytes
from typing import Any

from magi_plugin_sdk.tools import Tool

from magi.config import get_config
from magi.config.models import AppConfig, ProviderConfig, WeatherToolSettings, WebFetchToolSettings, WebSearchToolSettings
from magi.plugins.providers import PluginProviderRegistry, SelectedProvider
from ..builtin.weather_tool import WeatherTool
from ..builtin.web_fetch_tool import WebFetchTool
from ..builtin.web_search_tool import WebSearchTool
from .base import Provider

INFORMATION_TOOLS = (WeatherTool, WebSearchTool, WebFetchTool)
_CACHE_SECRET = token_bytes(32)
_Settings = WeatherToolSettings | WebSearchToolSettings | WebFetchToolSettings


def native_providers(name: str) -> tuple[Provider, ...]:
    if name == "weather":
        from .weather import OpenMeteoProvider, QWeatherProvider

        return OpenMeteoProvider(), QWeatherProvider()
    if name == "web-search":
        from .web_search import (
            BraveSearchProvider, DuckDuckGoSearchProvider, PerplexitySearchProvider, SearXNGSearchProvider,
            TavilySearchProvider,
        )

        return (
            DuckDuckGoSearchProvider(), BraveSearchProvider(), PerplexitySearchProvider(), SearXNGSearchProvider(),
            TavilySearchProvider(),
        )
    if name == "web-fetch":
        from .web_fetch import CurlFetchProvider, HttpFetchProvider, PlaywrightFetchProvider

        return HttpFetchProvider(), PlaywrightFetchProvider(), CurlFetchProvider()
    raise ValueError("Unsupported provider catalog")


def _settings(config: AppConfig, name: str) -> _Settings:
    if name == "weather":
        return config.tools.weather
    if name == "web-search":
        return config.tools.web_search
    if name == "web-fetch":
        return config.tools.web_fetch
    raise ValueError("Unsupported provider catalog")


@dataclass(frozen=True, slots=True)
class ProviderSlot:
    name: str
    ready: bool
    native: Provider | None = None
    config: ProviderConfig = field(default_factory=ProviderConfig, repr=False)
    selection: SelectedProvider | None = field(default=None, repr=False)


@dataclass(frozen=True, slots=True)
class ProviderCatalog:
    """Only the active owner can use the routes captured by this selection."""

    name: str
    settings: _Settings = field(repr=False)
    proxy_url: str | None = field(repr=False)
    providers: tuple[ProviderSlot, ...]
    plugins: PluginProviderRegistry | None = field(repr=False)

    @property
    def names(self) -> tuple[str, ...]:
        return tuple(slot.name for slot in self.providers)

    @property
    def available(self) -> tuple[str, ...]:
        return tuple(slot.name for slot in self.providers if slot.ready)

    def current(self) -> bool:
        """Recheck the data destination after approval, DNS, pacing and provider awaits."""
        config = get_config()
        if self.settings != _settings(config, self.name) or self.proxy_url != config.network.proxy_url():
            return False
        if self.plugins is None:
            return True
        names = []
        for slot in self.providers:
            if slot.selection is None:
                continue
            if not slot.selection.current() or slot.selection.implementation.is_ready() != slot.ready:
                return False
            names.append(slot.name)
        return names == self.plugins.names("web_search")

    def cache_key(self, audience: tuple[str, ...], parameters: dict[str, Any]) -> bytes:
        """Partition cached results without retaining credentials, endpoints or caller identifiers."""
        payload = [
            self.name, audience, parameters, self.settings.model_dump(mode="json"), self.proxy_url, self.available,
            [(slot.selection.registration_id, slot.selection.connection.model_dump(mode="json"))
             for slot in self.providers if slot.selection],
        ]
        return blake2b(
            json.dumps(payload, sort_keys=True, allow_nan=False).encode(), key=_CACHE_SECRET, digest_size=32,
        ).digest()


def provider_catalog(
    tool: Tool, *, plugins: PluginProviderRegistry | None = None, config: AppConfig | None = None,
) -> ProviderCatalog:
    if type(tool) not in INFORMATION_TOOLS:
        raise ValueError("Only registered information tools can select providers")
    if type(tool) is not WebSearchTool:
        plugins = None
    name = tool.get_schema().name
    config = config or get_config()
    settings = _settings(config, name).model_copy(deep=True)
    slots: list[ProviderSlot] = []
    for provider in native_providers(name):
        value = (
            ProviderConfig() if isinstance(settings, WebFetchToolSettings)
            else settings.providers.get(provider.name, ProviderConfig())
        )
        slots.append(ProviderSlot(provider.name, provider.is_ready(value), native=provider, config=value))

    if plugins is not None:
        native = {slot.name for slot in slots}
        for key in plugins.names("web_search"):
            if key in native:
                raise ValueError("A connection provider cannot replace a native transport")
            selected = plugins.select("web_search", key)
            if selected is not None:
                slots.append(ProviderSlot(key, selected.implementation.is_ready(), selection=selected))
    return ProviderCatalog(name, settings, config.network.proxy_url(), tuple(slots), plugins)
