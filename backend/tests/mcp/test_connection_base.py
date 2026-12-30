import asyncio
import pytest
from magi.mcp.connection import MCPConnection, ConnectionState
from magi.mcp.protocol import JsonRpcRequest, JsonRpcResponse, JsonRpcNotification, JsonRpcError, Message


class FakeTransport(MCPConnection):
    """In-memory transport for testing the request lock-step."""

    def __init__(self):
        super().__init__()
        self.outbox: asyncio.Queue[Message] = asyncio.Queue()

    async def _start_transport(self):
        self.state = ConnectionState.CONNECTED

    async def _stop_transport(self):
        self.state = ConnectionState.DISCONNECTED

    async def _send_raw(self, msg):
        self.outbox.put_nowait(msg)

    async def next_sent(self) -> Message:
        return await asyncio.wait_for(self.outbox.get(), timeout=1)

    async def deliver(self, msg):
        await self._dispatch(msg)


@pytest.mark.asyncio
async def test_request_resolves_on_matching_response():
    t = FakeTransport()
    await t.start()
    task = asyncio.create_task(t.request("ping", None, timeout=1.0))
    sent = await t.next_sent()
    assert isinstance(sent, JsonRpcRequest)
    await t.deliver(JsonRpcResponse(id=sent.id, result={"ok": True}))
    res = await task
    assert res == {"ok": True}


@pytest.mark.asyncio
async def test_request_propagates_server_error():
    t = FakeTransport()
    await t.start()
    task = asyncio.create_task(t.request("oops", None, timeout=1.0))
    sent = await t.next_sent()
    assert isinstance(sent, JsonRpcRequest)
    await t.deliver(
        JsonRpcResponse(id=sent.id, error=JsonRpcError(code=-1, message="boom"))
    )
    with pytest.raises(RuntimeError, match="boom"):
        await task


@pytest.mark.asyncio
async def test_request_times_out():
    t = FakeTransport()
    await t.start()
    with pytest.raises(asyncio.TimeoutError):
        await t.request("slow", None, timeout=0.05)


@pytest.mark.asyncio
async def test_notifications_dispatched_to_handlers():
    t = FakeTransport()
    seen = []
    t.on_notification("notifications/x", lambda p: seen.append(p))
    await t.start()
    await t.deliver(JsonRpcNotification(method="notifications/x", params={"v": 1}))
    assert seen == [{"v": 1}]


@pytest.mark.asyncio
async def test_stop_fails_pending_requests():
    t = FakeTransport()
    await t.start()
    task = asyncio.create_task(t.request("never", None, timeout=10.0))
    await t.next_sent()
    await t.stop()
    with pytest.raises(ConnectionError):
        await task


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["timeout", "cancel", "error"])
async def test_send_is_owned_by_the_request_and_cleanup_precedes_return(failure):
    sending = asyncio.Event()
    closed = asyncio.Event()

    class BlockedTransport(FakeTransport):
        async def _send_raw(self, msg):
            sending.set()
            try:
                if failure == "error":
                    raise ConnectionError("send failed")
                await asyncio.Event().wait()
            finally:
                closed.set()

    conn = BlockedTransport()
    request = asyncio.create_task(conn.request("tools/call", {}, timeout=0.05))
    await asyncio.wait_for(sending.wait(), timeout=1)
    if failure == "cancel":
        request.cancel()
    with pytest.raises({"timeout": asyncio.TimeoutError, "cancel": asyncio.CancelledError, "error": ConnectionError}[failure]):
        await asyncio.wait_for(request, timeout=1)
    assert closed.is_set() and not conn._pending


@pytest.mark.asyncio
async def test_inbound_requests_have_independent_ids_without_client_capabilities():
    transport = FakeTransport()
    await transport.start()
    task = asyncio.create_task(transport.request("tools/call", {}, timeout=1))
    sent = await transport.next_sent()
    assert isinstance(sent, JsonRpcRequest)
    rid = sent.id
    await transport.deliver(JsonRpcRequest(id=rid, method="ping"))
    for method in ["roots/list", "sampling/createMessage", "elicitation/create", "tools/call"]:
        await transport.deliver(JsonRpcRequest(id=rid, method=method, params={"raw": "private"}))
    assert await transport.next_sent() == JsonRpcResponse(id=rid, result={})
    for _ in range(4):
        assert await transport.next_sent() == JsonRpcResponse(
            id=rid, error=JsonRpcError(code=-32601, message="Method not found")
        )
    assert not transport._pending[rid].done()
    await transport.deliver(JsonRpcNotification(method="ping"))
    assert transport.outbox.empty()
    await transport.deliver(JsonRpcResponse(id=rid, result={"answer": "from server"}))
    assert await task == {"answer": "from server"}
    await transport.stop()


@pytest.mark.asyncio
async def test_reply_has_its_own_deadline_and_awaits_send_cleanup():
    from magi.mcp.config import RuntimeSection

    closed = asyncio.Event()

    class Blocked(MCPConnection):
        async def _send_raw(self, msg):
            try:
                await asyncio.Event().wait()
            finally:
                closed.set()

    conn = Blocked(runtime=RuntimeSection(call_timeout_ms=40))
    with pytest.raises(asyncio.TimeoutError):
        await conn._dispatch(JsonRpcRequest(id="server", method="ping"))
    assert closed.is_set()
    assert not conn._pending
