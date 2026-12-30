from __future__ import annotations

import pytest

from magi.events.events import Event, EventLevel, EventTypes
from magi.memory.event_contracts import (
    IngestTarget,
    MemoryDomain,
    MemoryEvent,
    RetentionClass,
    TomDepth,
    normalize_runtime_event,
)


def _build_user_message(*, message: str = "I like sushi.", metadata: dict | None = None):
    return Event(
        type=EventTypes.USER_MESSAGE,
        data={
            "user_id": "u1",
            "session_id": "s1",
            "content": message,
            "author_type": "user",
            "content_type": "text",
        },
        source="chat",
        level=EventLevel.INFO,
        correlation_id="evt-user-1",
        metadata={"user_id": "u1", **(metadata or {})},
        timestamp=1710000000.0,
    )


def _build_ai_response(*, text: str = "You like sushi.", metadata: dict | None = None):
    return Event(
        type=EventTypes.AI_RESPONSE,
        data={
            "user_id": "u1",
            "session_id": "s1",
            "content": text,
            "author_type": "assistant",
            "content_type": "text",
        },
        source="assistant",
        level=EventLevel.INFO,
        correlation_id="evt-ai-1",
        metadata={"user_id": "u1", **(metadata or {})},
        timestamp=1710000001.0,
    )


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


def _build_runtime_event():
    return Event(
        type=EventTypes.TASK_COMPLETED,
        data={"task_id": "task-1"},
        source="system",
        level=EventLevel.INFO,
        correlation_id="evt-runtime-1",
        metadata={"memory_domain": "runtime_telemetry"},
        timestamp=1710000003.0,
    )


@pytest.mark.parametrize(
    "factory,author,evidence,reason",
    [
        (_build_user_message, "user", "user_self_report", "user_default"),
        (_build_ai_response, "assistant", "assistant_freeform", "assistant_default"),
        (_build_runtime_event, "system", "system_runtime", "runtime_domain"),
    ],
)
@pytest.mark.parametrize("explicit", [False, True])
def test_normalization_infers_or_preserves_fields_used_by_classifier(
    factory, author, evidence, reason, explicit
):
    from magi.memory.evidence import classify_event_evidence

    event = factory()
    if explicit:
        event.data.update(author_type=author, content_type="text")
    else:
        event.data.pop("author_type", None)
        event.data.pop("content_type", None)
        assert "author_type" not in event.data and "content_type" not in event.data
    normalized = normalize_runtime_event(event)
    assert (normalized.author_type, normalized.content_type) == (author, "text")
    classification = classify_event_evidence(normalized)
    assert (classification.evidence_class, classification.reason_code) == (evidence, reason)


@pytest.mark.parametrize(
    "case_expected_class,case_expected_reason,case_content",
    [
        pytest.param(
            "user_question",
            "user_question_lead_or_mark",
            "What time is the meeting?",
            id="classifier_maps_user_question_english_wh_word",
        ),
        pytest.param(
            "user_request",
            "user_request_imperative_lead",
            "请帮我把这段翻译成英文。",
            id="classifier_maps_user_request_chinese_imperative_lead",
        ),
    ],
)
def test_classifier_preserves_question_and_request_evidence_classes(
    case_expected_class, case_expected_reason, case_content
):
    from magi.memory.evidence import classify_event_evidence, resolve_l2_policy

    classification = classify_event_evidence(
        normalize_runtime_event(_build_user_message(message=case_content))
    )
    assert classification.evidence_class == case_expected_class
    assert classification.reason_code == case_expected_reason

    policy = resolve_l2_policy(classification)
    assert policy.allow_graph_write is False
    assert policy.allow_assertion_write is False
    assert policy.allow_entity_extraction is False
    assert policy.count_as_new_evidence is False
    assert policy.l1_retrieval_scope == "conversation_only"
    assert policy.skip_reason == case_expected_class


def test_classifier_maps_user_question_trailing_mark_only():
    from magi.memory.evidence import classify_event_evidence

    classification = classify_event_evidence(
        normalize_runtime_event(_build_user_message(message="I have a doubt."))
    )

    assert classification.evidence_class == "user_self_report"

    classification_with_mark = classify_event_evidence(
        normalize_runtime_event(_build_user_message(message="I have a doubt?"))
    )

    assert classification_with_mark.evidence_class == "user_question"


@pytest.mark.parametrize(
    "expected_class,input_text",
    [
        pytest.param(
            "user_question",
            "今天会下雨吗",
            id="classifier_maps_user_question_chinese_yes_no_particle",
        ),
        pytest.param(
            "user_request",
            "Please summarize the meeting notes.",
            id="classifier_maps_user_request_english_please_lead",
        ),
    ],
)
def test_classifier_recognizes_question_and_request_forms(expected_class, input_text):
    from magi.memory.evidence import classify_event_evidence

    classification = classify_event_evidence(
        normalize_runtime_event(_build_user_message(message=input_text))
    )
    assert classification.evidence_class == expected_class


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

    assert classification.evidence_class == "user_question"
    assert classification.reason_code == "user_question_lead_or_mark"


def test_classifier_preserves_question_authority_on_archived_user_chat() -> None:
    from magi.memory.evidence import classify_event_evidence

    classification = classify_event_evidence(
        _build_history_document(
            content="How did pottery change me?",
            event_type="history_import.chat",
        )
    )

    assert classification.evidence_class == "user_question"
    assert classification.reason_code == "user_question_lead_or_mark"


def test_classifier_maps_assistant_tool_grounded():
    from magi.memory.evidence import classify_event_evidence

    event = normalize_runtime_event(
        Event(
            type=EventTypes.AI_RESPONSE,
            data={
                "user_id": "u1",
                "session_id": "s1",
                "content": "Weather says rain tomorrow.",
                "author_type": "assistant",
                "content_type": "tool_result",
            },
            source="assistant",
            level=EventLevel.INFO,
            correlation_id="evt-ai-tool-1",
            metadata={"user_id": "u1"},
            timestamp=1710000001.0,
        )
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

    event = normalize_runtime_event(Event(
        type=EventTypes.AI_RESPONSE,
        source="chat",
        data={"content": "Derived answer", "content_type": "runtime_derivation"},
    ))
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

    event = normalize_runtime_event(Event(
        type=EventTypes.ACTION_EXECUTED, source="runtime_event_emitter",
        data={"action_type": "ChatResponseAction", "content": "I like sushi.", **extra},
    ))
    assert event.author_type == "tool" and event.content_type == "tool_result"
    assert event.ingest_target == IngestTarget.RUNTIME_ONLY
    classification = classify_event_evidence(event)
    assert classification.evidence_class == "system_runtime"
    assert classification.speaker_role == "tool"


def test_stored_telemetry_domain_precedes_assistant_payload():
    from magi.memory.evidence import classify_event_evidence

    event = normalize_runtime_event(Event(
        type=EventTypes.ACTION_EXECUTED, source="runtime_event_emitter", data={"content": "Tool output"},
    ))
    event.author_type = "assistant"
    event.content_type = "runtime_derivation"
    classification = classify_event_evidence(event)
    assert classification.evidence_class == "system_runtime"
    assert classification.reason_code == "runtime_domain"


def test_classifier_external_plugin_source_classifies_as_external_observation():
    """Plugin-supplied sources land in external_observation via author_type.

    The classifier no longer carries a hand-maintained source-name allowlist;
    the only signal it consults for external/source events is ``author_type``,
    which ``normalize_runtime_event`` already sets correctly for plugin
    emitters regardless of the exact source label.
    """
    from magi.events.events import Event, EventLevel
    from magi.memory.evidence import classify_event_evidence

    event = Event(
        type="SOURCE_EVENT",
        data={"user_id": "u1", "summary": "Chrome visit"},
        source="chrome_history",
        level=EventLevel.INFO,
        correlation_id="evt-plugin-chrome-1",
        timestamp=1710000050.0,
    )
    classification = classify_event_evidence(normalize_runtime_event(event))

    assert classification.evidence_class == "external_observation"
    assert classification.reason_code == "external_source"


# ---------------------------------------------------------------------------
# Speech-act boundary regression net (characterizes current correct behavior)
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "message,expected",
    [
        ("你最近在忙什么", "user_question"),
        ("这个多少钱啊", "user_question"),
        ("会议改到几点", "user_question"),
        ("为什么会这样", "user_question"),
        ("你在哪", "user_question"),
        ("今天会下雨吗", "user_question"),
        ("帮我订个会议室", "user_request"),
        ("请把报告发我", "user_request"),
        ("告诉我结果", "user_request"),
        ("我今天有点累", "user_self_report"),
        ("反正没什么大事", "user_self_report"),
        ("我不知道为什么", "user_self_report"),
        ("我喜欢喝咖啡", "user_self_report"),
        ("我们怎么都行", "user_self_report"),
        ("which one is better", "user_question"),
        ("how do I reset it", "user_question"),
        ("is it ready?", "user_question"),
        ("please summarize this", "user_request"),
        ("can you help me", "user_request"),
        ("I have two cats", "user_self_report"),
        ("I really like sushi", "user_self_report"),
        ("杭州天气怎么样", "user_question"),
        ("我要怎么配", "user_question"),
        ("我chrome最近在看什么呀", "user_question"),
        ("这个多少钱", "user_question"),
        ("我有一只猫", "user_self_report"),
        ("没什么特别的", "user_self_report"),
        ("我知道为什么了", "user_self_report"),
        ("什么都行", "user_self_report"),
        ("不知道怎么办", "user_self_report"),
        ("哪里哪里，您过奖了", "user_self_report"),
    ],
)
def test_classifier_speech_act_boundaries(message, expected):
    from magi.memory.evidence import classify_event_evidence

    classification = classify_event_evidence(
        normalize_runtime_event(_build_user_message(message=message))
    )
    assert classification.evidence_class == expected, message


def _classify_first_context(message: str):
    from magi.memory.evidence import classify_event_evidence

    event = normalize_runtime_event(_build_user_message(message=message))
    event.metadata_json = {
        "interaction_kind": "first_context_story",
        "first_context": {
            "question_id": "recent_feeling",
            "question_text": "最近有哪件小事，让你心情有一点变化？",
        },
    }
    return classify_event_evidence(event)


def test_first_context_mixed_self_report_and_question_keeps_self_report_evidence():
    classification = _classify_first_context("我最近失恋了，你能陪我聊聊吗？")

    assert classification.evidence_class == "user_self_report"
    assert classification.reason_code == "first_context_story_with_self_report"


@pytest.mark.parametrize(
    "message",
    [
        "最近总在听周杰伦，你喜欢吗？",
        "还行，你呢？",
    ],
)
def test_first_context_answer_clause_wins_over_trailing_question(message):
    classification = _classify_first_context(message)

    assert classification.evidence_class == "user_self_report"
    assert classification.reason_code == "first_context_story_with_self_report"


@pytest.mark.parametrize(
    "case_content",
    [
        pytest.param("你能陪我聊聊吗？", id="first_context_pure_question_stays_conversation_only"),
        pytest.param("你是谁？", id="first_context_identity_question_stays_conversation_only"),
    ],
)
def test_initial_questions_remain_conversation_only(case_content):
    from magi.memory.evidence import resolve_l2_policy

    classification = _classify_first_context(case_content)
    policy = resolve_l2_policy(classification)
    assert classification.evidence_class == "user_question"
    assert policy.allow_graph_write is False
    assert policy.allow_assertion_write is False


@pytest.mark.parametrize("message", ["123", "asdf", "qwerty", "随便"])
def test_first_context_low_signal_input_cannot_write_l2(message):
    from magi.memory.evidence import resolve_l2_policy

    classification = _classify_first_context(message)
    policy = resolve_l2_policy(classification)

    assert classification.evidence_class == "user_request"
    assert classification.reason_code == "first_context_story_low_signal"
    assert policy.l1_retrieval_scope == "conversation_only"
    assert policy.allow_entity_extraction is False
    assert policy.allow_graph_write is False
    assert policy.allow_assertion_write is False


@pytest.mark.parametrize("text,expected", [
    ("我喜欢爵士乐，你推荐什么？", "user_self_report"),
    ("我住在杭州。你推荐什么？", "user_self_report"),
    ("我喜欢爵士乐吗？", "user_question"),
    ("我记得南栖岛改线了，冬季从哪里坐船？", "user_question"),
    ("I think I left my keys there, where are they?", "user_question"),
    ("请查一下我记录里的南栖岛冬季轮渡信息", "user_request"),
    ("查一下我之前的记录", "user_request"),
    ("我上周搬去了南京，还记得是哪天吗？", "user_self_report"),
    ("如果我喜欢爵士乐，你推荐什么？", "user_question"),
    ('他说“我喜欢爵士乐”，你推荐什么？', "user_question"),
])
def test_mixed_message_preserves_only_asserted_self_report(text, expected):
    from magi.memory.evidence import classify_event_evidence
    event = normalize_runtime_event(_build_user_message(message=text))
    assert classify_event_evidence(event).evidence_class == expected
