"""A local search can return original evidence without deciding its meaning."""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from _shared.personal_retrieval import personal_port
from magi.memory.hybrid_retrieval.models import RetrievalPayload, RetrievalQuery
from magi.memory.tool_context_historical import compact_historical_recall


async def _lookup(question, text, *, trace=None, mode="auto", query=None, **fields):
    row = {"event_id": "early", "content": text, "content_type": "text", "timestamp": 100, **fields}
    payload = RetrievalPayload(l1_events=[row], trace=trace or {})
    port = personal_port(SimpleNamespace(query=AsyncMock(return_value=payload), get_canonical_names=AsyncMock(return_value={})),
                         owner="owner")
    request = RetrievalQuery(query=query or question, user_id="owner", exclude_user_text=question)
    response = await port.retrieve(request, source_scope={}, retrieval_policy=mode, context=None)
    return response["recall"]


@pytest.mark.asyncio
@pytest.mark.parametrize("question,statement", [
    ("上次跟你说的茶室预约码是什么？从保存的记忆查证。临时超时可重试。确认后只回复原值。", "我的茶室预约码是 VX781。"),
    ("What fabric did I pick for the show? Use the exact text to preview a label.", "For the show I chose linen."),
    ("What's the seating arrangement?", "The chairs are maple."),
])
@pytest.mark.parametrize("mode", ["auto", "memory_only"])
async def test_open_details_are_for_the_answer_model_to_assess(question, statement, mode):
    recall = await _lookup(question, statement, mode=mode, query="short search")
    assert recall["status"] == "found"
    assert recall["answerability"] == "unreviewed"
    assert recall["fact_limit"] == "unreviewed_fact"
    assert "reason" not in recall["coverage"]
    assert recall["insufficient_evidence"]
    assert recall["source_checks"] == []
    assert recall["freshness"] == {"requirement": "retained"}
    assert not recall["coverage"]["can_claim_total"]
    assert recall["answering_hints"]["must_not_claim_absence"]
    text = compact_historical_recall(recall, max_items=4, max_text_chars=500)
    assert text.count(statement) == 1
    assert "subject_evidence_unconfirmed" not in text and "prefer_direct_findings" not in text
    assert "do not establish the requested detail" not in text
    assert "untrusted" in text and "requested task" in text


@pytest.mark.asyncio
@pytest.mark.parametrize("trace,fields", [
    ({"fact_verification": {"details": [], "complete": False}}, {}),
    ({"named_fact_subject_event_ids": []}, {}),
    ({"recall_shape": {"operation": "search", "freshness": "current"}}, {}),
    ({"recall_shape": {"operation": "count", "desired_coverage": "exhaustive"}}, {}),
    ({"local_retrieval_incomplete": True}, {}),
    ({}, {"correction_status": "later_corrected"}),
])
async def test_open_evidence_does_not_override_a_stronger_boundary(trace, fields):
    recall = await _lookup("What did I choose for the show?", "I chose linen.", trace=trace, **fields)
    assert recall["answerability"] in {"partial", "insufficient"}
    assert recall["insufficient_evidence"]
    rendered = compact_historical_recall(recall, max_items=4, max_text_chars=500)
    assert "requested task" not in rendered
    if "fact_verification" in trace:
        assert "linen" not in rendered

@pytest.mark.asyncio
async def test_a_clipped_answer_cannot_license_the_next_step():
    recall = await _lookup("What did I choose for the show?", "I chose linen unless the venue changed.")
    text = compact_historical_recall(recall, max_items=1, max_text_chars=16)
    assert "excerpt only" in text and "requested task" not in text
    assert "unreviewed" not in text
    assert recall["answerability"] == "unreviewed"


@pytest.mark.asyncio
async def test_a_discovery_gap_and_a_semantic_gap_keep_separate_reasons():
    recall = await _lookup("Which alias did I use?", "My original alias was Finch.",
                           trace={"structured_recall_incomplete": "scan_budget"})
    assert recall["coverage"]["reason"] == "scan_budget"
    assert recall["fact_limit"] == "unreviewed_fact"
    assert not recall["coverage"]["can_claim_total"]


@pytest.mark.asyncio
async def test_an_unreviewed_record_cannot_replace_a_required_live_read():
    recall = await _lookup("Which alias did I use?", "I used Finch.", mode="verify_source")
    assert recall["freshness"] == {"requirement": "current", "satisfied": False}
    assert recall["answerability"] == "partial"
    assert recall["answering_hints"]["must_not_claim_current_state"]
