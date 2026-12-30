"""Native memory reads pass through the actual public route boundary."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from _shared.memory_api import MemoryApiStub
from magi.api.routers.memory import memory_router, library_routes
from magi.api.routes import _PUBLIC_ROUTE_METHODS, _build_public_router
from magi.memory.personal_history import PersonalHistory


@pytest.fixture
def client(monkeypatch):
    l1 = SimpleNamespace(query_events=AsyncMock(return_value=[{
        "event_id": "event-1", "content": "Walked today", "source": "apple_health",
        "timestamp": 100.0, "embedding": [1.0], "metadata_json": {"private": "hidden"},
    }]), count_events=AsyncMock(return_value=1))
    memory = MemoryApiStub(l1=l1)
    l1.page = AsyncMock(return_value=(l1.query_events.return_value, None, False))
    l1.originals = AsyncMock(return_value=l1.query_events.return_value)
    monkeypatch.setattr(PersonalHistory, "page", l1.page)
    monkeypatch.setattr(PersonalHistory, "originals", l1.originals)
    monkeypatch.setattr(library_routes.dependencies, "_resolve_unified_memory", lambda: memory)
    app = FastAPI()
    app.include_router(_build_public_router(memory_router, _PUBLIC_ROUTE_METHODS["memory"]), prefix="/api/memory")
    with TestClient(app, headers={"x-magi-client-id": "local-owner"}) as client:
        yield client, l1


def test_events_expose_only_product_fields_and_governed_scope(client):
    http, l1 = client
    response = http.get("/api/memory/library?view=events")
    assert response.status_code == 200
    item = response.json()["items"][0]
    assert item["text"] == "Walked today" and item["can_delete"]
    assert "embedding" not in item and "metadata_json" not in item
    l1.page.assert_awaited_once_with(limit=40, cursor=None)


def test_evidence_missing_is_not_a_fabricated_record(client):
    http, l1 = client
    l1.originals.return_value = []
    assert http.get("/api/memory/library/evidence/forgotten").status_code == 404
    l1.originals.assert_awaited_once_with(["forgotten"])


def test_portrait_preserves_review_and_correction_identity(client, monkeypatch):
    http, _ = client
    monkeypatch.setattr(library_routes, "_get_self_portrait", AsyncMock(return_value={
        "self_view": {"world": {"groups": []}, "recent": {"items": []}, "review": {"items": [
            {"id": "fact-1", "assertion_id": "assertion-1", "text": "Prefers mornings", "updated_at": 12.0,
             "correction_value": "mornings", "basis_refs": ["event-1"]}]}}, "is_stale": True,
    }))
    page = http.get("/api/memory/library").json()
    assert page["stale"] and page["items"][0]["needs_review"]
    assert page["items"][0]["assertion_id"] == "assertion-1"
    assert page["items"][0]["evidence_ids"] == ["event-1"]


@pytest.mark.asyncio
async def test_library_reads_the_desktop_owners_materialized_portrait(tmp_path):
    from dependency_injector import providers
    from httpx import ASGITransport, AsyncClient

    from _shared.user_projections import build_user_projection_repositories
    from magi.api.routers.memory.portrait_self_routes import override_dependencies_for_test
    from magi.api.services.profile_services import build_profile_services
    from magi.core.container import get_container
    from magi.identity import CANONICAL_LOCAL_USER
    from magi.user_profile.models import ProfileUpdatePatch
    from memory.test_durable_forgetting import _build_memory

    memory = _build_memory(tmp_path)
    await memory.initialize(start_workers=False)
    try:
        _, commands = build_profile_services(memory)
        profile = await commands.update_from_settings(ProfileUpdatePatch(real_name="Alex"))
        repos = build_user_projection_repositories(memory.memory_db_path)
        assert profile.user_id == CANONICAL_LOCAL_USER
        app = FastAPI()
        app.include_router(_build_public_router(memory_router, _PUBLIC_ROUTE_METHODS["memory"]), prefix="/api/memory")
        with (
            get_container().unified_memory.override(providers.Object(memory)),
            override_dependencies_for_test(profile_repo=repos.profile, portrait_repo=repos.portrait, l2=memory.l2),
        ):
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
                response = await client.get("/api/memory/library", headers={"x-magi-client-id": "local-owner"})
        assert response.status_code == 200
        assert any("Alex" in item["text"] for item in response.json()["items"])
        assert await repos.portrait.get(profile.entity_id) is None
    finally:
        await memory.shutdown()


def test_search_uses_governed_retrieval_and_deduplicates(client, monkeypatch):
    http, l1 = client
    event = {"event_id": "same", "content": "Found", "source": "chat"}
    l1.originals.return_value = [event]
    query = AsyncMock(return_value={"l1_events": [event, event], "l2_assertions": []})
    monkeypatch.setattr(library_routes, "search_memory", query)
    page = http.get("/api/memory/library?query=walk").json()
    assert page["total"] == 1 and query.call_args.args[0].query == "walk"
    assert http.get("/api/memory/library?limit=101").status_code == 422


@pytest.mark.asyncio
async def test_library_checks_complete_lineage_and_paginates_native_evidence(tmp_path, monkeypatch):
    from dataclasses import replace

    import aiosqlite
    from httpx import ASGITransport, AsyncClient

    from magi.api.routers.timeline import timeline_router
    from magi.identity import CANONICAL_LOCAL_USER
    from memory.test_durable_forgetting import _build_memory, _event

    memory = _build_memory(tmp_path)
    await memory.initialize(start_workers=False)
    try:
        for i in range(6):
            event = replace(_event(f"r{i}", timestamp=100 + i), user_id=CANONICAL_LOCAL_USER,
                            metadata_json={"local_only": i == 5})
            await memory.l1.store(event)
        async with aiosqlite.connect(memory.memory_db_path) as db:
            await db.execute("""INSERT INTO experiences(experience_id,status,owner_id,user_label,user_note,
                    time_start,time_end,source_event_count,created_at,updated_at)
                VALUES('trip','active',?,'My trip','A work trip',100,105,6,1,1)""", (CANONICAL_LOCAL_USER,))
            await db.executemany("""INSERT INTO experience_members(experience_id,member_type,member_id,occurred_at,added_at)
                VALUES('trip','event',?,?,1)""", [(f"r{i}", 100 + i) for i in range(6)])
            await db.commit()
        monkeypatch.setattr(library_routes.dependencies, "_resolve_unified_memory", lambda: memory)
        monkeypatch.setattr(library_routes, "search_memory", AsyncMock(return_value={
            "l2_experiences": [{"experience_id": "trip", "title": "obsolete"}, {"experience_id": "missing"}],
        }))
        app = FastAPI()
        app.include_router(_build_public_router(memory_router, _PUBLIC_ROUTE_METHODS["memory"]), prefix="/api/memory")
        app.include_router(_build_public_router(timeline_router, _PUBLIC_ROUTE_METHODS["timeline"]), prefix="/api/timeline")
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test/api/") as client:
            client.headers["x-magi-client-id"] = "paired"
            assert (await client.get("memory/library?query=trip")).json()["items"] == []
            assert (await client.get("memory/library/evidence/r5")).status_code == 404
            client.headers["x-magi-client-id"] = "local-owner"
            item = (await client.get("memory/library?query=trip")).json()["items"][0]
            assert (item["title"], item["text"], item["timestamp"], item["attribution"]) == (
                "My trip", "A work trip", 100, "user",
            )
            assert item["evidence_ids"] == ["r0", "r1", "r2"] and item["has_more_evidence"]
            first = (await client.get("timeline/experiences/trip/evidence?limit=4")).json()
            assert first["version"] == item["version"]
            second = (await client.get("timeline/experiences/trip/evidence", params={"cursor": first["next_cursor"]})).json()
            assert [row["event_id"] for row in second["items"]] == ["r4", "r5"]
            assert second["next_cursor"] is None
            # A field with an unresolved contributor blocks both collection and search cards.
            assert (await client.get("timeline/experiences")).json()["items"][0]["experience_id"] == "trip"
            async with aiosqlite.connect(memory.memory_db_path) as db:
                await db.execute("INSERT INTO experience_dependencies VALUES('trip','user_note','missing')")
                await db.commit()
            assert (await client.get("timeline/experiences")).json()["items"] == []
            assert (await client.get("memory/library?query=trip")).json()["items"] == []
            async with aiosqlite.connect(memory.memory_db_path) as db:
                await db.execute("DELETE FROM experience_dependencies WHERE experience_id='trip'")
                await db.commit()
            await memory.l1.mark_deleted("r5")
            assert (await client.get("memory/library?query=trip")).json()["items"] == []
            assert (await client.get("timeline/experiences/trip/evidence")).status_code == 404
    finally:
        await memory.shutdown()
