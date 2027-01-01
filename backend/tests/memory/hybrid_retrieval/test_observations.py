"""A model compares observations. The host binds literals, identity and occurrence time."""

from __future__ import annotations

import time
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from magi.memory.hybrid_retrieval.grounding_filter import GroundingFilter
from magi.memory.hybrid_retrieval.models import RetrievalPayload, RetrievalQuery
from magi.memory.hybrid_retrieval.observations import bind_observations, latest_is_visible


EVENTS = [
    {"event_id": "first", "content": "Unit K: -1.25 V.", "timestamp": 100, "created_at": 500},
    {"event_id": "later", "content": "Unit K: 2.34 V.", "timestamp": 200, "created_at": 300},
    {"event_id": "unrelated", "content": "Unit W: 6 V.", "timestamp": 300},
]
READINGS = [{"idx": 2, "value": "2.34 V"}, {"idx": 1, "value": "-1.25 V"}]


def series(rows):
    return {"subject": "Unit K", "property": "voltage", "readings": rows}


def bind(rows=READINGS, events=EVENTS, cap=1000):
    return bind_observations({"series": [series(rows)], "excluded": [3]}, events, content_cap=cap)


def test_order_by_occurrence_only_within_one_reviewed_series():
    result = bind()
    assert result.latest["ref"] == "later"
    assert [e["event_id"] for e in result.events] == ["later", "first"]
    start, end = result.latest["value"]
    assert EVENTS[1]["content"][start:end] == "2.34 V"
    mixed = {"series": [series(READINGS[:1]), series(READINGS[1:])], "excluded": [3]}
    assert bind_observations(mixed, EVENTS, content_cap=1000).latest is None
    for groups in ([], [series([])]):
        result = bind_observations({"series": groups, "excluded": [1, 2, 3]}, EVENTS, content_cap=1000)
        assert not result.events and result.latest is None


@pytest.mark.parametrize("replacement", [
    {"value": "2.34 A"}, {"value": "2.3"}, {"value": "6 V"}, {"value": None},
    {"idx": 1}, {"idx": True}, {"idx": 4}, {"idx": -1}, {"idx": "2"},
])
def test_unbound_reading_invalidates_comparison_instead_of_promoting_runner_up(replacement):
    assert bind([{**READINGS[0], **replacement}, *READINGS[1:]]) is None


def test_incomplete_or_repeated_comparison_does_not_confer_recency():
    assert bind(READINGS[1:]) is None
    assert bind([*READINGS, READINGS[0]]) is None
    assert bind([READINGS[0], {**READINGS[1], "value": "1.25 V"}]) is None
    assert bind(cap=12) is None
    assert bind(events=[*EVENTS[:2], {**EVENTS[2], "content": "X" * 1001}]) is None
    assert bind(events=[EVENTS[0], {**EVENTS[1], "content": "2.34 V or 2.34 V?"}, EVENTS[2]]) is None
    assert bind(events=[EVENTS[0], {**EVENTS[1], "event_id": "first"}, EVENTS[2]]).latest is None


@pytest.mark.parametrize("change", [
    {"timestamp": 100}, {"timestamp": None}, {"timestamp": True}, {"timestamp": time.time() + 86400},
    {"timestamp": float("nan")}, {"metadata": {"time_basis": "imported"}},
    {"metadata": {"time_confidence": "low"}}, {"metadata_json": '{"time_basis":"file_mtime"}'},
])
def test_unreliable_time_or_tied_latest_is_unresolved(change):
    assert bind(events=[EVENTS[0], {**EVENTS[1], **change}, EVENTS[2]]).latest is None


def test_only_the_same_complete_visible_original_can_support_the_page():
    selection = bind()
    events = deepcopy(selection.events)
    first = {"kind": "event", "origin": "memory", "memory_ref": "later", "statement": EVENTS[1]["content"]}
    assert latest_is_visible(selection.latest, events, [first])
    for patch in ({"status": "conflicted"}, {"truncated": True}, {"statement": "2.34 V"},
                  {"origin": "source"}, {"correction_status": "later_corrected"}):
        assert not latest_is_visible(selection.latest, events, [{**first, **patch}])
    for page in ([], [first, first], [{"memory_ref": "first"}, first]):
        assert not latest_is_visible(selection.latest, events, page)
    assert not latest_is_visible(selection.latest, [*events, events[0]], [first])
    for patch in ({"timestamp": 201}, {"content": "Unit K: 2.34 V. Withdrawn."}):
        changed = {**events[0], **patch}
        assert not latest_is_visible(selection.latest, [changed], [{**first, "statement": changed["content"]}])


@pytest.mark.asyncio
@pytest.mark.parametrize("dropped", [False, True])
async def test_previously_dropped_candidates_cannot_be_assumed_irrelevant(dropped):
    payload = RetrievalPayload(l1_events=[EVENTS[0]], trace={
        "recall_shape": {"operation": "latest_observation"},
        "observation_window_incomplete": dropped,
    })
    chat = AsyncMock(return_value=(
        '{"series":[{"subject":"K","property":"V","readings":[{"idx":1,"value":"-1.25 V"}]}],"excluded":[]}'
    ))
    result = await GroundingFilter(llm_bridge=SimpleNamespace(chat=chat)).apply(
        payload, RetrievalQuery(query="Latest voltage for Unit K?"),
    )
    assert ("latest_observation" in result.trace) is not dropped
