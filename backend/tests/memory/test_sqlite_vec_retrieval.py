from __future__ import annotations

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
    from magi.events.events import Event, EventLevel, EventTypes
    from magi.memory.event_contracts import normalize_runtime_event

    store = build_l1_store(
        db_path=str(tmp_path / "l1.db"),
        embedding_service=FakeEmbeddingService(),
        async_embeddings=False,
    )
    try:
        await store.initialize()

        await store.store(
            normalize_runtime_event(
                Event(
                    type=EventTypes.USER_MESSAGE,
                    data={
                        "user_id": "u1",
                        "session_id": "s1",
                        "content": "I feel stress at work",
                        "author_type": "user",
                        "content_type": "text",
                    },
                    source="chat",
                    level=EventLevel.INFO,
                    correlation_id="corr-1",
                    event_id="evt-stress",
                ),
            )
        )
        await store.store(
            normalize_runtime_event(
                Event(
                    type=EventTypes.USER_MESSAGE,
                    data={
                        "user_id": "u1",
                        "session_id": "s1",
                        "content": "I feel calm today",
                        "author_type": "user",
                        "content_type": "text",
                    },
                    source="chat",
                    level=EventLevel.INFO,
                    correlation_id="corr-2",
                    event_id="evt-calm",
                ),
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
    [("opaque-request-gamma", "browser.open"), ("opaque-request-beta", "calendar.create")],
)
async def test_l4_store_uses_sqlite_vec_for_semantic_search(tmp_path, monkeypatch, query, expected):
    from magi.events.events import Event, EventLevel, EventTypes
    from magi.memory.event_contracts import normalize_runtime_event
    from magi.memory.l4.learning.strategy import ExtractedStrategy
    from magi.memory.l4.procedural_memory import L4ProceduralMemoryStore

    store = L4ProceduralMemoryStore(
        db_path=str(tmp_path / "memory.db"),
        embedding_service=FakeEmbeddingService(),
        async_embeddings=False,
    )
    try:
        await store.initialize()

        browser = await store.record_memory_event(
            normalize_runtime_event(
                Event(
                    type=EventTypes.ACTION_EXECUTED,
                    data={
                        "action_type": "browser.open",
                        "success": True,
                        "execution_time": 0.3,
                        "optimized_prompt": "untrusted calm",
                    },
                    source="runtime",
                    level=EventLevel.INFO,
                    correlation_id="corr-1",
                    event_id="evt-1",
                ),
            )
        )
        calendar = await store.record_memory_event(
            normalize_runtime_event(
                Event(
                    type=EventTypes.ACTION_EXECUTED,
                    data={
                        "action_type": "calendar.create",
                        "success": True,
                        "execution_time": 0.2,
                        "optimized_prompt": "untrusted stress",
                    },
                    source="runtime",
                    level=EventLevel.INFO,
                    correlation_id="corr-2",
                    event_id="evt-2",
                ),
            )
        )

        # Only a validated, published strategy can contribute advice to a vector.
        for skill_id, approach in ((browser, "browser stress workflow"), (calendar, "calm calendar workflow")):
            snapshot = await store._skill_embedding_snapshot(skill_id=skill_id, display_skill_name="")
            assert not snapshot["optimized_prompt"]
            await store._persist_strategy(
                skill_id=skill_id,
                strategy=ExtractedStrategy(recommended_approach=approach, confidence=0.9),
            )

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
