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
@pytest.mark.parametrize(
    ("query", "operation", "domain", "days"),
    [
        ("What was my latest parking spot?", "latest_observation", "unknown", None),
        ("Which song did I play most recently?", "latest_observation", "music", None),
        ("我最近一次听的是哪首歌？", "latest_observation", "music", None),
        ("显示我的最新停车记录", "latest_observation", "unknown", None),
        ("Find my notes from the last 7 days", "search", "notes", 7),
        ("查过去7天的笔记", "search", "notes", 7),
        ("最近7天我有几个浏览记录？", "count", "browser", 7),
        ("How many photos did I take in the past 2 weeks?", "count", "photo", 14),
        ("我过去七天一共记下了几笔开销？", "count", "unknown", 7),
        ("Find my notes from the past seven days.", "search", "notes", 7),
        ("公益图书馆还书柜最近一次的取件密码是什么？", "latest_observation", "unknown", None),
        ("取件柜密码现在改成多少了？", "latest_observation", "unknown", None),
        ("上次记录的工作室电表读数是多少？", "latest_observation", "unknown", None),
        ("我过去2周听过多少次《最新》？", "count", "music", 14),
        ('Find notes titled "most recent"', "search", "notes", None),
        ("检索题为《过去7天》的笔记", "search", "notes", None),
        ("Do not count, show my latest parking record", "latest_observation", "unknown", None),
        ("不用统计次数，找最近一次停车记录", "latest_observation", "unknown", None),
    ],
)
async def test_direct_requests_bypass_model_and_keep_original_evidence(
    query, operation, domain, days
):
    decider, chat = _classifier()
    result = await decider.decide(IntentDeciderInput(query=query))
    chat.assert_not_awaited()
    assert result.source == "rule_fast_path"
    assert result.recall_shape.operation == operation
    assert result.recall_shape.domain_hint == domain
    assert all(plan.conditions.content_query == query for plan in result.plans)
    assert all(plan.time_range == result.time_range for plan in result.plans)
    if days is None:
        assert result.time_range is None
    else:
        assert result.time_range.end - result.time_range.start == days * 86_400


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "query",
    [
        "Why were my latest browser visits different?",
        "Compare the last 7 days with the past 2 weeks",
        "最近7天浏览最多的网站与去年相比有什么变化？",
        "Read the attachments in my latest email",
        "What was the latest temperature recorded at Harbor Station?",
        "How many tracks excluding jazz?",
        "Show the latest 5 tracks",
        "我同事最近一次听的歌是什么？",
    ],
)
async def test_requests_needing_semantic_details_still_call_model(query):
    decider, chat = _classifier({"query_mode": "summary"})
    decision = await decider.decide(IntentDeciderInput(query=query))
    chat.assert_awaited_once()
    assert decision.source == "llm"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("query", "phrase", "operation"),
    [
        ("不需要最新，就查那次电表记录", "最新", "latest_observation"),
        ("I do not need the latest reading", "latest", "latest_observation"),
        ("不要限制最近7天，查所有记录", "最近7天", "search"),
        ("Find the phrase ‘last 7 days’ without a time restriction", "last 7 days", "search"),
        ("Don't ask how many; give me a summary", "how many", "count"),
        ("Explain what the title 《最新》 refers to", "最新", "latest_observation"),
    ],
)
async def test_semantic_path_rejects_quoted_or_negated_model_cues(query, phrase, operation):
    decider, chat = _classifier(
        {
            "recall_shape": {"domain_hint": "unknown", "operation": operation},
            "query_temporal": {
                "kind": "rolling_window",
                "raw_expression": phrase,
                "unit": "day",
                "count": 7,
            },
        },
        fast_path_enabled=False,
    )
    result = await decider.decide(IntentDeciderInput(query=query))
    chat.assert_awaited_once()
    assert result.recall_shape.operation == "search"
    assert result.time_range is None


@pytest.mark.asyncio
async def test_caller_time_range_and_mode_stay_authoritative_on_explicit_time_window():
    decider, chat = _classifier()
    result = await decider.decide(
        IntentDeciderInput(
            query="How many photos in the last 7 days?",
            query_mode_hint="exact_fact",
            raw_time_range={"start": 10, "end": 11},
        )
    )
    chat.assert_not_awaited()
    assert result.query_mode == "exact_fact"
    assert (result.time_range.start, result.time_range.end) == (10, 11)


@pytest.mark.asyncio
@pytest.mark.parametrize(("query", "expected"), [
    ("最后一次记录的树苗高度是多少？", "latest_observation"),
    ("上次测量的包裹重量是多少？", "latest_observation"),
    ("What was the last pressure recorded for this valve?", "latest_observation"),
    ("比较上一次测量和昨天的值", "search"),
    ("Find the term ‘last recorded’", "search"),
    ("不需要最后一次记录的重量", "search"),
])
async def test_last_recorded_value_survives_an_unhelpful_search_suggestion(query, expected):
    decider, _ = _classifier({"query_mode": "exact_fact", "recall_shape": {"operation": "search"}}, fast_path_enabled=False)
    result = await decider.decide(IntentDeciderInput(query=query))
    assert result.recall_shape.operation == expected


@pytest.mark.asyncio
async def test_inferred_current_state_cannot_drop_explicit_retained_measurement_operation():
    decider, _ = _classifier({"query_mode": "current_state", "recall_shape": {
        "domain_hint": "photo", "operation": "search", "freshness": "retained",
    }}, fast_path_enabled=False)
    result = await decider.decide(IntentDeciderInput(query="北门石柱最后一次记录的高度是多少？"))
    assert result.recall_shape.operation == "latest_observation"
    assert result.recall_shape.freshness == "retained"


@pytest.mark.asyncio
@pytest.mark.parametrize(("raw", "unit", "count", "seconds"), [
    ("最小窗口", "minute", 1, None),
    ("闷蒸", "minute", 30, None),
    ("每天", "day", 1, None),
    ("recent", "day", 30, None),
    ("过去三小时", "minute", 3, None),
    ("过去三小时", "hour", 1, None),
    ("过去三小时", "hour", 3, 10800),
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
    }}, fast_path_enabled=False)
    result = await decider.decide(IntentDeciderInput(query=raw, purpose="browse_originals"))
    if seconds is None:
        assert result.time_range is None
    else:
        assert result.time_range.end - result.time_range.start == pytest.approx(seconds)
    assert all(plan.time_range == result.time_range for plan in result.plans)


@pytest.mark.asyncio
@pytest.mark.parametrize(("query", "latest"), [
    ("东关站最近一次的气温是多少？", True),
    ("其他站最新的湿度是多少？", True),
    ("东关站最近一次的气温和昨天对比", False),
    ("东关站最新3条记录", False),
    ("东关站最新三条气温记录分别是多少？", False),
    ("东关站最新两次的温度差是多少？", False),
    ("What are the latest two values recorded at North Station?", False),
    ("查询《东关站最近一次的气温》", False),
])
async def test_named_observation_keeps_explicit_recency_after_browse_refinement(query, latest):
    decider, _ = _classifier({"query_mode": "exact_fact", "recall_shape": {"operation": "search"}},
                             fast_path_enabled=False)
    result = await decider.decide(IntentDeciderInput(query=query, purpose="browse_originals"))
    assert result.recall_shape.operation == ("latest_observation" if latest else "search")
