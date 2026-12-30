"""Indexical routing must preserve historical evidence and caller time bounds."""

from unittest.mock import AsyncMock

import pytest

from magi.core.recall_dialogue import ConversationTurn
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
async def test_indexical_recall_finds_old_conversation_without_inventing_time_bounds(
    historical_memory, time_range, expected_ids
):
    request = RetrievalQuery(
        query="当时 codename",
        query_mode="exact_fact",
        user_id="u1",
        time_range=time_range,
        conversation_context=[
            ConversationTurn(role="user", content="你知道我是谁吗", timestamp=1700000070.0),
            ConversationTurn(role="assistant", content="codename", timestamp=1700000100.0),
        ],
    )
    service = HybridRetrievalService(
        historical_memory, config=RetrievalConfig(intent_decider_llm_enabled=False)
    )
    decision = AsyncMock(wraps=service._intent_decider.decide)
    service._intent_decider.decide = decision
    payload = await service.query(request)
    assert [event["event_id"] for event in payload.l1_events] == expected_ids
    assert payload.trace["indexical_resolved"] is True
    assert payload.trace["indexical_cue"] == "当时"
    assert payload.trace["mode_source"] == "indexical_override"
    assert payload.trace["resolved_query_mode"] == "episode_recall"
    assert payload.trace["l1_retrieval_scopes"] == ["conversation_only"]
    decision.assert_awaited_once()
    assert decision.await_args.args[0].raw_time_range == (time_range or None)
    assert request.time_range == time_range
    assert request.query_mode == "exact_fact"
    answer = project_historical_recall(payload=payload, request=request)
    assert answer.query_mode == "episode_recall"
    assert payload.trace["layer_quota"]["mode"] == answer.query_mode
    assert [item["memory_ref"] for item in answer.findings] == expected_ids


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "query,mode,expected_mode,source,orphaned",
    [
        ("当时 codename", "event_stream", "event_stream", "caller", "当时"),
        ("codename", "event_stream", "event_stream", "caller", None),
        ("codename", None, "exact_fact", "default", None),
    ],
)
async def test_unresolved_indexical_input_preserves_executed_mode(
    historical_memory, monkeypatch, query, mode, expected_mode, source, orphaned
):
    from magi.memory.hybrid_retrieval import service_plan_execution

    execute = AsyncMock(wraps=service_plan_execution.execute_layer_plan)
    monkeypatch.setattr(service_plan_execution, "execute_layer_plan", execute)
    service = HybridRetrievalService(
        historical_memory, config=RetrievalConfig(intent_decider_llm_enabled=False)
    )
    payload = await service.query(RetrievalQuery(query=query, query_mode=mode, user_id="u1"))
    assert {event["event_id"] for event in payload.l1_events} == {"external-name"}
    assert payload.trace["l1_retrieval_scopes"] == ["fact_authoritative"]
    assert payload.trace["mode_source"] == source
    assert payload.trace["resolved_query_mode"] == expected_mode
    assert payload.trace.get("indexical_cue_orphaned") == orphaned
    assert "indexical_resolved" not in payload.trace
    assert "inferred_mode" not in payload.trace
    layers = [call.args[0].layer for call in execute.await_args_list]
    assert layers == (["L1"] if expected_mode == "event_stream" else ["L2", "L1"])


def test_scoped_result_keeps_its_route_even_if_diagnostics_are_removed_or_changed():
    from magi.memory.hybrid_retrieval.models import RetrievalPayload
    from magi.memory.hybrid_retrieval.retained_scope import RetainedSourceScope

    page = RetrievalPayload(
        l1_events=[{"evidence_class": "user_question", "event_id": "e", "content": "A remembered conversation", "timestamp": 1.0}],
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
