"""Test display names and governed targets across recall projections."""

from __future__ import annotations

import pytest

from magi.memory.hybrid_retrieval.models import RetrievalPayload, RetrievalQuery
from magi.memory.retrieval_projection import project_historical_recall
from magi.memory.retrieval_projection_refs import build_entity_refs


@pytest.mark.parametrize(
    "fields,names",
    [
        ({"target_entity_id": "item:missing_from_catalog"}, {}),
        ({"target_entity_id": "item:private_id", "target": "stale literal"}, None),
        ({"target_entity_id": "item:private_id", "target_entity_name": "cached name"}, {}),
        ({"target_entity_id": "item:private_id"}, {"item:private_id": "item:private_id"}),
        ({"target_entity_id": "   ", "target_entity_name": "cached name"}, {}),
        ({"target_entity_id": "topic:74f953b57f75"}, {"topic:74f953b57f75": "74f953b57f75"}),
        ({"target": ""}, {}),
    ],
)
def test_answer_projection_requires_a_governed_preference_target(fields, names):
    payload = RetrievalPayload(l2_assertions=[{
        "entity_id": "user:u1", "trait_name": "preference.affinity", "trait_value": "like",
        "validation_state": "confirmed", "authority_ref": "correction:manual", **fields,
    }])
    result = project_historical_recall(
        payload=payload, request=RetrievalQuery(query="我喜欢什么？"), canonical_names=names,
    )
    assert not result.findings and result.insufficient_evidence
    assert payload.trace["dropped_unresolved_entity_count"] == 1


def test_unresolved_entity_id_is_dropped_not_leaked():
    """A relationship finding referencing entity_id='74f953b57f75' with no
    canonical name in the resolver map must be dropped — the envelope must
    NOT contain the hash string anywhere in user-facing fields."""
    payload = RetrievalPayload(
        l2_relationships=[
            {
                "subject_id": "user:local_user",
                "predicate": "INTERESTED_IN",
                "object_id": "74f953b57f75",  # hash with no canonical name
                "confidence": 0.99,
                "status": "active",
            }
        ],
    )
    request = RetrievalQuery(query="who am I interested in")

    canonical_names = {"user:local_user": "asuka"}

    envelope = project_historical_recall(
        payload=payload,
        request=request,
        canonical_names=canonical_names,
    )

    from dataclasses import asdict
    envelope_str = str(asdict(envelope))
    assert "74f953b57f75" not in envelope_str, (
        f"raw entity hash leaked into envelope:\n{envelope_str[:500]}"
    )
    assert envelope.findings == [], (
        f"expected findings dropped due to unresolved object; got {envelope.findings}"
    )


def test_resolved_entity_id_is_rendered_with_canonical_name():
    """Counterpart: when canonical_names HAS the entity, the finding renders
    with the name (not the id)."""
    payload = RetrievalPayload(
        l2_relationships=[
            {
                "subject_id": "user:local_user",
                "predicate": "INTERESTED_IN",
                "object_id": "74f953b57f75",
                "confidence": 0.99,
                "status": "active",
            }
        ],
    )
    request = RetrievalQuery(query="who am I interested in")

    canonical_names = {
        "user:local_user": "asuka",
        "74f953b57f75": "字节跳动",
    }

    envelope = project_historical_recall(
        payload=payload,
        request=request,
        canonical_names=canonical_names,
    )

    assert len(envelope.findings) == 1
    finding = envelope.findings[0]
    assert "字节跳动" in finding["statement"]
    assert "asuka" in finding["statement"]
    assert "74f953b57f75" not in finding["statement"]


def test_unresolved_entity_ref_is_dropped_not_leaked():
    """Phase 5 follow-up: entity_refs array must NOT leak raw entity_ids
    either. When l2_entity_cards contains a row without canonical_name and
    the canonical_names map has no entry, the ref must be dropped.

    This was the original bug's chip surface — '关系 74f953b57f75' came
    from entity_refs, not findings."""
    payload = RetrievalPayload(
        l2_entity_cards=[
            {
                "entity_id": "74f953b57f75",
                "entity_type": "organization",
                # canonical_name intentionally absent
            }
        ],
    )
    request = RetrievalQuery(query="some query")
    canonical_names = {}  # nothing resolves

    envelope = project_historical_recall(
        payload=payload,
        request=request,
        canonical_names=canonical_names,
    )

    from dataclasses import asdict
    envelope_str = str(asdict(envelope))
    assert "74f953b57f75" not in envelope_str, (
        f"raw entity hash leaked via entity_refs:\n{envelope_str[:500]}"
    )
    assert envelope.entity_refs == [], (
        f"expected entity_refs dropped due to no canonical name; got {envelope.entity_refs}"
    )


def test_resolved_entity_ref_carries_canonical_name():
    """Counterpart: when canonical_names resolves the entity, the ref
    renders with the name and no raw hash."""
    payload = RetrievalPayload(
        l2_entity_cards=[
            {
                "entity_id": "74f953b57f75",
                "entity_type": "organization",
            }
        ],
    )
    request = RetrievalQuery(query="some query")
    canonical_names = {"74f953b57f75": "字节跳动"}

    envelope = project_historical_recall(
        payload=payload,
        request=request,
        canonical_names=canonical_names,
    )

    assert len(envelope.entity_refs) == 1
    ref = envelope.entity_refs[0]
    assert ref.get("canonical_name") == "字节跳动" or ref.get("name") == "字节跳动"
    # The raw id may or may not appear in non-user-facing fields, but the
    # primary display field must be the canonical name
    primary_display = ref.get("name") or ref.get("canonical_name") or ref.get("display_name") or ""
    assert "字节跳动" in primary_display, f"primary display not canonical name: {ref}"


@pytest.mark.parametrize("names", [None, {}, {"74f953b57f75": "74f953b57f75"}])
def test_missing_names_cannot_supply_raw_ids_or_cached_targets(names):
    opaque = "74f953b57f75"
    payload = RetrievalPayload(
        l2_relationships=[
            {"subject_id": opaque, "subject": opaque, "predicate": "likes", "object": "clouds"},
            {"subject": "Kai", "predicate": "likes", "object_id": opaque, "object": opaque},
        ],
        l2_assertions=[
            {"entity_id": opaque, "subject": opaque, "predicate": "uses", "content": "a clock"},
            {"subject": "Kai", "predicate": "uses", "target_entity_id": opaque,
             "target_entity_name": "retired label", "content": "a pen"},
        ],
        l2_entity_cards=[{"entity_id": opaque, "name": opaque}],
    )
    result = project_historical_recall(
        payload=payload, request=RetrievalQuery(query="What do I like?"), canonical_names=names,
    )
    assert not result.findings and not result.entity_refs
    assert payload.trace["dropped_unresolved_entity_count"] == 4


@pytest.mark.parametrize("names", [None, {}])
def test_readable_subjects_survive_without_a_catalog(names):
    payload = RetrievalPayload(
        l2_relationships=[{"subject_id": "person:kai", "predicate": "likes", "object_id": "topic:gardens"}],
        l2_entity_cards=[{"entity_id": "person:kai", "canonical_name": "Kai"}],
    )
    result = project_historical_recall(
        payload=payload, request=RetrievalQuery(query="Garden"), canonical_names=names,
    )
    assert result.findings[0]["statement"] == "kai likes gardens"
    assert result.entity_refs[0]["canonical_name"] == "Kai"


def test_plugin_entity_refs_obey_the_same_resolution_contract():
    refs = build_entity_refs(RetrievalPayload(), canonical_names={}, plugin_entity_refs=[
        {"entity_id": "74f953b57f75", "label": "74f953b57f75"},
        {"entity_id": "person:kai", "label": "Kai", "unrelated": "private"},
        {"entity_id": "person:74f953b57f75", "name": "74f953b57f75"},
    ])
    assert refs == [
        {"entity_type": "person", "entity_id": "person:kai", "canonical_name": "Kai"},
        {"entity_type": "person", "entity_id": "person:74f953b57f75", "canonical_name": "(未命名 person)"},
    ]


def test_current_names_win_for_card_relationship_plugin_and_assertion():
    names = {"user:k": "Kai", "topic:tea": "Tea"}
    payload = RetrievalPayload(
        l2_relationships=[{
            "subject_id": "user:k", "subject": "old person", "predicate": "likes",
            "object_id": "topic:tea", "object": "old object",
        }],
        l2_assertions=[{
            "entity_id": "user:k", "subject": "old person", "predicate": "tries", "target_entity_id": "topic:tea",
            "target_entity_name": "old object",
        }],
        l2_entity_cards=[{"entity_id": "user:k", "canonical_name": "old person"}],
    )
    recall = project_historical_recall(
        payload=payload, request=RetrievalQuery(query="Tea"), canonical_names=names,
    )
    assert {row["statement"] for row in recall.findings} == {"Kai likes Tea", "Kai tries: Tea"}
    assert recall.entity_refs[0]["canonical_name"] == "Kai"
    refs = build_entity_refs(
        payload, canonical_names=names, plugin_entity_refs=[{"entity_id": "topic:tea", "name": "old object"}],
    )
    assert [row["canonical_name"] for row in refs] == ["Kai", "Tea"]


def test_relationship_semantics_survive_spaces_and_names_with_punctuation():
    names = {"user:k": "Kai Le", "topic:ai": "Course: Safe AI", "topic:food": "Food"}
    payload = RetrievalPayload(l2_relationships=[
        {"subject_id": "user:k", "predicate": "USES", "object_id": "topic:food", "confidence": 0.85},
        {"subject_id": "user:k", "predicate": "INTERESTED_IN", "object_id": "topic:ai",
         "object": "Earlier name", "confidence": 0.7, "_fusion_score": 0.93},
    ])
    result = project_historical_recall(
        payload=payload, request=RetrievalQuery(query="我的兴趣", user_id="k"), canonical_names=names,
    )
    assert result.findings[0]["statement"] == "Kai Le INTERESTED_IN Course: Safe AI"
    assert result.findings[0]["topic"] == "Course: Safe…"
    assert result.summary == "你对Course: Safe AI感兴趣。"


def test_third_party_relationship_is_never_summarized_as_an_owner_preference():
    payload = RetrievalPayload(l2_relationships=[
        {"subject_id": "person:k", "predicate": "LIKES", "object": "tea"},
    ])
    result = project_historical_recall(
        payload=payload, request=RetrievalQuery(query="Who likes tea?", user_id="k"), canonical_names={"person:k": "Kai"},
    )
    assert result.summary == "Kai LIKES tea"


def test_two_subjects_with_the_same_display_name_do_not_share_a_summary():
    payload = RetrievalPayload(l2_relationships=[
        {"subject_id": "user:k", "predicate": "LIKES", "object": "tea", "confidence": 0.9},
        {"subject_id": "person:k", "predicate": "LIKES", "object": "coffee", "confidence": 0.8},
    ])
    result = project_historical_recall(
        payload=payload, request=RetrievalQuery(query="What do I like?", user_id="k"),
        canonical_names={"user:k": "Kai", "person:k": "Kai"},
    )
    assert result.summary == "你喜欢tea。"


@pytest.mark.parametrize(
    "fields,catalog,expected",
    [
        ({"object": "humid"}, {}, "humid"),
        ({"object": "weather_state:humid"}, {}, "weather_state:humid"),
        ({"object_id": "weather_state:humid"}, {"weather_state:humid": "湿润的清晨"}, "湿润的清晨"),
        ({"object_id": "topic:music"}, {"topic:music": "音乐题材"}, "音乐题材"),
    ],
)
def test_object_labels_are_never_reparsed_as_typed_identifiers(fields, catalog, expected):
    result = project_historical_recall(
        payload=RetrievalPayload(l2_relationships=[{"subject_id": "user:k", "predicate": "LIKES", **fields}]),
        request=RetrievalQuery(query="我的偏好", user_id="k"), canonical_names=catalog,
    )
    assert result.summary == f"你喜欢{expected}。"


def test_assertion_topic_preserves_colons_in_literal_values():
    result = project_historical_recall(
        payload=RetrievalPayload(l2_assertions=[
            {"subject": "Kai", "predicate": "tries", "content": "Recipe: Tea"},
        ]),
        request=RetrievalQuery(query="Show the recipe"),
    )
    assert result.findings[0]["topic"] == "Recipe: Tea"
