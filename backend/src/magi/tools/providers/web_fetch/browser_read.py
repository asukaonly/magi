"""Read-only HTTP(S) resources for an offline Chromium renderer."""

from __future__ import annotations

import asyncio
import base64
from typing import TYPE_CHECKING, Any

import aiohttp
from yarl import URL

from ...utils.network_safety import WebFetchPolicyError, WebFetchTargetPolicy, resolve_web_fetch_target
from .transport import checked_session

if TYPE_CHECKING:
    from playwright.async_api import Page

_MAX_RESPONSE_BYTES = 5 * 1024 * 1024
_MAX_CONNECTIONS = 6
_MAX_PENDING_REQUESTS = 64
_REQUEST_HEADERS = {"accept", "accept-language", "user-agent", "origin", "referer", "range"}
_RESPONSE_TRANSPORT_HEADERS = {
    b"connection", b"keep-alive", b"proxy-authenticate", b"proxy-authorization",
    b"te", b"trailer", b"transfer-encoding", b"upgrade",
}


async def _read_resource(
    request: dict[str, Any], policy: WebFetchTargetPolicy, timeout: aiohttp.ClientTimeout,
) -> dict[str, Any]:
    method = request["method"]
    if method not in {"GET", "HEAD"}:
        raise WebFetchPolicyError("Direct browser rendering supports only GET and HEAD requests.")
    target = await resolve_web_fetch_target(request["url"], policy)
    headers = {key: value for key, value in request["headers"].items() if key.lower() in _REQUEST_HEADERS}
    async with checked_session(target, proxy_url=None, timeout=timeout, cookie_jar=aiohttp.DummyCookieJar()) as session:
        async with session.request(method, target.url, headers=headers, allow_redirects=False) as response:
            body = bytearray()
            async for chunk in response.content.iter_chunked(65536):
                if len(body) + len(chunk) > _MAX_RESPONSE_BYTES:
                    raise RuntimeError("Browser resource exceeds the web-fetch response limit.")
                body.extend(chunk)

            omitted = set(_RESPONSE_TRANSPORT_HEADERS)
            for value in response.headers.getall("Connection", []):
                omitted.update(token.strip().lower().encode("ascii") for token in value.split(","))
            if method != "HEAD" and response.status != 304:
                # aiohttp yields decoded bytes. Chromium receives this representation directly.
                omitted.update((b"content-encoding", b"content-length"))
            fields = b"\0".join(
                key + b": " + value for key, value in response.raw_headers if key.lower() not in omitted
            )
            return {
                "responseCode": response.status,
                "binaryResponseHeaders": base64.b64encode(fields).decode("ascii"),
                "body": base64.b64encode(body).decode("ascii"),
            }


async def read_page(page: Page, url: str, *, wait_until: Any, timeout_ms: int) -> dict[str, Any]:
    response = await page.goto(url, wait_until=wait_until, timeout=timeout_ms)
    headers = await response.all_headers() if response else {}
    return {
        "url": url,
        "final_url": page.url,
        "status_code": response.status if response else None,
        "content_type": headers.get("content-type", ""),
        "title": await page.title(),
        "html": await page.content(),
        "rendered": True,
    }


async def read_direct_page(
    page: Page, url: str, *, wait_until: Any, timeout_ms: int, policy: WebFetchTargetPolicy,
) -> dict[str, Any]:
    """Fulfil intercepted reads using checked connections, including each redirect hop."""
    from playwright.async_api import Error

    if URL(url).scheme not in {"http", "https"}:
        raise WebFetchPolicyError("Direct browser rendering requires an HTTP or HTTPS URL.")
    cdp = await page.context.new_cdp_session(page)
    root_frame = (await cdp.send("Page.getFrameTree"))["frameTree"]["frame"]["id"]
    slots = asyncio.Semaphore(_MAX_CONNECTIONS)
    pending: set[asyncio.Task[None]] = set()
    failed = asyncio.get_running_loop().create_future()
    timeout = aiohttp.ClientTimeout(total=timeout_ms / 1000)

    def stop(error: BaseException) -> None:
        if not failed.done():
            failed.set_result(error)

    async def handle(event: dict[str, Any]) -> None:
        request_id = event["requestId"]
        main_document = event.get("resourceType") == "Document" and event.get("frameId") == root_frame
        try:
            async with slots:
                response = await _read_resource(event["request"], policy, timeout)
                await cdp.send("Fetch.fulfillRequest", {"requestId": request_id, **response})
        except Exception as exc:
            if main_document:
                stop(exc)
            try:
                await cdp.send("Fetch.failRequest", {"requestId": request_id, "errorReason": "Aborted"})
            except Error:
                # A navigation or page closure can release a paused request first.
                pass

    def finished(task: asyncio.Task[None]) -> None:
        pending.discard(task)
        if not task.cancelled() and (error := task.exception()) is not None:
            stop(error)

    def schedule(event: dict[str, Any]) -> None:
        if len(pending) >= _MAX_PENDING_REQUESTS:
            stop(RuntimeError("Browser rendering exceeds the pending request limit."))
            return
        task = asyncio.create_task(handle(event))
        pending.add(task)
        task.add_done_callback(finished)

    cdp.on("Fetch.requestPaused", schedule)
    navigation = None
    try:
        await cdp.send("Fetch.enable", {"patterns": [{"urlPattern": "*"}]})
        navigation = asyncio.create_task(read_page(page, url, wait_until=wait_until, timeout_ms=timeout_ms))
        await asyncio.wait((navigation, failed), return_when=asyncio.FIRST_COMPLETED)
        if failed.done():
            raise failed.result()
        result = navigation.result()
        if URL(result["final_url"]).scheme not in {"http", "https"}:
            raise WebFetchPolicyError("Direct browser rendering ended outside an HTTP or HTTPS document.")
        return result
    finally:
        cdp.remove_listener("Fetch.requestPaused", schedule)
        tasks: list[asyncio.Task[None] | asyncio.Task[dict[str, Any]]] = list(pending)
        if navigation is not None:
            tasks.append(navigation)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        try:
            await cdp.detach()
        except Error:
            # Closing the page already detaches its CDP session.
            pass
