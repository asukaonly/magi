"""Local exact scores retain authorization, identity, order and missing-block coverage."""

from collections import Counter
from unittest.mock import AsyncMock

import numpy as np
import pytest
import sqlite_vec

from magi.memory.embedding import sqlite_vec_scoring
from magi.memory.embedding.embedding_service import EmbeddingResult
from magi.memory.embedding.ports import LocalVectorScorer
from magi.memory.embedding.sqlite_factory import SqliteVectorIndexFactory
from magi.memory.history_signals import Similarities


def _item(key, vector, *, model="model", owner="me"):
    return {
        "entity_id": key,
        "embedding": EmbeddingResult(model, len(vector), list(vector), index_identity=model),
        "metadata": {"partition_value": owner},
    }


@pytest.fixture
async def local_index(tmp_path):
    path = str(tmp_path / "local.db")
    factory = SqliteVectorIndexFactory(l1_db_path=path, memory_db_path=path)
    index = factory.create("l1")
    assert isinstance(index, LocalVectorScorer)
    try:
        yield index
    finally:
        await factory.close()


@pytest.mark.parametrize("plan", ["dense", "scattered", "unrecognized"])
async def test_scoring_matches_raw_history_on_partial_and_partitioned_blocks(
    local_index, monkeypatch, plan,
):
    rng = np.random.default_rng(123)
    query = rng.standard_normal(32).tolist()
    vectors = rng.standard_normal((300, 32)).tolist()
    vectors[11] = [0.] * 32
    await local_index.upsert_many([
        _item(str(i), v, owner=str(i % 5) if plan == "scattered" else "me")
        for i, v in enumerate(vectors)
    ])
    await local_index.delete_entity(entity_id="3")
    # Recycle a slot for a different child. It must not enter the score or count.
    await local_index.upsert_many([_item("other", query), _item("3", query, model="old")])
    parents = {str(i): str(i // 3) for i in reversed(range(298))}
    parents["absent"] = "absent"
    raw = await local_index.get_local_vectors(
        entity_ids=list(parents), model_key="model", dimension=32,
    )
    docs = {}
    for child, parent in parents.items():
        if child in raw:
            docs.setdefault(parent, []).append(raw[child])
    expected = Similarities.build(docs).scores(query=query)
    points = AsyncMock(wraps=local_index.get_local_vectors)
    monkeypatch.setattr(local_index, "get_local_vectors", points)
    if plan == "unrecognized":
        monkeypatch.setattr(sqlite_vec_scoring, "_BLOCK_VERSION", "unknown")
    result = await local_index.score_local_vectors(
        parents=parents, model_key="model", dimension=32, query=query,
    )
    assert result.scores == expected
    assert list(result.scores) == list(expected)
    assert result.counts == Counter({parent: len(chunks) for parent, chunks in docs.items()})
    if plan == "dense" and sqlite_vec.__version__ == sqlite_vec_scoring._BLOCK_VERSION:
        points.assert_not_called()
    else:
        points.assert_awaited_once()


async def test_point_reads_reduce_every_chunk_even_across_work_units(local_index, monkeypatch):
    monkeypatch.setattr(sqlite_vec_scoring, "_MAX_CHILDREN", 2)
    await local_index.upsert_many([
        _item("a", [0., -1.]), _item("b", [1., 0.]), _item("c", [0., 2.]),
        _item("d", [0., -1.]),
    ])
    parents = {"a": "first", "b": "first", "c": "first", "d": "second"}
    result = await local_index.score_local_vectors(
        parents=parents, model_key="model", dimension=2, query=[0., 1.],
    )
    assert result.scores == {"first": 1., "second": -1.}
    assert result.counts == {"first": 3, "second": 1}
    missing = await local_index.score_local_vectors(
        parents=parents, model_key="model", dimension=3, query=[0., 1., 0.],
    )
    assert missing.scores == missing.counts == {}
    with pytest.raises(ValueError, match="dimension"):
        await local_index.score_local_vectors(
            parents=parents, model_key="model", dimension=2, query=[0.],
        )


async def test_revision_fences_local_external_and_reopened_handles(local_index, tmp_path):
    path = str(tmp_path / "local.db")
    other = SqliteVectorIndexFactory(l1_db_path=path, memory_db_path=path)
    try:
        before = await local_index.local_vector_revision()
        assert before == await local_index.local_vector_revision()
        await local_index.upsert_many([_item("a", [1., 0.])])
        inserted = await local_index.local_vector_revision()
        assert before != inserted
        await other.create("l1").delete_entity(entity_id="a")
        deleted = await local_index.local_vector_revision()
        assert inserted != deleted
        await local_index.close()
        assert deleted != await local_index.local_vector_revision()
    finally:
        await other.close()
