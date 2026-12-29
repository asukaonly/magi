"""Unified grounding contracts: exact evidence selection and safe degradation."""

from __future__ import annotations

import asyncio
import json
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from magi.memory.hybrid_retrieval.grounding_filter import GroundingFilter
from magi.memory.hybrid_retrieval.grounding_filter_prompt import (
    CONTENT_CAP_CHARS,
)
from magi.memory.hybrid_retrieval.models import RetrievalPayload, RetrievalQuery


def _payload(event_count=3, relationship_count=3):
    return RetrievalPayload(
        l1_events=[
            {
                "event_id": f"event-{i}",
                "source": "screenshot_timeline",
                "content": f"Distinct OCR record {i}",
                "timestamp": 1779944800 + i,
            }
            for i in range(event_count)
        ],
        l2_relationships=[
            {
                "subject_id": f"person-{i}",
                "object_id": f"boss-{i}",
                "predicate": "REPORTS_TO",
                "natural_summary": f"同事 {i} 向老板 {i} 汇报",
                "confidence": 0.8,
            }
            for i in range(relationship_count)
        ],
        l3_reflections=[{"id": "unrelated-summary", "content": "Preserve this layer"}],
        trace={"retrieval": {"channel": "original"}},
    )


def _request(query="我同事的老板是谁"):
    return RetrievalQuery(query=query, user_id="local_user")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "events,rels,keep,event_rows,rel_rows",
    [
        pytest.param(3, 0, [1, 3], [0, 2], [], id="events"),
        pytest.param(0, 3, [1, 3], [], [0, 2], id="relationships"),
        pytest.param(3, 4, [2, 5], [1], [1], id="unified-index-offset"),
        pytest.param(1, 1, [2], [], [0], id="two-combined-candidates"),
        pytest.param(3, 3, [2, 2, 1, 5, 5], [1, 0], [1], id="deduplicate-indices"),
        pytest.param(3, 0, [], [], [], id="empty-event-verdict"),
        pytest.param(0, 3, [], [], [], id="empty-relationship-verdict"),
        pytest.param(3, 3, [], [], [], id="empty-mixed-verdict"),
    ],
)
async def test_one_verdict_selects_exact_evidence(events, rels, keep, event_rows, rel_rows):
    payload = _payload(events, rels)
    before = deepcopy(payload)
    bridge = SimpleNamespace(
        chat=AsyncMock(return_value=json.dumps({"keep": keep, "why": "relevant"}))
    )
    out = await GroundingFilter(llm_bridge=bridge).apply(payload, _request())
    assert out is payload
    assert out.l1_events == [before.l1_events[i] for i in event_rows]
    assert out.l2_relationships == [before.l2_relationships[i] for i in rel_rows]
    assert out.l3_reflections == before.l3_reflections
    assert out.trace["retrieval"] == before.trace["retrieval"]
    bridge.chat.assert_awaited_once()
    prompt = json.loads(bridge.chat.await_args.kwargs["messages"][0]["content"])
    assert prompt["query"] == _request().query
    assert [c["idx"] for c in prompt["candidates"]] == list(range(1, events + rels + 1))
    assert [c["type"] for c in prompt["candidates"]] == ["event"] * events + ["relationship"] * rels
    assert [c["content"] for c in prompt["candidates"][:events]] == [
        e["content"] for e in before.l1_events
    ]
    assert [c["statement"] for c in prompt["candidates"][events:]] == [
        r["natural_summary"] for r in before.l2_relationships
    ]
    trace = out.trace["grounding_filter"]
    assert {
        k: trace[k]
        for k in (
            "applied",
            "input_count",
            "input_events",
            "input_relationships",
            "kept_events",
            "kept_relationships",
            "kept_count",
            "why",
        )
    } == {
        "applied": True,
        "input_count": events + rels,
        "input_events": events,
        "input_relationships": rels,
        "kept_events": len(event_rows),
        "kept_relationships": len(rel_rows),
        "kept_count": len(event_rows) + len(rel_rows),
        "why": "relevant",
    }
    assert "grounding_filter_l2" not in out.trace
    if not keep:
        assert trace["all_dropped"] is True


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "response,reason",
    [
        pytest.param("not JSON", "bad_response_shape", id="malformed-json"),
        pytest.param('{"no_keep_field":true}', "bad_response_shape", id="missing-key"),
        pytest.param("", "bad_response_shape", id="empty-response"),
        pytest.param('{"keep":["1","4"]}', "bad_response_shape", id="string-indices"),
        pytest.param('{"keep":[true,false,2]}', "bad_response_shape", id="boolean-indices"),
        pytest.param('{"keep":[1.5]}', "bad_response_shape", id="float-index"),
        pytest.param('{"keep":[{}]}', "bad_response_shape", id="object-index"),
        pytest.param('{"keep":[1,"bad"]}', "bad_response_shape", id="partly-valid-types"),
        pytest.param('{"keep":[1,999,2]}', "no_valid_indices", id="partly-valid-range"),
        pytest.param('{"keep":[999]}', "no_valid_indices", id="all-out-of-range"),
        pytest.param('{"keep":[0]}', "no_valid_indices", id="zero-index"),
        pytest.param(RuntimeError("private model payload 759124"), "llm_exception:RuntimeError", id="provider-error"),
        pytest.param("hang", "llm_timeout", id="timeout"),
    ],
)
async def test_failed_verdict_preserves_complete_ordered_payload(response, reason, caplog):
    # Include evidence beyond the 60-per-type model window to catch tail loss.
    payload = _payload(61, 62)
    before = deepcopy(payload)
    cancelled = asyncio.Event()

    async def hang(**_kwargs):
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()

    chat = AsyncMock(return_value=response)
    if isinstance(response, Exception):
        chat.side_effect = response
    elif response == "hang":
        chat.side_effect = hang
    out = await GroundingFilter(llm_bridge=SimpleNamespace(chat=chat), timeout_seconds=0.01).apply(
        payload, _request()
    )
    assert out is payload
    assert out.l1_events == before.l1_events
    assert out.l2_relationships == before.l2_relationships
    assert out.l3_reflections == before.l3_reflections
    assert out.trace["retrieval"] == before.trace["retrieval"]
    assert out.trace["grounding_filter"]["applied"] is False
    assert out.trace["grounding_filter"]["degraded_reason"] == reason
    assert "private model payload 759124" not in caplog.text
    assert "grounding_filter_l2" not in out.trace
    chat.assert_awaited_once()
    if response == "hang":
        assert cancelled.is_set()


@pytest.mark.asyncio
@pytest.mark.parametrize("events,rels", [(3, 0), (0, 3), (3, 3)])
@pytest.mark.parametrize("mode", ["no-bridge", "disabled"])
async def test_disabled_filter_preserves_payload_without_model_call(events, rels, mode):
    payload = _payload(events, rels)
    before = deepcopy(payload)
    chat = AsyncMock(return_value='{"keep":[]}')
    bridge = None if mode == "no-bridge" else SimpleNamespace(chat=chat)
    out = await GroundingFilter(llm_bridge=bridge, enabled=mode != "disabled").apply(
        payload, _request()
    )
    assert out == before
    chat.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "events,rels,query,reason",
    [
        (0, 0, "query", "trivial_count"),
        (2, 2, "  ", "empty_query"),
    ],
)
async def test_unjudgeable_payload_skips_model(events, rels, query, reason):
    payload = _payload(events, rels)
    before = deepcopy(payload)
    chat = AsyncMock(return_value='{"keep":[]}')
    out = await GroundingFilter(llm_bridge=SimpleNamespace(chat=chat)).apply(
        payload, _request(query)
    )
    assert out.l1_events == before.l1_events
    assert out.l2_relationships == before.l2_relationships
    assert out.l3_reflections == before.l3_reflections
    assert out.trace["grounding_filter"] == {
        "applied": False,
        "skipped_reason": reason,
        "input_count": events + rels,
    }
    assert "grounding_filter_l2" not in out.trace
    chat.assert_not_awaited()


@pytest.mark.asyncio
async def test_prose_wrapped_verdict_is_applied():
    payload = _payload(3, 0)
    expected = deepcopy(payload.l1_events[1])
    chat = AsyncMock(return_value='Sure! Here is the result:\n{"keep":[2],"why":"matched"}\nDone.')
    out = await GroundingFilter(llm_bridge=SimpleNamespace(chat=chat)).apply(payload, _request())
    assert out.l1_events == [expected]
    assert out.trace["grounding_filter"]["why"] == "matched"
    chat.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "query",
    [
        "Summarize my music preferences",
        "List my preferences",
        "Tell me about Jazz",
        "What are Caroline's new shoes used for?",
    ],
)
async def test_unresolved_names_never_remove_candidates_before_model(query):
    payload = _payload(2, 1)
    payload.l1_events[0]["content"] = 'Melanie said, "I bought shoes."'
    payload.l2_relationships[0].update(subject_name="Asuka", natural_summary="Asuka likes jazz")
    before = deepcopy(payload)
    chat = AsyncMock(return_value='{"keep":[1,2,3]}')
    out = await GroundingFilter(llm_bridge=SimpleNamespace(chat=chat)).apply(
        payload, _request(query)
    )
    assert out.l1_events == before.l1_events
    assert out.l2_relationships == before.l2_relationships
    chat.assert_awaited_once()


@pytest.mark.asyncio
async def test_full_ocr_reaches_model_and_drives_evidence_selection():
    payload = _payload(3, 0)
    payload.l1_events[2]["content"] = (
        "EXPLORER OPEN EDITORS MAGI " * 10 + "上次猫熬我，请假熬了它三天 摇醒"
    )
    expected = deepcopy(payload.l1_events[2])

    def select(**kwargs):
        prompt = json.loads(kwargs["messages"][0]["content"])
        assert prompt["candidates"][2]["content"] == expected["content"]
        return json.dumps(
            {"keep": [c["idx"] for c in prompt["candidates"] if "猫熬我" in c["content"]]}
        )

    chat = AsyncMock(side_effect=select)
    out = await GroundingFilter(llm_bridge=SimpleNamespace(chat=chat)).apply(
        payload, _request("猫叫醒人的图")
    )
    assert out.l1_events == [expected]
    chat.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["event", "relationship"])
@pytest.mark.parametrize("excess", [-1, 0, 500])
async def test_model_content_cap_preserves_exact_prefix(kind, excess):
    payload = _payload(1, 1)
    content = ("0123456789猫" * 500)[: CONTENT_CAP_CHARS + excess]
    field = "content" if kind == "event" else "natural_summary"
    record = payload.l1_events[0] if kind == "event" else payload.l2_relationships[0]
    record[field] = content
    before = deepcopy(payload)
    chat = AsyncMock(return_value='{"keep":[1,2]}')
    out = await GroundingFilter(llm_bridge=SimpleNamespace(chat=chat)).apply(payload, _request())
    prompt = json.loads(chat.await_args.kwargs["messages"][0]["content"])
    candidate = prompt["candidates"][0 if kind == "event" else 1]
    expected = content if excess <= 0 else content[:CONTENT_CAP_CHARS] + "…[truncated]"
    assert candidate["content" if kind == "event" else "statement"] == expected
    assert out.l1_events == before.l1_events
    assert out.l2_relationships == before.l2_relationships


@pytest.mark.asyncio
async def test_dialogue_prompt_identifies_speaker_without_inventing_query_people():
    event = {
        "content": 'DATE: 3:40 pm on 12 June, 2023\nMelanie said, "I bought new running shoes."'
    }
    chat = AsyncMock(return_value='{"keep":[]}')
    await GroundingFilter(llm_bridge=SimpleNamespace(chat=chat)).apply(
        RetrievalPayload(l1_events=[event]), _request("What are Caroline's new shoes used for?")
    )
    body = json.loads(chat.await_args.kwargs["messages"][0]["content"])
    assert "query_named_people" not in body
    assert body["candidates"][0]["speaker"] == "Melanie"


@pytest.mark.asyncio
@pytest.mark.parametrize("query", ["我的相机放在哪里？", "Where did I put my camera", "我的相机放在哪"])
@pytest.mark.parametrize("events,rels", [(1, 0), (0, 1)])
async def test_single_factual_candidate_is_judged_even_under_batch_threshold(query, events, rels):
    payload = _payload(events, rels)
    if events:
        payload.l1_events[0]["content"] = "我的租房合同放在第二个抽屉。"
    chat = AsyncMock(return_value='{"keep":[]}')
    result = await GroundingFilter(llm_bridge=SimpleNamespace(chat=chat), min_candidates=16).apply(
        payload, _request(query)
    )
    chat.assert_awaited_once()
    assert result.trace["grounding_filter"]["all_dropped"]
    assert result.l1_events == result.l2_relationships == []


@pytest.mark.asyncio
@pytest.mark.parametrize(("question", "wrong", "correct"), [
    ("Last measured height?", "The weight was 60 kg.", "The height was 162 cm."),
    ("Latest recorded tension?", "The length is 18 inches.", "The tension is 15 newtons."),
    ("Latest air temperature at Lake station?", "Pine station air temperature was 5.", "Lake station air temperature was 8."),
    ("北门石柱最后一次记录的高度是多少？", "南门石柱的高度是两米。", "北门石柱的高度为三米。"),
    ("北门石柱上次测量的高度是多少？", "北门石柱宽度是八十厘米。", "北门石柱的高度为三米。"),
    ("东关站最近一次的气温？", "东关站的水温是九度。", "东关测站的气温是十度。"),
])
async def test_measurement_mismatch_overrides_a_positive_vote(question, wrong, correct):
    payload = _payload(2, 0)
    payload.trace["recall_shape"] = {"operation": "latest_observation"}
    payload.l1_events[0]["content"] = wrong
    payload.l1_events[1]["content"] = correct
    chat = AsyncMock(return_value='{"keep":[1,2]}')
    result = await GroundingFilter(llm_bridge=SimpleNamespace(chat=chat)).apply(payload, _request(question))
    assert [event["content"] for event in result.l1_events] == [correct]


@pytest.mark.asyncio
async def test_model_dropping_a_more_recent_comparable_measurement_limits_the_claim():
    payload = _payload(2, 0)
    payload.trace["recall_shape"] = {"operation": "latest_observation"}
    payload.l1_events[0]["content"] = "East station air temperature was 11."
    payload.l1_events[1]["content"] = "Outdoor thermometer at East station showed 15."
    chat = AsyncMock(return_value='{"keep":[1]}')
    query = _request("Latest air temperature at East station?")
    result = await GroundingFilter(llm_bridge=SimpleNamespace(chat=chat)).apply(payload, query)
    assert result.trace["observation_ambiguous"]
    assert len(result.l1_events) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(("quote", "index", "direct"), [
    ("A paper ticket says the ferry sailed from Beaufort.", 1, True),
    ("from Beaufort.", 1, False),
    ("A paper ticket says the ferry sailed from Beaufort.", True, False),
    ("A paper ticket says the ferry sailed from Beaufort.", 2, False),
    ("A paper ticket says the ferry sailed from the marina.", 1, False),
    ("A paper ticket says the ferry sailed from Beaufort.", 9, False),
])
async def test_verbatim_fact_support_follows_only_its_visible_record(quote, index, direct):
    from magi.memory.answer_support import fact_limit

    payload = _payload(2, 0)
    text = "A paper ticket says the ferry sailed from Beaufort."
    payload.l1_events[0]["content"] = text
    payload.l1_events[1]["content"] = text
    query = "Where did the island shuttle depart from?"
    verdict = {"keep": [1], "support": [{"idx": index, "quote": quote}]}
    bridge = SimpleNamespace(chat=AsyncMock(return_value=json.dumps(verdict)))
    result = await GroundingFilter(llm_bridge=bridge).apply(payload, _request(query))
    assert len(result.l1_events) == 1
    assert text not in str(result.trace)
    finding = {"kind": "event", "statement": text, "memory_ref": "event-0"}
    def supported(item):
        return fact_limit(query, result.trace, [item], events=result.l1_events) is None
    assert supported(finding) is direct
    assert not supported({**finding, "statement": "A paper ticket."})
    assert not supported({**finding, "memory_ref": "event-1"})
    assert not supported({**finding, "kind": "source_record"})


@pytest.mark.asyncio
async def test_quoted_falsehood_does_not_get_grounded_and_excerpt_cannot_drop_negation():
    from magi.memory.answer_support import fact_limit

    payload = _payload(1, 0)
    text = "The ferry did not leave from Beaufort."
    payload.l1_events[0]["content"] = text
    query = "Where did the island shuttle depart from?"
    verdict = {"keep": [1], "support": [{"idx": 1, "quote": text}, {"idx": 1, "quote": "leave from Beaufort."}]}
    bridge = SimpleNamespace(chat=AsyncMock(return_value=json.dumps(verdict)))
    result = await GroundingFilter(llm_bridge=bridge).apply(payload, _request(query))
    finding = {"kind": "event", "statement": text, "memory_ref": "event-0"}
    assert fact_limit(query, result.trace, [finding], events=result.l1_events) is not None


@pytest.mark.asyncio
@pytest.mark.parametrize("response", [
    {"support": []}, {"keep": []}, {"support": [{"idx": 17, "quote": "Distinct OCR record 16"}]},
    {"support": [{"idx": 2, "quote": "Distinct OCR record 1"}]},
])
async def test_single_fact_verification_cannot_discard_pages_or_quote_an_unseen_record(response):
    payload = _payload(40, 0)
    originals = deepcopy(payload.l1_events)
    bridge = SimpleNamespace(chat=AsyncMock(return_value=json.dumps(response)))
    request = RetrievalQuery(query="Which receipt?", for_finding_projection=True, limit=100)
    result = await GroundingFilter(llm_bridge=bridge).apply(payload, request)
    model_input = json.loads(bridge.chat.await_args.kwargs["messages"][0]["content"])
    assert len(model_input["candidates"]) == 16
    assert result.l1_events == originals
    assert "grounding_filter" not in result.trace
    verified = result.trace["fact_verification"]
    assert verified["input_count"] == 16
    assert ("degraded_reason" in verified) == (verified["verified_count"] == 0)
    assert verified["verified_count"] == int(response.get("support", [{}]) == [
        {"idx": 2, "quote": "Distinct OCR record 1"},
    ])


@pytest.mark.asyncio
@pytest.mark.parametrize(("interactive", "relationships", "compact"), [
    (True, 0, True), (False, 0, False), (True, 1, False),
])
async def test_compact_review_is_only_for_browsing_latest_events(interactive, relationships, compact):
    from magi.memory.hybrid_retrieval.grounding_filter_prompt import OBSERVATION_PROMPT, SYSTEM_PROMPT

    payload = _payload(1, relationships)
    payload.trace["recall_shape"] = {"operation": "latest_observation"}
    payload.l1_events[0]["content"] = "东关测站的气温是十度。"
    request = RetrievalQuery(query="东关站最近一次的气温？", interactive_search=interactive)
    chat = AsyncMock(return_value='{"keep":[1]}')
    result = await GroundingFilter(llm_bridge=SimpleNamespace(chat=chat), min_candidates=16).apply(payload, request)
    assert result.trace["grounding_filter"]["kept_events"] == 1
    chat.assert_awaited_once()
    assert chat.await_args.kwargs["system_prompt"] == (OBSERVATION_PROMPT if compact else SYSTEM_PROMPT)
    assert len(OBSERVATION_PROMPT) < len(SYSTEM_PROMPT) // 4


@pytest.mark.asyncio
@pytest.mark.parametrize("response", [None, "{}", '{"keep":[2]}'])
async def test_failed_compact_review_preserves_events_without_claiming_verification(response):
    payload = _payload(1, 0)
    payload.trace["recall_shape"] = {"operation": "latest_observation"}
    original = deepcopy(payload.l1_events)
    request = RetrievalQuery(query="东关站最近一次的气温？", interactive_search=True)
    chat = AsyncMock(return_value=response)
    result = await GroundingFilter(llm_bridge=SimpleNamespace(chat=chat)).apply(payload, request)
    assert result.l1_events == original
    assert not result.trace["grounding_filter"]["applied"]
    assert result.trace["grounding_filter"]["degraded_reason"] in {"bad_response_shape", "no_valid_indices"}
