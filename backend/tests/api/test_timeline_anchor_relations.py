"""Direct relationships at the allowlisted timeline discovery boundary."""
from dataclasses import replace
import sqlite3
from unittest.mock import AsyncMock

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
import pytest

from magi.api.routers.memory import dependencies
from magi.api.routers.timeline import timeline_router
from magi.api.routes import _PUBLIC_ROUTE_METHODS, _build_public_router
from magi.identity import CANONICAL_LOCAL_USER
from magi.memory import history_relations, history_scan
from memory.test_durable_forgetting import _build_memory, _event


@pytest.fixture
async def reader(tmp_path, monkeypatch):
    memory = _build_memory(tmp_path)
    await memory.initialize(start_workers=False)
    monkeypatch.setattr(dependencies, "_resolve_unified_memory", lambda: memory)
    app = FastAPI()
    app.include_router(_build_public_router(timeline_router, _PUBLIC_ROUTE_METHODS["timeline"]))
    try:
        for offset, (key, word) in enumerate([("C", "verbs"), ("A", "guide"), ("B", "notes")]):
            await memory.l1.store(replace(
                _event(key, content="Japanese grammar " + word, timestamp=offset + 1, session_id=key, turn_id=key),
                user_id=CANONICAL_LOCAL_USER, metadata_json={"local_only": key == "C"},
            ))
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test", headers={"x-magi-client-id": "local-owner"},
        ) as client:
            yield client, memory
    finally:
        await memory.shutdown()


async def _related(client, origin="A", **kwargs):
    response = await client.post("/discover", json={"anchor_event_id": origin, **kwargs})
    assert response.status_code == 200
    return [(row["event"]["event_id"], row["reasons"]) for row in response.json()["candidates"]]


async def _save_group(client):
    response = await client.post("/drafts", json={"event_ids": ["A", "B", "C"], "idempotency_key": "select"})
    assert response.is_success
    draft = response.json()
    response = await client.post(f"/drafts/{draft['draft_id']}/commit", json={
        "expected_revision": draft["revision"], "idempotency_key": "save",
    })
    assert response.status_code == 200


async def test_feedback_between_separate_candidates_does_not_invalidate_the_origin(reader, monkeypatch):
    client, memory = reader
    feedback = {"action": "unrelated", "event_ids": ["B", "C"]}
    assert (await client.post("/revisit-feedback", json=feedback)).status_code == 200
    expected = [("B", ["nearby", "terms"]), ("C", ["nearby", "terms"])]
    for size in (1, 2, 3):
        memory.history_index.clear()
        monkeypatch.setattr(history_scan, "_BATCH_SIZE", size)
        assert await _related(client) == expected
        assert await _related(client, "B") == [("A", ["nearby", "terms"])]
        assert await _related(client, "C") == [("A", ["nearby", "terms"])]


async def test_authorized_experience_precedes_feedback_ranking_and_limit(reader, monkeypatch):
    client, memory = reader
    feedback = {"action": "unrelated", "event_ids": ["A", "B"]}
    assert (await client.post("/revisit-feedback", json=feedback)).status_code == 200
    assert await _related(client) == [("C", ["nearby", "terms"])]
    await _save_group(client)
    expected = [(key, ["experience", "nearby", "terms"]) for key in ("B", "C")]
    for size in (1, 2, 3):
        memory.history_index.clear()
        monkeypatch.setattr(history_scan, "_BATCH_SIZE", size)
        assert await _related(client) == expected
        assert await _related(client, limit=1) == expected[:1]
    # A group cannot override a rejection if even one member is outside the scope.
    assert await _related(client, start=2) == []
    client.headers["x-magi-client-id"] = "paired"
    assert await _related(client) == []
    client.headers["x-magi-client-id"] = "local-owner"
    assert (await client.post("/revisit-feedback", json={"action": "dismiss", "event_ids": ["C"]})).status_code == 200
    assert await _related(client) == []


async def test_sparse_and_high_fanout_links_agree_including_exclusions(reader, monkeypatch):
    client, memory = reader
    monkeypatch.setattr(history_scan, "_BATCH_SIZE", 1)
    await memory.l1.write_event_entities([
        (key, ref, None, None)
        for key in ("A", "B", "C") for ref in ("site:site", f"user:{CANONICAL_LOCAL_USER}")
    ] + [(key, "subject", None, None) for key in ("A", "B")])
    with sqlite3.connect(memory.memory_db_path) as db:
        db.execute("""INSERT INTO episodes(episode_id,status,time_start,time_end,created_at,updated_at)
                      VALUES('visit','active',1,3,1,3),('other','candidate',1,3,1,3)""")
        db.execute("""INSERT INTO episode_events(episode_id,event_id,membership_role,added_at)
                      VALUES('visit','A','member',1),('visit','B','member',2),('visit','C','excluded',3),
                            ('other','A','member',1),('other','C','member',3)""")
    entities = AsyncMock(wraps=memory.l1.get_event_entity_ids)
    episodes = AsyncMock(wraps=memory.l2.episodes.direct_episode_members)
    monkeypatch.setattr(memory.l1, "get_event_entity_ids", entities)
    monkeypatch.setattr(memory.l2.episodes, "direct_episode_members", episodes)
    expected = [("B", ["entity", "episode", "nearby", "terms"]), ("C", ["nearby", "terms"])]
    assert await _related(client) == expected
    entities.assert_awaited_once_with(["A"])
    episodes.assert_awaited_once()
    monkeypatch.setattr(history_relations, "_REVERSE_LIMIT", 0)
    assert await _related(client) == expected
    assert entities.await_count > 2 and episodes.await_count > 2


@pytest.mark.parametrize("change", ["entity", "episode", "dependency", "feedback"])
async def test_replacing_relationships_during_a_scan_rejects_stale_results(reader, monkeypatch, change):
    client, memory = reader
    original = history_relations.AnchorRelations.links

    async def concurrent_change(self, ids):
        result = await original(self, ids)
        if change == "entity":
            await memory.l1.write_event_entities([("A", "subject", None, None)])
        elif change == "feedback":
            await self.scan.store.respond("unrelated", ["A", "B"], None)
        else:
            with sqlite3.connect(memory.memory_db_path) as db:
                if change == "episode":
                    db.execute("INSERT INTO episode_events(episode_id,event_id,added_at) VALUES('visit','A',1)")
                else:
                    db.execute("INSERT INTO experience_dependencies VALUES('story','title','B')")
        return result

    monkeypatch.setattr(history_relations.AnchorRelations, "links", concurrent_change)
    assert (await client.post("/discover", json={"anchor_event_id": "A"})).status_code == 409
