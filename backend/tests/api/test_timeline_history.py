"""Exercise actual history routes through the public product allowlist."""
from dataclasses import replace
from unittest.mock import AsyncMock

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from pydantic import ValidationError
import pytest

from magi.api.routers.memory import dependencies
from magi.api.routers.timeline import timeline_router
from magi.api.routers.timeline_history import DiscoveryCandidate
from magi.api.routes import _PUBLIC_ROUTE_METHODS, _build_public_router
from magi.identity import CANONICAL_LOCAL_USER
from magi.memory import history_discovery
from _shared.memory_stores import build_memory_store
from memory.test_durable_forgetting import _build_memory, _event


@pytest.mark.asyncio
async def test_public_history_routes_require_owner_and_guard(tmp_path, monkeypatch):
    memory = _build_memory(tmp_path)
    await memory.initialize(start_workers=False)
    monkeypatch.setattr(dependencies, "_resolve_unified_memory", lambda: memory)
    app = FastAPI()
    app.include_router(_build_public_router(timeline_router, _PUBLIC_ROUTE_METHODS["timeline"]), prefix="/api/timeline")
    try:
        for key, source in (("event", "browser"), ("near", "music")):
            await memory.l1.store(replace(
                _event(key, content="京都路线"), user_id=CANONICAL_LOCAL_USER, source=source, metadata_json={"local_only": True},
            ))
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test/api/timeline/") as client:
            assert (await client.post("find", json={})).status_code == 403
            client.headers["x-magi-client-id"] = "paired"
            assert (await client.get("events/event/around")).status_code == 404
            assert (await client.post("find", json={"is_local_llm": True})).status_code == 422
            assert (await client.get("events/event/around?is_local_llm=true")).status_code == 422
            client.headers["x-magi-client-id"] = "local-owner"
            assert (await client.post("find", json={"user_id": "other"})).status_code == 422
            assert (await client.post("find", json={"start": 3, "end": 3})).status_code == 422
            found = await client.post("find", json={"query": "路线", "limit": 1})
            assert found.status_code == 200 and found.json()["events"][0]["event_id"] == "near"
            assert (await client.post("find", json={"query": "new", "cursor": found.json()["next_cursor"]})).status_code == 409
            assert (await client.get("events/event/around?source_type=browser")).json()["after"] == []
            assert (await client.get("events/event/around")).json()["after"][0]["event_id"] == "near"
            from memory.test_statement_partitions import imported
            await memory.l1.store(imported())
            history = (await client.post("find", json={"query": "吃辣"})).json()
            assert history["events"][0]["speaker"] == {"role": "other", "name": "小周"}
            assert "provider-user-101" not in str(history)
            monkeypatch.setattr(dependencies, "_resolve_unified_memory", lambda: None)
            assert (await client.post("find", json={})).status_code == 503
    finally:
        await memory.shutdown()


@pytest.mark.asyncio
async def test_l1_history_survives_disabled_experience_storage(tmp_path, monkeypatch):
    memory = build_memory_store(
        persist_dir=str(tmp_path / "memory"),
        l1_db_path=str(tmp_path / "l1.db"),
        memory_db_path=str(tmp_path / "memory.db"),
        enable_l2=False,
        enable_l3=False,
        enable_l4=False,
    )
    await memory.initialize(start_workers=False)
    monkeypatch.setattr(dependencies, "_resolve_unified_memory", lambda: memory)
    app = FastAPI()
    app.include_router(_build_public_router(timeline_router, _PUBLIC_ROUTE_METHODS["timeline"]))
    try:
        assert memory.l2 is None
        await memory.l1.store(replace(
            _event("one", content="Library exhibition"), user_id=CANONICAL_LOCAL_USER,
        ))
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            assert (await client.get("/experiences")).status_code == 403
            client.headers["x-magi-client-id"] = "local-owner"
            for path in (
                "/organization", "/suggestions", "/experiences", "/experiences/x",
                "/experiences/x/evidence", "/drafts", "/drafts/x",
            ):
                assert (await client.get(path)).status_code == 503, path
            for path, body in (
                ("/organization", {"refresh": True}),
                ("/revisit-feedback", {"action": "less", "event_ids": ["one"]}),
                ("/drafts", {"idempotency_key": "select", "event_ids": ["one"]}),
                ("/experiences/apply", {"action": "hide", "experience_id": "x", "idempotency_key": "hide"}),
            ):
                assert (await client.post(path, json=body)).status_code == 503, path
            found = (await client.post("/find", json={"query": "exhibition"})).json()
            assert [row["event_id"] for row in found["events"]] == ["one"]
            assert found["experiences"] == []
            assert found["experience_search"] == "unavailable"
            assert (await client.get("/events/one/around")).json()["anchor"]["event_id"] == "one"
            ranked = [("one", ("semantic", "possible"))]
            monkeypatch.setattr(history_discovery, "_query", AsyncMock(return_value=(ranked, {"partial"})))
            response = await client.post("/discover", json={"query": "书展"})
            assert response.status_code == 200
            candidate, = response.json()["candidates"]
            assert candidate["event"]["event_id"] == "one"
            assert candidate["can_reject"] is False
            assert set(candidate["reasons"]) == {"semantic", "possible"}
            for reasons in (["possible"], ["semantic", "possible", "possible"], ["unknown", "possible"]):
                with pytest.raises(ValidationError):
                    DiscoveryCandidate.model_validate({**candidate, "reasons": reasons})
    finally:
        await memory.shutdown()


@pytest.mark.asyncio
async def test_owner_search_includes_archives_without_granting_writes(tmp_path, monkeypatch):
    memory = _build_memory(tmp_path)
    await memory.initialize(start_workers=False)
    monkeypatch.setattr(dependencies, "_resolve_unified_memory", lambda: memory)
    app = FastAPI()
    app.include_router(_build_public_router(timeline_router, _PUBLIC_ROUTE_METHODS["timeline"]))
    try:
        for key in ("early", "later"):
            await memory.l1.store(replace(
                _event(key, content="Kyoto exhibit"), user_id=CANONICAL_LOCAL_USER, source="browser",
                metadata_json={"local_only": True},
            ))
        await memory._archive_l1_event(await memory.l1.get_event("early"), archived_at=1800000000)
        await memory.l1.mark_deleted("early")
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            client.headers["x-magi-client-id"] = "local-owner"
            for path, field in (("/find", "events"), ("/discover", "candidates")):
                for controls, ids in (({}, {"early", "later"}), ({"include_archived": False}, {"later"})):
                    page = await client.post(path, json={"query": "Kyoto", **controls})
                    assert page.status_code == 200
                    assert {item.get("event", item)["event_id"] for item in page.json()[field]} == ids
            assert (await client.get("/events/early/around")).json()["anchor"]["archived"]
            assert (await client.get("/events/early/around?include_archived=false")).status_code == 404
            monkeypatch.setattr(history_discovery, "related_to", AsyncMock(return_value=(
                [("later", ("semantic",))], {"available"},
            )))
            related = (await client.post("/discover", json={"anchor_event_id": "early"})).json()
            assert related["candidates"][0]["can_reject"] is False
            client.headers["x-magi-client-id"] = "paired"
            assert (await client.post("/discover", json={"anchor_event_id": "early"})).status_code == 404
            assert (await client.post("/find", json={"query": "Kyoto"})).json()["events"] == []
    finally:
        await memory.shutdown()
