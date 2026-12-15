"""Local exact scores retain authorization, identity, order and missing-block coverage."""

from collections import Counter
import sqlite3
import sys
from unittest.mock import AsyncMock

import numpy as np
import pytest
import sqlite_vec

from magi.memory.embedding import sqlite_vec_blocks, sqlite_vec_scoring
from magi.memory.embedding.embedding_service import EmbeddingResult
from magi.memory.embedding.ports import LocalVectorScorer
from magi.memory.embedding.sqlite_factory import SqliteVectorIndexFactory
from magi.memory.history_signals import Similarities

_DENSE_LAYOUT = sqlite_vec.__version__ == sqlite_vec_blocks._BLOCK_VERSION and sys.byteorder == "little"


@pytest.mark.parametrize("dimension", [13, 100, 128, 384, 512, 1536])
def test_identical_cosines_do_not_depend_on_page_size_or_position(dimension):
    rng = np.random.default_rng(4848)
    rows = rng.standard_normal((1000, dimension), dtype=np.float32)
    query = rows[0].tolist()
    rows[245] = rows[0]
    rows[-1] = rows[0]

    def scores(indices):
        return Similarities.build({str(i): [rows[i]] for i in indices}).scores(query=query)

    expected = scores(range(1000))
    assert expected["0"] == expected["245"] == expected["999"]
    assert expected == scores(reversed(range(1000)))
    assert expected == {**scores(range(1)), **scores(range(1, 231)), **scores(range(231, 1000))}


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
        monkeypatch.setattr(sqlite_vec_blocks, "_BLOCK_VERSION", "unknown")
    result = await local_index.score_local_vectors(
        parents=parents, model_key="model", dimension=32, query=query,
    )
    assert result.scores == expected
    assert list(result.scores) == list(expected)
    assert result.counts == Counter({parent: len(chunks) for parent, chunks in docs.items()})
    if plan == "dense" and _DENSE_LAYOUT:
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


async def test_ordered_reads_preserve_holes_and_share_exact_parent_scores(local_index, monkeypatch):
    monkeypatch.setattr(sqlite_vec_scoring, "_MAX_CHILDREN", 256)
    rng = np.random.default_rng(135)
    rows = rng.standard_normal((300, 16), dtype=np.float32)
    await local_index.upsert_many([_item(str(i), vector) for i, vector in enumerate(rows)])
    ids = [str(i) for i in reversed(range(310))]
    ids.insert(100, "middle")
    ids.append("last")
    for q in rows[:2]:
        params = {"model_key": "model", "dimension": 16, "query": q.tolist()}
        values, present = await local_index.score_ordered_vectors(entity_ids=ids, **params)
        raw = await local_index.score_local_vectors(parents={key: key for key in ids}, **params)
        assert present == 300
        assert values.dtype == np.float32
        np.testing.assert_array_equal(values, [raw.scores.get(key, np.nan) for key in ids])
        assert np.isnan(values[100]) and np.isnan(values[-1])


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


@pytest.mark.skipif(not _DENSE_LAYOUT, reason="Only the bundled layout has physical read plans")
async def test_layout_reuse_checks_registry_writes_even_if_slots_and_vectors_are_unchanged(
    local_index, tmp_path, monkeypatch,
):
    await local_index.upsert_many([_item(str(i), [0., float(i + 1)]) for i in range(300)])
    parents = {str(i): str(i) for i in reversed(range(300))}
    reuse = AsyncMock(wraps=sqlite_vec_blocks._reuse)
    monkeypatch.setattr(sqlite_vec_blocks, "_reuse", reuse)

    async def score(parents, query):
        return await local_index.score_local_vectors(
            parents=parents, model_key="model", dimension=2, query=query,
        )

    initial = await score(parents, [1., 0.])
    assert max(initial.scores.values()) == 0.
    reuse.assert_not_awaited()
    second = await score(parents, [0., 1.])
    assert min(second.scores.values()) == 1.
    reuse.assert_awaited_once()
    # A changed parent mapping must be reduced anew, even for the very same child IDs.
    grouped = await score(dict.fromkeys(parents, "one"), [0., 1.])
    assert grouped.counts == {"one": 300}
    assert grouped.scores == {"one": 1.}
    # The old physical row still exists. A stale offset cache would expose this
    # child after its registry entry has been rebound to another document.
    db = local_index._require_db()
    await db.execute("UPDATE l1_event_chunk_vectors SET chunk_id='outside' WHERE chunk_id='0'")
    await db.commit()
    changed = await score(parents, [0., 1.])
    assert len(changed.scores) == 299 and "0" not in changed.scores
    parents.pop("0")
    await score(parents, [0., 1.])
    external = sqlite3.connect(tmp_path / "local.db")
    try:
        external.execute("UPDATE l1_event_chunk_vectors SET chunk_id='elsewhere' WHERE chunk_id='1'")
        external.commit()
    finally:
        external.close()
    changed = await score(parents, [0., 1.])
    assert len(changed.scores) == 298 and "1" not in changed.scores


@pytest.mark.skipif(not _DENSE_LAYOUT, reason="Only the bundled layout has physical read plans")
async def test_layout_lru_bounds_and_ordered_identity(local_index, monkeypatch):
    monkeypatch.setattr(sqlite_vec_blocks, "_MAX_LOCATIONS", 300)
    await local_index.upsert_many([_item(str(i), [i, 1.]) for i in range(256)])
    reuse = AsyncMock(wraps=sqlite_vec_blocks._reuse)
    monkeypatch.setattr(sqlite_vec_blocks, "_reuse", reuse)
    forward = {str(i): str(i) for i in range(256)}
    reverse = dict(reversed(list(forward.items())))
    for parents in [forward, reverse, forward, forward]:
        result = await local_index.score_local_vectors(
            parents=parents, model_key="model", dimension=2, query=[1., 0.],
        )
        assert list(result.scores) == list(parents)
        assert result.scores["0"] == 0. and result.scores["255"] > .99
    reuse.assert_awaited_once()
