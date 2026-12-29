"""Join auxiliary model work to the same durable scope as logical decisions."""

import asyncio
from contextlib import closing
import json
import sqlite3
from types import SimpleNamespace
from unittest.mock import AsyncMock

from openai import APIConnectionError
import httpx
import pytest

from magi.llm.embeddings import EmbeddingBatch
from magi.agent.budget_root import TaskBudgetRoot
from magi.agent.execution.model_attempt import ModelDecision
from magi.agent.execution.task_budget import (
    TaskBudgetExceeded, fresh_task_execution_budget_context, reserve_task_llm_calls,
    task_execution_budget_scope,
)
from magi.llm import OpenAIAdapter
from magi.llm.provider_bridge import LLMProviderBridge
from magi.runtime_trace import RuntimeTraceStore
from magi.runtime_trace.ids import model_span_id
from magi.runtime_trace.writer import RuntimeTraceWriter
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
    assert [s.data.span_id for s in spans[2:4]] == [
        model_span_id({"decision_id": decision.decision_id, "request_id": request_id})
        for request_id in ("request", "retry")
    ]
    assert spans[2].data.span_id != spans[3].data.span_id
    await subscriber._on_event(spans[-1])
    await subscriber.drain()
    reopened = LLMUsageStore(path)
    report = await reopened.get_task_usage(root_kind="chat", root_id="root")
    assert report is not None
    assert report.dispatches == 5 and report.auxiliary == 3
    assert report.observed_decisions == 1 and report.retries == 1
    assert report.unmetered == 2 and report.known_tokens == 45

    traces = RuntimeTraceStore(db_path=str(path.with_name("runtime_trace.db")))
    await traces.initialize()
    try:
        writer = RuntimeTraceWriter(traces)
        for span in spans:
            await writer.project_span_completed(span.data)
        with closing(sqlite3.connect(path)) as db:
            rows = db.execute("SELECT dispatch_id, prompt_tokens, completion_tokens FROM llm_usage").fetchall()
    finally:
        await traces.shutdown()
    counts = {dispatch: (prompt, completion) for dispatch, prompt, completion in rows}
    assert sorted(counts.values()) == [(0, 0)] * 2 + [(12, 3)] * 3
    traces = RuntimeTraceStore(db_path=str(path.with_name("runtime_trace.db")))
    await traces.initialize()
    try:
        for span in spans:
            attrs = span.data.attributes
            call = await traces.get_llm_call(span.data.span_id)
            assert call is not None
            assert (call.input_tokens, call.output_tokens) == counts[attrs["dispatch_id"]]
            assert not {"prompt_tokens", "completion_tokens"}.intersection(attrs)
    finally:
        await traces.shutdown()
    assert {row.branch_id for row in report.groups} == {"parent", "one", "two"}
    assert all(row.request_kind == "memory:hybrid_query_expansion"
               for row in report.groups if row.auxiliary)
    assert await reopened.get_task_usage(root_kind="background", root_id="root") is None


@pytest.mark.asyncio
async def test_background_actor_does_not_inherit_a_finished_admission():
    from magi.runtime_trace.work_attribution import mark_dispatch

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


@pytest.mark.asyncio
async def test_embedding_only_attributes_actual_admitted_requests(ledger, monkeypatch):
    from magi.memory.embedding.embedding_service import MemoryEmbeddingService

    path, bus, subscriber = ledger
    adapter = SimpleNamespace(
        provider_name="test", model_name="encoder", embedding_dimension=2,
        base_url="https://encoder.invalid",
        request_embeddings=AsyncMock(side_effect=[
            EmbeddingBatch([[0., 1.]], 7), EmbeddingBatch([[1., 0.]], 3), asyncio.CancelledError(),
        ]),
    )
    config = SimpleNamespace(agent=SimpleNamespace(memory=SimpleNamespace(embedding=SimpleNamespace(mode="remote"))))
    monkeypatch.setattr("magi.memory.embedding.embedding_service.get_config", lambda: config)
    service = MemoryEmbeddingService(SimpleNamespace(get=lambda _: adapter))
    async with task_execution_budget_scope(branch_id="search") as budget:
        assert await service.embed_text("omitted", authorize=lambda policy: False) is None
        assert await service.embed_texts([" "]) == [None]
        with monkeypatch.context() as scoped:
            scoped.setattr(service, "_run_with_embedding_concurrency_limit", AsyncMock(side_effect=TimeoutError))
            with pytest.raises(TimeoutError):
                await service.embed_text("expired in queue")
        assert not bus.publish.await_count
        assert await service.embed_text("question")
        assert (await service.embed_texts(["document"]))[0]
        with pytest.raises(asyncio.CancelledError):
            await service.embed_text("interrupted")
        assert budget.llm_calls == 0
    await subscriber.drain()
    report = await LLMUsageStore(path).get_task_usage(root_kind="local", root_id=budget.trace_id)
    assert report is not None
    assert len(report.groups) == 1 and report.groups[0].branch_id == "search"
    assert report.dispatches == report.auxiliary == bus.publish.await_count == 3
    assert report.unmetered == 1 and report.known_tokens == 10
    spans = [call.args[0].data.attributes for call in bus.publish.await_args_list]
    assert [s["input_tokens"] for s in spans] == [7, 3, 0]
    assert all("prompt_tokens" not in span and "completion_tokens" not in span for span in spans)


@pytest.mark.asyncio
async def test_media_dispatch_is_bound_before_publication_and_private_calls_stay_detached(ledger):
    from magi.runtime_trace.usage_tracing import publish_llm_usage_span
    from magi.runtime_trace.work_attribution import AuxiliaryDispatch
    from magi.utils.diagnostic_logging import usage_only_diagnostics

    path, bus, subscriber = ledger
    async with task_execution_budget_scope(branch_id="draw") as budget:
        first = AuxiliaryDispatch()
        second = AuxiliaryDispatch(attempt=2)
        with usage_only_diagnostics("private"):
            await publish_llm_usage_span(
                dispatch=AuxiliaryDispatch(), provider="test", request_kind="tts", model="voice", success=False,
                event_context={"session_id": "PRIVATE", "turn_id": "PRIVATE"}, error="PRIVATE",
            )
    assert "PRIVATE" not in str(bus.publish.await_args.args[0])
    async with task_execution_budget_scope(branch_id="different"):
        for dispatch in (first, second, second):
            await publish_llm_usage_span(
                dispatch=dispatch, provider="test", request_kind="image_generation", model="image",
                success=dispatch is second, usage_available=dispatch is second,
                image_count=int(dispatch is second), input_tokens=10 if dispatch is second else 0,
            )
    await subscriber.drain()
    report = await LLMUsageStore(path).get_task_usage(root_kind="local", root_id=budget.trace_id)
    assert report is not None
    assert report.dispatches == report.auxiliary == 2
    assert report.observed_decisions == 0 and report.retries == 1
    assert report.unmetered == 1 and report.known_tokens == 10
    spans = [call.args[0].data.attributes for call in bus.publish.await_args_list]
    assert [s["input_tokens"] for s in spans] == [0, 0, 10, 10]
    assert all("prompt_tokens" not in span and "completion_tokens" not in span for span in spans)
    assert {row.branch_id for row in report.groups} == {"draw"}


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["rejected", "missing", "zero", "order", "repeated", "partial", "width"])
async def test_embedding_authorization_maps_to_one_remote_request(ledger, monkeypatch, case):
    from magi.memory.embedding.embedding_service import MemoryEmbeddingService

    path, bus, subscriber = ledger
    sent = []

    async def respond(self, request):
        assert request.url.host == "encoder.invalid"
        sent.append(json.loads(request.content))
        if case == "rejected":
            return httpx.Response(429, request=request, json={"error": {"message": "busy"}})
        indexes = {"repeated": [0, 0], "partial": [0]}.get(case, [1, 0])
        result = {"object": "list", "model": "encoder", "data": [
            {"object": "embedding", "index": i, "embedding": [float(i), 1.0] if case != "width" else [1.0]}
            for i in indexes
        ]}
        if case != "missing":
            tokens = 0 if case == "zero" else 5
            result["usage"] = {"prompt_tokens": tokens, "total_tokens": tokens}
        return httpx.Response(200, request=request, json=result)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", respond)
    adapter = OpenAIAdapter(api_key="offline", base_url="https://encoder.invalid", model="encoder", embedding_dimension=2)
    settings = SimpleNamespace(embedding=SimpleNamespace(mode="remote"))
    config = SimpleNamespace(agent=SimpleNamespace(memory=settings))
    monkeypatch.setattr("magi.memory.embedding.embedding_service.get_config", lambda: config)
    service = MemoryEmbeddingService(SimpleNamespace(get=lambda _: adapter))
    presented = []

    async def authorize(positions):
        presented.append(list(positions))
        return [0, 2]

    async with adapter._client, task_execution_budget_scope(branch_id="index") as budget:
        recipient = service.recipient(remote_storage=False)
        results = await service.embed_for_recipient(["first", "private", "last"], recipient, authorize=authorize)
        assert budget.llm_calls == 0
    await subscriber.drain()
    assert presented == [[0, 1, 2]]
    assert [payload["input"] for payload in sent] == [["first", "last"]]
    assert sent[0]["dimensions"] == 2
    assert bus.publish.await_count == 1
    report = await LLMUsageStore(path).get_task_usage(root_kind="local", root_id=budget.trace_id)
    assert report is not None and report.dispatches == report.auxiliary == 1
    assert report.unmetered == int(case in {"missing", "rejected"})
    assert report.known_tokens == (0 if case in {"missing", "rejected", "zero"} else 5)
    expected = [None, None, None] if case in {"rejected", "partial", "repeated", "width"} else [
        [0.0, 1.0], None, [1.0, 1.0],
    ]
    assert [r.vector if r else None for r in results] == expected
    assert bus.publish.await_args.args[0].data.status == ("ok" if expected[0] else "error")
    assert adapter.embedding_dimension == 2
