
from _shared.memory_stores import build_l1_store
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from magi.memory.event_contracts import (
    IngestTarget,
    MemoryDomain,
    MemoryEvent,
    RetentionClass,
    TomDepth,
)
from magi.memory.hybrid_retrieval.models import RetrievalPayload, RetrievalQuery
from magi.memory.hybrid_retrieval.recall_shape import FacetFilter, RecallShape
from magi.memory.hybrid_retrieval.service import HybridRetrievalService
from magi.memory.structured_recall import expand_structured_recall


def _migrated_l1_db_path(tmp_path):
    from magi.db.runner import MIGRATION_TARGETS, run_upgrade_head
    from magi.utils.runtime import RuntimePaths

    runtime_paths = RuntimePaths(base_dir=tmp_path / "runtime")
    l1_target = next(target for target in MIGRATION_TARGETS if target.name == "l1")

    run_upgrade_head(runtime_paths, targets=(l1_target,))
    return runtime_paths.l1_memory_db_path


def _event(
    event_id: str,
    *,
    source: str,
    content: str,
    timestamp: float,
    metadata_json: dict,
) -> MemoryEvent:
    return MemoryEvent(
        event_id=event_id,
        correlation_id=f"corr-{event_id}",
        timestamp=timestamp,
        created_at=timestamp,
        event_type="ExternalActivity",
        source=source,
        source_item_id=event_id,
        memory_domain=MemoryDomain.EXTERNAL_ACTIVITY,
        ingest_target=IngestTarget.L1_ONLY,
        cognition_eligible=True,
        tom_depth=TomDepth.NONE,
        retention_class=RetentionClass.PERMANENT,
        session_id="session-1",
        turn_id=None,
        user_id="user-1",
        task_id=None,
        content=content,
        author_type="external",
        content_type="observation",
        importance_score=0.5,
        level=20,
        metadata_json=metadata_json,
    )


@pytest.mark.asyncio
async def test_browser_structured_recall_uses_declared_domain_for_visit_count(tmp_path) -> None:
    db_path = _migrated_l1_db_path(tmp_path)
    store = build_l1_store(db_path=str(db_path), vector_enabled=False)
    await store.initialize()

    seed = _event(
        "evt-browser-1",
        source="browser_history",
        content="Visited Example docs.",
        timestamp=1_710_000_000.0,
        metadata_json={
            "source_facets": [
                {"name": "browser.domain", "text": "example.com"},
                {"name": "browser.title", "text": "Example docs"},
                {"name": "browser.visit_count", "numeric": 3},
            ]
        },
    )
    related = _event(
        "evt-browser-2",
        source="safari_history",
        content="Visited Example pricing.",
        timestamp=1_711_000_000.0,
        metadata_json={
            "source_facets": [
                {"name": "browser.domain", "text": "example.com"},
                {"name": "browser.title", "text": "Example pricing"},
                {"name": "browser.visit_count", "numeric": 2},
            ]
        },
    )
    other = _event(
        "evt-browser-3",
        source="browser_history",
        content="Visited Other docs.",
        timestamp=1_712_000_000.0,
        metadata_json={
            "source_facets": [
                {"name": "browser.domain", "text": "other.test"},
                {"name": "browser.visit_count", "numeric": 5},
            ]
        },
    )
    await store.store(seed)
    await store.store(related)
    await store.store(other)

    result = await expand_structured_recall(
        l1_store=store,
        request=RetrievalQuery(query="example.com 浏览过几次", query_mode="cross_session"),
        recall_shape=RecallShape(domain_hint="browser", operation="count", desired_coverage="exhaustive", filter=FacetFilter("domain", "example.com")),
        payload=RetrievalPayload(l1_events=[await store.get_event(seed.event_id)]),
    )

    assert result is not None
    assert result["domain"] == "browser"
    assert result["coverage"]["can_claim_total"] is True
    assert result["coverage"]["total_count"] == 2
    assert result["summary"]["metric_total"] == 5
    assert {item["event_id"] for item in result["items"]} == {"evt-browser-1", "evt-browser-2"}


@pytest.mark.asyncio
async def test_music_structured_recall_uses_declared_artist_for_play_count(tmp_path) -> None:
    db_path = _migrated_l1_db_path(tmp_path)
    store = build_l1_store(db_path=str(db_path), vector_enabled=False)
    await store.initialize()

    seed = _event(
        "evt-music-1",
        source="netease_music",
        content="Listened to Song A by Artist A.",
        timestamp=1_710_000_000.0,
        metadata_json={
            "source_facets": [
                {"name": "music.track", "text": "Song A"},
                {"name": "music.artist", "text": "Artist A"},
                {"name": "music.play_count", "numeric": 1},
                {"name": "music.play_duration_sec", "numeric": 180},
            ]
        },
    )
    related = _event(
        "evt-music-2",
        source="system_media",
        content="Listened to Song B by Artist A.",
        timestamp=1_711_000_000.0,
        metadata_json={
            "source_facets": [
                {"name": "music.track", "text": "Song B"},
                {"name": "music.artist", "text": "Artist A"},
                {"name": "music.play_count", "numeric": 1},
                {"name": "music.play_duration_sec", "numeric": 240},
            ]
        },
    )
    other = _event(
        "evt-music-3",
        source="netease_music",
        content="Listened to Song C by Artist B.",
        timestamp=1_712_000_000.0,
        metadata_json={
            "source_facets": [
                {"name": "music.track", "text": "Song C"},
                {"name": "music.artist", "text": "Artist B"},
                {"name": "music.play_count", "numeric": 1},
            ]
        },
    )
    await store.store(seed)
    await store.store(related)
    await store.store(other)

    result = await expand_structured_recall(
        l1_store=store,
        request=RetrievalQuery(query="Artist A 听过几次", query_mode="cross_session"),
        recall_shape=RecallShape(
            domain_hint="music", operation="count", desired_coverage="exhaustive", filter=FacetFilter("artist", "Artist A")
        ),
        payload=RetrievalPayload(l1_events=[await store.get_event(seed.event_id)]),
    )

    assert result is not None
    assert result["domain"] == "music"
    assert result["coverage"]["can_claim_total"] is True
    assert result["coverage"]["total_count"] == 2
    assert result["summary"]["metric_total"] == 2
    assert result["summary"]["duration_total_sec"] == 420
    assert {item["event_id"] for item in result["items"]} == {"evt-music-1", "evt-music-2"}


@pytest.mark.asyncio
async def test_service_attaches_generic_structured_recall(tmp_path) -> None:
    db_path = _migrated_l1_db_path(tmp_path)
    store = build_l1_store(db_path=str(db_path), vector_enabled=False)
    await store.initialize()

    seed = _event(
        "evt-browser-1",
        source="browser_history",
        content="Visited Example docs.",
        timestamp=1_710_000_000.0,
        metadata_json={
            "source_facets": [
                {"name": "browser.domain", "text": "example.com"},
                {"name": "browser.visit_count", "numeric": 3},
            ]
        },
    )
    related = _event(
        "evt-browser-2",
        source="browser_history",
        content="Visited Example pricing.",
        timestamp=1_711_000_000.0,
        metadata_json={
            "source_facets": [
                {"name": "browser.domain", "text": "example.com"},
                {"name": "browser.visit_count", "numeric": 2},
            ]
        },
    )
    await store.store(seed)
    await store.store(related)

    svc = HybridRetrievalService.__new__(HybridRetrievalService)
    svc._memory = SimpleNamespace(
        l1=store,
        l2=SimpleNamespace(
            db_path=str(db_path),
            active_correction_evidence_event_ids=AsyncMock(return_value=set()),
        ),
    )

    payload = await svc._apply_structured_recall(
        request=RetrievalQuery(query="example.com 浏览过几次", query_mode="cross_session"),
        recall_shape=RecallShape(domain_hint="browser", operation="count", desired_coverage="exhaustive", filter=FacetFilter("domain", "example.com")),
        payload=RetrievalPayload(l1_events=[await store.get_event(seed.event_id)]),
    )

    assert payload.trace["structured_recall"] == "browser"
    assert payload.structured_results[0]["summary"]["metric_total"] == 5


@pytest.mark.asyncio
async def test_service_structured_recall_excludes_corrected_l1_events(tmp_path) -> None:
    db_path = _migrated_l1_db_path(tmp_path)
    store = build_l1_store(db_path=str(db_path), vector_enabled=False)
    await store.initialize()
    corrected = _event(
        "evt-browser-corrected",
        source="browser_history",
        content="Visited Example docs.",
        timestamp=1_710_000_000.0,
        metadata_json={
            "source_facets": [
                {"name": "browser.domain", "text": "example.com"},
                {"name": "browser.visit_count", "numeric": 3},
            ]
        },
    )
    await store.store(corrected)
    svc = HybridRetrievalService.__new__(HybridRetrievalService)
    svc._memory = SimpleNamespace(
        l1=store,
        l2=SimpleNamespace(
            db_path=str(db_path),
            active_correction_evidence_event_ids=AsyncMock(
                return_value={"evt-browser-corrected"}
            ),
        ),
    )

    payload = await svc._apply_structured_recall(
        request=RetrievalQuery(
            query="example.com 浏览过几次",
            query_mode="cross_session",
        ),
        recall_shape=RecallShape(domain_hint="browser", operation="count", desired_coverage="exhaustive", filter=FacetFilter("domain", "example.com")),
        payload=RetrievalPayload(l1_events=[]),
    )

    assert payload.structured_results == []
    assert payload.trace["structured_recall"] == "miss"
    assert payload.trace["structured_recall_correction_governance"] == "applied"
    assert payload.trace["structured_recall_correction_governance_dropped_count"] == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(("query", "expression"), [
    ("How many browser visits to example.com in the last 7 days?", "last 7 days"),
    ("过去7天我浏览 example.com 多少次？", "过去7天"),
])
async def test_count_window_reaches_structured_source_only_with_a_bound_operation(
    tmp_path, ensure_memory_schema, query, expression,
) -> None:
    import json
    import time
    from magi.memory.hybrid_retrieval.models import RetrievalConfig

    memory_db_path = tmp_path / "memory.db"
    ensure_memory_schema("memory_shared", memory_db_path)
    store = build_l1_store(db_path=str(_migrated_l1_db_path(tmp_path)), vector_enabled=False)
    await store.initialize()
    now = time.time()
    try:
        for days, visits in ((1, 3), (6, 2), (9, 19)):
            await store.store(_event(
                f"visit-{days}", source="browser_history", content="Visited example.com.",
                timestamp=now - days * 86400,
                metadata_json={"source_facets": [
                    {"name": "browser.domain", "text": "example.com"},
                    {"name": "browser.visit_count", "numeric": visits},
                ]},
            ))
        memory = SimpleNamespace(
            l1=store, l0=None, l2=None, l3=None, l4=None, memory_db_path=str(memory_db_path),
        )
        request = RetrievalQuery(query=query, user_id="user-1")
        offline = HybridRetrievalService(memory, config=RetrievalConfig(intent_decider_llm_enabled=False))
        plain = await offline.query(request)
        assert plain.trace["intent_source"] == "rule_fallback"
        assert not plain.structured_results and not plain.trace["resolved_time_range"]

        async def intent(**kwargs):
            assert kwargs["event_context"]["request_kind"] == "memory:hybrid_retrieval_intent"
            return json.dumps({
                "query_mode": "event_stream", "content_query": "example.com",
                "recall_shape": {"operation": "count", "domain_hint": "browser",
                                 "filter": {"by": "domain", "value": "example.com"}},
                "query_temporal": {"kind": "rolling_window", "raw_expression": expression, "unit": "day", "count": 7},
            })

        service = HybridRetrievalService(
            memory, config=RetrievalConfig(query_expansion_enabled=False), llm_provider_bridge=SimpleNamespace(chat=intent),
        )
        payload = await service.query(request)
        assert payload.trace["intent_source"] == "llm"
        result, = payload.structured_results
        assert result["summary"]["metric_total"] == 5
        assert {row["event_id"] for row in result["items"]} == {"visit-1", "visit-6"}
    finally:
        await store.shutdown()


@pytest.mark.asyncio
async def test_foreign_source_uses_declared_facets_and_respects_requested_scope(tmp_path):
    store = build_l1_store(db_path=str(_migrated_l1_db_path(tmp_path)), vector_enabled=False)
    await store.initialize()
    try:
        for source in ("new_reader", "another_reader"):
            await store.store(_event(
                source, source=source, content="Opaque text", timestamp=1_710_000_000.0,
                metadata_json={"source_facets": [
                    {"name": "browser.domain", "text": "example.org"},
                    {"name": "browser.visit_count", "numeric": 4},
                ]},
            ))
        store.rebuild_source_facets = AsyncMock(side_effect=AssertionError("unexpected online rebuild"))
        for sources, cutoff, expected in (
            ([], None, 8), (["new_reader"], None, 4), (["missing"], None, None),
            ([], 1_710_000_000, 8), ([], 1_709_999_999, None),
        ):
            result = await expand_structured_recall(
                l1_store=store,
                request=RetrievalQuery(query="example.org", user_id="user-1", source_filters=sources,
                                       time_range={"as_of": cutoff} if cutoff is not None else {}),
                recall_shape=RecallShape(domain_hint="browser", operation="count", desired_coverage="exhaustive", filter=FacetFilter("domain", "example.org")),
                payload=RetrievalPayload(),
            )
            if expected is None:
                assert result is None
            else:
                assert result["summary"]["metric_total"] == expected
        store.rebuild_source_facets.assert_not_awaited()
    finally:
        await store.shutdown()


@pytest.mark.asyncio
@pytest.mark.parametrize("limited", [False, True])
async def test_updates_and_truncated_windows_do_not_prove_totals(limited):
    from magi.memory.tool_context_historical import _render_structured_results

    facets = [{"name": "music.artist", "text": "Alice"}]
    if limited:
        facets.append({"name": "music.play_count", "numeric": 2})
    seed = _event("song", source="new_music", content="Playing", timestamp=100.0,
                  metadata_json={"source_facets": facets}).to_dict()
    seed["l1_retrieval_scope"] = "fact_authoritative"
    rows = [dict(seed, event_id=str(i)) for i in range(1001 if limited else 1)]
    store = SimpleNamespace(find_events_by_source_facets=AsyncMock(return_value=rows))
    result = await expand_structured_recall(
        l1_store=store, request=RetrievalQuery(query="Alice", user_id="user-1"),
        recall_shape=RecallShape(domain_hint="music", operation="count", desired_coverage="exhaustive", filter=FacetFilter("artist", "Alice")),
        payload=RetrievalPayload(l1_events=[seed]),
    )
    assert result["coverage"]["kind"] == "partial"
    assert result["coverage"]["can_claim_total"] is False
    assert result["coverage"]["reason"] == ("facet_window_limit" if limited else "missing_metric")
    if not limited:
        assert result["summary"]["metric_total"] is None
    rendered = _render_structured_results([result], max_items=3, can_claim_total=True)
    assert "Partial evidence" in rendered
    assert "Total plays" not in rendered
