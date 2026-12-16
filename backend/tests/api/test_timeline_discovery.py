"""Public product routes for bounded, owner-scoped discovery and exact history."""
from dataclasses import replace
from unittest.mock import AsyncMock

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
import pytest

from magi.api.routers.memory import dependencies
from magi.api.routers.timeline import timeline_router
from magi.api.routes import _PUBLIC_ROUTE_METHODS, _build_public_router
from magi.identity import CANONICAL_LOCAL_USER
from magi.memory import history_discovery, history_scan
from magi.memory.history_ranking import rank
from magi.memory.hybrid_retrieval.retained_scope import RetainedSourceScope, bind_retained_scope
from memory.test_durable_forgetting import _build_memory, _event


@pytest.fixture
async def reader(tmp_path, monkeypatch):
    memory = _build_memory(tmp_path)
    await memory.initialize(start_workers=False)
    monkeypatch.setattr(dependencies, "_resolve_unified_memory", lambda: memory)
    app = FastAPI()
    app.include_router(_build_public_router(timeline_router, _PUBLIC_ROUTE_METHODS["timeline"]))
    try:
        for i, (key, text) in enumerate((
            ("private", "Tae Kim private"), ("old", "Tae Kim old"), ("other", "Tae Kim unrelated"),
            ("web", "Learn Japanese – Tae Kim's Guide to Learning Japanese"),
            ("guide", "Japanese Grammar Guide"), ("noise", "Orange tarts"),
            ("mention", "I read Tae Kim's book"), ("foreign", "Tae Kim foreign"),
        )):
            await memory.l1.store(replace(
                _event(key, timestamp=i + 1, content=text),
                source="chrome_history" if key != "mention" else "chat",
                user_id="foreign" if key == "foreign" else CANONICAL_LOCAL_USER,
                metadata_json={"local_only": key == "private", "source_connection_id": "b" if key == "other" else "a"},
            ))
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            yield client, memory
    finally:
        await memory.shutdown()


async def test_auth_filter_and_no_automatic_expansion_of_exact_pages(reader, monkeypatch):
    client, memory = reader
    vectors = AsyncMock(return_value=({}, None))
    monkeypatch.setattr(memory.l1, "history_vectors", vectors)
    body = {"query": "Tae Kim"}
    assert (await client.post("/discover", json=body)).status_code == 403
    client.headers["x-magi-client-id"] = "paired"
    for invalid in ({}, {"query": " "}, {**body, "limit": 31}, {**body, "anchor_event_id": "web"},
                    {**body, "cursor": "fake"}, {**body, "user_id": "other"}, {**body, "is_local_llm": True},
                    {**body, "start": 5, "end": 5}):
        assert (await client.post("/discover", json=invalid)).status_code == 422
    assert (await client.post("/discover", json={"anchor_event_id": "private"})).status_code == 404
    exact = (await client.post("/find", json={**body, "limit": 1})).json()
    assert exact["next_cursor"]
    vectors.assert_not_awaited()
    with bind_retained_scope(RetainedSourceScope(("test",), lambda row: row["event_id"] != "noise")):
        result = (await client.post("/discover", json={
            **body, "start": 3, "end": 7, "source_type": "chrome_history", "source_connection_id": "a",
        })).json()
    assert result["vectors"] == "unavailable"
    assert {row["event_id"] for row in vectors.await_args.args[0]} == {"web", "guide"}
    assert result["candidates"][0]["event"]["event_id"] == "web"
    assert result["candidates"][0]["reasons"] == ["terms"]
    assert "metadata_json" not in result["candidates"][0]["event"]
    assert (await client.post("/find", json={**body, "limit": 1, "cursor": exact["next_cursor"]})).status_code == 200


async def test_rank_then_user_selected_members_only(reader, monkeypatch):
    client, memory = reader
    client.headers["x-magi-client-id"] = "paired"
    async def encode(rows, *, query, session):
        assert not {"foreign", "private"}.intersection(row["event_id"] for row in rows)
        return {"web": [[.8, .6]], "guide": [[.79, .61]]}, [1, 0] if query else None
    monkeypatch.setattr(memory.l1, "history_vectors", encode)
    description = "我从听力问题查到 Tae Kim 的日语语法教程"
    assert (await client.post("/find", json={"query": description})).json()["events"] == []
    result = (await client.post("/discover", json={"query": description})).json()
    assert result["vectors"] == "partial"
    candidates = {row["event"]["event_id"]: row["reasons"] for row in result["candidates"]}
    assert "semantic" in candidates["guide"] and "terms" in candidates["web"]
    nearby = (await client.post("/discover", json={"anchor_event_id": "web"})).json()
    related = {row["event"]["event_id"]: row["reasons"] for row in nearby["candidates"]}
    assert {"terms", "nearby", "semantic"} <= set(related["guide"])
    assert not {"web", "noise", "foreign", "private"}.intersection(related)
    draft = await client.post("/drafts", json={"idempotency_key": "selected", "event_ids": ["guide"]})
    assert draft.status_code == 200
    assert "guide" in draft.text and "Tae Kim" not in draft.text


async def test_partial_read_and_invalidation(reader, monkeypatch):
    client, memory = reader
    client.headers["x-magi-client-id"] = "paired"
    monkeypatch.setattr(history_scan, "_BATCH_SIZE", 100)
    monkeypatch.setattr(memory.l1, "history_vectors", AsyncMock(side_effect=OSError("index unavailable")))
    assert (await client.post("/discover", json={"query": "Tae Kim"})).json()["vectors"] == "unavailable"
    monkeypatch.setattr(history_discovery, "governance_revision", AsyncMock(side_effect=[(1,), (2,)]))
    assert (await client.post("/discover", json={"query": "Tae Kim"})).status_code == 409


async def test_full_scan_keeps_older_indexed_hits_and_anchor_context(reader, monkeypatch):
    client, memory = reader
    client.headers["x-magi-client-id"] = "paired"
    monkeypatch.setattr(history_scan, "_BATCH_SIZE", 100)
    for i in range(103):
        await memory.l1.store(replace(
            _event(f"recent-{i}", timestamp=10000 + i, content="Breakfast"),
            user_id=CANONICAL_LOCAL_USER,
        ))
    response = await client.post("/discover", json={"query": "Japanese"})
    assert response.json()["coverage"] == "complete"
    assert {row["event"]["event_id"] for row in response.json()["candidates"]} == {"web", "guide"}
    narrow = await client.post("/discover", json={"query": "Japanese", "end": 10})
    assert narrow.json()["coverage"] == "complete"
    assert (await client.post("/discover", json={"anchor_event_id": "web", "start": 10})).status_code == 404


def test_no_distant_neighbors_for_flat_distribution_or_scattered_terms():
    rows = [{"event_id": str(i), "source": "chat", "content": "Notes on books"} for i in range(200)]
    rows[0]["content"] = "Notes on birds and plants"
    scores = {str(i): .56 for i in range(200)}
    scores["0"] = .58
    assert rank(rows, "How should I care for birds over winter?", [], scores) == []
    scores["1"] = .89
    assert rank(rows, "regenerative agriculture", [], scores) == [("1", ("semantic",))]


def test_distinctive_names_survive_missing_vectors_and_punctuation():
    rows = [{"event_id": str(i), "source": "chat", "content": "check in later"} for i in range(400)]
    rows[0]["content"] = "Morning-Star bulletin"
    rows[1]["content"] = "京都紅葉的照片"
    assert rank(rows, "之前看的 Morning-Star 发布的消息", [], {}) == [
        ("0", ("terms",))
    ]
    assert rank(rows, "那次旅行京都紅葉的照片找得到吗", [], {})[0][0] == "1"


@pytest.mark.parametrize("source_type", ["chat", "conversation", "chat_message", "chat_projector"])
async def test_transcript_does_not_bridge_distinct_tracks(reader, monkeypatch, source_type):
    client, memory = reader
    client.headers["x-magi-client-id"] = "paired"
    for key, source, text in (
        ("track", "netease_music", "Moonlight Sonata"),
        ("second", "netease_music", "Blue River"),
        ("mentioned", source_type, "Moonlight Sonata and Blue River"),
    ):
        await memory.l1.store(replace(
            _event(key, content=text), user_id=CANONICAL_LOCAL_USER, source=source,
        ))
    monkeypatch.setattr(memory.l1, "history_vectors", AsyncMock(return_value=(
        {"track": [[1, 0]], "second": [[0, 1]], "mentioned": [[1, 1]]}, [1, 0],
    )))
    response = (await client.post("/discover", json={"query": "Moonlight Sonata"})).json()
    assert {c["event"]["event_id"] for c in response["candidates"]} == {"track", "mentioned"}


async def test_exact_page_does_not_crowd_out_additional_clues(reader, monkeypatch):
    client, memory = reader
    client.headers["x-magi-client-id"] = "paired"
    for i in range(100):
        await memory.l1.store(replace(
            _event(f"record-{i}", content="Blue lake" if i < 30 else "湖边" if i == 30 else "Desk"),
            user_id=CANONICAL_LOCAL_USER, source="manual_entry",
        ))

    async def encode(rows, *, query, session):
        vectors = {}
        for i in range(100):
            score = .78 if i == 30 else .72 + (i % 3) / 100
            vectors[f"record-{i}"] = [[score, (1 - score**2)**.5]]
        return vectors, [1, 0]

    monkeypatch.setattr(memory.l1, "history_vectors", encode)
    response = await client.post("/discover", json={"query": "blue lake", "limit": 30})
    assert response.status_code == 200
    hits = response.json()["candidates"]
    assert len(hits) == 30
    assert hits[-1]["event"]["event_id"] == "record-30"
    assert hits[-1]["reasons"] == ["semantic", "possible"]
    assert len((await client.post("/find", json={"query": "blue lake", "limit": 50})).json()["events"]) == 30


async def test_old_semantic_winner_survives_newer_pages_and_rechecks_scope(reader, monkeypatch):
    client, memory = reader
    client.headers["x-magi-client-id"] = "paired"
    monkeypatch.setattr(history_scan, "_BATCH_SIZE", 2)
    seen = []

    async def encode(rows, *, query, session):
        seen.extend(row["event_id"] for row in rows)
        return {row["event_id"]: [[1., 0.]] if row["event_id"] == "old" else [[0., 1.]]
                for row in rows}, [1., 0.]

    monkeypatch.setattr(memory.l1, "history_vectors", encode)
    body = {"query": "尋ねもの", "source_connection_id": "a", "limit": 1}
    response = (await client.post("/discover", json=body)).json()
    assert response["coverage"] == "complete"
    assert [c["event"]["event_id"] for c in response["candidates"]] == ["old"]
    assert seen == ["mention", "noise", "guide", "web", "old"]
    assert (await client.post("/discover", json={**body, "end": 2})).json()["candidates"] == []
    assert (await client.post("/discover", json={**body, "start": 2, "end": 3})).json()["candidates"]
    with bind_retained_scope(RetainedSourceScope(("other",), lambda row: row["event_id"] != "old")):
        assert not (await client.post("/discover", json=body)).json()["candidates"]


async def test_search_never_inserts_neighbors_into_direct_or_possible_results(reader, monkeypatch):
    client, _ = reader
    client.headers["x-magi-client-id"] = "paired"
    draft = (await client.post("/drafts", json={
        "event_ids": ["web", "noise"], "idempotency_key": "choose-neighbors",
    })).json()
    committed = await client.post(f"/drafts/{draft['draft_id']}/commit", json={
        "expected_revision": draft["revision"], "idempotency_key": "confirm-neighbors",
    })
    assert committed.status_code == 200

    related_to = AsyncMock(wraps=history_discovery.related_to)
    monkeypatch.setattr(history_discovery, "related_to", related_to)
    original = (await client.post("/discover", json={"query": "Learn Japanese"})).json()
    related_to.assert_not_awaited()
    direct_ids = {c["event"]["event_id"] for c in original["candidates"]}
    assert "web" in direct_ids and "noise" not in direct_ids

    related = (await client.post("/discover", json={"anchor_event_id": "web", "limit": 1})).json()
    related_to.assert_awaited_once()
    [peer] = related["candidates"]
    assert peer["event"]["event_id"] == "noise"
    assert "experience" in peer["reasons"] and not peer["can_reject"]
