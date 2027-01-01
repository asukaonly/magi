"""Exercise host-bound evidence through the real L2 service and an offline HTTP transport."""

import json

import pytest

from _shared.memory_model_transport import summary_transport
from magi.config.memory_models import PrivacyFilterSettings
from magi.memory import model_egress
from magi.memory.l2.llm_service import L2LLMService
from magi.memory.l2.models import L2BatchEvent, L2EventWindow, L2Phase1Result
from magi.memory.l2.phase1_models import ChatInstruction, L2FactKind
from magi.memory.l2.pipeline.claim_grounding import ground_phase1_fact_claims


def _address(ref: str) -> dict[str, object]:
    return {
        "subject_ref": "user:self",
        "subject_type": "user",
        "predicate": "PREFERRED_FORM_OF_ADDRESS",
        "object_ref": "小周",
        "object_type": "concept",
        "fact_kind": "explicit_fact",
        "specificity": "concrete",
        "polarity": "positive",
        "temporal_cue": "stable",
        "assertion_mode": "asserted",
        "evidence_mode": "direct",
        "confidence": 0.95,
        "evidence_ref": ref,
    }


async def _extract(
    window: L2EventWindow,
    claims: list[dict[str, object]],
    *,
    directive_ref: str | None = None,
    action: str = "change",
    context_messages: list[dict[str, str]] | None = None,
) -> tuple[L2Phase1Result, list[str]]:
    responses = [{"entities": [], "fact_claims": claims}]
    if directive_ref is not None:
        responses.append({"reviews": [{
            "claim_index": 0,
            "verdict": "supported",
            "chat_action": action,
            "directive_ref": directive_ref,
        }]})
    replies = [json.dumps(row, ensure_ascii=False) for row in responses]
    async with summary_transport(replies=replies) as (pool, bodies):
        result = await L2LLMService(pool).extract_phase1(
            event_window=window,
            focal_subject={"entity_ref": "user:self", "entity_type": "user"},
            context_messages=context_messages,
        )
    assert len(bodies) == len(responses)
    return result, [json.loads(body)["messages"][-1]["content"] for body in bodies]


async def test_cloud_numbers_only_visible_events_and_keeps_the_whole_correction(monkeypatch):
    monkeypatch.setattr(model_egress, "resolve_privacy_filter_settings", PrivacyFilterSettings)
    correction = "以后别叫我小舟了，改叫我小周。"
    window = L2EventWindow(events=[
        L2BatchEvent("hidden", "PRIVATE_CURRENT", source="chat", metadata_json={"exclude_from_llm": True}),
        L2BatchEvent("visible", correction, source="chat", timestamp=25),
    ])
    result, prompts = await _extract(window, [_address("E1.S1")], directive_ref="E1.S1")
    for prompt in prompts:
        assert "PRIVATE_CURRENT" not in prompt
        assert "E1.S1" in prompt
        assert correction in prompt
    claim, = result.fact_claims
    assert claim.evidence_text == correction
    assert claim.supporting_event_ids == ["visible"]
    assert claim.chat_instruction == ChatInstruction("change", "visible", 25)
    assert window.event_ids == ["hidden", "visible"]


async def test_invalid_refs_drop_only_the_bad_candidates_without_retry():
    text = "改叫我小周。"
    window = L2EventWindow(events=[
        L2BatchEvent("current", text, source="chat"),
        L2BatchEvent("assistant", text, source="chat", author_type="assistant"),
    ])
    invalid = [
        _address("E1.S9"),
        _address("E2.S1"),
        _address("C1.S1"),
        _address("current.S1"),
        {**_address("E1.S1"), "evidence_ref": ["E1.S1"]},
        {**_address("E1.S1"), "_evidence_span": {"ref": "E1.S1"}},
        {**_address("E1.S1"), "supporting_event_ids": ["E1"]},
        {**_address("E1.S1"), "evidence_text": text},
        {**_address("unknown"), "evidence_text": text, "supporting_event_ids": ["E1"]},
    ]
    result, prompts = await _extract(
        window,
        [*invalid, _address("E1.S1")],
        directive_ref="E1.S1",
        context_messages=[{"event_id": "prior", "role": "user", "content": text}],
    )
    assert result.diagnostics["rejected_fact_claim_count"] == len(invalid)
    assert len(json.loads(prompts[1])["candidates"]) == 1
    claim, = result.fact_claims
    assert claim.supporting_event_ids == ["current"]
    assert claim.chat_instruction is not None


async def test_repeated_text_stays_bound_to_the_selected_event_and_occurrence():
    sentence = "改叫我小周。"
    window = L2EventWindow(events=[
        L2BatchEvent("earlier", sentence, source="chat", timestamp=10),
        L2BatchEvent("later", sentence * 2, source="chat", timestamp=20),
    ])
    result, _ = await _extract(window, [_address("E2.S2")], directive_ref="E2.S2")
    ground_phase1_fact_claims(result, window)
    claim, = result.fact_claims
    assert claim.supporting_event_ids == ["later"]
    assert claim.evidence_span is not None
    assert (claim.evidence_span.start, claim.evidence_span.end) == (len(sentence), 2 * len(sentence))
    assert claim.evidence_text == sentence
    assert claim.chat_instruction == ChatInstruction("change", "later", 20)


async def test_literal_value_cannot_be_borrowed_from_another_sentence():
    window = L2EventWindow(events=[L2BatchEvent("current", "以前叫我小舟。现在改叫我小周。", source="chat")])
    result, _ = await _extract(window, [_address("E1.S1")])
    assert result.fact_claims == []
    assert result.diagnostics["rejected_fact_claim_count"] == 1


@pytest.mark.parametrize("directive_ref", ["E1.S1", "E2.S1"])
async def test_review_cannot_borrow_a_directive_even_when_the_name_matches(directive_ref):
    window = L2EventWindow(events=[
        L2BatchEvent("current", "同事也叫小周。以后改叫我小周。", source="chat"),
        L2BatchEvent("other", "改叫我小周。", source="chat"),
    ])
    result, _ = await _extract(window, [_address("E1.S2")], directive_ref=directive_ref)
    claim, = result.fact_claims
    assert claim.evidence_text == "以后改叫我小周。"
    assert claim.chat_instruction is None


@pytest.mark.parametrize(("action", "ref", "cue", "standing"), [
    ("set", "E1.S2", "stable", True),
    ("set", "E1.S1", "stable", False),
    ("change", "E1.S2", "one_off", False),
    ("remember", "E1.S2", "stable", False),
    ("suggest", "E1.S2", "stable", False),
    ("none", "", "stable", False),
])
async def test_only_reviewed_standing_choices_can_override_generic_preference_kind(action, ref, cue, standing):
    text = "我不喜欢你刚才这句。聊到我爸时，请等我说完。"
    window = L2EventWindow(events=[L2BatchEvent("current", text, source="chat")])
    candidate = {
        **_address("E1.S2"), "predicate": "PREFERRED_COMMUNICATION_STYLE", "object_ref": "请等我说完",
        "fact_kind": "stable_preference", "temporal_cue": cue,
    }
    result, prompts = await _extract(window, [candidate], directive_ref=ref, action=action)
    ground_phase1_fact_claims(result, window)
    claim, = result.fact_claims
    expected = L2FactKind.EXPLICIT_FACT if standing else L2FactKind.STABLE_PREFERENCE
    assert claim.fact_kind is expected
    reviewed, = json.loads(prompts[-1])["candidates"]
    assert reviewed["object_ref"] == claim.object_ref == "聊到我爸时，请等我说完"
