from __future__ import annotations

from _shared.memory_events import projected_event
from _shared.memory_stores import build_l1_store

import pytest


class FakeEmbeddingService:
    async def embed_text(self, text: str):
        from magi.memory.embedding.embedding_service import EmbeddingResult

        if text in {"opaque-request-alpha", "opaque-request-beta", "opaque-request-gamma"}:
            vector = {
                "opaque-request-alpha": [1.0, 0.0, 0.0, 0.0],
                "opaque-request-beta": [0.0, 1.0, 0.0, 0.0],
                "opaque-request-gamma": [1.0, 0.0, 1.0, 0.0],
            }[text]
            return EmbeddingResult(model_name="test-embedding", dimension=4, vector=vector)
        lowered = text.lower()
        vector = [0.0, 0.0, 0.0, 0.0]
        if "stress" in lowered:
            vector[0] = 1.0
        if "calm" in lowered:
            vector[1] = 1.0
        if "browser" in lowered:
            vector[2] = 1.0
        if not any(vector):
            vector[3] = 1.0
        return EmbeddingResult(model_name="test-embedding", dimension=4, vector=vector)

    def result_for_index(self, result, *, text_builder_version: str):
        # Mirror MemoryEmbeddingService.result_for_index; identity is enough.
        return result


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "query, expected", [("opaque-request-alpha", "evt-stress"), ("opaque-request-beta", "evt-calm")]
)
async def test_l1_store_uses_sqlite_vec_for_semantic_search(tmp_path, monkeypatch, query, expected):
    from magi.events.events import EventTypes

    store = build_l1_store(
        db_path=str(tmp_path / "l1.db"),
        embedding_service=FakeEmbeddingService(),
        async_embeddings=False,
    )
    try:
        await store.initialize()

        await store.store(
            projected_event(
                event_type=EventTypes.USER_MESSAGE, source='chat', author_type='user',
                content='I feel stress at work', user_id='u1', session_id='s1', event_id='evt-stress',
                correlation_id='corr-1',
            )
        )
        await store.store(
            projected_event(
                event_type=EventTypes.USER_MESSAGE, source='chat', author_type='user',
                content='I feel calm today', user_id='u1', session_id='s1', event_id='evt-calm',
                correlation_id='corr-2',
            )
        )

        assert store._vector_index is not None
        search_calls = []
        search = store._vector_index.distances

        async def observed_search(**kwargs):
            hits = await search(**kwargs)
            search_calls.append(hits)
            return hits

        monkeypatch.setattr(store._vector_index, "distances", observed_search)
        results = await store.search_events(query=query, user_id="u1", limit=2)

        assert len(search_calls) == 1
        assert min(hit.distance for hit in search_calls[0]) == pytest.approx(0.0)
        assert results
        assert results[0]["event_id"] == expected
        overfetched = await store.vector_search(query=query, user_id="u1", limit=5000)
        assert overfetched[0].entity_id.startswith(expected + "::")
        assert await store.vector_search(query=query, user_id="different-user", limit=5000) == []
    finally:
        await store.shutdown()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "query, expected",
    [("opaque-request-alpha", "summary-stress"), ("opaque-request-beta", "summary-calm")],
)
async def test_l3_store_uses_sqlite_vec_for_semantic_search(tmp_path, monkeypatch, query, expected):
    from magi.memory.l3.summary_store import L3SummaryStore

    store = L3SummaryStore(
        db_path=str(tmp_path / "memory.db"),
        embedding_service=FakeEmbeddingService(),
        async_embeddings=False,
    )
    try:
        await store.initialize()

        await store._store_summary(
            {
                "summary_id": "summary-stress",
                "summary_type": "temporal",
                "summary_category": "day",
                "period_start": 1.0,
                "period_end": 2.0,
                "content": "stress summary",
                "key_topics": [],
                "key_entities": [],
                "sentiment_summary": None,
                "source_event_ids": ["evt-1"],
                "source_event_count": 1,
                "importance_aggregate": 0.8,
                "event_type_distribution": {},
                "generated_by_model": "rule-summary",
                "generation_prompt": None,
                "generation_reason": "temporal:day",
                "created_at": 1.0,
                "updated_at": 1.0,
            }
        )
        await store._store_summary(
            {
                "summary_id": "summary-calm",
                "summary_type": "temporal",
                "summary_category": "day",
                "period_start": 1.0,
                "period_end": 2.0,
                "content": "calm summary",
                "key_topics": [],
                "key_entities": [],
                "sentiment_summary": None,
                "source_event_ids": ["evt-2"],
                "source_event_count": 1,
                "importance_aggregate": 0.7,
                "event_type_distribution": {},
                "generated_by_model": "rule-summary",
                "generation_prompt": None,
                "generation_reason": "temporal:day",
                "created_at": 1.0,
                "updated_at": 1.0,
            }
        )

        assert store._vector_index is not None
        search_calls = []
        search = store._vector_index.distances

        async def observed_search(**kwargs):
            hits = await search(**kwargs)
            search_calls.append(hits)
            return hits

        monkeypatch.setattr(store._vector_index, "distances", observed_search)
        results = await store.search_summaries(query=query, limit=2)

        assert len(search_calls) == 1
        assert len(search_calls[0]) == 2
        assert min(hit.distance for hit in search_calls[0]) == pytest.approx(0.0)
        assert results
        assert results[0]["summary_id"] == expected
    finally:
        await store.shutdown()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "query, expected",
    [("opaque-request-gamma", "stress.browser.open"), ("opaque-request-beta", "calm.calendar.create")],
)
async def test_l4_store_uses_sqlite_vec_for_semantic_search(tmp_path, monkeypatch, query, expected):
    from magi.events.events import EventTypes
    from magi.memory.l4.procedural_memory import L4ProceduralMemoryStore

    store = L4ProceduralMemoryStore(
        db_path=str(tmp_path / "memory.db"),
        embedding_service=FakeEmbeddingService(),
        async_embeddings=False,
    )
    try:
        await store.initialize()

        browser = await store.record_memory_event(
            projected_event(
                event_type=EventTypes.ACTION_EXECUTED, source='runtime', author_type="tool",
                content_type="tool_result", content='untrusted calm',
                source_item_id='stress.browser.open', event_id='evt-1', correlation_id='corr-1',
                metadata_json={"duration_ms": 300.0},
            )
        )
        calendar = await store.record_memory_event(
            projected_event(
                event_type=EventTypes.ACTION_EXECUTED, source='runtime', author_type="tool",
                content_type="tool_result", content='untrusted stress',
                source_item_id='calm.calendar.create', event_id='evt-2', correlation_id='corr-2',
                metadata_json={"duration_ms": 200.0},
            )
        )

        for skill_id in (browser, calendar):
            snapshot = await store._skill_embedding_snapshot(skill_id=skill_id)
            assert "optimized_prompt" not in snapshot

        assert store._vector_index is not None
        search_calls = []
        search = store._vector_index.search

        async def observed_search(**kwargs):
            hits = await search(**kwargs)
            search_calls.append(hits)
            return hits

        monkeypatch.setattr(store._vector_index, "search", observed_search)
        results = await store.query_strategies(query=query, limit=2)

        assert len(search_calls) == 1
        assert search_calls[0][0].distance == pytest.approx(0.0)
        assert results
        assert results[0]["skill_name"] == expected
    finally:
        await store.shutdown()
