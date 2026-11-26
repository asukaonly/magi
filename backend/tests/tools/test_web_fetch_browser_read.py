"""Read-only Chromium transport contracts and an optional local rendering journey."""

import asyncio
import base64
import gzip
import os
import socket
from contextlib import AsyncExitStack
from unittest.mock import AsyncMock, Mock

import pytest
from aiohttp import ClientTimeout, web
from multidict import CIMultiDict

from magi.tools.providers.base import ProviderConfig
from magi.tools.providers.web_fetch import browser_read
from magi.tools.providers.web_fetch.playwright_fetch import PlaywrightFetchProvider
from magi.tools.utils.network_safety import WebFetchPolicyError, WebFetchTargetPolicy


class ResourceResponse:
    def __init__(self, chunks):
        self.status = 200
        self.headers = CIMultiDict({"Content-Encoding": "gzip", "Transfer-Encoding": "chunked"})
        self.raw_headers = (
            (b"X-Tag", b"first"), (b"X-Tag", b"second"), (b"Content-Encoding", b"gzip"),
            (b"Content-Length", b"21"), (b"Transfer-Encoding", b"chunked"),
        )
        self.content = self
        self.chunks = chunks

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        pass

    async def iter_chunked(self, size):
        for chunk in self.chunks:
            yield chunk


def install_checked_session(monkeypatch, response):
    calls = []

    class Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            pass

        def request(self, method, url, **options):
            calls.append((method, url, options))
            return response

    def factory(target, **options):
        assert target.addresses == ("127.0.0.1",)
        assert options["proxy_url"] is None
        return Session()

    monkeypatch.setattr(browser_read, "checked_session", factory)
    return calls


@pytest.mark.asyncio
async def test_resource_fulfils_the_decoded_representation_with_duplicate_headers(monkeypatch):
    calls = install_checked_session(monkeypatch, ResourceResponse([b"catalogue"]))
    url = "http://127.0.0.1/catalogue"
    policy = WebFetchTargetPolicy(True, ("127.0.0.1:80",))
    result = await browser_read._read_resource(
        {"method": "GET", "url": url, "headers": {"Accept": "text/plain"}}, policy, ClientTimeout(total=1),
    )
    assert calls == [("GET", url, {"headers": {"Accept": "text/plain"}, "allow_redirects": False})]
    assert base64.b64decode(result["body"]) == b"catalogue"
    assert base64.b64decode(result["binaryResponseHeaders"]).split(b"\0") == [b"X-Tag: first", b"X-Tag: second"]


@pytest.mark.asyncio
async def test_resource_enforces_the_decoded_byte_limit(monkeypatch):
    install_checked_session(monkeypatch, ResourceResponse([b"three", b" more"]))
    monkeypatch.setattr(browser_read, "_MAX_RESPONSE_BYTES", 5)
    with pytest.raises(RuntimeError, match="response limit"):
        await browser_read._read_resource(
            {"method": "GET", "url": "http://127.0.0.1/catalogue", "headers": {}},
            WebFetchTargetPolicy(True, ("127.0.0.1:80",)), ClientTimeout(total=1),
        )


@pytest.mark.asyncio
async def test_renderer_only_opens_connections_for_read_only_requests(monkeypatch):
    read = AsyncMock()
    monkeypatch.setattr(browser_read, "resolve_web_fetch_target", read)
    with pytest.raises(WebFetchPolicyError, match="GET and HEAD"):
        await browser_read._read_resource(
            {"method": "POST", "url": "http://127.0.0.1/catalogue", "headers": {}},
            WebFetchTargetPolicy(), ClientTimeout(total=1),
        )
    read.assert_not_awaited()


@pytest.mark.asyncio
async def test_main_document_policy_decision_reaches_the_caller(monkeypatch):
    url = "https://catalogue.example/"
    cdp = Mock()

    async def send(method, params=None):
        if method == "Page.getFrameTree":
            return {"frameTree": {"frame": {"id": "main"}}}
        return {}

    cdp.send = AsyncMock(side_effect=send)
    cdp.detach = AsyncMock()
    page = Mock()
    page.context.new_cdp_session = AsyncMock(return_value=cdp)
    finished = asyncio.Event()

    async def navigate(*args, **kwargs):
        handle = cdp.on.call_args.args[1]
        handle({"requestId": "catalogue", "frameId": "main", "resourceType": "Document",
                "request": {"method": "GET", "headers": {}, "url": url}})
        try:
            await asyncio.Event().wait()
        finally:
            finished.set()

    decision = WebFetchPolicyError("The configured policy did not approve this catalogue.")
    monkeypatch.setattr(browser_read, "read_page", navigate)
    monkeypatch.setattr(browser_read, "resolve_web_fetch_target", AsyncMock(side_effect=decision))
    with pytest.raises(WebFetchPolicyError) as failure:
        await browser_read.read_direct_page(page, url, wait_until="load", timeout_ms=1000, policy=WebFetchTargetPolicy())
    assert failure.value is decision
    cdp.send.assert_any_await("Fetch.failRequest", {"requestId": "catalogue", "errorReason": "Aborted"})
    cdp.detach.assert_awaited_once()
    assert finished.is_set()


async def start_origin(stack, application, hostname):
    runner = web.AppRunner(application)
    await runner.setup()
    stack.push_async_callback(runner.cleanup)
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    return f"http://{hostname}:{runner.addresses[0][1]}"


@pytest.mark.skipif(os.environ.get("MAGI_TEST_WEB_FETCH_CHROMIUM") != "1", reason="requires local Chromium")
@pytest.mark.asyncio
async def test_local_chromium_follows_redirect_and_renders_cross_origin_script(monkeypatch):
    seen = []

    async with AsyncExitStack() as stack:
        asset = web.Application()

        async def javascript(request):
            seen.append((request.method, request.host, request.path))
            script = b"""fetch('/labels', {method: 'HEAD'}).then(r => {
                document.title = 'Catalogue ' + r.headers.get('X-Tag');
            });"""
            return web.Response(body=gzip.compress(script), content_type="application/javascript",
                                headers={"Content-Encoding": "gzip"})

        asset.router.add_get("/catalogue.js", javascript)
        asset_url = await start_origin(stack, asset, "assets.example")
        pages = web.Application()

        async def catalogue(request):
            seen.append((request.method, request.host, request.path))
            return web.Response(text=f'<html><head><script src="{asset_url}/catalogue.js"></script></head></html>',
                                content_type="text/html")

        async def labels(request):
            seen.append((request.method, request.host, request.path))
            return web.Response(headers=[("X-Tag", "red"), ("X-Tag", "blue")])

        pages.router.add_get("/catalogue", catalogue)
        pages.router.add_head("/labels", labels)
        page_url = await start_origin(stack, pages, "catalogue.example")
        entry = web.Application()

        async def redirect(request):
            seen.append((request.method, request.host, request.path))
            raise web.HTTPFound(location=f"{page_url}/catalogue")

        entry.router.add_get("/start", redirect)
        entry_url = await start_origin(stack, entry, "entry.example")
        origins = [origin.removeprefix("http://") for origin in (entry_url, page_url, asset_url)]

        async def loopback(host, port, **_kwargs):
            assert f"{host}:{port}" in origins
            return [(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("127.0.0.1", port))]

        monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", loopback)
        params = {
            "url": f"{entry_url}/start", "timeout_ms": 15000, "allow_private_network": True,
            "private_network_allowlist": origins,
        }
        result = await PlaywrightFetchProvider().execute(params, ProviderConfig())
        assert result["final_url"] == f"{page_url}/catalogue"
        assert result["status_code"] == 200
        assert result["title"] == "Catalogue red, blue"
        assert seen == [
            ("GET", origins[0], "/start"), ("GET", origins[1], "/catalogue"),
            ("GET", origins[2], "/catalogue.js"), ("HEAD", origins[1], "/labels"),
        ]
