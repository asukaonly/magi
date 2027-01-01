"""Regression tests for applying the L1 search scope before candidate limits."""
from dataclasses import replace

from _shared.memory_stores import build_l1_store
from magi.memory.hybrid_retrieval.l1_handler import L1Handler
from magi.memory.hybrid_retrieval.models import L1Conditions, TimeRange
from magi.memory.hybrid_retrieval.retained_scope import RetainedSourceScope
from magi.memory.l1.ports import EventHistoryQuery
from magi.memory.l1.retrieval.fts import _provider_search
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
        assert not await L1Handler(store, l1_retrieval_scopes=[]).execute(query, time, **options)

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


async def test_lexical_recall_refills_with_distinct_originals_inside_the_same_scope(tmp_path):
    store = build_l1_store(db_path=str(tmp_path / "scoped.db"), vector_enabled=False)
    await store.initialize()
    try:
        answer = replace(
            _make_event("answer", source="chat", content="Autumn at the pier.", timestamp=12),
            user_id="owner", session_id="s",
        )
        await store.store(answer)
        await store.store(replace(answer, event_id="question", content="Autumn persimmon?"))
        await store.store(replace(answer, event_id="foreign", user_id="else"))
        await store.store(replace(answer, event_id="session", session_id="x"))
        await store.store(replace(answer, event_id="outside", timestamp=51))
        await store.store(replace(answer, event_id="source", source="diary"))
        paths = await L1Handler(store)._run_base_l1_paths(
            L1Conditions(content_query="autumn persimmon", source_filters=["chat"]),
            TimeRange(10, 20), 5, session_id="s", user_id="owner", l1_retrieval_scopes=None,
        )
        assert paths.bm25_ids == ["question", "answer"]
        assert paths.temporal_bm25_ids == ["question"]
    finally:
        await store.shutdown()


async def test_fts_phases_filter_source_before_deciding_to_relax(tmp_path):
    store = build_l1_store(db_path=str(tmp_path / "scoped.db"), vector_enabled=False)
    await store.initialize()
    try:
        await store.store(_make_event("correct", source="diary", content="persimmon", timestamp=12))
        await store.store(_make_event("wrong", source="chat", content="persimmon in autumn", timestamp=13))
        paths = await L1Handler(store)._run_base_l1_paths(
            L1Conditions(content_query="persimmon autumn", source_filters=["diary"]),
            TimeRange(10, 20), 1, session_id=None, user_id=None, l1_retrieval_scopes=None,
        )
        assert paths.bm25_ids == ["correct"]
        assert paths.temporal_bm25_ids == []
    finally:
        await store.shutdown()


async def test_history_fts_uses_owner_connection_and_watermark_before_limit(tmp_path):
    store = build_l1_store(db_path=str(tmp_path / "history.db"), vector_enabled=False)
    await store.initialize()
    try:
        original = replace(
            _make_event("correct", source="diary", content="persimmon in autumn", timestamp=12),
            user_id="me", metadata_json={"source_connection_id": "phone"},
        )
        await store.store(original)
        await store.store(replace(
            original, event_id="device", content="persimmon", metadata_json={"source_connection_id": "laptop"},
        ))
        await store.store(replace(original, event_id="end", content="persimmon", timestamp=13))
        await store.store(replace(original, event_id="other", content="persimmon", user_id="other"))
        _, watermark = await store.history_watermark()
        await store.store(replace(original, event_id="future", content="persimmon"))
        scope = EventHistoryQuery(
            user_id="me", watermark=watermark, source_type="diary", source_connection_id="phone",
            start=12, end=13,
        )
        hits = await store.bm25_search("persimmon", limit=1, scope=scope)
        assert [key for key, _ in hits] == ["correct"]
        assert not await store.bm25_search("persimmon", scope=replace(scope, source_type="chat"))
        # The portable provider port can only filter by owner and date in FTS.
        # A stronger hit on another device must not exhaust the requested slot.
        portable = await _provider_search(
            store.event_repository, "persimmon", limit=1, scope=scope, strict=False,
        )
        assert [key for key, _ in portable] == ["correct"]
    finally:
        await store.shutdown()
