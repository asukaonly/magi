"""Check interactive model deadlines through the bridge and both SDKs."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from anthropic import APITimeoutError as AnthropicTimeout
from anthropic import AsyncAnthropic
from openai import APITimeoutError as OpenAITimeout
from openai import AsyncOpenAI

from magi.llm import AnthropicAdapter, LLMConcurrencyLimiter, LLMProviderBridge, OpenAIAdapter
from magi.llm.request_budget import ModelWaitExpired, current_model_budget, interactive_model_budget


@pytest.mark.parametrize("provider", ["openai", "anthropic"])
async def test_budget_disables_sdk_retries_only_for_interactive_calls(provider: str) -> None:
    requests = []

    async def fail(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        raise httpx.ReadTimeout("Test timeout", request=request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(fail)) as http:
        if provider == "openai":
            adapter = Mock(spec=OpenAIAdapter)
            adapter._client = AsyncOpenAI(api_key="test", http_client=http, max_retries=1)
            error = OpenAITimeout
        else:
            adapter = Mock(spec=AnthropicAdapter)
            adapter._client = AsyncAnthropic(api_key="test", http_client=http, max_retries=1)
            error = AnthropicTimeout
        adapter.provider_name = provider
        adapter.model_name = "test-model"
        adapter.model_context = None
        adapter.base_url = "https://test.invalid"
        adapter.provider_plan = None
        adapter.provider_instance_id = None
        bridge = LLMProviderBridge(adapter, LLMConcurrencyLimiter())
        messages = [{"role": "user", "content": "test"}]
        with interactive_model_budget(seconds=5) as budget:
            with pytest.raises(error):
                await bridge.chat("system", messages, max_tokens=16, timeout_seconds=30)
            assert len(requests) == 1
            assert 0 < requests[0].extensions["timeout"]["read"] <= 5
            assert budget.trace()["timeouts"] == 1
            assert budget.trace()["degraded"]
            assert not budget.trace()["exhausted"]
            with pytest.raises(error):
                await bridge.chat("system", messages, max_tokens=16, priority="low")
            assert len(requests) == 3
        assert current_model_budget() is None
        with pytest.raises(error):
            await bridge.chat("system", messages, max_tokens=16)
        assert len(requests) == 5
        assert budget.trace()["attempts"] == 1


def _bridge() -> LLMProviderBridge:
    adapter = SimpleNamespace(
        provider_name="custom",
        model_name="test-model",
        base_url="https://test.invalid",
        chat=AsyncMock(return_value="ok"),
    )
    return LLMProviderBridge(adapter, LLMConcurrencyLimiter())


async def test_queue_expiry_skips_provider_and_later_calls_without_billing() -> None:
    bridge = _bridge()
    limiter = bridge._concurrency_limiter
    key = bridge._operations._build_concurrency_key("chat")
    bridge._operations._resolve_chat_concurrency_limit = lambda: 1
    bridge._operations._emit_usage_event = AsyncMock()
    async with limiter.limit(key, limit=1):
        with interactive_model_budget(seconds=0.05) as budget:
            for _ in range(2):
                with pytest.raises(ModelWaitExpired):
                    await bridge.chat("system", [], timeout_seconds=1)
        assert limiter.get_stats(key).waiting == 0
    trace = budget.trace()
    assert trace["exhausted"] and trace["degraded"]
    assert trace["skipped"] == 2 and trace["attempts"] == 0
    assert trace["queue_ms"] > 0
    bridge.llm.chat.assert_not_awaited()
    bridge._operations._emit_usage_event.assert_not_awaited()


async def test_http_timeout_starts_after_admission_and_keeps_guard() -> None:
    bridge = _bridge()
    limiter = bridge._concurrency_limiter
    key = bridge._operations._build_concurrency_key("chat")
    bridge._operations._resolve_chat_concurrency_limit = lambda: 1
    guard = AsyncMock()
    with interactive_model_budget(seconds=2) as budget:
        async with limiter.limit(key, limit=1):
            call = asyncio.create_task(
                bridge.chat("system", [], timeout_seconds=0.05, before_dispatch=guard)
            )
            await asyncio.sleep(0.08)
            guard.assert_not_awaited()
        assert await call == "ok"
        guard.assert_awaited_once()
        assert bridge.llm.chat.await_args.kwargs["timeout"] == 0.05
        assert not budget.trace()["degraded"]
        assert budget.trace()["queue_ms"] > 50


async def test_deadline_cancels_unresponsive_adapter_and_releases_permit() -> None:
    bridge = _bridge()
    key = bridge._operations._build_concurrency_key("chat")
    started = asyncio.Event()

    async def block(**kwargs: object) -> str:
        started.set()
        await asyncio.Event().wait()
        return "unreachable"

    bridge.llm.chat.side_effect = block
    with interactive_model_budget(seconds=0.1) as budget:
        with pytest.raises(asyncio.TimeoutError):
            await bridge.chat("system", [])
    assert started.is_set()
    assert budget.trace()["timeouts"] == 1
    assert budget.trace()["exhausted"]
    assert bridge._concurrency_limiter.get_stats(key).active == 0


async def test_caller_cancellation_and_context_isolation() -> None:
    bridge = _bridge()
    started = asyncio.Event()
    released = asyncio.Event()

    async def check_context() -> None:
        await released.wait()
        assert current_model_budget() is None

    async def block(**kwargs: object) -> str:
        started.set()
        await released.wait()
        return "unreachable"

    bridge.llm.chat.side_effect = block
    with interactive_model_budget() as budget:
        detached = asyncio.create_task(check_context())
        task = asyncio.create_task(bridge.chat("system", []))
        await asyncio.wait_for(started.wait(), 1)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert not budget.trace()["degraded"]
    released.set()
    await detached
