"""Exercise real vector writers and stores against a recording model endpoint."""

from __future__ import annotations

import asyncio
import sqlite3
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from _shared.memory_schema import apply_memory_shared_schema
from _shared.memory_stores import build_l1_store
from magi.config.memory_models import EmbeddingMode, MemorySettings, PrivacyFilterSettings
from magi.events.events import Event, EventLevel, EventTypes
from magi.memory.embedding.embedding_service import MemoryEmbeddingService
from magi.memory.embedding.sqlite_vec_index import SqliteVecIndex
from magi.memory.embedding.vector_admin import rebuild_l2_edge_embeddings
from magi.memory.event_contracts import normalize_runtime_event
from magi.memory.l2.edge_embedding_drain import EdgeEmbeddingDrainer
from magi.memory.l2.entities.catalog import L2EntityCatalog
from magi.memory.l2.store import L2CognitionStore
from magi.memory.l3.summary_store import L3SummaryStore
from magi.memory.l4.procedural_memory import L4ProceduralMemoryStore


class _Recipient:
    provider_name = "test"
    model_name = "test-model"
    embedding_dimension = 3
    supports_embeddings = True
    base_url = "https://embeddings.example.invalid/v1"

    def __init__(self):
        self.received = []

    async def get_embeddings_with_usage(self, texts):
        self.received.extend(texts)
        return [[1.0, 0.0, 0.0] for _ in texts], 0

    async def get_embedding_with_usage(self, text):
        self.received.append(text)
        return [1.0, 0.0, 0.0], 0


@pytest.fixture
def embedding(monkeypatch):
    adapter = _Recipient()
    service = MemoryEmbeddingService(SimpleNamespace(get=lambda scenario: adapter))
    monkeypatch.setattr(
        "magi.memory.embedding.embedding_service.get_config",
        lambda: SimpleNamespace(agent=SimpleNamespace(memory=SimpleNamespace(
            embedding=SimpleNamespace(mode="remote"),
        ))),
    )
    publish = AsyncMock()
    monkeypatch.setattr("magi.memory.embedding.embedding_service.publish_llm_usage_span", publish)
    return service, adapter


def _event(key, *, restricted=False, source="browser"):
    event = normalize_runtime_event(Event(
        type=EventTypes.USER_MESSAGE, source=source, level=EventLevel.INFO,
        correlation_id=f"corr-{key}", event_id=key,
        data={"user_id": "u", "session_id": "s", "content": f"original {key}"},
    ))
    event.metadata_json = {"exclude_from_llm": restricted}
    event.cognition_eligible = not restricted
    return event


@pytest.mark.asyncio
async def test_l1_off_keeps_keyword_search_then_remote_rebuild_respects_privacy(
    tmp_path, embedding, monkeypatch,
):
    service, adapter = embedding
    memory = MemorySettings()
    monkeypatch.setattr(
        "magi.memory.embedding.embedding_service.get_config",
        lambda: SimpleNamespace(agent=SimpleNamespace(memory=memory)),
    )
    lookup = Mock(wraps=service._get_adapter)
    monkeypatch.setattr(service, "_get_adapter", lookup)
    store = build_l1_store(
        db_path=str(tmp_path / "l1.db"), embedding_service=service, memory_config_getter=lambda: memory,
    )
    try:
        await store.initialize()
        await store.store(_event("earlier"))
        await store.store(_event("private", restricted=True))
        await asyncio.wait_for(store._embedding_queue.join(), timeout=5)
        assert (await store.event_repository.get("earlier")).event.embedding_status == "disabled"
        assert await store.count_pending_embeddings() == 0
        assert await store.get_active_embedding_profile_id() is None
        assert await store.rebuild_embeddings() == 0
        hits = await store.search_events(query="earlier", user_id="u")
        assert [hit["event_id"] for hit in hits] == ["earlier"]
        lookup.assert_not_called()
        assert adapter.received == []

        memory.embedding.mode = EmbeddingMode.REMOTE
        await store.store(_event("later"))
        await asyncio.wait_for(store._embedding_queue.join(), timeout=5)
        assert (await store.get_event("later"))["embedding_status"] == "ready"
        assert adapter.received == ["original later"]
        assert await store.rebuild_embeddings() == 3
        assert (await store.get_event("earlier"))["embedding_status"] == "ready"
        assert (await store.get_event("private"))["embedding_status"] == "skipped"
        assert "original private" not in adapter.received
        hits = await store.search_events(query="unrelated wording", user_id="u")
        assert {hit["event_id"] for hit in hits} == {"earlier", "later"}

        monkeypatch.setattr(adapter, "get_embeddings_with_usage", AsyncMock(side_effect=RuntimeError("Unavailable")))
        await store.store(_event("outage"))
        await asyncio.wait_for(store._embedding_queue.join(), timeout=5)
        assert (await store.get_event("outage"))["embedding_status"] == "failed"
    finally:
        await store.shutdown()


@pytest.mark.asyncio
@pytest.mark.parametrize("queued", [False, True])
async def test_l1_remote_batch_excludes_private_sources_even_with_auto_filter_disabled(
    tmp_path, embedding, queued, monkeypatch,
):
    service, adapter = embedding
    monkeypatch.setattr(
        "magi.memory.embedding.egress.resolve_privacy_filter_settings",
        lambda: PrivacyFilterSettings(enabled=False),
    )
    store = build_l1_store(
        db_path=str(tmp_path / "l1.db"), embedding_service=service, async_embeddings=queued,
    )
    try:
        await store.initialize()
        await store.store(_event("activity", restricted=True))
        await store.store(_event("diary", source="manual_entry", restricted=True))
        await store.store(_event("allowed"))
        if queued:
            await asyncio.wait_for(store._embedding_queue.join(), timeout=5)
        assert adapter.received == ["original allowed"]
        assert await store.count_pending_embeddings() == 0
        adapter.received.clear()
        assert await store.rebuild_embeddings() == 3
        assert adapter.received == ["original allowed"]
        assert len(await store.event_repository.get_embedding_sources(["activity", "diary"])) == 2
    finally:
        await store.shutdown()


@pytest.mark.asyncio
async def test_l1_rechecks_local_adapter_and_remote_vector_destination(tmp_path, embedding):
    service, adapter = embedding
    adapter.base_url = "http://127.0.0.1:11434"
    store = build_l1_store(
        db_path=str(tmp_path / "l1.db"), embedding_service=service, async_embeddings=False,
    )
    try:
        await store.initialize()
        await store.store(_event("private", restricted=True))
        assert adapter.received == ["original private"]
        adapter.received.clear()
        store._vector_index.requires_cloud_privacy = True
        await store.rebuild_embeddings()
        assert adapter.received == []
        store._vector_index.requires_cloud_privacy = False
        adapter.base_url = None
        await store.rebuild_embeddings()
        assert adapter.received == []
    finally:
        await store.shutdown()


@pytest.mark.asyncio
async def test_remote_query_and_sub_batch_exclude_sensitive_plaintext(embedding):
    service, adapter = embedding
    secret = "sk-" + "abcdefghijklmnopqrstuvwxyz0123456789"
    assert await service.embed_text(secret) is None
    results = await service.embed_texts(["first", secret, "last"])
    assert [result is not None for result in results] == [True, False, True]
    assert adapter.received == ["first", "last"]


@pytest.mark.asyncio
async def test_l2_alias_and_edge_provenance_checked_for_remote_vectors(tmp_path, embedding):
    service, adapter = embedding
    path = str(tmp_path / "memory.db")
    await apply_memory_shared_schema(path)
    store = L2CognitionStore(db_path=path)
    catalog = L2EntityCatalog(db_path=path, embedding_service=service)
    index = SqliteVecIndex(
        db_path=path, registry_table="l2_edge_vectors",
        entity_column="triple_id", vec_table_prefix="l2_edge_vec",
    )
    service.source_reader = AsyncMock(side_effect=lambda ids: [
        _event(key, restricted=key == "private") for key in ids
    ])
    try:
        await store.initialize()
        await catalog.initialize()
        entity_id = await catalog.upsert_entity(
            canonical_name="Shared", entity_type="person", entity_id="person:shared",
            source_event_ids=["public"],
        )
        assert "Shared" in adapter.received[0]
        adapter.received.clear()
        await catalog.add_alias(entity_id=entity_id, alias_text="Hidden", source_event_ids=["private"])
        await catalog.rebuild_embeddings()
        assert adapter.received == []
        for marker, ids in (("hidden", ["public", "private"]), ("allowed", ["public"])):
            await store.upsert_knowledge_edge(
                subject_id="user:u", subject_type="person", predicate="LIKES",
                object_id=f"person:{marker}", object_type="person", evidence_event_ids=ids,
                confidence=1.0, observed_at=1.0, source_type="test", evidence_text=marker,
            )
        with sqlite3.connect(path) as db:
            db.execute(
                "UPDATE knowledge_graph SET evidence_event_ids = ? WHERE evidence_text = ?",
                ('["public"]', "hidden"),
            )
        drainer = EdgeEmbeddingDrainer(db_path=path, embedding_service=service, edge_vector_index=index)
        assert await drainer.drain_once(raise_on_error=True) == 1
        assert len(adapter.received) == 1 and "allowed" in adapter.received[0]
        assert await store.get_pending_edge_embeddings(limit=10) == []
        adapter.received.clear()
        assert await rebuild_l2_edge_embeddings(
            db_path=path, embedding_service=service, vector_index=index,
        ) == 2
        assert len(adapter.received) == 1 and "allowed" in adapter.received[0]
        with sqlite3.connect(path) as db:
            assert db.execute("SELECT embedding_status FROM entity_catalog WHERE entity_id=?", (entity_id,)).fetchone() == ("skipped",)
    finally:
        await index.close()
        await catalog._vector_index.close()


@pytest.mark.asyncio
async def test_l3_and_l4_revalidate_each_original_including_rebuild(tmp_path, embedding):
    service, adapter = embedding
    path = str(tmp_path / "memory.db")
    l3 = L3SummaryStore(db_path=path, embedding_service=service, async_embeddings=False)
    l4 = L4ProceduralMemoryStore(db_path=path, embedding_service=service, async_embeddings=False)
    service.source_reader = AsyncMock(side_effect=lambda ids: [
        _event(key, restricted=key == "private") for key in ids if key != "missing"
    ])
    try:
        await l3.initialize()
        await l4.initialize()
        for key in ("private", "missing", "allowed"):
            await l3._store_summary({
                "summary_id": key, "summary_type": "temporal", "summary_category": "day",
                "period_start": 1.0, "period_end": 2.0, "content": f"summary {key}",
                "source_event_ids": ["public", key], "source_event_count": 2,
                "key_topics": [], "key_entities": [], "sentiment_summary": None,
                "importance_aggregate": 0.8, "event_type_distribution": {},
                "generated_by_model": "rule-summary", "generation_prompt": None,
                "generation_reason": "temporal:day", "created_at": 1.0, "updated_at": 1.0,
            })
            await l4.record_memory_event(normalize_runtime_event(Event(
                type=EventTypes.ACTION_EXECUTED, source="runtime", level=EventLevel.INFO,
                correlation_id=f"corr-{key}", event_id=key,
                data={"action_type": f"browser.{key}", "success": True, "execution_time": 0.2,
                      "optimized_prompt": f"skill {key}"},
            )))
        assert len(adapter.received) == 2 and all("allowed" in text for text in adapter.received)
        adapter.received.clear()
        await l3.rebuild_embeddings()
        await l4.rebuild_embeddings()
        assert len(adapter.received) == 2 and all("allowed" in text for text in adapter.received)
    finally:
        await l3.shutdown()
        await l4.shutdown()


@pytest.mark.asyncio
async def test_l1_policy_is_applied_after_waiting_for_model_capacity(tmp_path, embedding, monkeypatch):
    service, adapter = embedding
    store = build_l1_store(
        db_path=str(tmp_path / "l1.db"), embedding_service=service, async_embeddings=False,
    )
    current = PrivacyFilterSettings(blocked_domain_patterns=[])
    monkeypatch.setattr("magi.memory.embedding.egress.resolve_privacy_filter_settings", lambda: current)

    async def tighten_policy(*, adapter, operation):
        current.blocked_domain_patterns = ["private.example.org"]
        return await operation()

    monkeypatch.setattr(service, "_run_with_embedding_concurrency_limit", tighten_policy)
    event = _event("new-rule")
    event.metadata_json = {"url": "https://private.example.org/doc"}
    try:
        await store.initialize()
        await store.store(event)
        assert adapter.received == []
        assert await store.count_pending_embeddings() == 0
    finally:
        await store.shutdown()
