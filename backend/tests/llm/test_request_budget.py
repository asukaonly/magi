"""Check interactive model deadlines through the bridge and both SDKs."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from anthropic import APITimeoutError as AnthropicTimeout
from openai import APITimeoutError as OpenAITimeout

from _shared.tool_catalog import tool_catalog
from magi.llm import AnthropicAdapter, LLMConcurrencyLimiter, LLMProviderBridge, OpenAIAdapter
from magi.llm.request_budget import ModelWaitExpired, current_model_budget, interactive_model_budget


@pytest.mark.parametrize("provider", ["openai", "anthropic"])
async def test_each_admission_sends_a_single_request(provider: str, monkeypatch) -> None:
    requests = []

    async def fail(self, request: httpx.Request) -> httpx.Response:
        requests.append(request)
        raise httpx.ReadTimeout("Test timeout", request=request)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", fail)
    factory, error = (
        (OpenAIAdapter, OpenAITimeout) if provider == "openai" else (AnthropicAdapter, AnthropicTimeout)
    )
    adapter = factory(api_key="test", model="test-model", base_url="https://test.invalid")
    async with adapter._client:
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
            assert len(requests) == 2
        assert current_model_budget() is None
        with pytest.raises(error):
            await bridge.chat("system", messages, max_tokens=16)
        assert len(requests) == 3
        assert budget.trace()["attempts"] == 1


def _bridge() -> LLMProviderBridge:
    adapter = SimpleNamespace(
        provider_name="custom",
        model_name="test-model",
        base_url="https://test.invalid",
        chat=AsyncMock(return_value="ok"),
    )
    return LLMProviderBridge(adapter, LLMConcurrencyLimiter())


async def _wait_until_queued(limiter: LLMConcurrencyLimiter, key: str) -> None:
    while limiter.get_stats(key).waiting != 1:
        await asyncio.sleep(0)


async def test_queue_expiry_skips_provider_and_later_calls_without_billing() -> None:
    bridge = _bridge()
    limiter = bridge._concurrency_limiter
    key = bridge._operations._build_concurrency_key("chat")
    bridge._operations._chat_limiter_options = lambda key: {"limit": 1}
    bridge._operations._emit_usage_event = AsyncMock()
    async with limiter.limit(key, limit=1):
        with interactive_model_budget(seconds=1) as budget:
            first = asyncio.create_task(bridge.chat("system", [], timeout_seconds=1))
            await asyncio.wait_for(_wait_until_queued(limiter, key), timeout=1)
            with pytest.raises(ModelWaitExpired):
                await first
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
    bridge._operations._chat_limiter_options = lambda key: {"limit": 1}
    guard = AsyncMock()
    with interactive_model_budget(seconds=2) as budget:
        async with limiter.limit(key, limit=1):
            call = asyncio.create_task(
                bridge.chat("system", [], timeout_seconds=0.05, before_dispatch=guard)
            )
            await asyncio.wait_for(_wait_until_queued(limiter, key), timeout=1)
            await asyncio.sleep(0.08)
            guard.assert_not_awaited()
        assert await call == "ok"
        guard.assert_awaited_once()
        assert bridge.llm.chat.await_args.kwargs["timeout"] == 0.05
        assert not budget.trace()["degraded"]
        assert budget.trace()["queue_ms"] > 50


async def test_loopback_import_does_not_swamp_interactive_search() -> None:
    bridge = _bridge()
    bridge.llm.base_url = "http://127.0.0.1:11434/v1"
    entered = []
    started = asyncio.Event()
    release = asyncio.Event()

    async def handle(**kwargs) -> str:
        name = kwargs["messages"][-1]["content"]
        entered.append(name)
        if name == "history-1":
            started.set()
            await release.wait()
        return "ok"

    bridge.llm.chat.side_effect = handle

    async def submit(name: str, priority: str) -> str:
        return await bridge.chat("system", [{"role": "user", "content": name}], priority=priority)

    first = asyncio.create_task(submit("history-1", "low"))
    await asyncio.wait_for(started.wait(), 1)
    second = asyncio.create_task(submit("history-2", "low"))
    opening = asyncio.create_task(submit("opening", "medium"))
    with interactive_model_budget(seconds=2) as budget:
        intent = asyncio.create_task(submit("intent", "high"))
        await asyncio.sleep(0)
        assert entered == ["history-1"]
        release.set()
        await intent
        await submit("expansion", "high")
    await asyncio.wait_for(asyncio.gather(first, second, opening), 2)
    assert entered == ["history-1", "intent", "expansion", "opening", "history-2"]
    assert budget.trace()["attempts"] == 2
    assert not budget.trace()["degraded"]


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


@pytest.mark.parametrize("factory", [OpenAIAdapter, AnthropicAdapter])
@pytest.mark.parametrize("kind", ["chat", "tools", "text_stream", "tool_stream"])
async def test_active_deadline_bounds_transport_after_admission_without_extending_defaults(
    monkeypatch, factory, kind,
):
    from magi_plugin_sdk.deadline import Deadline

    timeouts = []

    async def reject(self, request):
        timeouts.append(request.extensions["timeout"]["read"])
        return httpx.Response(400, json={"error": {"message": "test"}})

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", reject)
    adapter = factory(api_key="test", model="test-model", base_url="https://test.invalid", timeout=13)

    async def before_dispatch():
        await asyncio.sleep(0.01)

    bridge = LLMProviderBridge(adapter, before_dispatch=before_dispatch)
    messages = [{"role": "user", "content": "test"}]

    async def invoke(timeout):
        with pytest.raises(Exception) as caught:
            if kind == "chat":
                await bridge.chat_response("system", messages, timeout_seconds=timeout)
            elif kind == "tools":
                await bridge.chat_with_tools("system", messages, tool_catalog("lookup"), timeout_seconds=timeout)
            elif kind == "text_stream":
                async for _ in bridge.chat_response_stream("system", messages, timeout_seconds=timeout):
                    pass
            else:
                await bridge.chat_with_tools_stream("system", messages, tool_catalog("lookup"), timeout_seconds=timeout)
        assert getattr(caught.value, "status_code", None) == 400

    async with adapter._client:
        for outer, requested in [(1, 300), (300, None), (300, 4)]:
            await Deadline.after(outer, source="test").run(lambda: invoke(requested))
    assert 0 < timeouts[0] < 0.995
    assert timeouts[1:] == [13, 4]
