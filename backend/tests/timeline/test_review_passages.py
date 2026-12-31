"""Validate grouping limits, chronology and data minimization independently of a live model."""

import json

import pytest

from _shared.album_sources import ZONE, instant
from magi.memory.personal_history import HistoryChanged
from magi.timeline.album.material import Fact, Original
from magi.timeline.album.passages import local_passages, problems, resolve, views
from magi.timeline.album.review_editor import project


def _original(day, kind="track", *, key="stable-id", weak=False, granted=True):
    fact = Fact(
        kind,
        "Tide",
        detail="Band" if kind == "track" else "",
        object_key=key,
        message_key="message-key",
        reply_to="parent-key",
        origin="radio" if weak else "",
        weak=weak,
    )
    return Original(
        "music" if kind == "track" else "chat",
        "source",
        "event" + str(day),
        instant(day),
        "revision",
        fact,
        granted,
    )


@pytest.mark.parametrize(
    "groups",
    [
        [[True]],
        [[0]],
        [[-1]],
        [[2.0]],
        [["1"]],
        [[99]],
        [[]],
        "1",
        [[1], [1]],
        [[1, 2, 3, 4, 5, 6]],
        [[i] for i in range(1, 12)],
        [1],
        [None],
    ],
)
def test_invalid_references_have_no_partial_result(groups):
    assert problems({"passages": groups}, count=12)


def test_preserve_order_and_rebind_object_numbers_only_in_model_input():
    rows = (_original(1), _original(2), _original(3, "words", key=""))
    prompt = project(rows, ZONE)
    assert "stable-id" not in prompt and "message-key" not in prompt and "parent-key" not in prompt
    one, two, three = json.loads(prompt)
    assert one[4]["object"] == two[4]["object"] == 1
    assert three == [3, "07-03 10:00", "words", "Tide"]
    passages = resolve({"passages": [[3], [2, 1]]}, rows, ZONE)
    assert passages == ((rows[2],), rows[:2])
    assert "stable-id" not in str(views(passages))
    assert "object" not in project(rows[:1], ZONE)
    with pytest.raises(HistoryChanged):
        project((_original(1, granted=False),), ZONE)
    with pytest.raises(ValueError):
        resolve({"passages": [[3]], "text": "invented"}, rows, ZONE)


def test_grouped_web_heading_keeps_its_caveat_without_a_visit_count_or_link():
    row = Original(
        "browser",
        "chrome_history",
        "event",
        instant(3),
        "v1",
        Fact("title", "Market stalls", origin="grouped"),
        True,
    )
    assert json.loads(project((row,), ZONE)) == [
        [1, "07-03 10:00", "title", "Market stalls", {"grouped": True}]
    ]
    assert views(((row,),))[0][0]["origin"] == "grouped"


def test_music_needs_independent_returns_and_owner_words_can_stand_alone():
    rows = (_original(1), _original(1), _original(3, weak=True), _original(4, "words", key=""))
    assert resolve({"passages": [[1, 2], [3], [4]]}, rows, ZONE) == ((rows[-1],),)
    assert local_passages(rows, ZONE) == ((rows[-1],),)
    more = tuple(_original(day) for day in range(1, 15))
    (group,) = local_passages(more, ZONE)
    assert len(group) == 5 and group[0] == more[0] and group[-1] == more[-1]
