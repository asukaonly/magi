from dataclasses import asdict
from unittest.mock import AsyncMock

import pytest

from magi.config.models import AppConfig, LLMSelectionLimitsSettings
from magi.llm.window_budget import estimate_context_tokens, measure_provider_prompt_usage
from magi.llm.model_context import ModelContextProfile
from magi.memory.answering.window import memory_window_budget
from magi.memory.eval_support.answer_synthesis import synthesize_eval_answer
from magi.memory.answering.window import MemoryPromptTooLarge
from magi.memory.hybrid_retrieval.models import RetrievalConfig, RetrievalPayload
from magi.memory.hybrid_retrieval.result_fusion import ResultFusion
from magi.memory.hybrid_retrieval.service import build_retrieval_config_from_app_config


def test_retrieval_uses_the_current_core_selection_and_reserves_output():
    config = AppConfig()
    config.llm.selections["core"].limits = LLMSelectionLimitsSettings(
        context_window=8192, max_output_tokens=321
    )
    profile = build_retrieval_config_from_app_config(config).answer_model_context
    assert profile is not None and profile.context_window == 8192
    assert memory_window_budget(profile).input_capacity == 8192 - 321
    fallback = memory_window_budget(None)
    assert fallback.uses_fallback and fallback.context_window == 4096
    assert fallback.input_capacity + fallback.output_reserve == fallback.context_window


def test_fusion_charges_added_bundles_timeline_and_other_evidence_to_same_window():
    question = "Which code did I save?"
    profile = ModelContextProfile("local", "8k", 8192, 4096)
    fusion = ResultFusion(RetrievalConfig(answer_model_context=profile))
    head = {
        "event_id": "head",
        "retrieval_score": 1,
        "content": "Begin " + "交付证据 " * 500 + " Transit code OAK-39.",
    }
    payload = fusion.apply(RetrievalPayload(l1_events=[head]), question=question)
    payload.l1_evidence_bundles = [
        {"session_id": str(i), "events": [{"content": "段落\n" * 80}]} for i in range(80)
    ]
    payload.l1_timeline_summary = [
        {"turn_id": str(i), "summary": "older notes " * 25} for i in range(20)
    ]
    payload.l2_state_facts = [{"value": "记录" * 55} for _ in range(8)]
    fusion.fit_window(payload, question)
    evidence = asdict(payload)
    evidence.pop("trace")
    evidence.pop("resolved_mode")
    assert payload.l1_events == [head]
    assert estimate_context_tokens({"question": question, "evidence": evidence}) <= 6144
    assert len(payload.l1_evidence_bundles) < 80
    assert payload.l1_timeline_summary and payload.l2_state_facts


@pytest.mark.asyncio
@pytest.mark.parametrize("profile", [ModelContextProfile("local", "8k", 8192, 150), None])
async def test_synthesis_packs_whole_ranked_evidence_and_charges_the_provider_messages(profile):
    capture = AsyncMock(return_value="OAK-39")
    adapter = type(
        "Adapter", (), {"model_name": "fixture", "model_context": profile, "chat": capture}
    )()
    question = "哪一个是我最近一次记录的编号？"
    anchor = "Evidence begins. " + "complete source sentence. " * 56 + "答案 OAK-39 ends here."
    hits = [{"session_id": "s", "turn_id": "h", "content": anchor}]
    bundles = [
        {
            "session_id": "noise",
            "events": [{"turn_id": f"n{i}", "content": "重复记录" * 150} for i in range(50)],
        }
    ]
    timeline = [{"turn_id": str(i), "summary": "历史" * 100} for i in range(50)]
    _, trace = await synthesize_eval_answer(
        question=question,
        hits=hits,
        adapter=adapter,
        evidence_bundles=bundles,
        timeline_summary=timeline,
    )
    kwargs = capture.await_args.kwargs
    msgs = kwargs["messages"]
    assert question in msgs[-1]["content"] and anchor in msgs[-1]["content"]
    assert msgs[0]["role"] == "system" and "retrieved memory evidence only" in msgs[0]["content"]
    budget = memory_window_budget(profile)
    assert kwargs["max_tokens"] == budget.output_reserve
    used = measure_provider_prompt_usage(budget, msgs).estimated_tokens
    assert used == trace["window_budget"]["estimated_input_tokens"]
    assert used + kwargs["max_tokens"] <= budget.context_window


@pytest.mark.asyncio
async def test_unrepresentable_question_fails_before_contacting_the_provider():
    chat = AsyncMock()
    adapter = type("Adapter", (), {"model_name": "fixture", "chat": chat})()
    with pytest.raises(MemoryPromptTooLarge):
        await synthesize_eval_answer(question="word " * 10000, hits=[], adapter=adapter)
    chat.assert_not_awaited()


def test_large_first_hit_owns_the_window_before_shorter_lower_ranked_hits():
    fusion = ResultFusion(
        RetrievalConfig(answer_model_context=ModelContextProfile("local", "8k", 8192, None))
    )
    small = {"event_id": "small", "session_id": "s2", "retrieval_score": 0.3, "content": "short"}
    large = {
        "event_id": "anchor",
        "session_id": "s1",
        "retrieval_score": 0.99,
        "content": "relevant fact " * 970,
    }
    result = fusion.apply(RetrievalPayload(l1_events=[small, large]), question="Which fact?")
    assert result.l1_events[0] == large
    oversized = dict(large, content="relevant fact " * 5000)
    result = fusion.apply(RetrievalPayload(l1_events=[small, oversized]), question="Which fact?")
    assert result.trace["answer_anchor_exceeds_window"]
    assert oversized not in result.l1_events


@pytest.mark.asyncio
async def test_knowledge_only_answer_reserves_the_first_graph_fact_before_a_long_timeline():
    capture = AsyncMock(return_value="OAK-39")
    adapter = type("Adapter", (), {"model_name": "fixture", "chat": capture})()
    fact = "My transfer pass is OAK-39. " + "Complete graph evidence. " * 50
    await synthesize_eval_answer(
        question="Which transfer pass?",
        hits=[],
        l2_relationships=[{"natural_summary": fact}],
        timeline_summary=[{"summary": "unrelated timeline sentence. " * 20} for _ in range(100)],
        adapter=adapter,
    )
    assert fact.strip() in capture.await_args.kwargs["messages"][-1]["content"]


@pytest.mark.parametrize("entrypoint", ["apply", "enriched"])
@pytest.mark.parametrize("privacy_metadata", [{"exclude_from_llm": True}, {"url": "https://chase.com/account"}])
def test_metadata_overflow_preserves_primary_text_source_and_local_privacy(entrypoint, privacy_metadata):
    from magi.memory.privacy_filter import is_excluded_from_llm

    profile = ModelContextProfile("local", "8k", 8192, 2048)
    fusion = ResultFusion(RetrievalConfig(answer_model_context=profile))
    anchor = {
        "event_id": "head",
        "content": "Full evidence: the transit code is OAK-39.",
        "retrieval_score": 1,
        "metadata": {
            "turn_id": "original-turn",
            "source_connection_id": "connection",
            "source_id": "metro",
            "source_object_id": "record",
            "source_object_version": "2",
            "source_domain": "travel",
            **privacy_metadata,
            "provider_debug": "very long telemetry " * 3500,
        },
    }
    lower = {"event_id": "tail", "content": "Different code: BAY-65.", "retrieval_score": 0.1}
    payload = RetrievalPayload(l1_events=[anchor, lower])
    question = "Which transit code?"
    if entrypoint == "apply":
        fusion.apply(payload, question=question)
    else:
        fusion.fit_window(payload, question)
    first = payload.l1_events[0]
    assert first["event_id"] == "head"
    assert first["content"] == anchor["content"] and first["turn_id"] == "original-turn"
    assert first["metadata"]["source_object_id"] == "record" and is_excluded_from_llm(first)
    assert "provider_debug" not in first["metadata"] and "provider_debug" in anchor["metadata"]
    assert not payload.trace.get("answer_anchor_exceeds_window")


@pytest.mark.parametrize("entrypoint", ["apply", "enriched"])
def test_required_anchor_overflow_propagates_partial_coverage_without_a_substitute(entrypoint):
    from magi.memory.hybrid_retrieval.models import RetrievalQuery
    from magi.memory.retrieval_projection import project_historical_recall

    profile = ModelContextProfile("local", "8k", 8192, 2048)
    fusion = ResultFusion(RetrievalConfig(answer_model_context=profile, default_max_tokens=5000))
    payload = RetrievalPayload(
        l1_events=[
            {"event_id": "head", "content": "required sentence " * 3000, "retrieval_score": 1},
            {"event_id": "tail", "content": "unrelated answer", "retrieval_score": 0.1},
        ]
    )
    if entrypoint == "apply":
        fusion.apply(payload, question="Which?")
    else:
        fusion.fit_window(payload, "Which?")
    assert payload.trace["answer_anchor_exceeds_window"] and not payload.l1_events
    payload.l1_evidence_bundles = [{"session_id": "s", "events": [{"content": "unrelated answer"}]}]
    fusion.fit_window(payload, "Which?")
    assert not payload.l1_evidence_bundles
    recall = project_historical_recall(payload=payload, request=RetrievalQuery(query="Which?"))
    assert recall.insufficient_evidence and not recall.findings
    assert recall.coverage["reason"] == "answer_anchor_exceeds_window"
    assert recall.answering_hints["must_not_claim_absence"]


@pytest.mark.asyncio
@pytest.mark.parametrize("question,operation", [
    ("《最新》在哪一篇？", "search"),
    ("Quel est le dernier relevé ?", "latest_observation"),
])
async def test_timeline_order_uses_the_operation_even_after_query_rewriting(question, operation):
    entries = [
        {"turn_id": str(i), "summary": f"row-{i:02} " + "obs " * 180} for i in range(50)
    ]
    payload = RetrievalPayload(
        l1_timeline_summary=entries,
        trace={"recall_shape": {"operation": operation}},
    )
    ResultFusion().fit_window(payload, question)
    chosen = [int(item["turn_id"]) for item in payload.l1_timeline_summary]
    latest = operation == "latest_observation"
    assert 1 < len(chosen) < len(entries)
    assert chosen == sorted(chosen)
    assert (0 in chosen) is not latest
    assert (49 in chosen) is latest

    chat = AsyncMock(return_value="unknown")
    adapter = type("Adapter", (), {"model_name": "fixture", "chat": chat})()
    await synthesize_eval_answer(
        question=question, hits=[], timeline_summary=entries, latest_observation=latest, adapter=adapter,
    )
    prompt = chat.await_args.kwargs["messages"][-1]["content"]
    assert ("row-00" in prompt) is not latest
    assert ("row-49" in prompt) is latest
