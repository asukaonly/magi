"""Enforce the same segment identity and metadata for reads and live delivery."""

import json
from dataclasses import replace

import pytest

from magi_plugin_sdk.storage_models.chat import ChatMessageRecord
from magi_plugin_sdk.storage_models.chat_rhythm import complete_rhythm_payloads, complete_visible_rhythm_segments


def _part(index: int) -> ChatMessageRecord:
    return ChatMessageRecord(
        message_id=f"message-{index}", session_id="chat", turn_id="turn", user_id="user",
        role="assistant", message_kind="assistant_rhythm_segment", content_text="Part",
        payload_json=json.dumps({"rhythm": {"segment_index": index, "segment_count": 2}}),
        is_visible=True, is_final=True, created_at_ms=1, sequence_no=index,
        replaced_by_message_id=None, replaces_message_id=None,
    )


def test_distinct_unordered_segments_form_one_complete_reply() -> None:
    first, last = _part(0), _part(1)
    assert complete_visible_rhythm_segments([last, first], turn_id="turn") == [first, last]


@pytest.mark.parametrize("last", [
    replace(_part(1), user_id="other"), replace(_part(1), session_id="elsewhere"),
    replace(_part(1), message_id="message-0"), replace(_part(1), message_id=" "),
    replace(_part(1), replaced_by_message_id="new-message"),
])
def test_segments_must_be_distinct_current_messages_of_one_owner(last: ChatMessageRecord) -> None:
    assert complete_visible_rhythm_segments([_part(0), last], turn_id="turn") is None


@pytest.mark.parametrize(("index", "count"), [("0", 1), ("+0", "1"), (0, "1"), (False, 1), (0, True)])
def test_segment_coordinates_are_protocol_integers(index: object, count: object) -> None:
    data = json.dumps({"rhythm": {"segment_index": index, "segment_count": count}})
    assert not complete_rhythm_payloads([data])
    assert complete_visible_rhythm_segments([replace(_part(0), payload_json=data)], turn_id="turn") is None
