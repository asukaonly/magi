"""Transport contracts for the curl web-fetch provider, without external requests."""

import asyncio
import socket
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio

from magi.tools.providers.base import ProviderConfig
from magi.tools.providers.web_fetch import curl_fetch
from magi_plugin_sdk.subprocess import BoundedStreamOutput, BoundedSubprocessResult


CATALOGUE_URL = "https://xn--bcher-kva.example.:8443/catalogue?lang=de"


def completed_transfer(*, truncated=False, returncode=0, timed_out=False):
    body = b"<html>catalogue</html>"
    return BoundedSubprocessResult(
        returncode=returncode,
        stdout=BoundedStreamOutput(body, len(body) + int(truncated), truncated, None),
        stderr=BoundedStreamOutput(b"", 0, False, None),
        timed_out=timed_out,
    )


@pytest_asyncio.fixture
async def transfer(monkeypatch):
    dns = AsyncMock(return_value=[
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("192.0.2.20", 8443)),
        (socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("2001:db8::2", 8443, 0, 0)),
    ])
    run = AsyncMock(return_value=completed_transfer())
    monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", dns)
    monkeypatch.setattr(curl_fetch, "run_bounded_subprocess", run)
    return dns, run


@pytest.fixture
def catalogue_params():
    return {
        "url": "https://bücher.example.:8443/catalogue?lang=de",
        "timeout_ms": 9000,
        "allow_private_network": True,
        "private_network_allowlist": ["xn--bcher-kva.example:8443"],
    }


@pytest.mark.asyncio
async def test_direct_transfer_uses_approved_addresses_and_original_domain(transfer, catalogue_params, monkeypatch):
    dns, run = transfer
    monkeypatch.setenv("HTTP_PROXY", "http://env-proxy.example")
    monkeypatch.setenv("all_proxy", "http://env-proxy.example")
    provider = curl_fetch.CurlFetchProvider()
    result = await provider.execute(catalogue_params, ProviderConfig())

    dns.assert_awaited_once_with("xn--bcher-kva.example", 8443, type=socket.SOCK_STREAM)
    command, = run.await_args.args
    settings = run.await_args.kwargs
    assert command[:2] == ["curl", "--disable"]
    assert "--globoff" in command
    assert command[command.index("--proto") + 1] == "=http,https"
    assert command[command.index("--noproxy") + 1] == "*"
    assert command[command.index("--resolve") + 1] == "xn--bcher-kva.example.:8443:192.0.2.20,[2001:db8::2]"
    assert command[command.index("--url") + 1] == CATALOGUE_URL
    assert "--location" not in command and "-L" not in command
    assert command[command.index("--max-filesize") + 1] == str(provider.MAX_RESPONSE_BYTES)
    assert {"HTTP_PROXY", "all_proxy"}.isdisjoint(settings["env"])
    assert settings["shell"] is False
    assert settings["timeout"] == 9
    assert settings["max_output_bytes"] == provider.MAX_RESPONSE_BYTES
    assert settings["max_spill_bytes"] == 0
    assert result["html"] == "<html>catalogue</html>"
    assert result["final_url"] == catalogue_params["url"]


@pytest.mark.asyncio
async def test_ipv6_literal_is_already_a_fixed_destination(transfer):
    dns, run = transfer
    url = "https://[2001:db8::2]/"
    await curl_fetch.CurlFetchProvider().execute(
        {"url": url, "allow_private_network": True, "private_network_allowlist": ["[2001:db8::2]:443"]},
        ProviderConfig(),
    )
    dns.assert_not_awaited()
    command, = run.await_args.args
    assert command[command.index("--url") + 1] == url
    assert "--resolve" not in command
    assert command[command.index("--noproxy") + 1] == "*"


@pytest.mark.asyncio
async def test_explicit_proxy_is_the_upstream_connection_owner(transfer, catalogue_params):
    dns, run = transfer
    params = {**catalogue_params, "proxy_url": "http://configured.example:8080"}
    await curl_fetch.CurlFetchProvider().execute(params, ProviderConfig())
    dns.assert_awaited_once()
    command, = run.await_args.args
    assert params["proxy_url"] not in command
    assert run.await_args.kwargs["env"]["https_proxy"] == params["proxy_url"]
    assert run.await_args.kwargs["env"]["http_proxy"] == params["proxy_url"]
    assert "--resolve" not in command
    assert command[command.index("--url") + 1] == CATALOGUE_URL


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("options", "expected_error"),
    [
        ({"truncated": True}, "response limit"),
        ({"returncode": 63}, "response limit"),
        ({"timed_out": True}, "timed out"),
    ],
)
async def test_partial_transfers_report_the_limit(transfer, catalogue_params, options, expected_error):
    _, run = transfer
    run.return_value = completed_transfer(**options)
    with pytest.raises(RuntimeError, match=expected_error):
        await curl_fetch.CurlFetchProvider().execute(catalogue_params, ProviderConfig())
