"""Local history reads bind each authorized chunk to the selected index identity."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import numpy as np

from magi.memory.embedding.embedding_service import EmbeddingResult
from magi.memory.embedding.ports import LocalVectorReader
from magi.memory.embedding.sqlite_factory import SqliteVectorIndexFactory
from magi.memory.history_signals import Similarities
from magi.memory.l1.embeddings.search import L1EventEmbeddingSearchMixin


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
        vectors, _ = await read(host, events)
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
        after, _ = await read(host, events)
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
    from magi.memory.l1.embeddings.search import HistoryVectorSession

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
