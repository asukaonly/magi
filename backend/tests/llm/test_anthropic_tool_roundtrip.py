"""Exercise the real Messages SDK serializer and SSE parser without a remote endpoint."""

from copy import deepcopy
import json
from types import SimpleNamespace

import anthropic
import httpx
import pytest

from magi_plugin_sdk.storage_models.chat_model_context import (
    ModelContextItemKind, infer_model_context_item_kind,
)
from magi.agent.execution.context_compactor import ContextCompactor
from magi.agent.execution.compaction_prompt import render_summary_transcript
from magi.agent.execution.function_calling.required_recall import personal_fact_call
from magi.agent.execution.function_calling.tools import build_tools_parameter
from magi.llm.anthropic import AnthropicAdapter
from magi.llm.provider_bridge import LLMProviderBridge
from magi.tools.builtin.current_time_tool import CurrentTimeTool
from magi.tools.builtin.memory_query_tool import MemoryQueryTool
from magi.tools.registry import ToolRegistry
from magi.utils.model_context_messages import build_working_context_message
from magi.utils.model_message_protocol import repair_model_message_protocol


MODEL = "claude-sonnet-4-5"


def _message(blocks, reason):
    return {
        "id": "msg_test", "model": MODEL, "role": "assistant", "type": "message",
        "content": blocks, "stop_reason": reason, "stop_sequence": None,
        "usage": {"input_tokens": 50, "output_tokens": 8},
    }


def _events(blocks):
    yield {"type": "message_start", "message": _message([], None)}
    for index, block in enumerate(blocks):
        start = dict(block)
        deltas = []
        if block["type"] == "text":
            start["text"] = ""
            deltas.append({"type": "text_delta", "text": block["text"]})
        elif block["type"] == "thinking":
            start.update(thinking="", signature="")
            deltas.extend([
                {"type": "thinking_delta", "thinking": block["thinking"]},
                {"type": "signature_delta", "signature": block["signature"]},
            ])
        elif block["type"] == "tool_use":
            start["input"] = {}
            deltas.append({"type": "input_json_delta", "partial_json": json.dumps(block["input"])})
        yield {"type": "content_block_start", "index": index, "content_block": start}
        for delta in deltas:
            yield {"type": "content_block_delta", "index": index, "delta": delta}
        yield {"type": "content_block_stop", "index": index}
    yield {"type": "message_delta", "delta": {"stop_reason": "tool_use"}, "usage": {"output_tokens": 24}}
    yield {"type": "message_stop"}


@pytest.mark.asyncio
@pytest.mark.parametrize("stream", [True, False])
async def test_native_blocks_survive_storage_compaction_and_parallel_results(stream):
    blocks = [
        {"type": "thinking", "thinking": "private-marker", "signature": "signed-marker"},
        {"type": "text", "text": "First"},
        {"type": "tool_use", "name": "current_time", "id": "a", "input": {}},
        {"type": "redacted_thinking", "data": "opaque-marker"},
        {"type": "text", "text": "Then"},
        {"type": "tool_use", "name": "current_time", "id": "b", "input": {"timezone": "UTC"}},
    ]
    captures = []

    def handle(request):
        assert request.url.path == "/v1/messages"
        body = json.loads(request.content)
        captures.append(body)
        assert request.extensions["timeout"]["read"] == (67 if len(captures) == 1 else 12)
        if len(captures) > 1:
            return httpx.Response(200, json=_message([{"type": "text", "text": "done"}], "end_turn"))
        if stream:
            data = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in _events(blocks))
            return httpx.Response(200, content=data, headers={"content-type": "text/event-stream"})
        return httpx.Response(200, json=_message(blocks, "tool_use"))

    registry = ToolRegistry()
    registry.register(CurrentTimeTool)
    registry.register(MemoryQueryTool)
    tools = build_tools_parameter(registry, ["memory_query", "current_time"])
    original = deepcopy(tools)
    adapter = AnthropicAdapter(api_key="offline", model=MODEL, base_url="https://offline.invalid")
    await adapter._client.close()
    adapter._client = anthropic.AsyncAnthropic(
        api_key="offline", base_url="https://offline.invalid", timeout=67, max_retries=0,
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handle), trust_env=False),
    )
    bridge = LLMProviderBridge(adapter)
    state = SimpleNamespace(
        verify_personal_fact=True, iteration=1, tool_evidence=[], selected_tool_names=["memory_query"],
        suppressed_tool_names=set(), model_capabilities=None,
    )
    host = personal_fact_call(SimpleNamespace(tool_registry=registry), state, "demo")
    previous = [
        {"role": "user", "content": "demo"}, host["assistant_message"],
        {"role": "tool", "tool_call_id": host["tool_calls"][0].id, "content": "evidence"},
    ]
    async with adapter._client:
        if stream:
            result = (await bridge.chat_with_tools_stream("system", previous, tools)).provider_response
        else:
            result = await bridge.chat_with_tools("system", previous, tools)
        assert tools == original
        wire = captures[0]
        assert all("function" not in tool and tool["input_schema"]["type"] == "object" for tool in wire["tools"])
        first = wire["messages"][1]["content"][0]
        assert first["type"] == "tool_use" and first["input"]["query"] == "demo"
        assert first["id"] == wire["messages"][2]["content"][0]["tool_use_id"]
        assert [call.id for call in result.tool_calls] == ["a", "b"]
        assert result.assistant_message["content"] == blocks
        assert infer_model_context_item_kind(result.assistant_message) is ModelContextItemKind.ASSISTANT_TOOL_CALL
        assert "marker" not in render_summary_transcript([result.assistant_message])
        group = [
            result.assistant_message,
            {"role": "tool", "tool_call_id": "b", "content": "two"},
            {"role": "tool", "tool_call_id": "a", "content": "one"},
        ]
        assert repair_model_message_protocol(group) == 0
        assert repair_model_message_protocol(group[:-1]) == 2
        history = [
            {"role": role, "content": f"Earlier exchange {i}. " * 200}
            for i in range(6) for role in ("user", "assistant")
        ]
        compacted = await ContextCompactor(context_window=8192).compact([*history, *previous, *group])
        assert compacted.compacted and compacted.messages[-3:] == group
        assert repair_model_message_protocol(compacted.messages) == 0
        await bridge.chat_with_tools("system", compacted.messages, tools, timeout_seconds=12)
        replay, answers = captures[1]["messages"][-2:]
        assert replay["content"] == blocks
        assert answers["role"] == "user"
        assert [block["tool_use_id"] for block in answers["content"]] == ["b", "a"]
        assert "cache_control" in answers["content"][-1]
        tail = [*group, {"role": "assistant", "content": "done"}, build_working_context_message("dynamic"),
                {"role": "user", "content": "next"}]
        await bridge.chat_with_tools("system", tail, tools, timeout_seconds=12)
        assert captures[2]["messages"][2]["content"][-1]["cache_control"] == {"type": "ephemeral"}
        assert "cache_control" not in str(captures[2]["messages"][3:])
        switched = bridge._operations._convert_messages_to_openai(group)
        assert [call["id"] for call in switched[0]["tool_calls"]] == ["a", "b"]
        assert "marker" not in str(switched)
        assert result.assistant_message["content"] == blocks
