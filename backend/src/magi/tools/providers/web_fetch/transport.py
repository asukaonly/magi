"""HTTP transport for a destination authorized by the web-fetch policy."""

from __future__ import annotations

import ipaddress
import socket

import aiohttp
from aiohttp.abc import AbstractResolver, ResolveResult

from ...utils.network_safety import ApprovedWebFetchTarget, WebFetchPolicyError


class ApprovedTargetResolver(AbstractResolver):
    """Serve only the numeric addresses already approved for this request."""

    def __init__(self, target: ApprovedWebFetchTarget) -> None:
        self.target = target

    async def resolve(
        self, host: str, port: int = 0, family: socket.AddressFamily = socket.AF_INET,
    ) -> list[ResolveResult]:
        if (host.rstrip(".").lower(), port) != (self.target.host.rstrip(".").lower(), self.target.port):
            raise WebFetchPolicyError("Connection does not match the approved web-fetch destination.")
        records = []
        for address in self.target.addresses:
            address_family = socket.AF_INET6 if ipaddress.ip_address(address).version == 6 else socket.AF_INET
            if family in (socket.AF_UNSPEC, address_family):
                records.append(ResolveResult(
                    hostname=host, host=address, port=port, family=address_family,
                    proto=socket.IPPROTO_TCP, flags=socket.AI_NUMERICHOST,
                ))
        return records

    async def close(self) -> None:
        pass


def checked_session(
    target: ApprovedWebFetchTarget, *, proxy_url: str | None,
    timeout: aiohttp.ClientTimeout, cookie_jar: aiohttp.abc.AbstractCookieJar | None = None,
) -> aiohttp.ClientSession:
    # A configured upstream proxy owns its connection to the destination. A local
    # connection uses the checked numbers and keeps the original URL for HTTP/TLS.
    connector = None if proxy_url else aiohttp.TCPConnector(resolver=ApprovedTargetResolver(target))
    return aiohttp.ClientSession(
        connector=connector, timeout=timeout, trust_env=False, cookie_jar=cookie_jar,
    )
