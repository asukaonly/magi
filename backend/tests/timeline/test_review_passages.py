"""Validate grouping limits, chronology and data minimization independently of a live model."""

from dataclasses import replace
import json

import pytest

from _shared.album_sources import ZONE, instant, song
from magi.identity import CANONICAL_LOCAL_USER
from magi.memory.personal_history import HistoryChanged
from magi.timeline.album.material import Fact, Original
from magi.timeline.album.material_facts import material_fact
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


def test_music_matches_verified_artist_ids_only_within_one_connection():
    def make(day, title, artist_id="173", **kwargs):
        item = song(f"row-{day}", instant(day), title, artist="Harbor", **kwargs)
        facets = item.metadata_json["source_facets"]
        facets[:] = [facet for facet in facets if facet["name"] != "music.artist_id"]
        if artist_id:
            facets.append({"name": "music.artist_id", "text": artist_id})
        raw = dict(item.to_dict(), correction_status="uncorrected")
        fact = material_fact(raw, "music", ZONE, CANONICAL_LOCAL_USER)
        assert fact
        return replace(_original(day), fact=fact)

    a, b = make(1, "Tide"), make(3, "Coral")
    assert a.fact.artist_key == b.fact.artist_key and a.fact.artist_key
    assert a.fact.artist_key not in project((a, b), ZONE) + str(views(((a, b),)))
    assert (
        local_passages((a, b), ZONE) == resolve({"passages": [[2, 1]]}, (a, b), ZONE) == ((a, b),)
    )
    for other in (
        make(3, "Coral", "174"),
        make(3, "Coral", ""),
        make(3, "Tide", connection="guest"),
        make(3, "Tide", origin="myCreatePlaylist"),
        make(3, "Tide", origin="userfm"),
    ):
        assert not local_passages((a, other), ZONE)
        assert not resolve({"passages": [[1, 2]]}, (a, other), ZONE)
    repeat, last = make(4, "Tide"), make(5, "Salt")
    assert local_passages((a, b, repeat, last), ZONE) == ((a, repeat), (b, last))


def test_a_midnight_crossing_alone_does_not_make_two_independent_music_dates():
    first = replace(_original(1), timestamp=instant(2, 0) - 60)
    second = replace(_original(2), timestamp=instant(2, 0) + 60)
    assert not local_passages((first, second), ZONE)
    assert not resolve({"passages": [[1, 2]]}, (first, second), ZONE)
