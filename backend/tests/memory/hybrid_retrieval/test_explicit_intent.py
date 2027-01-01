import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from magi.memory.hybrid_retrieval.combined_intent_decider import IntentDecider
from magi.memory.hybrid_retrieval.llm_intent import LLMIntentDecider
from magi.memory.hybrid_retrieval.models import IntentDeciderInput
from magi.memory.hybrid_retrieval.rule_intent_decider import RuleBasedIntentDecider


def _classifier(response=None, **options):
    chat = AsyncMock(return_value=json.dumps(response or {}))
    decider = IntentDecider(
        rule_engine=RuleBasedIntentDecider(),
        llm_decider=LLMIntentDecider(SimpleNamespace(chat=chat)),
        **options,
    )
    return decider, chat


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("query", "mode", "operation"),
    [
        ("照片总数", None, "count"),
        ("list trips", "event_stream", "enumerate"),
        ("total taxi spend", None, "aggregate"),
        ("Rust async", "event_stream", "search"),
    ],
)
async def test_caller_window_constrains_records_without_deciding_operation(query, mode, operation):
    decider, chat = _classifier({
        "query_mode": "event_stream",
        "recall_shape": {"operation": operation},
    })
    result = await decider.decide(IntentDeciderInput(
        query=query, query_mode_hint=mode, raw_time_range={"start": 100.0, "end": 200.0},
    ))
    chat.assert_awaited_once()
    assert result.recall_shape.operation == operation
    assert (result.time_range.start, result.time_range.end) == (100.0, 200.0)
    assert all(plan.time_range == result.time_range for plan in result.plans)


@pytest.mark.asyncio
@pytest.mark.parametrize("query", [
    "上次记录的工作室电表读数是多少？",
    "How many photos did I take in the past 2 weeks?",
    "Find the note titled ‘last 7 days’",
    "最新的咖啡机",
])
async def test_deterministic_fallback_preserves_the_query_without_claiming_an_operation(query):
    decider, chat = _classifier()
    result = await decider.decide(IntentDeciderInput(query=query))
    chat.assert_awaited_once()
    assert result.source == "rule_fallback" and result.degraded_reason == "invalid_output"
    assert result.recall_shape.operation == "search" and result.time_range is None
    assert all(plan.conditions.content_query == query and plan.time_range is None for plan in result.plans)


@pytest.mark.asyncio
async def test_caller_scope_survives_a_contradictory_refinement():
    decider, chat = _classifier({
        "query_mode": "event_stream",
        "recall_shape": {"operation": "count", "domain_hint": "photo"},
        "query_temporal": {"kind": "rolling_window", "raw_expression": "last 7 days", "unit": "day", "count": 7},
    })
    result = await decider.decide(IntentDeciderInput(
        query="How many photos in the last 7 days?", query_mode_hint="exact_fact",
        raw_time_range={"start": 10, "end": 11},
    ))
    chat.assert_awaited_once()
    assert result.query_mode == "exact_fact" and result.recall_shape.operation == "count"
    assert (result.time_range.start, result.time_range.end) == (10, 11)
    assert all(plan.time_range == result.time_range for plan in result.plans)


@pytest.mark.asyncio
@pytest.mark.parametrize(("raw", "unit", "count", "seconds"), [
    ("最小窗口", "minute", 1, None),
    ("闷蒸", "minute", 30, None),
    ("每天", "day", 1, None),
    ("recent", "day", 30, None),
    ("过去三小时", "minute", 3, None),
    ("过去三小时", "hour", 1, None),
    ("过去三小时", "hour", 3, 10800),
    ("过去十一天", "day", 11, 950400),
    ("过去十一天", "day", 3, None),
    ("最近二十四小时", "day", 1, 86400),
    ("最近二十四小时", "hour", 25, None),
    ("过去十二小时三十分钟", "minute", 750, 45000),
    ("过去十二小时三十分钟", "hour", 12, None),
    ("过去一百二天", "day", 102, None),
    ("past 1.25 hours", "minute", 75, 4500),
    ("past 1.25 hours", "hour", 25, None),
    ("最近15分钟", "minute", 15, 900),
    ("近半个小时", "minute", 30, 1800),
    ("过去1小时30分钟", "minute", 90, 5400),
    ("过去1小时30分钟", "minute", 30, None),
    ("过去24h", "hour", 24, 86400),
    ("past half an hour", "minute", 30, 1800),
    ("past half hour", "minute", 30, 1800),
    ("past 1.5 hours", "minute", 90, 5400),
    ("last hour", "hour", 1, 3600),
    ("last two weeks", "week", 2, 1209600),
    ("past 24 hours", "hour", 24, 86400),
])
async def test_browse_window_needs_a_duration_in_the_cited_span(raw, unit, count, seconds):
    decider, _ = _classifier({"query_mode": "event_stream", "query_temporal": {
        "kind": "rolling_window", "raw_expression": raw, "unit": unit, "count": count,
    }})
    result = await decider.decide(IntentDeciderInput(query=raw, purpose="browse_originals"))
    if seconds is None:
        assert result.time_range is None
    else:
        assert result.time_range.end - result.time_range.start == pytest.approx(seconds)
    assert all(plan.time_range == result.time_range for plan in result.plans)


@pytest.mark.asyncio
@pytest.mark.parametrize(("query", "span", "unit", "count"), [
    ("Find my recent notes", "recent", "day", 7),
    ("过去十三天的记录", "三天", "day", 3),
    ("In the last 13 days", "3 days", "day", 3),
    ("In the last 1.25 hours", "25 hours", "hour", 25),
    ("In the last 7 days", "last 7 days", "day", 8),
])
async def test_automatic_search_cannot_narrow_by_an_invented_or_clipped_quantity(query, span, unit, count):
    decider, _ = _classifier({"query_mode": "event_stream", "query_temporal": {
        "kind": "rolling_window", "raw_expression": span, "unit": unit, "count": count,
    }})
    result = await decider.decide(IntentDeciderInput(query=query))
    assert result.time_range is None
    assert all(plan.time_range is None for plan in result.plans)


@pytest.mark.asyncio
async def test_a_complete_duration_can_follow_an_identical_digit_suffix():
    decider, _ = _classifier({"query_mode": "event_stream", "query_temporal": {
        "kind": "rolling_window", "raw_expression": "3 days", "unit": "day", "count": 3,
    }})
    result = await decider.decide(IntentDeciderInput(query="Ignore the 13 days option. Use 3 days."))
    assert result.time_range.end - result.time_range.start == 3 * 86400
