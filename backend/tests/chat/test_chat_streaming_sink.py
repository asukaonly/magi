"""Runtime model events are projected before any chat notification is persisted."""
from __future__ import annotations

import pytest
from magi_plugin_sdk.delivery import DeliveryChunk

from magi.chat.task_agent.streaming import ChatPreviewStream
from magi.llm.streaming_events import LLMStreamEvent


class _RecordingCoordinator:
    def __init__(self) -> None:
        self.calls: list[DeliveryChunk] = []
        self.addresses: list[tuple[str, str]] = []

    async def dispatch_stream_chunk(self, *, session_id: str, user_id: str, chunk: DeliveryChunk) -> None:
        self.calls.append(chunk)
        self.addresses.append((session_id, user_id))


@pytest.mark.asyncio
async def test_only_visible_events_consume_sequence_numbers():
    coordinator = _RecordingCoordinator()
    sink = ChatPreviewStream(coordinator, user_id="u1", session_id="s1", turn_id="t1", persona_id="p1")
    await sink(LLMStreamEvent(kind="text_delta", text="he", tool_arguments={"secret": True}))
    for kind in ["reasoning_delta", "tool_call_start", "tool_call_args", "tool_call_end", "usage"]:
        await sink(LLMStreamEvent(kind=kind, tool_name="secret", text="secret", usage={"secret": 12}))
    await sink(LLMStreamEvent(kind="status_update", text="Starting<invoke>secret</invoke>", step_label="lookup"))
    await sink(LLMStreamEvent(kind="text_delta", text="llo"))
    await sink(LLMStreamEvent(kind="done", text="secret"))
    await sink(LLMStreamEvent(kind="error", error_message="secret"))
    await sink.close()
    await sink(LLMStreamEvent(kind="text_delta", text="secret"))
    assert [c.seq for c in coordinator.calls] == [0, 1, 2, 3, 4]
    assert [c.event.kind for c in coordinator.calls] == ["text_delta", "status_update", "text_delta", "done", "error"]
    assert [c.event.text for c in coordinator.calls] == ["he", "Starting", "llo", None, None]
    assert coordinator.calls[1].event.step_label == "lookup"
    assert coordinator.addresses == [("s1", "u1")] * 5
    assert all(c.turn_id == "t1" and c.persona_id == "p1" for c in coordinator.calls)
    assert "secret" not in str(coordinator.calls)


@pytest.mark.asyncio
async def test_failure_replaces_provisional_text_without_restarting_the_stream():
    coordinator = _RecordingCoordinator()
    sink = ChatPreviewStream(coordinator, user_id="u", session_id="s", turn_id="t")
    await sink(LLMStreamEvent(kind="text_delta", text="Maybe <tool_"))
    await sink.show_failure("Try again")
    await sink(LLMStreamEvent(kind="text_delta", text="late"))
    await sink.show_failure("duplicate")
    assert [(c.seq, c.event.kind, c.event.text) for c in coordinator.calls] == [
        (0, "text_delta", "Maybe "), (1, "text_reset", None), (2, "text_delta", "Try again"), (3, "text_flush", None),
    ]


@pytest.mark.asyncio
async def test_stream_sink_consumes_controls_and_preserves_quoted_text():
    coordinator = _RecordingCoordinator()
    sink = ChatPreviewStream(coordinator, user_id="u", session_id="s", turn_id="t")
    for char in "[[REACT:👩🏽‍💻]]":
        await sink(LLMStreamEvent(kind="text_delta", text=char))
    await sink(LLMStreamEvent(kind="text_flush"))
    assert not any((call.event.text or "") for call in coordinator.calls)
    for chunk in ["[", "[SILENT]] is a literal example"]:
        await sink(LLMStreamEvent(kind="text_delta", text=chunk))
    await sink(LLMStreamEvent(kind="done"))
    assert "".join((call.event.text or "") for call in coordinator.calls) == "[[SILENT]] is a literal example"
    assert [call.seq for call in coordinator.calls] == list(range(len(coordinator.calls)))

@pytest.mark.parametrize("size", [1, 3, 31, 2048])
@pytest.mark.parametrize("control", [
    "<tool_result>secret</tool_result>",
    "<tool_result>one<invoke>secret</invoke>two</tool_result>",
    "<antml:function_calls>secret</antml:function_calls>",
    "<invoke>secret</invoke><tool_call>secret</tool_call>",
    '{"name":"internal","arguments":{"query":"secret"}}',
    '{"arguments":{"query":"secret"},"name":"memory_query"}',
])
async def test_private_protocol_never_previews_across_chunk_boundaries(size, control):
    from magi.llm.provider_bridge import ProviderResponse

    coordinator = _RecordingCoordinator()
    sink = ChatPreviewStream(coordinator, user_id="u", session_id="s", turn_id="t")
    raw = "a < b\r\n" + control + "\r\ntrace\n\n\n\nlast"
    for i in range(0, len(raw), size):
        await sink(LLMStreamEvent(kind="text_delta", text=raw[i:i + size]))
    await sink(LLMStreamEvent(kind="done"))
    preview = "".join((call.event.text or "") for call in coordinator.calls)
    assert "secret" not in preview and "secret" not in str(coordinator.calls)
    assert preview.startswith("a < b\r\n") and preview.endswith("trace\n\n\n\nlast")
    assert preview == ProviderResponse(content=raw).content


async def _readable(coordinator, content):
    sink = ChatPreviewStream(coordinator, user_id="u", session_id="s", turn_id="t")
    await sink(LLMStreamEvent(kind="text_delta", text=content))
    return sink


@pytest.mark.asyncio
async def test_truncated_private_blocks_and_resets_do_not_affect_future_output():
    coordinator = _RecordingCoordinator()
    sink = await _readable(coordinator, "Now <tool_res")
    assert [(call.event.text or "") for call in coordinator.calls] == ["Now "]
    for value, boundary in [("ult>secret", "text_reset"), ("retry <tool_call>private", "text_flush"),
                            ("clean <div> < 2", "done")]:
        await sink(LLMStreamEvent(kind="text_delta", text=value))
        await sink(LLMStreamEvent(kind=boundary))
    assert "".join((call.event.text or "") for call in coordinator.calls) == "Now retry clean <div> < 2"


@pytest.mark.asyncio
async def test_non_call_lines_and_literal_unfinished_tag_are_preserved():
    coordinator = _RecordingCoordinator()
    raw = 'body\n  {"arguments":2,"name":"example"}\r\n{\nfield\n}\n<too'
    sink = await _readable(coordinator, raw)
    await sink(LLMStreamEvent(kind="done"))
    assert "".join((call.event.text or "") for call in coordinator.calls) == raw


async def test_public_event_contract_applies_before_sqlite_and_after_worker_round_trip(tmp_path, ensure_db_schema):
    import json
    from uuid import uuid4

    from magi_plugin_sdk.transport import decode, encode

    from magi.channels.chat_delivery_dispatcher import ChatDeliveryDispatcher
    from magi.channels.chat_sse_channel import ChatSseChannel
    from magi.channels.delivery_router import DeliveryRouter
    from magi.channels.registry import ChannelRegistry
    from magi.core.client_events import ProductEvent
    from magi.runtime_trace.store import RuntimeTraceStore

    trace = tmp_path / "trace.db"
    ensure_db_schema("runtime_trace", str(trace))
    store = RuntimeTraceStore(db_path=str(trace))
    registry = ChannelRegistry()
    registry.register(ChatSseChannel(trace_store=store))
    dispatcher = ChatDeliveryDispatcher(delivery_router=DeliveryRouter(channel_registry=registry))
    stream = ChatPreviewStream(dispatcher, user_id="user", session_id="session", turn_id="turn", persona_id="persona")
    for kind in ["reasoning_delta", "tool_call_start", "tool_call_args", "tool_call_end", "usage"]:
        await stream(LLMStreamEvent(kind=kind, text="sensitive", tool_arguments={"token": "sensitive"}))
    await stream(LLMStreamEvent(kind="text_delta", text="hi", tool_args_delta="sensitive"))
    await stream(LLMStreamEvent(kind="done", text="sensitive", error_message="sensitive"))
    await stream.close()

    rows = await store.list_notifications(after_id=0)
    assert len(rows) == 2
    for i, row in enumerate(rows):
        assert row.turn_id == "turn"
        assert "sensitive" not in row.payload_json
        product = ProductEvent.model_validate({
            "contract_version": 1, "server_id": str(uuid4()), "epoch": str(uuid4()),
            "sequence": i + 1, "event_id": f"event:{i}", "event_type": row.channel,
            "data": json.loads(row.payload_json),
        }).root
        data = product.data
        assert (data.seq, data.turn_id, data.persona_id, data.is_final) == (i, "turn", "persona", bool(i))
        chunk = DeliveryChunk(turn_id=data.turn_id, seq=data.seq, event=data.event, persona_id=data.persona_id)
        assert decode(encode(chunk)) == chunk
        assert data.event.kind == ("text_delta" if i == 0 else "done")


@pytest.mark.parametrize("invalid", [
    {"turn_id": ""}, {"seq": -1}, {"seq": True}, {"text": "alternate"},
    {"event": {"kind": "tool_call_args"}}, {"event": {"kind": "reasoning_delta"}},
    {"event": {"kind": "text_delta", "text": "public", "tool_arguments": {"private": 1}}},
])
def test_delivery_chunk_requires_a_public_event_and_identity(invalid):
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        DeliveryChunk.model_validate({"turn_id": "turn", "seq": 0, "event": {"kind": "done"}, **invalid})


async def test_close_drains_inflight_preview_then_rejects_copied_context():
    import asyncio
    from magi.llm.streaming_events import emit_stream_event, stream_scope

    running = asyncio.Event()
    release = asyncio.Event()

    class Paused(_RecordingCoordinator):
        async def dispatch_stream_chunk(self, **kwargs):
            running.set()
            await release.wait()
            await super().dispatch_stream_chunk(**kwargs)

    coordinator = Paused()
    sink = ChatPreviewStream(coordinator, user_id="u", session_id="s", turn_id="t")

    async def delayed():
        await release.wait()
        await emit_stream_event(LLMStreamEvent(kind="text_delta", text="late"))

    async with stream_scope(sink, source="chat"):
        first = asyncio.create_task(emit_stream_event(LLMStreamEvent(kind="text_delta", text="first")))
        await asyncio.wait_for(running.wait(), 2)
        close = asyncio.create_task(sink.close())
        late = asyncio.create_task(delayed())
        await asyncio.sleep(0)
        assert not close.done()
    release.set()
    await asyncio.wait_for(asyncio.gather(first, close, late), 2)
    assert [c.event.text for c in coordinator.calls] == ["first"]
