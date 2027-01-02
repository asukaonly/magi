"""Exercise chat preferences through the provider boundary with real SDK serialization."""

import json

import httpx
import pytest
from openai import AsyncOpenAI

from _shared.tool_catalog import tool_catalog
from magi.agent.execution.reasoning import ReasoningPolicy, ReasoningPreference
from magi.config.models import ThinkingDepth
from magi.llm.openai import OpenAIAdapter
from magi.llm.provider_bridge import LLMProviderBridge


def _bridge(client: AsyncOpenAI, provider: str, model: str) -> LLMProviderBridge:
    adapter = OpenAIAdapter.__new__(OpenAIAdapter)
    adapter._client = client
    adapter._provider = provider
    adapter._model = model
    adapter._provider_instance_id = None
    adapter._provider_plan = None
    adapter._base_url = str(client.base_url)
    return LLMProviderBridge(adapter)


def _read(call_id: str) -> list[dict]:
    return [
        {
            "role": "assistant", "content": "",
            "tool_calls": [{
                "id": call_id, "type": "function",
                "function": {"name": "memory_query", "arguments": '{"query":"plans"}'},
            }],
        },
        {"role": "tool", "tool_call_id": call_id, "content": "No results"},
    ]


@pytest.mark.parametrize("stream", [True, False])
@pytest.mark.parametrize("preference", list(ReasoningPreference))
async def test_host_read_followup_uses_provider_tool_protocol(preference, stream):
    sent = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        answer = {"role": "assistant", "content": "OK"}
        choice = {"index": 0, "finish_reason": "stop", "delta" if stream else "message": answer}
        body = {"id": "test", "model": "deepseek-v4-pro", "created": 1, "choices": [choice]}
        if stream:
            return httpx.Response(
                200, text=f"data: {json.dumps(body)}\n\ndata: [DONE]\n\n",
                headers={"content-type": "text/event-stream"},
            )
        return httpx.Response(200, json=body)

    messages = [{"role": "user", "content": "Check my plans"}, *_read("host"), *_read("model")]
    messages[-2]["reasoning_content"] = "opaque"
    depth = ReasoningPolicy.from_preference(preference).initial_depth
    async with AsyncOpenAI(
        api_key="test", http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    ) as client:
        bridge = _bridge(client, "deepseek", "deepseek-v4-pro")
        call = bridge.chat_with_tools_stream if stream else bridge.chat_with_tools
        await call("sys", messages, tools=tool_catalog("memory_query"), thinking_depth=depth)
        effective = bridge.resolve_effective_reasoning_depth(depth)

    request, = sent
    host, result, model, _ = request["messages"][-4:]
    assert "reasoning_content" not in messages[1]
    assert "reasoning_content" not in result
    assert model["reasoning_content"] == "opaque"
    if preference is ReasoningPreference.FAST:
        assert effective is ThinkingDepth.NONE
        assert request["thinking"] == {"type": "disabled"}
        assert "reasoning_content" not in host
    else:
        expected = ThinkingDepth.LOW if preference is ReasoningPreference.AUTO else ThinkingDepth.HIGH
        assert effective is expected
        assert request["thinking"] == {"type": "enabled"}
        assert request["reasoning_effort"] == expected.value
        assert host["reasoning_content"] == ""


@pytest.mark.parametrize("preference,expected", [
    (ReasoningPreference.FAST, ThinkingDepth.LOW),
    (ReasoningPreference.AUTO, ThinkingDepth.LOW),
    (ReasoningPreference.DEEP, ThinkingDepth.MEDIUM),
])
async def test_sol_keeps_its_own_preference_mapping(preference, expected):
    async with AsyncOpenAI(api_key="test") as client:
        bridge = _bridge(client, "openai", "gpt-6.2-sol")
        depth = ReasoningPolicy.from_preference(preference).initial_depth
        assert bridge.resolve_effective_reasoning_depth(depth) is expected
        options = bridge._operations._apply_provider_options({"messages": _read("host")}, depth)
        assert "reasoning_content" not in options["messages"][0]
