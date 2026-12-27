"""Speculative foreground demand must use the provider's real concurrency bucket."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from magi.config.models import AppConfig, LLMConcurrencyOverrideSettings, LLMScenario
from magi.llm import LLMConcurrencyLimiter, LLMProviderBridge, ScenarioLLMPool
from magi.llm.foreground import background_delay, reserve_foreground


@pytest.fixture
def limiter(monkeypatch) -> LLMConcurrencyLimiter:
    limiter = LLMConcurrencyLimiter()
    monkeypatch.setattr("magi.llm.concurrency_limiter._DEFAULT_LLM_CONCURRENCY_LIMITER", limiter)
    return limiter


def _pool(monkeypatch, endpoint: str) -> ScenarioLLMPool:
    config = AppConfig(
        llm={
            "providers": {
                "instance": {
                    "provider_type": "custom",
                    "enabled": True,
                    "display_name": "Gateway",
                    "services": {"chat": {"base_url": endpoint}},
                }
            },
            "selections": {"core": {"provider_id": "instance", "model": "chat-model"}},
        }
    )

    class Adapter(SimpleNamespace):
        @property
        def provider_instance_id(self) -> str:
            return self._provider_instance_id

    def factory(**kwargs) -> Adapter:
        return Adapter(
            provider_name=kwargs["provider_type"],
            model_name=kwargs["model"],
            base_url=kwargs["base_url"],
            chat=AsyncMock(return_value="ok"),
        )

    pool = ScenarioLLMPool(config=config, adapter_factory=factory)
    monkeypatch.setattr("magi.llm.foreground.get_scenario_llm_pool", lambda: pool)
    monkeypatch.setattr("magi.llm.provider_bridge.options.get_config", lambda: config)
    return pool


async def test_scenario_fallback_defers_same_bucket_until_real_admission(
    monkeypatch,
    limiter: LLMConcurrencyLimiter,
) -> None:
    pool = _pool(monkeypatch, "http://127.0.0.1:1234/v1")
    core = LLMProviderBridge(pool.get(LLMScenario.CORE))
    auxiliary = LLMProviderBridge(pool.get(LLMScenario.AUXILIARY))
    assert core.llm is not auxiliary.llm
    key = "custom::instance::api::127.0.0.1:1234::chat-model::chat"
    ticket = reserve_foreground(LLMScenario.CORE, ttl_seconds=5)
    assert ticket.active
    assert 0 < background_delay(LLMScenario.AUXILIARY, pool=pool) <= 0.2
    assert limiter.get_stats(key).active == 0

    task = asyncio.create_task(auxiliary.chat("system", [], priority="low"))
    await asyncio.sleep(0)
    assert limiter.get_stats(key).waiting == 1
    auxiliary.llm.chat.assert_not_awaited()

    async def check_admission(**kwargs) -> str:
        assert not ticket.active
        assert background_delay(LLMScenario.AUXILIARY) > 0
        auxiliary.llm.chat.assert_not_awaited()
        return "ready"

    core.llm.chat.side_effect = check_admission
    assert await core.chat("system", []) == "ready"
    assert not ticket.renew(ttl_seconds=1)
    assert background_delay(LLMScenario.AUXILIARY) > 0
    assert await asyncio.wait_for(task, 2) == "ok"
    assert background_delay(LLMScenario.AUXILIARY) == 0
    assert limiter.get_stats(key).active == 0
    assert core.llm.chat.await_count == auxiliary.llm.chat.await_count == 1


@pytest.mark.parametrize(
    "endpoint,limit,expected",
    [
        ("https://service.invalid", None, False),
        ("https://service.invalid", 1, True),
        ("http://127.0.0.1:8080", 2, False),
        ("http://[::1]:1234", None, True),
    ],
)
async def test_reservations_follow_current_overrides_and_provider_identity(
    monkeypatch,
    limiter,
    endpoint,
    limit,
    expected,
) -> None:
    pool = _pool(monkeypatch, endpoint)
    adapter = pool.get(LLMScenario.CORE)
    key = LLMProviderBridge(adapter)._operations._build_concurrency_key("chat")
    if limit:
        pool._config.llm.model_runtime_overrides[key] = LLMConcurrencyOverrideSettings(
            max_concurrency=limit
        )
    ticket = reserve_foreground(LLMScenario.CORE, pool=pool, ttl_seconds=2)
    assert ticket.active is expected
    assert (background_delay(LLMScenario.AUXILIARY) > 0) is expected
    assert not reserve_foreground(LLMScenario.EMBEDDING, ttl_seconds=1).active
    assert not reserve_foreground(LLMScenario.IMAGE_GENERATION, ttl_seconds=1).active
    pool.get(LLMScenario.AUXILIARY)._provider_instance_id = "other-instance"
    assert background_delay(LLMScenario.AUXILIARY) == 0
    assert (background_delay(LLMScenario.CORE) > 0) is expected
    ticket.release()
    assert not ticket.active


async def test_idle_probe_does_not_resolve_adapters_and_missing_models_are_optional(
    monkeypatch,
    limiter,
) -> None:
    pool = Mock()
    assert background_delay(LLMScenario.AUXILIARY, pool=pool) == 0
    pool.get.assert_not_called()
    pool.get.side_effect = ValueError("Model not configured")
    ticket = reserve_foreground(LLMScenario.CORE, pool=pool, ttl_seconds=2)
    assert not ticket.active
    assert not ticket.renew(ttl_seconds=2)
    ticket.release()
    monkeypatch.setattr("magi.llm.foreground.get_scenario_llm_pool", Mock(side_effect=RuntimeError))
    assert not reserve_foreground(LLMScenario.CORE, ttl_seconds=2).active


async def test_consumption_and_release_do_not_cancel_a_later_ticket(limiter) -> None:
    first = limiter.reserve_foreground("shared", ttl_seconds=1)
    second = limiter.reserve_foreground("shared", ttl_seconds=1)
    async with limiter.limit("independent", priority="high"):
        assert first.active and second.active
    async with limiter.limit("shared", priority="high"):
        assert not first.active and second.active
        first.release()
        assert second.renew(ttl_seconds=2)
        assert not second.renew(ttl_seconds=2)
    second.release()
    second.release()
    assert not second.active


@pytest.mark.parametrize("withdraw", [True, False])
async def test_expiry_or_withdrawal_wakes_queued_background(monkeypatch, limiter, withdraw) -> None:
    monkeypatch.setattr("magi.llm.concurrency_limiter._MAX_RESERVATION_SECONDS", 0.05)
    ticket = limiter.reserve_foreground("model", ttl_seconds=15)
    task = asyncio.create_task(limiter.run_with_limit("model", AsyncMock(), priority="medium"))
    await asyncio.sleep(0)
    assert limiter.get_stats("model").waiting == 1
    if withdraw:
        ticket.release()
    await asyncio.wait_for(task, 1)
    assert not ticket.active
    assert not ticket.renew(ttl_seconds=5)
    assert limiter.get_stats("model").waiting == 0


async def test_repeated_empty_tickets_cannot_starve_preclaim_or_admission(
    monkeypatch, limiter
) -> None:
    monkeypatch.setattr("magi.llm.concurrency_limiter._MAX_ANTICIPATION_SECONDS", 0.05)
    first = limiter.reserve_foreground("model", ttl_seconds=5)
    assert limiter.background_delay("model") > 0
    await asyncio.sleep(0.06)
    second = limiter.reserve_foreground("model", ttl_seconds=5)
    first.release()
    assert limiter.background_delay("model") == 0
    assert second.active
    await asyncio.wait_for(limiter.run_with_limit("model", AsyncMock(), priority="low"), 1)
    assert second.active
    # A fresh backlog gets another bounded handoff, even without further queue signals.
    assert limiter.background_delay("model") > 0
    await asyncio.wait_for(limiter.run_with_limit("model", AsyncMock(), priority="low"), 1)
    second.release()


async def test_cancellation_and_override_refresh_preserve_waiters_and_privacy(
    monkeypatch,
    limiter,
) -> None:
    log = Mock()
    monkeypatch.setattr("magi.llm.concurrency_limiter.logger", log)
    key = "private-address"
    ticket = limiter.reserve_foreground(key, ttl_seconds=5, limit=1)
    first = asyncio.create_task(limiter.run_with_limit(key, AsyncMock(), priority="low", limit=1))
    second = asyncio.create_task(limiter.run_with_limit(key, AsyncMock(), priority="low", limit=1))
    await asyncio.sleep(0)
    first.cancel()
    with pytest.raises(asyncio.CancelledError):
        await first
    assert ticket.active and limiter.get_stats(key).waiting == 1
    async with limiter.limit(key, limit=2, priority="high"):
        await asyncio.wait_for(second, 1)
    assert not ticket.active
    assert [c.kwargs["admitted"] for c in log.info.call_args_list] == [False, True]
    assert all(c.kwargs["queue_ms"] >= 0 for c in log.info.call_args_list)
    assert key not in str(log.info.call_args_list)


async def test_reservation_cannot_preempt_an_admitted_background_operation(limiter) -> None:
    async with limiter.limit("local", priority="medium", limit=4, defer_background=True):
        ticket = limiter.reserve_foreground("local", ttl_seconds=2, limit=4, defer_background=True)
        high = asyncio.create_task(
            limiter.run_with_limit(
                "local", AsyncMock(), priority="high", limit=4, defer_background=True
            )
        )
        await asyncio.sleep(0)
        assert ticket.active
        assert limiter.get_stats("local").waiting == 1
    await asyncio.wait_for(high, 1)
    assert not ticket.active
