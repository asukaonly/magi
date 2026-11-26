"""Network target safety helpers for outbound tools."""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

from magi_plugin_sdk.tools import ProviderPolicyError
from yarl import URL

RFC2544_BENCHMARK_NETWORK = ipaddress.ip_network("198.18.0.0/15")
RFC2544_FAKE_IP_COMPATIBILITY_REQUIRED = "FAKE_IP_COMPATIBILITY_REQUIRED"


def is_rfc2544_benchmark_address(
    ip: ipaddress.IPv4Address | ipaddress.IPv6Address,
) -> bool:
    """Return whether an address belongs to the RFC 2544 benchmark range."""
    return isinstance(ip, ipaddress.IPv4Address) and ip in RFC2544_BENCHMARK_NETWORK


def _normalize_allowlist_entry(entry: str) -> tuple[str, int | None] | None:
    text = str(entry or "").strip().lower().rstrip("/")
    if not text:
        return None
    if "://" in text:
        parsed = urlparse(text)
        host = (parsed.hostname or "").strip().strip("[]").lower().rstrip(".")
        return (host, parsed.port) if host else None
    if text.startswith("[") and "]" in text:
        host, _, port_text = text[1:].partition("]")
        port = int(port_text[1:]) if port_text.startswith(":") and port_text[1:].isdigit() else None
        return host.strip().lower(), port
    host, sep, port_text = text.rpartition(":")
    if sep and port_text.isdigit() and "/" not in port_text:
        return host.strip().strip("[]").lower().rstrip("."), int(port_text)
    return text.strip("[]").lower().rstrip("."), None


def _allowlist_matches_host(
    *,
    host: str,
    port: int | None,
    allowlist: list[str] | tuple[str, ...] | None,
) -> bool:
    normalized_host = host.lower().rstrip(".")
    for raw_entry in allowlist or []:
        normalized = _normalize_allowlist_entry(raw_entry)
        if normalized is None:
            continue
        entry_host, entry_port = normalized
        if entry_port is not None and entry_port != port:
            continue
        if entry_host.startswith("*.") and normalized_host.endswith(entry_host[1:]):
            return True
        if entry_host == normalized_host:
            return True
    return False


def _allowlist_matches_ip(
    *,
    ip: ipaddress.IPv4Address | ipaddress.IPv6Address,
    port: int | None,
    allowlist: list[str] | tuple[str, ...] | None,
) -> bool:
    for raw_entry in allowlist or []:
        normalized = _normalize_allowlist_entry(raw_entry)
        if normalized is None:
            continue
        entry_host, entry_port = normalized
        if entry_port is not None and entry_port != port:
            continue
        try:
            if "/" in entry_host:
                if ip in ipaddress.ip_network(entry_host, strict=False):
                    return True
            elif ip == ipaddress.ip_address(entry_host):
                return True
        except ValueError:
            continue
    return False


def blocked_ip_reason(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> str | None:
    """Return a policy reason when an IP is not safe for generic web fetch."""
    if is_rfc2544_benchmark_address(ip):
        return "address is in the RFC 2544 benchmark range used by TUN fake-IP proxies"
    if ip.is_multicast or not ip.is_global:
        return "address is not globally routable"
    return None


@dataclass(frozen=True)
class WebFetchTargetPolicy:
    allow_private_network: bool = False
    private_network_allowlist: tuple[str, ...] = ()
    allow_rfc2544_benchmark_range: bool = False

    @classmethod
    def from_params(cls, params: Mapping[str, Any]) -> WebFetchTargetPolicy:
        return cls(
            allow_private_network=bool(params.get("allow_private_network")),
            private_network_allowlist=tuple(params.get("private_network_allowlist") or ()),
            allow_rfc2544_benchmark_range=bool(params.get("allow_rfc2544_benchmark_range")),
        )


@dataclass(frozen=True)
class ApprovedWebFetchTarget:
    url: str
    host: str
    port: int
    addresses: tuple[str, ...]


class WebFetchPolicyError(ProviderPolicyError):
    """The requested destination could not be authorized for web fetch."""


async def resolve_web_fetch_target(url: str, policy: WebFetchTargetPolicy) -> ApprovedWebFetchTarget:
    """Resolve and validate the exact addresses that a direct transport may use."""
    try:
        parsed = URL(url)
        host = (parsed.raw_host or "").rstrip(".")
        port = parsed.port
    except (ValueError, UnicodeError) as exc:
        raise WebFetchPolicyError("Invalid web-fetch URL.") from exc
    if parsed.scheme not in {"http", "https"} or not host or not port:
        raise WebFetchPolicyError("Web fetch requires an HTTP or HTTPS URL with a host and port.")
    allowed_host = policy.allow_private_network and _allowlist_matches_host(
        host=host, port=port, allowlist=policy.private_network_allowlist,
    )
    if not allowed_host and (host == "localhost" or host.endswith((".localhost", ".local"))):
        raise WebFetchPolicyError(f"host '{host}' resolves to a local-only name.")

    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None
    if literal is None:
        try:
            infos = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
            addresses = tuple(dict.fromkeys(ipaddress.ip_address(row[4][0]) for row in infos))
        except (OSError, ValueError, UnicodeError) as exc:
            raise WebFetchPolicyError(f"host '{host}' could not be resolved (dns_unresolvable_blocked).") from exc
        if not addresses:
            raise WebFetchPolicyError(f"host '{host}' resolved to no addresses (dns_unresolvable_blocked).")
    else:
        addresses = (literal,)
    if not allowed_host:
        for ip in addresses:
            if policy.allow_private_network and _allowlist_matches_ip(
                ip=ip, port=port, allowlist=policy.private_network_allowlist,
            ):
                continue
            if literal is None and policy.allow_rfc2544_benchmark_range and is_rfc2544_benchmark_address(ip):
                continue
            reason = blocked_ip_reason(ip)
            if reason:
                raise WebFetchPolicyError(f"host '{host}' resolved to blocked address {ip} ({reason}).")
    return ApprovedWebFetchTarget(str(parsed), parsed.raw_host or host, port, tuple(map(str, addresses)))


async def blocked_url_target_reason(
    url: str,
    *,
    allow_private_network: bool = False,
    private_network_allowlist: list[str] | tuple[str, ...] | None = None,
    allow_rfc2544_benchmark_range: bool = False,
) -> str | None:
    """Return the same policy denial used by transports and cached reads."""
    policy = WebFetchTargetPolicy(
        allow_private_network, tuple(private_network_allowlist or ()), allow_rfc2544_benchmark_range,
    )
    try:
        await resolve_web_fetch_target(url, policy)
    except WebFetchPolicyError as exc:
        return str(exc)
    return None
