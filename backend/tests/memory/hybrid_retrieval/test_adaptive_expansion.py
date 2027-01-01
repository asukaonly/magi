"""Exercise the post-governance expansion path with a controlled provider."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from magi.memory.hybrid_retrieval.candidate_pool import merge_reviewed_matches
from magi.memory.hybrid_retrieval.mode_registry import MODE_REGISTRY
from magi.memory.hybrid_retrieval.models import (
    IntentDecision, L1Conditions, LayerQueryPlan, RetrievalConfig, RetrievalPayload, RetrievalQuery, TimeRange,
)
from magi.memory.hybrid_retrieval.service import HybridRetrievalService
from magi.memory.hybrid_retrieval.recall_shape import RecallShape


pytestmark = pytest.mark.asyncio
_MODULE = "magi.memory.hybrid_retrieval."
_QUESTION = "Where was the piano appointment?"


def _row(key, content, **fields):
    fields.setdefault("retrieval_score", 0.42)
    return dict(event_id=key, content=content, source="calendar", reranker_backend="heuristic", **fields)


def _scenario(*, variants=(), timeout=2, episode=False):
    variants_response = '{"queries":["piano booking venue", "piano appointment in 2022"]}'
    bridge = SimpleNamespace(chat=AsyncMock(return_value=variants_response))
    l2 = MagicMock(db_path="test", experiences=None, active_correction_evidence_event_ids=AsyncMock(return_value=set()))
    memory = SimpleNamespace(l0=None, l1=MagicMock(), l2=l2, l3=None, l4=None)
    svc = HybridRetrievalService(
        memory, config=RetrievalConfig(intent_decider_llm_enabled=False, grounding_filter_enabled=False,
                                       query_expansion_timeout_seconds=timeout),
        llm_provider_bridge=bridge,
    )
    request = RetrievalQuery(query=_QUESTION, user_id="owner", session_id="session", source_filters=["calendar"],
                             domain_filters=["personal"], context_scope={"workspace": "a"}, is_local_llm=False)
    plan = LayerQueryPlan(
        layer="L1", time_range=TimeRange(start=42, end=88),
        conditions=L1Conditions(content_query=_QUESTION, event_types=["booking"], importance_min=0.1,
                                domain_filters=["work", "personal"], source_filters=["calendar", "mail"]),
    )
    mode = "episode_recall" if episode else "exact_fact"
    decision = IntentDecision(query_mode=mode, plans=[plan], source="llm", expanded_queries=list(variants))
    if episode:
        request.interactive_search = True
        decision.recall_shape = RecallShape(desired_coverage="sample")
    payload = RetrievalPayload(resolved_mode=mode)
    svc._execute_primary_plans = AsyncMock()
    svc._run_retrieval_backstops = AsyncMock()
    svc._maybe_supplement_cold_archives = AsyncMock()
    svc._maybe_supplement_activity_summary = AsyncMock()

    async def run():
        return await svc._execute_query(request, decision, MagicMock(), payload, mode_plan=MODE_REGISTRY[mode])

    return run, payload, plan, bridge.chat


async def test_three_weak_neighbors_do_not_prevent_scoped_question_expansion():
    run, payload, plan, chat = _scenario(episode=True)
    payload.l1_events = [_row(str(i), "Other appointment") for i in range(3)]
    new = [_row("target", "Piano booking at the music hall"), _row("hidden", "Private", exclude_from_llm=True)]
    with patch(_MODULE + "service_query_expansion.execute_layer_plan", new=AsyncMock(return_value=new)) as execute:
        result = await run()
    chat.assert_awaited_once()
    execute.assert_awaited_once()
    extra = execute.await_args.args[0]
    assert extra.time_range == plan.time_range
    assert extra.conditions.source_filters == ["calendar"]
    assert extra.conditions.event_types == ["booking"]
    assert result.trace["query_expansion_added"] == 1
    assert "hidden" not in {row["event_id"] for row in result.l1_events}


@pytest.mark.parametrize("signals", [
    {"quoted_phrase_hits": ["piano appointment"]},
    {"vector_rank": 1, "bm25_rank": 1, "token_overlap": 0.6},
])
async def test_strong_episode_hits_do_not_add_a_second_model_request(signals):
    run, payload, _, chat = _scenario(episode=True)
    payload.l1_events = [_row(str(i), "Piano appointment", retrieval_trace=signals) for i in range(3)]
    result = await run()
    assert result.trace["query_expansion_skipped"] == "merged_intent_sufficient"
    chat.assert_not_awaited()


async def test_missing_detail_retries_even_with_many_hits_and_rechecks_authority():
    run, data, plan, chat = _scenario()
    data.l1_events = [_row(str(i), "Piano appointment private notes") for i in range(5)]
    data.l1_events.append(_row("private", "Piano appointment at home", exclude_from_llm=True))
    new = [
        _row("direct", "Piano appointment at Riverside"),
        _row("corrected", "Piano appointment at West"),
        _row("sensitive", "Piano appointment at South", exclude_from_llm=True),
    ]
    governance = SimpleNamespace(status="applied", reason=None, blocked_event_ids={"corrected"},
                                 drop_all=False, missing_event_id_count=0)
    with (
        patch(_MODULE + "service_query_expansion.execute_layer_plan", new=AsyncMock(return_value=new)) as execute,
        patch(_MODULE + "service_postprocessing.decide_l1_correction_evidence",
              new=AsyncMock(return_value=governance)) as checks,
    ):
        result = await run()
    assert result.trace["query_expansion_status"] == "success"
    assert result.trace["query_expansion_added"] == 1
    assert checks.await_count == 2
    chat.assert_awaited_once()
    assert chat.await_args.kwargs["messages"] == [{"role": "user", "content": _QUESTION}]
    assert "subject and detail" in chat.await_args.kwargs["system_prompt"]
    execute.assert_awaited_once()
    selected = execute.await_args.args[0]
    assert selected.time_range == plan.time_range
    assert selected.conditions == L1Conditions(
        content_query="piano booking venue", source_filters=["calendar"], domain_filters=["personal"],
        context_scope={"workspace": "a"}, event_types=["booking"], importance_min=0.1,
    )
    assert set(execute.await_args.kwargs) == {"l1", "user_id", "session_id"}
    assert execute.await_args.kwargs["user_id"] == "owner"
    assert execute.await_args.kwargs["session_id"] == "session"
    assert result.trace["query_expansion_eligible"] == 1
    assert "query_expansion_queries" not in result.trace
    assert "direct" in {event["event_id"] for event in result.l1_events}
    assert not {"sensitive", "private", "corrected"}.intersection(e["event_id"] for e in result.l1_events)


async def test_strong_independent_match_does_not_call_provider_or_issue_extra_search():
    run, payload, _, chat = _scenario()
    payload.l1_events = [_row("direct", "Piano appointment", retrieval_trace={
        "bm25_rank": 1, "vector_rank": 1, "token_overlap": .8,
    })]
    with patch(_MODULE + "service_query_expansion.execute_layer_plan", new=AsyncMock()) as execute:
        result = await run()
    assert result.trace["query_expansion_skipped"] == "strong_match"
    chat.assert_not_awaited()
    execute.assert_not_awaited()


async def test_reuse_intent_variants_and_bound_search():
    run, _, _, chat = _scenario(variants=[_QUESTION, "booking", "booking  ", "lesson", "irrelevant"])
    with patch(_MODULE + "service_query_expansion.execute_layer_plan", new=AsyncMock(return_value=[])) as execute:
        result = await run()
    assert [c.args[0].conditions.content_query for c in execute.await_args_list] == ["booking", "lesson"]
    assert result.trace["query_expansion_status"] == "no_gain"
    assert result.trace["query_expansion_source"] == "merged_intent"
    chat.assert_not_awaited()


async def test_timeout_retains_first_pass_and_cancellation_propagates():
    async def blocked(*args, **kwargs):
        await asyncio.sleep(10)
    run, payload, _, _ = _scenario(variants=["booking"], timeout=0.03)
    payload.l1_events = [_row("first", "Piano appointment")]
    with patch(_MODULE + "service_query_expansion.execute_layer_plan", new=blocked):
        result = await run()
    assert result.trace["query_expansion_status"] == "timeout"
    assert result.l1_events[0]["event_id"] == "first"
    with patch(_MODULE + "service_query_expansion.execute_layer_plan", new=AsyncMock(side_effect=asyncio.CancelledError)):
        with pytest.raises(asyncio.CancelledError):
            await run()


async def test_incompatible_scope_fails_closed():
    run, _, plan, chat = _scenario()
    plan.conditions.source_filters = ["mail"]
    result = await run()
    chat.assert_not_awaited()
    assert result.trace["query_expansion_skipped"] == "incompatible_filters"


async def test_duplicate_only_updates_scores_when_original_agrees():
    first = _row("a", "text", retrieval_score=0.1, correction_status="later_corrected")
    duplicate = _row("a", "text", retrieval_score=0.4)
    conflict = _row("a", "other", retrieval_score=0.8)
    assert merge_reviewed_matches([first, duplicate, conflict]) == [{**first, "retrieval_score": 0.4}]
