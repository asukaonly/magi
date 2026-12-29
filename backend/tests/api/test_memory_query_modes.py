"""Test the query mode contract on the public memory application."""
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from magi.api.routers.memory import dependencies, memory_router
from magi.api.routes import _PUBLIC_ROUTE_METHODS, _build_public_router
from magi.memory.hybrid_retrieval import VALID_MODES, RetrievalPayload, RetrievalQuery, build_query

_INVALID = ("detail", "experience", "graph", "", " exact_fact", "EXACT_FACT", "unknown", 3, ["summary"])


@pytest.fixture
async def public_search(monkeypatch):
    app = FastAPI()
    app.include_router(_build_public_router(memory_router, _PUBLIC_ROUTE_METHODS["memory"]), prefix="/api/memory")
    service = SimpleNamespace(
        query=AsyncMock(return_value=RetrievalPayload()), preview=AsyncMock(return_value=RetrievalPayload()),
    )
    monkeypatch.setattr(dependencies, "_resolve_unified_memory", lambda: SimpleNamespace(memory_operation_guard=nullcontext))
    monkeypatch.setattr(dependencies, "_resolve_hybrid_retrieval_service", lambda: service)
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test/api/memory/",
        headers={"x-magi-client-id": "local-owner"},
    ) as client:
        yield client, service


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["search", "search/preview"])
async def test_search_refuses_invalid_modes_before_retrieval(public_search, path):
    client, service = public_search
    for params in [
        *({"query_mode": mode} for mode in (*_INVALID, "auto", "l1_only")),
        {"recall_intent": "summary"}, {"mode": "summary"},
    ]:
        response = await client.post(path, json={"query": "seed", **params})
        assert response.status_code == 422, params
    service.query.assert_not_awaited()
    service.preview.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["search", "search/preview"])
async def test_public_search_preserves_each_canonical_mode_and_allows_omission(public_search, path):
    client, service = public_search
    for mode in [None, *sorted(VALID_MODES)]:
        params = {"query": "seed"}
        if mode is not None:
            params["query_mode"] = mode
        response = await client.post(path, json=params)
        assert response.status_code == 200, mode
        operation = service.preview if path.endswith("/preview") else service.query
        assert operation.await_args.args[0].query_mode == mode


@pytest.mark.parametrize("factory", [RetrievalQuery, build_query])
def test_internal_search_never_broadens_an_invalid_mode(factory):
    for mode in (*_INVALID, "auto", "l1_only"):
        with pytest.raises(ValueError, match="query_mode"):
            factory(query="seed", query_mode=mode)


@pytest.mark.asyncio
async def test_evaluation_route_rejects_legacy_modes_before_opening_a_namespace(public_search):
    client, _ = public_search
    for mode in _INVALID:
        response = await client.post("eval/query", json={"namespace": "sample", "query": "seed", "mode": mode})
        assert response.status_code == 422, mode


def test_documented_modes_follow_the_runtime_registry():
    app = FastAPI()
    app.include_router(_build_public_router(memory_router, _PUBLIC_ROUTE_METHODS["memory"]), prefix="/api/memory")
    schemas = app.openapi()["components"]["schemas"]
    for schema_name, key, extra in [
        ("RetrievalRequest", "query_mode", set()), ("EvalQueryRequest", "mode", {"auto", "l1_only"}),
    ]:
        variants = schemas[schema_name]["properties"][key]["anyOf"]
        assert {value for variant in variants for value in variant.get("enum", [])} == VALID_MODES | extra
