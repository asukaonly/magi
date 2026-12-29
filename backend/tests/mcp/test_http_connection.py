import asyncio
import json
import socket
from threading import Thread

import pytest
import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse

from magi.mcp.config import HttpTransport
from magi.mcp.connection import HttpConnection


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


@pytest.fixture
def http_server_factory():
    """Run a FastAPI app under uvicorn in a thread; yield (url, app)."""

    started = []

    def _start(app: FastAPI):
        port = _free_port()
        config = uvicorn.Config(
            app, host="127.0.0.1", port=port, log_level="warning"
        )
        server = uvicorn.Server(config)
        thread = Thread(target=server.run, daemon=True)
        thread.start()
        import time

        for _ in range(100):
            if server.started:
                break
            time.sleep(0.05)
        else:
            raise RuntimeError("uvicorn did not start")
        started.append((server, thread))
        return f"http://127.0.0.1:{port}/mcp"

    yield _start

    for server, thread in started:
        server.should_exit = True
        thread.join(timeout=2)


@pytest.mark.asyncio
async def test_http_inline_json_response(http_server_factory):
    app = FastAPI()

    @app.post("/mcp")
    async def mcp(req: Request):
        body = await req.json()
        if body.get("method") == "echo":
            return JSONResponse(
                {
                    "jsonrpc": "2.0",
                    "id": body["id"],
                    "result": body["params"],
                }
            )
        return JSONResponse(
            {
                "jsonrpc": "2.0",
                "id": body.get("id"),
                "error": {"code": -1, "message": "x"},
            }
        )

    @app.get("/mcp")
    async def get_mcp():
        return Response(status_code=405)

    url = http_server_factory(app)
    conn = HttpConnection(HttpTransport(url=url))
    await conn.start()
    try:
        result = await conn.request("echo", {"x": 1}, timeout=3.0)
        assert result == {"x": 1}
    finally:
        await conn.stop()


@pytest.mark.asyncio
async def test_http_sse_response(http_server_factory):
    app = FastAPI()

    @app.post("/mcp")
    async def mcp(req: Request):
        body = await req.json()

        async def gen():
            await asyncio.sleep(0.01)
            payload = json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": body["id"],
                    "result": {"streamed": True},
                }
            )
            yield f"data: {payload}\n\n"

        return StreamingResponse(gen(), media_type="text/event-stream")

    @app.get("/mcp")
    async def get_mcp():
        return Response(status_code=405)

    url = http_server_factory(app)
    conn = HttpConnection(HttpTransport(url=url))
    await conn.start()
    try:
        result = await conn.request("anything", {}, timeout=3.0)
        assert result == {"streamed": True}
    finally:
        await conn.stop()


@pytest.mark.asyncio
async def test_http_session_id_propagated(http_server_factory):
    app = FastAPI()
    seen_session = {}

    @app.post("/mcp")
    async def mcp(req: Request):
        body = await req.json()
        if body.get("method") == "initialize":
            return JSONResponse(
                {"jsonrpc": "2.0", "id": body["id"], "result": {"ok": True}},
                headers={"Mcp-Session-Id": "sess-abc"},
            )
        seen_session["v"] = req.headers.get("mcp-session-id")
        return JSONResponse(
            {"jsonrpc": "2.0", "id": body["id"], "result": {"ok": True}}
        )

    @app.get("/mcp")
    async def get_mcp():
        return Response(status_code=405)

    url = http_server_factory(app)
    conn = HttpConnection(HttpTransport(url=url))
    await conn.start()
    try:
        await conn.request("initialize", {}, timeout=3.0)
        await conn.request("ping", {}, timeout=3.0)
        assert seen_session["v"] == "sess-abc"
    finally:
        await conn.stop()


@pytest.mark.asyncio
@pytest.mark.parametrize("respond", [True, False])
async def test_post_stream_is_closed_on_first_reply_or_timeout(respond):
    import httpx

    closed = asyncio.Event()

    class Feed(httpx.AsyncByteStream):
        async def __aiter__(self):
            if respond:
                yield b'data: {"jsonrpc":"2.0","id":1,"result":{"ok":true}}\n\n'
            await asyncio.Event().wait()

        async def aclose(self):
            closed.set()

    def reply(request):
        return httpx.Response(200, stream=Feed(), headers={"content-type": "text/event-stream"})

    conn = HttpConnection(HttpTransport(url="https://mock.invalid/mcp"))
    async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as client:
        conn._client = client
        if respond:
            assert await conn.request("echo", {}, timeout=1) == {"ok": True}
        else:
            with pytest.raises(asyncio.TimeoutError):
                await conn.request("echo", {}, timeout=0.05)
    assert closed.is_set() and not conn._pending


@pytest.mark.asyncio
async def test_peer_requests_get_session_bound_replies_on_both_streams(http_server_factory):
    app = FastAPI()
    replies = {}
    requests = []
    expected = {
        "listener": {"jsonrpc": "2.0", "id": "listener", "result": {}},
        2: {"jsonrpc": "2.0", "id": 2, "error": {"code": -32601, "message": "Method not found"}},
    }

    @app.get("/mcp")
    async def listen(req: Request):
        requests.append(("listen", req.headers))

        async def events():
            yield 'data: {"jsonrpc":"2.0","id":"listener","method":"ping"}\n\n'

        return StreamingResponse(events(), media_type="text/event-stream")

    @app.post("/mcp")
    async def accept(req: Request):
        body = await req.json()
        method = body.get("method")
        requests.append((method, req.headers))
        if method == "initialize":
            return JSONResponse(
                {"jsonrpc": "2.0", "id": body["id"], "result": {}},
                headers={"Mcp-Session-Id": "assigned"},
            )
        if method == "notifications/initialized":
            return Response(status_code=202)
        if method is None:
            replies[body["id"]] = body
            return Response(status_code=202)

        async def events():
            yield 'data: \n\n'
            yield 'data: {"jsonrpc":"2.0","id":2,"method":"sampling/createMessage"}\n\n'
            for _ in range(200):
                if replies == expected:
                    break
                await asyncio.sleep(0.01)
            yield 'data: {"jsonrpc":"2.0","id":2,"result":{"remote":true}}\n\n'

        return StreamingResponse(events(), media_type="text/event-stream")

    conn = HttpConnection(HttpTransport(
        url=http_server_factory(app), headers={"MCP-Session-ID": "old", "Mcp-Protocol-Version": "old"},
    ))
    await conn.start()
    try:
        await conn.request("initialize", {}, timeout=3)
        assert len(requests) == 1
        assert "mcp-session-id" not in requests[0][1] and "mcp-protocol-version" not in requests[0][1]
        await conn.notify("notifications/initialized")
        assert await conn.request("tools/call", {}, timeout=5) == {"remote": True}
        assert replies == expected
        for _, headers in requests[1:]:
            assert headers["mcp-session-id"] == "assigned"
            assert headers["mcp-protocol-version"] == "2025-11-25"
    finally:
        await conn.stop()


@pytest.mark.asyncio
async def test_http_never_dispatches_messages_from_reply_acknowledgments():
    import httpx
    from magi.mcp.protocol import JsonRpcRequest

    calls = []

    def accept(request):
        calls.append(request)
        return httpx.Response(200, json={"jsonrpc": "2.0", "method": "ping", "id": 8})

    conn = HttpConnection(HttpTransport(url="https://mock.invalid/mcp"))
    async with httpx.AsyncClient(transport=httpx.MockTransport(accept)) as client:
        conn._client = client
        with pytest.raises(RuntimeError, match="202"):
            await conn._dispatch(JsonRpcRequest(id=7, method="ping"))
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_expired_session_releases_runtime_without_replaying_original_tool():
    import httpx
    from magi.mcp.connection import ConnectionState

    calls = []

    def accept(request):
        msg = json.loads(request.content)
        calls.append(msg["method"])
        if msg["method"] == "initialize":
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": msg["id"], "result": {}},
                                  headers={"mcp-session-id": "expired"})
        return httpx.Response(404)

    conn = HttpConnection(HttpTransport(url="https://mock.invalid/mcp"))
    async with httpx.AsyncClient(transport=httpx.MockTransport(accept)) as client:
        conn._client = client
        conn.state = ConnectionState.CONNECTED
        await conn.request("initialize", {}, timeout=1)
        with pytest.raises(ConnectionError, match="session expired"):
            await conn.request("tools/call", {}, timeout=1)
        assert calls == ["initialize", "tools/call"]
        assert conn.state == ConnectionState.DISCONNECTED
        assert not conn._pending
