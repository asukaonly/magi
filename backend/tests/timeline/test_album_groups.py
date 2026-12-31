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


@pytest.mark.parametrize("origin", ["playlist", "myCreatePlaylist", "playlistHandoff"])
def test_playlists_cannot_make_a_return_or_a_genre_story_across_days(origin):
    queue = [song(str(i), instant(i), "Tide", origin=origin, genre="Folk") for i in (2, 4, 6)]
    assert all(project(item).queued for item in queue)
    assert not grouped(song("one", instant(1), "Tide", origin="search"), *queue)
    typed = song("typed", instant(10), "Tide", origin="search")
    typed.metadata_json["activity_snapshot"]["provenance"]["origin"] = "playlist"
    assert project(typed).origin == "playlist"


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


@pytest.mark.parametrize(
    "field,value",
    [
        ("navigation", "reload"),
        ("navigation", "redirect"),
        ("merged_visit_count", 2),
        ("transition", str(0x20000008)),
        ("transition", str(-1610612736)),
        ("transition", "bad"),
    ],
)
def test_automatic_navigation_and_merged_history_do_not_make_return_visits(field, value):
    record = page("visit", instant(2), "owner/map/issues")
    record.metadata_json["activity_snapshot"]["provenance"][field] = value
    assert project(record) is None


def test_verified_album_order_and_radio_do_not_make_listening_highlights():
    tracks = [song(f"ordered{i}", instant(10, 9 + i), f"Title {i}") for i in range(3)]
    for i, row in enumerate(tracks):
        row.metadata_json["source_facets"].append({"name": "music.album_id", "text": "17"})
        row.metadata_json["activity_snapshot"]["provenance"].update(
            album_id=17,
            track_number=i + 1,
            disc_number=1,
        )
    assert not grouped(*tracks)
    last = tracks[-1].metadata_json["activity_snapshot"]["provenance"]
    last["play_source"] = "search"
    assert len(grouped(*tracks)) == 1
    last["origin"] = "personal_fm"
    assert not grouped(*tracks)
    last["metadata_status"] = "missing"
    assert project(tracks[-1]) is None


def test_restricted_git_summaries_cannot_become_generic_model_picks():
    from magi.timeline.album.selection import candidate

    event = dict(
        song("action", instant(1), "Message").to_dict(),
        correction_status="uncorrected",
        source="git_activity",
        metadata_json={},
    )
    assert (
        candidate(
            event,
            owner=event["user_id"],
            zone=ZONE,
            include_chat=True,
            saved=True,
            experience_id="one",
        )
        is None
    )


def test_passive_web_grant_and_document_visits():
    older = page("a", instant(8), "owner/map/releases/tag/v1.0.0")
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


def test_radio_dates_cannot_turn_one_album_into_a_multi_day_story():
    a = song("a", instant(2), "Tide", origin="userfm")
    b = song("b", instant(4), "Tide", origin="userfm")
    c = song("c", instant(6), "Road")
    d = song("d", instant(6, 12), "Trip")
    assert grouped(a, b, c, d) == []
    [story] = grouped(a, b, c, d, song("e", instant(8), "Road"))
    assert story.cue.count == 5 and story.cue.radio == 2
    assert story.cue.links[0].relation == "return"
    assert story.cue.links[0].first.event_id == "c"
    assert all(
        p.event_id not in {"a", "b"} for link in story.cue.links for p in (link.first, link.last)
    )


def test_projects_offer_only_known_sections_and_a_repeated_document_can_stand_on_its_own():
    records = [
        page("a", instant(1), "studio/harbor"),
        page("b", instant(2), "studio/harbor/commit/123ab"),
        page("c", instant(3), "studio/harbor"),
    ]
    [story] = grouped(*records)
    first, alternate = story.cue.links
    assert (first.first.section, first.last.section) == ("overview", "changes")
    assert alternate.last.event_id == "c"
    assert "123ab" not in str(story)
    docs = [page(str(i), instant(i), "library/abc", host="docs.python.org") for i in range(1, 4)]
    assert not grouped(*docs[:2])
    [single] = grouped(*docs)
    assert single.cue.distinct == 1 and single.cue.links[0].last.section == "docs"


def test_shortlist_is_broader_than_the_final_family_budget():
    from magi.timeline.album.activity import as_pick
    from magi.timeline.album.selection import for_model, ranked

    songs = [
        song(f"m{i}-{d}", instant(i + d), "Track", artist=f"Artist{i}")
        for i in range(1, 6)
        for d in [0, 1]
    ]
    pages = [
        page(f"b{i}-{d}", instant(i + d), f"studio/harbor{i}/issues/{d}")
        for i in range(1, 6)
        for d in [0, 1, 2]
    ]
    picks = [as_pick(group, ZONE) for group in grouped(*songs, *pages)]
    assert len(for_model(picks)) == 10
    result = ranked(picks, limit=4)
    assert sorted(p.cue.kind for p in result) == ["music", "music", "project", "project"]
    assert len(ranked([p for p in picks if p.cue.kind == "music"], limit=4)) == 2
