"""Regression coverage for query-aware, governed assertion candidate selection."""

from __future__ import annotations

import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from _shared.memory_schema import apply_memory_shared_schema
from magi.memory.hybrid_retrieval.assertion_relevance import rank_assertions
from magi.memory.hybrid_retrieval.governed_l2_recall import GovernedL2RecallView
from magi.memory.hybrid_retrieval.grounding import GroundedEntityCandidate, L2GroundingPlan
from magi.memory.hybrid_retrieval.l2_handler import L2Handler
from magi.memory.hybrid_retrieval.l2_subdomain_retrievers import retrieve_assertions
from magi.memory.hybrid_retrieval.models import L2Conditions, L2SemanticFrame, RetrievalConfig
from magi.memory.hybrid_retrieval.service import HybridRetrievalService
from magi.memory.l2.store import L2CognitionStore
from magi.memory.retrieval_projection_findings import build_findings


async def _seed(store, name, text, *, user_id="local_user", **overrides):
    now = time.time()
    return await store.upsert_assertion_candidate({
        "entity_id": f"user:{user_id}", "entity_type": "user",
        "trait_family": "preference_profile", "trait_name": f"preference.{name}",
        "trait_value": name, "natural_summary": text,
        "confidence_score": 0.9, "volatility_index": 0.1,
        "evidence_events": [f"event-{name}"], "source_domain": "user_authored",
        "inference_depth": "semantic", "validation_state": "stable",
        "first_inferred_at": now - 100, "last_validated_at": now - 1,
        "temporal_scope": "persistent", **overrides,
    })


@pytest.fixture
async def assertion_store(tmp_path):
    path = str(tmp_path / "memory.db")
    await apply_memory_shared_schema(path)
    store = L2CognitionStore(db_path=path)
    await store.initialize()
    return store


def _plan(query):
    return L2GroundingPlan(
        query_kind="preference", content_query=query, subject_scope="self",
        subject_candidates=[GroundedEntityCandidate("user:local_user", "user", "self", 1.0)],
    )


@pytest.mark.asyncio
async def test_old_relevant_assertion_survives_three_hundred_newer_distractors(assertion_store):
    old = await _seed(assertion_store, "music", "用户喜欢爵士音乐", trait_value="爵士音乐")
    for index in range(300):
        await _seed(assertion_store, f"food{index}", f"用户喜欢食物编号{index}")
    trace = {}
    rows = await retrieve_assertions(
        _plan("我喜欢什么音乐"),
        GovernedL2RecallView(assertion_store, context_scope={}, effective_at=time.time()),
        limit=1,
        trace=trace,
    )
    assert rows[0]["assertion_id"] == old
    assert len(rows) == 1
    assert trace["candidate_count"] == 301
    assert trace["page_count"] > 1
    assert trace["coverage"] == "all_governed_slots"
    assert trace["ranking"] == "lexical"
    assert trace["fallback_reason"] == "local_model_disabled"


@pytest.mark.asyncio
@pytest.mark.parametrize("query", ["我喜欢什么音乐", "What kind of music do I enjoy?"])
async def test_local_semantic_ranking_sees_old_fact_and_only_governed_rows(
    assertion_store, monkeypatch, query,
):
    from magi.memory.hybrid_retrieval import cross_encoder
    old = await _seed(assertion_store, "affinity", "用户喜欢爵士乐")
    for index in range(100):
        await _seed(assertion_store, f"food{index}", f"用户喜欢食物编号{index}")
    await _seed(assertion_store, "private_other", "OTHER-USER-CANARY", user_id="other")
    await _seed(assertion_store, "expired", "EXPIRED-CANARY", expires_at=time.time() - 10)
    await _seed(assertion_store, "scoped", "SCOPED-CANARY", scope={
        "all_of": [{"dimension": "project", "context_id": "ctx_project_" + "a" * 64}],
    })
    seen = []
    class Scorer:
        async def score_pairs(self, pairs):
            seen.extend(pairs)
            return [0.99 if "爵士乐" in text else 0.01 for _, text in pairs]
    monkeypatch.setattr(cross_encoder, "_resolve_cross_encoder_paths", lambda config: (Path("/model"), Path("/model/model.onnx")))
    monkeypatch.setattr(cross_encoder, "_get_or_create_scorer", AsyncMock(return_value=Scorer()))
    handler = L2Handler(assertion_store, config=RetrievalConfig(cross_encoder_enabled=True))
    result = await handler.execute(L2Conditions(
        content_query=query, semantic_frame=L2SemanticFrame("affinity", "self", "unknown"), predicate_family="preference",
        include_tom_snapshot=False, include_relationships=False, limit=3,
    ), user_id="local_user")
    rows = result["assertions"]
    assert rows[0]["assertion_id"] == old
    assert rows[0]["_query_relevance_score"] == 0.99
    assert len(seen) == 101
    assert all(text_query == query for text_query, _ in seen)
    assert all("CANARY" not in text for _, text in seen)
    assert result["trace"]["assertion_retrieval"]["ranking"] == "semantic_local"
    assert len(rows) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("fails", [False, True])
async def test_missing_or_failing_local_model_reports_lexical_fallback(monkeypatch, fails):
    from magi.memory.hybrid_retrieval import cross_encoder
    if fails:
        monkeypatch.setattr(cross_encoder, "_resolve_cross_encoder_paths", lambda config: (Path("/model"), Path("/model/model.onnx")))
        monkeypatch.setattr(cross_encoder, "_get_or_create_scorer", AsyncMock(side_effect=RuntimeError("unavailable")))
    else:
        monkeypatch.setattr(cross_encoder, "_resolve_cross_encoder_paths", lambda config: None)
    trace = {}
    rows = await rank_assertions([
        {"assertion_id": "food", "natural_summary": "用户喜欢火锅", "trait_name": "preference.affinity", "target_entity_name": "火锅", "trait_value": "like"},
        {"assertion_id": "music", "natural_summary": "用户喜欢爵士音乐", "trait_name": "preference.affinity", "target_entity_name": "爵士音乐", "trait_value": "like"},
    ], query="音乐", limit=1, config=RetrievalConfig(cross_encoder_enabled=True), trace=trace)
    assert rows[0]["assertion_id"] == "music"
    assert trace["ranking"] == "lexical"
    assert trace["fallback_reason"] == "local_model_unavailable_or_failed"


@pytest.mark.asyncio
async def test_empty_candidate_pool_skips_model_resolution_and_construction(monkeypatch):
    from unittest.mock import MagicMock
    from magi.memory.hybrid_retrieval import cross_encoder

    paths, scorer = MagicMock(), AsyncMock()
    monkeypatch.setattr(cross_encoder, "_resolve_cross_encoder_paths", paths)
    monkeypatch.setattr(cross_encoder, "_get_or_create_scorer", scorer)
    trace = {}
    assert (
        await rank_assertions(
            [],
            query="音乐",
            limit=2,
            config=RetrievalConfig(cross_encoder_enabled=True),
            trace=trace,
        )
        == []
    )
    assert trace["ranking"] == "not_needed"
    paths.assert_not_called()
    scorer.assert_not_awaited()


@pytest.mark.asyncio
async def test_next_public_query_uses_refreshed_semantic_ranking_configuration(
    assertion_store, monkeypatch
):
    from uuid import UUID

    from magi.memory.l2.assertions import write
    from magi.memory.hybrid_retrieval import cross_encoder
    from magi.memory.hybrid_retrieval.models import IntentDecision, LayerQueryPlan, RetrievalQuery

    # This real assertion identifier contains a sequence that passes the card checksum.
    identity = UUID("211dbe291e0b4251854081556e9b125c")
    with monkeypatch.context() as scope:
        scope.setattr(write, "uuid", SimpleNamespace(uuid4=lambda: identity))
        music = await _seed(assertion_store, "music", "用户喜欢音乐", trait_value="音乐")
    assert music == f"assert_{identity.hex}"
    food = await _seed(assertion_store, "food", "用户喜欢火锅", trait_value="火锅")
    seen = []

    class Scorer:
        async def score_pairs(self, pairs):
            seen.extend(pairs)
            return [0.99 if "火锅" in text else 0.01 for _, text in pairs]

    resolved_configs = []

    def resolve_paths(config):
        resolved_configs.append(config)
        return Path("/model"), Path("/model/model.onnx")

    monkeypatch.setattr(cross_encoder, "_resolve_cross_encoder_paths", resolve_paths)
    get_scorer = AsyncMock(return_value=Scorer())
    monkeypatch.setattr(cross_encoder, "_get_or_create_scorer", get_scorer)
    current = RetrievalConfig(cross_encoder_enabled=False, intent_decider_llm_enabled=False)
    memory = SimpleNamespace(l0=None, l1=None, l2=assertion_store, l3=None, l4=None)
    service = HybridRetrievalService(memory, config=current, config_getter=lambda: current)
    service._intent_decider.decide = AsyncMock(
        side_effect=lambda _: IntentDecision(
            plans=[
                LayerQueryPlan(
                    layer="L2",
                    conditions=L2Conditions(
                        content_query="音乐",
                        semantic_frame=L2SemanticFrame("affinity", "self", "unknown"),
                        predicate_family="preference",
                        include_relationships=False,
                        include_tom_snapshot=False,
                        limit=1,
                    ),
                )
            ],
            reasoning="",
            source="rule",
            query_mode="exact_fact",
        )
    )
    query = RetrievalQuery(query="音乐", user_id="local_user", query_mode="exact_fact", is_local_llm=False)
    first = await service.query(query)
    assert [row["assertion_id"] for row in first.l2_assertions] == [music]
    get_scorer.assert_not_awaited()
    current = RetrievalConfig(
        cross_encoder_enabled=True,
        cross_encoder_model_id="local-model",
        intent_decider_llm_enabled=False,
    )
    second = await service.query(query)
    assert [row["assertion_id"] for row in second.l2_assertions] == [food]
    assert len(seen) == 2
    assert all(text_query == "音乐" for text_query, _ in seen)
    assert get_scorer.await_count == 1
    assert resolved_configs[-1].cross_encoder_model_id == "local-model"


def test_answer_projection_preserves_query_relevance_over_assertion_confidence():
    from magi.memory.hybrid_retrieval.models import RetrievalPayload, RetrievalQuery

    payload = RetrievalPayload(l2_assertions=[
        {
            "entity_id": "user:local_user", "trait_name": "preference.food", "trait_value": "hotpot",
            "confidence_score": 1.0, "_fusion_score": 0.3,
        },
        {
            "entity_id": "user:local_user", "trait_name": "preference.music", "trait_value": "jazz",
            "confidence_score": 0.7, "_fusion_score": 0.8,
        },
    ])
    findings, dropped = build_findings(payload, RetrievalQuery(query="music", query_mode="exact_fact"))
    assert dropped == 0
    assert [item["value"] for item in findings] == ["jazz", "hotpot"]


@pytest.mark.asyncio
async def test_zero_relevance_produces_not_found_in_answer_contract(assertion_store):
    from magi.memory.hybrid_retrieval.models import RetrievalPayload, RetrievalQuery
    from magi.memory.retrieval_projection import project_historical_recall

    for index in range(3):
        await _seed(assertion_store, f"food{index}", f"用户喜欢火锅餐厅{index}")
    handler = L2Handler(assertion_store)
    result = await handler.execute(L2Conditions(
        content_query="我偏爱什么运动", semantic_frame=L2SemanticFrame("affinity", "self", "unknown"), predicate_family="preference",
        include_relationships=False, include_tom_snapshot=False,
    ), user_id="local_user")
    assert result["assertions"] == []
    assert result["trace"]["assertion_retrieval"]["abstained"] is True
    recall = project_historical_recall(
        payload=RetrievalPayload(l2_assertions=result["assertions"]),
        request=RetrievalQuery(query="我偏爱什么运动", user_id="local_user", query_mode="exact_fact"),
    )
    assert recall.status == "not_found"
    assert recall.insufficient_evidence is True


@pytest.mark.asyncio
async def test_governed_slot_winner_is_chosen_before_query_matching(assertion_store):
    from _shared.context_scope import context_scope

    scope = context_scope(project="work")
    await _seed(assertion_store, "drink", "用户喜欢咖啡", trait_value="咖啡")
    winner = await _seed(assertion_store, "drink", "用户喜欢绿茶", trait_value="绿茶", scope=scope)
    for index in range(80):
        await _seed(assertion_store, f"noise{index}", f"用户喜欢菜品{index}")
    view = GovernedL2RecallView(assertion_store, context_scope=scope, effective_at=time.time())
    assert await retrieve_assertions(_plan("咖啡"), view, limit=3) == []
    rows = await retrieve_assertions(_plan("绿茶"), view, limit=3)
    assert [row["assertion_id"] for row in rows] == [winner]


@pytest.mark.asyncio
@pytest.mark.parametrize("query", ["我有什么听歌口味", "What kind of music do I enjoy?"])
async def test_lexical_degradation_abstains_instead_of_inventing_semantics(query):
    trace = {}
    rows = await rank_assertions([
        {"assertion_id": "food", "natural_summary": "用户喜欢火锅", "trait_name": "preference.affinity", "target_entity_name": "火锅", "trait_value": "like"},
        {"assertion_id": "music", "natural_summary": "用户偏爱爵士乐"},
    ], query=query, limit=3, config=RetrievalConfig(), trace=trace)
    assert rows == []
    assert trace["ranking"] == "lexical"
    assert trace["fallback_reason"] == "local_model_disabled"
    assert trace["abstained"] is True


@pytest.mark.asyncio
async def test_untyped_lookup_uses_only_the_original_value_in_the_owner_scope(assertion_store):
    owner_id = await _seed(assertion_store, "Shanghai", "My home is Shanghai")
    await _seed(assertion_store, "Shanghai", "Another home", user_id="other")
    handler = L2Handler(assertion_store)
    for original, rewrite, expected in [
        ("Shanghai", "city", [owner_id]),
        ("Where does Ann live?", "Shanghai", []),
        ("My home is Shanghai", "Shanghai", []),
        ("Shang", "Shanghai", []),
    ]:
        result = await handler.execute(
            L2Conditions(content_query=rewrite, original_query=original), user_id="local_user",
        )
        assert [row["assertion_id"] for row in result["assertions"]] == expected
        assert result["entity_cards"] == result["relationships"] == []
