"""
Tests for web-fetch tool behavior and fallback logic.
"""

import asyncio
import socket
from types import MethodType, SimpleNamespace

import pytest

from magi.tools.builtin.web_fetch_tool import WebFetchTool
from magi.tools.providers.base import ProviderConfig
from magi.tools.utils.network_safety import blocked_url_target_reason
from magi.tools.schema import ToolExecutionContext, ToolResult, ToolErrorCode


def _context() -> ToolExecutionContext:
    return ToolExecutionContext(agent_id="test-agent")


@pytest.mark.parametrize("include_metadata", [False, True])
def test_fetch_reports_content_truncation_even_without_provider_metadata(include_metadata):
    result = WebFetchTool()._build_output(
        provider_data={"html": "abcdefghij"}, output_format="html", max_chars=5,
        include_metadata=include_metadata, mode="http", attempts=["http"],
    )
    assert result.data["content"] == "abcde"
    assert result.data["total_chars"] == 10
    assert result.data["content_truncated"] is True


def _allow_tool_network_safety(monkeypatch) -> None:
    async def allow(
        _url,
        *,
        allow_private_network=False,
        private_network_allowlist=None,
        allow_rfc2544_benchmark_range=False,
    ):
        _ = (
            allow_private_network,
            private_network_allowlist,
            allow_rfc2544_benchmark_range,
        )
        return None

    monkeypatch.setattr(
        "magi.tools.builtin.web_fetch_tool.blocked_url_target_reason",
        allow,
    )


@pytest.mark.asyncio
async def test_network_safety_blocks_private_targets():
    assert await blocked_url_target_reason("http://localhost:3000")
    assert await blocked_url_target_reason("http://10.0.0.1/status")
    assert await blocked_url_target_reason("http://169.254.169.254/latest/meta-data")


@pytest.mark.asyncio
async def test_network_safety_allows_explicit_private_allowlist():
    assert (
        await blocked_url_target_reason(
            "http://localhost:3000",
            allow_private_network=True,
            private_network_allowlist=["localhost:3000"],
        )
        is None
    )
    assert (
        await blocked_url_target_reason(
            "http://10.0.0.12/status",
            allow_private_network=True,
            private_network_allowlist=["10.0.0.0/24"],
        )
        is None
    )
    assert await blocked_url_target_reason(
        "http://localhost:4000",
        allow_private_network=True,
        private_network_allowlist=["localhost:3000"],
    )


@pytest.mark.asyncio
async def test_network_safety_allows_rfc2544_only_for_hostname_resolution(monkeypatch):
    loop = asyncio.get_running_loop()

    async def fake_getaddrinfo(*args, **kwargs):  # type: ignore[no-untyped-def]
        _ = (args, kwargs)
        return [(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("198.18.0.42", 443))]

    monkeypatch.setattr(loop, "getaddrinfo", fake_getaddrinfo)

    blocked = await blocked_url_target_reason("https://example.com")
    allowed = await blocked_url_target_reason(
        "https://example.com",
        allow_rfc2544_benchmark_range=True,
    )
    literal = await blocked_url_target_reason(
        "https://198.18.0.42",
        allow_rfc2544_benchmark_range=True,
    )

    assert blocked and "RFC 2544 benchmark range" in blocked
    assert allowed is None
    assert literal and "RFC 2544 benchmark range" in literal


@pytest.mark.asyncio
async def test_network_safety_applies_private_allowlist_to_resolved_addresses(monkeypatch):
    loop = asyncio.get_running_loop()

    async def fake_getaddrinfo(*args, **kwargs):  # type: ignore[no-untyped-def]
        _ = (args, kwargs)
        return [(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("10.0.0.12", 443))]

    monkeypatch.setattr(loop, "getaddrinfo", fake_getaddrinfo)

    assert (
        await blocked_url_target_reason(
            "https://service.example",
            allow_private_network=True,
            private_network_allowlist=["10.0.0.0/24"],
        )
        is None
    )


@pytest.mark.asyncio
async def test_network_safety_requires_successful_resolution(monkeypatch):
    loop = asyncio.get_running_loop()

    async def failing_getaddrinfo(*args, **kwargs):  # type: ignore[no-untyped-def]
        _ = (args, kwargs)
        raise socket.gaierror(8, "nodename nor servname provided")

    monkeypatch.setattr(loop, "getaddrinfo", failing_getaddrinfo)

    blocked = await blocked_url_target_reason(
        "https://internal.corp.example",
    )
    assert blocked and "dns_unresolvable_blocked" in blocked


@pytest.mark.asyncio
async def test_http_fetch_provider_bounds_response_bytes(monkeypatch):
    from magi.tools.providers.web_fetch.http_fetch import HttpFetchProvider

    class _FakeContent:
        async def iter_chunked(self, size: int):
            _ = size
            for _ in range(10):
                yield b"a" * 1024

    class _FakeResponse:
        status = 200
        headers = {"Content-Type": "text/html"}
        url = "https://example.com"
        charset = "utf-8"
        content = _FakeContent()

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

    class _FakeSession:
        def __init__(self, *args, **kwargs):
            _ = (args, kwargs)

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        def get(self, *args, **kwargs):
            _ = (args, kwargs)
            return _FakeResponse()

    provider = HttpFetchProvider()
    monkeypatch.setattr(provider, "MAX_RESPONSE_BYTES", 2500)
    monkeypatch.setattr(
        "magi.tools.providers.web_fetch.http_fetch.resolve_web_fetch_target",
        lambda url, policy: asyncio.sleep(0, result=SimpleNamespace(url=url)),
    )
    monkeypatch.setattr(
        "magi.tools.providers.web_fetch.http_fetch.checked_session",
        _FakeSession,
    )
    result = await provider.execute({"url": "https://example.com"}, ProviderConfig())
    assert len(result["html"]) == 2500


@pytest.mark.asyncio
async def test_invalid_url_returns_error():
    tool = WebFetchTool()
    result = await tool.execute({"url": "example.com"}, _context())

    assert result.success is False
    assert result.error_code == ToolErrorCode.INVALID_URL.value


@pytest.mark.parametrize(
    "case_target_url",
    [
        pytest.param(
            "http://127.0.0.1:8000/admin", id="private_network_url_is_blocked_before_provider_call"
        ),
        pytest.param("http://localhost:3000", id="localhost_url_is_blocked_before_provider_call"),
    ],
)
@pytest.mark.asyncio
async def test_local_network_targets_are_blocked_before_provider_access(case_target_url):
    tool = WebFetchTool()
    called = False

    async def fake_execute_with_provider(self, provider_name, params):
        nonlocal called
        called = True
        return ToolResult(success=True, data={"provider": provider_name, "html": "unexpected"})

    tool.execute_with_provider = MethodType(fake_execute_with_provider, tool)
    result = await tool.execute({"url": case_target_url}, _context())
    assert result.success is False
    assert result.error_code == ToolErrorCode.POLICY_BLOCKED.value
    assert called is False


@pytest.mark.asyncio
async def test_private_network_allowlist_passes_policy_to_provider(monkeypatch):
    tool = WebFetchTool()
    captured = {}
    fake_config = SimpleNamespace(
        network=SimpleNamespace(proxy_url=lambda: None),
        tools=SimpleNamespace(
            web_fetch=SimpleNamespace(
                allow_rfc2544_benchmark_range=True,
                allow_private_network=True,
                private_network_allowlist=["localhost:3000"],
            )
        ),
    )
    monkeypatch.setattr("magi.tools.builtin.web_fetch_tool.get_config", lambda: fake_config)

    async def fake_execute_with_provider(self, provider_name, params):
        captured["params"] = params
        return ToolResult(
            success=True,
            data={
                "provider": provider_name,
                "url": params["url"],
                "final_url": params["url"],
                "status_code": 200,
                "content_type": "text/html",
                "title": "Local",
                "html": "<html><body><p>ok</p></body></html>",
                "rendered": False,
            },
        )

    tool.execute_with_provider = MethodType(fake_execute_with_provider, tool)

    result = await tool.execute({"url": "http://localhost:3000", "mode": "http"}, _context())

    assert result.success is True
    assert captured["params"]["allow_rfc2544_benchmark_range"] is True
    assert captured["params"]["allow_private_network"] is True
    assert captured["params"]["private_network_allowlist"] == ["localhost:3000"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "url,reason_code",
    [
        ("https://example.com", "FAKE_IP_COMPATIBILITY_REQUIRED"),
        ("https://198.18.0.42", "POLICY_BLOCKED"),
    ],
)
async def test_fake_ip_block_reason_distinguishes_hostname_from_literal(
    monkeypatch, url, reason_code
):
    from unittest.mock import AsyncMock

    tool = WebFetchTool()
    execute = AsyncMock()
    monkeypatch.setattr(tool, "execute_with_provider", execute)

    async def fake_block(*args, **kwargs):  # type: ignore[no-untyped-def]
        _ = (args, kwargs)
        return (
            "host 'example.com' resolved to blocked address 198.18.0.42 "
            "(address is in the RFC 2544 benchmark range used by TUN fake-IP proxies)."
        )

    monkeypatch.setattr(
        "magi.tools.builtin.web_fetch_tool.blocked_url_target_reason",
        fake_block,
    )

    result = await tool.execute({"url": url}, _context())

    assert result.success is False
    assert result.error_code == ToolErrorCode.POLICY_BLOCKED.value
    assert result.data["reason_code"] == reason_code

    execute.assert_not_awaited()


@pytest.mark.asyncio
async def test_web_fetch_reuses_cached_success(monkeypatch):
    _allow_tool_network_safety(monkeypatch)
    tool = WebFetchTool()
    calls = 0

    async def fake_execute_with_provider(self, provider_name, params):
        nonlocal calls
        calls += 1
        return ToolResult(
            success=True,
            data={
                "provider": provider_name,
                "url": params["url"],
                "final_url": params["url"],
                "status_code": 200,
                "content_type": "text/html",
                "title": "Cached",
                "html": f"<html><body><p>call {calls}</p></body></html>",
                "rendered": False,
            },
        )

    tool.execute_with_provider = MethodType(fake_execute_with_provider, tool)

    first = await tool.execute({"url": "https://example.com", "mode": "http"}, _context())
    second = await tool.execute({"url": "https://example.com", "mode": "http"}, _context())

    assert first.success is True
    assert second.success is True
    assert second.data["cached"] is True
    assert "call 1" in second.data["content"]
    assert calls == 1


@pytest.mark.asyncio
async def test_auto_fallback_uses_browser_for_js_shell(monkeypatch):
    _allow_tool_network_safety(monkeypatch)
    tool = WebFetchTool()

    async def fake_execute_with_provider(self, provider_name, params):
        if provider_name == "http":
            return ToolResult(
                success=True,
                data={
                    "provider": "http",
                    "url": params["url"],
                    "final_url": params["url"],
                    "status_code": 200,
                    "content_type": "text/html",
                    "title": "",
                    "html": "<html><body><div id='app'></div><script>a()</script><script>b()</script><script>c()</script></body></html>",
                    "rendered": False,
                },
            )
        if provider_name == "browser":
            return ToolResult(
                success=True,
                data={
                    "provider": "browser",
                    "url": params["url"],
                    "final_url": params["url"],
                    "status_code": 200,
                    "content_type": "text/html",
                    "title": "Rendered Page",
                    "html": "<html><body><h1>Hello</h1><p>Rendered content</p></body></html>",
                    "rendered": True,
                },
            )
        return ToolResult(success=False, error="should not call curl")

    tool.execute_with_provider = MethodType(fake_execute_with_provider, tool)

    result = await tool.execute({"url": "https://example.com", "mode": "auto"}, _context())

    assert result.success is True
    assert result.data["provider"] == "browser"
    assert result.data["attempts"] == ["http", "browser"]


@pytest.mark.asyncio
async def test_auto_fallback_to_curl_when_browser_fails(monkeypatch):
    _allow_tool_network_safety(monkeypatch)
    tool = WebFetchTool()

    async def fake_execute_with_provider(self, provider_name, params):
        if provider_name == "http":
            return ToolResult(
                success=True,
                data={
                    "provider": "http",
                    "url": params["url"],
                    "final_url": params["url"],
                    "status_code": 200,
                    "content_type": "text/html",
                    "title": "",
                    "html": "<html><body><div id='root'></div><script>a()</script><script>b()</script><script>c()</script></body></html>",
                    "rendered": False,
                },
            )
        if provider_name == "browser":
            return ToolResult(success=False, error="playwright missing", error_code="PROVIDER_ERROR")
        if provider_name == "curl":
            return ToolResult(
                success=True,
                data={
                    "provider": "curl",
                    "url": params["url"],
                    "final_url": params["url"],
                    "status_code": None,
                    "content_type": "text/html",
                    "title": "",
                    "html": "<html><body><p>fallback</p></body></html>",
                    "rendered": False,
                },
            )
        return ToolResult(success=False, error="unexpected provider")

    tool.execute_with_provider = MethodType(fake_execute_with_provider, tool)

    result = await tool.execute({"url": "https://example.com", "mode": "auto"}, _context())

    assert result.success is True
    assert result.data["provider"] == "curl"
    assert result.data["attempts"] == ["http", "browser", "curl"]


@pytest.mark.asyncio
async def test_default_output_is_markdown(monkeypatch):
    _allow_tool_network_safety(monkeypatch)
    tool = WebFetchTool()

    async def fake_execute_with_provider(self, provider_name, params):
        return ToolResult(
            success=True,
            data={
                "provider": provider_name,
                "url": params["url"],
                "final_url": params["url"],
                "status_code": 200,
                "content_type": "text/html",
                "title": "Doc",
                "html": "<html><body><h1>Title</h1><p>Paragraph</p></body></html>",
                "rendered": False,
            },
        )

    tool.execute_with_provider = MethodType(fake_execute_with_provider, tool)

    result = await tool.execute({"url": "https://example.com", "mode": "http"}, _context())

    assert result.success is True
    assert result.data["output_format"] == "markdown"
    assert "# Title" in result.data["content"]


@pytest.mark.asyncio
@pytest.mark.parametrize("preset", ["child_review", "batch", "skill", "background"])
async def test_unattended_fetch_does_not_inherit_private_network_or_browser(monkeypatch, preset):
    from unittest.mock import AsyncMock

    config = SimpleNamespace(
        tools=SimpleNamespace(web_fetch=SimpleNamespace(
            allow_private_network=True, private_network_allowlist=["localhost:3000"],
            allow_rfc2544_benchmark_range=True,
        )),
        network=SimpleNamespace(proxy_url=lambda: None),
    )
    monkeypatch.setattr("magi.tools.builtin.web_fetch_tool.get_config", lambda: config)
    tool = WebFetchTool()
    direct = AsyncMock(return_value=ToolResult(success=True))
    monkeypatch.setattr(tool, "_handle_direct_fetch", direct)
    context = ToolExecutionContext(agent_id="background", execution_preset=preset)
    for url in ("http://127.0.0.1:3000", "http://198.18.0.1"):
        result = await tool.execute({"url": url}, context)
        assert not result.success
    direct.assert_not_awaited()
    result = await tool.execute({"url": "https://1.1.1.1", "mode": "browser"}, context)
    assert result.success
    request = direct.await_args.args[0]
    assert request.mode == "http" and not request.private_network_allowlist
    assert not request.allow_private_network and not request.allow_rfc2544_benchmark_range
    config.network.proxy_url = lambda: "http://localhost:3000"
    result = await tool.execute({"url": "https://1.1.1.1"}, context)
    assert not result.success and direct.await_count == 1


@pytest.mark.asyncio
async def test_fetch_shares_one_declared_timeout_between_all_providers(monkeypatch):
    from magi_plugin_sdk.deadline import Deadline

    _allow_tool_network_safety(monkeypatch)
    tool = WebFetchTool()
    assert tool.get_schema().timeout == 120
    attempts = []

    async def fail(mode, parameters):
        attempts.append((mode, parameters["timeout_ms"]))
        await asyncio.sleep(0.01)
        return ToolResult(success=False, error="unavailable")

    monkeypatch.setattr(tool, "execute_with_provider", fail)
    await Deadline.after(2, source="attempt").run(
        lambda: tool.execute({"url": "https://example.invalid/1", "timeout_ms": 120000}, _context()),
    )
    assert [name for name, _ in attempts] == ["http", "browser", "curl"]
    assert 0 < attempts[2][1] < attempts[1][1] < attempts[0][1] <= 2000


@pytest.mark.asyncio
async def test_fetch_deadline_stops_before_next_provider(monkeypatch):
    _allow_tool_network_safety(monkeypatch)
    tool = WebFetchTool()
    attempts = []

    async def hang(mode, parameters):
        attempts.append(mode)
        await asyncio.Event().wait()

    monkeypatch.setattr(tool, "execute_with_provider", hang)
    result = await asyncio.wait_for(
        tool.execute({"url": "https://example.invalid/2", "timeout_ms": 1000}, _context()), 3,
    )
    assert not result.success and result.error_code == ToolErrorCode.TIMEOUT.value
    assert attempts == ["http"]
