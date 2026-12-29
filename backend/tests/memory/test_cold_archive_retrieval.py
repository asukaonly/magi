"""End-to-end tests for default cold-archive retention and seamless retrieval."""

from __future__ import annotations

from dataclasses import replace
import time

import httpx
import pytest
from fastapi import FastAPI

from magi.api.routes import _PUBLIC_ROUTE_METHODS, _build_public_router
from magi.api.routers.memory import dependencies, memory_router

from magi.config.memory_models import MemoryHistoryBehavior, MemorySettings
from magi.memory.event_contracts import (
    IngestTarget,
    MemoryDomain,
    MemoryEvent,
    RetentionClass,
    TomDepth,
)
from magi.memory.hybrid_retrieval.models import RetrievalConfig, RetrievalQuery
from magi.memory.hybrid_retrieval.service import HybridRetrievalService
from magi.memory.l3.models import L3Candidate
from magi.memory.personal_history import PersonalHistory
from magi.memory.unified_store import MemoryStoreTuning
from magi.timeline.viewport_builder import TimelineViewportBuilder
from _shared.memory_stores import build_memory_store
from .test_durable_forgetting import _build_memory, _event


def test_default_memory_settings_preserve_history_via_archive():
    settings = MemorySettings()
    assert settings.history_behavior == MemoryHistoryBehavior.ARCHIVE
    assert settings.l1.retention_days == 90
    assert settings.l3.retention_days == 365


@pytest.mark.asyncio
async def test_limit_one_ranks_retained_originals_before_truncation(tmp_path):
    store = _build_memory(tmp_path)
    await store.initialize()
    try:
        now = time.time()
        await store.l1.store(_event("active", content="A ferry timetable at the station.", timestamp=now))
        assert await store.archives.is_empty()
        template = await store.l1.get_event("active")
        for event_id, days_ago, content in (
            ("exact", 110, "The night ferry bicycle gate is at Juniper Pier."),
            ("scattered", 100, "A bicycle passed the south gate one night after the ferry left."),
        ):
            await store._archive_l1_event(
                {**template, "event_id": event_id, "content": content, "timestamp": now - days_ago * 86400},
                archived_at=now,
            )
        assert not await store.archives.is_empty()
        retrieval = HybridRetrievalService(
            store, config=RetrievalConfig(intent_decider_llm_enabled=False, query_expansion_enabled=False),
        )
        result = await retrieval.query(
            RetrievalQuery(query="night ferry bicycle gate", query_mode="exact_fact", user_id="u1", limit=1)
        )
        assert [item["event_id"] for item in result.l1_events if item.get("archived")] == ["exact"]
        assert result.trace["cold_archive_hits"] == 1
    finally:
        await store.shutdown()


@pytest.mark.asyncio
async def test_archived_100_day_event_is_retrievable_in_timeline_and_hybrid_and_respects_forget(
    tmp_path, monkeypatch,
):
    store = build_memory_store(
        persist_dir=str(tmp_path / "memory"),
        l1_db_path=str(tmp_path / "l1.db"),
        memory_db_path=str(tmp_path / "memory.db"),
        archive_dir_path=str(tmp_path / "archive"),
        enable_l0=False,
        enable_l1=True,
        enable_l2=True,
        enable_l3=True,
        enable_l4=False,
        tuning=MemoryStoreTuning(
            enable_l1_vectors=False,
            enable_l2_vectors=False,
            enable_l3_vectors=False,
            async_embeddings=False,
        ),
    )
    await store.initialize()
    try:
        old_ts = time.time() - (100 * 86400)
        event_id = "evt-music-100d"
        await store.l1.store(
            MemoryEvent(
                event_id=event_id,
                correlation_id="corr-100d",
                timestamp=old_ts,
                created_at=old_ts,
                event_type="SensorEvent",
                source="netease_music",
                source_item_id="track-nocturne-100d",
                memory_domain=MemoryDomain.EXTERNAL_ACTIVITY,
                ingest_target=IngestTarget.L1_ONLY,
                cognition_eligible=True,
                tom_depth=TomDepth.NONE,
                retention_class=RetentionClass.COMPRESSIBLE,
                session_id=None,
                turn_id=None,
                user_id="local_user",
                task_id=None,
                content="Listened to Nocturne in E-flat major at the riverside cafe",
                author_type="external",
                content_type="observation",
                importance_score=0.6,
                level=20,
                metadata_json={"exclude_from_llm": True},
                idempotency_key="netease_music:track-nocturne-100d",
            )
        )

        original_event = await store.l1.get_memory_event(event_id)
        assert original_event is not None
        companion_id = "evt-public-concert-note"
        await store.l1.store(replace(
            original_event, event_id=companion_id, content="The concert programme was printed.",
            metadata_json={}, idempotency_key="concert:programme", retention_class=RetentionClass.PERMANENT,
        ))
        await store.l3.upsert_candidate(
            candidate=L3Candidate(
                summary_type="temporal",
                summary_category="day",
                content="Relaxing evening listening to Nocturne at the riverside cafe.",
                source_event_ids=[event_id, companion_id],
            ),
            summary_overrides={
                "period_start": old_ts - 600,
                "period_end": old_ts + 600,
            },
        )

        # Run L1 cleanup with default history_behavior='archive' and 90-day retention.
        stats = await store.cleanup_l1_data()
        assert stats["archived_events"] == 1
        assert stats["deleted_events"] == 1
        assert await store.l1.get_active_event(event_id) is None

        # 1. Timeline viewport for that 100-day-old day recovers the archived event.
        builder = TimelineViewportBuilder(
            l1_store=store.l1,
            l2_store=store.l2,
            l3_store=store.l3,
            archive_search=store.archives,
        )
        viewport = await builder.build_viewport(
            scale="hour",
            history=PersonalHistory(store, user_id="local_user", client_id="local-owner"),
            start=old_ts - 1800,
            end=old_ts + 1800,
            locale="en",
        )
        raw_ids = [ev["event_id"] for ev in viewport["raw_events"]]
        assert event_id in raw_ids

        # 2. HybridRetrievalService recovers the archived event seamlessly.
        retrieval = HybridRetrievalService(
            store,
            config=RetrievalConfig(
                intent_decider_llm_enabled=False,
                query_expansion_enabled=False,
            ),
        )
        search = RetrievalQuery(
            query="Nocturne riverside cafe",
            user_id="local_user",
            time_range={"start": old_ts - 3600, "end": old_ts + 3600},
            is_local_llm=True,
        )
        original = replace(search, read_event_id=event_id)
        for request in (search, original):
            found = await retrieval.query(request)
            match = next(item for item in found.l1_events if item["event_id"] == event_id)
            assert match["archived"] and match["content"].startswith("Listened to Nocturne")
            assert match["metadata_json"]["exclude_from_llm"]
            for restricted in (
                replace(request, user_id="another_user"), replace(request, session_id="another_session"),
                replace(request, domain_filters=["user_authored"]), replace(request, is_local_llm=False),
            ):
                denied = await retrieval.query(restricted)
                assert event_id not in [item["event_id"] for item in denied.l1_events]
        chunk = await retrieval.query(replace(original, read_offset=12))
        assert chunk.l1_events[0]["content"].startswith("Nocturne")

        # Summaries must preserve the access policy of all contributing originals.
        summary_query = replace(search, query="Relaxing evening listening to Nocturne", query_mode="summary")
        for archive_summary in (False, True):
            if archive_summary:
                assert (await store.cleanup_l3_data(older_than_days=90))["archived_summaries"] == 1
            assert await store.l1.get_active_event(companion_id) is not None
            local = await retrieval.query(summary_query)
            assert any(set(item["source_event_ids"]) == {event_id, companion_id} for item in local.l3_reflections)
            public_source = await retrieval.query(replace(search, read_event_id=companion_id, is_local_llm=False))
            assert public_source.l1_events[0]["event_id"] == companion_id
            for forbidden in (
                replace(summary_query, user_id="another_user"),
                replace(summary_query, session_id="another_session"),
                replace(summary_query, domain_filters=["user_authored"]),
                replace(summary_query, is_local_llm=False),
            ):
                excluded = await retrieval.query(forbidden)
                assert all(event_id not in item["source_event_ids"] for item in excluded.l3_reflections), forbidden

        # The user's archive browser can inspect the record that is excluded from cloud chat.
        monkeypatch.setattr(dependencies, "_resolve_unified_memory", lambda: store)
        app = FastAPI()
        app.include_router(_build_public_router(memory_router, _PUBLIC_ROUTE_METHODS["memory"]), prefix="/api/memory")
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            async def archive_page() -> list[dict]:
                response = await client.get("/api/memory/archives/search", params={"query": "Nocturne"})
                assert response.status_code == 200
                return response.json()["items"]

            published = await archive_page()
            assert {row["layer"] for row in published} == {"l1", "l3"}
            assert all("event" not in row and "metadata_json" not in row for row in published)
            await store.forget_source_event(event_id)
            assert not await archive_page()

        assert not (await retrieval.query(original)).l1_events

        viewport_after = await builder.build_viewport(
            scale="hour",
            history=PersonalHistory(store, user_id="local_user", client_id="local-owner"),
            start=old_ts - 1800,
            end=old_ts + 1800,
            locale="en",
        )
        assert all(ev["event_id"] != event_id for ev in viewport_after["raw_events"])

        payload_after = await retrieval.query(
            RetrievalQuery(
                query="Nocturne riverside cafe",
                user_id="local_user",
                time_range={"start": old_ts - 3600, "end": old_ts + 3600},
                limit=10,
            )
        )
        assert all(item["event_id"] != event_id for item in payload_after.l1_events)
        assert all(event_id not in item["source_event_ids"] for item in payload_after.l3_reflections)
    finally:
        await store.shutdown()


async def test_literal_match_in_active_history_does_not_exclude_an_older_day(tmp_path):
    store = _build_memory(tmp_path)
    await store.initialize(start_workers=False)
    try:
        await store.l1.store(_event("active", content="night ferry boarding at the east gate", timestamp=time.time()))
        template = await store.l1.get_event("active")
        for index in range(12):
            await store._archive_l1_event({
                **template, "event_id": f"saved-{index}",
                "content": "night ferry boarding at the west gate" if index == 11 else "a short walk",
            }, archived_at=time.time() - index * 86400)
        retrieval = HybridRetrievalService(
            store, config=RetrievalConfig(intent_decider_llm_enabled=False, query_expansion_enabled=False),
        )
        result = await retrieval.query(RetrievalQuery(query="night ferry boarding", user_id="u1", query_mode="exact_fact"))
        assert {"active", "saved-11"}.issubset(row["event_id"] for row in result.l1_events)
        assert result.trace["archive_coverage"]["status"] == "complete"
    finally:
        await store.shutdown()


async def test_retained_copy_cannot_override_a_current_inaccessible_revision(tmp_path):
    store = _build_memory(tmp_path)
    await store.initialize(start_workers=False)
    try:
        await store.l1.store(replace(_event("same", content="current", timestamp=time.time()), user_id="other"))
        old = {**await store.l1.get_event("same"), "user_id": "u1", "content": "night ferry boarding"}
        await store._archive_l1_event(old, archived_at=time.time())
        retrieval = HybridRetrievalService(
            store, config=RetrievalConfig(intent_decider_llm_enabled=False, query_expansion_enabled=False),
        )
        request = RetrievalQuery(query="night ferry boarding", user_id="u1", query_mode="exact_fact")
        for query in (request, replace(request, read_event_id="same")):
            result = await retrieval.query(query)
            assert not result.l1_events
    finally:
        await store.shutdown()


async def test_as_of_limits_originals_on_both_sides_of_retention(tmp_path):
    store = _build_memory(tmp_path)
    await store.initialize(start_workers=False)
    try:
        anchor = time.time() - 86400
        for label, delta in (("past", -10), ("boundary", 0), ("future", 10)):
            event_id = f"live-{label}"
            await store.l1.store(_event(event_id, content=f"night ferry boarding {label}", timestamp=anchor + delta))
            template = await store.l1.get_event(event_id)
            await store._archive_l1_event({
                **template, "event_id": f"archive-{label}", "content": f"night ferry boarding dock {label}",
            }, archived_at=time.time())

        retrieval = HybridRetrievalService(
            store, config=RetrievalConfig(intent_decider_llm_enabled=False, query_expansion_enabled=False),
        )
        request = RetrievalQuery(query="night ferry boarding", user_id="u1", query_mode="exact_fact",
                                 time_range={"as_of": anchor})
        result = await retrieval.query(request)
        assert {row["event_id"] for row in result.l1_events} == {
            "live-past", "live-boundary", "archive-past", "archive-boundary",
        }
        assert result.trace["resolved_time_range"]["as_of"] == anchor
        for prefix in ("live", "archive"):
            future = await retrieval.query(replace(request, read_event_id=f"{prefix}-future"))
            assert future.l1_events == []
    finally:
        await store.shutdown()
