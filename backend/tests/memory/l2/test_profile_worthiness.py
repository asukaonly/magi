"""Graph profile admission is a decision about a specific source object."""

import pytest

from magi.memory.l2.assertions.derived_rules import _load_edge_evidence_stats
from magi.memory.l2.assertions.profile_worthiness import profile_evidence_reason
from magi.memory.l2.entities.identity import entity_hint_id


@pytest.mark.parametrize(("metadata", "reason"), [
    ({"object_role": "navigation"}, "non_profile_object_role"),
    ({"object_role": "task_instruction"}, "non_profile_object_role"),
    ({"page_kind": "search"}, "non_content_page"),
    ({"object_role": "page_title"}, "non_profile_object_role"),
    ({"profile_eligible": False}, "source_excludes_profile"),
    ({"page_kind": "feed", "structured_entity_hints": [
        {"resolved_entity_id": "topic:test", "semantic_role": "topic"},
    ]}, None),
    ({"structured_entity_hints": [
        {"resolved_entity_id": "topic:test", "semantic_role": "work", "object_role": "ui_label"},
    ]}, "non_profile_object_role"),
])
def test_source_semantics_control_profile_admission(metadata, reason):
    assert profile_evidence_reason({"metadata_json": metadata}, object_id="topic:test") == reason


def test_homonyms_cannot_share_a_role_or_veto():
    source = {"source": "browser", "event_id": "visit"}
    topic = {"mention_text": "动态", "entity_type": "media", "semantic_role": "work"}
    other = {**topic, "profile_eligible": False, "source_entity_key": "different"}
    event = {**source, "metadata_json": {"page_kind": "feed", "structured_entity_hints": [other, topic]}}
    assert profile_evidence_reason(event, object_id=entity_hint_id(topic, **source, source_ordinal=1)) is None
    assert profile_evidence_reason(event, object_id=entity_hint_id(other, **source)) == "source_excludes_profile"
    assert profile_evidence_reason(event, object_id="media:unrelated") == "non_content_page"


@pytest.mark.asyncio
async def test_repeated_navigation_events_do_not_meet_profile_threshold():
    class Source:
        async def get_evidence_records(self, ids):
            return {identity: {"timestamp": 1000 + index * 86400, "metadata_json": {"page_kind": "feed"}}
                    for index, identity in enumerate(ids)}

    stats = await _load_edge_evidence_stats(
        edges=[{"triple_id": "edge", "object_id": "media:feed", "observation_count": 99,
                "evidence_event_ids": ["a", "b", "c"]}],
        l1_store=Source(), now=200000,
    )
    assert stats["edge"].evidence_count == 0
