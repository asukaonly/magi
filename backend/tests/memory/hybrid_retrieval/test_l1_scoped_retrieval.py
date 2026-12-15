"""Regression tests for applying the L1 search scope before candidate limits."""
from dataclasses import replace

from _shared.memory_stores import build_l1_store
from magi.memory.hybrid_retrieval.l1_handler import L1Handler
from magi.memory.hybrid_retrieval.models import L1Conditions, TimeRange
from magi.memory.hybrid_retrieval.retained_scope import RetainedSourceScope
from memory.test_clear_embedding_barrier import _DeterministicEmbeddingService
from memory.test_rrf_fusion import _make_event


async def test_search_uses_same_filtered_parents_before_limits_and_at_release(tmp_path):
    store = build_l1_store(
        db_path=str(tmp_path / "events.db"), embedding_service=_DeterministicEmbeddingService(),
        async_embeddings=False,
    )
    await store.initialize()
    try:
        original = replace(
            _make_event("target::old", content="opaque coding note", timestamp=10, source="journal"),
            session_id="session", user_id="owner",
        )
        await store.store(original)
        for i in range(12):
            await store.store(replace(
                original, event_id=f"new{i}", timestamp=500, source="chat", content="Travel",
            ))
        await store.store(replace(original, event_id="device", content="Travel"))
        await store.store(replace(original, event_id="other", user_id="other", content="Travel"))
        await store.store(replace(original, event_id="session", session_id="other", content="Travel"))
        handler = L1Handler(store, retained_scope=RetainedSourceScope(("selected",), lambda e: e["event_id"] != "device"))
        time = TimeRange(start=10, end=10)
        query = L1Conditions(content_query="Travel", source_filters=["journal"], limit=1)
        options = dict(session_id="session", user_id="owner")
        paths = await handler._run_base_l1_paths(query, time, 1, **options, l1_retrieval_scopes=None)
        assert paths.vector_ids == ["target::old"]
        assert paths.vector_details["target::old"]["best_chunk_id"] == "target::old::chunk-0"
        assert paths.bm25_ids == paths.temporal_bm25_ids == paths.keyword_ids == []
        assert [e["event_id"] for e in await handler.execute(query, time, **options)] == ["target::old"]
        assert not await handler.execute(query, TimeRange(end=9.99), **options)
        assert not await handler.with_l1_retrieval_scopes([]).execute(query, time, **options)

        # A still-indexed but deleted parent cannot compete in scoped search.
        await store.event_repository.soft_delete_events(["target::old"], deleted_at=501)
        assert not await handler.execute(query, time, **options)
    finally:
        await store.shutdown()


async def test_lexical_paths_refill_after_disallowed_hits(tmp_path):
    store = build_l1_store(db_path=str(tmp_path / "events.db"), vector_enabled=False)
    await store.initialize()
    try:
        await store.store(_make_event("other", content="persimmon", timestamp=20))
        await store.store(_make_event("target", content="persimmon harvested in autumn", timestamp=10))
        handler = L1Handler(store, retained_scope=RetainedSourceScope(("selected",), lambda e: e["event_id"] == "target"))
        paths = await handler._run_base_l1_paths(
            L1Conditions(content_query="persimmon"), TimeRange(1, 30), 1,
            session_id=None, user_id=None, l1_retrieval_scopes=None,
        )
        assert paths.bm25_ids == paths.temporal_bm25_ids == paths.keyword_ids == ["target"]
    finally:
        await store.shutdown()


async def test_direct_search_applies_scope_before_semantic_and_literal_limits(tmp_path, monkeypatch):
    store = build_l1_store(
        db_path=str(tmp_path / "direct.db"), embedding_service=_DeterministicEmbeddingService(),
        async_embeddings=False,
    )
    await store.initialize()
    try:
        old = _make_event("old", content="coding with persimmon in autumn", timestamp=1, source="journal")
        await store.store(old)
        for i in range(21):
            await store.store(replace(
                old, event_id=f"new{i}", timestamp=i + 2, source="chat", content="Travel",
            ))
        result = await store.search_events(query="Travel", source_filters=["journal"], limit=1)
        assert [row["event_id"] for row in result] == ["old"]
        assert result[0]["matched_chunks"][0]["chunk_id"] == "old::chunk-0"

        async def unavailable(**kwargs):
            raise TimeoutError

        monkeypatch.setattr(store, "scoped_vector_search", unavailable)
        keyword = await store.search_events(query="autumn persimmon", limit=1)
        assert [row["event_id"] for row in keyword] == ["old"]
        assert not await store.search_events(query="autumn persimmon", source_filters=["chat"], limit=1)
    finally:
        await store.shutdown()
