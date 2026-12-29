"""One usage and reasoning contract for every model decision."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from magi.agent.execution.function_calling import FunctionCallingOrchestrator
from magi.config.models import ThinkingDepth
from magi.llm.openai import OpenAIAdapter
from magi.llm.provider_bridge import ProviderResponse, ProviderUsage, ToolStreamResult
from magi.llm.streaming_events import LLMStreamEvent, stream_scope


@pytest.mark.asyncio
@pytest.mark.parametrize("streaming", [False, True])
@pytest.mark.parametrize("tools", [False, True])
@pytest.mark.parametrize("available", [False, True])
async def test_decision_projects_only_normalized_usage_and_effective_depth(
    monkeypatch, streaming: bool, tools: bool, available: bool,
) -> None:
    adapter = OpenAIAdapter(api_key="fake", model="gpt-6.1-sol")
    host = FunctionCallingOrchestrator(SimpleNamespace(), llm_adapter=adapter)
    usage = ProviderUsage(prompt_tokens=20, completion_tokens=5, total_tokens=25,
                          cache_read_tokens=7, reasoning_tokens=2) if available else None
    response = ProviderResponse(content="Ready", usage=usage, metadata={
        "trace_metrics": {"input_tokens": 1000, "provider": "wrong", "model": "wrong"},
    })

    async def events(**kwargs):
        yield LLMStreamEvent(kind="text_delta", text="Ready")
        if usage is not None:
            yield LLMStreamEvent(kind="usage", usage=usage.stream_counts())
        yield LLMStreamEvent(kind="done")

    bridge = host.provider_bridge
    monkeypatch.setattr(bridge, "chat_response", AsyncMock(return_value=response))
    monkeypatch.setattr(bridge, "chat_with_tools", AsyncMock(return_value=response))
    monkeypatch.setattr(bridge, "chat_response_stream", events)
    monkeypatch.setattr(bridge, "chat_with_tools_stream", AsyncMock(
        return_value=ToolStreamResult(provider_response=response, text_chunks_emitted=1),
    ))
    record = Mock()
    monkeypatch.setattr(host._context_compactor, "record_input_tokens", record)
    request = dict(system_prompt="sys", messages=[{"role": "user", "content": "hi"}],
                   thinking_depth=ThinkingDepth.NONE)
    async with stream_scope(AsyncMock() if streaming else None):
        if tools:
            result = await host._call_llm_with_tools(**request, tools=[])
        else:
            result = await host._call_llm_without_tools(**request)

    assert result["content"] == "Ready"
    trace = result["llm_trace"]
    assert trace["provider"] == "openai" and trace["model"] == "gpt-6.1-sol"
    assert trace["thinking_depth"] == "low" and trace["thinking_enabled"] is True
    assert trace["usage_available"] is available
    assert trace["duration_ms"] >= 0
    if available:
        assert (trace["input_tokens"], trace["output_tokens"], trace["total_tokens"]) == (20, 5, 25)
        assert (trace["cache_read_tokens"], trace["reasoning_tokens"]) == (7, 2)
        record.assert_called_once_with(20)
    else:
        record.assert_not_called()
        assert "context_usage" not in result
