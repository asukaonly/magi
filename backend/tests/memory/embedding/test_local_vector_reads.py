"""Local history reads bind each authorized chunk to the selected index identity."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import numpy as np

from magi.memory.embedding.embedding_service import EmbeddingResult
from magi.memory.embedding.ports import LocalScores, LocalVectorReader
from magi.memory.embedding.sqlite_factory import SqliteVectorIndexFactory
from magi.memory.history_signals import Similarities
from magi.memory.l1.embeddings.search import HistoryVectorSession, L1EventEmbeddingSearchMixin


async def test_local_history_reads_only_visible_vectors_without_reusing_stale_rows(tmp_path):
    path = str(tmp_path / "vectors.db")
    factory = SqliteVectorIndexFactory(l1_db_path=path, memory_db_path=path)
    index = factory.create("l1")
    assert isinstance(index, LocalVectorReader)
    profile = SimpleNamespace(profile_id="current", identity_kind="local", dimension=2)
    visible = AsyncMock(return_value={"x:0", "x:1", "y:0", "z:0"})
    host = SimpleNamespace(
        _embedding_service=SimpleNamespace(get_active_profile=AsyncMock(return_value=profile)),
        _vector_index=index,
        _retained_vectors=None,
        _vectors_enabled=lambda: True,
        event_repository=SimpleNamespace(visible_embedding_chunk_ids=visible),
        _chunk_id_for_event=lambda key, n: f"{key}:{n}",
    )
    events = [
        {"event_id": "x", "embedding_chunk_count": 2},
        {"event_id": "y", "embedding_chunk_count": 1},
        {"event_id": "z", "embedding_chunk_count": 1},
        {"event_id": "hidden", "embedding_chunk_count": 1},
        {"event_id": "archive", "embedding_chunk_count": 1, "archived": True},
    ]
    try:
        # Insert out of event and chunk order, with competing model identities.
        for key, identity, vector in (
            ("y:0", "current", [0.0, 2.0]),
            ("z:0", "old", [0.0, 2.0]),
            ("x:1", "current", [3.0, 0.0]),
            ("x:0", "current", [0.0, 1.0]),
            ("x:0", "old", [1.0, 0.0]),
            ("hidden:0", "current", [1.0, 1.0]),
        ):
            await index.upsert(
                entity_id=key,
                embedding=EmbeddingResult("model", len(vector), vector, index_identity=identity),
                metadata={"partition_value": "owner"},
            )
        read = L1EventEmbeddingSearchMixin.history_vectors
        vectors, _ = await read(host, events, encode_missing=False)
        visible.assert_awaited_once_with(["x:0", "x:1", "y:0", "z:0", "hidden:0"])
        assert list(vectors) == ["x", "y"]
        assert all(
            chunk.dtype == np.float32 and not chunk.flags.writeable and not chunk.flags.owndata
            for chunks in vectors.values() for chunk in chunks
        )
        assert Similarities.build(vectors).scores(query=[1, 0]) == {"x": 1.0, "y": 0.0}
        np.testing.assert_array_equal(vectors["x"], [[0.0, 1.0], [3.0, 0.0]])
        assert not await index.get_local_vectors(entity_ids=["x:0"], model_key="current", dimension=3)
        await index.delete_entity(entity_id="x:1")
        visible.return_value = {"x:0", "x:1"}
        after, _ = await read(host, events, encode_missing=False)
        assert Similarities.build(after).scores(query=[1, 0]) == {"x": 0.0}
    finally:
        await factory.close()


async def test_generic_vector_reads_are_never_used_for_owner_history():
    generic = SimpleNamespace(local_vector_reads=True, get_vectors=AsyncMock())
    service = SimpleNamespace(get_active_profile=AsyncMock())
    host = SimpleNamespace(
        _embedding_service=service,
        _vector_index=generic,
        _vectors_enabled=lambda: True,
    )
    events = [{"event_id": "x", "embedding_chunk_count": 1}]
    assert await L1EventEmbeddingSearchMixin.history_vectors(host, events, query="query") == ({}, None)
    service.get_active_profile.assert_not_awaited()
    generic.get_vectors.assert_not_awaited()


async def test_history_vectors_reuse_one_encoding_and_read_past_long_documents():
    profile = SimpleNamespace(profile_id="current", identity_kind="local", dimension=2)
    encode = AsyncMock(return_value=EmbeddingResult("model", 2, [1., 0.]))
    service = SimpleNamespace(
        get_active_profile=AsyncMock(return_value=profile), embed_local_query=encode,
        result_for_index=lambda *a, **kw: SimpleNamespace(index_identity="current"),
    )
    calls = []

    async def lookup(*, entity_ids, **kwargs):
        calls.append(len(entity_ids))
        return {key: [1., 0.] if key == "book:8192" else [0., 1.] for key in entity_ids}

    host = SimpleNamespace(
        _embedding_service=service, _vectors_enabled=lambda: True,
        _vector_index=SimpleNamespace(local_vector_reads=True, get_local_vectors=lookup),
        event_repository=SimpleNamespace(visible_embedding_chunk_ids=AsyncMock(side_effect=set)),
        _chunk_id_for_event=lambda key, n: f"{key}:{n}",
    )
    read = L1EventEmbeddingSearchMixin.history_vectors
    session = HistoryVectorSession("topic")
    rows = [{"event_id": "book", "embedding_chunk_count": 8193}]
    vectors, query = await read(host, rows, query="topic", session=session)
    assert sum(calls) == 8193 and max(calls) <= 500
    assert Similarities.build(vectors).scores(query=query) == {"book": 1.}
    other = [{"event_id": "older", "embedding_chunk_count": 1}]
    assert (await read(host, other, query="topic", session=session))[1] == query
    profile.profile_id = "next"
    assert await read(host, other, query="topic", session=session) == ({}, None)
    encode.assert_awaited_once_with("topic")


def _scoring_host(index):
    profile = SimpleNamespace(profile_id="current", identity_kind="local", dimension=2)
    service = SimpleNamespace(
        get_active_profile=AsyncMock(return_value=profile),
        embed_local_query=AsyncMock(return_value=EmbeddingResult("model", 2, [1., 0.])),
        result_for_index=lambda *a, **kw: SimpleNamespace(index_identity="current"),
    )
    host = SimpleNamespace(
        _embedding_service=service, _vectors_enabled=lambda: True,
        _vector_index=index, _retained_vectors=None,
        event_repository=SimpleNamespace(visible_embedding_chunk_ids=AsyncMock(side_effect=set)),
        _chunk_id_for_event=lambda key, n: f"{key}:{n}",
    )
    return host, profile


async def test_pushdown_matches_raw_coverage_and_never_promotes_filtered_children(tmp_path):
    path = str(tmp_path / "vectors.db")
    factory = SqliteVectorIndexFactory(l1_db_path=path, memory_db_path=path)
    index = factory.create("l1")
    host, profile = _scoring_host(index)
    visible = host.event_repository.visible_embedding_chunk_ids
    visible.side_effect = lambda keys: {"x:0", "outside:0", "y:0", "z:0"}
    session = HistoryVectorSession("topic")
    score = L1EventEmbeddingSearchMixin.score_history_batch
    prechecked = L1EventEmbeddingSearchMixin.score_visible_history_chunks
    revision = L1EventEmbeddingSearchMixin.history_vector_revision
    events = [
        {"event_id": "x", "embedding_chunk_count": 2},
        {"event_id": "y", "embedding_chunk_count": 1},
        {"event_id": "z", "embedding_chunk_count": 1},
    ]
    try:
        await index.upsert_many([
            {
                "entity_id": key,
                "embedding": EmbeddingResult("model", 2, vector, index_identity="current"),
                "metadata": {"partition_value": "owner"},
            }
            for key, vector in (
                ("x:0", [0., 1.]), ("x:1", [1., 0.]), ("outside:0", [1., 0.]), ("y:0", [-2., 0.]),
            )
        ])
        stamp = await revision(host)
        assert stamp[:2] == ("current", 2)
        assert await score(host, events, session=session) == ({"x": 0., "y": -1.}, "partial")
        assert await score(host, events[2:], session=session) == ({}, "unavailable")
        assert await score(host, events[1:2], session=session) == ({"y": -1.}, "available")
        absent = {"event_id": "empty", "embedding_chunk_count": 0}
        assert await score(host, [events[1], absent], session=session) == ({"y": -1.}, "partial")
        assert await score(host, [events[1], {"archived": True}], session=session) is None
        visible.reset_mock()
        assert await prechecked(host, {"x:0": "x"}, session=session) == ({"x": 0.}, "available")
        singles = L1EventEmbeddingSearchMixin.score_visible_history_singles
        values, state = await singles(host, ("x", "z", "y"), session=session)
        assert state == "partial"
        np.testing.assert_array_equal(values, [0., np.nan, -1.])
        assert (await singles(host, ("z",), session=session))[1] == "unavailable"
        assert (await singles(host, ("y",), session=session))[1] == "available"
        visible.assert_not_awaited()
        profile.profile_id = "another"
        assert await revision(host) != stamp
        assert await score(host, events, session=session) == ({}, "unavailable")
        host._embedding_service.embed_local_query.assert_awaited_once_with("topic")
        profile.identity_kind = "remote"
        assert await revision(host) is None
        assert await score(host, events, session=HistoryVectorSession("fresh")) == ({}, "unavailable")
        values, state = await singles(host, ("x", "y"), session=HistoryVectorSession("fresh"))
        assert state == "unavailable" and np.isnan(values).all()
        host._embedding_service.embed_local_query.assert_awaited_once_with("topic")
    finally:
        await factory.close()


async def test_pushdown_keeps_late_chunks_and_requires_explicit_local_capability():
    async def score(*, parents, **kwargs):
        assert len(parents) <= 2048
        return LocalScores({"doc": float("doc:8192" in parents)}, {"doc": len(parents)})

    index = SimpleNamespace(
        local_vector_reads=False, get_local_vectors=AsyncMock(), score_local_vectors=AsyncMock(side_effect=score),
        local_vector_revision=AsyncMock(return_value=None),
    )
    host, _ = _scoring_host(index)
    session = HistoryVectorSession("topic")
    events = [{"event_id": "doc", "embedding_chunk_count": 8193}]
    method = L1EventEmbeddingSearchMixin.score_history_batch
    assert await method(host, events, session=session) is None
    index.score_local_vectors.assert_not_awaited()
    host._embedding_service.get_active_profile.assert_not_awaited()
    index.local_vector_reads = True
    assert await L1EventEmbeddingSearchMixin.score_visible_history_singles(
        host, ("x",), session=session,
    ) is None
    assert await method(host, events, session=session) == ({"doc": 1.}, "available")
    assert await L1EventEmbeddingSearchMixin.history_vector_revision(host) is None
    assert max(len(call.args[0]) for call in host.event_repository.visible_embedding_chunk_ids.await_args_list) <= 500
    index.get_local_vectors.assert_not_awaited()
