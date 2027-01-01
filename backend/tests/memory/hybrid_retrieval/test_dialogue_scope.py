"""Dialogue retrieval must preserve historical evidence and caller time bounds."""

from unittest.mock import AsyncMock

import pytest

from magi.memory.hybrid_retrieval.models import RetrievalConfig, RetrievalQuery
from magi.memory.hybrid_retrieval.service import HybridRetrievalService
from magi.memory.retrieval_projection import project_historical_recall


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "time_range,expected_ids",
    [
        ({}, ["old-name"]),
        ({"start": 1599999999.0, "end": 1600000001.0}, ["old-name"]),
        ({"start": 1700000000.0, "end": 1700000200.0}, []),
    ],
)
async def test_dialogue_recall_finds_old_conversation_without_inventing_time_bounds(
    historical_memory, time_range, expected_ids
):
    request = RetrievalQuery(
        query="当时我怎么提到 codename 的？",
        query_mode="exact_fact",
        user_id="u1",
        time_range=time_range,
    )

    class Intent:
        async def chat(self, **kwargs):
            return '{"query_mode":"episode_recall","content_query":"codename","recall_shape":{"dialogue":{"target":"exchange","request":"我怎么提到"}}}'

    service = HybridRetrievalService(historical_memory, llm_provider_bridge=Intent())
    decision = AsyncMock(wraps=service._intent_decider.decide)
    service._intent_decider.decide = decision
    payload = await service.query(request)
    assert [event["event_id"] for event in payload.l1_events] == expected_ids
    assert payload.trace["dialogue_target"] == "exchange"
    assert payload.trace["mode_source"] == "caller"
    assert payload.trace["resolved_query_mode"] == request.query_mode
    assert payload.trace["l1_retrieval_scopes"] == ["fact_authoritative", "review_required", "conversation_only"]
    decision.assert_awaited_once()
    assert decision.await_args.args[0].raw_time_range == (time_range or None)
    assert request.time_range == time_range
    assert request.query_mode == "exact_fact"
    answer = project_historical_recall(payload=payload, request=request)
    assert answer.query_mode == request.query_mode
    assert payload.trace["layer_quota"]["mode"] == answer.query_mode
    assert [item["memory_ref"] for item in answer.findings] == expected_ids


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "query,mode,expected_mode,source",
    [
        ("当时我怎么说 codename", "event_stream", "event_stream", "caller"),
        ("codename", "event_stream", "event_stream", "caller"),
        ("codename", None, "exact_fact", "default"),
    ],
)
async def test_without_model_the_host_preserves_executed_mode(
    historical_memory, monkeypatch, query, mode, expected_mode, source,
):
    from magi.memory.hybrid_retrieval import service_plan_execution

    execute = AsyncMock(wraps=service_plan_execution.execute_layer_plan)
    monkeypatch.setattr(service_plan_execution, "execute_layer_plan", execute)
    service = HybridRetrievalService(
        historical_memory, config=RetrievalConfig(intent_decider_llm_enabled=False)
    )
    payload = await service.query(RetrievalQuery(query=query, query_mode=mode, user_id="u1"))
    assert {event["event_id"] for event in payload.l1_events} == {"external-name", "old-name"}
    assert payload.trace["l1_retrieval_scopes"] == ["fact_authoritative", "review_required"]
    assert payload.trace["mode_source"] == source
    assert payload.trace["resolved_query_mode"] == expected_mode
    assert "dialogue_target" not in payload.trace
    assert "inferred_mode" not in payload.trace
    layers = [call.args[0].layer for call in execute.await_args_list]
    assert layers == (["L1"] if expected_mode == "event_stream" else ["L2", "L1"])


def test_scoped_result_keeps_its_route_even_if_diagnostics_are_removed_or_changed():
    from magi.memory.hybrid_retrieval.models import RetrievalPayload
    from magi.memory.hybrid_retrieval.retained_scope import RetainedSourceScope

    page = RetrievalPayload(
        l1_events=[{"evidence_class": "user_utterance", "event_id": "e", "content": "A remembered conversation", "timestamp": 1.0}],
        resolved_mode="experience_recall",
    )
    request = RetrievalQuery(query="memory", query_mode="current_state")
    scoped = RetainedSourceScope(("chat",), lambda row: True).restrict(page)
    scoped.trace.clear()
    for diagnostics in ({}, {"query_mode": "strategy", "resolved_query_mode": "wrong"}):
        scoped.trace.update(diagnostics)
        answer = project_historical_recall(payload=scoped, request=request)
        assert answer.query_mode == "experience_recall"
        assert scoped.trace["layer_quota"]["mode"] == answer.query_mode
        assert [item["memory_ref"] for item in answer.findings] == ["e"]
    with pytest.raises(ValueError, match="Unsupported query_mode"):
        RetrievalPayload(resolved_mode="unregistered")


@pytest.mark.parametrize(
    "cue,topic,expected",
    [
        ("What did you reply", "east dock", "reply"),
        ("What did you reply", "another conversation", "unanchored_reply"),
        ("What did you reply", "", "unanchored_reply"),
        ("east dock", "dock", None),
        ("invented speech", "east dock", None),
        (False, "east dock", None),
    ],
)
def test_request_and_referenced_topic_have_different_literal_boundaries(cue, topic, expected):
    from magi.memory.hybrid_retrieval.recall_shape import dialogue_target
    shape = {"dialogue": {"target": "reply", "request": cue, "topic": topic}}
    assert dialogue_target(shape, 'What did you reply to "east dock"?') == expected


@pytest.mark.asyncio
async def test_bare_reply_requests_do_not_search_or_imply_a_failed_search(historical_memory):
    class Intent:
        async def chat(self, **kwargs):
            return '{"recall_shape":{"dialogue":{"target":"reply","request":"¿Qué dijiste?"}}}'

    service = HybridRetrievalService(historical_memory, llm_provider_bridge=Intent())
    service._execute_query = AsyncMock(side_effect=AssertionError("No searchable topic"))
    request = RetrievalQuery(query="¿Qué dijiste?", user_id="u1")
    payload = await service.query(request)
    service._execute_query.assert_not_awaited()
    answer = project_historical_recall(payload=payload, request=request)
    assert answer.status == "ambiguous"
    assert answer.coverage["reason"] == "missing_conversation_anchor"
    assert not answer.findings and answer.insufficient_evidence
