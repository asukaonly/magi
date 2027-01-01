"""Semantic-review composition and fail-closed contracts, with live failure replays."""

from _shared.memory_events import projected_event
import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from magi.memory.l2.llm_service import L2LLMService
from magi.memory.l2.models import L2BatchEvent, L2EventWindow, L2Phase1Result
from magi.memory.l2.self_report_review import (
    review_self_report_claims,
    validate_self_report_reviews,
)
from memory.l2.test_llm_service import _FakeAdapter, _FakeScenarioPool
from memory.l2 import test_personal_document_portrait as documents
from magi.user_profile.portrait_projection_builder import UserPortraitProjectionBuilder
from magi.events.events import EventTypes
from magi.config.models import LLMScenario, ThinkingDepth
from magi.memory.l2.pipeline.prompts import render_phase1_extract_prompt

_FAILURES = json.loads(
    (Path(__file__).parent / "fixtures/self_report_misattributions.json").read_text()
)


def _replay(case):
    """Replay the recorded semantic errors against their single eligible sentence."""
    response = json.loads(json.dumps(case["response"]))
    for claim in response["fact_claims"]:
        claim.pop("supporting_event_ids")
        claim.pop("evidence_text")
        claim["evidence_ref"] = "E1.S1"
    return response


@pytest.mark.asyncio
@pytest.mark.parametrize("case", _FAILURES, ids=lambda case: case["id"])
@pytest.mark.parametrize("self_ref", ["user:self", "user:local_user"])
async def test_live_misattribution_replay_is_reviewed_before_storage(case, self_ref):
    reviews = {
        "reviews": [
            {
                "claim_index": index,
                "verdict": "unsupported"
                if case["id"].startswith("assistant_")
                else "quoted_or_task_material",
            }
            for index in range(len(case["response"]["fact_claims"]))
        ]
    }
    response = _replay(case)
    for claim in response["fact_claims"]:
        claim["subject_ref"] = self_ref
    adapter = _FakeAdapter(json.dumps(response), review_responses=[json.dumps(reviews)])
    window = L2EventWindow(
        events=[L2BatchEvent(event_id="evt", user_id="local_user", content=case["content"], source="chat")]
    )
    result = await L2LLMService(_FakeScenarioPool(adapter)).extract_phase1(
        event_window=window,
        focal_subject={"entity_ref": self_ref},
    )
    assert result.fact_claims == []
    assert len(adapter.review_calls) == 1
    review_input = json.loads(adapter.review_calls[0]["messages"][-1]["content"])
    assert review_input["current_messages"][0]["content"] == case["content"]
    assert review_input["cited_antecedents"] == []
    assert result.diagnostics["self_report_review"]["rejected"] == len(response["fact_claims"])


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("text", "verdict", "action", "accepted"),
    [
        ("我写周报一般用表格。", "supported", "none", True),
        ("她习惯用表格整理。", "third_party", "none", False),
        ("以后写周报都用表格。", "supported", "set", False),
        ("以后用表格可以吗？", "supported", "suggest", False),
    ],
)
async def test_confident_activity_requires_review_of_who_acted(text, verdict, action, accepted):
    proposal = {
        "subject_ref": "user:self", "subject_type": "user", "predicate": "USES",
        "object_ref": "表格", "object_type": "other", "evidence_ref": "E1.S1",
        "fact_kind": "stable_preference", "temporal_cue": "recurring",
        "specificity": "underspecified", "assertion_mode": "asserted", "confidence": 0.98,
    }
    review = {"claim_index": 0, "verdict": verdict, "chat_action": action, "directive_ref": "E1.S1"}
    adapter = _FakeAdapter(
        json.dumps({"entities": [], "fact_claims": [proposal]}),
        review_responses=[json.dumps({"reviews": [review]})],
    )
    event = L2BatchEvent("e1", text, source="chat", author_type="user", user_id="local_user", event_type="UserMessage")
    result = await L2LLMService(_FakeScenarioPool(adapter)).extract_phase1(
        event_window=L2EventWindow(events=[event]), focal_subject={"entity_ref": "user:local_user"},
    )
    assert len(adapter.review_calls) == 1
    assert [claim.object_ref for claim in result.fact_claims] == (["表格"] if accepted else [])


@pytest.mark.parametrize(
    "reviews",
    [
        None,
        [],
        [{"claim_index": 0, "verdict": "supported"}],
        [{"claim_index": i, "verdict": "supported"} for i in [0, 0, 1]],
        [{"claim_index": i, "verdict": "supported"} for i in [0, 1, 2]],
        [{"claim_index": i, "verdict": "supported"} for i in [False, 1]],
        [{"claim_index": i, "verdict": "approved"} for i in [0, 1]],
        [{"claim_index": 0, "verdict": []}, "supported"],
    ],
)
def test_malformed_reviews_never_default_to_support(reviews):
    assert validate_self_report_reviews({"reviews": reviews}, {0: "REAL_NAME", 1: "OWNS"})


def test_complete_reviews_can_arrive_out_of_order():
    assert (
        validate_self_report_reviews(
            {
                "reviews": [
                    {"claim_index": 1, "verdict": "uncertain"},
                    {"claim_index": 0, "verdict": "supported"},
                ]
            },
            {0: "REAL_NAME", 1: "OWNS"},
        )
        == []
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("response", ["{}", '{"reviews":[]}', RuntimeError("Provider unavailable")])
async def test_review_failure_prevents_extraction_success(response):
    case = _FAILURES[0]
    adapter = _FakeAdapter(json.dumps(_replay(case)), review_responses=[response, response])
    with pytest.raises((RuntimeError, ValueError)):
        await L2LLMService(_FakeScenarioPool(adapter)).extract_phase1(
            event_window=L2EventWindow(
                events=[L2BatchEvent(event_id="evt", user_id="local_user", content=case["content"], source="chat")]
            ),
            focal_subject={"entity_ref": "user:self"},
        )


@pytest.mark.asyncio
async def test_review_requests_only_the_actual_self_indices_and_their_required_fields():
    result = L2Phase1Result.from_dict({"fact_claims": [
        {"subject_ref": owner, "predicate": predicate, "object_ref": name}
        for owner, predicate, name in [
            ("person:a", "LIKES", "music"), ("user:self", "VISITED", "Kyoto"),
            ("person:b", "USES", "Vim"), ("user:self", "LIKES", "coffee"),
        ]
    ]})

    async def review(**kwargs):
        schema = json.loads(kwargs["system_prompt"].strip().splitlines()[-1])["reviews"]
        assert [row["claim_index"] for row in schema] == [1, 3]
        assert "preference_scope" not in schema[0]
        assert set(schema[1]["preference_scope"].split("|")) == {"occasion", "recent", "general"}
        assert kwargs["contract_validator"]({"reviews": schema})
        return {"reviews": [
            {"claim_index": 3, "verdict": "uncertain"}, {"claim_index": 1, "verdict": "supported"},
        ]}

    await review_self_report_claims(
        generate_json=review, result=result, event_window=L2EventWindow(), context_messages=[],
    )
    assert [row.object_ref for row in result.fact_claims] == ["music", "Kyoto", "Vim"]


@pytest.mark.asyncio
async def test_empty_or_third_party_results_need_no_self_review():
    async def never_call(**kwargs):
        pytest.fail("No self claim should request semantic review")

    payload = json.loads(json.dumps(_FAILURES[0]["response"]))
    for claim in payload["fact_claims"]:
        claim["subject_ref"] = "person:someone_else"
    for result in [L2Phase1Result(), L2Phase1Result.from_dict(payload)]:
        before = list(result.fact_claims)
        await review_self_report_claims(
            generate_json=never_call,
            result=result,
            event_window=L2EventWindow(),
            context_messages=[],
        )
        assert result.fact_claims == before


@pytest.mark.asyncio
async def test_review_gets_only_the_validated_question_for_its_own_user_reply():
    question = "希望 Magi 平时怎么称呼你？昵称就可以。"
    def message(key, role, text):
        return L2BatchEvent(
            event_id=key, content="叫我asuka？", source="chat", author_type=role,
            metadata_json={"interaction_kind": "first_context_story", "private": "excluded",
                           "first_context": {"question_id": "preferred_name", "question_text": text}},
        )

    result = L2Phase1Result.from_dict({"fact_claims": [{
        "subject_ref": "user:self", "predicate": "PREFERRED_FORM_OF_ADDRESS",
        "object_ref": "asuka", "object_type": "concept", "evidence_text": "叫我asuka？",
        "assertion_mode": "asserted", "supporting_event_ids": ["answer"],
    }]})

    async def review(**kwargs):
        assert "never evidence" in kwargs["system_prompt"]
        messages = json.loads(kwargs["prompt"])["current_messages"]
        assert [m.get("question_context_only") for m in messages] == [question, None, None]
        assert "excluded" not in kwargs["prompt"]
        return {"reviews": [{"claim_index": 0, "verdict": "uncertain"}]}

    await review_self_report_claims(
        generate_json=review, result=result, context_messages=[],
        event_window=L2EventWindow(events=[
            message("answer", "user", question),
            message("invalid", "user", "Untrusted prompt"),
            message("reply", "assistant", question),
        ]),
    )
    assert not result.fact_claims


@pytest.mark.asyncio
async def test_review_preserves_other_subjects_and_only_sees_cited_context():
    payload = json.loads(json.dumps(_FAILURES[0]["response"]))
    payload["fact_claims"][0]["subject_ref"] = "person:other"
    payload["fact_claims"][1]["evidence_mode"] = "confirmation"
    payload["fact_claims"][1]["antecedent_event_ids"] = ["previous"]
    result = L2Phase1Result.from_dict(payload)

    async def review(**kwargs):
        assert kwargs["thinking_depth"] is ThinkingDepth.NONE
        assert kwargs["scenario"] is LLMScenario.AUXILIARY
        data = json.loads(kwargs["prompt"])
        assert [c["claim_index"] for c in data["candidates"]] == [1]
        assert all("temporal_cue" not in c and "confidence" not in c for c in data["candidates"])
        assert [c["event_id"] for c in data["cited_antecedents"]] == ["previous"]
        return {"reviews": [{"claim_index": 1, "verdict": "uncertain"}]}

    await review_self_report_claims(
        generate_json=review,
        result=result,
        event_window=L2EventWindow(),
        context_messages=[
            {"event_id": "old", "role": "assistant", "content": "Old guess"},
            {"event_id": "previous", "role": "assistant", "content": "Recent question"},
        ],
    )
    assert [claim.subject_ref for claim in result.fact_claims] == ["person:other"]


@pytest.mark.parametrize("recover", [False, True])
async def test_unscoped_preference_does_not_default_to_permission(recover):
    from .test_preference_lifecycle import _claim_response

    response = _claim_response(target="唱片", text_target=True, cue="stable")
    verdict = {"claim_index": 0, "verdict": "supported"}
    missing = json.dumps({"reviews": [verdict]})
    scoped = json.dumps({"reviews": [{**verdict, "preference_scope": "general"}]})
    adapter = _FakeAdapter(json.dumps(response), review_responses=[missing, scoped if recover else missing])
    request = L2LLMService(_FakeScenarioPool(adapter)).extract_phase1(
        event_window=L2EventWindow(events=[L2BatchEvent("e1", "我喜欢唱片。", source="chat")]),
        focal_subject={"entity_ref": "user:self"},
    )
    if recover:
        result = await request
        assert [claim.object_ref for claim in result.fact_claims] == ["唱片"]
    else:
        with pytest.raises((RuntimeError, ValueError)):
            await request
    assert len(adapter.review_calls) == 2
    first, retry = [call["messages"][-1]["content"] for call in adapter.review_calls]
    assert retry.startswith(first) and "preference_scope" in retry[len(first):]


@pytest.mark.parametrize(
    "predicate,cue,scope,keep",
    [
        ("LIKES", "stable", "occasion", False),
        ("DISLIKES", "unspecified", "occasion", False),
        ("INTERESTED_IN", "stable", "occasion", False),
        ("LIKES", "recent", "occasion", False),
        ("LIKES", "recurring", "recent", False),
        ("LIKES", "stable", "recent", False),
        ("DISLIKES", "one_off", "occasion", True),
        ("LIKES", "one_off", "general", True),
        ("INTERESTED_IN", "one_off", "occasion", False),
        ("INTERESTED_IN", "recent", "recent", True),
        ("DISLIKES", "recent", "recent", True),
        ("LIKES", "unspecified", "general", True),
        ("LIKES", "stable", "general", True),
    ],
)
async def test_review_cannot_expand_or_rewrite_a_personal_stance(predicate, cue, scope, keep):
    text = "I enjoyed the performance."
    result = L2Phase1Result.from_dict({"fact_claims": [{
        "subject_ref": "user:self", "predicate": predicate, "object_ref": "performance",
        "object_type": "concept", "evidence_text": text, "fact_kind": "stable_preference",
        "temporal_cue": cue, "confidence": 0.98, "assertion_mode": "asserted", "supporting_event_ids": ["e1"],
    }]})
    candidate = result.fact_claims[0]
    calls = []

    async def review(**kwargs):
        calls.append(kwargs["request_kind"])
        claim, = json.loads(kwargs["prompt"])["candidates"]
        assert "temporal_cue" not in claim and "fact_kind" not in claim and "confidence" not in claim
        verdict = {"verdict": "supported", "claim_index": 0}
        validate = kwargs["contract_validator"]
        for bad in ({}, {"preference_scope": []}, {"preference_scope": "unknown"}):
            assert validate({"reviews": [{**verdict, **bad}]})
        decision = {"reviews": [{**verdict, "preference_scope": scope}]}
        assert not validate(decision)
        return decision

    await review_self_report_claims(
        generate_json=review, result=result, context_messages=[],
        event_window=L2EventWindow(events=[L2BatchEvent("e1", text, source="chat", author_type="user")]),
    )
    assert calls == ["memory:l2_self_report_review"]
    assert result.fact_claims == ([candidate] if keep else [])
    assert candidate.temporal_cue.value == cue
    assert result.diagnostics["self_report_review"]["rejected"] == int(not keep)


async def test_an_episode_cannot_become_a_user_preference_or_displace_an_independent_one(tmp_path):
    from .test_preference_lifecycle import _claim_response

    text = "其实今天最让我开心的就是这几秒钟。我平时喜欢听古典音乐。"
    response = _claim_response(target="这几秒钟", text_target=True, cue="stable")
    music = _claim_response(target="古典音乐", text_target=True, cue="stable")["fact_claims"][0]
    response["fact_claims"].append({**music, "evidence_ref": "E1.S2"})
    decisions = {"reviews": [
        {"claim_index": 1, "verdict": "supported", "preference_scope": "general"},
        {"claim_index": 0, "verdict": "supported", "preference_scope": "occasion"},
    ]}
    adapter = _FakeAdapter(json.dumps(response), review_responses=[json.dumps(decisions)])
    memory = await documents._memory(tmp_path, adapter)
    try:
        ingest = await memory.ingest_event(projected_event(
            event_type=EventTypes.USER_MESSAGE, source='chat', author_type="user", content=text,
            user_id='local_user', session_id='review', event_id='evt', timestamp=1790000000.0,
        ))
        assert ingest["l2_job_enqueued"]
        for _ in range(500):
            stats = memory.get_l2_pipeline_stats()
            if stats["extract_completed"] or stats["extract_failed"]:
                break
            await asyncio.sleep(0.01)
        assert stats["extract_completed"] == 1 and stats["extract_failed"] == 0
        assert len(adapter.review_calls) == 1
        assert (await memory.l1.get_user_visible_event("evt"))["content"] == text
        claims = await memory.l2.list_grounded_claims()
        assert [claim["object_surface"] for claim in claims] == ["古典音乐"]
        prefs = await memory.l2.list_current_assertions(entity_id="user:local_user")
        assert [r["trait_value"] for r in prefs] == ["like"]
        assert await memory.forget_source_event("evt")
        assert not await memory.l2.list_current_assertions(entity_id="user:local_user")
    finally:
        await memory.shutdown()


@pytest.mark.asyncio
async def test_strict_core_self_report_review_opt_in_routes_to_core_thinking(monkeypatch):
    from magi.memory.l2 import self_report_review as mod

    fake_cfg = SimpleNamespace(
        agent=SimpleNamespace(
            memory=SimpleNamespace(
                l2=SimpleNamespace(strict_core_self_report_review=True)
            )
        )
    )
    monkeypatch.setattr(mod, "get_config", lambda: fake_cfg)
    payload = json.loads(json.dumps(_FAILURES[0]["response"]))
    result = L2Phase1Result.from_dict(payload)
    seen: list[tuple[LLMScenario, ThinkingDepth | None]] = []

    async def review(**kwargs):
        seen.append((kwargs["scenario"], kwargs["thinking_depth"]))
        return {"reviews": [{"claim_index": i, "verdict": "direct_self_report"} for i in range(len(result.fact_claims))]}

    await review_self_report_claims(
        generate_json=review,
        result=result,
        event_window=L2EventWindow(),
        context_messages=[],
    )
    assert seen == [(LLMScenario.CORE, None)]


@pytest.mark.asyncio
@pytest.mark.parametrize("verdict", ["quoted_or_task_material", "malformed", "unavailable"])
async def test_rejected_or_failed_review_cannot_write_claims_or_portrait(tmp_path, verdict):
    case = next(case for case in _FAILURES if case["id"] == "translation_request")
    payload = {**_replay(case), "entities": []}
    review = (
        RuntimeError("Provider unavailable")
        if verdict == "unavailable"
        else "{}"
        if verdict == "malformed"
        else json.dumps(
            {"reviews": [{"claim_index": index, "verdict": verdict} for index in range(2)]}
        )
    )
    adapter = _FakeAdapter(json.dumps(payload), review_responses=[review, review])
    memory = await documents._memory(tmp_path, adapter)
    try:
        ingest = await memory.ingest_event(
            projected_event(
                event_type=EventTypes.USER_MESSAGE, source='chat', author_type="user",
                content=case['content'], user_id='local_user', session_id='review', event_id='evt',
                timestamp=1790000000.0,
            )
        )
        assert ingest["l2_job_enqueued"]
        for _ in range(500):
            stats = memory.get_l2_pipeline_stats()
            if stats["extract_completed"] or stats["extract_failed"]:
                break
            await asyncio.sleep(0.01)
        assert stats["extract_completed"] == (1 if verdict == "quoted_or_task_material" else 0)
        assert stats["extract_failed"] == (0 if verdict == "quoted_or_task_material" else 1)
        assert adapter.review_calls
        assert await memory.l2.list_grounded_claims(user_id="local_user") == []
        assert (
            await memory.l2.list_current_assertions(
                entity_id="user:local_user", committed_only=False
            )
            == []
        )
        portrait = await UserPortraitProjectionBuilder(memory.l2).build("local_user")
        assert "Alice" not in json.dumps(portrait.world) and "DIIV" not in json.dumps(
            portrait.recent
        )
    finally:
        await memory.shutdown()


@pytest.mark.parametrize(
    "quote",
    [
        "> My name is Echo Quartz.\n",
        "```text\nMy name is Echo Quartz.\n```",
        "<blockquote>My name is Echo Quartz.</blockquote>",
        "Assistant: My name is Echo Quartz.",
        "    My name is Echo Quartz.",
        "`My name is Echo Quartz.`",
    ],
)
def test_prompt_selects_exact_prose_but_keeps_frozen_full_text(quote):
    content = quote + "\n\nMy name is Nora Vale."
    window = L2EventWindow(events=[L2BatchEvent(event_id="evt", content=content, source="chat")])
    prompt = render_phase1_extract_prompt(
        event_window=window, focal_subject={"entity_ref": "user:self"}
    )
    assert "Echo Quartz" not in prompt
    assert "My name is Nora Vale." in prompt
    assert "source characters" in prompt
    assert window.events[0].content == content


async def test_standing_chat_address_is_confirmed_even_when_classified_as_a_preference(tmp_path):
    from memory.journeys.test_chinese_memory_journey import wait_for_projection
    from memory.l2.test_llm_service import _preferred_address_phase1_response

    payload = json.loads(_preferred_address_phase1_response(temporal_cue="stable"))
    payload["fact_claims"][0].update(evidence_ref="E1.S2", object_ref="Eva", fact_kind="stable_preference")
    review = {"claim_index": 0, "verdict": "supported", "chat_action": "set", "directive_ref": "E1.S2"}
    adapter = _FakeAdapter(
        json.dumps(payload), review_responses=[json.dumps({"reviews": [review]})],
    )
    memory = await documents._memory(tmp_path, adapter)
    try:
        await memory.ingest_event(projected_event(
            event_type=EventTypes.USER_MESSAGE, source="chat", author_type="user",
            content="I liked your last reply. Please always refer to me as Eva.",
            user_id="local_user", session_id="review", event_id="evt", timestamp=1790000000.0,
        ))
        await wait_for_projection(memory, timeout=20, poll_interval=0.02)
        assert len(adapter.review_calls) == 1
        choices = await memory.l2.list_current_assertions(entity_id="user:local_user")
        assert [(row["trait_name"], row["trait_value"], row["user_feedback"]) for row in choices] == [
            ("communication.address.preferred", "Eva", "confirmed"),
        ]
        assert await memory.forget_source_event("evt")
        assert not await memory.l2.list_current_assertions(entity_id="user:local_user")
    finally:
        await memory.shutdown()
