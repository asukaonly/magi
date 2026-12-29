"""Capture the provider SDK request after runtime selection and protocol conversion."""

import json
from typing import Any
from unittest.mock import patch

import httpx

from magi.agent.execution.function_calling.tools import build_tools_parameter
from magi.config.models import ThinkingDepth
from magi.llm.anthropic import AnthropicAdapter
from magi.llm.openai import OpenAIAdapter
from magi.llm.provider_bridge import LLMProviderBridge
from magi.tools.registry import ToolRegistry


async def provider_tools(
    registry: ToolRegistry, selected: list[str], *, provider: str = "anthropic",
) -> list[dict[str, Any]]:
    """Read native tool definitions from one real SDK request with an offline transport."""
    bodies = []
    anthropic = provider == "anthropic"
    adapter = (AnthropicAdapter if anthropic else OpenAIAdapter)(
        api_key="offline", model="claude-sonnet-4-6" if anthropic else "gpt-4.1",
        base_url="https://test.invalid",
    )

    async def respond(_transport, request):
        assert request.url.host == "test.invalid"
        bodies.append(json.loads(request.content))
        if anthropic:
            body = {
                "id": "msg-1", "type": "message", "role": "assistant", "model": adapter.model_name,
                "content": [{"type": "text", "text": "done"}], "stop_reason": "end_turn",
                "usage": {"input_tokens": 4, "output_tokens": 1},
            }
        else:
            body = {
                "id": "cmpl-1", "object": "chat.completion", "created": 1, "model": adapter.model_name,
                "choices": [{"index": 0, "finish_reason": "stop", "message": {
                    "role": "assistant", "content": "done",
                }}],
            }
        return httpx.Response(200, json=body, request=request)

    definitions = build_tools_parameter(registry, selected)
    async with adapter._client:
        with patch.object(httpx.AsyncHTTPTransport, "handle_async_request", respond):
            bridge = LLMProviderBridge(adapter)
            params = dict(
                system_prompt="Select a tool if needed.",
                messages=[{"role": "user", "content": "hello"}], thinking_depth=ThinkingDepth.NONE,
            )
            if definitions:
                result = await bridge.chat_with_tools(**params, tools=definitions)
            else:
                result = await bridge.chat_response(**params)
    assert len(bodies) == 1 and result.content == "done"
    return bodies[0].get("tools") or []
