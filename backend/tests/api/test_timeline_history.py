"""Exercise actual history routes through the public product allowlist."""
from dataclasses import replace

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
import pytest

from magi.api.routers.memory import dependencies
from magi.api.routers.timeline import timeline_router
from magi.api.routes import _PUBLIC_ROUTE_METHODS, _build_public_router
from magi.identity import CANONICAL_LOCAL_USER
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
            monkeypatch.setattr(dependencies, "_resolve_unified_memory", lambda: None)
            assert (await client.post("find", json={})).status_code == 503
    finally:
        await memory.shutdown()
