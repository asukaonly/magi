from __future__ import annotations

from _shared.memory_events import projected_event
import pytest

from magi.events.domain_payloads import AssistantResponseProduced, SpanCompleted, TaskContext, UserMessageReceived
from magi.events.events import Event, EventLevel, EventTypes
from magi.memory.event_translation import translate
from magi.memory.event_contracts import (
    IngestTarget,
    MemoryDomain,
    MemoryEvent,
    RetentionClass,
    TomDepth,
)


def _build_user_message(*, message: str = "I like sushi.", metadata: dict | None = None):
    return translate(Event(
        type=EventTypes.USER_MESSAGE_RECEIVED, source="chat",
        data=UserMessageReceived("user-message", message, TaskContext("s1", "t", None, "u1"), metadata=metadata or {}),
        correlation_id="evt-user-1", timestamp=1710000000.0,
    ))


def _build_ai_response(*, metadata: dict | None = None):
    return translate(Event(
        type=EventTypes.ASSISTANT_RESPONSE_PRODUCED, source="chat",
        data=AssistantResponseProduced("assistant-message", "You like sushi.", TaskContext("s1", "t", None, "u1")),
        correlation_id="evt-assistant-1", timestamp=1710000001.0, metadata=metadata or {},
    ))


def _build_external_observation(*, summary: str = "Calendar shows a meeting tomorrow."):
    return MemoryEvent(
        event_id="evt-timeline-1",
        correlation_id="evt-timeline-1",
        timestamp=1710000002.0,
        created_at=1710000002.0,
        event_type="SOURCE_EVENT",
        source="calendar",
        source_item_id="calendar:item-1",
        memory_domain=MemoryDomain.EXTERNAL_ACTIVITY,
        ingest_target=IngestTarget.L1_ONLY,
        cognition_eligible=True,
        tom_depth=TomDepth.TOPOLOGY_ONLY,
        retention_class=RetentionClass.COMPRESSIBLE,
        session_id=None,
        turn_id=None,
        user_id="u1",
        task_id=None,
        content=summary,
        author_type="external",
        content_type="observation",
        importance_score=0.75,
        level=EventLevel.INFO.value,
    )


def _build_history_document(
    *,
    content: str,
    event_type: str = "history_import.document",
    source: str = "history_import",
    historical: bool = True,
) -> MemoryEvent:
    return MemoryEvent(
        event_id="evt-history-document-1",
        correlation_id="history-import:job-1",
        timestamp=1710000002.0,
        created_at=1710000002.0,
        event_type=event_type,
        source=source,
        source_item_id="record-1",
        memory_domain=MemoryDomain.USER_AUTHORED,
        ingest_target=IngestTarget.L1_ONLY,
        cognition_eligible=True,
        tom_depth=TomDepth.NONE,
        retention_class=RetentionClass.COMPRESSIBLE,
        session_id="history-session-1",
        turn_id=None,
        user_id="u1",
        task_id=None,
        content=content,
        author_type="user",
        content_type="text",
        importance_score=0.72,
        level=EventLevel.INFO.value,
        metadata_json={"history_import": {"historical": historical}},
    )


def _build_runtime_event(*, metadata: dict | None = None):
    return projected_event(
        event_type=EventTypes.TASK_COMPLETED, task_id="task-1", source="system", author_type="system",
        content="", metadata_json=metadata, correlation_id="evt-runtime-1", timestamp=1710000003.0,
    )


@pytest.mark.parametrize(
    "factory,author,evidence,reason",
    [
        (_build_user_message, "user", "user_utterance", "user_utterance"),
        (_build_ai_response, "assistant", "assistant_freeform", "assistant_default"),
        (_build_runtime_event, "system", "system_runtime", "runtime_domain"),
    ],
)
@pytest.mark.parametrize("metadata", [None, {"author_type": "external", "content_type": "image"}])
def test_projected_roles_cannot_be_overridden_by_freeform_metadata(
    factory, author, evidence, reason, metadata
):
    from magi.memory.evidence import classify_event_evidence

    normalized = factory(metadata=metadata)
    assert (normalized.author_type, normalized.content_type) == (author, "text")
    classification = classify_event_evidence(normalized)
    assert (classification.evidence_class, classification.reason_code) == (evidence, reason)


@pytest.mark.parametrize(
    "content",
    [
        "How did pottery change me?",
        "Please remember that I practiced pottery every Sunday.",
    ],
)
def test_classifier_prioritizes_exact_history_document_contract(content):
    from magi.memory.evidence import classify_event_evidence

    classification = classify_event_evidence(_build_history_document(content=content))

    assert classification.evidence_class == "user_self_report"
    assert classification.reason_code == "user_authored_history_archive"


@pytest.mark.parametrize(
    "event",
    [
        _build_history_document(
            content="How did pottery change me?",
            source="chat",
        ),
        _build_history_document(
            content="How did pottery change me?",
            historical=False,
        ),
    ],
)
def test_classifier_does_not_apply_document_rule_to_near_misses(event):
    from magi.memory.evidence import classify_event_evidence

    classification = classify_event_evidence(event)

    assert classification.evidence_class == "user_utterance"
    assert classification.reason_code == "user_utterance"


def test_imported_chat_keeps_the_same_provenance_as_native_chat() -> None:
    from magi.memory.evidence import classify_event_evidence

    classification = classify_event_evidence(
        _build_history_document(
            content="How did pottery change me?",
            event_type="history_import.chat",
        )
    )

    assert classification.evidence_class == "user_utterance"
    assert classification.reason_code == "user_utterance"


def test_classifier_maps_assistant_tool_grounded():
    from magi.memory.evidence import classify_event_evidence

    event = projected_event(
        event_type=EventTypes.AI_RESPONSE, source='assistant', author_type='assistant',
        content_type='tool_result', content='Weather says rain tomorrow.', user_id='u1', session_id='s1',
        correlation_id='evt-ai-tool-1', timestamp=1710000001.0,
    )

    classification = classify_event_evidence(event)

    assert classification.evidence_class == "assistant_tool_grounded"
    assert classification.reason_code == "assistant_content_type"


def test_classifier_maps_external_observation():
    from magi.memory.evidence import classify_event_evidence

    classification = classify_event_evidence(_build_external_observation())

    assert classification.evidence_class == "external_observation"
    assert classification.reason_code == "external_source"


def test_classifier_maps_explicit_assistant_runtime_derivation():
    from magi.memory.evidence import classify_event_evidence

    event = projected_event(
        event_type=EventTypes.AI_RESPONSE, source='chat', author_type="assistant",
        content_type='runtime_derivation', content='Derived answer',
    )
    classification = classify_event_evidence(event)
    assert classification.evidence_class == "assistant_runtime_derivation"
    assert classification.reason_code == "assistant_runtime_derivation"


@pytest.mark.parametrize("extra", [
    {},
    {"author_type": "assistant", "content_type": "runtime_derivation"},
    {"author_type": "user", "content_type": "text"},
])
def test_action_telemetry_cannot_impersonate_dialogue(extra):
    from magi.memory.evidence import classify_event_evidence

    event = translate(Event(type=EventTypes.SPAN_COMPLETED, source="tracing", data=SpanCompleted(
        span_id="s", trace_id="r", parent_span_id=None, node_type="tool_invocation",
        name="ChatResponseAction", status="ok", started_at_ms=0, ended_at_ms=1, duration_ms=1,
        error=None, result_preview=None, turn_id="t",
        attributes={"success": True, "result_summary": "I like sushi.", **extra},
    )))
    assert event.author_type == "tool" and event.content_type == "tool_result"
    assert event.ingest_target == IngestTarget.RUNTIME_ONLY
    classification = classify_event_evidence(event)
    assert classification.evidence_class == "system_runtime"
    assert classification.speaker_role == "tool"


def test_stored_telemetry_domain_precedes_assistant_payload():
    from magi.memory.evidence import classify_event_evidence

    event = projected_event(
        event_type=EventTypes.ACTION_EXECUTED, source='runtime_event_emitter', author_type="tool",
        content_type="tool_result", content='Tool output',
    )
    event.author_type = "assistant"
    event.content_type = "runtime_derivation"
    classification = classify_event_evidence(event)
    assert classification.evidence_class == "system_runtime"
    assert classification.reason_code == "runtime_domain"


def test_classifier_external_plugin_source_classifies_as_external_observation():
    from magi.memory.evidence import classify_event_evidence

    event = projected_event(
        event_type="SOURCE_EVENT", source="chrome_history", user_id="u1", content="Chrome visit",
        author_type="external", correlation_id="evt-plugin-chrome-1", timestamp=1710000050.0,
    )
    classification = classify_event_evidence(event)

    assert classification.evidence_class == "external_observation"
    assert classification.reason_code == "external_source"


@pytest.mark.parametrize("message", [
    "I have a doubt.", "I have a doubt?", "What time is the meeting?",
    "Please summarize the meeting notes.", "请帮我把这段翻译成英文。", "今天会下雨吗",
    "我喜欢爵士乐，你推荐什么？", "我住在杭州。你推荐什么？", "我喜欢爵士乐吗？",
    "我记得南栖岛改线了，冬季从哪里坐船？", "I think I left my keys there, where are they?",
    "请查一下我记录里的南栖岛冬季轮渡信息", "我上周搬去了南京，还记得是哪天吗？",
    "如果我喜欢爵士乐，你推荐什么？", "他说“我喜欢爵士乐”，你推荐什么？",
    "我不知道为什么", "哪里哪里，您过奖了", "最近总在听周杰伦，你喜欢吗？",
    "还行，你呢？", "你能陪我聊聊吗？", "你是谁？", "123", "asdf", "qwerty", "随便",
    "Nunca dije que me gustara el té.", "京都に住んでいます。あなたは？",
])
@pytest.mark.parametrize("onboarding", [False, True])
def test_provenance_allows_review_without_granting_the_utterance_write_authority(message, onboarding):
    from magi.memory.evidence import (
        classify_event_evidence, resolve_l2_extraction_policy, resolve_l2_policy,
    )

    event = _build_user_message(message=message)
    if onboarding:
        event.metadata_json = {
            "interaction_kind": "first_context_story",
            "first_context": {"question_id": "recent_feeling", "question_text": "最近怎么样？"},
        }
    classification = classify_event_evidence(event)
    assert classification.evidence_class == "user_utterance"
    assert classification.grounding_type == "user_authored"
    assert classification.speaker_role == classification.semantic_owner == "user"
    policy = resolve_l2_policy(classification)
    assert policy.l1_retrieval_scope == "review_required"
    assert not policy.count_as_new_evidence
    extraction = resolve_l2_extraction_policy(classification)
    assert extraction.allow_entity_extraction
    assert not (extraction.allow_graph_write or extraction.allow_assertion_write or extraction.allow_snapshot_impact)


@pytest.mark.parametrize("kind", ["memory_withdrawal", "recall_feedback"])
def test_control_receipts_cannot_supply_candidate_claims(kind):
    from magi.memory.evidence import classify_event_evidence, event_allows_l2_projection

    event = _build_user_message()
    event.metadata_json = {"interaction_kind": kind}
    assert classify_event_evidence(event).evidence_class == "user_request"
    assert not event_allows_l2_projection(event)
