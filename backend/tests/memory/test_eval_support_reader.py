"""Tests for eval-support memory reader."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from magi.memory.eval_support.contracts import EvalMemoryHit, EvalMemoryQuery
from magi.memory.eval_support.reader import EvalMemoryReader
from magi.memory.hybrid_retrieval.models import RetrievalPayload


@pytest.mark.asyncio
async def test_reader_returns_normalized_hits_without_chat_rendering() -> None:
    retrieval_service = MagicMock()
    retrieval_service.query = AsyncMock(
        return_value=RetrievalPayload(
            l1_events=[
                {
                    "event_id": "evt-1",
                    "session_id": "session-1",
                    "turn_id": "turn-1", "author_type": "assistant", "timestamp": 90.0,
                    "metadata": {"turn_id": "invented", "author_type": "user"},
                    "content": "hello there",
                    "importance_score": 0.8,
                },
                {
                    "event_id": "evt-2",
                    "session_id": "session-2",
                    "turn_id": "turn-2",
                    "content": "another memory",
                    "importance_score": 0.7,
                },
            ],
            l1_evidence_bundles=[
                {
                    "session_id": "session-1",
                    "hit_event_ids": ["evt-1"],
                    "events": [{"content": "ineligible original"}],
                    "answer_events": [
                        {
                            "event_id": "evt-1",
                            "turn_id": "turn-1",
                            "content": "hello there",
                        }
                    ],
                    "neighbor_expansion_applied": False,
                }
            ],
            trace={"intent_source": "rule_fallback"},
        )
    )
    reader = EvalMemoryReader(retrieval_service)

    result = await reader.query_memory(
        EvalMemoryQuery(
            namespace="benchmark/longmemeval/run-1/q-1",
            query="What did I say?",
            query_timestamp=200.0,
        )
    )

    assert result.retrieved_session_ids == ["session-1", "session-2"]
    assert result.retrieved_turn_ids == ["turn-1", "turn-2"]
    assert result.retrieved_event_ids == ["evt-1", "evt-2"]
    assert result.trace["intent_source"] == "rule_fallback"
    assert result.evidence_bundles[0]["session_id"] == "session-1"
    assert [row["content"] for row in result.evidence_bundles[0]["events"]] == ["hello there"]
    assert isinstance(result.hits[0], EvalMemoryHit)
    assert (result.hits[0].speaker, result.hits[0].timestamp) == ("assistant", 90.0)

    request = retrieval_service.query.await_args.args[0]
    assert request.user_id == "benchmark/longmemeval/run-1/q-1"
    assert request.session_id is None
    assert request.query == "What did I say?"
    assert request.limit == 20
    assert request.query_mode is None
    assert request.time_range == {}
    assert request.reference_utc == 200.0


@pytest.mark.asyncio
async def test_reader_uses_namespace_as_memory_user_scope() -> None:
    captured = {}

    async def _fake_query(request):  # type: ignore[no-untyped-def]
        captured["user_id"] = request.user_id
        captured["session_id"] = request.session_id
        captured["query_mode"] = request.query_mode
        return RetrievalPayload()

    retrieval_service = MagicMock()
    retrieval_service.query = _fake_query
    reader = EvalMemoryReader(retrieval_service)

    await reader.query_memory(
        EvalMemoryQuery(
            namespace="benchmark/longmemeval/run-1/q-1",
            query="What changed?",
            query_timestamp=300.0,
            mode="exact_fact",
            top_k=5,
        )
    )

    assert captured == {
        "user_id": "benchmark/longmemeval/run-1/q-1",
        "session_id": None,
        "query_mode": "exact_fact",
    }


@pytest.mark.asyncio
async def test_reader_l1_only_mode_bypasses_hybrid_retrieval() -> None:
    retrieval_service = MagicMock()
    retrieval_service.query = AsyncMock(side_effect=AssertionError("hybrid retrieval should not be used"))

    l1_store = MagicMock()
    l1_store.query_events = AsyncMock(
        return_value=[
            {
                "event_id": "evt-2",
                "session_id": "session-1",
                "turn_id": "turn-2",
                "content": "The first issue after service was a brake squeal.",
                "timestamp": 20.0,
            },
            {
                "event_id": "evt-1",
                "session_id": "session-1",
                "turn_id": "turn-1",
                "content": "I booked the first service yesterday.",
                "timestamp": 10.0,
            },
        ]
    )

    reader = EvalMemoryReader(retrieval_service, l1_store=l1_store)

    result = await reader.query_memory(
        EvalMemoryQuery(
            namespace="benchmark/longmemeval/run-1/q-1",
            query="What was the first issue after service?",
            mode="l1_only",
            top_k=1,
        )
    )

    l1_store.query_events.assert_awaited_once_with(
        user_id="benchmark/longmemeval/run-1/q-1",
        limit=50,
    )
    assert [hit.event_id for hit in result.hits] == ["evt-2"]
    assert result.trace["intent_source"] == "eval_l1_only"
    assert result.trace["candidate_count"] == 2


@pytest.mark.asyncio
async def test_chinese_l1_only_rank_prioritizes_lexical_match_before_date():
    store = MagicMock()
    store.query_events = AsyncMock(return_value=[
        {"event_id": "noise", "timestamp": 900000, "author_type": "assistant", "content": "实际没有"},
        {"event_id": "original", "timestamp": 10, "author_type": "user", "content": "我的相机是北极星"},
    ])
    result = await EvalMemoryReader(None, l1_store=store).query_memory(EvalMemoryQuery(
        namespace="benchmark/test/run/q", query="相机", mode="l1_only", top_k=1,
    ))
    hit, = result.hits
    assert (hit.event_id, hit.speaker, hit.timestamp) == ("original", "user", 10)


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["l1_only", "auto"])
async def test_reader_never_uses_an_application_owner(mode):
    reader = EvalMemoryReader(None)
    with pytest.raises(ValueError, match="namespace"):
        await reader.query_memory(EvalMemoryQuery(namespace="local_user", query="who", mode=mode))


@pytest.mark.asyncio
async def test_diagnostic_read_applies_provider_policy_before_ranking():
    store = MagicMock()
    store.query_events = AsyncMock(return_value=[
        {"event_id": "device", "content": "station", "timestamp": 2, "metadata_json": {"exclude_from_llm": True}},
        {"event_id": "shareable", "content": "station", "timestamp": 1},
    ])
    reader = EvalMemoryReader(None, l1_store=store)
    query = EvalMemoryQuery(namespace="benchmark/test/run/q", query="station", mode="l1_only", top_k=1)
    private = await reader.query_memory(query, is_local_llm=True)
    cloud = await reader.query_memory(query, is_local_llm=False)
    assert private.retrieved_event_ids == ["device"]
    assert cloud.retrieved_event_ids == ["shareable"]
    assert cloud.trace["egress_privacy"]["excluded_local_only_count"] == 1
