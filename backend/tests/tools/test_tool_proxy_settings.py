"""Transport credentials and cache identities stay on the host."""

from unittest.mock import AsyncMock

import pytest

from _shared.capability_tools import invoke_tool
from magi.config.models import AppConfig, ProxyType
from magi.core.tool_context import ToolExecutionContext
from magi.i18n import language_context
from magi.tools.builtin.weather_tool import WeatherTool
from magi.tools.builtin.web_fetch_tool import WebFetchTool
from magi.tools.builtin.web_search_tool import WebSearchTool
from magi.tools.providers.http_errors import SearchChallenge
from magi.tools.providers.weather import QWeatherProvider
from magi.tools.providers.web_fetch import HttpFetchProvider
from magi.tools.providers.web_search import DuckDuckGoSearchProvider


def _context(agent_id: str = "test-agent") -> ToolExecutionContext:
    return ToolExecutionContext(agent_id=agent_id, env_vars={"turn_id": "turn-test"})


@pytest.mark.asyncio
@pytest.mark.parametrize("tool,provider,params", [
    (WebSearchTool, DuckDuckGoSearchProvider, {"query": "magi"}),
    (WeatherTool, QWeatherProvider, {"location": "Hangzhou"}),
    (WebFetchTool, HttpFetchProvider, {"url": "https://example.com", "mode": "http"}),
])
@pytest.mark.parametrize("proxy_url", [None, "socks5://127.0.0.1:7890"])
async def test_only_native_transport_receives_the_selected_proxy(monkeypatch, tool, provider, params, proxy_url):
    config = AppConfig()
    config.network.enabled = proxy_url is not None
    config.network.proxy_type = ProxyType.SOCKS5
    config.tools.weather.default_provider = "qweather"
    config.tools.weather.providers["qweather"].api_key = "weather-key"
    monkeypatch.setattr("magi.tools.providers.catalog.get_config", lambda: config)
    monkeypatch.setattr("magi.tools.information_context.blocked_url_target_reason", AsyncMock(return_value=None))
    execute = AsyncMock(return_value={"results": [], "html": "<p>ok</p>"})
    monkeypatch.setattr(provider, "execute", execute)
    result = await invoke_tool(tool(), params, _context())
    assert result.success, result.error
    execute.assert_awaited_once()
    payload, settings = execute.await_args.args
    assert payload["proxy_url"] == proxy_url
    assert settings.api_key == ("weather-key" if tool is WeatherTool else None)
    assert "weather-key" not in str(result)


@pytest.mark.asyncio
async def test_challenge_is_a_terminal_typed_result_in_the_current_language(monkeypatch):
    monkeypatch.setattr(DuckDuckGoSearchProvider, "execute", AsyncMock(side_effect=SearchChallenge()))
    with language_context("zh-CN"):
        result = await invoke_tool(WebSearchTool(), {"query": "magi"}, _context())
    assert not result.success and result.error_code == "PROVIDER_CHALLENGE"
    assert result.data["retryable"] is False and result.data["terminal"] is True
    assert "反机器人验证" in result.error
    assert "user_message_template" not in result.data and "llm_guidance" not in result.data


@pytest.mark.asyncio
async def test_web_search_same_turn_retry_returns_the_verified_provider_results(monkeypatch):
    execute = AsyncMock(return_value={
        "results": [{"title": "Hangzhou Metro", "url": "https://example.com/metro", "description": "route details"}],
    })
    monkeypatch.setattr(DuckDuckGoSearchProvider, "execute", execute)
    tool = WebSearchTool()
    query = {"query": "杭州 西站 地铁", "num_results": 3}
    first = await invoke_tool(tool, query, _context())
    second = await invoke_tool(tool, query, _context())
    assert first.success and second.success
    assert second.data["cached"] and second.data["results"] == first.data["results"]
    assert second.data["actual_provider"] == first.data["actual_provider"] == "duckduckgo"
    second.data["results"][0].clear()
    third = await invoke_tool(tool, query, _context())
    assert third.data["results"] == first.data["results"]
    execute.assert_awaited_once()


@pytest.mark.asyncio
async def test_search_cache_is_scoped_to_the_principal_session_agent_and_literal_request(monkeypatch):
    execute = AsyncMock(return_value={"results": []})
    monkeypatch.setattr(DuckDuckGoSearchProvider, "execute", execute)
    tool = WebSearchTool()
    for agent in ("a", "b"):
        await invoke_tool(tool, {"query": "杭州 西站 地铁", "num_results": 3}, _context(agent))
    for owner, session in (("Me", "session"), ("me", "session"), ("me", "SESSION")):
        context = ToolExecutionContext(agent_id="a", env_vars={"user_id": owner, "session_id": session})
        for query in ('"Case"', '"case"', '"a  b"', '"a b"'):
            await invoke_tool(tool, {"query": query, "num_results": 3}, context)
            assert (await invoke_tool(tool, {"query": query, "num_results": 3}, context)).data["cached"]
    assert execute.await_count == 14
