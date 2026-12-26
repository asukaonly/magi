"""Exercise the existing provider boundary through host routing and service output.

Responses are scripted: these are policy tests, not semantic accuracy claims.
"""
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from magi.memory.evidence import EvidenceClass
from magi.memory.hybrid_retrieval.combined_intent_decider import IntentDecider
from magi.memory.hybrid_retrieval.llm_intent import LLMIntentDecider
from magi.memory.hybrid_retrieval.models import IntentDeciderInput, RetrievalConfig, RetrievalQuery
from magi.memory.hybrid_retrieval.rule_intent_decider import RuleBasedIntentDecider
from magi.memory.hybrid_retrieval.service import HybridRetrievalService


def _decider(response):
    bridge = SimpleNamespace(chat=AsyncMock(return_value=json.dumps(response)))
    return IntentDecider(rule_engine=RuleBasedIntentDecider(), llm_decider=LLMIntentDecider(bridge)), bridge


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("query", "mode", "focus"),
    [
        ("我比较喜欢什么音乐", "exact_fact", "declared"),
        ("不用总结，只告诉我喜欢的乐队", "exact_fact", "declared"),
        ("我没告诉过你，但浏览记录能说明我偏好什么", "exact_fact", "observed"),
        (
            "Summarize my music interests from browsing, not from what I told you",
            "summary",
            "observed",
        ),
    ],
)
async def test_semantic_intent_is_not_overwritten_by_query_words(query, mode, focus):
    decider, bridge = _decider(
        {
            "content_query": query,
            "query_mode": mode,
            "evidence_focus": focus,
            "semantic_frame": {
                "query_family": "affinity",
                "subject_scope": "self",
                "answer_kind": "media",
            },
        }
    )
    result = await decider.decide(IntentDeciderInput(query=query))
    assert result.query_mode == mode
    assert {plan.layer for plan in result.plans} == (
        {"L2", "L1"} if mode == "exact_fact" else {"L3", "L1"}
    )
    if mode == "exact_fact":
        l2 = next(plan.conditions for plan in result.plans if plan.layer == "L2")
        assert l2.allowed_evidence_classes == {
            (
                EvidenceClass.EXTERNAL_OBSERVATION.label
                if focus == "observed"
                else EvidenceClass.USER_SELF_REPORT.label
            )
        }
        assert l2.evidence_focus_source == "llm"
    assert bridge.chat.await_count == 1
    # The existing query-only request must not acquire private memory rows.
    assert bridge.chat.call_args.kwargs["messages"] == [
        {"role": "user", "content": f"user query: {query}"}
    ]


@pytest.mark.asyncio
async def test_explicit_caller_mode_and_filters_override_model_suggestion():
    decider, _ = _decider({"content_query": "music", "query_mode": "summary"})
    result = await decider.decide(IntentDeciderInput(query="music", query_mode_hint="exact_fact", source_filters=["chat"], domain_filters=["user_authored"]))
    assert result.query_mode == "exact_fact"
    assert result.plans[0].layer == "L2"
    l1 = next(p.conditions for p in result.plans if p.layer == "L1")
    assert l1.source_filters == ["chat"] and l1.domain_filters == ["user_authored"]


@pytest.mark.asyncio
async def test_invalid_semantics_defaults_without_keyword_fallback():
    decider, _ = _decider({"content_query": "不用总结", "query_mode": ["summary"], "evidence_focus": "invented", "recall_shape": {"operation": "delete"}})
    result = await decider.decide(IntentDeciderInput(query="不用总结"))
    assert result.query_mode == "exact_fact"
    assert result.recall_shape.desired_coverage == "unknown"
    assert result.plans[0].conditions.allowed_evidence_classes is None


@pytest.mark.asyncio
async def test_semantic_mode_and_shape_reach_service_without_new_provider_call():
    decider, bridge = _decider({"content_query": "photos", "query_mode": "summary", "recall_shape": {"domain_hint": "photo", "operation": "count"}})
    memory = SimpleNamespace(l0=None, l1=None, l2=None, l2_entity_catalog=None, l3=None, l4=None)
    service = HybridRetrievalService(memory, config=RetrievalConfig(intent_decider_llm_enabled=False))
    service._intent_decider = decider
    payload = await service.query(RetrievalQuery(query="Summarize how many photos I took compared with last year."))
    assert payload.trace["resolved_query_mode"] == "summary"
    assert payload.trace["mode_source"] == "semantic"
    assert payload.trace["mode_explicit"] is False
    assert payload.trace["recall_shape"]["operation"] == "count"
    assert bridge.chat.await_count == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(("query", "observation", "expected"), [
    ("最小窗口", None, "search"),
    ("最小窗口", {"subject": "窗口", "property": "最小", "recency": "最"}, "search"),
    ("最小窗口", {"subject": "窗口", "property": "最小", "recency": "最近"}, "search"),
    ("查那篇《最新》", None, "search"),
    ("东关站最近一次的气温", None, "latest_observation"),
    ("Dernier poids de Mira",
     {"subject": "Mira", "property": "poids", "recency": "Dernier"}, "latest_observation"),
])
async def test_browsing_requires_an_observation_request_without_extra_calls(query, observation, expected):
    decider, bridge = _decider({
        "query_mode": "event_stream",
        "content_query": query,
        "recall_shape": {"operation": "latest_observation"},
        "observation": observation,
    })
    memory = SimpleNamespace(l0=None, l1=None, l2=None, l2_entity_catalog=None, l3=None, l4=None)
    service = HybridRetrievalService(memory, config=RetrievalConfig(intent_decider_llm_enabled=False))
    service._intent_decider = decider
    result = await service.query(RetrievalQuery(query=query, interactive_search=True))
    assert result.trace["intent_purpose"] == "browse_originals"
    assert result.trace["recall_shape"]["operation"] == expected
    assert "intent_degraded_reason" not in result.trace
    bridge.chat.assert_awaited_once()
    assert "browse_originals" in bridge.chat.await_args.kwargs["messages"][0]["content"]


@pytest.mark.asyncio
@pytest.mark.parametrize("options", [
    {},
    {"interactive_search": True, "query_mode": "exact_fact"},
    {"interactive_search": True, "for_finding_projection": True},
    {"interactive_search": True, "include_conversation": True},
    {"interactive_search": True, "archive_cursor": "next"},
])
async def test_browse_hint_does_not_change_explicit_or_answer_facing_requests(options):
    memory = SimpleNamespace(l0=None, l1=None, l2=None, l2_entity_catalog=None, l3=None, l4=None)
    service = HybridRetrievalService(memory, config=RetrievalConfig(intent_decider_llm_enabled=False))
    request = RetrievalQuery(query="最小窗口", **options)
    inp = service._build_intent_input(request, service._resolve_query_mode_context(request))
    assert inp.purpose == "general"
    decider, bridge = _decider({"recall_shape": {"operation": "latest_observation"}})
    result = await decider.decide(inp)
    assert result.recall_shape.operation == "latest_observation"
    assert "browse_originals" not in bridge.chat.await_args.kwargs["messages"][0]["content"]


@pytest.mark.asyncio
@pytest.mark.parametrize(("enabled", "expected"), [(True, "invalid_output"), (False, None)])
async def test_intent_trace_distinguishes_malformed_responses_from_disabled_model(enabled, expected):
    memory = SimpleNamespace(l0=None, l1=None, l2=None, l2_entity_catalog=None, l3=None, l4=None)
    bridge = SimpleNamespace(chat=AsyncMock(return_value="{}"))
    service = HybridRetrievalService(
        memory, config=RetrievalConfig(intent_decider_llm_enabled=enabled), llm_provider_bridge=bridge,
    )
    result = await service.query(RetrievalQuery(query="南山路", interactive_search=True))
    assert result.trace["intent_source"] == "rule_fallback"
    assert result.trace.get("intent_degraded_reason") == expected

@pytest.mark.asyncio
@pytest.mark.parametrize("question", ["Where did I get the umbrella?", "上次参观的博物馆叫什么？"])
async def test_browsing_does_not_rewrite_explicit_fact_requests(question):
    memory = SimpleNamespace(l0=None, l1=None, l2=None, l2_entity_catalog=None, l3=None, l4=None)
    service = HybridRetrievalService(memory, config=RetrievalConfig(intent_decider_llm_enabled=False))
    decider, bridge = _decider({"query_mode": "exact_fact", "content_query": question})
    for interactive in (False, True):
        request = RetrievalQuery(query=question, interactive_search=interactive)
        inp = service._build_intent_input(request, service._resolve_query_mode_context(request))
        assert inp.purpose == ("original_question" if interactive else "general")
        await decider.decide(inp)
    first, second = bridge.chat.await_args_list
    assert first.kwargs["messages"] == second.kwargs["messages"]
    assert first.kwargs["system_prompt"] == second.kwargs["system_prompt"]


@pytest.mark.asyncio
@pytest.mark.parametrize(("query", "span", "operation"), [
    ("想起之前看的手冲教程，闷蒸到底等多久？", "闷蒸", "search"),
    ("东关站最近一次的气温是多少？", "最近一次", "latest_observation"),
])
async def test_interactive_questions_apply_host_guards_without_changing_the_prompt(query, span, operation):
    decider, bridge = _decider({
        "query_mode": "exact_fact", "content_query": query,
        "recall_shape": {"operation": "search"},
        "query_temporal": {"kind": "rolling_window", "raw_expression": span, "unit": "minute", "count": 1},
    })
    memory = SimpleNamespace(l0=None, l1=None, l2=None, l2_entity_catalog=None, l3=None, l4=None)
    service = HybridRetrievalService(memory, config=RetrievalConfig(intent_decider_llm_enabled=False))
    service._intent_decider = decider
    result = await service.query(RetrievalQuery(query=query, interactive_search=True))
    assert result.trace["intent_purpose"] == "original_question"
    assert result.trace["recall_shape"]["operation"] == operation
    assert not result.trace["resolved_time_range"]
    bridge.chat.assert_awaited_once()
    assert "browse_originals" not in bridge.chat.await_args.kwargs["messages"][0]["content"]
