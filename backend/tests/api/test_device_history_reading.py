"""Exercise paired-device reads through the public product routers and real retrieval."""

from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from magi.api.routers import timeline
from magi.api.routers.memory import dependencies, memory_router
from magi.api.routes import _PUBLIC_ROUTE_METHODS, _build_public_router
from magi.identity import CANONICAL_LOCAL_USER
from magi.memory.hybrid_retrieval.models import RetrievalConfig, RetrievalQuery
from magi.memory.hybrid_retrieval.service import HybridRetrievalService
from magi.memory.l3.daily_mood.models import DailyMoodAggregate
from magi.memory.personal_history import PersonalHistory
from magi.memory.privacy_filter import should_exclude_event_from_llm
from magi.timeline.experiences.application import Curation
from magi.timeline.service import TimelineService
from memory.test_durable_forgetting import _build_memory, _event

_START, _END = 1_719_999_970, 1_720_000_030
_PRIVATE = {"privacy_labels": ["local_only"], "activity_snapshot": {"privacy_labels": ["location"]}}


@pytest.fixture
async def device(tmp_path, monkeypatch):
    memory = _build_memory(tmp_path)
    await memory.initialize(start_workers=False)
    try:
        for key, content, meta in (
            ("a", "Kyoto museum", {}),
            ("b", "Kyoto private hotel", _PRIVATE),
            ("c", "Kyoto timetable", {"exclude_from_llm": True}),
        ):
            await memory.l1.store(replace(
                _event(key, content=content), user_id=CANONICAL_LOCAL_USER, source="browser", metadata_json=meta,
            ))
        history = PersonalHistory(memory, user_id=CANONICAL_LOCAL_USER, client_id="local-owner")
        curator = Curation(history)
        draft = await curator.start("create", {"event_ids": ["a", "b"]})
        draft = await curator.edit(draft["draft_id"], draft["revision"], {
            "title": "Kyoto", "user_note": "Private booking",
        }, "edit")
        await curator.confirm(draft["draft_id"], draft["revision"], "save")
        retrieval = HybridRetrievalService(memory, config=RetrievalConfig(
            intent_decider_llm_enabled=False, manifest_selector_enabled=False,
        ))
        monkeypatch.setattr(dependencies, "_resolve_unified_memory", lambda: memory)
        monkeypatch.setattr(dependencies, "_resolve_hybrid_retrieval_service", lambda: retrieval)
        monkeypatch.setattr(timeline, "get_timeline_service", lambda: TimelineService(memory))
        app = FastAPI()
        for key, router in (("memory", memory_router), ("timeline", timeline.timeline_router)):
            app.include_router(_build_public_router(router, _PUBLIC_ROUTE_METHODS[key]), prefix=f"/api/{key}")
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test/api/") as client:
            client.headers["x-magi-client-id"] = "paired"
            yield client, memory, retrieval
    finally:
        await memory.shutdown()


@pytest.mark.parametrize("meta", [
    _PRIVATE, {"privacy_labels": ["location"], "activity_snapshot": {"privacy_labels": ["local_only"]}},
    {"activity_snapshot": {"local_only": True}}, {"read_scope": "local_only"},
    {"activity_snapshot": {"allow_remote_read": False}},
])
def test_any_device_restriction_blocks_cloud_and_paired_reads(meta):
    event = {"event_id": "e", "user_id": "owner", "metadata_json": meta, "l1_retrieval_scope": "fact_authoritative"}
    assert not PersonalHistory(None, user_id="owner", client_id="paired").allowed(event)
    assert PersonalHistory(None, user_id="owner", client_id="local-owner").allowed(event)
    assert should_exclude_event_from_llm(event, is_local_provider=False)
    assert not should_exclude_event_from_llm(event, is_local_provider=True)


@pytest.mark.asyncio
async def test_literal_preview_uses_public_scope_and_never_calls_models(device, monkeypatch):
    client, memory, retrieval = device
    intent = AsyncMock(side_effect=AssertionError("Preview used intent inference"))
    vector = AsyncMock(side_effect=AssertionError("Preview used semantic search"))
    monkeypatch.setattr(retrieval._intent_decider, "decide", intent)
    monkeypatch.setattr(type(retrieval._l1), "_vector_path_with_details", vector)
    from magi.api.routers.memory import search_routes

    build = search_routes.build_query
    monkeypatch.setattr(search_routes, "build_query", lambda **kw: replace(build(**kw), is_local_llm=True))
    url = "memory/search/preview"
    params = {"query": "kYotO", "source_filters": ["browser"], "session_id": "session-1",
              "time_range": {"start": _START, "end": _END}}
    response = await client.post(url, json=params)
    assert response.status_code == 200
    body = response.json()
    assert body["trace"]["provisional"]
    assert {event["event_id"] for event in body["l1_events"]} == {"a", "c"}
    assert "private hotel" not in response.text and "Private booking" not in response.text
    for change in (
        {"query": "Kyoto unknown"}, {"query": " "}, {"session_id": "other"}, {"source_filters": ["git"]},
        {"domain_filters": ["external"]}, {"domain_filters": ["external_activity"]},
        {"time_range": {"end": _START}}, {"archive_cursor": "f" * 32},
    ):
        assert (await client.post(url, json={**params, **change})).json()["l1_events"] == [], change
    assert (await client.post(url, json={**params, "user_id": "other"})).status_code == 403
    client.headers["x-magi-client-id"] = "local-owner"
    assert "private hotel" in (await client.post(url, json=params)).text
    client.headers["x-magi-collector-source"] = "browser"
    assert (await client.post(url, json=params)).status_code == 403
    intent.assert_not_awaited()
    vector.assert_not_awaited()


@pytest.mark.asyncio
async def test_preview_keeps_the_complete_utterance_and_rechecks_literal_after_privacy(device, monkeypatch):
    _, memory, retrieval = device
    await memory.l1.store(replace(
        _event("mixed", content="我上周搬去了南京，还记得是哪天吗？"), user_id=CANONICAL_LOCAL_USER,
    ))
    lexical = AsyncMock(side_effect=AssertionError("A small library should not need lexical search"))
    monkeypatch.setattr(memory.l1, "bm25_search", lexical)
    request = RetrievalQuery(query="还记得是哪天吗", user_id=CANONICAL_LOCAL_USER)
    match, = (await retrieval.preview(request)).l1_events
    assert match["l1_retrieval_scope"] == "review_required"
    visible = await retrieval.preview(replace(request, query="搬去了南京"))
    assert [row["content"] for row in visible.l1_events] == [match["content"]] == ["我上周搬去了南京，还记得是哪天吗？"]
    lexical.assert_not_awaited()

    def redact(*, request, payload):
        assert payload.l1_events
        for row in payload.l1_events:
            row["content"] = "[hidden]"
        return payload

    monkeypatch.setattr(retrieval, "_apply_llm_egress_privacy", redact)
    assert not (await retrieval.preview(replace(request, query="Kyoto"))).l1_events


@pytest.mark.asyncio
async def test_preview_limits_denied_hits_to_one_strict_lexical_page(device, monkeypatch):
    client, memory, _ = device
    recent = AsyncMock(return_value=[{"event_id": str(i), "content": "Other"} for i in range(32)])
    lexical = AsyncMock(return_value=[("b", 1.0)])
    monkeypatch.setattr(memory.l1, "query_events", recent)
    monkeypatch.setattr(memory.l1, "bm25_search", lexical)
    response = await client.post("memory/search/preview", json={"query": "Kyoto"})
    assert response.status_code == 200
    assert not response.json()["l1_events"]
    recent.assert_awaited_once()
    lexical.assert_awaited_once()
    params = lexical.await_args.kwargs
    assert params["strict"] and params["limit"] == recent.await_args.kwargs["limit"] == 32
    assert not params.get("authorize")


@pytest.mark.asyncio
async def test_preview_rechecks_corrections_forgetting_and_cloud_privacy(device, monkeypatch):
    _, memory, retrieval = device
    request = RetrievalQuery(query="Kyoto", user_id=CANONICAL_LOCAL_USER, is_local_llm=False)
    assert [row["event_id"] for row in (await retrieval.preview(request)).l1_events] == ["a"]
    with monkeypatch.context() as patch:
        lookup = AsyncMock(return_value={"a"})
        patch.setattr(memory.l2, "active_correction_evidence_event_ids", lookup)
        assert not (await retrieval.preview(request)).l1_events
        lookup.side_effect = RuntimeError("governance unavailable")
        assert not (await retrieval.preview(request)).l1_events
    assert await memory.forget_source_event("a")
    assert not (await retrieval.preview(request)).l1_events


@pytest.mark.asyncio
async def test_search_authorizes_before_ranking_and_after_derived_selection(device, monkeypatch):
    client, _, retrieval = device
    params = {"query": "Kyoto", "query_mode": "experience_recall"}
    cloud = await retrieval.query(RetrievalQuery(**params, user_id=CANONICAL_LOCAL_USER, is_local_llm=False))
    assert [row["event_id"] for row in cloud.l1_events] == ["a"]
    assert not cloud.l2_experiences
    local = await retrieval.query(RetrievalQuery(**params, user_id=CANONICAL_LOCAL_USER, is_local_llm=True))
    assert local.l2_experiences[0]["user_note"] == "Private booking"

    from magi.api.routers.memory import search_routes

    build = search_routes.build_query
    monkeypatch.setattr(search_routes, "build_query", lambda **kw: replace(build(**kw), is_local_llm=True))
    for response in (
        await client.post("memory/search", json=params),
        await client.get("memory/library?query=Kyoto"),
        await client.post("timeline/find", json={"query": "Kyoto"}),
    ):
        assert response.status_code == 200
        assert "museum" in response.text and "timetable" in response.text
        assert "private hotel" not in response.text and "Private booking" not in response.text
    assert (await client.post("memory/search", json={**params, "user_id": "other"})).status_code == 403
    client.headers["x-magi-client-id"] = "local-owner"
    assert "Private booking" in (await client.post("memory/search", json=params)).text
    client.headers["x-magi-collector-source"] = "browser"
    assert (await client.post("memory/search", json=params)).status_code == 403


@pytest.mark.asyncio
async def test_timeline_counts_members_story_and_preview_use_all_originals(device, monkeypatch):
    client, memory, _ = device
    mixed = {
        "summary_id": "mixed", "source_event_ids": ["a", "b"], "summary_type": "temporal",
        "summary_category": "day", "period_start": _START, "period_end": _END,
        "content": "Private booking", "essence_prose": "Private booking",
    }
    public = dict(mixed, summary_id="public", source_event_ids=["a"], content="Visit", essence_prose="Visit")
    for key in ("list_summaries", "list_summaries_by_category"):
        monkeypatch.setattr(memory.l3, key, AsyncMock(return_value=[mixed, public]))
    monkeypatch.setattr(memory.l3, "get_summary_by_id", AsyncMock(return_value=mixed))
    for key, ids, label, date in (
        ("hidden", ["a", "b"], "Private booking", "2024-07-01"), ("open", ["a"], "Visit", "2024-07-02"),
    ):
        await memory.l2.create_episode(
            episode_id=key, time_start=_START, time_end=_END, status="active", label=label,
            source_event_count=len(ids), magi_standout=True,
        )
        await memory.l2.add_episode_events(episode_id=key, event_ids=ids)
        await memory.daily_mood.upsert_aggregate(DailyMoodAggregate(date, event_count=len(ids), source_event_ids=ids))
    for scale in ("hour", "day", "week", "month"):
        result = await client.get("timeline/viewport", params={"scale": scale, "start": _START, "end": _END})
        assert result.status_code == 200
        assert "private hotel" not in result.text and "Private booking" not in result.text
        assert result.json()["summary"]["event_count"] == 2
    assert (await client.get("timeline/context/b")).status_code == 404
    assert (await client.get("timeline/context/episode:hidden")).status_code == 404
    for response in (
        await client.post("timeline/context", json={"event_ids": ["a", "b"]}),
        await client.get("timeline/context/a"),
        await client.get("timeline/context/episode:open"),
        await client.get("timeline/standout"),
        await client.get("memory/stories"),
        await client.get("memory/library?view=stories"),
    ):
        assert response.status_code == 200
        assert "Visit" in response.text
        assert "private hotel" not in response.text and "Private booking" not in response.text
    assert (await client.get("memory/stories/mixed/evidence?limit=1")).status_code == 404
    days = (await client.get("timeline/mood-calendar?month=2024-07")).json()["days"]
    assert [row["date"] for row in days] == ["2024-07-02"]
    client.headers["x-magi-client-id"] = "local-owner"
    assert "private hotel" in (await client.get("timeline/context/b")).text
    assert "Private booking" in (await client.get("timeline/standout")).text


@pytest.mark.asyncio
async def test_paired_cover_and_photo_do_not_bypass_original(device, monkeypatch):
    client, memory, _ = device
    ref = "source-object://b." + "0" * 64
    cover = SimpleNamespace(get_preference=AsyncMock(return_value=SimpleNamespace(
        mode="asset", source="current_period", asset_ref=ref,
    )))
    provider = SimpleNamespace(read=AsyncMock())
    service = TimelineService(memory, cover_repository=cover, source_objects=provider)
    monkeypatch.setattr(timeline, "get_timeline_service", lambda: service)
    result = await client.get("timeline/viewport", params={"scale": "day", "start": _START, "end": _END})
    assert result.status_code == 200 and ref not in result.text
    assert (await client.get(f"timeline/asset/{ref}")).status_code == 404
    provider.read.assert_not_called()
