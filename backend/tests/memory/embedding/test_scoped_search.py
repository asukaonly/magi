"""Constrain search to current children and spend the budget on distinct parents."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from magi.memory.embedding.embedding_service import EmbeddingResult
from magi.memory.embedding.ports import VectorSearchHit
from magi.memory.embedding.scoped_search import search_scoped_vectors
from magi.memory.embedding.sqlite_factory import SqliteVectorIndexFactory


def _point(x: float, identity: str = "active") -> EmbeddingResult:
    return EmbeddingResult("test", 2, [x, 0.0], index_identity=identity)


async def test_local_scoped_search_uses_current_partition_identity_and_every_batch(tmp_path):
    path = str(tmp_path / "vectors.db")
    factory = SqliteVectorIndexFactory(l1_db_path=path, memory_db_path=path)
    index = factory.create("l1")
    try:
        for key, owner, point in (
            ("hidden", "me", _point(0)),
            ("other", "them", _point(0)),
            ("stale", "me", _point(0, "old")),
            ("a:1", "me", _point(0.2)),
            ("a:0", "me", _point(0.1)),
            ("a:0", "me", _point(0, "old")),
            ("b:0", "me", _point(0.4)),
            ("c:0", "me", _point(0.3)),
            ("a:2", "me", _point(0.05)),
        ):
            await index.upsert(entity_id=key, embedding=point, metadata={"partition_value": owner})

        parents = {"other": "other", "stale": "stale", "a:0": "a", "a:1": "a", "b:0": "b"}
        parents.update({f"missing-{i}": "missing" for i in range(4100)})
        parents.update({"a:2": "a", "c:0": "c"})
        hits = await search_scoped_vectors(
            index, embedding=_point(0), parents=parents, partition_value="me", limit=2,
        )
        assert [hit.entity_id for hit in hits] == ["a:2", "c:0"]
        assert [hit.distance for hit in hits] == pytest.approx([0.05, 0.3])
        hits = await search_scoped_vectors(
            index, embedding=_point(0), parents=parents, partition_value="me", max_distance=0.09, limit=3,
        )
        assert [hit.entity_id for hit in hits] == ["a:2"]
        assert not await search_scoped_vectors(index, embedding=_point(0), parents={}, limit=1)
    finally:
        await factory.close()


async def test_neighbor_search_grows_until_enough_distinct_allowed_parents():
    pool = [VectorSearchHit("hidden", 0.0), *[VectorSearchHit(f"a-{i}", i / 100) for i in range(40)]]
    pool.append(VectorSearchHit("b", 1.0))
    calls = []

    async def search(**kwargs):
        calls.append(kwargs["limit"])
        assert kwargs["partition_value"] == "me"
        return pool[:kwargs["limit"]]

    parents = {**{f"a-{i}": "a" for i in range(40)}, "b": "b"}
    result = await search_scoped_vectors(
        SimpleNamespace(search=search), embedding=_point(0), parents=parents, partition_value="me", limit=2,
    )
    assert calls == [32, 64]
    assert result == [VectorSearchHit("a-0", 0.0), VectorSearchHit("b", 1.0)]


@pytest.mark.parametrize("case", ["strict", "ties", "crowded"])
async def test_sqlite_large_scope_needs_a_strict_boundary_for_early_exit(tmp_path, monkeypatch, case):
    from unittest.mock import AsyncMock

    path = str(tmp_path / "prefix.db")
    factory = SqliteVectorIndexFactory(l1_db_path=path, memory_db_path=path)
    index = factory.create("l1")
    try:
        parents = {f"missing-{i}": "absent" for i in range(4097)}
        for key, x, parent in [
            ("hidden", 0.0, None), ("another-owner", 0.0, "another-owner"),
            ("first", 0.1, "a"), ("duplicate", 0.2, "a"),
            ("winner-b", 0.5, "b"), ("winner-c", 0.5, "c"),
        ]:
            owner = "them" if key == "another-owner" else "me"
            await index.upsert(entity_id=key, embedding=_point(x), metadata={"partition_value": owner})
            if parent:
                parents[key] = parent
        for i in range(100):
            key = f"z-{i}"
            if case != "crowded":
                parents[key] = key
            value = {"strict": 0.8, "ties": 0.5, "crowded": 0.01}[case]
            await index.upsert(entity_id=key, embedding=_point(value), metadata={"partition_value": "me"})
        search = AsyncMock(wraps=index.search)
        distance = AsyncMock(wraps=index.distances)
        monkeypatch.setattr(index, "search", search)
        monkeypatch.setattr(index, "distances", distance)
        hits = await search_scoped_vectors(
            index, embedding=_point(0), parents=parents, partition_value="me", limit=2, max_distance=0.5,
        )
        assert [hit.entity_id for hit in hits] == ["first", "winner-b"]
        assert search.await_count == 1
        assert bool(distance.await_count) == (case != "strict")
    finally:
        await factory.close()
