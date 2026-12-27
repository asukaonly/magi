"""Phase G+1 Step 2: chunk write-path convergence.

The chat streaming sink (``ChatStreamingMixin._emit_stream_event`` /
``_build_stream_sink``) must route EVERY LLM stream event through
``coordinator.dispatch_stream_chunk`` — carrying the full ``LLMStreamEvent``
so ChatSseChannel.deliver_chunk can serialize every kind (tool_call /
reasoning / status / text_flush / text_delta) — rather than the legacy
notifier write path (removed in P3 Step 5).
"""
from __future__ import annotations

import pytest

from magi.chat.task_agent.streaming import ChatStreamingMixin
from magi.llm.streaming_events import LLMStreamEvent


class _RecordingCoordinator:
    """Captures every dispatch_stream_chunk call for assertion."""

    def __init__(self) -> None:
        self.calls: list[dict] = []

    async def dispatch_stream_chunk(
        self,
        *,
        session_id: str,
        user_id: str,
        text: str,
        is_final: bool,
        seq: int,
        turn_id: str | None = None,
        event=None,
        persona_id: str | None = None,
    ) -> None:
        self.calls.append(
            {
                "session_id": session_id,
                "user_id": user_id,
                "text": text,
                "is_final": is_final,
                "seq": seq,
                "turn_id": turn_id,
                "event": event,
                "persona_id": persona_id,
            }
        )


class _ExplodingNotifier:
    """The legacy notifier path must NOT be called by the converged sink."""

    async def emit_stream_event(self, **_kwargs) -> None:  # pragma: no cover
        raise AssertionError(
            "emit_stream_event must not be called once the sink routes "
            "through coordinator.dispatch_stream_chunk"
        )


class _Agent(ChatStreamingMixin):
    def __init__(self, coordinator) -> None:
        self._coordinator = coordinator
        # A real notifier exists but must stay untouched by the chunk path.
        self._postprocess_service = type(
            "_PS", (), {"_runtime_notifier": _ExplodingNotifier()}
        )()


@pytest.mark.asyncio
async def test_emit_stream_event_dispatches_through_coordinator_with_event():
    coordinator = _RecordingCoordinator()
    agent = _Agent(coordinator)
    event = LLMStreamEvent(kind="reasoning_delta", text="thinking...")

    await agent._emit_stream_event(
        event=event,
        user_id="u1",
        session_id="s1",
        turn_id="t1",
        persona_id="p1",
        seq=5,
    )

    assert len(coordinator.calls) == 1
    call = coordinator.calls[0]
    assert call["event"] is event
    assert call["session_id"] == "s1"
    assert call["user_id"] == "u1"
    assert call["turn_id"] == "t1"
    assert call["persona_id"] == "p1"
    assert call["seq"] == 5
    assert call["is_final"] is False
    # text mirrors the event text so legacy/text-only channels still work.
    assert call["text"] == "thinking..."


@pytest.mark.asyncio
async def test_build_stream_sink_dispatches_each_event_with_monotonic_seq():
    coordinator = _RecordingCoordinator()
    agent = _Agent(coordinator)
    sink = agent._build_stream_sink(
        user_id="u1", session_id="s1", turn_id="t1", persona_id="p1",
    )

    await sink(LLMStreamEvent(kind="text_delta", text="he"))
    await sink(
        LLMStreamEvent(kind="tool_call_start", tool_call_id="tc1", tool_name="grep")
    )
    await sink(LLMStreamEvent(kind="text_delta", text="llo"))

    assert len(coordinator.calls) == 3
    assert [c["seq"] for c in coordinator.calls] == [0, 1, 2]
    assert [c["event"].kind for c in coordinator.calls] == [
        "text_delta",
        "tool_call_start",
        "text_delta",
    ]
    assert all(
        c["turn_id"] == "t1" and c["persona_id"] == "p1"
        for c in coordinator.calls
    )


@pytest.mark.asyncio
async def test_stream_sink_consumes_controls_and_preserves_quoted_text():
    coordinator = _RecordingCoordinator()
    sink = _Agent(coordinator)._build_stream_sink(user_id="u", session_id="s", turn_id="t")
    for char in "[[REACT:👩🏽‍💻]]":
        await sink(LLMStreamEvent(kind="text_delta", text=char))
    await sink(LLMStreamEvent(kind="text_flush"))
    assert not any(call["text"] for call in coordinator.calls)
    for chunk in ["[", "[SILENT]] is a literal example"]:
        await sink(LLMStreamEvent(kind="text_delta", text=chunk))
    await sink(LLMStreamEvent(kind="done"))
    assert "".join(call["text"] for call in coordinator.calls) == "[[SILENT]] is a literal example"
    assert [call["seq"] for call in coordinator.calls] == list(range(len(coordinator.calls)))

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
    sink = _Agent(coordinator)._build_stream_sink(user_id="u", session_id="s", turn_id="t")
    raw = "a < b\r\n" + control + "\r\ntrace\n\n\n\nlast"
    for i in range(0, len(raw), size):
        await sink(LLMStreamEvent(kind="text_delta", text=raw[i:i + size]))
    await sink(LLMStreamEvent(kind="done"))
    preview = "".join(call["text"] for call in coordinator.calls)
    assert "secret" not in preview and "secret" not in str(coordinator.calls)
    assert preview.startswith("a < b\r\n") and preview.endswith("trace\n\n\n\nlast")
    assert preview == ProviderResponse(content=raw).content


async def _readable(coordinator, content):
    sink = _Agent(coordinator)._build_stream_sink(user_id="u", session_id="s", turn_id="t")
    await sink(LLMStreamEvent(kind="text_delta", text=content))
    return sink


@pytest.mark.asyncio
async def test_truncated_private_blocks_and_resets_do_not_affect_future_output():
    coordinator = _RecordingCoordinator()
    sink = await _readable(coordinator, "Now <tool_res")
    assert [call["text"] for call in coordinator.calls] == ["Now "]
    for value, boundary in [("ult>secret", "text_reset"), ("retry <tool_call>private", "text_flush"),
                            ("clean <div> < 2", "done")]:
        await sink(LLMStreamEvent(kind="text_delta", text=value))
        await sink(LLMStreamEvent(kind=boundary))
    assert "".join(call["text"] for call in coordinator.calls) == "Now retry clean <div> < 2"


@pytest.mark.asyncio
async def test_non_call_lines_and_literal_unfinished_tag_are_preserved():
    coordinator = _RecordingCoordinator()
    raw = 'body\n  {"arguments":2,"name":"example"}\r\n{\nfield\n}\n<too'
    sink = await _readable(coordinator, raw)
    await sink(LLMStreamEvent(kind="done"))
    assert "".join(call["text"] for call in coordinator.calls) == raw
