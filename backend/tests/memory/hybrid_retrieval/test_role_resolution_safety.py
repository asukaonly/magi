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
