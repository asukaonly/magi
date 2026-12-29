"""Shared chat persistence contracts and value codecs."""

from __future__ import annotations
import json
from collections.abc import Iterable
from typing import TypeVar
from magi_plugin_sdk.storage_models.chat import ChatMessageRecord


MAX_RHYTHM_SEGMENT_COUNT = 64


_T = TypeVar("_T")


def _coordinate(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _complete_rhythm_items(
    items: Iterable[tuple[_T, str]],
    *,
    expected_count: int | None,
) -> dict[int, _T] | None:
    if expected_count is not None and (
        _coordinate(expected_count) is None or not 1 <= expected_count <= MAX_RHYTHM_SEGMENT_COUNT
    ):
        return None

    by_index: dict[int, _T] = {}
    declared_count: int | None = None
    for item, payload_json in items:
        try:
            payload = json.loads(payload_json or "{}")
            rhythm = payload["rhythm"]
            segment_count = _coordinate(rhythm["segment_count"])
            segment_index = _coordinate(rhythm["segment_index"])
        except (KeyError, TypeError, ValueError):
            return None
        if segment_count is None or segment_index is None:
            return None
        if not 1 <= segment_count <= MAX_RHYTHM_SEGMENT_COUNT:
            return None
        if declared_count is None:
            declared_count = segment_count
        elif segment_count != declared_count:
            return None
        if (
            segment_index < 0
            or segment_index >= segment_count
            or segment_index in by_index
        ):
            return None
        by_index[segment_index] = item

    if declared_count is None or len(by_index) != declared_count:
        return None
    if expected_count is not None and declared_count != expected_count:
        return None
    return by_index


def complete_rhythm_payloads(
    payload_jsons: Iterable[str],
    *,
    expected_count: int | None = None,
) -> bool:
    """Return whether final visible segment payloads form one complete rhythm."""

    return (
        _complete_rhythm_items(
            enumerate(payload_jsons),
            expected_count=expected_count,
        )
        is not None
    )


def complete_visible_rhythm_segments(
    messages: Iterable[ChatMessageRecord],
    *,
    turn_id: str,
    expected_count: int | None = None,
) -> list[ChatMessageRecord] | None:
    """Return ordered segments only when one visible rhythm is complete."""

    normalized_turn_id = str(turn_id or "").strip()
    if not normalized_turn_id:
        return None
    segments = [
        message
        for message in messages
        if message.turn_id == normalized_turn_id
        and message.role == "assistant"
        and message.message_kind == "assistant_rhythm_segment"
        and message.is_visible
        and message.is_final
        and message.replaced_by_message_id is None
    ]
    if not segments or len({(message.user_id, message.session_id) for message in segments}) != 1:
        return None
    identities = {message.message_id.strip() for message in segments}
    if "" in identities or len(identities) != len(segments):
        return None

    by_index = _complete_rhythm_items(
        (
            (segment, segment.payload_json)
            for segment in segments
        ),
        expected_count=expected_count,
    )
    if by_index is None:
        return None
    return [by_index[index] for index in range(len(by_index))]
