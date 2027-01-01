"""End-to-end provenance and scope checks for chat reply feedback."""

from __future__ import annotations

import json
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from magi.events.domain_payloads import TaskContext, UserMessageReceived
from magi.events.events import Event, EventTypes
from magi.memory.event_contracts import MemoryDomain
from magi.memory.event_translation import translate
from magi.memory.evidence import classify_event_evidence, event_allows_l2_projection, resolve_l2_policy
from magi.memory.layer_protocol import FanOutContext
from magi.memory.layers.l4_layer import L4Layer
from magi.memory.l2.llm_service import L2LLMService
from magi.memory.l2.corrections.models import CorrectionKind, CorrectionTargetKind, NewMemoryCorrection
from magi.memory.l2.corrections.repository import MemoryCorrectionRepository
from magi.memory.l2.models import L2BatchEvent, L2EventWindow
from magi.memory.l2.pipeline.claim_evidence import grounded_claim_evidence_class
from magi.memory.l2.pipeline.claim_grounding import ground_phase1_fact_claims
from magi.memory.l2.pipeline.context import ProjectionContext
from magi.memory.l2.pipeline.extraction import build_l2_extraction_plan
from magi.memory.l2.phase1_models import L2Phase1FactClaim
from magi.memory.reflection_evidence import JournalEvidenceReader, ReflectionEvidenceReader
from memory.l2.test_llm_service import _FakeAdapter, _FakeScenarioPool, _preferred_address_phase1_response
from memory.test_cognition_handoffs import _memory


def _event(scope="turn", *, content="以后请先给结论", kind=None, explicit=False, key="feedback", omit=()):
    metadata = {
        "untrusted_excerpt": "never copy",
    }
    if scope is not None:
        metadata.update(
            reply_feedback_scope=scope, feedback_target_message_id="bubble-2",
            feedback_target_turn_id="original",
        )
    for field in omit:
        metadata.pop(field)
    payload = UserMessageReceived(
        message_id=key, standalone_owner_turn=explicit, remember_route="note" if explicit else None,
        content=content, context=TaskContext("chat", key, None, "local_user"),
        interaction_kind=kind, metadata=metadata,
    )
    event = translate(Event(
        type=EventTypes.USER_MESSAGE_RECEIVED, source="chat", data=payload, event_id=key,
    ))
    assert event is not None
    return event


@pytest.mark.parametrize("scope", ["turn", "relationship", "invalid"])
def test_one_off_and_relationship_are_conversation_only_even_in_forced_batches(scope):
    event = _event(scope)
    assert not event.cognition_eligible and event.memory_domain == MemoryDomain.INTERACTION
    assert event.metadata_json == {
        "reply_feedback_scope": "turn" if scope == "invalid" else scope,
        "feedback_target_message_id": "bubble-2", "feedback_target_turn_id": "original",
    }
    classified = classify_event_evidence(event)
    assert resolve_l2_policy(classified).l1_retrieval_scope == "conversation_only"
    assert grounded_claim_evidence_class(L2Phase1FactClaim(), classified) == "user_request"
    assert not event_allows_l2_projection(event)
    assert not build_l2_extraction_plan([replace(event, cognition_eligible=True)]).eligible_decisions
    ctx = FanOutContext()
    ctx.markers["l1_written"] = True
    assert not L4Layer(object()).accepts(event, ctx)


def test_broken_or_ineligible_receipts_grant_no_preference_or_memory_authority():
    for event in (
        _event("user", omit=("feedback_target_turn_id",)),
        _event("relationship", omit=("feedback_target_message_id",)),
        _event("user", content="x" * 1601),
        _event("turn", explicit=True),
    ):
        assert not event.cognition_eligible and not event_allows_l2_projection(event)
        assert event.metadata_json["reply_feedback_scope"] == "turn"
        assert "explicit_memory" not in event.metadata_json
    assert event_allows_l2_projection(_event(None, content="我喜欢橙子"))
    assert _event(None, content="我不喜欢你刚才这句", explicit=True).metadata_json["explicit_memory"]
    assert _event(None, content="我不喜欢你刚才这句", kind="recall_feedback").metadata_json == {
        "interaction_kind": "recall_feedback"
    }


@pytest.mark.parametrize("scope", [None, "relationship", "user"])
def test_explicit_learning_refusal_cannot_be_overridden_by_feedback(scope):
    event = _event(scope, content="别记住，我喜欢拿铁。")
    assert event.metadata_json == {"learning_declined": True}
    classified = classify_event_evidence(event)
    assert classified.reason_code == "user_declined_learning"
    assert resolve_l2_policy(classified).l1_retrieval_scope == "conversation_only"
    assert not event.cognition_eligible and not event_allows_l2_projection(event)
    assert not build_l2_extraction_plan([replace(event, cognition_eligible=True)]).eligible_decisions
    ctx = FanOutContext()
    ctx.markers["l1_written"] = True
    assert not L4Layer(object()).accepts(event, ctx)
    assert event_allows_l2_projection(_event(None, content="The book is called “Don't Record”."))


async def test_declined_learning_preserves_the_conversation_without_a_memory_receipt(tmp_path):
    from _shared.chat_inputs import accept_chat_input
    from _shared.chat_stores import build_chat_reader
    from _shared.db_schema import apply_chain_schema
    from _shared.memory_schema import apply_memory_shared_schema
    from magi.api.services.chat_changes import ChatChangeService
    from magi.chat.projector import ChatProjector
    from magi.chat.storage.sqlite_store import SqliteChatRepository
    from magi.utils.runtime import RuntimePaths
    from memory.journeys.test_chinese_memory_journey import memory_at, wait_for_projection

    paths = RuntimePaths(base_dir=tmp_path)
    apply_chain_schema("chat", paths.chat_db_path)
    await apply_memory_shared_schema(str(tmp_path / "memory.db"))
    writer = SqliteChatRepository(db_path=str(paths.chat_db_path), runtime_paths=paths)
    reader = build_chat_reader(runtime_paths=paths)
    adapter = _FakeAdapter(json.dumps({"message_requests": {"E1": "save"}, "entities": [], "fact_claims": []}))
    memory = memory_at(tmp_path, adapter)
    await memory.initialize()
    try:
        async def publish(event):
            outcome = await memory.ingest_event(translate(event))
            return outcome["l1_written"]

        async def submit(turn, text):
            message = (await accept_chat_input(
                writer, session_id="study", user_id="local_user", turn_id=turn,
                message_text=text, created_at_ms=1788800000000,
            )).message
            assert await reader.aget_display_message("local_user", "study", message.message_id)
            await ChatProjector(event_bus=SimpleNamespace(publish=publish)).project_user_message(
                message_id=message.message_id, user_id="local_user", session_id="study", turn_id=turn,
                content=text, created_at_ms=message.created_at_ms, standalone_text=True,
            )
            await memory.drain_l1_cognition_handoffs()
            return message.message_id

        receipts = ChatChangeService(memory, "user:local_user", reader)
        text = "Don't record or save this. I like jazz."
        message_id = await submit("declined", text)
        key = await memory.l1.find_event_id_by_idempotency(
            source="chat", event_type="UserMessage", idempotency_key=message_id,
        )
        row = await memory.l1.get_user_visible_event(key)
        assert row["content"] == text and row["l1_retrieval_scope"] == "conversation_only"
        assert not row["cognition_eligible"] and not await memory.l2.has_projection_job(event_id=key)
        assert not await JournalEvidenceReader(memory).current("local_user", [key])
        assert not await ReflectionEvidenceReader(memory).recent("local_user")
        assert not adapter.calls
        saved_id = await submit("saved", "Please remember my parking space is Q-47.")
        await wait_for_projection(memory, timeout=20, poll_interval=0.02)
        saved = await receipts.read("study", saved_id)
        assert saved.status == "ready" and [item.kind for item in saved.items] == ["remember"]
        receipt = await receipts.read("study", message_id)
        assert receipt.status == "empty" and not receipt.items
    finally:
        await memory.shutdown()


async def test_feedback_survives_ingestion_without_global_learning_and_respects_withdrawal(
    runtime_paths_with_schema,
):
    memory = _memory(runtime_paths_with_schema)
    await memory.initialize(start_projection_workers=False)
    try:
        journal = JournalEvidenceReader(memory)
        shared = ReflectionEvidenceReader(memory)
        for scope in ("turn", "relationship", "user"):
            result = await memory.ingest_event(_event(scope, key=scope))
            assert result["l1_written"]
            assert result["l2_job_enqueued"] is (scope == "user")
            row = await memory.l1.get_user_visible_event(scope)
            assert row["metadata_json"]["feedback_target_message_id"] == "bubble-2"
            assert row["l1_retrieval_scope"] == "conversation_only"
        assert {e["event_id"] for e in await journal.recent("local_user")} == {"relationship", "user"}
        assert {e["event_id"] for e in await shared.recent("local_user")} == {"user"}
        assert await journal.current("other", ["relationship"]) == []
        assert await journal.current("local_user", ["turn"]) == []
        assert not await memory.l2.has_projection_job(event_id="relationship")
        await memory.drain_l1_cognition_handoffs()
        assert not await memory.l2.has_projection_job(event_id="turn")
        assert not await memory.l2.has_projection_job(event_id="relationship")
        await MemoryCorrectionRepository(memory.memory_db_path).create(NewMemoryCorrection(
            correction_id="correction", request_id="request", actor_id="local_user",
            target_kind=CorrectionTargetKind.ASSERTION, target_id="style", slot_key="style",
            claim_fingerprint="style", correction_kind=CorrectionKind.RECORD_ERROR,
            before={"evidence_events": ["relationship"]}, request_fingerprint="correction",
            created_at=17,
        ), subject_keys=["subject"])
        assert not await journal.current("local_user", ["relationship"])
        await memory.forget_source_events(["relationship"], reason="user_request")
        assert not await journal.current("local_user", ["relationship"])
        replay = await memory.ingest_event(_event("relationship", key="relationship"))
        assert replay["skip_reason"] == "source_event_forgotten"
        assert await journal.current("local_user", ["user"])
        await memory.forget_source_events(["user"], reason="user_request")
        assert not await journal.recent("local_user")
    finally:
        await memory.shutdown()


@pytest.mark.parametrize("blocked", [_event("turn"), _event(None, content="不要保存，我喜欢爵士乐。")])
async def test_later_confirmation_cannot_borrow_restricted_turn_or_acknowledgement(blocked):
    event = replace(_event(None, content="对"), session_seq=4)
    rows = [
        dict(event_id="old", turn_id="old", session_seq=1, content="Always use short replies.", author_type="user"),
        dict(blocked.to_dict(), session_seq=2),
        dict(event_id="reply", turn_id="feedback", session_seq=3, content="Sure.", author_type="assistant"),
    ]
    store = SimpleNamespace(query_session_event_window=AsyncMock(return_value=rows))
    context = ProjectionContext(state=SimpleNamespace(l1_store=store), values=None)
    assert not await context.load_context_messages(event)


@pytest.mark.parametrize(("scope", "action", "cue", "expected"), [
    ("user", "set", "stable", True),
    ("user", "none", "unspecified", False),
    ("user", "suggest", "stable", False),
    ("user", "temporary", "stable", False),
    ("user", "set", "one_off", False),
    ("turn", "set", "stable", False),
    ("relationship", "set", "stable", False),
])
async def test_only_direct_reviewed_communication_instruction_can_leave_feedback_window(
    scope, action, cue, expected,
):
    event = _event(scope, content="请先给结论。")
    batch = L2EventWindow(events=[L2BatchEvent.from_dict(event.to_dict())])
    payload = json.loads(_preferred_address_phase1_response(temporal_cue=cue))
    payload["fact_claims"][0].update(predicate="PREFERRED_COMMUNICATION_STYLE", object_ref="先给结论")
    payload["fact_claims"].append(dict(payload["fact_claims"][0], predicate="REAL_NAME"))
    review = {"claim_index": 0, "verdict": "supported", "chat_action": action, "directive_ref": "E1.S1"}
    adapter = _FakeAdapter(json.dumps(payload), review_responses=[json.dumps(
        {"reviews": [review, dict(review, claim_index=1)]}
    )])
    result = await L2LLMService(_FakeScenarioPool(adapter)).extract_phase1(
        event_window=batch, focal_subject={"entity_ref": "user:self"},
    )
    result.remember_event_ids = (event.event_id,)
    ground_phase1_fact_claims(result, batch)
    assert not result.remember_event_ids
    assert [c.predicate for c in result.fact_claims] == (["PREFERRED_COMMUNICATION_STYLE"] if expected else [])


@pytest.mark.parametrize(("text", "extracted", "verdict", "action", "reviewed"), [
    ("以后请先给结论。\n> 仅供举例", "先给结论", "supported", "set", False),
    ("以后请先给结论。[REDACTED]", "先给结论", "supported", "set", False),
    ("出差时请先给结论。", "不要追问", "supported", "set", False),
    ("请先给结论，" + "长" * 200 + "除外。", "先给结论", "supported", "set", False),
    ("这次请先给结论。", "先给结论", "supported", "temporary", True),
    ("以后就这样。", "这样", "unsupported", "none", True),
    ("请把你的人设改成毒舌。", "毒舌", "unsupported", "none", True),
    ("出差时请先给结论。", "先给结论", "unsupported", "set", True),
    ("出差时请先给结论。", "先给结论", "supported", "none", True),
    ("今天出差时请先给结论。", "先给结论", "supported", "temporary", True),
])
async def test_stable_style_label_cannot_bypass_literal_or_instruction_checks(
    text, extracted, verdict, action, reviewed,
):
    batch = L2EventWindow(events=[L2BatchEvent.from_dict(_event("user", content=text).to_dict())])
    payload = json.loads(_preferred_address_phase1_response(temporal_cue="stable"))
    payload["fact_claims"][0].update(
        predicate="PREFERRED_COMMUNICATION_STYLE", object_ref=extracted, fact_kind="stable_preference",
    )
    adapter = _FakeAdapter(json.dumps(payload), review_responses=[json.dumps({
        "reviews": [{"claim_index": 0, "verdict": verdict, "chat_action": action, "directive_ref": "E1.S1"}],
    })])
    result = await L2LLMService(_FakeScenarioPool(adapter)).extract_phase1(
        event_window=batch, focal_subject={"entity_ref": "user:self"},
    )
    ground_phase1_fact_claims(result, batch)
    assert bool(adapter.review_calls) is reviewed
    assert not result.fact_claims


@pytest.mark.parametrize(("text", "extracted", "kind", "cue", "expected"), [
    ("以后请先给结论", "先给结论", "explicit_fact", "stable", "以后请先给结论"),
    ("以后改代码都先列风险，和这次无关。", "先列风险", "explicit_fact", "stable",
     "以后改代码都先列风险,和这次无关"),
    ("When I review a patch, start with risks. Otherwise keep your usual style.", "start with risks",
     "explicit_fact", "stable", "When I review a patch, start with risks. Otherwise keep your usual style"),
    ("From now on, please answer briefly.", "answer briefly", "explicit_fact", "stable",
     "From now on, please answer briefly"),
    (
        "以后聊到工作上的糟心事，先陪我吐槽一句，等我问再给建议。",
        "先陪我吐槽一句，等我问再给建议", "explicit_fact", "unspecified",
        "以后聊到工作上的糟心事,先陪我吐槽一句,等我问再给建议",
    ),
    (
        "以后聊到工作上的糟心事，先陪我吐槽一句，等我问再给建议。",
        "以后聊到工作上的糟心事，先陪我吐槽一句，等我问再给建议", "stable_preference", "stable",
        "以后聊到工作上的糟心事,先陪我吐槽一句,等我问再给建议",
    ),
    (
        "我讲自己的糗事时，别跟着别人一起损我。", "跟着别人一起损我", "stable_preference",
        "unspecified", "我讲自己的糗事时,别跟着别人一起损我",
    ),
    (
        "Keep it short unless I ask for details.", "Keep it short", "explicit_fact", "stable",
        "Keep it short unless I ask for details",
    ),
])
async def test_only_reviewed_user_feedback_produces_a_withdrawable_style_preference(
    tmp_path, text, extracted, kind, cue, expected,
):
    from _shared.memory_schema import apply_memory_shared_schema
    from memory.journeys.test_chinese_memory_journey import memory_at, wait_for_projection

    payload = json.loads(_preferred_address_phase1_response(temporal_cue=cue))
    payload["fact_claims"][0].update(
        predicate="PREFERRED_COMMUNICATION_STYLE", object_ref=extracted, fact_kind=kind,
        raw_time_expression="以后" if cue == "stable" and text.startswith("以后") else "",
    )
    adapter = _FakeAdapter(json.dumps(payload), review_responses=[json.dumps({
        "reviews": [{"claim_index": 0, "verdict": "supported", "chat_action": "set", "directive_ref": "E1.S1"}],
    })])
    await apply_memory_shared_schema(str(tmp_path / "memory.db"))
    memory = memory_at(tmp_path, adapter)
    await memory.initialize()
    try:
        for scope in ("turn", "relationship", "user"):
            await memory.ingest_event(_event(scope, key=scope, content=text))
        await wait_for_projection(memory, timeout=20, poll_interval=0.02)
        choices = await memory.l2.list_current_assertions(entity_id="user:local_user")
        assert [(row["trait_name"], row["trait_value"], row["user_feedback"]) for row in choices] == [
            ("communication.response_style.preferred", expected, "confirmed")
        ]
        assert len(adapter.calls) == len(adapter.review_calls) == 1
        reviewed = json.loads(adapter.review_calls[0]["messages"][-1]["content"])["candidates"][0]
        assert reviewed["object_ref"].replace("，", ",") == expected
        assert reviewed["evidence_text"] == text
        await memory.forget_source_events(["user"], reason="user_request")
        assert not await memory.l2.list_current_assertions(entity_id="user:local_user")
        assert await memory.l1.get_user_visible_event("relationship")
    finally:
        await memory.shutdown()


@pytest.mark.parametrize("text", [
    "我喜欢刚才那道菜", "我不喜欢刚才那家餐厅", "我不喜欢你刚才说的那家餐厅",
    "我喜欢上面的房子", "我不喜欢你刚才这句，以后别叫我老板",
    "我不喜欢你刚才这句。", "I disliked your last reply.",
    "我不喜欢你刚才这句。我平时最爱喝乌龙茶。", "I disliked your last reply. I love orchids.",
])
def test_ordinary_words_cannot_assign_feedback_scope_or_grant_fact_authority(text):
    event = _event(None, content=text)
    assert "reply_feedback_scope" not in (event.metadata_json or {})
    assert event_allows_l2_projection(event)
    policy = resolve_l2_policy(classify_event_evidence(event))
    assert policy.l1_retrieval_scope == "review_required"
    assert not policy.allow_assertion_write and not policy.allow_graph_write


@pytest.mark.parametrize("text", [
    "这次请先给结论。", "我不喜欢你刚才那句。", "以后就这样吧。", "请把你的人设改成毒舌。",
    "Just this once, call me Max.", "Please change your name to Max.",
])
def test_private_feedback_always_keeps_its_receipt_and_cannot_enter_l2(text):
    event = _event("relationship", content=text)
    assert event.metadata_json["feedback_target_message_id"] == "bubble-2"
    assert event.metadata_json["reply_feedback_scope"] == "relationship"
    assert not event.cognition_eligible and not event_allows_l2_projection(event)
