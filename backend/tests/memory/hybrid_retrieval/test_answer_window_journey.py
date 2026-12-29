"""Public eval query with SQLite retrieval and a bounded, offline answer adapter."""

import httpx
import pytest
from fastapi import FastAPI
from types import SimpleNamespace

from magi.api.routers.memory import dependencies, memory_router
from magi.api.routes import _PUBLIC_ROUTE_METHODS, _build_public_router
from magi.llm.window_budget import measure_provider_prompt_usage
from magi.core.operation_barrier import AsyncOperationBarrier
from magi.events.events import Event, EventTypes
from magi.llm.model_context import ModelContextProfile
from magi.memory.answering.window import memory_window_budget
from magi.memory.event_contracts import normalize_runtime_event
from magi.memory.hybrid_retrieval.models import RetrievalConfig
from magi.memory.hybrid_retrieval.service import HybridRetrievalService


@pytest.mark.asyncio
async def test_public_eval_query_keeps_the_ranked_answer_in_an_8k_window(
    historical_memory, monkeypatch
):
    question = "What is my Eastgate transit pass code?"
    evidence = "My Eastgate transit pass code is OAK-39."
    session = "eastgate-journey"
    records = [evidence] + [
        f"Eastgate note {i}. " + "ordinary scenery on the commute. " * 230 for i in range(16)
    ]
    for index, content in enumerate(records):
        await historical_memory.l1.store(
            normalize_runtime_event(
                Event(
                    type=EventTypes.USER_MESSAGE,
                    source="chat",
                    event_id=f"journey-{index}",
                    timestamp=1701000000 + index,
                    data={
                        "user_id": "journey-user",
                        "session_id": session,
                        "turn_id": f"turn-{index}",
                        "content_type": "text",
                        "content": content,
                        "author_type": "user",
                    },
                )
            )
        )
    profile = ModelContextProfile("local", "test-8k", 8192, 2048)
    historical_memory.memory_operation_guard = AsyncOperationBarrier().operation
    service = HybridRetrievalService(
        historical_memory, config=RetrievalConfig(answer_model_context=profile)
    )
    monkeypatch.setattr(dependencies, "_resolve_hybrid_retrieval_service", lambda: service)
    monkeypatch.setattr(dependencies, "_resolve_unified_memory", lambda: historical_memory)
    seen = []

    class Adapter:
        model_name = "test-8k"
        model_context = profile
        base_url = "http://127.0.0.1:11434/v1"

        async def chat(self, messages, **kwargs):
            seen.append((messages, kwargs["max_tokens"]))
            return "OAK-39" if evidence in messages[-1]["content"] else "unknown"

    monkeypatch.setattr(
        dependencies, "_resolve_scenario_llm_pool", lambda: SimpleNamespace(get=lambda _: Adapter())
    )
    app = FastAPI()
    app.include_router(
        _build_public_router(memory_router, _PUBLIC_ROUTE_METHODS["memory"]), prefix="/api/memory"
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.post(
            "/api/memory/eval/query",
            json={
                "query": question,
                "namespace": "journey-user",
                "mode": "exact_fact",
                "top_k": 20,
                "answer_with_llm": True,
                "show_prompt": True,
            },
        )
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["answer"] == "OAK-39"
    assert result["hits"][0]["event_id"] == "journey-0"
    assert len(seen) == 1
    messages, output = seen[0]
    assert question in messages[-1]["content"] and evidence in messages[-1]["content"]
    assert (
        result["trace"]["fusion_window"]["estimated_before"]
        > result["trace"]["fusion_window"]["input_capacity"]
    )
    assert (
        measure_provider_prompt_usage(memory_window_budget(profile), messages).estimated_tokens
        + output
        <= 8192
    )


@pytest.mark.asyncio
async def test_public_eval_exposes_unrepresentable_anchor_for_queries_and_refuses_wrong_answer(
    monkeypatch,
):
    from unittest.mock import AsyncMock
    from magi.memory.hybrid_retrieval.models import RetrievalPayload
    from magi.memory.hybrid_retrieval.result_fusion import ResultFusion

    fusion = ResultFusion(
        RetrievalConfig(answer_model_context=ModelContextProfile("local", "8k", 8192, 512))
    )
    raw = RetrievalPayload(
        l1_events=[
            {"event_id": "primary", "content": "source " * 8000},
            {"event_id": "lower", "content": "unrelated answer"},
        ]
    )
    fusion.fit_window(raw, "Which?")
    monkeypatch.setattr(
        dependencies,
        "_resolve_hybrid_retrieval_service",
        lambda: SimpleNamespace(query=AsyncMock(return_value=raw)),
    )
    monkeypatch.setattr(dependencies, "_resolve_unified_memory", lambda: None)
    chat = AsyncMock()
    monkeypatch.setattr(
        dependencies, "_resolve_eval_answer_adapter", lambda: SimpleNamespace(chat=chat)
    )
    app = FastAPI()
    app.include_router(
        _build_public_router(memory_router, _PUBLIC_ROUTE_METHODS["memory"]), prefix="/api/memory"
    )
    params = {"query": "Which?", "namespace": "isolated-test", "mode": "exact_fact"}
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        query = await client.post("/api/memory/eval/query", json=params)
        answer = await client.post(
            "/api/memory/eval/query", json={**params, "answer_with_llm": True}
        )
    assert query.status_code == 200 and query.json()["hits"] == []
    assert query.json()["trace"]["answer_anchor_exceeds_window"]
    assert answer.status_code == 422 and "highest-ranked" in answer.json()["detail"]
    chat.assert_not_awaited()
