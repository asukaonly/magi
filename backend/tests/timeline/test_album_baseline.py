"""Observed-day baselines never infer novelty from gaps, other accounts or radio."""

from dataclasses import replace
from datetime import datetime
from zoneinfo import ZoneInfo

from _shared.album_sources import ZONE, instant, song
from magi.timeline.album.baseline import comparable, compare_groups, history_start
from magi.timeline.album.groups import group_observations
from magi.timeline.album.observations import observation


def rows(month, hits=3):
    result = []
    for i in range(7):
        event = song(
            f"{month}-song{i}",
            instant(1 + i * 3, month=month),
            "Tide" if i < hits else f"Other{i}",
            artist="Harbor" if i < hits else f"Another{i}",
        )
        result.append(
            observation(dict(event.to_dict(), correction_status="uncorrected"), ZONE, web=False)
        )
    return result


def test_preceding_three_calendar_months_respect_dst_and_year_boundary():
    zone = ZoneInfo("America/New_York")
    end = datetime(2025, 1, 1, tzinfo=zone)
    assert history_start(end.timestamp(), zone) == datetime(2024, 10, 1, tzinfo=zone).timestamp()
    assert history_start(instant(1), ZONE) == instant(1, 0, month=4)


def test_share_uses_days_not_counts_and_requires_coverage_each_month_in_the_same_stream():
    now = rows(7)
    groups = group_observations(now)
    [original] = groups
    assert comparable(now, groups)
    assert not comparable(now[:6], groups)
    last = rows(6, 0)
    before = rows(5, 0)
    assert compare_groups(groups, now, before) == groups
    assert compare_groups(groups, now[:6], last + before) == groups
    assert compare_groups(groups, now, last + before[:6]) == groups
    for field in [
        dict(origin="radio"),
        dict(origin="playlist"),
        dict(stream=("other", "a", "")),
        dict(stream=("netease_music", "b", "")),
    ]:
        mixed = last + [replace(r, **field) for r in before]
        assert compare_groups(groups, now, mixed) == groups
    # Repeating every observation in a single session cannot fill the date coverage gate.
    assert compare_groups(groups, now, last + [before[0]] * 100) == groups
    [rising] = compare_groups(groups, now, last + before)
    [familiar] = compare_groups(groups, now, rows(6, 3) + rows(5, 2))
    assert rising.cue.baseline == "higher" and familiar.cue.baseline == "familiar"
    assert rising.cue.strength > original.cue.strength > familiar.cue.strength
    assert rising.cue.members == original.cue.members == familiar.cue.members
    assert rising.cue.revision != original.cue.revision != familiar.cue.revision
    repeated = [replace(last[1], event_id=str(i)) for i in range(500)]
    [same] = compare_groups(groups, now, last + before + repeated)
    assert same.cue.baseline == rising.cue.baseline and same.cue.revision != rising.cue.revision


def test_returning_after_one_sparse_month_is_not_a_trend():
    now = rows(7, 2)
    groups = group_observations(now)
    [item] = compare_groups(groups, now, rows(6, 3) + rows(5, 0))
    assert item.cue.baseline is None and item.cue.strength == groups[0].cue.strength
