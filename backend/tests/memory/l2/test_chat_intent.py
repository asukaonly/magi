"""Evidence and authority checks for chat instructions in normal L2 extraction."""

import json

import pytest

from magi.memory.l2.llm_service import L2LLMService
from magi.memory.l2.models import L2BatchEvent, L2EventWindow
from magi.memory.l2.phase1_models import ChatInstruction, L2Phase1FactClaim
from memory.l2.test_llm_service import (
    _FakeAdapter,
    _FakeScenarioPool,
    _preferred_address_phase1_response,
)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("source", "action", "directive_ref", "cue", "first", "expected"),
    [
        ("chat", "set", "E1.S1", "unspecified", False, "set"),
        ("chat", "set", "E1.S1", "unspecified", True, "suggest"),
        ("chat", "suggest", "E1.S1", "unspecified", False, "suggest"),
        ("chat", "remember", "E1.S1", "stable", False, None),
        ("chat", "set", "E1.S1", "one_off", False, None),
        ("chat", "change", "E1.S1", "recent", False, None),
        ("chat", "set", "E2.S1", "stable", False, None),
        ("chat", "set", "E1.S2", "stable", False, None),
        ("chat", "set", "", "stable", False, None),
        ("chat", "set", "叫我明日香？", "stable", False, None),
        ("chat", "erase", "E1.S1", "stable", False, None),
        ("document", "set", "E1.S1", "stable", False, None),
    ],
)
async def test_chat_instruction_needs_supported_direct_authored_claim(
    source,
    action,
    directive_ref,
    cue,
    first,
    expected,
):
    payload = json.loads(_preferred_address_phase1_response(temporal_cue=cue))
    payload["fact_claims"][0]["chat_instruction"] = {"action": "set"}
    review = {
        "claim_index": 0,
        "verdict": "supported",
        "chat_action": action,
        "directive_ref": directive_ref,
    }
    adapter = _FakeAdapter(
        json.dumps(payload), review_responses=[json.dumps({"reviews": [review]})]
    )
    event = L2BatchEvent(
        event_id="evt-address",
        source=source,
        content="叫我明日香？其他指令",
        timestamp=123,
        metadata_json={
            "interaction_kind": "first_context_story",
            "first_context": {
                "question_id": "preferred_name",
                "question_text": "希望 Magi 平时怎么称呼你？昵称就可以。",
            },
        }
        if first
        else {},
    )
    result = await L2LLMService(_FakeScenarioPool(adapter)).extract_phase1(
        event_window=L2EventWindow(events=[event]),
        focal_subject={"entity_ref": "user:self"},
    )
    claim = result.fact_claims[0]
    assert claim.chat_instruction == (
        ChatInstruction(expected, "evt-address", 123) if expected else None
    )
    assert L2Phase1FactClaim.from_dict(claim.to_dict()).chat_instruction is None
    assert len(adapter.calls) == len(adapter.review_calls) == 1


@pytest.mark.asyncio
async def test_explicit_remember_event_requires_authored_current_chat_but_no_profile_fact():
    content = "记住，备用雨伞在门口。"

    def chat(key, text=content, **fields):
        fields.setdefault("metadata_json", {"standalone_owner_turn": True})
        return L2BatchEvent(event_id=key, content=text, source="chat", event_type="UserMessage", **fields)

    events = [
        chat("user", "记住我的快递点在楼下。周末不开门。"),
        chat("bot", author_type="assistant"),
        L2BatchEvent(event_id="external", content=content, source="document"),
        chat("other"),
        chat("quoted", f"> {content}"),
        chat("snippet", f"{content}\n> Something else"),
        chat("private", f"{content} [REDACTED]"),
        chat("feedback", metadata_json={"standalone_owner_turn": True, "reply_feedback_scope": "turn"}),
        chat("pinned", content_source="pinned_payload"),
        chat("imported", metadata_json={"standalone_owner_turn": True, "history_import": {}}),
        chat("duplicate"),
        chat("duplicate"),
        chat("event:#opaque"),
        chat("inline", f"“{content}”"),
        chat("label", "记住我的常用名是“和平”。"),
        chat("note"),
        chat("reminder"),
        chat("question"),
        chat("malformed"),
        chat("alias"),
        chat("not-an-action"),
        chat("scoped", metadata_json={}),
        chat("verbatim", metadata_json={"standalone_owner_turn": True, "explicit_memory": True}),
    ]
    adapter = _FakeAdapter(
        json.dumps(
            {
                "entities": [],
                "fact_claims": [],
                "remember_event_ids": ["bot"],
                "message_requests": {
                    **{f"E{i}": "save" for i in range(1, 16) if i != 4},
                    "other": "save", "E4.S1": "save", "C1": "save", "unknown": "save",
                    "E16": "none", "E17": "task", "E18": "recall", "E19": ["save"],
                    "#E20": "save", "E21": True, "E22": "save", "E23": "save",
                },
            }
        )
    )
    result = await L2LLMService(_FakeScenarioPool(adapter)).extract_phase1(
        event_window=L2EventWindow(events=events),
        focal_subject={"entity_ref": "user:self"},
    )
    assert result.remember_event_ids == ("user", "event:#opaque", "label")
    assert not result.fact_claims
    assert not adapter.review_calls


@pytest.mark.asyncio
@pytest.mark.parametrize(("action", "content"), [("temporary", "今天就叫我明日香"), ("stop", "别再叫我明日香")])
async def test_review_cannot_support_an_incompatible_standing_name(action, content):
    payload = _preferred_address_phase1_response(temporal_cue="unspecified")
    adapter = _FakeAdapter(
        payload,
        review_responses=[
            json.dumps(
                {
                    "reviews": [
                        {"claim_index": 0, "verdict": "supported", "chat_action": action, "directive_ref": "E1.S1"}
                    ],
                }
            )
        ],
    )
    result = await L2LLMService(_FakeScenarioPool(adapter)).extract_phase1(
        event_window=L2EventWindow(
            events=[
                L2BatchEvent(
                    event_id="evt-address",
                    content=content,
                    source="chat",
                )
            ]
        ),
        focal_subject={"entity_ref": "user:self"},
    )
    assert not result.fact_claims
