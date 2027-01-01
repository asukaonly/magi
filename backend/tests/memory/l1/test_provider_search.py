"""Run scoped recall through the same storage proxy and dispatcher as startup."""
from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace

import pytest

from _shared.db_schema import apply_chain_schema
from _shared.memory_stores import build_l1_store
from magi.bootstrap.sqlite_storage_provider import SqliteStorageProvider
from magi.db.storage_proxy import EventRepositoryProxy
from magi.memory.event_retrieval import EventSearchScope
from magi.memory.hybrid_retrieval.l1_handler import L1Handler
from magi.memory.hybrid_retrieval.models import L1Conditions, TimeRange
from magi.memory.l1.ports import EventChunkQuery, EventHistoryQuery, EventLexicalQuery, event_search_port
from magi_plugin_sdk.storage import StorageCall, StorageOpen
from magi_plugin_sdk.transport import decode, encode
from memory.test_clear_embedding_barrier import _DeterministicEmbeddingService
from memory.test_rrf_fusion import _make_event


class ObservedProvider(SqliteStorageProvider):
    def __init__(self, paths):
        super().__init__(paths)
        self.calls = []

    def local_history_reader(self, session_id: str) -> None:
        """Exercise the serialized plugin contract, even with a SQLite test backend."""
        return None

    async def invoke(self, request):
        self.calls.append(request)
        return decode(encode(await super().invoke(decode(encode(request)))))


@pytest.fixture
async def storage(tmp_path):
    path = tmp_path / "l1.db"
    apply_chain_schema("l1", path)
    provider = ObservedProvider(SimpleNamespace(l1_memory_db_path=path))
    opened = await provider.open(StorageOpen(domain="memory_events", center_id="test", mode="runtime"))
    assert decode(encode(opened)) == opened
    repository = EventRepositoryProxy(provider, opened)
    store = build_l1_store(
        db_path=str(path), event_repository=repository,
        embedding_service=_DeterministicEmbeddingService(), async_embeddings=False,
    )
    try:
        await store.initialize()
        yield provider, opened, store
    finally:
        await store.shutdown()
        await provider.shutdown()


def _scope(**filters):
    scope = EventSearchScope(
        user_id="me", session_id="session", event_types=["TestEvent"], source_filters=["diary"],
        domain_filters=["user_authored"], exclude_domain=None, time_start=10, time_end=20,
        l1_retrieval_scopes=None,
    )
    return {**scope, **filters}


def _event(key, content="persimmon", **changes):
    event = replace(
        _make_event(key, content=content, source="diary", timestamp=10),
        user_id="me", session_id="session", metadata_json={"source_connection_id": "phone"},
    )
    return replace(event, **changes)


async def test_proxy_applies_scope_before_lexical_phase_and_rank_limit(storage):
    provider, _, store = storage
    await store.store(_event("correct"))
    await store.store(_event("wrong", "persimmon in autumn", source="chat"))
    provider.calls.clear()
    paths = await L1Handler(store)._run_base_l1_paths(
        L1Conditions(content_query="persimmon autumn", source_filters=["diary"]),
        TimeRange(10, 20), 1, session_id="session", user_id="me", l1_retrieval_scopes=None,
    )
    assert paths.bm25_ids == paths.vector_ids == ["correct"]
    assert not paths.temporal_bm25_ids
    operations = [(call.repository, call.operation) for call in provider.calls]
    assert ("event_search", "bm25_in_scope") in operations
    assert ("event_search", "search_chunk_parents") in operations
    assert ("events", "bm25_search") not in operations

    await store.store(_event("exact", "persimmon in autumn"))
    assert not await store.bm25_search("persimmon autumn", limit=1, offset=1, scope=_scope())
    assert not await store.bm25_search("persimmon", scope=_scope(l1_retrieval_scopes=[]))


async def test_history_fts_never_materializes_owner_history_in_proxy(storage):
    provider, _, store = storage
    await store.store(_event("correct", "persimmon in autumn"))
    await store.store(_event("device", metadata_json={"source_connection_id": "laptop"}))
    await store.store(_event("other", user_id="someone"))
    await store.store(_event("end", timestamp=11))
    _, watermark = await store.history_watermark()
    await store.store(_event("late"))
    scope = EventHistoryQuery(
        user_id="me", start=10, end=11, source_type="diary", source_connection_id="phone",
        watermark=watermark,
    )
    provider.calls.clear()
    assert [key for key, _ in await store.bm25_search("persimmon", limit=1, scope=scope)] == ["correct"]
    assert not await store.bm25_search("persimmon", scope=replace(scope, seek=(10, "correct")))
    assert [call.operation for call in provider.calls] == ["bm25_in_scope"] * 2


async def test_projection_seeks_across_equal_dates_and_inside_a_parent(storage):
    provider, _, store = storage
    await store.store(_event("first", "Travel diary. " * 90))
    await store.store(_event("second"))
    await store.store(_event("foreign", user_id="another"))
    await store.store(_event("out-of-range", timestamp=21))
    await store.store(_event("deleted"))
    await store.event_repository.soft_delete_events(["deleted"], deleted_at=101)
    profile = (await store.event_repository.get("first")).event.embedding_profile_id
    through = await store.event_repository.event_scan_high_water()
    await store.store(_event("late"))
    search = event_search_port(store.event_repository)
    query = EventChunkQuery(scope=_scope(), profile_id=profile, through=through, limit=1)
    provider.calls.clear()
    found = []
    while True:
        page = await search.search_chunk_parents(query)
        assert len(page.parents) == 1
        found.extend(page.parents.items())
        if not page.next_position:
            break
        assert query.after is None or page.next_position > query.after
        query = replace(query, after=page.next_position)
    assert len(found) > 2
    assert found == [
        *((f"first::chunk-{i}", "first") for i in range(len(found) - 1)),
        ("second::chunk-0", "second"),
    ]
    targeted = replace(
        query, after=None, limit=10, chunk_ids=("foreign::chunk-0", "second::chunk-0", "late::chunk-0"),
    )
    assert (await search.search_chunk_parents(targeted)).parents == {"second::chunk-0": "second"}
    assert not (await search.search_chunk_parents(replace(targeted, profile_id="old"))).parents
    assert not (await search.search_chunk_parents(replace(targeted, scope=_scope(l1_retrieval_scopes=[])))).parents
    assert {call.operation for call in provider.calls} == {"search_chunk_parents"}


async def test_provider_without_query_capability_uses_only_the_base_contract(storage):
    provider, opened, store = storage
    await store.store(_event("target", "coding note"))
    await store.store(_event("other", "Travel", source="chat"))
    base = EventRepositoryProxy(provider, opened.model_copy(update={"capabilities": frozenset()}))
    assert event_search_port(base) is None
    store.event_repository = base
    provider.calls.clear()
    hits = await store.scoped_vector_search(query="Travel", limit=1, scope=_scope())
    assert [hit.entity_id for hit in hits] == ["target::chunk-0"]
    assert {call.operation for call in provider.calls} == {"query_events", "visible_embedding_chunk_ids"}
    assert [key for key, _ in await store.bm25_search("coding", scope=_scope())] == ["target"]
    assert all(call.repository == "events" for call in provider.calls)


async def test_capability_is_finite_typed_and_does_not_widen_event_operations(storage):
    provider, opened, store = storage
    assert event_search_port(store.event_repository) is not None
    with pytest.raises(AttributeError):
        await store.event_repository.search_chunk_parents()
    for repository, operation, arguments in (
        ("events", "bm25_in_scope", {}),
        ("event_search", "clear_events", {}),
        ("event_search", "bm25_in_scope", {"query": {"text": "test", "strict": True, "limit": 1}}),
        ("event_search", "search_chunk_parents", {"query": {
            "scope": _scope(), "through": 100, "profile_id": "test", "limit": 4097,
        }}),
    ):
        result = await provider.invoke(StorageCall(
            session_id=opened.session_id, repository=repository, operation=operation, arguments=arguments,
        ))
        assert result.error == "invalid"
    with pytest.raises(ValueError):
        EventLexicalQuery(
            text="x", strict=False, limit=1, scope=_scope(), history=EventHistoryQuery("me", watermark=1),
        )


async def test_exact_scan_continues_past_prefix_ties_and_large_parent(storage):
    import sqlite3

    provider, _, store = storage
    await store.store(_event("z", "travel"))
    await store.store(_event("a", "travel"))
    # A recovery window can have more published chunks than available vectors.
    # The two visible vectors tie, so the index prefix cannot prove the winner.
    with sqlite3.connect(provider.paths.l1_memory_db_path) as db:
        db.execute("""
            WITH RECURSIVE ids(i) AS (
                SELECT 1 UNION ALL SELECT i + 1 FROM ids WHERE i < 4096
            )
            INSERT INTO l1_event_chunks
            SELECT 'z::chunk-' || i, event_id, i, chunk_text, char_start, char_end,
                token_estimate, embedding_profile_id, created_at, updated_at
            FROM l1_event_chunks CROSS JOIN ids WHERE chunk_id='z::chunk-0'
        """)
        db.execute("UPDATE l1_event_embedding_state SET embedding_chunk_count=4097 WHERE event_id='z'")
    provider.calls.clear()
    hits = await store.scoped_vector_search(query="travel", limit=1, scope=_scope())
    assert [hit.entity_id for hit in hits] == ["a::chunk-0"]
    pages = [call.arguments["query"] for call in provider.calls if call.operation == "search_chunk_parents"]
    assert len(pages) == 3
    assert pages[0]["limit"] == 4096 and pages[0]["after"] is None
    assert sorted(pages[1]["chunk_ids"]) == ["a::chunk-0", "z::chunk-0"]
    assert pages[2]["after"][2] == 4095
    assert all(call.operation not in {"fetch_events", "query_events"} for call in provider.calls)

    hits = await store.scoped_vector_search(
        query="travel", limit=1, scope=_scope(), allows=lambda event: event["event_id"] == "z",
    )
    assert [hit.entity_id for hit in hits] == ["z::chunk-0"]


async def test_extra_excerpts_only_revisit_winning_originals(storage):
    provider, _, store = storage
    await store.store(_event("winner::nested", "Travel diary. " * 100))
    await store.store(_event("runner-up", "coding"))
    rows = await store.search_events(query="Travel", source_filters=["diary"], limit=1)
    assert [row["event_id"] for row in rows] == ["winner::nested"]
    assert len(rows[0]["matched_chunks"]) > 1
    requests = [call.arguments["event_ids"] for call in provider.calls if call.operation == "fetch_events"]
    assert requests and all(ids == ["winner::nested"] for ids in requests)


async def test_host_rejected_phase_advances_only_after_exhaustion_and_never_relaxes_strict(storage):
    from magi.memory.hybrid_retrieval.retained_scope import RetainedSourceScope

    provider, _, store = storage
    await store.store(_event("allowed", "persimmon"))
    for n in range(33):
        await store.store(_event(f"blocked-{n}", "persimmon in autumn"))
    access = RetainedSourceScope(("allowed",), lambda row: row["event_id"] == "allowed")
    handler = L1Handler(store, retained_scope=access)
    provider.calls.clear()
    assert await handler._bm25_path("persimmon autumn", 1, scope=_scope()) == ["allowed"]
    attempts = [call.arguments["query"] for call in provider.calls if call.operation == "bm25_in_scope"]
    assert any(item["offset"] for item in attempts)
    assert attempts[-1]["phase"] > 0
    assert all("authorize" not in item for item in attempts)
    assert not await handler._temporal_bm25_path("persimmon autumn", 1, scope=_scope())

    await store.store(_event("winner", "persimmon in autumn"))
    handler = L1Handler(store, retained_scope=RetainedSourceScope(
        ("both",), lambda row: row["event_id"] in {"allowed", "winner"},
    ))
    assert await handler._bm25_path("persimmon autumn", 5, scope=_scope()) == ["winner", "allowed"]
    assert await handler._temporal_bm25_path("persimmon autumn", 5, scope=_scope()) == ["winner"]


async def test_base_provider_prefix_is_bounded_and_incomplete_authorized_hits_are_explicit(storage, monkeypatch):
    from magi.memory.event_retrieval import LexicalWindowIncomplete
    from magi.memory.event_retrieval import capture_search_coverage
    from magi.memory.l1.retrieval import fts

    provider, opened, store = storage
    for n in range(8):
        await store.store(_event(f"e{n}", "persimmon", source="chat" if n else "diary"))
    store.event_repository = EventRepositoryProxy(provider, opened.model_copy(update={"capabilities": frozenset()}))
    monkeypatch.setattr(fts, "SEARCH_PAGE_SIZE", 4)
    provider.calls.clear()
    with pytest.raises(LexicalWindowIncomplete, match="lexical_prefix_budget") as failure:
        await store.bm25_search("persimmon", limit=2, scope=_scope())
    assert [key for key, _ in failure.value.hits] == ["e0"]
    assert [call.arguments["limit"] for call in provider.calls if call.operation == "bm25_search"] == [2, 4]
    with capture_search_coverage() as coverage:
        assert await L1Handler(store)._bm25_path("persimmon", 2, scope=_scope()) == ["e0"]
    assert coverage.lexical == {"lexical_prefix_budget"}
    with capture_search_coverage() as coverage:
        assert await L1Handler(store)._bm25_path("persimmon", 1, scope=_scope()) == ["e0"]
    assert not coverage.lexical


@pytest.mark.parametrize(("mode", "enabled", "vectors", "unavailable"), [
    ("local", True, True, True),
    ("remote", True, True, True),
    ("off", True, True, False),
    ("local", False, True, False),
    ("remote", True, False, False),
])
async def test_missing_service_only_degrades_configured_vector_reads(tmp_path, mode, enabled, vectors, unavailable):
    from magi.memory.event_retrieval import capture_search_coverage

    config = SimpleNamespace(
        embedding=SimpleNamespace(mode=mode, backend="sqlite_vec"),
        l1=SimpleNamespace(enabled=enabled, vectors_enabled=vectors),
    )
    store = build_l1_store(
        db_path=str(tmp_path / "events.db"), memory_config_getter=lambda: config,
        embedding_service=None,
    )
    try:
        handler = L1Handler(store)
        assert not store._vectors_enabled()
        with capture_search_coverage() as skipped:
            assert await handler._vector_path_with_details("", 2, scope=_scope()) == ([], {})
            assert await handler._vector_path_with_details("seed", 0, scope=_scope()) == ([], {})
            assert not skipped.vector
        with capture_search_coverage() as coverage:
            assert await handler._vector_path_with_details("seed", 2, scope=_scope()) == ([], {})
            assert coverage.vector == ({"vector_service_unavailable"} if unavailable else set())
    finally:
        await store.shutdown()


async def test_vector_unavailable_is_not_inferred_from_empty_hits(storage, monkeypatch):
    from unittest.mock import AsyncMock
    from magi.memory.event_retrieval import capture_search_coverage

    _, _, store = storage
    handler = L1Handler(store)
    monkeypatch.setattr(store, "_default_vector_enabled", False)
    with capture_search_coverage() as disabled:
        assert await handler._vector_path_with_details("seed", 2, scope=_scope()) == ([], {})
        assert not disabled.vector

    with monkeypatch.context() as patched:
        patched.setattr(store, "_default_vector_enabled", True)
        patched.setattr(store, "_vector_index", object())
        patched.setattr(store, "_embedding_service", AsyncMock())
        store._embedding_service.embed_text.return_value = None
        with capture_search_coverage() as missing:
            await handler._vector_path_with_details("seed", 2, scope=_scope())
            assert missing.vector == {"query_embedding_unavailable"}

    search = AsyncMock(side_effect=[OSError("unavailable"), []])
    monkeypatch.setattr(store, "scoped_vector_search", search)
    with capture_search_coverage() as failed:
        await handler._vector_path_with_details("seed", 2, scope=_scope())
        assert failed.vector == {"vector_read_failed"}
        with capture_search_coverage() as empty:
            await handler._vector_path_with_details("seed", 2, scope=_scope())
            assert not empty.vector
