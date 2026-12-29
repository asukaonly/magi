"""Exercise the actual catalog, SQLite vector reader and clear barrier with a gated encoder."""

from __future__ import annotations

import asyncio
import sqlite3
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from _shared.memory_stores import build_memory_store
from magi.llm.embeddings import EmbeddingBatch
from magi.events.events import Event, EventLevel, EventTypes
from magi.memory.embedding.embedding_service import MemoryEmbeddingService
from magi.memory.event_contracts import normalize_runtime_event
from magi.memory.l2.entities.catalog import L2EntityCatalog
from magi.memory.unified_store import MemoryStoreTuning


class Encoder:
    provider_name = "fixture"
    model_name = "test-model"
    base_url = "https://embedding.invalid"
    embedding_dimension = 2

    def __init__(self) -> None:
        self.started = asyncio.Event()
        self.release = asyncio.Event()
        self.requests: list[list[str]] = []
        self.unavailable = False
        self.restricted: set[str] = set()

    async def request_embeddings(self, texts: list[str]) -> EmbeddingBatch:
        from magi.memory.embedding.usage import embedding_event_context

        if embedding_event_context()["agent_id"] != "memory:embedding:entity_index":
            return EmbeddingBatch([[1.0, 0.0] for _ in texts], 1)
        self.requests.append(texts)
        self.started.set()
        await self.release.wait()
        if self.unavailable:
            raise RuntimeError("offline")
        return EmbeddingBatch([[0.0, 1.0] if "Other" in text else [1.0, 0.0] for text in texts], 1)

    async def read(self, ids):
        events = []
        for key in ids:
            event = normalize_runtime_event(Event(
                type=EventTypes.USER_MESSAGE, source="chat", level=EventLevel.INFO,
                correlation_id=key, event_id=key, data={"content": "example", "user_id": "u", "session_id": "s"},
            ))
            event.metadata_json = {"exclude_from_llm": key in self.restricted}
            events.append(event)
        return events


@pytest.fixture
def setup(tmp_path: Path, monkeypatch):
    adapter = Encoder()
    service = MemoryEmbeddingService(SimpleNamespace(get=lambda _: adapter))
    config = SimpleNamespace(agent=SimpleNamespace(memory=SimpleNamespace(embedding=SimpleNamespace(mode="remote"))))
    monkeypatch.setattr("magi.memory.embedding.embedding_service.get_config", lambda: config)
    publish = AsyncMock()
    monkeypatch.setattr("magi.memory.embedding.embedding_service.publish_llm_usage_span", publish)
    service.source_reader = adapter.read
    return str(tmp_path / "memory.db"), adapter, service


async def _write(catalog, name="First", entity="e", source="s"):
    await catalog.upsert_entity(
        entity_id=entity, canonical_name=name, entity_type="topic", source_event_ids=[source], allow_rename=True,
    )


def _status(path: str) -> list[str]:
    with closing(sqlite3.connect(path)) as db:
        return [row[0] for row in db.execute("SELECT embedding_status FROM entity_catalog ORDER BY entity_id")]


async def _names(catalog, limit=10):
    rows = await catalog.search_entities_semantic("find", limit=limit)
    return [row["canonical_name"] for row in rows]


async def test_commit_does_not_wait_and_concurrent_readers_share_publication(setup):
    path, adapter, service = setup
    catalog = L2EntityCatalog(db_path=path, embedding_service=service)
    await catalog.pending_embeddings.worker.start()
    try:
        await asyncio.wait_for(_write(catalog), 2)
        await asyncio.wait_for(adapter.started.wait(), 2)
        assert _status(path) == ["pending"]
        await _write(catalog)
        readers = [asyncio.create_task(_names(catalog)) for _ in range(3)]
        await asyncio.sleep(0)
        assert all(not reader.done() for reader in readers)
        adapter.release.set()
        assert await asyncio.wait_for(asyncio.gather(*readers), 3) == [["First"]] * 3
        assert _status(path) == ["ready"]
        await _write(catalog)
        assert await _names(catalog) == ["First"]
        assert len(adapter.requests) == 1
        adapter.model_name = "another-model"
        await _write(catalog)
        assert await _names(catalog) == ["First"]
        assert len(adapter.requests) == 2
    finally:
        await catalog.close()


async def test_cancel_restart_and_read_before_worker_start_recover_pending(setup):
    path, adapter, service = setup
    catalog = L2EntityCatalog(db_path=path, embedding_service=service)
    await catalog.pending_embeddings.worker.start()
    try:
        await _write(catalog)
        await asyncio.wait_for(adapter.started.wait(), 2)
    finally:
        await catalog.close()
    assert _status(path) == ["pending"]
    adapter.release.set()
    fresh = L2EntityCatalog(db_path=path, embedding_service=service)
    try:
        assert await _names(fresh) == ["First"]
        assert _status(path) == ["ready"]
        assert len(adapter.requests) == 2
    finally:
        await fresh.close()


@pytest.mark.parametrize("change", ["rename", "delete", "evidence", "aba"])
async def test_changed_catalog_discards_late_embedding(setup, change):
    path, adapter, service = setup
    catalog = L2EntityCatalog(db_path=path, embedding_service=service)
    await catalog.pending_embeddings.worker.start()
    try:
        await _write(catalog)
        await asyncio.wait_for(adapter.started.wait(), 2)
        if change == "delete":
            await catalog.forget_entity_catalog("e")
        elif change == "evidence":
            adapter.restricted.add("private")
            await _write(catalog, source="private")
        else:
            await _write(catalog, name="New")
            if change == "aba":
                await _write(catalog)
        adapter.release.set()
        names = await asyncio.wait_for(_names(catalog), 3)
        if change in ("evidence", "delete"):
            assert names == []
            assert _status(path) == (["skipped"] if change == "evidence" else [])
            assert len(adapter.requests) == 1
            with closing(sqlite3.connect(path)) as db:
                assert db.execute("SELECT COUNT(*) FROM l2_entity_vectors").fetchone()[0] == 0
        else:
            assert names == (["New"] if change == "rename" else ["First"])
            assert len(adapter.requests) == 2
            assert _status(path) == ["ready"]
    finally:
        await catalog.close()


async def test_failure_does_not_allow_stale_nearest_to_hide_ready_neighbor(setup):
    path, adapter, service = setup
    catalog = L2EntityCatalog(db_path=path, embedding_service=service)
    adapter.release.set()
    try:
        await _write(catalog)
        await _write(catalog, name="Other", entity="f")
        assert await _names(catalog, 1) == ["First"]
        adapter.unavailable = True
        await _write(catalog, name="New")
        assert await _names(catalog, 1) == ["Other"]
        assert _status(path) == ["pending", "ready"]
        adapter.unavailable = False
        assert await _names(catalog, 1) == ["New"]
        assert _status(path) == ["ready", "ready"]
    finally:
        await catalog.close()


async def test_worker_recovers_without_read_and_obeys_clear(setup, tmp_path):
    path, adapter, service = setup
    store = build_memory_store(
        memory_db_path=path, l1_db_path=str(tmp_path / "l1.db"),
        enable_l0=False, enable_l3=False, enable_l4=False, embedding_service=service,
        tuning=MemoryStoreTuning(enable_l1_vectors=False, enable_l2_vectors=True, async_embeddings=True),
    )
    await store.initialize()
    service.source_reader = adapter.read
    catalog = store.l2_entity_catalog
    worker = catalog.pending_embeddings.worker
    try:
        assert worker.running
        await _write(catalog)
        await asyncio.wait_for(adapter.started.wait(), 2)
        clear = asyncio.create_task(store.clear_all_memory())
        await asyncio.sleep(0)
        assert not clear.done()
        adapter.release.set()
        await asyncio.wait_for(clear, 5)
        assert worker.running and _status(path) == []
        assert await _names(catalog) == []
        await _write(catalog, name="New", source="new")
        for _ in range(150):
            if _status(path) == ["ready"]:
                break
            await asyncio.sleep(0.02)
        assert _status(path) == ["ready"]
        assert await _names(catalog) == ["New"]
    finally:
        adapter.release.set()
        await store.shutdown()
    assert not worker.running


async def test_generation_change_during_provider_request_leaves_a_recoverable_row(setup, monkeypatch):
    path, adapter, service = setup
    catalog = L2EntityCatalog(db_path=path, embedding_service=service)
    try:
        write = asyncio.create_task(_write(catalog))
        await asyncio.wait_for(adapter.started.wait(), 2)
        monkeypatch.setattr("magi.config.embedding_coordination._EMBEDDING_EXECUTION_GENERATION", 999)
        adapter.release.set()
        await write
        assert _status(path) == ["pending"]
        await catalog.pending_embeddings.worker.start()
        for _ in range(100):
            if _status(path) == ["ready"]:
                break
            await asyncio.sleep(0.02)
        assert _status(path) == ["ready"]
        assert len(adapter.requests) == 2
    finally:
        adapter.release.set()
        await catalog.close()


async def test_alias_provenance_rollback_and_privacy_delete_retry(setup, monkeypatch):
    path, adapter, service = setup
    adapter.release.set()
    catalog = L2EntityCatalog(db_path=path, embedding_service=service)
    try:
        await _write(catalog)
        with closing(sqlite3.connect(path)) as db:
            db.execute("UPDATE entity_catalog SET canonical_name='Aborted'")
            assert db.execute("SELECT embedding_status FROM entity_catalog").fetchone() == ("pending",)
            db.rollback()
        assert _status(path) == ["ready"]
        await catalog.add_alias(entity_id="e", alias_text="Nickname", source_event_ids=["s"])
        assert len(adapter.requests) == 2
        await catalog.add_alias(entity_id="e", alias_text="Nickname", source_event_ids=["s"])
        assert len(adapter.requests) == 2
        adapter.restricted.add("private")
        with monkeypatch.context() as patch:
            patch.setattr(catalog._vector_index, "delete_entity", AsyncMock(side_effect=OSError("retry")))
            await catalog.add_alias(entity_id="e", alias_text="Nickname", source_event_ids=["private"])
            assert _status(path) == ["pending"]
            assert await _names(catalog) == []
        assert await _names(catalog) == []
        assert _status(path) == ["skipped"]
        assert len(adapter.requests) == 2
        with closing(sqlite3.connect(path)) as db:
            assert db.execute("SELECT COUNT(*) FROM l2_entity_vectors").fetchone()[0] == 0
    finally:
        await catalog.close()


async def test_skipped_input_is_rechecked_on_explicit_reingestion(setup):
    path, adapter, service = setup
    adapter.restricted.add("s")
    adapter.release.set()
    catalog = L2EntityCatalog(db_path=path, embedding_service=service)
    try:
        await _write(catalog)
        await _write(catalog)
        assert _status(path) == ["skipped"]
        assert not adapter.requests
        adapter.base_url = "http://127.0.0.1:8989/v1"
        await _write(catalog)
        assert _status(path) == ["ready"]
        assert len(adapter.requests) == 1
    finally:
        await catalog.close()


async def test_old_model_cannot_return_old_meaning_under_new_name(setup):
    path, adapter, service = setup
    adapter.release.set()
    catalog = L2EntityCatalog(db_path=path, embedding_service=service)
    try:
        await _write(catalog)
        await _write(catalog, name="Other", entity="f")
        old_model = adapter.model_name
        adapter.model_name = "other-model"
        await _write(catalog, name="New")
        assert await _names(catalog) == ["New"]
        adapter.model_name = old_model
        assert await _names(catalog, 1) == ["Other"]
        await _write(catalog, name="New")
        assert await _names(catalog, 1) == ["New"]
    finally:
        await catalog.close()
