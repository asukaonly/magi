"""A completed search distinguishes incomplete paths from valid empty results."""

from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from magi.api.routers.memory import dependencies, memory_router
from magi.api.routes import _PUBLIC_ROUTE_METHODS, _build_public_router
from magi.memory.hybrid_retrieval.models import RetrievalPayload


@pytest.mark.parametrize(("trace", "issues"), [
    ({"query_expansion_status": status}, ["expansion_incomplete"])
    for status in ("invalid_output", "error", "output_limit", "timeout")
] + [
    ({"query_expansion_status": status}, [])
    for status in ("success", "skipped", "empty", "no_gain")
] + [
    ({"grounding_filter": {"applied": True, "output_count": 0}}, []),
    ({"grounding_filter": {"applied": False, "skipped_reason": "below_candidate_threshold"}}, []),
    ({"grounding_filter": {"applied": False, "degraded_reason": "bad_response_shape"}}, ["relevance_unverified"]),
    ({"intent_degraded_reason": "invalid_output"}, ["retrieval_incomplete"]),
    ({"l1_lexical_coverage": {"status": "partial"}}, ["retrieval_incomplete"]),
    ({"l1_vector_coverage": {"status": "partial"}}, ["vector_unavailable"]),
    ({"query_expansion_status": "error", "grounding_filter": {"applied": False, "degraded_reason": "llm_timeout"},
      "plan_executions": [{"status": "error"}]},
     ["expansion_incomplete", "relevance_unverified", "retrieval_incomplete"]),
])
@pytest.mark.asyncio
async def test_search_issues_are_separate_from_model_transport(monkeypatch, trace, issues):
    app = FastAPI()
    app.include_router(_build_public_router(memory_router, _PUBLIC_ROUTE_METHODS["memory"]), prefix="/api/memory")
    service = SimpleNamespace(query=AsyncMock(return_value=RetrievalPayload(trace=trace)))
    monkeypatch.setattr(dependencies, "_resolve_unified_memory", lambda: SimpleNamespace(memory_operation_guard=nullcontext))
    monkeypatch.setattr(dependencies, "_resolve_hybrid_retrieval_service", lambda: service)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        res = await client.post("/api/memory/search", json={"query": "seed"}, headers={"x-magi-client-id": "local-owner"})
    assert res.status_code == 200
    actual = res.json()["trace"]
    assert actual["recall_issues"] == issues
    assert actual["model_budget"]["degraded"] is False
