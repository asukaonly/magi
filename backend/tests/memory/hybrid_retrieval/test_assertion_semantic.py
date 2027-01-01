"""Semantic relevance selects source facts without widening memory governance."""

from __future__ import annotations

import asyncio
import json
import time

import pytest

from magi.memory.hybrid_retrieval.assertion_semantic import (
    AssertionSemanticSelector,
    BATCH_SIZE,
    MAX_CANDIDATES,
    MAX_FACT_CHARS,
)
from magi.memory.hybrid_retrieval.l2_handler import L2Handler
from magi.memory.hybrid_retrieval.grounding import GroundedEntityCandidate, L2GroundingPlan
from magi.memory.hybrid_retrieval.l2_subdomain_retrievers import retrieve_assertions
from magi.memory.hybrid_retrieval.models import (
    AssertionQuery,
    L2Conditions,
    L2SemanticFrame,
    RetrievalConfig,
    RetrievalPayload,
    RetrievalQuery,
)
from magi.memory.hybrid_retrieval.service import HybridRetrievalService
from magi.memory.l2.corrections.models import CorrectionKind
from magi.memory.retrieval_projection import project_historical_recall
from memory.l2.test_preference_exclusions import _open
from memory.l2.test_preference_lifecycle import _claim_response, _ingest_response
from memory.hybrid_retrieval.test_assertion_relevance import _seed


def _row(identity, target):
    return {
        "assertion_id": identity,
        "trait_name": "preference.affinity",
        "trait_value": "like",
        "target": target,
    }


def _selector(bridge, timeout=1):
    return AssertionSemanticSelector(
        bridge,
        selection=AssertionQuery(predicates=["LIKES"], value_scope="constrained"),
        timeout=timeout,
    )


class _Bridge:
    def __init__(self, response=None):
        self.response = response
        self.calls = []

    async def chat(self, **kwargs):
        # OpenAI-compatible JSON response mode requires this explicit cue.
        assert "json" in kwargs["system_prompt"].lower()
        request = json.loads(kwargs["messages"][0]["content"])
        self.calls.append(request)
        if self.response is not None:
            return self.response
        return json.dumps(
            {
                "keep": [
                    item["index"] for item in request["candidates"] if item["target"] == "爵士乐"
                ]
            }
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("query", ["我喜欢什么音乐？", "What music do I like?"])
async def test_selector_matches_concept_without_returning_unrelated_preferences(query):
    bridge = _Bridge()
    selector = _selector(bridge)
    selector.consider([_row("jazz", "爵士乐"), _row("food", "火锅")], [])
    trace = {}
    result = await selector.select(query=query, limit=10, trace=trace)
    assert [item["assertion_id"] for item in result] == ["jazz"]
    assert trace["complete"] is True
    assert bridge.calls[0]["query"] == query
    assert all(
        set(item) == {"index", "trait", "value", "target"} for item in bridge.calls[0]["candidates"]
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "raw", ["garbage", "[]", '{"keep":[true]}', '{"keep":[99]}', '{"keep":[0],"answer":"invented"}']
)
async def test_invalid_model_output_never_passes_candidates_through(raw):
    selector = _selector(_Bridge(raw))
    selector.consider([_row("jazz", "爵士乐")], [])
    trace = {}
    assert await selector.select(query="music", limit=10, trace=trace) is None
    assert trace["complete"] is False
    assert trace["reason"] == "model_or_response_error"


@pytest.mark.asyncio
async def test_provider_failure_keeps_selection_incomplete():
    class FailingBridge:
        async def chat(self, **kwargs):
            raise RuntimeError("Provider unavailable")

    selector = _selector(FailingBridge())
    selector.consider([_row("jazz", "爵士乐")], [])
    trace = {}
    assert await selector.select(query="music", limit=10, trace=trace) is None
    assert trace["complete"] is False
    assert trace["reason"] == "model_or_response_error"
    assert trace["error_type"] == "RuntimeError"


@pytest.mark.asyncio
async def test_provider_http_failure_reports_only_safe_metadata(caplog):
    class ProviderFailure(RuntimeError):
        status_code = 400

    class FailingBridge:
        async def chat(self, **kwargs):
            raise ProviderFailure("SECRET_CANDIDATE_BODY")

    selector = _selector(FailingBridge())
    selector.consider([_row("jazz", "爵士乐")], [])
    trace = {}
    assert await selector.select(query="music", limit=10, trace=trace) is None
    assert trace["error_status"] == 400
    assert trace["error_type"] == "ProviderFailure"
    assert "SECRET_CANDIDATE_BODY" not in json.dumps(trace) + caplog.text


@pytest.mark.asyncio
async def test_valid_empty_selection_is_complete_without_passing_unrelated_facts():
    selector = _selector(_Bridge('{"keep":[]}'))
    selector.consider([_row("food", "火锅")], [])
    trace = {}
    assert await selector.select(query="music", limit=10, trace=trace) == []
    assert trace["complete"] is True


@pytest.mark.asyncio
async def test_model_timeout_cancels_work_with_one_total_budget():
    cancelled = asyncio.Event()

    class SlowBridge:
        async def chat(self, **kwargs):
            try:
                await asyncio.sleep(1)
            finally:
                cancelled.set()

    selector = _selector(SlowBridge(), timeout=0.02)
    selector.consider([_row("jazz", "爵士乐")], [])
    trace = {}
    started = time.monotonic()
    assert await selector.select(query="music", limit=10, trace=trace) is None
    assert time.monotonic() - started < 0.5
    assert cancelled.is_set()
    assert trace["reason"] == "model_timeout"


@pytest.mark.asyncio
async def test_global_shortlist_prefers_old_relevant_fact_and_reports_unjudged_candidates():
    bridge = _Bridge()
    selector = _selector(bridge)
    for page in range(6):
        selector.consider([_row(f"food-{page}-{index}", f"食物{index}") for index in range(50)], [])
    jazz = _row("old-jazz", "爵士乐")
    selector.consider([jazz], [dict(jazz, _query_relevance_score=0.8)])
    selector.consider([_row("oversized", "x" * (MAX_FACT_CHARS + 1))], [])
    trace = {}
    result = await selector.select(query="music", limit=10, trace=trace)
    assert [item["assertion_id"] for item in result] == ["old-jazz"]
    assert sum(len(call["candidates"]) for call in bridge.calls) == MAX_CANDIDATES
    assert all(len(call["candidates"]) <= BATCH_SIZE for call in bridge.calls)
    assert trace["complete"] is False
    assert trace["omitted_count"] == 302 - MAX_CANDIDATES
    assert trace["oversized_count"] == 1


def _conditions():
    return L2Conditions(
        content_query="我喜欢什么音乐",
        original_query="我喜欢什么音乐？不要推荐新音乐。",
        include_tom_snapshot=False,
        include_relationships=False,
        semantic_frame=L2SemanticFrame(
            query_family="affinity",
            subject_scope="self",
            answer_kind="unknown",
            assertion_query=AssertionQuery(predicates=["LIKES"], value_scope="constrained"),
        ),
    )


@pytest.mark.asyncio
async def test_semantic_recall_respects_corrections_and_forgetting_before_sending(tmp_path):
    store, adapter = await _open(tmp_path)
    bridge = _Bridge()
    try:
        for event, target in [("jazz-source", "爵士乐"), ("food-source", "火锅")]:
            text = f"我喜欢{target}"
            await _ingest_response(
                store,
                adapter,
                event,
                text,
                _claim_response(target=target, text_target=True),
            )
        for name, overrides in [
            ("other", {"user_id": "other"}),
            ("expired", {"expires_at": time.time() - 10}),
            (
                "scoped",
                {
                    "scope": {
                        "all_of": [
                            {"dimension": "project", "context_id": "ctx_project_" + "a" * 64}
                        ]
                    }
                },
            ),
        ]:
            await store.l2_entity_catalog.upsert_entity(
                entity_id=f"other:{name}", canonical_name=f"{name}-CANARY", entity_type="other"
            )
            await _seed(
                store.l2,
                name,
                f"{name}-CANARY",
                **{
                    "user_id": "u1",
                    "trait_name": "preference.affinity",
                    "trait_value": "like",
                    "target_entity_id": f"other:{name}",
                    "target_entity_type": "other",
                    **overrides,
                },
            )
        handler = L2Handler(store.l2, llm_provider_bridge=bridge)
        result = await handler.execute(_conditions(), user_id="u1")
        assert [item["target"] for item in result["assertions"]] == ["爵士乐"]
        assert bridge.calls[-1]["query"] == _conditions().original_query
        assert "CANARY" not in json.dumps(bridge.calls)
        jazz = result["assertions"][0]
        await store.l2.apply_assertion_correction(
            assertion_id=jazz["assertion_id"],
            request_id="change-jazz",
            actor_id="user:u1",
            correction_kind=CorrectionKind.RECORD_ERROR,
            replacement_value="dislike",
        )
        result = await handler.execute(_conditions(), user_id="u1")
        assert result["assertions"] == []
        assert [item["target"] for item in bridge.calls[-1]["candidates"]] == ["火锅"]
        await store.forget_source_events(["food-source"])
        calls = len(bridge.calls)
        result = await handler.execute(_conditions(), user_id="u1")
        assert result["assertions"] == []
        assert len(bridge.calls) == calls
    finally:
        await store.shutdown()


@pytest.mark.asyncio
async def test_fact_forgotten_while_model_runs_cannot_return(tmp_path):
    store, adapter = await _open(tmp_path)
    try:
        text = "我喜欢爵士乐"
        await _ingest_response(
            store,
            adapter,
            "jazz",
            text,
            _claim_response(target="爵士乐", text_target=True),
        )

        class ForgettingBridge:
            async def chat(self, **kwargs):
                await store.forget_source_events(["jazz"])
                return '{"keep":[0]}'

        result = await L2Handler(store.l2, llm_provider_bridge=ForgettingBridge()).execute(
            _conditions(), user_id="u1"
        )
        assert result["assertions"] == []
        assert (
            result["trace"]["assertion_retrieval"]["semantic_selection"]["reason"]
            == "governance_changed"
        )
    finally:
        await store.shutdown()


def test_incomplete_selection_is_not_projected_as_confirmed_absence():
    payload = RetrievalPayload()
    HybridRetrievalService._merge_result(
        payload,
        "L2",
        {
            "trace": {
                "assertion_retrieval": {
                    "semantic_selection": {"complete": False, "reason": "model_timeout"}
                }
            }
        },
    )
    HybridRetrievalService._merge_result(payload, "L2", {"trace": {"assertion_retrieval": {}}})
    result = project_historical_recall(payload=payload, request=RetrievalQuery(query="音乐"))
    assert result.status == "ambiguous"
    assert result.insufficient_evidence is True
    assert result.coverage["kind"] == "partial"
    assert result.answering_hints["must_not_claim_absence"] is True


class _NameStore:
    async def iter_tom_assertions(self, **kwargs):
        yield [
            {"assertion_id": "name", "trait_name": "identity.real_name", "trait_value": "陈验证",
             "natural_summary": "PRIVATE_SOURCE_MUST_NOT_BE_SENT"},
            {"assertion_id": "birth", "trait_name": "identity.birth_date", "trait_value": "1990-01-01"},
        ]


def _name_plan(query="我现在住在哪里？"):
    return L2GroundingPlan(
        query_kind="exact_fact", content_query="陈验证", original_query=query,
        subject_scope="self", predicate_family="profile_fact", answer_kind="place",
        subject_candidates=[GroundedEntityCandidate("user:u1", "person", "self", 1.0)],
        assertion_query=AssertionQuery(predicates=["REAL_NAME"], value_scope="any"),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("query,response,expected", [
    ("我现在住在哪里？", '{"keep":[]}', []),
    ("我叫什么名字？", '{"keep":[0]}', ["陈验证"]),
    ("What is my name?", '{"keep":[0]}', ["陈验证"]),
])
async def test_any_slot_requires_answer_relevance_even_for_one_candidate(query, response, expected):
    bridge = _Bridge(response)
    trace = {}
    result = await retrieve_assertions(
        _name_plan(query), _NameStore(), llm_provider_bridge=bridge, trace=trace,
    )
    assert [row["trait_value"] for row in result] == expected
    assert len(bridge.calls) == 1
    assert bridge.calls[0] == {"query": query, "candidates": [
        {"index": 0, "trait": "identity.real_name", "value": "陈验证", "target": ""},
    ]}
    assert trace["ranking"] == "semantic_model"
    assert trace["semantic_selection"]["complete"] is True


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["invalid", "error", "timeout", "unavailable", "disabled"])
@pytest.mark.parametrize("query,expected", [
    ("我现在住在哪里？", []),
    ("What is my name?", []),
    ("我的名字是陈验证吗？", ["陈验证"]),
])
async def test_any_slot_failure_uses_only_original_query_value_matches(failure, query, expected):
    class FailingBridge:
        async def chat(self, **kwargs):
            if failure == "invalid":
                return '{"keep":[true]}'
            if failure == "error":
                raise RuntimeError("Provider unavailable")
            await asyncio.sleep(1)
            return '{"keep":[0]}'

    trace = {}
    result = await retrieve_assertions(
        _name_plan(query), _NameStore(), trace=trace,
        llm_provider_bridge=None if failure == "unavailable" else FailingBridge(),
        config=RetrievalConfig(
            intent_decider_llm_enabled=failure != "disabled",
            intent_decider_llm_timeout_seconds=0.01, cross_encoder_enabled=True,
        ),
    )
    assert [row["trait_value"] for row in result] == expected
    assert trace["semantic_selection"]["complete"] is False
    assert trace["relevance_gate"] == "positive_answer_field_overlap"
    assert trace["ranking"] == "lexical"


@pytest.mark.asyncio
async def test_alias_targets_share_scope_between_ranking_selection_and_revalidation(tmp_path):
    from _shared.memory_schema import apply_memory_shared_schema
    from magi.memory.l2.entities.catalog import L2EntityCatalog
    from magi.memory.l2.store import L2CognitionStore

    path = str(tmp_path / "memory.db")
    await apply_memory_shared_schema(path)
    store = L2CognitionStore(db_path=path)
    catalog = L2EntityCatalog(db_path=path, vector_enabled=False)
    try:
        for identity, name, alias in [("a", "Tea", "Chai"), ("b", "Coffee", "Kaffee"), ("c", "Milk", "Milch")]:
            key = f"topic:{identity}"
            await catalog.upsert_entity(entity_id=key, entity_type="topic", canonical_name=name)
            await catalog.add_alias(entity_id=key, alias_text=alias)
            for owner in ("u1", "other"):
                await _seed(
                    store, identity, f"{owner} likes {name}", user_id=owner,
                    trait_name="preference.affinity", trait_value="like",
                    target_entity_id=key, target_entity_type="topic",
                )

        for aliases in (["Chai", "Kaffee"], ["Kaffee", "Chai"]):
            for semantic in (False, True):
                bridge = _Bridge('{"keep":[0,1]}')
                handler = L2Handler(store, catalog, llm_provider_bridge=bridge if semantic else None)
                result = await handler.execute(L2Conditions(
                    content_query="favorite drinks",
                    original_query="Do I like " + " and ".join(aliases) + "?",
                    semantic_frame=L2SemanticFrame(
                        "affinity", "self", "topic", object_mentions=aliases,
                        assertion_query=AssertionQuery(predicates=["LIKES"], value_scope="constrained"),
                    ),
                    include_relationships=False, include_tom_snapshot=False,
                ), user_id="u1")
                assert {(a["entity_id"], a["target_entity_id"]) for a in result["assertions"]} == {
                    ("user:u1", "topic:a"), ("user:u1", "topic:b"),
                }
                assert len(bridge.calls) == int(semantic)
                if semantic:
                    assert {item["target"] for item in bridge.calls[0]["candidates"]} == set(aliases)
                    assert result["trace"]["assertion_retrieval"]["semantic_selection"]["complete"]
    finally:
        await catalog.close()
