"""Verify pending edge embedding through the real pipeline and vector index."""

from __future__ import annotations

from _shared.memory_embeddings import LocalTestEmbeddings

import asyncio
from dataclasses import replace

import aiosqlite
import pytest

from magi.memory.embedding.embedding_service import EmbeddingResult, EmbeddingProfile
from magi.memory.embedding.sqlite_vec_index import SqliteVecIndex
from magi.memory.l2.edge_embedding_drain import EdgeEmbeddingDrainer
from magi.memory.l2.embedding_worker import L2EmbeddingWorker


class _EmbeddingProvider(LocalTestEmbeddings):
    def __init__(self):
        super().__init__()
        self.calls = []
        self.fail = False

    async def _embed_texts_local(self, texts):
        self.calls.append(list(texts))
        if self.fail:
            raise RuntimeError("fixture provider failed")
        return [
            EmbeddingResult(model_name="fixture-model", dimension=3, vector=[0.25, 0.5, 0.75])
            for _ in texts
        ]

    async def get_active_profile(self, *, text_builder_version):
        return self._profile(text_builder_version=text_builder_version)

    def _profile(self, *, text_builder_version):
        return EmbeddingProfile.build(
            provider_name="fixture",
            model_name="fixture-model",
            dimension=3,
            text_builder_version=text_builder_version,
        )

    def profile_from_result(self, result, *, text_builder_version):
        return self._profile(text_builder_version=text_builder_version)

    def result_for_index(self, result, *, text_builder_version):
        return replace(
            result,
            index_identity=self._profile(
                text_builder_version=text_builder_version
            ).profile_id,
        )


def _index(db_path):
    return SqliteVecIndex(
        db_path=db_path,
        registry_table="l2_edge_vectors",
        entity_column="triple_id",
        vec_table_prefix="l2_edge_vec",
    )


async def _seed(store, object_id="person:jay"):
    triple_id = await store.upsert_knowledge_edge(
        subject_id="user:u",
        subject_type="person",
        predicate="LIKES",
        object_id=object_id,
        object_type="person",
        evidence_event_ids=["e1"],
        confidence=1.0,
        observed_at=1.0,
        source_type="test",
        evidence_text="u likes jay",
    )

    async with aiosqlite.connect(store.db_path) as db:
        await db.execute("UPDATE knowledge_graph SET natural_summary=? WHERE triple_id=?", ("A music preference",triple_id))
        await db.commit()
    return triple_id


@pytest.mark.asyncio
@pytest.mark.parametrize("switch", ["off", "disabled_layer", "disabled_vectors", "unavailable"])
async def test_edge_drain_uses_the_live_l2_policy_and_resumes_without_recreating_store(tmp_path, switch):
    from _shared.memory_stores import build_memory_store
    from magi.config.memory_models import EmbeddingMode, MemorySettings

    settings = MemorySettings()
    settings.embedding.mode = EmbeddingMode.LOCAL
    offline = False

    def read_settings() -> MemorySettings:
        if offline:
            raise OSError("Configuration unavailable")
        return settings

    provider = _EmbeddingProvider()
    store = build_memory_store(
        persist_dir=str(tmp_path), embedding_service=provider, memory_config_getter=read_settings,
        enable_l0=False, enable_l3=False, enable_l4=False,
    )
    await store.initialize(start_workers=False)
    try:
        await _seed(store.l2)
        if switch == "off":
            settings.embedding.mode = EmbeddingMode.OFF
        elif switch == "disabled_layer":
            settings.l2.enabled = False
        elif switch == "disabled_vectors":
            settings.l2.vectors_enabled = False
        else:
            offline = True
        assert await store.drain_l2_edge_embeddings() == 0
        assert await store.l2_entity_catalog.pending_edges.rebuild_embeddings() == 0
        assert provider.calls == []
        assert await store.get_l2_edge_embedding_backlog() == {"pending": 1}

        offline = False
        settings.embedding.mode = EmbeddingMode.LOCAL
        settings.l2.enabled = settings.l2.vectors_enabled = True
        assert await store.drain_l2_edge_embeddings() == 1
        assert len(provider.calls) == 1
        assert await store.get_l2_edge_embedding_backlog() == {"pending": 0}
    finally:
        await store.shutdown()


@pytest.mark.asyncio
@pytest.mark.parametrize("rebuild", [False, True])
async def test_disabling_edges_during_encoding_blocks_publication(l2_store_with_schema, rebuild):
    from magi.memory.embedding.ports import EmbeddingRebuildIdentityChangedError

    store = l2_store_with_schema
    triple_id = await _seed(store)
    index = _index(store.db_path)
    enabled = True

    class SwitchingEncoder(_EmbeddingProvider):
        async def _embed_texts_local(self, texts):
            nonlocal enabled
            result = await super()._embed_texts_local(texts)
            enabled = False
            return result

    drainer = EdgeEmbeddingDrainer(
        db_path=store.db_path, embedding_service=SwitchingEncoder(),
        edge_vector_index=index, enabled=lambda: enabled,
    )
    try:
        if rebuild:
            with pytest.raises(EmbeddingRebuildIdentityChangedError):
                await drainer.rebuild_embeddings()
        else:
            assert await drainer.drain_once() == 0
        assert not enabled
        assert await index.get_vectors(entity_ids=[triple_id]) == {}
        assert [row["triple_id"] for row in await store.get_pending_edge_embeddings(limit=10)] == [triple_id]
    finally:
        await index.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("worker_mode", [False, True])
async def test_drainer_persists_exact_vector_profile_and_finishes_worker(
    l2_store_with_schema, worker_mode
):
    store = l2_store_with_schema
    triple_id = await _seed(store)
    provider = _EmbeddingProvider()
    index = _index(store.db_path)
    drainer = EdgeEmbeddingDrainer(
        enabled=lambda: True,
        db_path=store.db_path, embedding_service=provider, edge_vector_index=index
    )
    completed = asyncio.Event()

    class ObservedDrain:
        async def drain_once(self, *, batch_limit: int) -> int:
            count = await drainer.drain_once(batch_limit=batch_limit)
            completed.set()
            return count

    worker = L2EmbeddingWorker(drainer=ObservedDrain(), idle_interval_seconds=0.01)
    try:
        if worker_mode:
            await worker.start()
            task = worker._task
            assert task is not None
            await asyncio.wait_for(completed.wait(), timeout=2)
            await worker.stop()
            assert task.done() and worker._task is None
        else:
            assert await drainer.drain_once() == 1
        assert await store.get_pending_edge_embeddings(limit=10) == []
        assert provider.calls == [["user:u LIKES person:jay\nA music preference\nu likes jay"]]
        async with aiosqlite.connect(store.db_path) as db:
            state = await (
                await db.execute(
                    "SELECT embedding_status,embedding_profile_id,last_embedded_at FROM knowledge_graph WHERE triple_id=?",
                    (triple_id,),
                )
            ).fetchone()
            registry = await (
                await db.execute(
                    "SELECT triple_id,embedding_model,embedding_dim,metadata FROM l2_edge_vectors"
                )
            ).fetchall()
        from magi.memory.embedding.embedding_text_builders import (
            L2_EDGE_EMBEDDING_TEXT_BUILDER_VERSION,
        )

        profile = await provider.get_active_profile(
            text_builder_version=L2_EDGE_EMBEDDING_TEXT_BUILDER_VERSION
        )
        assert state[0:2] == ("ready", profile.profile_id)
        assert state[2] > 0
        assert len(registry) == 1 and registry[0][:3] == (triple_id, profile.profile_id, 3)
        import json

        assert json.loads(registry[0][3]) == {"kind": "edge", "chunk_index": 0}
        await index.close()
        index = _index(store.db_path)
        assert await index.get_vectors(
            entity_ids=[triple_id], model_key=profile.profile_id, dimension=3
        ) == {triple_id: [0.25, 0.5, 0.75]}
        if worker_mode:
            next_id = await _seed(store, object_id="person:other")
            await asyncio.sleep(0)
            assert task.done()
            assert [
                row["triple_id"] for row in await store.get_pending_edge_embeddings(limit=10)
            ] == [next_id]
            assert len(provider.calls) == 1
    finally:
        await worker.stop()
        await index.close()


@pytest.mark.asyncio
async def test_empty_work_does_not_call_provider(l2_store_with_schema):
    store = l2_store_with_schema
    provider = _EmbeddingProvider()
    index = _index(store.db_path)
    try:
        drainer = EdgeEmbeddingDrainer(
            enabled=lambda: True,
            db_path=store.db_path, embedding_service=provider, edge_vector_index=index
        )
        assert await drainer.drain_once() == 0
        assert provider.calls == []
    finally:
        await index.close()


@pytest.mark.asyncio
async def test_failed_provider_keeps_pending_edge_and_writes_no_vector(
    l2_store_with_schema,
):
    store = l2_store_with_schema
    triple_id = await _seed(store)
    provider = _EmbeddingProvider()
    provider.fail = True
    index = _index(store.db_path)
    try:
        drainer = EdgeEmbeddingDrainer(
            enabled=lambda: True,
            db_path=store.db_path, embedding_service=provider, edge_vector_index=index
        )
        with pytest.raises(RuntimeError, match="fixture provider failed"):
            await drainer.drain_once()
        assert len(provider.calls) == 1
        assert [row["triple_id"] for row in await store.get_pending_edge_embeddings(limit=10)] == [
            triple_id
        ]
        assert await index.get_vectors(entity_ids=[triple_id]) == {}
    finally:
        await index.close()
