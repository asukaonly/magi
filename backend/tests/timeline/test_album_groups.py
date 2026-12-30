"""Group evidence before ranking, with a fail-closed boundary for passive subjects."""

from dataclasses import asdict

import pytest

from _shared.album_sources import ZONE, instant, page, song
from magi.timeline.album.groups import group_observations
from magi.timeline.album.observations import music_source, observation
from magi.timeline.passive import is_browser


def project(record, **changes):
    row = dict(record.to_dict(), correction_status="uncorrected")
    return observation({**row, **changes}, ZONE, web=True)


def grouped(*items):
    return group_observations([p for row in items if (p := project(row))])


def test_single_declared_facet_cannot_escape_the_aggregate_only_policy():
    row = {"source": "thirdparty", "metadata_json": {"source_facets": {"name": "browser.url"}}}
    assert is_browser(row)
    assert music_source(
        {"source": "thirdparty", "metadata_json": {"source_facets": {"name": "music.track_id"}}}
    )
    assert music_source({"source": "apple_music", "metadata_json": "unparseable"})


def test_two_repeats_and_one_shot_radio_do_not_compete_for_space():
    a = song("a", instant(7), "Tide")
    b = song("b", instant(7, 11), "Reef")
    c = song("c", instant(7, 12), "Tide")
    d = song("d", instant(8, 9), "Reef")
    fm = [
        song("r" + str(i), instant(i), f"Signal {i}", artist="FM", origin="userfm")
        for i in range(1, 16)
    ]
    [item] = grouped(d, c, a, b, a, *fm)
    assert item.title == "Harbor" and (item.cue.count, item.cue.days, item.cue.distinct) == (
        4,
        2,
        2,
    )
    assert item.cue.members == ("a", "b", "c", "d")
    assert [(r.relation, r.first.event_id, r.last.event_id) for r in item.cue.links][:2] == [
        ("return", "b", "d"),
        ("return", "a", "c"),
    ]
    assert grouped(a) == grouped(*fm) == []
    assert not grouped(a, song("b", instant(8), "Tide", connection="two"))
    assert not grouped(a, song("b", instant(8), "Tide", blocked=True))
    assert not grouped(a, song("b", instant(7) + 50, "Tide"))
    assert not project(a, correction_status="later_corrected")
    assert not project(a, author_type="assistant")
    assert not project(a, deleted_at=1)


def test_exploration_and_explicit_genre_never_double_count_artists():
    exploration = [song(str(i), instant(7, i), f"Track {i}", genre="Folk") for i in range(3)]
    more = [
        song("m" + str(i), instant(i), f"Wave {i}", artist=f"Artist {i}", genre="Folk")
        for i in range(1, 4)
    ]
    groups = grouped(*exploration, *more)
    assert sorted((g.cue.kind, g.cue.count) for g in groups) == [("genre", 3), ("music", 3)]
    assert len(set.union(*(set(g.cue.members) for g in groups))) == 6
    assert not grouped(*more[:2])
    assert not grouped(
        *(song(str(i), instant(7, i), f"Track {i}", origin="playlist") for i in range(4))
    )


def test_browser_uses_only_structural_facts_within_one_profile():
    older = page("a", instant(8), "owner/map/releases/tag/v1.0.0")
    newer = page("b", instant(9), "owner/map/releases/tag/v1.0.1")
    [item] = grouped(newer, older)
    assert item.title == "map" and item.cue.kind == "project"
    [link] = item.cue.links
    assert (link.relation, link.first.label, link.last.label) == ("change", "v1.0.0", "v1.0.1")
    assert not any(x in str(asdict(item)) for x in ("Private page heading", "owner/", "https:"))
    assert not grouped(
        older, page("b", instant(9), "owner/map/releases/tag/v1.0.1", profile="else")
    )
    assert not grouped(older, page("b", instant(9), "other/map/releases/tag/v1.0.1"))
    assert (
        observation(dict(older.to_dict(), correction_status="uncorrected"), ZONE, web=False) is None
    )
    docs = [
        page(str(i), instant(i), f"library/page-{i}", host="docs.python.org") for i in range(1, 4)
    ]
    [guide] = grouped(*docs)
    assert guide.title == "Python" and guide.cue.kind == "reading"
    assert guide.cue.links[0].first.label == ""


@pytest.mark.parametrize(
    "host,path,edits",
    [
        ("arbitrary.example", "a/b", {}),
        ("github.com.evil.test", "a/b", {}),
        ("name@github.com", "a/b", {}),
        ("github.com", "a/b?search=abc", {}),
        ("github.com", "a/b/settings", {}),
        ("github.com", "a/b", {"labeled": True}),
        ("github.com", "a/b", {"title": "NSFW"}),
        ("github.com", "a/b", {"profile": ""}),
        ("github.com", "a/b", {"connection": ""}),
    ],
)
def test_no_untrusted_browser_label_or_origin(host, path, edits):
    assert project(page("a", instant(8), path, host=host, **edits)) is None
