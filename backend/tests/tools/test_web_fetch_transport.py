"""Exercise web-fetch destination policy on the built-in HTTP path."""

import asyncio
import socket
from unittest.mock import AsyncMock

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from _shared.capability_tools import invoke_tool
from magi.tools.builtin.web_fetch_tool import WebFetchTool
from magi.config.models import AppConfig, ProviderConfig
from magi.tools.providers.web_fetch import CurlFetchProvider, PlaywrightFetchProvider
from magi.tools.providers.web_fetch.http_fetch import HttpFetchProvider
from magi_plugin_sdk.tools import ToolErrorCode
from magi.core.tool_context import ToolExecutionContext
from magi.tools.utils.network_safety import WebFetchPolicyError


@pytest.mark.asyncio
async def test_http_uses_the_approved_addresses_and_keeps_each_origin(monkeypatch):
    hosts = []
    resolved = []

    async def page(request):
        hosts.append(request.host)
        if request.path == "/start":
            raise web.HTTPFound(f"http://second.example:{server.port}/result")
        return web.Response(text="Catalogue entry")

    app = web.Application()
    app.router.add_get("/{path}", page)
    async with TestServer(app, host="127.0.0.1") as server:
        async def lookup(host, port, **kwargs):
            # Each origin is resolved by the policy, once per hop.
            assert host in {"first.example", "second.example"}
            assert host not in resolved
            resolved.append(host)
            return [(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("127.0.0.1", port))]

        monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", lookup)
        result = await HttpFetchProvider().execute({
            "url": f"http://first.example:{server.port}/start",
            "allow_private_network": True,
            "private_network_allowlist": [f"first.example:{server.port}", f"second.example:{server.port}"],
        }, ProviderConfig())
        assert hosts == [f"first.example:{server.port}", f"second.example:{server.port}"]
        assert resolved == ["first.example", "second.example"]
        assert result["html"] == "Catalogue entry"
        assert result["final_url"] == f"http://second.example:{server.port}/result"


@pytest.mark.asyncio
async def test_policy_denial_is_terminal_through_automatic_web_fetch(monkeypatch):
    tool = WebFetchTool()
    monkeypatch.setattr(
        "magi.tools.information_context.blocked_url_target_reason", AsyncMock(return_value=None)
    )
    first_call = AsyncMock(side_effect=WebFetchPolicyError("Destination is unavailable."))
    monkeypatch.setattr(HttpFetchProvider, "execute", first_call)
    browser = AsyncMock()
    curl = AsyncMock()
    monkeypatch.setattr(PlaywrightFetchProvider, "execute", browser)
    monkeypatch.setattr(CurlFetchProvider, "execute", curl)
    result = await invoke_tool(tool,
        {"url": "https://unavailable.example/catalogue", "mode": "auto"},
        ToolExecutionContext(agent_id="test"),
    )
    assert result.error_code == ToolErrorCode.POLICY_BLOCKED.value
    first_call.assert_awaited_once()
    browser.assert_not_awaited()
    curl.assert_not_awaited()


@pytest.mark.asyncio
async def test_cached_page_uses_current_routing_and_access_settings(monkeypatch):
    tool = WebFetchTool()
    config = AppConfig()
    options = config.tools.web_fetch
    monkeypatch.setattr("magi.tools.providers.catalog.get_config", lambda: config)
    monkeypatch.setattr(
        "magi.tools.information_context.blocked_url_target_reason", AsyncMock(return_value=None)
    )
    fetch = AsyncMock(return_value={"provider": "http", "html": "text"})
    monkeypatch.setattr(HttpFetchProvider, "execute", fetch)
    context = ToolExecutionContext(agent_id="test")
    params = {"url": "https://cache.example/catalogue", "mode": "http"}
    first = await invoke_tool(tool, params, context)
    assert first.success
    assert (await invoke_tool(tool, params, context)).data["cached"]
    options.allow_private_network = True
    options.private_network_allowlist = ["assets.example"]
    assert not (await invoke_tool(tool, params, context)).data.get("cached")
    config.network.enabled = True
    assert not (await invoke_tool(tool, params, context)).data.get("cached")
    assert fetch.await_count == 3
