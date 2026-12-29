from __future__ import annotations

import asyncio
import enum
import itertools
import json
import logging
from collections.abc import AsyncIterator, Callable
from typing import Any

import httpx

from magi_plugin_sdk.process_launch import minimal_process_env
from magi_plugin_sdk.subprocess import ManagedSubprocess

from magi_plugin_sdk.deadline import Deadline
from .config import HttpTransport, RuntimeSection, StdioTransport
from .log_security import (
    redact_mcp_log_text,
    redact_mcp_traceback,
    register_mcp_runtime_secrets,
    register_mcp_transport_secrets,
)
from .protocol import (
    PROTOCOL_VERSION,
    FrameDecoder,
    JsonRpcNotification,
    JsonRpcRequest,
    JsonRpcResponse,
    Message,
    answer_server_request,
    encode_message,
    parse_message,
)

logger = logging.getLogger(__name__)


class ConnectionState(str, enum.Enum):
    INIT = "init"
    CONNECTING = "connecting"
    CONNECTED = "connected"
    DISCONNECTED = "disconnected"
    ERROR = "error"


class MCPConnection:
    def __init__(self, *, runtime: RuntimeSection | None = None) -> None:
        limits = runtime or RuntimeSection()
        self._reply_timeout = min(limits.init_timeout_ms, limits.call_timeout_ms) / 1000
        self.state = ConnectionState.INIT
        self._id_seq = itertools.count(1)
        self._pending: dict[int | str, asyncio.Future] = {}
        self._handlers: dict[str, list[Callable[[Any], None]]] = {}

    async def start(self) -> None:
        self.state = ConnectionState.CONNECTING
        await self._start_transport()

    async def stop(self) -> None:
        try:
            await self._stop_transport()
        finally:
            self._fail_pending()

    def _fail_pending(self) -> None:
        for fut in self._pending.values():
            if not fut.done():
                fut.set_exception(ConnectionError("connection closed"))
        self._pending.clear()

    async def request(self, method: str, params: Any, *, timeout: float) -> Any:
        rid = next(self._id_seq)
        fut = asyncio.get_running_loop().create_future()

        async def exchange() -> Any:
            self._pending[rid] = fut
            try:
                await self._send_raw(JsonRpcRequest(id=rid, method=method, params=params))
                return await fut
            finally:
                self._pending.pop(rid, None)
                if not fut.done():
                    fut.cancel()

        return await Deadline.after(timeout, source="mcp_request").run(exchange)

    async def notify(self, method: str, params: Any = None) -> None:
        await self._send_raw(JsonRpcNotification(method=method, params=params))

    def on_notification(
        self, method: str, handler: Callable[[Any], None]
    ) -> None:
        self._handlers.setdefault(method, []).append(handler)

    async def _start_transport(self) -> None:  # pragma: no cover - abstract
        raise NotImplementedError

    async def _stop_transport(self) -> None:  # pragma: no cover - abstract
        raise NotImplementedError

    async def _send_raw(self, msg: Message) -> None:  # pragma: no cover - abstract
        raise NotImplementedError

    async def _dispatch(self, msg: Message) -> None:
        if isinstance(msg, JsonRpcResponse):
            fut = self._pending.get(msg.id)
            if fut is None or fut.done():
                logger.warning("MCP response for unknown id=%s", msg.id)
                return
            if msg.error is not None:
                fut.set_exception(
                    RuntimeError(
                        f"MCP error {msg.error.code}: {msg.error.message}"
                    )
                )
            else:
                fut.set_result(msg.result)
        elif isinstance(msg, JsonRpcNotification):
            for h in self._handlers.get(msg.method, []):
                try:
                    h(msg.params)
                except Exception as exc:
                    logger.error(
                        "notification handler error: method=%s | traceback=%s",
                        msg.method,
                        redact_mcp_traceback(exc),
                    )
        else:
            # Peer request IDs occupy a separate namespace. Never complete a
            # local future, dispatch a tool, or echo the peer's arguments here.
            await asyncio.wait_for(
                self._send_raw(answer_server_request(msg)),
                timeout=self._reply_timeout,
            )


class StdioConnection(MCPConnection):
    def __init__(
        self, transport: StdioTransport, *, label: str = "mcp.stdio", runtime: RuntimeSection | None = None
    ) -> None:
        super().__init__(runtime=runtime)
        register_mcp_transport_secrets(transport)
        self._t = transport
        # `label` is recorded in the ManagedSubprocess PID registry so
        # backend startup can match orphaned MCP servers back to their
        # configured server.id.
        self._label = label
        self._managed: ManagedSubprocess | None = None
        self._proc: asyncio.subprocess.Process | None = None
        self._reader_task: asyncio.Task | None = None
        self._stderr_task: asyncio.Task | None = None
        self._stderr_buf: list[str] = []

    @property
    def stderr_tail(self) -> list[str]:
        return [
            redacted
            for item in self._stderr_buf[-500:]
            if (redacted := redact_mcp_log_text(item)) is not None
        ]

    async def _start_transport(self) -> None:
        self._managed = await ManagedSubprocess.spawn(
            [self._t.command, *self._t.args],
            label=self._label,
            cwd=self._t.cwd or None,
            env={**minimal_process_env(), **self._t.env},
        )
        self._proc = self._managed.proc
        self.state = ConnectionState.CONNECTED
        self._reader_task = asyncio.create_task(self._read_loop())
        self._stderr_task = asyncio.create_task(self._stderr_loop())

    async def _stop_transport(self) -> None:
        if self._managed is None:
            return
        try:
            await self._managed.shutdown(
                sigterm_grace_seconds=2.0,
                sigkill_grace_seconds=1.0,
            )
        finally:
            self._managed = None
            self._proc = None
            tasks = [t for t in (self._reader_task, self._stderr_task) if t is not None]
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            self.state = ConnectionState.DISCONNECTED

    async def _send_raw(self, msg: Message) -> None:
        if self._proc is None or self._proc.stdin is None:
            raise ConnectionError("stdio not started")
        self._proc.stdin.write(encode_message(msg))
        await self._proc.stdin.drain()

    async def _read_loop(self) -> None:
        assert self._proc is not None and self._proc.stdout is not None
        decoder = FrameDecoder()
        try:
            while True:
                chunk = await self._proc.stdout.read(4096)
                if not chunk:
                    break
                decoder.feed(chunk)
                while True:
                    raw = decoder.next()
                    if raw is None:
                        break
                    try:
                        msg = parse_message(raw)
                    except Exception as exc:
                        logger.error(
                            "invalid MCP message frame | traceback=%s",
                            redact_mcp_traceback(exc),
                        )
                        continue
                    await self._dispatch(msg)
        except asyncio.CancelledError:
            return
        except (OSError, asyncio.TimeoutError) as exc:
            logger.warning("MCP transport interrupted error_type=%s", type(exc).__name__)
        finally:
            self.state = ConnectionState.DISCONNECTED
            self._fail_pending()

    async def _stderr_loop(self) -> None:
        assert self._proc is not None and self._proc.stderr is not None
        try:
            while True:
                line = await self._proc.stderr.readline()
                if not line:
                    break
                decoded = line.decode("utf-8", errors="replace").rstrip()
                self._stderr_buf.append(redact_mcp_log_text(decoded) or "")
                if len(self._stderr_buf) > 1000:
                    self._stderr_buf = self._stderr_buf[-500:]
        except asyncio.CancelledError:
            return


class HttpConnection(MCPConnection):
    """Streamable HTTP transport (MCP 2025-11-25).

    Each client message is a POST to the MCP endpoint. The server may answer
    with either an inline `application/json` JSON-RPC response or a
    `text/event-stream` SSE stream eventually carrying the response.
    Notifications/responses receive HTTP 202 with no body.

    A separate GET stream may be opened to receive server-initiated requests
    and notifications.
    """

    def __init__(self, transport: HttpTransport, *, runtime: RuntimeSection | None = None) -> None:
        super().__init__(runtime=runtime)

        if not isinstance(transport, HttpTransport):
            raise TypeError("HttpConnection requires HttpTransport")
        register_mcp_transport_secrets(transport)
        self._t = transport
        self._client: httpx.AsyncClient | None = None
        self._session_id: str | None = None
        self._listen_task: asyncio.Task | None = None

    async def _start_transport(self) -> None:
        self._session_id = None
        self._client = httpx.AsyncClient(
            headers={
                name: value for name, value in self._t.headers.items()
                if name.lower() not in {"mcp-protocol-version", "mcp-session-id"}
            },
            timeout=None,
        )
        self.state = ConnectionState.CONNECTED

    async def _stop_transport(self) -> None:
        if self._listen_task is not None:
            self._listen_task.cancel()
            await asyncio.gather(self._listen_task, return_exceptions=True)
            self._listen_task = None
        if self._client is not None:
            await self._client.aclose()
            self._client = None
        self.state = ConnectionState.DISCONNECTED

    async def _send_raw(self, msg: Message) -> None:
        """Own the inline POST and close the stream on reply, cancellation or timeout."""
        assert self._client is not None
        body = json.loads(encode_message(msg).rstrip(b"\n"))
        headers = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
        initializing = isinstance(msg, JsonRpcRequest) and msg.method == "initialize"
        if not initializing:
            headers.update(self._session_headers())
        async with self._client.stream("POST", self._t.url, json=body, headers=headers) as response:
            if response.status_code == 404 and self._session_id is not None:
                self.state = ConnectionState.DISCONNECTED
                raise ConnectionError("MCP session expired")
            if response.status_code >= 400:
                raise RuntimeError(f"MCP HTTP {response.status_code}")
            if not isinstance(msg, JsonRpcRequest):
                if response.status_code != 202:
                    raise RuntimeError("Expected HTTP 202 acknowledgment from MCP server")
                if (
                    isinstance(msg, JsonRpcNotification)
                    and msg.method == "notifications/initialized"
                    and self._listen_task is None
                ):
                    self._listen_task = asyncio.create_task(self._listen_loop())
                return
            if initializing and (sid := response.headers.get("mcp-session-id")):
                register_mcp_runtime_secrets([sid])
                self._session_id = sid
            ctype = response.headers.get("content-type", "")
            if ctype.startswith("application/json"):
                event = parse_message(await response.aread())
                if not isinstance(event, JsonRpcResponse) or event.id != msg.id:
                    raise RuntimeError("Expected a matching MCP response")
                await self._dispatch(event)
                return
            if ctype.startswith("text/event-stream"):
                async for raw in _iter_sse_data(response):
                    event = parse_message(raw)
                    if isinstance(event, JsonRpcResponse) and event.id != msg.id:
                        raise RuntimeError("Unexpected MCP response ID")
                    await self._dispatch(event)
                    if isinstance(event, JsonRpcResponse):
                        return
                raise ConnectionError("MCP stream closed without a response")
            raise RuntimeError("Unexpected MCP response content type")

    def _session_headers(self) -> dict[str, str]:
        headers = {"Mcp-Protocol-Version": PROTOCOL_VERSION}
        if self._session_id is not None:
            headers["Mcp-Session-Id"] = self._session_id
        return headers

    async def _listen_loop(self) -> None:
        """Open a GET SSE stream for server-initiated messages.

        Best-effort: 405 means the server doesn't support GET listening.
        """
        assert self._client is not None
        try:
            headers = {"Accept": "text/event-stream", **self._session_headers()}
            async with self._client.stream(
                "GET", self._t.url, headers=headers
            ) as r:
                if r.status_code == 404 and self._session_id is not None:
                    self.state = ConnectionState.DISCONNECTED
                    return
                if r.status_code >= 400 or not r.headers.get("content-type", "").startswith("text/event-stream"):
                    return
                async for raw in _iter_sse_data(r):
                    try:
                        event = parse_message(raw)
                        if isinstance(event, JsonRpcResponse):
                            logger.warning("Ignoring unsolicited MCP response on listen stream")
                            continue
                        await self._dispatch(event)
                    except Exception as exc:
                        logger.error(
                            "invalid SSE listen event | traceback=%s",
                            redact_mcp_traceback(exc),
                        )
        except (asyncio.CancelledError, httpx.HTTPError):
            return


async def _iter_sse_data(resp: httpx.Response) -> AsyncIterator[bytes]:
    """Yield raw `data:` payloads (bytes) from an SSE response."""
    buf: list[str] = []
    async for line in resp.aiter_lines():
        if line == "":
            if buf:
                payload = "\n".join(buf).encode("utf-8")
                buf = []
                if payload:
                    yield payload
            continue
        if line.startswith(":"):
            continue
        if line.startswith("data:"):
            chunk = line[5:]
            if chunk.startswith(" "):
                chunk = chunk[1:]
            buf.append(chunk)
    if buf and (payload := "\n".join(buf).encode("utf-8")):
        yield payload
