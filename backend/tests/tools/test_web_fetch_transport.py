"""Exercise web-fetch destination policy on the built-in HTTP path."""

import asyncio
import socket
from unittest.mock import AsyncMock

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from magi.tools.builtin.web_fetch_tool import WebFetchTool
from magi.tools.providers.base import ProviderConfig
from magi.tools.providers.web_fetch.http_fetch import HttpFetchProvider
from magi.tools.schema import ToolErrorCode, ToolExecutionContext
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
        "magi.tools.builtin.web_fetch_tool.blocked_url_target_reason", AsyncMock(return_value=None)
    )
    first = tool.get_provider("http")
    first_call = AsyncMock(side_effect=WebFetchPolicyError("Destination is unavailable."))
    monkeypatch.setattr(first, "execute", first_call)
    browser = AsyncMock()
    curl = AsyncMock()
    monkeypatch.setattr(tool.get_provider("browser"), "execute", browser)
    monkeypatch.setattr(tool.get_provider("curl"), "execute", curl)
    result = await tool.execute(
        {"url": "https://unavailable.example/catalogue", "mode": "auto"},
        ToolExecutionContext(agent_id="test"),
    )
    assert result.error_code == ToolErrorCode.POLICY_BLOCKED.value
    first_call.assert_awaited_once()
    browser.assert_not_awaited()
    curl.assert_not_awaited()


@pytest.mark.asyncio
async def test_cached_page_uses_current_routing_and_access_settings(monkeypatch):
    from types import SimpleNamespace

    from magi.tools.schema import ToolResult

    tool = WebFetchTool()
    options = SimpleNamespace(allow_private_network=False, private_network_allowlist=[])
    network = SimpleNamespace(proxy_url=lambda: None)
    monkeypatch.setattr("magi.tools.builtin.web_fetch_tool.get_config", lambda: SimpleNamespace(
        tools=SimpleNamespace(web_fetch=options), network=network,
    ))
    monkeypatch.setattr(
        "magi.tools.builtin.web_fetch_tool.blocked_url_target_reason", AsyncMock(return_value=None)
    )
    fetch = AsyncMock(return_value=ToolResult(success=True, data={"provider": "http", "html": "text"}))
    monkeypatch.setattr(tool, "execute_with_provider", fetch)
    context = ToolExecutionContext(agent_id="test")
    params = {"url": "https://cache.example/catalogue", "mode": "http"}
    first = await tool.execute(params, context)
    assert first.success
    assert (await tool.execute(params, context)).data["cached"]
    options.allow_private_network = True
    options.private_network_allowlist = ["assets.example"]
    assert not (await tool.execute(params, context)).data.get("cached")
    network.proxy_url = lambda: "http://proxy.example:8080"
    assert not (await tool.execute(params, context)).data.get("cached")
    assert fetch.await_count == 3
