"""Unresolved query roles never broaden facts or borrow another entity's identity."""

from __future__ import annotations

import time
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from _shared.memory_schema import apply_memory_shared_schema
from magi.memory.hybrid_retrieval.l2_handler import L2Handler
from magi.memory.hybrid_retrieval.models import L2Conditions, L2SemanticFrame
from magi.memory.l2.entities.catalog import L2EntityCatalog
from magi.memory.l2.store import L2CognitionStore


@pytest.fixture
async def role_store(tmp_path: Path) -> L2CognitionStore:
    db_path = str(tmp_path / "memory.db")
    await apply_memory_shared_schema(db_path)
    store = L2CognitionStore(db_path=db_path)
    await store.initialize()
    return store


@pytest.mark.asyncio
async def test_unresolved_subject_does_not_retrieve_other_subject_facts(role_store):
    store = role_store
    now = time.time()
    await store.upsert_assertion_candidate({
        "entity_id": "user:unrelated",
        "entity_type": "user",
        "trait_family": "preference_profile",
        "trait_name": "preference.music",
        "trait_value": "爵士音乐",
        "natural_summary": "用户喜欢爵士音乐",
        "confidence_score": 0.9,
        "volatility_index": 0.1,
        "evidence_events": ["other-source"],
        "source_domain": "user_authored",
        "inference_depth": "semantic",
        "validation_state": "stable",
        "first_inferred_at": now - 100,
        "last_validated_at": now - 1,
        "temporal_scope": "persistent",
    })
    await store.upsert_knowledge_edge(
        subject_id="user:unrelated",
        subject_type="user",
        predicate="LIKES",
        object_id="concept:jazz",
        object_type="concept",
        evidence_event_ids=["other-source"],
        confidence=0.9,
        observed_at=now - 60,
        source_type="conversation",
        extraction_method="explicit",
    )
    conditions = L2Conditions(
        content_query="Alice 喜欢爵士音乐吗",
        semantic_frame=L2SemanticFrame(
            query_family="affinity",
            subject_scope="explicit",
            answer_kind="topic",
            subject_mentions=["Alice"],
        ),
        include_relationships=True,
        include_tom_snapshot=False,
    )

    result = await L2Handler(store).execute(conditions, user_id="u1")

    assert result["assertions"] == []
    assert result["relationships"] == []
    assert result["trace"]["grounding_plan"]["fact_abstention_reason"]


@pytest.mark.asyncio
async def test_role_lookup_never_consults_fuzzy_or_vector_candidates(role_store, monkeypatch):
    catalog = L2EntityCatalog(db_path=role_store.db_path, vector_enabled=False)
    try:
        await catalog.upsert_entity(
            entity_id="person:ann", entity_type="person", canonical_name="Ann",
        )
        await catalog.upsert_entity(
            entity_id="person:annette", entity_type="person", canonical_name="Annette",
        )
        search = AsyncMock(wraps=catalog.resolve_query_entities)
        monkeypatch.setattr(catalog, "resolve_query_entities", search)
        conditions = L2Conditions(
            content_query="Ann 的偏好",
            semantic_frame=L2SemanticFrame(
                query_family="affinity",
                subject_scope="explicit",
                answer_kind="topic",
                subject_mentions=["Ann"],
            ),
        )

        plan = await L2Handler(role_store, catalog)._build_query_plan(
            conditions, time_range=None, user_id="u1",
        )

        search.assert_not_awaited()
        assert plan.subject_entity_ids == ["person:ann"]
        assert plan.fact_abstention_reason is None
    finally:
        await catalog.close()


@pytest.mark.asyncio
async def test_literal_roles_bind_unique_names_in_the_original_question(role_store):
    catalog = L2EntityCatalog(db_path=role_store.db_path, vector_enabled=False)
    handler = L2Handler(role_store, catalog)
    try:
        for name in ("Ann", "Joanna", "Jo-Ann"):
            await catalog.upsert_entity(entity_id=f"person:{name}", entity_type="person", canonical_name=name)
        for name in ("Ann", "Joanna"):
            await catalog.add_alias(entity_id=f"person:{name}", alias_text="Captain")
        await catalog.add_alias(entity_id="person:Joanna", alias_text="乔")
        for scope, question, names, expected in [
            ("explicit", "Who knows Joanna?", ["Joanna"], ["person:Joanna"]),
            ("explicit", "Who knows Annette?", ["Annette"], []),
            ("explicit", "Who knows Annette?", ["Ann"], []),
            ("explicit", "Who knows Joann?", ["Joann"], []),
            ("explicit", "Who knows Jo-Ann?", ["Jo-Ann"], ["person:Jo-Ann"]),
            ("explicit", "Who knows Captain?", ["Captain"], []),
            ("explicit", "Who knows Joanna?", ["person:Ann"], []),
            ("explicit", "Who knows person:Ann?", ["person:Ann"], []),
            ("explicit", "Who knows her?", [], []),
            ("explicit", "Who knows her?", ["Ann"], []),
            ("multi", "Who knows both?", [], []),
            ("multi", "Who knows Ann and Annette?", ["Ann", "Annette"], []),
            ("multi", "谁认识乔和 Joanna?", ["乔", "Joanna"], []),
            ("multi", "谁认识乔和 Ann?", ["乔", "Ann"], ["person:Joanna", "person:Ann"]),
            ("none", "Who knows them?", [], []),
            ("self", "Who knows Ann?", ["Ann"], []),
        ]:
            plan = await handler._build_query_plan(
                L2Conditions(
                    content_query="Ann",
                    original_query=question,
                    semantic_frame=L2SemanticFrame("relationship", scope, "person", subject_mentions=names),
                ),
                time_range=None, user_id="u1",
            )
            assert plan.subject_entity_ids == expected, (question, names)
            assert plan.fact_abstention_reason == (None if expected else "unresolved_subject")
            assert plan.literal_owner_id is None
    finally:
        await catalog.close()


@pytest.mark.asyncio
async def test_rewrite_cannot_supply_an_unmentioned_target(role_store):
    catalog = L2EntityCatalog(db_path=role_store.db_path, vector_enabled=False)
    handler = L2Handler(role_store, catalog)
    try:
        await catalog.upsert_entity(entity_id="person:ann", entity_type="person", canonical_name="Ann")
        conditions = L2Conditions(
            content_query="Ann", original_query="Do I know Annette?",
            semantic_frame=L2SemanticFrame("relationship", "self", "person", object_mentions=["Ann"]),
        )
        result = await handler.execute(conditions, user_id="u1")
        assert result["trace"]["grounding_plan"]["fact_abstention_reason"] == "unresolved_object"
    finally:
        await catalog.close()


async def _add_relation(store, source, predicate, target, event_id, evidence_class="user_self_report"):
    return await store.upsert_knowledge_edge(
        subject_id=source, subject_type=source.split(":")[0],
        predicate=predicate, object_id=target, object_type=target.split(":")[0],
        evidence_event_ids=[event_id], confidence=0.9, observed_at=time.time(),
        source_type="conversation", evidence_class=evidence_class,
    )


@pytest.mark.asyncio
async def test_roles_and_evidence_restrict_real_vector_neighbors_before_ranking(role_store, tmp_path):
    from types import SimpleNamespace

    from magi.memory.embedding.embedding_service import EmbeddingResult
    from magi.memory.embedding.sqlite_factory import SqliteVectorIndexFactory

    store = role_store
    catalog = L2EntityCatalog(db_path=store.db_path, vector_enabled=False)
    factory = SqliteVectorIndexFactory(l1_db_path=str(tmp_path / "l1.db"), memory_db_path=store.db_path)
    index = factory.create("l2_edges")
    near = EmbeddingResult(model_name="controlled", dimension=2, vector=[1.0, 0.0])
    far = EmbeddingResult(model_name="controlled", dimension=2, vector=[0.8, 0.6])
    try:
        for name in ("Ann", "Morgan", "Lee", "Joanna"):
            await catalog.upsert_entity(entity_id="person:" + name, entity_type="person", canonical_name=name)
        ann, morgan, lee, joanna = ("person:" + name for name in ("Ann", "Morgan", "Lee", "Joanna"))
        forward = await _add_relation(store, ann, "KNOWS", joanna, "forward")
        reverse = await _add_relation(store, joanna, "KNOWS", ann, "reverse")
        peer = await _add_relation(store, joanna, "KNOWS", morgan, "peer")
        decoys = [
            await _add_relation(store, lee, "KNOWS", ann, "wrong-target"),
            await _add_relation(store, ann, "KNOWS", lee, "wrong-direction"),
            await _add_relation(store, lee, "KNOWS", morgan, "wrong-subject"),
            await _add_relation(store, joanna, "FOLLOWS", ann, "observed", "external_observation"),
        ]
        await index.upsert_many([
            {"entity_id": key, "embedding": near if key in decoys else far, "metadata": {}}
            for key in [*decoys, forward, reverse, peer]
        ])
        await store.update_edge_embedding_status(triple_ids=[*decoys, forward, reverse, peer])
        for with_vectors in (False, True):
            handler = L2Handler(
                store, catalog,
                embedding_service=SimpleNamespace(embed_text=AsyncMock(return_value=near)) if with_vectors else None,
                edge_vector_index=index if with_vectors else None,
            )
            for names, direction, expected in [
                (["Ann"], "outgoing", {forward}),
                (["Ann"], "incoming", {reverse}),
                (["Ann"], "both", {forward, reverse}),
                (["Ann", "Morgan"], "incoming", {reverse, peer}),
                (["Ann", "Morgan"], "both", {forward, reverse, peer}),
            ]:
                frame = L2SemanticFrame(
                    "relationship", "explicit" if len(names) == 1 else "multi", "person",
                    subject_mentions=names, object_mentions=["Joanna"], relation_direction=direction,
                )
                result = await handler.execute(L2Conditions(
                    content_query="Relationships between " + " and ".join([*names, "Joanna"]),
                    predicates=["KNOWS"], allowed_evidence_classes={"user_self_report"},
                    semantic_frame=frame, include_assertions=False, include_tom_snapshot=False,
                    allow_soft_edges=False, limit=len(expected),
                ), user_id="u1")
                edges = result["relationships"]
                assert {edge["triple_id"] for edge in edges} == expected
                for edge in edges:
                    assert ("edge_vector" in edge["_fusion_trace"]["channels"]) is with_vectors
    finally:
        await factory.close()
        await catalog.close()


@pytest.mark.asyncio
async def test_incoming_second_hop_requires_visible_first_hop(role_store):
    from types import SimpleNamespace

    store = role_store
    bridge = await _add_relation(store, "person:writer", "KNOWS", "user:u1", "bridge")
    work = await _add_relation(store, "person:writer", "CREATES", "media:work", "work")
    await _add_relation(store, "user:u1", "CREATES", "media:decoy", "decoy")
    for visible, expected in [({"work", "decoy"}, set()), ({"work", "bridge", "decoy"}, {bridge, work})]:
        handler = L2Handler(store, l1_store=SimpleNamespace(filter_ids_by_user=AsyncMock(return_value=visible)))
        result = await handler.execute(L2Conditions(
            content_query="What did people who know me create?",
            semantic_frame=L2SemanticFrame("relationship", "self", "media", relation_direction="incoming"),
            predicates=["KNOWS"], hop2_target_type="media", include_assertions=False,
            include_tom_snapshot=False, allow_soft_edges=False,
        ), user_id="u1")
        assert {edge["triple_id"] for edge in result["relationships"]} == expected
