"""ChatSseChannel wrapper tests — making the existing SSE stream a
first-class DeliveryRouter target."""
from __future__ import annotations

import json
from uuid import uuid4

import pytest

from magi.channels import chat_sse_channel as chat_sse_module
from magi.channels.chat_sse_channel import ChatSseChannel
from magi.core.client_events import ProductEvent
from magi.runtime_trace import RuntimeNotificationRecord
from magi.runtime_trace.store import RuntimeTraceStore
from magi_plugin_sdk.channels import ChannelTarget
from magi_plugin_sdk.delivery import DeliveryChunk, DeliveryContent, DeliveryReceipt


class _StubTraceStore:
    """Minimal RuntimeTraceStore-shaped stub that captures append_notification calls."""

    def __init__(self) -> None:
        self.records: list[RuntimeNotificationRecord] = []

    async def append_notification(self, record: RuntimeNotificationRecord) -> int:
        self.records.append(record)
        return len(self.records)


@pytest.fixture
def stub_trace_store() -> _StubTraceStore:
    return _StubTraceStore()


@pytest.mark.asyncio
async def test_nonstreamed_reply_preserves_turn_in_the_notification_feed(tmp_path, ensure_db_schema) -> None:
    path = str(tmp_path / "trace.db")
    ensure_db_schema("runtime_trace", path)
    store = RuntimeTraceStore(db_path=path)
    channel = ChatSseChannel(trace_store=store)
    target = ChannelTarget("chat_sse", "", magi_session_id="s1", magi_user_id="local_user")
    await channel.deliver(
        target,
        DeliveryContent(
            text="Hi, Lin.", turn_id="turn-1", message_id="msg-1",
            message_kind="assistant_final", ux_plan={"assistant_surface_mode": "final_only"},
        ),
    )

    [event] = (await store.read_notification_feed(after_id=0)).events
    assert event.turn_id == "turn-1"
    assert event.channel == "agent_response"
    epoch = str(uuid4())
    product = ProductEvent.model_validate({
        "contract_version": 1, "server_id": str(uuid4()), "epoch": epoch,
        "sequence": 1, "event_id": f"{epoch}:1", "event_type": event.channel, "data": event.data,
    }).root
    assert product.data.turn_id == "turn-1"
    assert product.data.message_id == "msg-1"
    assert product.data.content == "Hi, Lin."


@pytest.mark.asyncio
@pytest.mark.parametrize("text,is_final,seq", [("hello", False, 0), ("", True, 5)])
async def test_sse_streaming_delivery_reaches_trace_store_through_router(
    stub_trace_store, monkeypatch, text, is_final, seq
):
    from types import SimpleNamespace
    from magi.channels.delivery_router import DeliveryRouter

    monkeypatch.setattr(
        "magi.runtime_trace.notification_payloads.time", SimpleNamespace(time=lambda: 123.456)
    )
    monkeypatch.setattr(chat_sse_module, "time", SimpleNamespace(time=lambda: 123.456))
    ch = ChatSseChannel(trace_store=stub_trace_store)
    target = ChannelTarget(
        channel_type="chat_sse", external_chat_id="", magi_session_id="s1", magi_user_id="u1"
    )
    router = DeliveryRouter(
        channel_registry=SimpleNamespace(get=lambda key: ch if key == "chat_sse" else None)
    )
    await router.fanout_chunk(
        targets=[target], chunk=DeliveryChunk(
            turn_id="turn-1", seq=seq, event={"kind": "done"} if is_final else {"kind": "text_delta", "text": text},
        )
    )
    assert len(stub_trace_store.records) == 1
    rec = stub_trace_store.records[0]
    assert (rec.channel, rec.session_id, rec.user_id, rec.created_at_ms) == (
        "agent_response_chunk",
        "s1",
        "u1",
        123456,
    )
    assert json.loads(rec.payload_json) == {
        "user_id": "u1",
        "session_id": "s1",
        "turn_id": "turn-1",
        "event": {"kind": "done"} if is_final else {"kind": "text_delta", "text": text},
        "is_final": is_final,
        "seq": seq,
        "timestamp": 123.456,
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("rich", [False, True])
async def test_sse_delivery_preserves_complete_wire_payload_and_scoped_receipt(
    stub_trace_store, monkeypatch, rich
):
    from types import SimpleNamespace
    from magi.channels.delivery_router import DeliveryRouter

    monkeypatch.setattr(
        "magi.runtime_trace.notification_payloads.time", SimpleNamespace(time=lambda: 123.456)
    )
    monkeypatch.setattr(chat_sse_module, "time", SimpleNamespace(time=lambda: 123.456))
    ch = ChatSseChannel(trace_store=stub_trace_store)
    target = ChannelTarget(
        channel_type="chat_sse", external_chat_id="", magi_session_id="s1", magi_user_id="u1"
    )
    identity = {"turn_id": "t1", "message_id": "m1", "message_kind": "assistant_final"}
    extras = (
        {
            "persona_id": "p1",
            "trace_available": True,
            "ux_plan": {"shape": "reply"},
            "message_payload": {"text": "full reply"},
        }
        if rich
        else {}
    )
    attachments = ({"attachment_id": "img", "kind": "image", "original_name": "image.png"},) if rich else ()
    content = DeliveryContent(text="full reply", attachments=attachments, delivery_id="key", **identity, **extras)
    router = DeliveryRouter(
        channel_registry=SimpleNamespace(get=lambda key: ch if key == "chat_sse" else None)
    )
    result = await router.fanout_deliver(targets=[target], content=content)
    assert result.failures == ()
    assert result.receipts == (
        DeliveryReceipt(
            channel_id="chat_sse",
            external_message_id=None,
            delivered_at_ms=123456,
            magi_session_id="s1",
            delivery_id="key",
        ),
    )
    assert len(stub_trace_store.records) == 1
    rec = stub_trace_store.records[0]
    assert (rec.channel, rec.session_id, rec.user_id, rec.created_at_ms) == (
        "agent_response",
        "s1",
        "u1",
        123456,
    )
    expected = {
        **identity,
        "user_id": "u1",
        "session_id": "s1",
        "content": "full reply",
        "is_final": True,
        "timestamp": 123.456,
    }
    if rich:
        expected.update(extras, attachments=list(attachments))
    assert json.loads(rec.payload_json) == expected


@pytest.mark.asyncio
async def test_deliver_chunk_preserves_public_status_and_turn(
    stub_trace_store: _StubTraceStore,
) -> None:
    ch = ChatSseChannel(trace_store=stub_trace_store)
    target = ChannelTarget(
        channel_type="chat_sse",
        external_chat_id="",
        magi_session_id="s1",
        magi_user_id="u1",
    )
    chunk = DeliveryChunk(
        seq=2,
        turn_id="t1",
        event={"kind": "status_update", "text": "Searching", "step_label": "lookup"},
        persona_id="p1",
    )

    await ch.deliver_chunk(target, chunk)

    payload = json.loads(stub_trace_store.records[0].payload_json)
    assert payload["event"] == {"kind": "status_update", "text": "Searching", "step_label": "lookup"}
    assert payload["turn_id"] == "t1"
    assert payload["persona_id"] == "p1"


def test_delivery_content_round_trips_convergence_fields() -> None:
    """DeliveryContent.to_dict/from_dict preserves the new convergence fields."""
    content = DeliveryContent(
        text="x",
        turn_id="t1",
        message_id="m1",
        trace_available=True,
        ux_plan={"a": 1},
    )
    restored = DeliveryContent.from_dict(content.to_dict())
    assert restored.turn_id == "t1"
    assert restored.message_id == "m1"
    assert not ({"trace_summary", "orchestration_id"} & content.to_dict().keys())
    assert restored.trace_available is True
    assert restored.ux_plan == {"a": 1}


def test_sse_requires_an_actual_notification_store() -> None:
    with pytest.raises(TypeError):
        ChatSseChannel()
    with pytest.raises(ValueError, match="notification"):
        ChatSseChannel(trace_store=None)


@pytest.mark.asyncio
@pytest.mark.parametrize("outcome", [None, 0, True, OSError("not committed")])
async def test_sse_never_confirms_an_uncommitted_notification(outcome, caplog) -> None:
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from magi.channels.delivery_router import DeliveryRouter

    append = AsyncMock(side_effect=[outcome])
    channel = ChatSseChannel(trace_store=SimpleNamespace(append_notification=append))
    target = ChannelTarget("chat_sse", "", magi_session_id="session", magi_user_id="user")
    router = DeliveryRouter(channel_registry=SimpleNamespace(get=lambda _: channel))
    result = await router.fanout_deliver(
        content=DeliveryContent(
            text="SECRET-REPLY", delivery_id="key", message_id="m", message_kind="assistant_final", turn_id="t",
        ), targets=[target],
    )
    assert result.receipts == ()
    failure, = result.failures
    assert failure.delivery_attempted
    append.assert_awaited_once()
    assert "SECRET-REPLY" not in caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize("invalid", [
    {"message_kind": "assistant_interim"}, {"message_id": None}, {"turn_id": None},
    {"ux_plan": {"assistant_surface_mode": "none"}},
])
async def test_incomplete_or_non_message_response_never_enters_native_feed(stub_trace_store, invalid):
    from pydantic import ValidationError

    channel = ChatSseChannel(trace_store=stub_trace_store)
    target = ChannelTarget("chat_sse", "", magi_session_id="session", magi_user_id="user")
    identity = {"turn_id": "t", "message_id": "m", "message_kind": "assistant_final"}
    with pytest.raises(ValidationError):
        await channel.deliver(target, DeliveryContent(text="reply", **{**identity, **invalid}))
    assert not stub_trace_store.records
