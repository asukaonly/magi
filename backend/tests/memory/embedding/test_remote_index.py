"""Remote failures, immutable records and rebuild fences using the real journal."""

import asyncio
import math
import os

import pytest

from magi.config.memory_models import ChromaVectorSettings
from magi.memory.embedding.chroma_client import ChromaVectorClient
from magi.memory.embedding.embedding_service import EmbeddingResult
from magi.memory.embedding.ports import EmbeddingRebuildIdentityChangedError
from magi.memory.embedding.remote_index import RemoteVectorHit, RemoteVectorIndex
from magi.memory.embedding.scoped_search import search_scoped_vectors
from magi.memory.embedding.sqlite_projection import SqliteVectorProjectionRepository


class FakeRemote:
    def __init__(self):
        self.data = {}
        self.fail = False
        self.attempted = []

    async def apply(self, operation):
        self.attempted.append(operation)
        if self.fail:
            raise TimeoutError("Remote outcome is unknown")
        if operation.kind == "upsert":
            self.data.setdefault(operation.collection_id, {})[operation.record_id] = (
                operation.payload
            )
        elif operation.kind == "delete":
            self.data.get(operation.collection_id, {}).pop(operation.record_id, None)
        else:
            self.data.pop(operation.collection_id, None)

    async def search(self, collection, vector, limit, partition, *, record_ids=None):
        hits = [
            RemoteVectorHit(key, value["entity_id"], math.dist(vector, value["vector"]))
            for key, value in self.data.get(collection, {}).items()
            if (record_ids is None or key in record_ids)
            and (partition is None or value["metadata"].get("partition_value") == partition)
        ]
        return sorted(hits, key=lambda hit: hit.distance)[:limit]

    async def vectors(self, collection, record_ids):
        return {
            key: value["vector"]
            for key, value in self.data.get(collection, {}).items()
            if key in record_ids
        }

    async def reconcile(self, collection, current_ids):
        if current_ids is None:
            self.data.pop(collection, None)
        else:
            current = await current_ids(list(self.data.get(collection, {})))
            self.data[collection] = {
                key: value
                for key, value in self.data.get(collection, {}).items()
                if key in current
            }


def embedding(value=1.0, model="test"):
    return EmbeddingResult(model_name=model, dimension=2, vector=[value, 0.0])


@pytest.fixture
async def setup_index(tmp_path, ensure_db_schema):
    path = str(tmp_path / "memory.db")
    ensure_db_schema("memory_shared", path)
    repository = SqliteVectorProjectionRepository(path)
    remote = FakeRemote()
    indexes = []

    def create(client=remote, *, retry_interval=3600, **options):
        index = RemoteVectorIndex(
            namespace="l1",
            backend_identity="test-server",
            repository=repository,
            client=client,
            retry_interval=retry_interval,
            **options,
        )
        indexes.append(index)
        return index

    yield create, remote, repository
    for index in indexes:
        await index.clear()
        await index.close()


@pytest.mark.asyncio
async def test_restart_replays_durable_intent_without_reembedding(setup_index):
    create, remote, repository = setup_index
    index = create()
    remote.fail = True
    with pytest.raises(TimeoutError):
        await index.upsert(entity_id="event", embedding=embedding())
    await index.close()
    remote.fail = False
    recovered = create()
    await recovered.flush()
    assert await repository.pending("l1") == []
    assert await recovered.get_vectors(entity_ids=["event"]) == {"event": [1.0, 0.0]}


@pytest.mark.asyncio
async def test_late_superseded_write_is_invisible_and_reconciled(setup_index):
    create, remote, repository = setup_index
    index = create()
    remote.fail = True
    with pytest.raises(TimeoutError):
        await index.upsert(entity_id="event", embedding=embedding(1))
    late = remote.attempted[-1]
    remote.fail = False
    await index.upsert(entity_id="event", embedding=embedding(5))
    await remote.apply(late)
    hits = await index.search(embedding=embedding(1), limit=5)
    assert [(hit.entity_id, hit.distance) for hit in hits] == [("event", 4.0)]
    await index.flush()
    collection = (await repository.current("l1"))[0].collection_id
    assert len(remote.data[collection]) == 1


@pytest.mark.asyncio
async def test_deleted_and_cleared_late_writes_never_reappear(setup_index):
    create, remote, repository = setup_index
    index = create()
    await index.upsert(entity_id="deleted", embedding=embedding())
    late_delete = remote.attempted[-1]
    await index.delete_entity(entity_id="deleted")
    await remote.apply(late_delete)
    assert await index.search(embedding=embedding(), limit=2) == []
    await index.upsert(entity_id="cleared", embedding=embedding())
    late_clear = remote.attempted[-1]
    await index.clear()
    await remote.apply(late_clear)
    await index.close()
    recovered = create()
    await recovered.flush()
    assert await recovered.search(embedding=embedding(), limit=2) == []
    assert late_clear.collection_id not in remote.data
    assert await repository.current("l1") == []


@pytest.mark.asyncio
async def test_rebuild_preserves_newer_ingestion_and_old_models_on_failure(setup_index):
    create, _, _ = setup_index
    index = create()
    await index.upsert(entity_id="event", embedding=embedding(1, "old"))
    release = asyncio.Event()
    started = asyncio.Event()

    async def rebuild():
        async with index.rebuild_session():
            started.set()
            await release.wait()
            await index.upsert(entity_id="event", embedding=embedding(2, "new"))

    task = asyncio.create_task(rebuild())
    await started.wait()
    await index.upsert(entity_id="event", embedding=embedding(3, "old"))
    release.set()
    await task
    assert await index.get_vectors(entity_ids=["event"], model_key="old") == {"event": [3.0, 0.0]}
    assert await index.get_vectors(entity_ids=["event"], model_key="new") == {}
    with pytest.raises(RuntimeError, match="Abort"):
        async with index.rebuild_session():
            await index.upsert(entity_id="event", embedding=embedding(4, "new"))
            raise RuntimeError("Abort")
    assert await index.get_vectors(entity_ids=["event"], model_key="old")
    async with index.rebuild_session():
        await index.upsert(entity_id="event", embedding=embedding(5, "new"))
    assert await index.get_vectors(entity_ids=["event"], model_key="old") == {}


@pytest.mark.asyncio
async def test_clear_fences_active_rebuild_and_model_switch_fails_closed(setup_index):
    create, _, _ = setup_index
    index = create()
    async with index.rebuild_session():
        await index.upsert(entity_id="event", embedding=embedding())
        await index.clear()
        await index.upsert(entity_id="event", embedding=embedding())
    assert await index.get_vectors(entity_ids=["event"]) == {}
    with pytest.raises(EmbeddingRebuildIdentityChangedError):
        async with index.rebuild_session():
            await index.upsert(entity_id="event", embedding=embedding())
            await index.upsert(entity_id="other", embedding=embedding(model="different"))


@pytest.mark.asyncio
async def test_rejected_rebuild_publication_preserves_prior_model(setup_index):
    create, _, _ = setup_index
    index = create()
    await index.upsert(entity_id="event", embedding=embedding(model="old"))
    async with index.rebuild_session():
        await index.upsert(entity_id="event", embedding=embedding(model="new"))
        await index.delete_embedding(entity_id="event", embedding=embedding(model="new"))
    assert await index.get_vectors(entity_ids=["event"], model_key="old")


@pytest.mark.asyncio
async def test_source_visibility_owns_orphan_pruning(setup_index):
    create, _, _ = setup_index
    index = create()
    for entity_id in ["a", "b", "c"]:
        await index.upsert(entity_id=entity_id, embedding=embedding())

    async def visible(ids):
        return set(ids) & {"b"}

    assert await index.prune_orphans(valid_entity_ids=visible, batch_size=1) == 2
    assert set(await index.get_vectors(entity_ids=["a", "b", "c"])) == {"b"}


@pytest.fixture
async def real_chroma_client():
    if not os.environ.get("MAGI_TEST_CHROMA_PORT"):
        pytest.skip("Requires a dedicated Chroma HTTP test server")
    client = ChromaVectorClient(
        ChromaVectorSettings(host="127.0.0.1", port=int(os.environ["MAGI_TEST_CHROMA_PORT"]))
    )
    try:
        yield client
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_real_chroma_http_distance_partition_update_restart_and_clear(real_chroma_client, setup_index):
    create, _, repository = setup_index
    client = real_chroma_client
    index = create(client)
    await index.upsert(entity_id="a", embedding=embedding(1), metadata={"partition_value": "first"})
    await index.upsert(
        entity_id="b", embedding=embedding(4), metadata={"partition_value": "second"}
    )
    hits = await index.search(embedding=embedding(1), limit=10)
    assert [(hit.entity_id, hit.distance) for hit in hits] == [("a", 0.0), ("b", 3.0)]
    assert [
        hit.entity_id
        for hit in await index.search(embedding=embedding(1), limit=10, max_distance=2)
    ] == ["a"]
    assert [
        hit.entity_id
        for hit in await index.search(embedding=embedding(1), limit=10, partition_value="second")
    ] == ["b"]
    await index.upsert(entity_id="a", embedding=embedding(7), metadata={"partition_value": "first"})
    assert await index.get_vectors(entity_ids=["a"]) == {"a": [7.0, 0.0]}
    await index.close()
    recovered = create(client)
    await recovered.flush()
    assert await recovered.get_vectors(entity_ids=["b"]) == {"b": [4.0, 0.0]}
    await recovered.delete_entity(entity_id="b")
    await recovered.clear()
    assert await repository.current("l1") == []
    assert await recovered.search(embedding=embedding(), limit=10) == []


@pytest.mark.asyncio
@pytest.mark.parametrize("endpoint", ["count", "query", "get"])
async def test_real_chroma_clear_during_read(real_chroma_client, setup_index, monkeypatch, endpoint):
    create, _, _ = setup_index
    index = create(real_chroma_client)
    await index.upsert(entity_id="event", embedding=embedding())
    started, release = asyncio.Event(), asyncio.Event()
    send = real_chroma_client._http.send

    async def pause_before_request(request, **kwargs):
        if request.url.path.endswith(f"/{endpoint}"):
            started.set()
            await release.wait()
        return await send(request, **kwargs)

    monkeypatch.setattr(real_chroma_client._http, "send", pause_before_request)
    read = asyncio.create_task(
        index.get_vectors(entity_ids=["event"]) if endpoint == "get"
        else index.search(embedding=embedding(), limit=1)
    )
    try:
        await asyncio.wait_for(started.wait(), 5)
        await asyncio.wait_for(index.clear(), 5)
    finally:
        release.set()
        result = await read
    assert result == ({} if endpoint == "get" else [])


@pytest.mark.asyncio
async def test_idle_recovery_does_not_repeat_full_collection_audits(setup_index):
    from unittest.mock import AsyncMock

    create, remote, repository = setup_index
    index = create()
    await index.upsert(entity_id="event", embedding=embedding())
    remote.reconcile = AsyncMock(wraps=remote.reconcile)
    await index.recover_once()
    assert await repository.pending("l1") == []
    await index.recover_once()
    await index.recover_once()
    assert remote.reconcile.await_count == 1


@pytest.mark.asyncio
async def test_remote_audit_allows_reads_and_preserves_concurrent_new_revisions(setup_index):
    create, remote, repository = setup_index
    index = create()
    await index.upsert(entity_id="event", embedding=embedding())
    entered, release = asyncio.Event(), asyncio.Event()
    original = remote.reconcile

    async def paused(collection, current_ids):
        entered.set()
        await release.wait()
        await original(collection, current_ids)

    remote.reconcile = paused
    audit = asyncio.create_task(index.flush())
    await entered.wait()
    try:
        hits = await asyncio.wait_for(index.search(embedding=embedding(), limit=1), timeout=1)
        assert hits[0].entity_id == "event"
        await asyncio.wait_for(index.upsert(entity_id="event", embedding=embedding(3)), timeout=1)
    finally:
        release.set()
        await audit
    current, = await repository.current("l1")
    assert current.record_id in remote.data[current.collection_id]
    assert await index.get_vectors(entity_ids=["event"]) == {"event": [3, 0]}


@pytest.mark.asyncio
async def test_retire_fences_records_while_remote_write_is_in_flight(setup_index):
    create, remote, repository = setup_index
    index = create()
    started, release = asyncio.Event(), asyncio.Event()
    original = remote.apply

    async def paused(operation):
        started.set()
        await release.wait()
        await original(operation)

    remote.apply = paused
    write = asyncio.create_task(index.upsert(entity_id="event", embedding=embedding()))
    try:
        await asyncio.wait_for(started.wait(), 2)
        await asyncio.wait_for(index.retire(), 2)
        assert await repository.current("l1") == []
    finally:
        release.set()
        await write
    assert await repository.pending("l1") == []
    assert await index.search(embedding=embedding(), limit=1) == []


@pytest.mark.asyncio
@pytest.mark.parametrize("method", ["search", "vectors"])
async def test_in_flight_read_hides_retired_records(setup_index, method):
    create, remote, _ = setup_index
    index = create()
    await index.upsert_many([
        {"entity_id": f"event-{i}", "embedding": embedding()} for i in range(32)
    ])
    started, release = asyncio.Event(), asyncio.Event()
    original = getattr(remote, method)
    calls = 0

    async def paused(*args):
        nonlocal calls
        calls += 1
        result = await original(*args)
        started.set()
        await release.wait()
        return result

    setattr(remote, method, paused)
    read = asyncio.create_task(
        index.search(embedding=embedding(), limit=1)
        if method == "search" else index.get_vectors(entity_ids=["event-0"])
    )
    try:
        await asyncio.wait_for(started.wait(), 2)
        await asyncio.wait_for(index.retire(), 2)
    finally:
        release.set()
        result = await read
    assert result == ([] if method == "search" else {})
    assert calls == 1


@pytest.mark.asyncio
async def test_full_page_of_stale_hits_does_not_hide_a_live_result(setup_index):
    create, remote, repository = setup_index
    index = create()
    await index.upsert(entity_id="live", embedding=embedding(100))
    row, = await repository.current("l1")
    for i in range(32):
        remote.data[row.collection_id][f"old-{i}"] = {
            "entity_id": "live", "vector": [1.0, 0.0], "metadata": {},
        }
    result = await index.search(embedding=embedding(), limit=1)
    assert [hit.entity_id for hit in result] == ["live"]


@pytest.mark.asyncio
async def test_clean_recovery_ticks_skip_the_journal(setup_index):
    from unittest.mock import AsyncMock

    create, _, repository = setup_index
    ticks = 0
    elapsed = asyncio.Event()

    def clock():
        nonlocal ticks
        ticks += 1
        if ticks >= 8:
            elapsed.set()
        return 1.0

    index = create(retry_interval=0.005, clock=clock)
    repository.pending = AsyncMock(wraps=repository.pending)
    await index.initialize()
    await asyncio.wait_for(elapsed.wait(), 2)
    assert repository.pending.await_count == 1


async def test_narrow_search_requests_only_current_partition_ids_and_checks_withdrawal(setup_index, monkeypatch):
    create, remote, repository = setup_index
    index = create()
    for key, owner in (("target", "me"), ("other", "them"), ("hidden", "me")):
        await index.upsert(entity_id=key, embedding=embedding(), metadata={"partition_value": owner})
    selected = await repository.current("l1", entity_ids=["target"])
    get = remote.vectors

    async def read_then_withdraw(collection, record_ids):
        assert record_ids == [selected[0].record_id]
        vectors = await get(collection, record_ids)
        await index.delete_entity(entity_id="target")
        return vectors

    monkeypatch.setattr(remote, "vectors", read_then_withdraw)
    assert not await search_scoped_vectors(
        index, embedding=embedding(), parents={"target": "a", "other": "b"}, limit=1,
        partition_value="me",
    )
    assert not await repository.current("l1", entity_ids=["target"])


async def test_wide_remote_scope_refills_short_prefix_with_bounded_ids(setup_index, monkeypatch):
    create, remote, _ = setup_index
    index = create()
    await index.upsert_many([
        {"entity_id": str(i), "embedding": embedding(i + 1)} for i in range(258)
    ])
    calls = []
    read = remote.search

    async def tracked(collection, vector, limit, partition, *, record_ids=None):
        calls.append((limit, len(record_ids) if record_ids is not None else None))
        return await read(collection, vector, limit, partition, record_ids=record_ids)

    monkeypatch.setattr(remote, "search", tracked)
    parents = {str(i): "long" for i in range(257)}
    parents["257"] = "target"
    parents.update({f"missing{i}": "missing" for i in range(800)})
    hits = await search_scoped_vectors(index, embedding=embedding(), parents=parents, limit=2)
    assert [hit.entity_id for hit in hits] == ["0", "257"]
    assert calls == [(32, None), (258, 258)]
