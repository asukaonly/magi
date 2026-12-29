"""Provider grants, cache scopes and transport policy share a single authority."""

from __future__ import annotations

from _shared.capability_tools import dispatch_registered
import asyncio
from unittest.mock import AsyncMock

import pytest

from magi_plugin_sdk.providers import WebSearchHit, WebSearchRequest, WebSearchResult
from magi_plugin_sdk.runtime import PluginConnection

from agent.permission_helpers import AllowAllPermissionGateway
from magi.agent.execution.invocation_permission import authorize_tool
from magi.config.models import AppConfig
from magi.control.permission import ToolOrigin
from magi.core.tool_context import ToolExecutionContext
from magi.plugins.providers import PluginProviderRegistry
from magi.tools.builtin.web_fetch_tool import WebFetchTool
from magi.tools.builtin.web_search_tool import WebSearchTool
from magi.tools.providers.catalog import ProviderSlot
from magi.tools.providers.dispatch import dispatch
from magi.tools.providers.http_errors import ProviderRateLimitError
from magi.tools.providers.web_fetch import HttpFetchProvider
from magi.tools.providers.web_search import BraveSearchProvider, DuckDuckGoSearchProvider
from magi.tools.registry import ToolRegistry


class _ConnectionSearch:
    def __init__(self):
        self.execute = AsyncMock(return_value=WebSearchResult(
            results=[WebSearchHit(title="article", url="https://example.org/article")],
        ))

    def is_ready(self):
        return True


def _bind(monkeypatch):
    config = AppConfig()
    config.network.enabled = True
    config.network.username = "user"
    config.network.password = "private-proxy"
    config.tools.web_search.providers["brave"].api_key = "private-search-key"
    config.tools.web_search.default_provider = "source:search"
    monkeypatch.setattr("magi.tools.providers.catalog.get_config", lambda: config)
    monkeypatch.setattr(BraveSearchProvider, "execute", AsyncMock(side_effect=AssertionError("Unexpected fallback")))
    monkeypatch.setattr(DuckDuckGoSearchProvider, "execute", AsyncMock(side_effect=AssertionError("Unexpected fallback")))
    connection = PluginConnection(
        connection_id="source", plugin_id="search", display_name="Test source", enabled=True,
        settings={"marker": "private-connection"},
    )
    connections = {"source": connection}
    providers = PluginProviderRegistry(get_connection=connections.get)
    registry = ToolRegistry()
    registry.register(WebSearchTool, providers=providers)

    def attach():
        provider = _ConnectionSearch()
        remove = providers.register(
            plugin_id="search", connection_id="source", kind="web_search", provider_id="source:search",
            implementation=provider,
        )
        return provider, remove

    return registry, config, connections, attach


def _context():
    return ToolExecutionContext(agent_id="test", env_vars={"session_id": "one", "user_id": "me"})


async def _approve(registry, parameters, context):
    decision = await authorize_tool(
        AllowAllPermissionGateway(), registry, tool_name="web-search", arguments=parameters,
        session_id="one", turn_id="t", workspace=None, agent_id="test", origin=ToolOrigin.CHAT, context=context,
    )
    assert decision.allowed


@pytest.mark.asyncio
async def test_only_bound_parameters_cross_the_connection_and_reload_invalidates_the_cache(monkeypatch):
    registry, config, connections, attach = _bind(monkeypatch)
    provider, remove = attach()
    parameters = {"query": "why", "start_date": "2025-01-02", "num_results": 2, "provider": "brave"}
    first = await dispatch_registered(registry, "web-search", parameters, _context())
    assert first.success and first.data["actual_provider"] == "source:search"
    provider.execute.assert_awaited_once_with(WebSearchRequest(query="why after:2025-01-02", num_results=2))
    assert (await dispatch_registered(registry, "web-search", parameters, _context())).data["cached"]
    for change in ("credentials", "connection", "proxy"):
        if change == "credentials":
            config.tools.web_search.providers["brave"].api_key = "another-private-key"
        elif change == "connection":
            connections["source"] = connections["source"].model_copy(update={"revision": 2})
        else:
            config.network.port += 1
        fresh = await dispatch_registered(registry, "web-search", parameters, _context())
        assert fresh.success and not fresh.data.get("cached")
    assert provider.execute.await_count == 4
    remove()
    replacement, _ = attach()
    assert (await dispatch_registered(registry, "web-search", parameters, _context())).success
    replacement.execute.assert_awaited_once()
    assert "private-" not in repr(registry.get_tool("web-search")._cache)
    assert "private-" not in repr(provider.execute.await_args_list)


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["connection", "default", "proxy", "owner", "credentials"])
async def test_grant_cannot_be_redirected_between_permission_and_execution(monkeypatch, change):
    registry, config, connections, attach = _bind(monkeypatch)
    provider, remove = attach()
    ctx = _context()
    args = {"query": "ticket"}
    await _approve(registry, args, ctx)
    if change == "connection":
        connections.clear()
    elif change == "default":
        config.tools.web_search.default_provider = "duckduckgo"
    elif change == "proxy":
        config.network.port += 1
    elif change == "credentials":
        config.tools.web_search.providers["brave"].api_key = "different"
    else:
        remove()
        attach()
    rejected = await dispatch_registered(registry, "web-search", args, ctx)
    assert rejected.error_code == "POLICY_BLOCKED"
    provider.execute.assert_not_called()
    BraveSearchProvider.execute.assert_not_called()
    DuckDuckGoSearchProvider.execute.assert_not_called()


@pytest.mark.asyncio
async def test_revocation_while_waiting_for_a_rate_slot_stops_all_candidates(monkeypatch):
    registry, config, _, attach = _bind(monkeypatch)
    config.tools.web_search.default_provider = "brave"
    provider, remove = attach()

    class Limiter:
        async def wait(self, name):
            remove()

    monkeypatch.setattr("magi.tools.providers.dispatch.get_web_search_rate_limiter", Limiter)
    result = await dispatch_registered(registry, "web-search", {"query": "ticket"}, _context())
    assert result.error_code == "POLICY_BLOCKED"
    provider.execute.assert_not_called()
    BraveSearchProvider.execute.assert_not_called()
    DuckDuckGoSearchProvider.execute.assert_not_called()


@pytest.mark.asyncio
async def test_disconnect_discards_late_data_and_prevents_fallback(monkeypatch):
    registry, _, _, attach = _bind(monkeypatch)
    provider, remove = attach()

    async def disconnect(request):
        remove()
        return WebSearchResult(results=[WebSearchHit(title="revoked", url="https://example.org/")])

    provider.execute.side_effect = disconnect
    result = await dispatch_registered(registry, "web-search", {"query": "ticket"}, _context())
    assert result.error_code == "POLICY_BLOCKED" and "revoked" not in repr(result)
    assert registry.get_tool("web-search")._cache == {}
    BraveSearchProvider.execute.assert_not_called()
    DuckDuckGoSearchProvider.execute.assert_not_called()


@pytest.mark.asyncio
async def test_page_cache_requires_fresh_dns_admission_and_the_exact_session(monkeypatch):
    registry = ToolRegistry()
    registry.register(WebFetchTool)
    dns = AsyncMock(side_effect=[None, None, None, "Destination is no longer public"])
    read = AsyncMock(return_value={"html": "cached article"})
    monkeypatch.setattr("magi.tools.information_context.blocked_url_target_reason", dns)
    monkeypatch.setattr(HttpFetchProvider, "execute", read)
    task = {"url": "https://example.org/page", "mode": "http"}
    assert (await dispatch_registered(registry, "web-fetch", task, _context())).success
    assert (await dispatch_registered(registry, "web-fetch", task, _context())).data["cached"]
    other = ToolExecutionContext(agent_id="test", env_vars={"session_id": "two", "user_id": "me"})
    assert not (await dispatch_registered(registry, "web-fetch", task, other)).data.get("cached")
    denied = await dispatch_registered(registry, "web-fetch", task, _context())
    assert denied.error_code == "POLICY_BLOCKED" and "cached article" not in str(denied)
    assert read.await_count == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("exc,code", [
    (TimeoutError(), "TIMEOUT"),
    (asyncio.TimeoutError(), "TIMEOUT"),
    (ProviderRateLimitError("private", retry_after_seconds=3), "RATE_LIMITED"),
    (RuntimeError("private"), "PROVIDER_ERROR"),
])
async def test_provider_errors_preserve_classification_without_transport_details(monkeypatch, exc, code):
    monkeypatch.setattr(DuckDuckGoSearchProvider, "execute", AsyncMock(side_effect=exc))
    result = await dispatch(
        ProviderSlot("duckduckgo", True, native=DuckDuckGoSearchProvider()), {},
        proxy_url=None, authorized=AsyncMock(return_value=True),
    )
    assert not result.success and result.error_code == code
    assert "private" not in str(result)
    if code == "RATE_LIMITED":
        assert result.data == {"retry_after_seconds": 3}
