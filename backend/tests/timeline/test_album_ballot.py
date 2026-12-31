"""Temporary identifiers and bounded, non-generative album synthesis."""

from dataclasses import replace
import json

from _shared.album_sources import ZONE, instant, song
from magi.timeline.album.activity import as_pick
from magi.timeline.album.ballot import _BYTE_BUDGET, ballot, reconcile, rounds, shortlist
from magi.timeline.album.groups import group_observations
from magi.timeline.album.observations import observation


def pick(i):
    rows = [
        song(f"evt-{i}-{j}", instant(d), name + str(i), artist=f"Artist {i}")
        for j, (d, name) in enumerate([(1, "Wave"), (4, "Beach"), (6, "Wave"), (7, "Tide")])
    ]
    observations = [
        observation(dict(r.to_dict(), correction_status="uncorrected"), ZONE, web=False)
        for r in rows
    ]
    [group] = group_observations(observations)
    return as_pick(group, ZONE)


def test_bounded_preview_keeps_whole_cards_in_both_orders():
    items = [pick(i) for i in range(90)]
    permitted = shortlist(items, ZONE)
    assert 3 < len(permitted) < 80
    forward = ballot(permitted, ZONE, reverse=False)
    backward = ballot(permitted, ZONE, reverse=True)
    for view in (forward, backward):
        assert len(view.payload.encode()) <= _BYTE_BUDGET and "evt-" not in view.payload
        rows = json.loads(view.payload)
        assert len(rows) == len(permitted)
        assert all(len(row["alternatives"]) == 1 for row in rows)
        assert {p.evidence for p in view.refs.values()} == {p.evidence for p in permitted}
        assert len(view.refs) == 2 * len(permitted)
    assert all(forward.refs[k].evidence != backward.refs[k].evidence for k in forward.refs)


def test_pair_votes_are_grounded_and_duplicate_subjects_collapse():
    one, two = pick(1), pick(2)
    group = replace(one, cue=replace(one.cue, baseline="higher"))
    first = ballot([group, two], ZONE, reverse=False)
    last = ballot([group, two], ZONE, reverse=True)
    assert json.loads(first.payload)[0]["frequency"] == "higher"
    assert json.loads(first.payload)[0]["first"]["at"] == "07-01 10:00"
    assert rounds([one]) == rounds([group, two]) == 2
    a, b, c = first.refs["R1"], first.refs["R1b"], last.refs["R2"]
    assert a.cue.links[0].relation == "return" and b.cue.links[0].relation == "span"
    assert reconcile([group, two], [[a], []]) == []
    assert reconcile([group, two], [[a, b], [c]]) == [a]
    assert reconcile([group, two], [[b], [c]]) == [b]
    assert not reconcile([group, two], [[a], [last.refs["R1"]]])
    assert rounds([a]) == 1


def test_alternative_focus_reanchors_day_to_the_supporting_original():
    row = pick(1)
    link = row.cue.links[0]
    pair = replace(link, first=replace(link.first, event_id="different", timestamp=instant(5)))
    row = replace(
        row,
        cue=replace(row.cue, links=(*row.cue.links, pair), members=(*row.cue.members, "different")),
    )
    refs = ballot([row], ZONE, reverse=False).refs
    assert refs["R1c"].event_id == "different" and refs["R1c"].day.day == 5
    assert refs["R1c"].cue.members == row.cue.members
