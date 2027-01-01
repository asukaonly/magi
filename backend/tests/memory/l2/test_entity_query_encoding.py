"""Exercise L2 query reuse through the catalog, provider limiter and usage boundary."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from _shared.entity_mentions import cited_entities
from _shared.memory_model_transport import summary_transport

from magi_plugin_sdk.storage_models.embedding_profile import EmbeddingProfile
from magi.llm.embeddings import EmbeddingBatch
from magi.config.memory_models import PrivacyFilterSettings
from magi.core.sqlite import sqlite_connection_async
from magi.memory.embedding.embedding_service import MemoryEmbeddingService
from magi.memory.embedding.usage import embedding_usage
from magi.memory.l2.entities.catalog import L2EntityCatalog
from magi.memory.l2.entities.catalog.query_encoding import (
    encode_entity_query,
    entity_query_preparation,
    entity_query_sources,
)
from magi.memory.l2.llm_service import L2LLMService
from magi.memory.l2.models import L2BatchEvent, L2Phase1Entity, L2Phase1Result
from magi.memory.l2.pipeline import L2Pipeline

from .test_pipeline import _make_memory_event


def _adapter():
    return SimpleNamespace(
        provider_name="recording", model_name="encoder", embedding_dimension=2,
        base_url="https://embedding.invalid",
        request_embeddings=AsyncMock(return_value=EmbeddingBatch([[1.0, 0.0]], 7)),
    )


@pytest.fixture
def model(monkeypatch):
    adapter = _adapter()
    pool = SimpleNamespace(adapter=adapter)
    pool.get = lambda scenario: pool.adapter
    settings = SimpleNamespace(mode="remote")
    config = SimpleNamespace(agent=SimpleNamespace(memory=SimpleNamespace(embedding=settings)))
    service = MemoryEmbeddingService(pool)
    publish = AsyncMock()
    monkeypatch.setattr("magi.memory.embedding.embedding_service.get_config", lambda: config)
    monkeypatch.setattr("magi.memory.embedding.embedding_service.publish_llm_usage_span", publish)
    return SimpleNamespace(
        adapter=adapter, pool=pool, service=service, settings=settings, publish=publish,
    )


async def test_extraction_reuses_encoding_but_reads_live_candidates_twice(tmp_path, model):
    path = str(tmp_path / "memory.db")
    seed = L2EntityCatalog(db_path=path)
    await seed.upsert_entity(canonical_name="Piano", entity_id="instrument", entity_type="topic")
    await seed.record_mention(
        mention_text="Piano", normalized_surface="Piano", entity_type="topic", confidence=1.0,
        evidence_event_ids=["prior"], evidence_text="Piano", resolved_entity_id="instrument",
    )
    await seed.close()
    catalog = L2EntityCatalog(db_path=path, embedding_service=model.service)

    async def search(*, embedding, limit):
        if limit == 3:
            return []
        async with sqlite_connection_async(path) as db:
            await db.execute(
                "UPDATE entity_catalog SET embedding_status='ready', embedding_profile_id=?",
                (embedding.index_identity,),
            )
            await db.commit()
        return [SimpleNamespace(entity_id="instrument", distance=0.25)]

    index = catalog._vector_index
    index.search = AsyncMock(side_effect=search)
    event = _make_memory_event(event_id="evt-1", content="I love playing music.")
    l1 = AsyncMock()
    l1.query_session_event_window.return_value = []
    l1.get_pinned_payloads.return_value = {}
    l1.get_active_event.return_value = {"content": "Piano"}
    host = L2Pipeline(AsyncMock(), l1_store=l1, entity_catalog=catalog, llm_service=AsyncMock())
    host.context.load_batch_events = AsyncMock(return_value=[event])
    host.extraction._prepare_direct_graph_writes = AsyncMock(return_value=([], 0))
    host.links.replace_event_entity_links_with_empty = AsyncMock()
    host.extraction._maybe_structured_only = AsyncMock(return_value={"prepared": True})
    job = SimpleNamespace(attempt_key="a", bucket_key="b", projection_leases=[])
    try:
        await host.extraction.extract_and_persist(job)
        model.adapter.request_embeddings.assert_awaited_once_with([event.content])
        assert [call.kwargs["limit"] for call in index.search.await_args_list] == [3, 30]
        prepared = host.extraction._maybe_structured_only.await_args.args[0]
        assert [row["entity_id"] for row in prepared.existing_entities] == ["instrument"]
        assert model.publish.await_count == 1
        usage = model.publish.await_args.kwargs
        assert usage["event_context"] == {"agent_id": "memory:embedding:entity_query", "turn_id": "evt-1"}
        assert usage["request_kind"] == "embedding" and usage["total_tokens"] == 7
        assert event.content not in str(usage)
    finally:
        await catalog.close()


async def test_empty_catalog_skips_all_query_paths(tmp_path, model):
    catalog = L2EntityCatalog(db_path=str(tmp_path / "memory.db"), embedding_service=model.service)
    try:
        await catalog.initialize()
        assert await catalog.search_entities_semantic("music") == []
        assert await catalog.resolve_query_entities("music") == []
        assert await catalog.find_resolution_candidates("music", entity_type="topic") == []
        model.adapter.request_embeddings.assert_not_awaited()
        model.publish.assert_not_awaited()
    finally:
        await catalog.close()


async def test_local_extraction_keeps_restricted_mentions_out_of_remote_queries(tmp_path, model):
    path = str(tmp_path / "memory.db")
    seed = L2EntityCatalog(db_path=path)
    await seed.upsert_entity(canonical_name="Acme", entity_id="org", entity_type="organization")
    await seed.close()
    catalog = L2EntityCatalog(db_path=path, embedding_service=model.service)
    private = _make_memory_event(event_id="restricted", content="I joined Acme.")
    private.metadata_json = {"exclude_from_llm": True}
    public = _make_memory_event(event_id="public", content="I enjoy music.")
    l1 = AsyncMock()
    l1.query_session_event_window.return_value = []
    l1.search_events.return_value = []
    l1.get_pinned_payloads.return_value = {}
    match = json.dumps({"resolution": {
        "decision": "match", "matched_entity_id": "org", "matched_entity_name": "Acme",
        "confidence": 0.98, "reason_tags": ["same_name"], "should_merge": False,
        "canonical_name_suggestion": None,
    }})
    try:
        async with summary_transport(local=True, replies=[match]) as (pool, requests):
            host = L2Pipeline(AsyncMock(), l1_store=l1, entity_catalog=catalog, llm_service=L2LLMService(pool))
            host.context.load_batch_events = AsyncMock(return_value=[private, public])
            host.extraction._prepare_direct_graph_writes = AsyncMock(return_value=([], 0))
            host.links.replace_event_entity_links_with_empty = AsyncMock()
            host.extraction._maybe_structured_only = AsyncMock(return_value={"prepared": True})
            job = SimpleNamespace(attempt_key="a", bucket_key="b", projection_leases=[])
            await host.extraction.extract_and_persist(job)
            prepared = host.extraction._maybe_structured_only.await_args.args[0]
            assert [row["entity_id"] for row in prepared.existing_entities] == ["org"]
            window, proposal = cited_entities(
                [private, public], L2Phase1Result(entities=[
                    L2Phase1Entity(surface="Acme", entity_type="organization"),
                ]), "E1.S1",
            )
            mention, = await host.entities.resolve_phase1_entities(window, proposal)
            assert mention.resolved_entity_id == "org"
            assert mention.evidence_event_ids == [private.event_id]
            request, = requests
            assert private.content in request
        model.adapter.request_embeddings.assert_awaited_once_with([public.content])
        assert model.publish.await_args.kwargs["event_context"]["turn_id"] == public.event_id
    finally:
        await catalog.close()


async def _encode(model, text="Azure", version="v1"):
    return await encode_entity_query(model.service, text, text_builder_version=version)


async def test_scope_does_not_reuse_between_tasks_attempts_or_purposes(model):
    source = L2BatchEvent("event", "Azure")
    with entity_query_preparation(), entity_query_sources([source]):
        first = await _encode(model)
        first.vector[0] = 9.0
        assert (await _encode(model)).vector == [1.0, 0.0]
        await asyncio.create_task(_encode(model))
        with entity_query_sources([source], resolution=True):
            await _encode(model)
        with entity_query_sources([source, L2BatchEvent("other", "")]):
            await _encode(model)
        with entity_query_sources([L2BatchEvent("other", "Azure")]):
            await _encode(model)
    with entity_query_preparation(), entity_query_sources([source]):
        await _encode(model)
    with embedding_usage("entity_index"):
        await model.service.embed_text("Azure")
    await model.service.embed_text("Azure")
    assert model.adapter.request_embeddings.await_count == 8
    contexts = [call.kwargs["event_context"] for call in model.publish.await_args_list]
    assert contexts[2] == {"agent_id": "memory:embedding:entity_resolution", "turn_id": "event"}
    assert contexts[3] == {"agent_id": "memory:embedding:entity_query"}
    assert contexts[-2:] == [{"agent_id": "memory:embedding:entity_index"}, {"agent_id": "memory:embedding"}]


async def test_new_text_version_model_policy_adapter_or_generation_requires_new_encoding(model, monkeypatch):
    privacy = PrivacyFilterSettings()
    monkeypatch.setattr("magi.memory.embedding.egress.resolve_privacy_filter_settings", lambda: privacy)
    with entity_query_preparation(), entity_query_sources([L2BatchEvent("event", "Azure")]):
        await _encode(model)
        await _encode(model, "azure")
        await _encode(model, "azure", "v2")
        model.adapter.model_name = "another"
        await _encode(model, "azure", "v2")
        privacy.default_action = "drop"
        await _encode(model, "azure", "v2")
        monkeypatch.setattr("magi.config.embedding_coordination._EMBEDDING_EXECUTION_GENERATION", 9001)
        await _encode(model, "azure", "v2")
        model.pool.adapter = _adapter()
        model.pool.adapter.model_name = model.adapter.model_name
        await _encode(model, "azure", "v2")
    assert model.adapter.request_embeddings.await_count == 6
    assert model.pool.adapter.request_embeddings.await_count == 1


async def test_no_reuse_for_failures_or_unidentified_profiles(model, monkeypatch):
    model.adapter.request_embeddings.side_effect = [
        EmbeddingBatch([], None), EmbeddingBatch([[1.0]], 1), *[EmbeddingBatch([[1.0, 0.0]], 2) for _ in range(3)],
    ]
    with entity_query_preparation(), entity_query_sources([L2BatchEvent("event", "Azure")]):
        assert await _encode(model) is None
        assert (await _encode(model)).dimension == 1
        assert (await _encode(model)).dimension == 2
        monkeypatch.setattr(model.service, "get_active_profile", AsyncMock(return_value=None))
        await _encode(model)
        await _encode(model)
    assert model.adapter.request_embeddings.await_count == 5


async def test_native_encoding_tracks_model_fingerprint_without_remote_fallback(model, monkeypatch):
    manager = SimpleNamespace(
        model_name="native", model_identity="fingerprint-a",
        embed=AsyncMock(return_value=[1.0, 0.0]),
    )

    async def profile(*, text_builder_version):
        return EmbeddingProfile.build(
            provider_name="local", model_name=manager.model_name, dimension=2,
            text_builder_version=text_builder_version, identity_kind="local",
            identity_key=manager.model_identity,
        )

    model.settings.mode = "local"
    monkeypatch.setattr(model.service, "get_active_profile", profile)
    monkeypatch.setattr(model.service, "_get_local_manager", lambda: manager)
    private = L2BatchEvent("private", "Azure", metadata_json={"exclude_from_llm": True})
    with entity_query_preparation(), entity_query_sources([private]):
        assert (await _encode(model)).model_identity == "fingerprint-a"
        assert (await _encode(model)).model_identity == "fingerprint-a"
        manager.model_identity = "fingerprint-b"
        assert (await _encode(model)).model_identity == "fingerprint-b"
    assert manager.embed.await_count == 2
    model.adapter.request_embeddings.assert_not_awaited()


async def test_query_rechecks_source_on_hit_and_after_queueing(model, monkeypatch):
    source = L2BatchEvent("event", "Azure")
    with entity_query_preparation(), entity_query_sources([source]):
        assert await _encode(model) is not None
        source.metadata_json["exclude_from_llm"] = True
        assert await _encode(model) is None
    source.metadata_json.clear()

    async def block_in_queue(*, adapter, operation):
        source.metadata_json["exclude_from_llm"] = True
        return await operation()

    monkeypatch.setattr(model.service, "_run_with_embedding_concurrency_limit", block_in_queue)
    with entity_query_sources([source], resolution=True):
        assert await _encode(model) is None
    with entity_query_sources([L2BatchEvent("other", "Azure"), source]):
        assert await _encode(model) is None
    model.adapter.request_embeddings.assert_awaited_once()
    model.adapter.base_url = "http://localhost:7080"
    with entity_query_sources([source]):
        assert await _encode(model) is not None
