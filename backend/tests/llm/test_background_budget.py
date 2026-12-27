"""Dispatch and accounting share the same purpose for each unattended request."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from magi.agent.execution.failures import execution_failure_code
from magi.llm import background_budget
from magi.llm.background_budget import (
    BackgroundBudgetExceededError,
    BackgroundLLMBudgetGuard,
    unattended_model_scope,
)
from magi.llm.provider_bridge import LLMProviderBridge
from magi.llm.provider_bridge.models import ProviderResponse
from magi.llm.usage_store import LLMUsageStore


@pytest.fixture
def ledger(tmp_path, ensure_db_schema, monkeypatch):
    path = tmp_path / "usage.db"
    ensure_db_schema("llm_usage", str(path))
    store = LLMUsageStore(path)
    guard = BackgroundLLMBudgetGuard(usage_store=store)
    monkeypatch.setattr(guard, "_configured_budget", lambda: 10)
    monkeypatch.setattr(background_budget, "_budget_guard", guard)
    return store, guard


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["plain", "stream", "tools", "tool_stream"])
async def test_all_transports_recheck_after_admission_without_inventing_provider_usage(ledger, mode, monkeypatch):
    store, guard = ledger
    await store.record_call({
        "request_id": "prior", "request_kind": "background:batch:function_calling:final_response",
        "usage_available": True, "total_tokens": 10,
    })
    auth = AsyncMock()
    bridge = LLMProviderBridge(SimpleNamespace(is_plugin_provider=True, model_name="test"), before_dispatch=auth)
    emit = AsyncMock()
    monkeypatch.setattr(type(bridge._operations), "_emit_usage_event", emit)
    args = dict(system_prompt="system", messages=[], event_context={"request_kind": "function_calling:chat_tools"})
    tools = [{"type": "function", "function": {"name": "lookup", "parameters": {"type": "object"}}}]
    with unattended_model_scope("scheduled"), pytest.raises(BackgroundBudgetExceededError) as blocked:
        if mode == "plain":
            await bridge.chat_response(**args)
        elif mode == "tools":
            await bridge.chat_with_tools(**args, tools=tools)
        elif mode == "stream":
            async for _ in bridge.chat_response_stream(**args):
                pytest.fail("Unexpected model response")
        else:
            await bridge.chat_with_tools_stream(**args, tools=tools)
    assert blocked.value.decision.request_kind == "background:scheduled:function_calling:chat_tools"
    assert execution_failure_code(blocked.value) == "daily_background_token_budget_exceeded"
    assert args["event_context"]["request_kind"] == "function_calling:chat_tools"
    assert (await guard.check("function_calling:chat_tools")).allowed
    auth.assert_not_awaited()
    emit.assert_not_awaited()


@pytest.mark.asyncio
async def test_accounted_origin_reaches_the_real_usage_event(ledger, monkeypatch):
    invoke = AsyncMock(return_value=ProviderResponse(content="ok"))
    bridge = LLMProviderBridge(SimpleNamespace(is_plugin_provider=True, model_name="test", invoke_response=invoke))
    emit = AsyncMock()
    monkeypatch.setattr(type(bridge._operations), "_emit_usage_event", emit)
    with unattended_model_scope("batch"), unattended_model_scope(None):
        await bridge.chat("system", [], event_context={"request_kind": "function_calling:final_response"})
    expected = "background:batch:function_calling:final_response"
    assert emit.await_args.kwargs["event_context"]["request_kind"] == expected
    assert invoke.await_args.kwargs["event_context"]["request_kind"] == expected


@pytest.mark.asyncio
async def test_unknown_success_is_not_free_and_does_not_affect_foreground(ledger):
    store, guard = ledger
    for kind, success in (("chat:response", True), ("memory:l2Xinteractive", True), ("memory:l3_failed", False)):
        await store.record_call({"request_id": kind, "request_kind": kind, "success": success})
    assert (await guard.check("personal_tasks:watch")).allowed
    await store.record_call({"request_id": "unmetered", "request_kind": "memory:l2_extract", "success": True})
    decision = await guard.check("personal_tasks:watch")
    assert not decision.allowed and decision.used_tokens is None and decision.reason == "background_usage_unknown"
    status = await guard.status()
    assert status["blocked"] and not status["usage_available"] and not status["exceeded"]
    assert (await guard.check("chat:response")).allowed
    assert (await guard.check("personal_tasks:watch", budget_override=0)).allowed
    assert (await guard.check("memory:l2_extract", now=decision.reset_at + 1)).allowed


@pytest.mark.asyncio
async def test_unavailable_usage_store_blocks_only_governed_work(ledger, monkeypatch):
    store, guard = ledger
    monkeypatch.setattr(store, "get_tokens_since", AsyncMock(side_effect=OSError("Busy ledger")))
    denied = await guard.check("background:batch:model")
    assert not denied.allowed and denied.used_tokens is None
    assert (await guard.check("memory:hybrid_retrieval_intent")).allowed
