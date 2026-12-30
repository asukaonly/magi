"""Tests for answer-facing memory retrieval projection."""

from __future__ import annotations

from dataclasses import asdict

import pytest

from _shared.context_scope import context_scope
from magi.memory.hybrid_retrieval.models import RetrievalPayload, RetrievalQuery
from magi.memory.retrieval_projection import project_historical_recall
from magi.memory.tool_context_historical import pack_historical_recall


def test_project_historical_recall_prefers_l2_relationships_for_preference_recall() -> None:
    payload = RetrievalPayload(
        l2_relationships=[
            {
                "triple_id": "triple-1",
                "subject_id": "user:local_user",
                "predicate": "DISLIKES",
                "object_id": "weather_state:humid",
                "confidence": 0.97,
                "status": "active",
                "updated_at": 1774499528.09,
            }
        ],
        trace={
            "query_mode": "exact_fact",
            "primary_count": 1,
        },
    )
    request = RetrievalQuery(
        query="我讨厌什么天气来着",
        user_id="local_user",
        session_id="session-1",
        time_range={},
        query_mode="exact_fact",
    )

    projected = project_historical_recall(payload=payload, request=request)

    assert projected.status == "found"
    assert projected.query_mode == "exact_fact"
    assert projected.summary == "你讨厌潮湿天气。"
    assert projected.insufficient_evidence is False
    assert len(projected.findings) == 1
    f = projected.findings[0]
    assert f["kind"] == "relationship"
    assert f["statement"] == "local_user DISLIKES humid"
    assert f["source_layer"] == "L2"
    assert f["confidence"] == 0.97
    assert f["feedback_ref"] == "relationship:triple-1"
    assert projected.provenance["primary_count"] == 1
    assert projected.provenance["source_layers"] == ["L2"]
    assert projected.answering_hints["must_not_guess_when_empty"] is True


def test_project_historical_recall_returns_not_found_when_no_results_exist() -> None:
    request = RetrievalQuery(
        query="我喜欢什么天气",
        user_id="local_user",
        session_id="session-1",
        time_range={},
        query_mode="exact_fact",
    )

    projected = project_historical_recall(payload=RetrievalPayload(), request=request)

    assert projected.status == "not_found"
    assert projected.summary == "未检索到可确认的历史记忆。"
    assert projected.findings == []
    assert projected.insufficient_evidence is True
    assert projected.provenance["source_layers"] == []


def test_pre_filter_hit_count_cannot_appear_as_delivered_evidence() -> None:
    projected = project_historical_recall(
        payload=RetrievalPayload(trace={"primary_count": 3}),
        request=RetrievalQuery(
            query="Find the earlier conversation", user_id="local_user",
            session_id="session-1", time_range={}, query_mode="episode_recall",
        ),
    )
    assert projected.provenance["primary_count"] == 3
    text, selected = pack_historical_recall(
        asdict(projected), max_items=10, max_text_chars=1000, max_encoded_chars=4096,
    )
    assert "status=not_found" in text
    assert selected["findings"] == []
    assert "items=" not in text


def test_project_historical_recall_keeps_l1_evidence_for_temporal_exact_fact_queries() -> None:
    payload = RetrievalPayload(
        l1_events=[
            {
                "event_id": "evt-photo-1",
                "evidence_class": "external_observation",
                "content": "2022-09-02 周五傍晚用 Apple iPhone 13 Pro Max 在Hangzhou, 浙江省拍摄了1 张照片",
                "score": 0.93,
                "timestamp": 1662114600.0,
            }
        ],
        l2_relationships=[
            {
                "triple_id": "triple-place-1",
                "subject_id": "user:local_user",
                "predicate": "VISITED",
                "object_id": "place:hangzhou",
                "confidence": 0.87,
                "status": "active",
                "first_observed_at": 1662114600.0,
                "updated_at": 1774499528.09,
            }
        ],
        trace={"primary_count": 2},
    )
    request = RetrievalQuery(
        query="2022年9月我在哪里拍了照片",
        user_id="local_user",
        session_id="session-1",
        time_range={"start": 1661990400.0, "end": 1664582399.0},
        query_mode="exact_fact",
        limit=5,
    )

    projected = project_historical_recall(payload=payload, request=request)

    assert projected.status == "found"
    layers = [f["source_layer"] for f in projected.findings]
    assert "L1" in layers
    assert "L2" in layers
    assert len(projected.findings) == 2
    assert {f["feedback_ref"] for f in projected.findings} == {
        "event:evt-photo-1",
        "relationship:triple-place-1",
    }


@pytest.mark.parametrize("fields", [{}, {"content_type": "text"}, {"source_item_id": "turn"}])
def test_a_text_original_is_not_its_own_file_attachment(fields: dict) -> None:
    original = {"evidence_class": "external_observation", "event_id": "turn", "content": "Delivery reference X204.", **fields}
    recall = project_historical_recall(
        payload=RetrievalPayload(l1_events=[original]),
        request=RetrievalQuery(query="Delivery reference"),
    )
    assert recall.findings[0]["memory_ref"] == "turn"
    assert recall.asset_refs == []


def test_media_path_identifies_a_file_without_a_declared_kind() -> None:
    original = {"evidence_class": "external_observation", "event_id": "sheet", "content": "Order form", "media_path": "form.pdf"}
    recall = project_historical_recall(
        payload=RetrievalPayload(l1_events=[original]),
        request=RetrievalQuery(query="Order form"),
    )
    assert [(asset["kind"], asset["event_id"]) for asset in recall.asset_refs] == [("file", "sheet")]


def test_project_historical_recall_emits_generic_entity_and_asset_refs() -> None:
    payload = RetrievalPayload(
        l1_events=[
            {
                "event_id": "evt-photo-1",
                "evidence_class": "external_observation",
                "source": "timeline",
                "content_type": "image",
                "timestamp": "2022-09-02T10:30:00Z",
                "content": "West Lake sunrise",
                "metadata_json": {
                    "activity_snapshot": {
                        "source_type": "photo_library",
                        "source_item_id": "photo-1",
                        "title": "West Lake sunrise",
                        "kind": "image",
                        "provenance": {
                            "filename": "hangzhou.jpg",
                            "location_name": "West Lake",
                            "device_name": "iPhone 13 Pro Max",
                        },
                    }
                },
            }
        ],
        l2_entity_cards=[
            {
                "entity_id": "place:west-lake",
                "entity_type": "place",
                "canonical_name": "West Lake",
            }
        ],
        trace={
            "query_mode": "episode_recall",
            "l2_query_trace": {
                "resolved_entities": [
                    {
                        "entity_id": "place:west-lake",
                        "canonical_name": "West Lake",
                        "match_source": "explicit_query",
                    }
                ]
            },
        },
    )
    request = RetrievalQuery(
        query="2022年9月我在哪里拍了照片",
        user_id="local_user",
        session_id="session-1",
        time_range={"start": 1661990400.0, "end": 1664582399.0},
        query_mode="episode_recall",
    )

    projected = project_historical_recall(payload=payload, request=request)

    assert projected.entity_refs == [
        {
            "entity_id": "place:west-lake",
            "entity_type": "place",
            "canonical_name": "West Lake",
            "match_source": "explicit_query",
        }
    ]
    assert projected.asset_refs == [
        {
            "asset_ref_id": "photo-1",
            "kind": "image",
            "event_id": "evt-photo-1",
            "source_type": "photo_library",
            "source_item_id": "photo-1",
            "original_name": "hangzhou.jpg",
            "display_name": "West Lake sunrise",
            "captured_at": "2022-09-02T10:30:00Z",
            "occurred_at": "2022-09-02T10:30:00Z",
            "attributes": {
                "location_name": "West Lake",
                "device_name": "iPhone 13 Pro Max",
            },
        }
    ]


def test_exact_fact_retains_ranked_l1_quota_alongside_l2() -> None:
    payload = RetrievalPayload(
        l1_events=[
            {
                "event_id": f"evt-{i}",
                "evidence_class": "external_observation",
                "content": f"Independent recorded activity {i}",
                "score": i / 10,
                "timestamp": 1710000000 + i,
            }
            for i in (3, 8, 1, 6, 2, 7, 4, 5)
        ],
        l2_relationships=[
            {
                "triple_id": "triple-software-1",
                "subject_id": "user:local_user",
                "predicate": "USES",
                "object_id": "software:bilibili",
                "confidence": 0.89,
                "status": "active",
                "updated_at": 1774499528.09,
            }
        ],
        trace={"primary_count": 2},
    )
    request = RetrievalQuery(
        query="我喜欢B站吗",
        user_id="local_user",
        session_id="session-1",
        time_range={},
        query_mode="exact_fact",
        limit=5,
    )

    projected = project_historical_recall(payload=payload, request=request)

    assert [
        item["feedback_ref"] for item in projected.findings if item["source_layer"] == "L1"
    ] == [f"event:evt-{i}" for i in (8, 7, 6, 5)]
    assert [
        item["feedback_ref"] for item in projected.findings if item["source_layer"] == "L2"
    ] == ["relationship:triple-software-1"]


@pytest.mark.parametrize(
    "expected_summary,query_text,edge_id,predicate_value,object_id_value,confidence_value",
    [
        pytest.param(
            "你关注永雏塔菲。",
            "我B站喜欢哪些up主",
            "triple-2",
            "FOLLOWS",
            "person:永雏塔菲",
            0.92,
            id="project_historical_recall_summarizes_follows_for_preference_recall",
        ),
        pytest.param(
            "你对anime题材感兴趣。",
            "我喜欢什么题材",
            "triple-4",
            "INTERESTED_IN",
            "topic:anime",
            0.91,
            id="project_historical_recall_summarizes_topic_affinity_for_preference_recall",
        ),
    ],
)
def test_preference_projection_summarizes_selected_relationship(
    expected_summary, query_text, edge_id, predicate_value, object_id_value, confidence_value
) -> None:
    payload = RetrievalPayload(
        l2_relationships=[
            {
                "triple_id": edge_id,
                "subject_id": "user:local_user",
                "predicate": predicate_value,
                "object_id": object_id_value,
                "confidence": confidence_value,
                "status": "active",
                "updated_at": 1774499528.09,
            }
        ],
        trace={"primary_count": 1},
    )
    request = RetrievalQuery(
        query=query_text,
        user_id="local_user",
        session_id="session-1",
        time_range={},
        query_mode="exact_fact",
    )
    projected = project_historical_recall(payload=payload, request=request)
    assert projected.status == "found"
    assert projected.summary == expected_summary


def test_project_historical_recall_summarizes_top_follows_for_list_preference_query() -> None:
    payload = RetrievalPayload(
        l2_relationships=[
            {
                "triple_id": "triple-7",
                "subject_id": "user:local_user",
                "predicate": "INTERESTED_IN",
                "object_id": "person:某个up主",
                "confidence": 0.99,
                "status": "active",
                "updated_at": 1774499528.09,
            },
            {
                "triple_id": "triple-2",
                "subject_id": "user:local_user",
                "predicate": "FOLLOWS",
                "object_id": "person:永雏塔菲",
                "confidence": 0.92,
                "status": "active",
                "updated_at": 1774499528.09,
            },
            {
                "triple_id": "triple-5",
                "subject_id": "user:local_user",
                "predicate": "FOLLOWS",
                "object_id": "person:嘉然",
                "confidence": 0.89,
                "status": "active",
                "updated_at": 1774499528.09,
            },
        ],
        trace={"primary_count": 2},
    )
    request = RetrievalQuery(
        query="我B站喜欢哪些up主",
        user_id="local_user",
        session_id="session-1",
        time_range={},
        query_mode="exact_fact",
    )

    projected = project_historical_recall(payload=payload, request=request)

    assert projected.status == "found"
    assert projected.summary == "你关注永雏塔菲、嘉然。"
    follows = [f for f in projected.findings if "FOLLOWS" in f["statement"]]
    assert len(follows) == 2


def test_project_historical_recall_summarizes_uses_for_preference_recall() -> None:
    payload = RetrievalPayload(
        l2_relationships=[
            {
                "triple_id": "triple-3",
                "subject_id": "user:local_user",
                "predicate": "USES",
                "object_id": "software:bilibili",
                "confidence": 0.89,
                "status": "active",
                "updated_at": 1774499528.09,
            }
        ],
        trace={"primary_count": 1},
    )
    request = RetrievalQuery(
        query="我喜欢B站吗",
        user_id="local_user",
        session_id="session-1",
        time_range={},
        query_mode="exact_fact",
    )

    projected = project_historical_recall(payload=payload, request=request)

    assert projected.status == "found"
    assert projected.summary == "你有使用bilibili的记录。"


def test_project_historical_recall_summarizes_top_topics_for_list_preference_query() -> None:
    payload = RetrievalPayload(
        l2_relationships=[
            {
                "triple_id": "triple-4",
                "subject_id": "user:local_user",
                "predicate": "INTERESTED_IN",
                "object_id": "topic:anime",
                "confidence": 0.91,
                "status": "active",
                "updated_at": 1774499528.09,
            },
            {
                "triple_id": "triple-6",
                "subject_id": "user:local_user",
                "predicate": "INTERESTED_IN",
                "object_id": "topic:mystery",
                "confidence": 0.87,
                "status": "active",
                "updated_at": 1774499528.09,
            },
        ],
        trace={"primary_count": 2},
    )
    request = RetrievalQuery(
        query="我喜欢什么题材",
        user_id="local_user",
        session_id="session-1",
        time_range={},
        query_mode="exact_fact",
    )

    projected = project_historical_recall(payload=payload, request=request)

    assert projected.status == "found"
    assert projected.summary == "你对anime题材、mystery题材感兴趣。"


def test_project_historical_recall_prefers_semantic_frame_over_misleading_query_tokens() -> None:
    payload = RetrievalPayload(
        l2_relationships=[
            {
                "triple_id": "triple-8",
                "subject_id": "user:local_user",
                "predicate": "LIKES",
                "object_id": "topic:anime",
                "confidence": 0.95,
                "status": "active",
                "updated_at": 1774499528.09,
            },
            {
                "triple_id": "triple-9",
                "subject_id": "user:local_user",
                "predicate": "INTERESTED_IN",
                "object_id": "topic:mystery",
                "confidence": 0.80,
                "status": "active",
                "updated_at": 1774499528.09,
            },
        ],
        trace={
            "primary_count": 2,
            "l2_query_trace": {
                "semantic_frame": {
                    "answer_kind": "creator",
                }
            },
        },
    )
    request = RetrievalQuery(
        query="上次我看的主播他说的主题是什么",
        user_id="local_user",
        session_id="session-1",
        time_range={},
        query_mode="exact_fact",
    )

    projected = project_historical_recall(payload=payload, request=request)

    assert projected.findings[0]["statement"] == "local_user LIKES anime"
    payload.trace.pop("l2_query_trace")
    without_frame = project_historical_recall(payload=payload, request=request)
    assert without_frame.findings[0]["statement"] == "local_user INTERESTED_IN mystery"
    assert {item["statement"] for item in projected.findings} == {
        item["statement"] for item in without_frame.findings
    }


def test_project_historical_recall_infers_answer_kind_from_findings_before_query_tokens() -> None:
    payload = RetrievalPayload(
        l2_relationships=[
            {
                "triple_id": "triple-10",
                "subject_id": "user:local_user",
                "predicate": "LIKES",
                "object_id": "topic:anime",
                "confidence": 0.95,
                "status": "active",
                "updated_at": 1774499528.09,
            },
            {
                "triple_id": "triple-11",
                "subject_id": "user:local_user",
                "predicate": "INTERESTED_IN",
                "object_id": "topic:mystery",
                "confidence": 0.80,
                "status": "active",
                "updated_at": 1774499528.09,
            },
        ],
        trace={"primary_count": 2},
    )
    request = RetrievalQuery(
        query="上次我看的主播他说的主题是什么",
        user_id="local_user",
        session_id="session-1",
        time_range={},
        query_mode="exact_fact",
    )

    projected = project_historical_recall(payload=payload, request=request)

    assert projected.findings[0]["statement"] == "local_user INTERESTED_IN mystery"


def test_query_boundary_preserves_retrieval_controls() -> None:
    from magi.core.recall_dialogue import ConversationTurn
    from magi.memory.context_scope.models import ContextResolutionSignals
    from magi.memory.hybrid_retrieval import build_query

    turn = ConversationTurn(role="user", content="hi", timestamp=1.0)
    request = build_query(
        query="q", user_id="u", session_id="s", time_range={"start": 1}, query_mode="exact_fact",
        source_filters=["chrome"], domain_filters=["d.com"], summary_categories=["work"],
        context_scope=context_scope(project="magi"),
        context_signals={"workspace_path": "/tmp/magi", "user_text": "what happened here?", "task_category": "coding"},
        limit=5, exclude_user_text="echo", conversation_context=[turn], read_event_id="origin",
        read_offset=100, page_offset=3,
    )
    assert (request.read_event_id, request.read_offset, request.page_offset) == ("origin", 100, 3)
    assert request.exclude_user_text == "echo"
    assert request.conversation_context == [turn]
    assert request.summary_categories == ["work"]
    assert request.context_scope == context_scope(project="magi")
    assert request.context_signals == ContextResolutionSignals(
        workspace_path="/tmp/magi",
        user_text="what happened here?",
        task_category="coding",
    )
    assert request.source_filters == ["chrome"]
    assert request.domain_filters == ["d.com"]
    assert request.limit == 5

    assert (
        request.query,
        request.user_id,
        request.session_id,
        request.time_range,
        request.query_mode,
    ) == ("q", "u", "s", {"start": 1}, "exact_fact")


@pytest.mark.parametrize(
    "metadata",
    [
        {},
        {"evidence_class": "unknown"},
        {"evidence_class": "future_kind", "l1_retrieval_scope": "fact_authoritative"},
        {"evidence_class": "user_self_report", "evidence_status": "classification_error"},
        {"evidence_class": "external_observation", "l1_retrieval_scope": "audit_only"},
        {"evidence_class": "assistant_tool_grounded", "l1_retrieval_scope": "fact_authoritative"},
        {"evidence_class": "user_request"},
        {"evidence_class": "user_self_report", "l1_retrieval_scope": "conversation_only"},
        {"evidence_class": "assistant_quote"},
        {"evidence_class": "system_runtime"},
    ],
)
@pytest.mark.parametrize("mode", ["exact_fact", "cross_session"])
def test_projection_cannot_infer_fact_authority_or_expose_filtered_assets(metadata, mode):
    row = {"event_id": "entry", "content": "The delivery is due tomorrow.", "media_path": "order.pdf", **metadata}
    result = project_historical_recall(
        payload=RetrievalPayload(l1_events=[row]), request=RetrievalQuery(query="delivery", query_mode=mode),
    )
    assert not result.findings
    assert not result.asset_refs
    assert result.insufficient_evidence


@pytest.mark.parametrize("mode", ["episode_recall", "exact_fact"])
def test_requesting_dialogue_preserves_the_exchange_without_granting_audit_access(mode):
    rows = [
        {"event_id": "reply", "evidence_class": "assistant_tool_grounded", "content": "Check the locator."},
        {"event_id": "audit", "evidence_class": "system_runtime", "content": "Telemetry", "media_path": "log.txt"},
        {"event_id": "blocked", "evidence_class": "user_question", "l1_retrieval_scope": "audit_only",
         "content": "unavailable"},
    ]
    result = project_historical_recall(
        payload=RetrievalPayload(l1_events=rows),
        request=RetrievalQuery(query="delivery", query_mode=mode, include_conversation=True),
    )
    assert [(row["memory_ref"], row["evidence_semantics"]) for row in result.findings] == [
        ("reply", "historical_record")
    ]
    assert not result.asset_refs


def test_an_original_with_no_factual_authority_is_visible_only_as_history():
    row = {
        "event_id": "entry", "content": "How about tomorrow?", "evidence_class": "unknown",
        "l1_retrieval_scope": "none", "evidence_semantics": "historical_record",
    }
    result = project_historical_recall(
        payload=RetrievalPayload(l1_events=[row]),
        request=RetrievalQuery(query="delivery", read_event_id="entry", query_mode="episode_recall"),
    )
    assert result.findings[0]["evidence_semantics"] == "historical_record"


def test_attachments_belong_to_one_released_original_not_reused_ids():
    rows = [
        {"event_id": "shared", "content": "audit", "evidence_class": "system_runtime", "media_path": "hidden.pdf"},
        {"event_id": "shared", "content": "report", "evidence_class": "external_observation"},
        {"event_id": "other", "content": "Later", "evidence_class": "external_observation", "media_path": "later.pdf"},
    ]
    result = project_historical_recall(
        payload=RetrievalPayload(l1_events=rows), request=RetrievalQuery(query="reports", limit=1),
    )
    assert [r["memory_ref"] for r in result.findings] == ["shared"]
    assert result.asset_refs == []


def test_internal_l1_row_numbers_are_not_external_read_handles():
    row = {"id": 19, "content": "Title", "evidence_class": "external_observation"}
    result = project_historical_recall(
        payload=RetrievalPayload(l1_events=[row]), request=RetrievalQuery(query="What did I see?"),
    )
    assert "memory_ref" not in result.findings[0] and "feedback_ref" not in result.findings[0]
