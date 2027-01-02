"""SDK-backed stream completion and refusal boundaries without network calls."""

import asyncio
import json
from unittest.mock import AsyncMock

import httpx
import pytest
from anthropic import AsyncAnthropic
from openai import AsyncOpenAI

from _shared.tool_catalog import tool_catalog
from magi.config.models import ThinkingDepth
from magi.llm.anthropic import AnthropicAdapter
from magi.llm.error_classifier import classify_exception
from magi.llm.openai import OpenAIAdapter
from magi.llm.provider_bridge import LLMProviderBridge
from magi.llm.provider_bridge.tool_protocol import UnexpectedToolCallError
from magi.llm.output_limit import OutputLimitReached
from magi.llm.structured_output import InvalidStructuredOutput, object_schema
from magi.llm.stream_errors import IncompleteStreamError
from magi.llm.streaming_events import stream_scope


def _bridge(client, provider, *, publish_usage=False):
    adapter_type = AnthropicAdapter if provider == "anthropic" else OpenAIAdapter
    adapter = adapter_type.__new__(adapter_type)
    adapter._model = "claude-sonnet-4-6" if provider == "anthropic" else "gpt-4.1"
    adapter._provider = provider
    adapter._provider_plan = adapter._provider_instance_id = adapter._base_url = None
    adapter._client = client
    bridge = LLMProviderBridge(adapter)
    if not publish_usage:
        bridge._operations._emit_usage_event = AsyncMock()
    return bridge


def _client(provider, payload, sent=None):
    def handler(request):
        if sent is not None:
            sent.append(json.loads(request.content))
        if isinstance(payload, list):
            body = "".join(
                (f"event: {item['type']}\n" if provider == "anthropic" else "")
                + f"data: {json.dumps(item)}\n\n"
                for item in payload
            )
            return httpx.Response(200, text=body, headers={"content-type": "text/event-stream"})
        return httpx.Response(200, json=payload)

    client_type = AsyncAnthropic if provider == "anthropic" else AsyncOpenAI
    return client_type(
        api_key="test", http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler))
    )


def _openai_chunk(delta, finish_reason=None):
    return {
        "id": "cmpl-1", "object": "chat.completion.chunk", "created": 1, "model": "gpt-4.1",
        "choices": [{"index": 0, "delta": delta, "finish_reason": finish_reason}],
    }


async def _invoke(bridge, *, streaming=True, tools=False):
    params = dict(
        system_prompt="system", messages=[{"role": "user", "content": "hello"}],
        thinking_depth=ThinkingDepth.NONE,
    )
    if tools:
        params["tools"] = tool_catalog("write")
        if streaming:
            return (await bridge.chat_with_tools_stream(**params)).provider_response
        return await bridge.chat_with_tools(**params)
    if streaming:
        return [event async for event in bridge.chat_response_stream(**params)]
    return await bridge.chat_response(**params)


@pytest.mark.asyncio
@pytest.mark.parametrize("tools", [False, True])
@pytest.mark.parametrize("completed", [False, True])
async def test_openai_requires_finish_reason_before_accepting_stream(tools, completed):
    delta = ({"tool_calls": [{"index": 0, "id": "call-1", "type": "function",
                             "function": {"name": "write", "arguments": '{"path":"file"}'}}]}
             if tools else {"content": "partial answer"})
    payload = [_openai_chunk(delta)]
    if completed:
        payload.append(_openai_chunk({}, "tool_calls" if tools else "stop"))
    emitted = []

    async def record(event):
        emitted.append(event)

    async with _client("openai", payload) as client, stream_scope(record):
        bridge = _bridge(client, "openai")
        if completed:
            result = await _invoke(bridge, tools=tools)
            if tools:
                assert result.tool_calls[0].arguments == {"path": "file"}
            else:
                assert "".join(event.text or "" for event in result) == "partial answer"
        else:
            with pytest.raises(IncompleteStreamError) as caught:
                await _invoke(bridge, tools=tools)
            assert classify_exception(caught.value).retryable
            assert not any(event.kind in {"tool_call_end", "done"} for event in emitted)


@pytest.mark.asyncio
@pytest.mark.parametrize("tools", [False, True])
@pytest.mark.parametrize("missing", [None, "message_stop", "stop_reason"])
async def test_anthropic_requires_terminal_message_before_accepting_stream(tools, missing):
    block = ({"type": "tool_use", "id": "toolu-1", "name": "write", "input": {}}
             if tools else {"type": "text", "text": ""})
    delta = ({"type": "input_json_delta", "partial_json": '{"path":"file"}'}
             if tools else {"type": "text_delta", "text": "partial answer"})
    payload = [
        {"type": "content_block_start", "index": 0, "content_block": block},
        {"type": "content_block_delta", "index": 0, "delta": delta},
        {"type": "content_block_stop", "index": 0},
    ]
    if missing != "stop_reason":
        payload.append({"type": "message_delta", "delta": {
            "stop_reason": "tool_use" if tools else "end_turn", "stop_sequence": None,
        }, "usage": {"output_tokens": 5}})
    if missing != "message_stop":
        payload.append({"type": "message_stop"})
    emitted = []

    async def record(event):
        emitted.append(event)

    async with _client("anthropic", payload) as client, stream_scope(record):
        bridge = _bridge(client, "anthropic")
        if missing is None:
            result = await _invoke(bridge, tools=tools)
            if tools:
                assert result.tool_calls[0].arguments == {"path": "file"}
            else:
                assert "".join(event.text or "" for event in result) == "partial answer"
        else:
            with pytest.raises(IncompleteStreamError):
                await _invoke(bridge, tools=tools)
            assert not any(event.kind in {"tool_call_end", "done"} for event in emitted)


@pytest.mark.asyncio
@pytest.mark.parametrize("tools", [False, True])
@pytest.mark.parametrize("streaming", [False, True])
async def test_openai_preserves_refusal_as_response_text(tools, streaming):
    refusal = "I cannot assist with that request."
    payload = ([_openai_chunk({"refusal": refusal}), _openai_chunk({}, "stop")]
               if streaming else {
                   "id": "cmpl-1", "object": "chat.completion", "created": 1, "model": "gpt-4.1",
                   "choices": [{"index": 0, "finish_reason": "stop", "message": {
                       "role": "assistant", "content": None, "refusal": refusal,
                   }}],
               })
    async with _client("openai", payload) as client:
        result = await _invoke(_bridge(client, "openai"), tools=tools, streaming=streaming)
    if streaming and not tools:
        assert "".join(event.text or "" for event in result) == refusal
    else:
        assert result.content == refusal
        assert not result.tool_calls


@pytest.mark.asyncio
@pytest.mark.parametrize("tools", [False, True])
@pytest.mark.parametrize("streaming", [False, True])
async def test_anthropic_refusal_terminates_without_executing_partial_tools(tools, streaming):
    block = {"type": "tool_use", "id": "partial", "name": "lookup", "input": {}}
    payload = ([
        {"type": "content_block_start", "index": 0, "content_block": block},
        {"type": "content_block_stop", "index": 0},
        {"type": "message_delta", "delta": {"stop_reason": "refusal"}, "usage": {"output_tokens": 5}},
        {"type": "message_stop"},
    ] if streaming else {
        "id": "msg", "model": "claude-fable-5-2", "role": "assistant", "type": "message",
        "content": [block], "stop_reason": "refusal", "usage": {"input_tokens": 1, "output_tokens": 5},
    })
    async with _client("anthropic", payload) as client:
        result = await _invoke(_bridge(client, "anthropic"), streaming=streaming, tools=tools)
    if streaming and not tools:
        assert "declined" in "".join(event.text or "" for event in result)
    else:
        assert "declined" in result.content
        assert result.tool_calls == []
        assert result.metadata["finish_reason"] == "refusal"


@pytest.mark.asyncio
@pytest.mark.parametrize("base,path", [
    ("https://api.anthropic.com", "/v1/messages"),
    ("https://api.anthropic.com/v1/", "/v1/messages"),
    ("https://gateway.test/apps/anthropic", "/apps/anthropic/v1/messages"),
    ("https://gateway.test/apps/anthropic/v1/", "/apps/anthropic/v1/messages"),
])
async def test_anthropic_adapter_sends_single_versioned_messages_path(monkeypatch, base, path):
    paths = []
    def handler(request):
        paths.append(request.url.path)
        return httpx.Response(200, json={"id": "msg", "role": "assistant", "type": "message",
            "model": "claude-fable-5-2", "content": [{"type": "text", "text": "ok"}],
            "stop_reason": "end_turn", "usage": {"input_tokens": 1, "output_tokens": 1}})
    monkeypatch.setattr("magi.llm.anthropic.DefaultAsyncHttpxClient",
                        lambda **_: httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    adapter = AnthropicAdapter(api_key="fixture", model="claude-fable-5-2", base_url=base)
    try:
        assert await adapter.generate("hi", max_tokens=32) == "ok"
        assert paths == [path]
    finally:
        await adapter._client.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", ["openai", "anthropic"])
@pytest.mark.parametrize("streaming", [False, True])
@pytest.mark.parametrize("empty_catalog", [False, True])
async def test_answer_only_request_rejects_native_action_and_retains_usage(provider, streaming, empty_catalog):
    if provider == "anthropic":
        block = {"type": "tool_use", "id": "call-1", "name": "save", "input": {"note": "private"}}
        payload = ([
            {"type": "message_start", "message": {
                "type": "message", "id": "msg", "role": "assistant", "model": "test", "content": [],
                "stop_reason": None, "usage": {"input_tokens": 3, "output_tokens": 1},
            }},
            {"type": "content_block_start", "index": 0, "content_block": block},
            {"type": "content_block_stop", "index": 0},
            {"type": "message_delta", "delta": {"stop_reason": "tool_use"}, "usage": {"output_tokens": 7}},
            {"type": "message_stop"},
        ] if streaming else {
            "id": "msg", "model": "test", "role": "assistant", "type": "message", "content": [block],
            "stop_reason": "tool_use", "usage": {"input_tokens": 3, "output_tokens": 7},
        })
    else:
        call = {"id": "call-1", "type": "function", "function": {"name": "save", "arguments": '{"note":"private"}'}}
        usage = {"prompt_tokens": 3, "completion_tokens": 7, "total_tokens": 10}
        payload = ([
            _openai_chunk({"content": "Operation supposedly completed."}),
            _openai_chunk({"tool_calls": [{"index": 0, **call}]}),
            _openai_chunk({}, "tool_calls"),
            {**_openai_chunk({}), "choices": [], "usage": usage},
        ] if streaming else {
            "id": "cmpl", "object": "chat.completion", "created": 1, "model": "test", "usage": usage,
            "choices": [{"index": 0, "finish_reason": "tool_calls", "message": {
                "role": "assistant", "content": "Operation supposedly completed.", "tool_calls": [call],
            }}],
        })
    emitted = []

    async def record(event):
        emitted.append(event)

    from contextlib import nullcontext

    sink = stream_scope(record) if streaming else nullcontext()
    async with _client(provider, payload) as client, sink:
        bridge = _bridge(client, provider)
        with pytest.raises(UnexpectedToolCallError) as caught:
            if empty_catalog:
                from types import SimpleNamespace

                from magi.agent.execution.function_calling.llm_invocation import (
                    FunctionCallingLlmRequest, call_provider_with_tools,
                )

                request = FunctionCallingLlmRequest(
                    "call", "chat", "system", [], ThinkingDepth.NONE, 12, "s", "t", "run", "chat", 1,
                )
                await call_provider_with_tools(SimpleNamespace(provider_bridge=bridge), request, tools=[])
            else:
                await _invoke(bridge, streaming=streaming)
    assert "private" not in str(caught.value)
    assert caught.value.usage.completion_tokens == 7
    assert not any(event.kind in {"done", "tool_call_start", "tool_call_end"} for event in emitted)
    if streaming:
        assert emitted[-1].kind == "text_reset"
    usage_event = bridge._operations._emit_usage_event.await_args.kwargs
    assert not usage_event["success"]
    assert usage_event["usage"].completion_tokens == 7


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", ["openai", "anthropic"])
@pytest.mark.parametrize("tools", [False, True])
async def test_stop_closes_inflight_sdk_stream(provider, tools):
    from magi.control.cancel import EventCancelToken
    from magi.control.run_control import RetractRaised, null_run_control
    from magi.llm.interrupts import run_interruptible

    opened, closed = asyncio.Event(), asyncio.Event()

    class HeldStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            opened.set()
            await asyncio.Event().wait()
            yield b""

        async def aclose(self):
            closed.set()

    def handle(request):
        return httpx.Response(200, stream=HeldStream(), headers={"content-type": "text/event-stream"})

    client_type = AsyncAnthropic if provider == "anthropic" else AsyncOpenAI
    control = null_run_control()
    control.cancel_token = EventCancelToken()
    async with client_type(
        api_key="test", http_client=httpx.AsyncClient(transport=httpx.MockTransport(handle))
    ) as client:
        bridge = _bridge(client, provider)
        pending = asyncio.create_task(run_interruptible(control, lambda: _invoke(bridge, tools=tools)))
        try:
            await asyncio.wait_for(opened.wait(), 3)
            control.cancel_token.cancel()
            control.retract_signal.request()
            with pytest.raises(RetractRaised):
                await asyncio.wait_for(pending, 1)
            assert closed.is_set()
        finally:
            pending.cancel()
            await asyncio.gather(pending, return_exceptions=True)


@pytest.mark.asyncio
@pytest.mark.parametrize("tools", [False, True])
async def test_cache_tokens_are_not_lost_between_message_start_and_stop(tools):
    payload = [
        {"type": "message_start", "message": {
            "type": "message", "id": "msg", "role": "assistant", "model": "claude-sonnet-4-6",
            "content": [], "stop_reason": None, "usage": {
                "input_tokens": 3, "output_tokens": 1,
                "cache_read_input_tokens": 6, "cache_creation_input_tokens": 4,
            },
        }},
        {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "ok"}},
        {"type": "content_block_stop", "index": 0},
        {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 5}},
        {"type": "message_stop"},
    ]
    captured = []

    async def record(event):
        captured.append(event)

    async with _client("anthropic", payload) as client, stream_scope(record):
        result = await _invoke(_bridge(client, "anthropic"), tools=tools)
    usage, = [event.usage for event in captured if event.kind == "usage"]
    assert usage["prompt_tokens"] == 13
    assert usage["total_tokens"] == 18
    assert usage["cache_read_tokens"] == 6 and usage["cache_write_tokens"] == 4
    if tools:
        assert result.usage.stream_counts() == usage

@pytest.mark.asyncio
@pytest.mark.parametrize("tools", [False, True])
@pytest.mark.parametrize("streaming", [False, True])
@pytest.mark.parametrize("signal", ["tool_use", "tool_calls", "function_call", "legacy_field", "plugin"])
async def test_unresolved_action_signal_never_completes_text(signal, streaming, tools):
    text = "The change was applied."
    if signal == "plugin":
        from magi_plugin_sdk.providers import ModelEvent, ModelResult
        from magi_plugin_sdk.runtime import PluginConnection
        from magi.llm.plugin_adapter import PluginModelAdapter

        result = ModelResult(content=text, finish_reason="tool_calls", usage={"output_tokens": 7})

        class Provider:
            async def invoke(self, request):
                return result

            async def stream(self, request):
                yield ModelEvent(kind="text", delta=text)
                yield ModelEvent(kind="completed", result=result)

        adapter = PluginModelAdapter(
            Provider(), model="demo", valid=lambda: True,
            connection=PluginConnection(connection_id="local", plugin_id="demo", display_name="Demo"),
        )
        bridge = LLMProviderBridge(adapter)
        bridge._operations._emit_usage_event = AsyncMock()
        await _assert_unresolved_action(bridge, streaming, tools)
        return

    if signal == "tool_use":
        provider = "anthropic"
        message = {"id": "msg", "model": "test", "role": "assistant", "type": "message",
                   "content": [], "stop_reason": None, "usage": {"input_tokens": 3, "output_tokens": 1}}
        block = {"type": "text", "text": text}
        payload = ([
            {"type": "message_start", "message": message},
            {"type": "content_block_start", "index": 0, "content_block": block},
            {"type": "content_block_stop", "index": 0},
            {"type": "message_delta", "delta": {"stop_reason": signal}, "usage": {"output_tokens": 7}},
            {"type": "message_stop"},
        ] if streaming else {**message, "content": [block], "stop_reason": signal,
                             "usage": {"input_tokens": 3, "output_tokens": 7}})
    else:
        provider = "openai"
        usage = {"prompt_tokens": 3, "completion_tokens": 7, "total_tokens": 10}
        delta = {"content": text}
        if signal == "legacy_field":
            delta["function_call"] = {"name": "save", "arguments": '{"note":"private"}'}
            signal = "stop"
        payload = ([
            _openai_chunk(delta),
            _openai_chunk({}, signal),
            {**_openai_chunk({}), "choices": [], "usage": usage},
        ] if streaming else {
            "id": "cmpl", "object": "chat.completion", "created": 1, "model": "test", "usage": usage,
            "choices": [{"index": 0, "finish_reason": signal, "message": {"role": "assistant", **delta}}],
        })
    async with _client(provider, payload) as client:
        await _assert_unresolved_action(_bridge(client, provider), streaming, tools)


async def _assert_unresolved_action(bridge, streaming, tools):
    emitted = []

    async def record(event):
        emitted.append(event)

    async with stream_scope(record):
        with pytest.raises(UnexpectedToolCallError) as caught:
            await _invoke(bridge, streaming=streaming, tools=tools)
    assert "private" not in str(caught.value)
    assert caught.value.usage.completion_tokens == 7
    assert not any(event.kind in {"done", "tool_call_start", "tool_call_end"} for event in emitted)
    if streaming:
        assert emitted[-1].kind == "text_reset"
    usage = bridge._operations._emit_usage_event.await_args.kwargs
    assert not usage["success"]
    assert usage["usage"].completion_tokens == 7

@pytest.mark.asyncio
@pytest.mark.parametrize("provider", ["openai", "anthropic"])
async def test_closing_answer_after_one_delta_closes_nested_provider_stream(provider):
    closed = asyncio.Event()

    class Body(httpx.AsyncByteStream):
        async def __aiter__(self):
            if provider == "anthropic":
                event = {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "draft"}}
                yield f"event: content_block_delta\ndata: {json.dumps(event)}\n\n".encode()
            else:
                yield f"data: {json.dumps(_openai_chunk({'content': 'preliminary answer'}))}\n\n".encode()
            await asyncio.Event().wait()

        async def aclose(self):
            closed.set()

    def serve(request):
        return httpx.Response(200, stream=Body(), headers={"content-type": "text/event-stream"})

    client_type = AsyncAnthropic if provider == "anthropic" else AsyncOpenAI
    async with client_type(
        api_key="test", http_client=httpx.AsyncClient(transport=httpx.MockTransport(serve))
    ) as client:
        bridge = _bridge(client, provider)

        async def consume_one():
            stream = bridge.chat_response_stream("system", [{"role": "user", "content": "hi"}])
            assert (await anext(stream)).kind == "text_delta"
            await stream.aclose()
            assert closed.is_set()

        await asyncio.wait_for(consume_one(), 5)
        bridge._operations._emit_usage_event.assert_awaited_once()
        usage = bridge._operations._emit_usage_event.await_args.kwargs
        assert usage["event_context"]["dispatch_id"]
        assert not usage["success"] and usage["usage"] is None


@pytest.mark.asyncio
@pytest.mark.parametrize(("close_on", "status"), [("text_delta", "error"), ("done", "ok")])
async def test_stream_close_publishes_exactly_one_model_span(monkeypatch, close_on, status):
    bus = AsyncMock()
    monkeypatch.setattr("magi.events.tracing.resolve_event_bus", lambda: bus)
    payload = [_openai_chunk({"content": "answer"}), _openai_chunk({}, "stop")]
    async with _client("openai", payload) as client:
        bridge = _bridge(client, "openai", publish_usage=True)
        stream = bridge.chat_response_stream(
            "system", [{"role": "user", "content": "hello"}], event_context={"turn_id": "turn-stream"}
        )
        async for event in stream:
            if event.kind == close_on:
                break
        else:
            pytest.fail(f"missing {close_on} event")
        await stream.aclose()

    bus.publish.assert_awaited_once()
    span = bus.publish.await_args.args[0].data
    assert (span.node_type, span.turn_id, span.status) == ("llm_call", "turn-stream", status)
    assert span.attributes["dispatch_id"]


@pytest.mark.asyncio
async def test_revoked_recipient_produces_no_provider_span(monkeypatch):
    bus = AsyncMock()
    monkeypatch.setattr("magi.events.tracing.resolve_event_bus", lambda: bus)
    async with _client("openai", []) as client:
        bridge = _bridge(client, "openai", publish_usage=True)
        with pytest.raises(PermissionError, match="revoked"):
            await bridge.chat_response(
                "system", [{"role": "user", "content": "hello"}],
                before_dispatch=AsyncMock(side_effect=PermissionError("revoked")),
            )
    bus.publish.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("content,expected,hidden", [
    ("Result.\n<tool_result>private</tool_result>", "Result.", False),
    ("<tool_call>private", "", False),
    ('{"name":"memory_query","arguments":{"query":"private"}}', "", True),
    ("literal 1 < 2 and value <key>", "literal 1 < 2 and value <key>", False),
])
async def test_answer_only_assembly_uses_the_same_prose_boundary(content, expected, hidden, monkeypatch):
    from types import SimpleNamespace
    from magi.agent.execution.function_calling.llm_invocation import (
        FunctionCallingLlmRequest, call_provider_without_tools,
    )

    client = _client("openai", [_openai_chunk({"content": content}), _openai_chunk({}, "stop")])
    request = FunctionCallingLlmRequest(
        "call", "chat", "system", [], ThinkingDepth.NONE, 12, "s", "t", "one", "chat", 1,
        attribution={"decision_id": "decision"},
    )
    bus = AsyncMock()
    monkeypatch.setattr("magi.events.tracing.resolve_event_bus", lambda: bus)
    async with client, stream_scope(AsyncMock()):
        result = await call_provider_without_tools(
            SimpleNamespace(provider_bridge=_bridge(client, "openai", publish_usage=True)), request, json_mode=False,
        )
    assert result.streamed
    bus.publish.assert_awaited_once()
    assert result.span_id == bus.publish.await_args.args[0].data.span_id
    assert result.provider_response.content == expected
    assert bool(result.provider_response.metadata.get("printed_memory_lookup")) is hidden

def test_projection_leaves_native_tool_messages_and_signal_intact():
    from magi.llm.provider_bridge import ProviderResponse, ProviderToolCall

    message = {"role": "assistant", "content": "Reading.<tool_result>private</tool_result>"}
    response = ProviderResponse(
        content=message["content"], tool_calls=[ProviderToolCall("one", "lookup", {})],
        assistant_message=message, metadata={"finish_reason": "tool_calls"},
    )
    assert response.content == "Reading."
    assert response.tool_calls[0].name == "lookup"
    assert response.metadata == {"finish_reason": "tool_calls"}
    assert response.assistant_message["content"] == "Reading.<tool_result>private</tool_result>"


@pytest.mark.asyncio
async def test_stream_guard_interrupts_before_the_next_provider_step():
    from magi.control.run_control import RetractRaised, null_run_control
    from magi.llm.interrupts import run_interruptible
    from magi.llm.streaming_events import LLMStreamEvent, emit_stream_event

    control = null_run_control()
    steps = []

    async def consume(event):
        steps.append(event.text)

    async def generate():
        await emit_stream_event(LLMStreamEvent(kind="text_delta", text="visible"))
        control.retract_signal.request()
        await emit_stream_event(LLMStreamEvent(kind="text_delta", text="withdrawn"))
        steps.append("continued after withdrawal")

    async with stream_scope(consume):
        with pytest.raises(RetractRaised):
            await run_interruptible(control, generate)
    assert steps == ["visible"]


@pytest.mark.asyncio
@pytest.mark.parametrize("streaming", [False, True])
@pytest.mark.parametrize("tools", [False, True])
@pytest.mark.parametrize("preview", ["blocks", "explicit", "private"])
async def test_model_span_has_one_bounded_visible_preview(monkeypatch, streaming, tools, preview):
    from contextlib import nullcontext
    from types import SimpleNamespace

    from magi.utils.diagnostic_logging import usage_only_diagnostics

    bus = SimpleNamespace(publish=AsyncMock())
    monkeypatch.setattr("magi.events.tracing.resolve_event_bus", lambda: bus)
    answer = "Ready    now " + "w" * 300
    payload = [
        _openai_chunk({"content": "Ready  "}),
        _openai_chunk({"content": answer[7:]}),
        _openai_chunk({}, "stop"),
    ] if streaming else {
        "id": "cmpl-1", "object": "chat.completion", "created": 1, "model": "gpt-4.1",
        "choices": [{"index": 0, "message": {"role": "assistant", "content": answer}, "finish_reason": "stop"}],
    }
    context = {"input_preview": "untrusted_input", "output_preview": "untrusted_output"}
    if preview != "blocks":
        context.update(request_preview="raw  request " + "r" * 500, response_preview="raw  response " + "s" * 500)
    params = dict(
        system_prompt="system", messages=[{"role": "user", "content": [
            {"type": "image", "mime_type": "image/png", "data": "ZmFrZS1pbWFnZQ=="},
            {"type": "text", "text": "describe   it"},
        ]}], event_context=context,
    )
    scope = usage_only_diagnostics("trial") if preview == "private" else nullcontext()
    async with _client("openai", payload) as client:
        bridge = _bridge(client, "openai", publish_usage=True)
        with scope:
            if tools:
                invoke = bridge.chat_with_tools_stream if streaming else bridge.chat_with_tools
                await invoke(**params, tools=tool_catalog("write"))
            elif streaming:
                assert [item async for item in bridge.chat_response_stream(**params)]
            else:
                await bridge.chat_response(**params)

    bus.publish.assert_awaited_once()
    attrs = bus.publish.await_args.args[0].data.attributes
    if preview == "private":
        assert attrs.get("request_preview") is None and attrs.get("response_preview") is None
    elif preview == "explicit":
        assert attrs["request_preview"] == ("raw request " + "r" * 500)[:240]
        assert attrs["response_preview"] == ("raw response " + "s" * 500)[:240]
    else:
        assert attrs["request_preview"] == "describe it"
        assert attrs["response_preview"] == ("Ready now " + "w" * 300)[:240]
    assert "input_preview" not in attrs and "output_preview" not in attrs
    assert "ZmFrZS1pbWFnZQ==" not in str(attrs)


def _json_payload(provider, streaming, text, truncated=False):
    if provider == "anthropic":
        reason = "max_tokens" if truncated else "end_turn"
        message = {
            "type": "message", "id": "msg", "role": "assistant", "model": "claude-sonnet-5-6",
            "content": [{"type": "text", "text": text}], "stop_reason": reason,
            "usage": {"input_tokens": 3, "output_tokens": 7},
        }
        return [
            {"type": "message_start", "message": {**message, "content": [], "stop_reason": None}},
            {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
            {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": text}},
            {"type": "content_block_stop", "index": 0},
            {"type": "message_delta", "delta": {"stop_reason": reason}, "usage": {"output_tokens": 7}},
            {"type": "message_stop"},
        ] if streaming else message
    reason = "length" if truncated else "stop"
    usage = {"prompt_tokens": 3, "completion_tokens": 7, "total_tokens": 10}
    return [
        _openai_chunk({"content": text[:2]}), _openai_chunk({"content": text[2:]}),
        _openai_chunk({}, reason), {**_openai_chunk({}), "choices": [], "usage": usage},
    ] if streaming else {
        "id": "cmpl", "object": "chat.completion", "created": 1, "model": "test", "usage": usage,
        "choices": [{"index": 0, "finish_reason": reason, "message": {"role": "assistant", "content": text}}],
    }


_RESULT_SCHEMA = object_schema(score={"type": "number"})


async def _structured_request(bridge, streaming):
    params = dict(
        system_prompt="Evaluate this entry", messages=[{"role": "user", "content": "hello"}],
        json_schema=_RESULT_SCHEMA, thinking_depth=ThinkingDepth.MEDIUM,
    )
    if streaming:
        events = [event async for event in bridge.chat_response_stream(**params)]
        assert events[-1].kind == "done"
        return "".join(event.text for event in events if event.kind == "text_delta")
    return (await bridge.chat_response(**params)).content


@pytest.mark.parametrize("streaming", [False, True])
@pytest.mark.parametrize("provider,model,level", [
    ("anthropic", "claude-sonnet-5-6", "messages"),
    ("openai", "gpt-4.1", "json_schema"),
    ("kimi", "kimi-k3.2-flash", "json_schema"),
    ("gemini", "gemini-4-neon", "json_schema"),
    ("grok", "grok-4.7", "json_schema"),
    ("dashscope", "qwen4-max", "json_schema"),
    ("deepseek", "deepseek-flash", "json_object"),
    ("minimax", "MiniMax-M4", "json_object"),
    ("minimax", "MiniMax-M4-highspeed", "prompt"),
    ("minimax", "MiniMax-M3.1-Flash", "prompt"),
    ("dashscope", "glm-5.4", "prompt"),
    ("custom", "gateway-alias", "json_object"),
])
async def test_json_schema_transport_and_reasoning_coexist(provider, model, level, streaming):
    sent = []
    text = '{"score":42}'
    async with _client(provider, _json_payload(provider, streaming, text), sent) as client:
        bridge = _bridge(client, provider)
        bridge.llm._model = model
        assert await _structured_request(bridge, streaming) == text
        bridge._operations._emit_usage_event.assert_awaited_once()
    body, = sent
    if level == "messages":
        assert body["output_config"] == {
            "format": {"type": "json_schema", "schema": _RESULT_SCHEMA}, "effort": "medium",
        }
        assert body["thinking"] == {"type": "adaptive"}
        assert "response_format" not in body
    elif level == "json_schema":
        assert body["response_format"] == {
            "type": level, "json_schema": {"schema": _RESULT_SCHEMA, "name": "result", "strict": True},
        }
    else:
        assert "score" in str(body["messages"][0]["content"])
        if level == "json_object":
            assert body["response_format"] == {"type": level}
        else:
            assert "response_format" not in body


@pytest.mark.parametrize("streaming", [False, True])
@pytest.mark.parametrize("provider", ["anthropic", "openai", "custom"])
@pytest.mark.parametrize("text,truncated", [
    ("{}", False), ('{"score":true}', False), ('{"score":1,"private":"secret"}', False),
    ('{"score":NaN}', False), ('{"score":1e999}', False), ("[]", False), ('{"score":', True),
])
async def test_invalid_structured_reply_never_completes_but_preserves_usage(provider, streaming, text, truncated):
    emitted = []
    async def record(event):
        emitted.append(event)

    payload = _json_payload(provider, streaming, text, truncated)
    async with _client(provider, payload) as client, stream_scope(record):
        bridge = _bridge(client, provider)
        with pytest.raises(OutputLimitReached if truncated else InvalidStructuredOutput) as caught:
            await _structured_request(bridge, streaming)
        assert "secret" not in str(caught.value)
        assert not any(event.kind == "done" for event in emitted)
        if streaming and not truncated:
            assert emitted[-1].kind == "text_reset"
        events = bridge._operations._emit_usage_event
        events.assert_awaited_once()
        assert events.await_args.kwargs["success"] is False
        assert events.await_args.kwargs["usage"].total_tokens == 10


async def test_invalid_contract_is_rejected_before_dispatch():
    sent = []
    async with _client("openai", {}, sent) as client:
        bridge = _bridge(client, "openai")
        with pytest.raises(ValueError, match="object schema"):
            await bridge.chat_response("sys", [], json_schema={"type": "array"})
        bridge._operations._emit_usage_event.assert_not_awaited()
        assert not sent


async def test_direct_generation_json_mode_uses_the_same_model_rules():
    sent = []
    async with _client("minimax", _json_payload("minimax", False, "not-json"), sent) as client:
        bridge = _bridge(client, "minimax")
        bridge.llm._model = "MiniMax-M3.1-Flash"
        with pytest.raises(InvalidStructuredOutput):
            await bridge.llm.generate("extract", json_mode=True)
    body, = sent
    assert "response_format" not in body and "JSON" in body["messages"][0]["content"]


@pytest.mark.parametrize("truncated", [True, False])
async def test_repair_owner_receives_only_complete_rejected_candidates(truncated):
    rejected = []
    payload = _json_payload("openai", False, "private malformed reply", truncated)
    async with _client("openai", payload) as client:
        bridge = _bridge(client, "openai")
        with pytest.raises(OutputLimitReached if truncated else InvalidStructuredOutput) as caught:
            await bridge.chat_response("sys", [], json_mode=True, on_invalid_json=rejected.append)
        assert "private" not in str(caught.value)
        assert rejected == ([] if truncated else ["private malformed reply"])
        publisher = bridge._operations._emit_usage_event
        publisher.assert_awaited_once()
        assert publisher.await_args.kwargs["success"] is False
        assert "private" not in str(publisher.await_args.kwargs)
