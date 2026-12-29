"""Join auxiliary model work to the same durable scope as logical decisions."""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

from openai import APIConnectionError
import httpx
import pytest

from magi.agent.budget_root import TaskBudgetRoot
from magi.agent.execution.model_attempt import ModelDecision
from magi.agent.execution.task_budget import (
    TaskBudgetExceeded, fresh_task_execution_budget_context, reserve_task_llm_calls,
    task_execution_budget_scope,
)
from magi.llm import OpenAIAdapter
from magi.llm.provider_bridge import LLMProviderBridge
from magi.llm.request_budget import ModelWaitExpired, interactive_model_budget
from magi.llm.subscribers.llm_usage_subscriber import LLMUsageSubscriber
from magi.llm.usage_store import LLMUsageStore
from magi.memory.hybrid_retrieval.model_binding import RetrievalModel
from magi.memory.hybrid_retrieval.query_expander import QueryExpander


@pytest.fixture
def ledger(monkeypatch, tmp_path, ensure_db_schema):
    path = tmp_path / "llm_usage.db"
    ensure_db_schema("llm_usage", str(path))
    store = LLMUsageStore(path)
    bus = SimpleNamespace(publish=AsyncMock())
    subscriber = LLMUsageSubscriber(event_bus=bus, llm_usage_store=store)
    bus.publish.side_effect = subscriber._on_event
    monkeypatch.setattr("magi.runtime_trace.span_publisher.resolve_event_bus", lambda fallback: bus)
    return path, bus, subscriber


@pytest.mark.asyncio
async def test_real_query_expansion_and_retries_have_one_billable_identity_per_dispatch(ledger, monkeypatch):
    path, bus, subscriber = ledger
    sends = []

    async def respond(self, request):
        assert request.url.host == "test.invalid"
        sends.append(request.url.path)
        body = {
            "id": "synthetic", "object": "chat.completion", "created": 1, "model": "test-model",
            "choices": [{"index": 0, "finish_reason": "stop", "message": {
                "role": "assistant", "content": json.dumps({"queries": ["ferry schedule"]}),
            }}],
        }
        if len(sends) == 3:
            raise httpx.ConnectError("interrupted", request=request)
        if len(sends) != 2:
            body["usage"] = {"prompt_tokens": 12, "completion_tokens": 3, "total_tokens": 15}
        return httpx.Response(200, request=request, json=body)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", respond)
    adapter = OpenAIAdapter(api_key="offline", model="test-model", base_url="https://test.invalid")
    model = RetrievalModel(lambda: adapter)
    bridge = LLMProviderBridge(adapter)
    store = SimpleNamespace(
        ensure_task_execution_budget=AsyncMock(return_value=(1, 0, 8, 0)),
        reserve_task_execution_budget=AsyncMock(side_effect=[(True, 1, 1, 8, 0), (False, 1, 1, 8, 0)]),
    )

    async def query(name):
        async with task_execution_budget_scope(branch_id=name):
            with model.bind(), interactive_model_budget(seconds=5):
                answer = await QueryExpander(model).expand("When did the ferry leave?")
                assert answer.queries == ("ferry schedule",)

    async with adapter._client, task_execution_budget_scope(
        max_llm_calls=1, root=TaskBudgetRoot("chat", "root"), branch_id="parent", store=store,
    ) as budget:
        await asyncio.gather(query("one"), query("two"))
        assert budget.llm_calls == 0
        await reserve_task_llm_calls()
        with pytest.raises(TaskBudgetExceeded):
            await reserve_task_llm_calls()
        decision = ModelDecision(None, 0, 1, "chat")
        with pytest.raises(APIConnectionError):
            async with decision.attempt(request_id="request", number=1) as labels:
                await bridge.chat_response("", [], event_context=labels)
        async with decision.attempt(request_id="retry", number=2, retry_reason="connection") as labels:
            await bridge.chat_response("", [], event_context=labels)
        await query("one")
        with interactive_model_budget(seconds=0), pytest.raises(ModelWaitExpired):
            await bridge.chat_response("", [], event_context={"dispatch_id": "stale"})
        assert budget.llm_calls == 1
    assert len(sends) == bus.publish.await_count == 5
    spans = [call.args[0] for call in bus.publish.await_args_list]
    assert len({span.data.attributes["dispatch_id"] for span in spans}) == 5
    await subscriber.drain()
    await subscriber._on_event(spans[-1])
    await subscriber.drain()
    reopened = LLMUsageStore(path)
    report = await reopened.get_task_usage(root_kind="chat", root_id="root")
    assert report["dispatches"] == 5 and report["auxiliary"] == 3
    assert report["observed_decisions"] == 1 and report["retries"] == 1
    assert report["unmetered"] == 2 and report["known_tokens"] == 45
    assert {row["branch_id"] for row in report["groups"]} == {"parent", "one", "two"}
    assert all(row["request_kind"] == "memory:hybrid_query_expansion"
               for row in report["groups"] if row["auxiliary"])
    assert not (await reopened.get_task_usage(root_kind="background", root_id="root"))["dispatches"]


@pytest.mark.asyncio
async def test_background_actor_does_not_inherit_a_finished_admission():
    from magi.llm.work_attribution import mark_dispatch

    ready = asyncio.Event()

    async def later():
        await ready.wait()
        fields = {}
        mark_dispatch(fields)
        return fields

    async with task_execution_budget_scope(branch_id="parent"):
        task = asyncio.create_task(later())
        with fresh_task_execution_budget_context():
            fields = {}
            mark_dispatch(fields)
            assert set(fields) == {"dispatch_id"}
        mark_dispatch(fields)
        assert fields["branch_id"] == "parent"
    ready.set()
    assert set(await task) == {"dispatch_id"}
