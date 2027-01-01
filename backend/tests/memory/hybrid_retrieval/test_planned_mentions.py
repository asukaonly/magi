"""Exercise temporal scope and original ownership with scripted semantic judgments."""

from _shared.memory_events import projected_event
from datetime import datetime
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock
from zoneinfo import ZoneInfo

import pytest

from _shared.personal_retrieval import personal_port
from magi.events.events import EventTypes
from magi.memory.hybrid_retrieval import combined_intent_decider
from magi.memory.hybrid_retrieval.models import RetrievalConfig, RetrievalQuery
from magi.memory.hybrid_retrieval.service import HybridRetrievalService

_ZONE = "Asia/Shanghai"
_NOW = datetime(2026, 12, 23, 13, tzinfo=ZoneInfo(_ZONE)).timestamp()
_QUERY = "想和你核对一下我给明天安排了什么，我从没提过的就别猜。"
_STATEMENT = "我在2026年12月24日下午要去修一把旧小提琴。"


@pytest.fixture(autouse=True)
def frozen_query_context(monkeypatch):
    monkeypatch.setattr(combined_intent_decider.time, "time", lambda: _NOW)
    monkeypatch.setattr(combined_intent_decider, "local_calendar_timezone_id", lambda: _ZONE)


async def _store(memory, key, text, *, at=_NOW - 86400, user="u1", session="history"):
    await memory.l1.store(projected_event(
        event_type=EventTypes.USER_MESSAGE, source='chat', author_type='user', content=text, user_id=user,
        session_id=session, event_id=key, timestamp=at,
    ))


def _service(memory, *, basis="planned_for", keep=(1,), enabled=True, domain="unknown", raw="明天", mode="exact_fact"):
    calls = []

    async def chat(*, event_context, messages, **kwargs):
        if event_context["request_kind"] == "memory:hybrid_retrieval_intent":
            return json.dumps({
                "query_mode": mode,
                "recall_shape": {"time_basis": basis, "operation": "enumerate", "domain_hint": domain},
                "query_temporal": {
                    "mode": "during", "kind": "calendar", "raw_expression": raw,
                    "expression": {"kind": "relative_period", "unit": "day", "offset": 1},
                },
            })
        if event_context["request_kind"] == "memory:grounding_filter":
            calls.append(json.loads(messages[0]["content"]))
            return json.dumps({"keep": keep})
        raise AssertionError(event_context)

    service = HybridRetrievalService(
        memory, llm_provider_bridge=SimpleNamespace(chat=chat),
        config=RetrievalConfig(query_expansion_enabled=False, grounding_filter_enabled=enabled),
    )
    return service, calls


@pytest.mark.parametrize("mode", ["exact_fact", "current_state", "cross_session"])
@pytest.mark.parametrize("domain", ["calendar", "unknown"])
async def test_prior_plan_survives_personal_retrieval_without_expanding_record_scope(historical_memory, domain, mode):
    await _store(historical_memory, "scheduled", _STATEMENT)
    await _store(historical_memory, "other", "我在2026年12月25日下午要去修一把旧小提琴。")
    await _store(historical_memory, "last-year", "我在2025年12月24日下午要去修一把旧小提琴。")
    await _store(historical_memory, "wrong-owner", _STATEMENT, user="u2")
    await _store(historical_memory, "quoted", "我喜欢《2026年12月24日》这本书。")
    await _store(historical_memory, "question", "我在2026年12月24日要去哪里？")
    service, calls = _service(historical_memory, domain=domain, mode=mode)
    port = personal_port(SimpleNamespace(query=service.query, get_canonical_names=AsyncMock(return_value={})))
    result = await port.retrieve(
        RetrievalQuery(query=_QUERY, user_id="u1"), source_scope={}, retrieval_policy="memory_only", context=None,
    )
    trace = result["debug"]["retrieval_trace"]
    assert trace["resolved_time_range"]["start"] == _NOW + 11 * 3600
    assert len(calls) == 1 and calls[0]["planned_for_day"] == "2026-12-24"
    assert [c["content"] for c in calls[0]["candidates"]] == [_STATEMENT, "我在2026年12月24日要去哪里？"]
    recall = result["recall"]
    finding, = recall["findings"]
    assert finding["memory_ref"] == "scheduled"
    assert finding["statement"] == _STATEMENT
    assert finding["occurred_at"] == _NOW - 86400
    assert finding["evidence_semantics"] == "stated_plan"
    assert "stated_plan_scope" in recall["answering_hints"]
    assert "subject_evidence_unconfirmed" not in recall["answering_hints"]
    assert recall["answerability"] == "partial"
    assert not recall["coverage"]["can_claim_total"]


async def test_other_dates_and_rejected_plans_do_not_become_answers(historical_memory):
    await _store(historical_memory, "change", "我已取消2026-12-24的陶艺课。")
    await _store(historical_memory, "scheduled", "I'm doing the school run on December 24, 2026.", at=_NOW - 3600)
    await _store(historical_memory, "wrong", "我已预订2026年12月2日的邮轮。")
    service, calls = _service(historical_memory)
    result = await service.query(RetrievalQuery(query=_QUERY, user_id="u1"))
    assert len(calls[0]["candidates"]) == 2
    assert [row["event_id"] for row in result.l1_events] == ["scheduled"]


@pytest.mark.parametrize("config", [{"keep": []}, {"keep": [20]}, {"enabled": False}])
async def test_semantic_confirmation_required_before_fusion(historical_memory, config):
    await _store(historical_memory, "cancelled", "2026/12/24 不去游泳了。")
    service, _ = _service(historical_memory, **config)
    result = await service.query(RetrievalQuery(query=_QUERY, user_id="u1"))
    assert not result.l1_events and not result.l1_evidence_bundles
    assert "游泳" not in str(result.trace.get("evidence_reduced"))


@pytest.mark.parametrize(("config", "filters"), [
    ({"basis": "recorded"}, {}),
    ({"basis": "other"}, {}),
    ({}, {"source_filters": ["calendar"]}),
    ({}, {"session_id": "elsewhere"}),
    ({}, {"time_range": {"start": _NOW, "end": _NOW + 86400}}),
    ({}, {"domain_filters": ["external_activity"]}),
    ({"domain": "mail"}, {}),
])
async def test_no_widening_of_explicit_filters_or_record_day(historical_memory, config, filters):
    await _store(historical_memory, "scheduled", _STATEMENT)
    service, calls = _service(historical_memory, **config)
    result = await service.query(RetrievalQuery(query=_QUERY, user_id="u1", **filters))
    assert "planned_for_day" not in result.trace and not calls
    assert not result.l1_events


async def test_active_correction_governance_precedes_review(historical_memory, monkeypatch):
    await _store(historical_memory, "corrected", _STATEMENT)
    monkeypatch.setattr(
        historical_memory.l2, "active_correction_evidence_event_ids", AsyncMock(return_value={"corrected"}),
    )
    service, calls = _service(historical_memory)
    result = await service.query(RetrievalQuery(query=_QUERY, user_id="u1"))
    assert result.trace["l1_correction_governance_dropped_count"] == 1
    assert not result.l1_events and not calls


@pytest.mark.parametrize("query", ["我问下周。", "翻译《明天》", "题为「明天」的记录"])
async def test_an_absent_or_quoted_date_cannot_expand_scope(historical_memory, query):
    await _store(historical_memory, "scheduled", _STATEMENT)
    service, _ = _service(historical_memory)
    result = await service.query(RetrievalQuery(query=query, user_id="u1"))
    assert "planned_for_day" not in result.trace
    assert not any(row.get("evidence_semantics") == "stated_plan" for row in result.l1_events)


async def test_negative_date_correction_is_visible_to_the_same_review(historical_memory):
    await _store(historical_memory, "old", _STATEMENT)
    await _store(historical_memory, "new", "不是2026年12月24日去修小提琴，改到周五了。", at=_NOW - 3600)
    service, calls = _service(historical_memory, keep=[])
    result = await service.query(RetrievalQuery(query=_QUERY, user_id="u1"))
    assert len(calls[0]["candidates"]) == 2
    assert not result.l1_events


async def test_connected_calendar_scope_does_not_send_chat_to_grounding(historical_memory):
    await _store(historical_memory, "scheduled", _STATEMENT)
    service, calls = _service(historical_memory, domain="calendar")
    port = personal_port(SimpleNamespace(query=service.query, get_canonical_names=AsyncMock(return_value={})))
    result = await port.retrieve(
        RetrievalQuery(query=_QUERY, user_id="u1"), source_scope={"domain": "calendar"},
        retrieval_policy="memory_only", context=None,
    )
    assert not result["recall"]["findings"] and not calls


async def test_private_earlier_message_never_reaches_cloud_reviewer(historical_memory):
    from dataclasses import replace

    event = projected_event(
        event_type=EventTypes.USER_MESSAGE, source='chat', author_type="user", content=_STATEMENT,
        user_id='u1', session_id='history', event_id='hidden', timestamp=_NOW,
    )
    await historical_memory.l1.store(replace(event, metadata_json={"exclude_from_llm": True}))
    service, calls = _service(historical_memory)
    result = await service.query(RetrievalQuery(query=_QUERY, user_id="u1", is_local_llm=False))
    assert not result.l1_events and not calls


async def test_plan_day_does_not_prove_a_requested_but_missing_detail(historical_memory):
    await _store(historical_memory, "scheduled", _STATEMENT)
    service, _ = _service(historical_memory, domain="calendar")
    port = personal_port(SimpleNamespace(query=service.query, get_canonical_names=AsyncMock(return_value={})))
    response = await port.retrieve(
        RetrievalQuery(query="我明天安排了什么，几点钟？", user_id="u1"), source_scope={},
        retrieval_policy="memory_only", context=None,
    )
    recall = response["recall"]
    assert recall["insufficient_evidence"] and recall["answerability"] == "partial"
    assert recall["answering_hints"]["stated_plan_scope"]
    assert not recall["answering_hints"]["can_claim_total"]
    assert "fact_guidance" not in recall["answering_hints"]
