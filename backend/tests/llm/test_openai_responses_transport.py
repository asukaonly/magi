"""Native Responses requests, continuation and stream failure boundaries."""
import json
from types import SimpleNamespace

import httpx
import pytest
from openai import AsyncOpenAI

from _shared.tool_catalog import tool_catalog
from magi.agent.execution.function_calling import FunctionCallingOrchestrator
from magi.agent.execution.journal import AgentRunJournal
from magi.agent.execution.model_attempt import ModelDecision
from magi.config.models import ThinkingDepth
from magi.llm.streaming_events import stream_scope
from magi.tools.registry import ToolRegistry
from magi.llm.openai import OpenAIAdapter
from magi.llm.openai_transport import create_completion, _responses_kwargs
from magi.llm.provider_bridge import LLMProviderBridge
from magi.llm.stream_errors import IncompleteStreamError


def response(*, tools=False, status="completed"):
    output = [{"type": "reasoning", "id": "rs_1", "summary": [], "encrypted_content": "opaque"}]
    output += ([{"type": "function_call", "id": "fc_1", "call_id": "call_1", "name": "lookup", "arguments": '{"q":"hello"}', "status": "completed"}]
               if tools else [{"type": "message", "id": "msg_1", "role": "assistant", "status": "completed", "content": [{"type": "output_text", "text": "hello", "annotations": []}]}])
    return {"id": "resp_1", "object": "response", "created_at": 1, "status": status,
            "model": "gpt-6.1-sol", "output": output,
            "usage": {"input_tokens": 10, "output_tokens": 7, "total_tokens": 17,
                      "input_tokens_details": {"cached_tokens": 5}, "output_tokens_details": {"reasoning_tokens": 2}}}


def events(*, tools=False, terminal="completed"):
    if tools:
        yield {"type": "response.output_item.added", "output_index": 1,
               "item": {"type": "function_call", "id": "fc_1", "call_id": "call_1", "name": "lookup", "arguments": "", "status": "in_progress"}}
        yield {"type": "response.function_call_arguments.delta", "item_id": "fc_1", "output_index": 1, "delta": '{"q":"hello"}'}
    else:
        yield {"type": "response.output_text.delta", "item_id": "msg_1", "output_index": 1, "content_index": 0, "delta": "hello"}
    if terminal:
        yield {"type": f"response.{terminal}", "response": response(tools=tools, status=terminal)}


def client_for(payloads, requests):
    def handler(request):
        requests.append((request.url.path, json.loads(request.content)))
        payload = payloads.pop(0)
        if isinstance(payload, list):
            text = "".join(f"event: {event['type']}\ndata: {json.dumps({**event, 'sequence_number': i})}\n\n" for i, event in enumerate(payload))
            return httpx.Response(200, text=text, headers={"content-type": "text/event-stream"})
        return httpx.Response(200, json=payload)
    return AsyncOpenAI(api_key="test", http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))


def bridge_for(client, model="gpt-6.1-sol"):
    adapter = OpenAIAdapter.__new__(OpenAIAdapter)
    adapter._model = model
    adapter._provider = "openai"
    adapter._provider_plan = None
    adapter._provider_instance_id = None
    adapter._base_url = "https://api.openai.com/v1"
    adapter._client = client
    return LLMProviderBridge(adapter)


@pytest.mark.asyncio
@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("model,depth,effort", [
    ("gpt-6.1-sol", ThinkingDepth.NONE, "low"),
    ("gpt-6.2-astra", ThinkingDepth.NONE, "low"),
    ("gpt-6.3-astra", ThinkingDepth.NONE, "low"),
    ("gpt-6.3-astra", ThinkingDepth.MAX, "max"),
    ("gpt-5.4-2026-03-05", ThinkingDepth.MEDIUM, "medium"),
    ("gpt-5.4-nano", ThinkingDepth.MEDIUM, "medium"),
    ("gpt-5.4-mini", ThinkingDepth.HIGH, "high"),
    ("gpt-5.5", ThinkingDepth.MAX, "xhigh"),
    ("gpt-6.2-sol", ThinkingDepth.NONE, "low"),
    ("gpt-5.6-terra", ThinkingDepth.MAX, "max"),
])
async def test_native_tool_roundtrip_retains_reasoning_and_usage(stream, model, depth, effort):
    requests = []
    payload = list(events(tools=True)) if stream else response(tools=True)
    async with client_for([payload, response()], requests) as client:
        bridge = bridge_for(client, model)
        params = dict(system_prompt="sys", messages=[{"role": "user", "content": "find"}],
                      tools=[{"type": "function", "function": {"name": "lookup", "parameters": {"type": "object", "properties": {"q": {"type": "string"}}}}}],
                      thinking_depth=depth, max_tokens=8192)
        if stream:
            result = (await bridge.chat_with_tools_stream(**params)).provider_response
        else:
            result = await bridge.chat_with_tools(**params)
        assert result.tool_calls[0].arguments == {"q": "hello"}
        assert result.usage.cache_read_tokens == 5
        assert result.usage.reasoning_tokens == 2
        expected = ThinkingDepth.MAX if effort == "xhigh" else ThinkingDepth(effort)
        assert bridge.resolve_effective_reasoning_depth(depth) == expected
        await bridge.chat_response("sys", [params["messages"][0], result.assistant_message,
                                           {"role": "tool", "tool_call_id": "call_1", "content": "found"}])
    path, request = requests[0]
    assert path == "/v1/responses"
    assert request["reasoning"]["effort"] == effort
    assert request["max_output_tokens"] == (16_384 if depth is ThinkingDepth.NONE else 8_192)
    assert "max_completion_tokens" not in request
    assert request["store"] is False
    assert "temperature" not in request and "max_tokens" not in request
    assert request["tools"][0]["name"] == "lookup"
    assert request["tools"][0]["strict"] is False
    continuation = requests[1][1]["input"]
    assert any(item.get("encrypted_content") == "opaque" for item in continuation)
    assert any(item.get("type") == "function_call_output" and item["call_id"] == "call_1" for item in continuation)


@pytest.mark.asyncio
@pytest.mark.parametrize("model,effort,cap,temperature", [
    ("gpt-5.6-terra", None, 32, None),
    ("gpt-5.6-luna", "none", None, 0.1),
    ("gpt-5.5", "high", 256, None),
    ("gpt-5.4-mini", None, 32, 0.1),
    ("gpt-5.4", "none", 32, 0.1),
    ("gpt-5.5", "none", 32, 0.1),
    ("gpt-5.2-2025-12-11", "high", None, None),
    ("o3-mini", "low", 1024, None),
])
async def test_reasoning_chat_parameters_on_the_wire(model, effort, cap, temperature):
    requests = []
    completion = {"id": "c1", "object": "chat.completion", "created": 1, "model": model,
                  "choices": [{"index": 0, "message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}]}
    options = {"reasoning_effort": effort} if effort else {}
    if effort == "none":
        options["tools"] = [{"type": "function", "function": {"name": "lookup"}}]
    async with client_for([completion], requests) as client:
        await create_completion(client, provider="openai", model=model, messages=[], max_tokens=cap, temperature=0.1, **options)
    path, payload = requests[0]
    assert path == "/v1/chat/completions"
    assert "max_tokens" not in payload and "max_output_tokens" not in payload
    assert ("max_completion_tokens" in payload) == (cap is not None)
    assert payload.get("max_completion_tokens") == cap
    assert payload.get("temperature") == temperature


@pytest.mark.asyncio
async def test_plain_stream_and_direct_adapter_share_responses_transport():
    requests = []
    chunks = list(events())
    chunks[0]["delta"] = '{"result": "hello"}'
    chunks[-1]["response"]["output"][-1]["content"][0]["text"] = chunks[0]["delta"]
    async with client_for([chunks, response()], requests) as client:
        bridge = bridge_for(client)
        output = [event async for event in bridge.chat_response_stream("sys", [{"role": "user", "content": "hello"}], json_mode=True)]
        assert "".join(event.text or "" for event in output if event.kind == "text_delta") == '{"result": "hello"}'
        assert requests[0][1]["text"]["format"] == {"type": "json_object"}
        assert await bridge.llm.generate("hello") == "hello"
        assert all(path.endswith("/responses") for path, _ in requests)


@pytest.mark.asyncio
@pytest.mark.parametrize("terminal", [None, "failed", "incomplete"])
async def test_stream_failure_never_returns_partial_tools(terminal):
    async with client_for([list(events(tools=True, terminal=terminal))], []) as client:
        bridge = bridge_for(client)
        with pytest.raises(IncompleteStreamError if terminal is None else RuntimeError):
            await bridge.chat_with_tools_stream("sys", [{"role": "user", "content": "hello"}], tool_catalog("lookup"))


@pytest.mark.asyncio
async def test_responses_stream_closes_when_cancelled():
    closed = []
    class Stream:
        async def __aiter__(self):
            yield SimpleNamespace(type="response.output_text.delta", delta="hello")
            raise AssertionError("Consumer should stop after one chunk")
        async def close(self):
            closed.append(True)
    async def create(**kwargs):
        return Stream()
    stream = await create_completion(SimpleNamespace(responses=SimpleNamespace(create=create)), provider="openai", model="gpt-6-luna", messages=[], stream=True)
    await anext(stream)
    await stream.aclose()
    assert closed == [True]


def test_multimodal_and_optional_reasoning_request():
    request = _responses_kwargs({"model": "gpt-6-luna", "reasoning_effort": "none", "temperature": 0.5,
                                "messages": [{"role": "user", "content": [{"type": "text", "text": "describe"}, {"type": "image_url", "image_url": {"url": "data:image/png;base64,YQ=="}}]}]})
    assert request["temperature"] == 0.5
    assert request["input"][0]["content"][1]["type"] == "input_image"


@pytest.mark.asyncio
@pytest.mark.parametrize('stream', [False, True])
async def test_responses_preserves_cache_write_ttls_and_reported_service_tier(stream):
    from magi.llm.provider_bridge.responses import ProviderBridgeResponseMixin

    payload = response()
    payload['service_tier'] = 'priority'
    payload['usage']['input_tokens'] = 1000
    payload['usage']['input_tokens_details'] = {
        'cached_tokens': 200, 'cache_write_tokens': 700,
        'cache_write_tokens_details': {'ttl_30m_tokens': 300, 'ttl_12h_tokens': 400},
    }
    if stream:
        payload = [{'type': 'response.completed', 'response': payload}]
    async with client_for([payload], []) as client:
        result = await create_completion(client, provider="openai", model='gpt-6.1-sol', messages=[], stream=stream)
        if stream:
            chunks = [chunk async for chunk in result]
            result = chunks[-1]
        usage = ProviderBridgeResponseMixin._extract_openai_usage(result)
    assert usage.prompt_tokens == 1000
    assert usage.cache_read_tokens == 200
    assert usage.cache_write_tokens == 700
    assert usage.cache_write_12h_tokens == 400
    assert usage.service_tier == 'priority'


@pytest.mark.asyncio
@pytest.mark.parametrize("streaming", [False, True])
async def test_output_limit_is_distinct_from_transport_failure(streaming):
    from magi.llm.output_limit import OutputLimitReached

    payload = response(tools=True, status="incomplete")
    payload["incomplete_details"] = {"reason": "max_output_tokens"}
    payload["output"][-1]["arguments"] = '{"q":'
    if streaming:
        payload = [{"type": "response.incomplete", "response": payload}]
    requests = []
    async with client_for([payload], requests) as client:
        bridge = bridge_for(client)
        with pytest.raises(OutputLimitReached) as caught:
            if streaming:
                await bridge.chat_with_tools_stream("sys", [], tool_catalog("lookup"))
            else:
                await bridge.chat_response("sys", [])
        assert caught.value.token_count("completion_tokens") == 7
        assert caught.value.token_count("prompt_tokens") == 10
    assert "max_output_tokens" not in requests[0][1]


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", ["openai", "dashscope", "kimi", "custom", "glm"])
@pytest.mark.parametrize("kind", ["text", "tool", "direct"])
@pytest.mark.parametrize("tail", [True, False])
async def test_chat_usage_options_are_endpoint_scoped(provider, kind, tail):
    requests = []
    base = {"type": "message", "id": "chat-1", "object": "chat.completion.chunk",
            "created": 1, "model": "gpt-4o"}
    stream = [{**base, "choices": [{"index": 0, "delta": {"content": "ok"}, "finish_reason": "stop"}]}]
    if tail:
        stream.append({**base, "choices": [], "usage": {
            "prompt_tokens": 4, "completion_tokens": 3, "total_tokens": 7,
        }})
    messages = [{"role": "user", "content": "hello"}]
    async with client_for([stream], requests) as client:
        bridge = bridge_for(client, "gpt-4o")
        bridge.llm._provider = provider
        if kind == "text":
            out = [e async for e in bridge.chat_response_stream("test", messages)]
            assert sum(e.kind == "usage" for e in out) == int(tail)
        elif kind == "direct":
            assert [e async for e in bridge.llm.chat_stream(messages)] == ["ok"]
        else:
            payload = (await bridge.chat_with_tools_stream("test", messages, tool_catalog("lookup"))).provider_response
            assert (payload.usage.total_tokens if payload.usage else None) == (7 if tail else None)
    assert len(requests) == 1
    assert requests[0][1].get("stream_options") == ({"include_usage": True} if provider in {"openai", "dashscope", "kimi"} else None)


@pytest.mark.asyncio
@pytest.mark.parametrize("stream", [True, False])
async def test_stateless_replay_is_ordered_and_bound_to_the_original_endpoint(stream):
    payload = response(tools=True)
    payload["output"] = [
        {"type": "reasoning", "id": "unavailable", "summary": []},
        {**response()["output"][1], "phase": "commentary"},
        *payload["output"],
        {"type": "reasoning", "id": "rs_2", "summary": [], "encrypted_content": "second"},
        {**payload["output"][1], "id": "fc_2", "call_id": "call_2"},
    ]
    requests = []
    if stream:
        first, second = events(tools=True, terminal=None)
        payload = [next(events()), first, second,
                   {**first, "output_index": 5, "item": {**first["item"], "id": "fc_2", "call_id": "call_2"}},
                   {**second, "output_index": 5, "item_id": "fc_2"}, {"type": "response.completed", "response": payload}]
    async with client_for([payload, response(), response()], requests) as client:
        bridge = bridge_for(client)
        params = ("sys", [{"role": "user", "content": "hello"}], tool_catalog("lookup"))
        if stream:
            result = (await bridge.chat_with_tools_stream(*params)).provider_response
        else:
            result = await bridge.chat_with_tools(*params)
        assert "opaque" not in str(result.metadata)
        messages = [*params[1], result.assistant_message, *[
            {"role": "tool", "tool_call_id": call.id, "content": "done"} for call in result.tool_calls
        ]]
        await bridge.chat_response("sys", messages)
        client.base_url = "https://other.invalid/v1/"
        await bridge.chat_response("sys", messages)
    items = requests[1][1]["input"]
    assert items[2] == {"role": "assistant", "phase": "commentary", "content": "hello"}
    assert [x.get("encrypted_content") or x.get("call_id") for x in items[3:]] == [
        "opaque", "call_1", "second", "call_2", "call_1", "call_2",
    ]
    assert "unavailable" not in str(items)
    assert all(x.get("type") != "reasoning" for x in requests[2][1]["input"])
    assert [x.get("call_id") for x in requests[2][1]["input"] if x.get("call_id")] == [
        "call_1", "call_2", "call_1", "call_2",
    ]


@pytest.mark.asyncio
async def test_streamed_final_answer_reuses_normalized_provider_counts():
    journal = AgentRunJournal(run_id="r", turn_id="t", session_id="s", user_id="u")
    captured = []

    async def record(event):
        captured.append(event)

    async with client_for([list(events())], []) as client, stream_scope(record):
        runner = FunctionCallingOrchestrator(llm_adapter=bridge_for(client).llm, tool_registry=ToolRegistry())
        result = await runner._call_llm_without_tools(
            system_prompt="system", messages=[{"role": "user", "content": "hello"}],
            decision=ModelDecision(journal=journal, step_index=1, instruction_version=1, reason="final"),
        )

    usage, = [event.usage for event in captured if event.kind == "usage"]
    trace = result["llm_trace"]
    attempt, = journal.events
    assert trace["usage_available"] is attempt.payload["usage_available"] is True
    assert trace["input_tokens"] == attempt.payload["input_tokens"] == usage["prompt_tokens"] == 10
    assert trace["output_tokens"] == attempt.payload["output_tokens"] == usage["completion_tokens"] == 7
    assert trace["reasoning_tokens"] == attempt.payload["reasoning_tokens"] == usage["reasoning_tokens"] == 2
    assert trace["cache_read_tokens"] == usage["cache_read_tokens"] == 5


@pytest.mark.asyncio
@pytest.mark.parametrize("tools", [False, True])
@pytest.mark.parametrize("stream", [False, True])
async def test_span_depth_matches_sent_effort(monkeypatch, stream, tools):
    from unittest.mock import AsyncMock

    from magi.runtime_trace.writer import RuntimeTraceWriter

    bus = SimpleNamespace(publish=AsyncMock())
    monkeypatch.setattr("magi.events.tracing.resolve_event_bus", lambda: bus)
    requests = []
    payload = list(events(tools=tools)) if stream else response(tools=tools)
    async with client_for([payload], requests) as client:
        bridge = bridge_for(client)
        params = dict(
            system_prompt="sys", messages=[{"role": "user", "content": "hello"}],
            thinking_depth=ThinkingDepth.NONE,
            event_context={"thinking_depth": "max", "thinking_enabled": False},
        )
        if tools:
            invoke = bridge.chat_with_tools_stream if stream else bridge.chat_with_tools
            await invoke(**params, tools=tool_catalog("write"))
        elif stream:
            assert [event async for event in bridge.chat_response_stream(**params)]
        else:
            await bridge.chat_response(**params)
    bus.publish.assert_awaited_once()
    payload = bus.publish.await_args.args[0].data
    store = AsyncMock()
    await RuntimeTraceWriter(store).project_span_completed(payload)
    row = store.upsert_llm_call.await_args.args[0]
    assert row.thinking_depth == requests[0][1]["reasoning"]["effort"] == "low"
    assert row.thinking_enabled
    assert row.response_preview == ("Requested tools: lookup" if tools else "hello")
    assert row.response_preview == store.upsert_span.await_args.args[0].output_preview


@pytest.mark.asyncio
@pytest.mark.parametrize("provider,model", [("dashscope", "qwen4-35b-a3b"), ("kimi", "kimi-k3.2-flash")])
@pytest.mark.parametrize("kind", ["text", "tools", "length"])
async def test_usage_tail_reaches_exactly_one_billing_event(monkeypatch, provider, model, kind):
    from magi.llm.output_limit import OutputLimitReached

    sent, records = [], []
    header = {"type": "message", "id": "test", "object": "chat.completion.chunk", "created": 1, "model": model}
    details = {"cached_tokens": 300}
    if provider == "kimi":
        details.update(cache_write_tokens=400, cache_write_tokens_details={"ttl_1h_tokens": 100, "ttl_5m_tokens": 300})
    else:
        details.update(cache_creation_input_tokens=400, cache_creation={"ephemeral_1h_input_tokens": 100})
    finish = "length" if kind == "length" else "stop"
    chunks = [
        {**header, "choices": [{"index": 0, "delta": {"content": "hi"}, "finish_reason": finish}], "usage": None},
        {**header, "choices": [], "usage": {
            "prompt_tokens": 1000, "completion_tokens": 23, "total_tokens": 1023,
            "prompt_tokens_details": details, "completion_tokens_details": {"reasoning_tokens": 20},
        }},
    ]

    async def record(**kwargs):
        records.append(kwargs)

    async with client_for([chunks], sent) as client:
        bridge = bridge_for(client, model)
        bridge.llm._provider = provider
        monkeypatch.setattr(bridge._operations, "_emit_usage_event", record)
        messages = [{"role": "user", "content": "hi"}]
        if kind == "tools":
            await bridge.chat_with_tools_stream("test", messages, tool_catalog("lookup"))
        elif kind == "length":
            with pytest.raises(OutputLimitReached):
                _ = [e async for e in bridge.chat_response_stream("test", messages)]
        else:
            events = [e async for e in bridge.chat_response_stream("test", messages)]
            assert [e.usage["total_tokens"] for e in events if e.kind == "usage"] == [1023]

    assert sent[0][1]["stream_options"] == {"include_usage": True}
    span, = records
    assert span["success"] is (kind != "length")
    usage = span["usage"]
    assert usage.cache_fields_seen and usage.cache_read_tokens == 300
    assert usage.cache_write_tokens == 400 and usage.cache_write_1h_tokens == 100
    assert (usage.prompt_tokens, usage.completion_tokens, usage.reasoning_tokens) == (1000, 23, 20)
    assert usage.total_tokens == 1023


@pytest.mark.asyncio
@pytest.mark.parametrize("cached,seen", [(None, False), (0, True)])
async def test_responses_distinguishes_absent_cache_details_from_an_explicit_zero(cached, seen):
    payload = response()
    payload["usage"]["input_tokens_details"] = {} if cached is None else {"cached_tokens": cached}
    async with client_for([payload], []) as client:
        result = await bridge_for(client).chat_response("test", [{"role": "user", "content": "hi"}])
    assert result.usage.cache_fields_seen is seen


@pytest.mark.parametrize("stream", [False, True])
async def test_native_schema_uses_responses_format(stream):
    schema = {"type": "object", "properties": {"score": {"type": "integer"}},
              "required": ["score"], "additionalProperties": False}
    chunks = list(events())
    chunks[0]["delta"] = '{"score":42}'
    terminal = chunks[-1]["response"]
    terminal["output"][-1]["content"][0]["text"] = chunks[0]["delta"]
    sent = []
    async with client_for([chunks if stream else terminal], sent) as client:
        bridge = bridge_for(client, "gpt-6.3-astra")
        args = dict(system_prompt="eval", messages=[{"role": "user", "content": "go"}], json_schema=schema)
        if stream:
            output = [event async for event in bridge.chat_response_stream(**args)]
            assert output[-1].kind == "done"
        else:
            assert (await bridge.chat_response(**args)).content == chunks[0]["delta"]
    (path, body), = sent
    assert path.endswith("/responses")
    assert body["text"]["format"] == {"type": "json_schema", "schema": schema, "name": "result", "strict": True}
    assert "response_format" not in body
