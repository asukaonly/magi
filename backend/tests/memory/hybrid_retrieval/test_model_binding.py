"""The live retrieval service must follow the auxiliary pool across configuration changes."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from magi.bootstrap.context import RuntimeBootstrapContext
from magi.config.models import AppConfig, LLMConcurrencyOverrideSettings, LLMScenario
from magi.llm import LLMConcurrencyLimiter, LLMProviderBridge, ScenarioLLMPool
from magi.llm.concurrency_limiter import get_llm_concurrency_limiter
from magi.llm.foreground import reserve_foreground
from magi.memory.hybrid_retrieval import RetrievalQuery
from magi.memory.lifecycle import MemoryProcessingModule
from magi.memory.use_context import OWNER_PRIVATE, UseContext, bind_use

LOCAL = "http://127.0.0.1:1234/v1"
REMOTE = "https://old.invalid"
TOKEN = "sk-live-canary1234567890"
QUERY = RetrievalQuery(query=f"Which song did I play with {TOKEN}?", user_id="owner")


def _config(endpoint: str) -> AppConfig:
    return AppConfig(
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


@pytest.fixture
def context(monkeypatch) -> RuntimeBootstrapContext:
    def factory(**options) -> SimpleNamespace:
        return SimpleNamespace(
            provider_name=options["provider_type"],
            model_name=options["model"],
            base_url=options["base_url"],
            chat=AsyncMock(return_value="{}"),
        )

    context = RuntimeBootstrapContext()
    context.memory.unified_memory = SimpleNamespace(l1=None, l2=None, l3=None, l4=None, l2_pipeline=None)
    pool = ScenarioLLMPool(config=_config(REMOTE), adapter_factory=factory)
    context.llm.scenario_llm_pool = pool
    monkeypatch.setattr("magi.llm.concurrency_limiter._DEFAULT_LLM_CONCURRENCY_LIMITER", LLMConcurrencyLimiter())
    monkeypatch.setattr("magi.llm.provider_bridge.options.get_config", lambda: pool._config)
    monkeypatch.setattr("magi.memory.lifecycle.get_config", lambda: pool._config)
    monkeypatch.setattr("magi.memory.privacy_filter.get_loader", lambda: pool)
    return context


async def test_retrieval_uses_reserved_adapter_after_pool_refresh(context) -> None:
    await MemoryProcessingModule(context).init()
    service = context.memory.hybrid_retrieval_service
    pool = context.llm.scenario_llm_pool
    old = pool.get(LLMScenario.AUXILIARY)
    pool.refresh(_config(LOCAL))
    current = pool.get(LLMScenario.AUXILIARY)
    ticket = reserve_foreground(LLMScenario.AUXILIARY, pool=pool, ttl_seconds=5)
    assert ticket.active
    await service.query(QUERY)
    old.chat.assert_not_awaited()
    assert current.chat.await_count == 2  # Intent and standalone expansion share one recipient.
    assert all(TOKEN in call.kwargs["messages"][-1]["content"] for call in current.chat.await_args_list)
    assert not ticket.active


async def test_inflight_local_query_does_not_continue_on_new_cloud_adapter(context) -> None:
    pool = context.llm.scenario_llm_pool
    pool.refresh(_config(LOCAL))
    await MemoryProcessingModule(context).init()
    service = context.memory.hybrid_retrieval_service
    local = pool.get(LLMScenario.AUXILIARY)
    sent, release = asyncio.Event(), asyncio.Event()

    async def pending(**options) -> str:
        sent.set()
        await release.wait()
        return "{}"

    local.chat.side_effect = pending
    first = asyncio.create_task(service.query(QUERY))
    try:
        await asyncio.wait_for(sent.wait(), timeout=2)
        pool.refresh(_config(REMOTE))
        cloud = pool.get(LLMScenario.AUXILIARY)
        await service.query(QUERY)
    finally:
        release.set()
        await first
    local.chat.assert_awaited_once()
    assert TOKEN in str(local.chat.await_args)
    assert cloud.chat.await_count == 2
    assert TOKEN not in str(cloud.chat.await_args_list)


@pytest.mark.parametrize("change", ["refresh", "endpoint", "privacy", "revoke"])
async def test_recheck_after_provider_queue_before_sending(context, change, monkeypatch) -> None:
    await MemoryProcessingModule(context).init()
    service = context.memory.hybrid_retrieval_service
    pool = context.llm.scenario_llm_pool
    old = pool.get(LLMScenario.AUXILIARY)
    key = LLMProviderBridge(old)._operations._build_concurrency_key("chat")
    pool._config.llm.model_runtime_overrides[key] = LLMConcurrencyOverrideSettings(max_concurrency=1)
    limiter = get_llm_concurrency_limiter()
    delivery = AsyncMock(return_value=True)
    use = UseContext.capture(
        owner_id="owner", sender_ref="owner", persona_id=None, purpose="lookup",
        visibility_scope=OWNER_PRIVATE, verify_delivery=delivery,
    )

    queued = asyncio.Event()
    run_with_limit = limiter.run_with_limit

    async def observe_queue(*args, **kwargs):
        queued.set()
        return await run_with_limit(*args, **kwargs)

    monkeypatch.setattr(limiter, "run_with_limit", observe_queue)
    async with limiter.limit(key, limit=1):
        with bind_use(use):
            task = asyncio.create_task(service.query(QUERY))
        await asyncio.wait_for(queued.wait(), timeout=2)
        assert limiter.get_stats(key).waiting == 1
        if change == "refresh":
            pool.refresh(_config(REMOTE))  # Same URL, new provider instance.
        elif change == "endpoint":
            old.base_url = "https://other.invalid"
        elif change == "privacy":
            pool._config.agent.memory.privacy_filter.redact_cloud_egress = False
        else:
            delivery.return_value = False
    if change == "revoke":
        with pytest.raises(RuntimeError, match="authorization changed"):
            await task
    else:
        payload = await task
        assert payload.trace["intent_degraded_reason"] == "error"
    old.chat.assert_not_awaited()
    pool.get(LLMScenario.AUXILIARY).chat.assert_not_awaited()
    assert limiter.get_stats(key).active == 0


async def test_missing_recipient_keeps_local_paths_and_never_reuses_old_adapter(context) -> None:
    await MemoryProcessingModule(context).init()
    service = context.memory.hybrid_retrieval_service
    pool = context.llm.scenario_llm_pool
    old = pool.get(LLMScenario.AUXILIARY)
    pool.get = Mock(side_effect=ValueError("Missing model"))
    assert (await service.preview(QUERY)).trace["provisional"]
    context.memory.unified_memory.l1 = SimpleNamespace(query_events=AsyncMock(return_value=[]))
    await service.query(RetrievalQuery(query="", read_event_id="missing", user_id="owner"))
    pool.get.assert_not_called()
    context.memory.unified_memory.l1 = None
    assert (await service.query(QUERY)).trace["intent_degraded_reason"] == "error"
    old.chat.assert_not_awaited()


async def test_activation_still_validates_target_before_workers_start(context) -> None:
    pipeline = context.memory.unified_memory.l2_pipeline = AsyncMock()
    context.llm.scenario_llm_pool.get = Mock(side_effect=ValueError("Missing model"))
    with pytest.raises(ValueError, match="Missing model"):
        await MemoryProcessingModule(context).init()
    pipeline.start.assert_not_awaited()
    assert context.memory.hybrid_retrieval_service is None
