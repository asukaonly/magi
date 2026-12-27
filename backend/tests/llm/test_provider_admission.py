"""Provider telemetry must account for requests that reached the transport."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from magi.llm import LLMConcurrencyLimiter, LLMProviderBridge
from magi.llm.provider_bridge import ModelDispatchRejected


async def test_dispatch_rejection_suppresses_provider_diagnostics_and_usage(monkeypatch) -> None:
    adapter = SimpleNamespace(
        provider_name="custom",
        model_name="test-model",
        base_url="https://test.invalid",
        chat=AsyncMock(),
    )
    bridge = LLMProviderBridge(adapter, LLMConcurrencyLimiter())
    bridge._operations._emit_usage_event = AsyncMock()
    log_failure = Mock()
    monkeypatch.setattr("magi.llm.provider_bridge.log_provider_call_failure", log_failure)
    rejected = ModelDispatchRejected("Input withdrawn")
    guard = AsyncMock(side_effect=rejected)
    messages = [{"role": "user", "content": "withdrawn message"}]

    with pytest.raises(ModelDispatchRejected) as caught:
        await bridge.chat("system", messages, priority="low", before_dispatch=guard)

    assert caught.value is rejected
    guard.assert_awaited_once()
    bridge.llm.chat.assert_not_awaited()
    bridge._operations._emit_usage_event.assert_not_awaited()
    log_failure.assert_not_called()
    key = bridge._operations._build_concurrency_key("chat")
    assert bridge._concurrency_limiter.get_stats(key).active == 0

    bridge.llm.chat.side_effect = RuntimeError("Provider request failed")
    with pytest.raises(RuntimeError, match="Provider request failed"):
        await bridge.chat("system", messages, priority="low")
    bridge._operations._emit_usage_event.assert_awaited_once()
    log_failure.assert_called_once()
