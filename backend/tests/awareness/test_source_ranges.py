"""Range enforcement at authorization and journal admission."""

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from magi_plugin_sdk.runtime import SourceChange, SourceChangeBatch
from magi_plugin_sdk.sources import declared_backfill_scopes

from magi.awareness.source_ranges import check_backfill, freeze_backfill


def test_backfill_uses_confirmed_day_not_last_observation():
    zone = ZoneInfo("Asia/Shanghai")
    at = datetime(2026, 12, 12, 14, tzinfo=zone).timestamp()
    plan = freeze_backfill({"backfill_scope": "last_7_days", "backfill_days": 365},
                           confirmed_at=at, revision=7, timezone_id=zone.key)
    assert plan["start_ts"] == datetime(2026, 12, 6, tzinfo=zone).timestamp()
    assert plan["end_ts"] == at
    assert plan["backfill_days"] == 7
    for when in (None, at - 68 * 86400, at):
        change = SourceChange(object_id="sample", version="v1", occurred_at=when)
        with pytest.raises(PermissionError):
            check_backfill(SourceChangeBatch(changes=[change]), plan, "chrome_history")
    assert declared_backfill_scopes({}) == ()
    assert declared_backfill_scopes({"backfill_scopes": ["custom", "other", "custom"]}) == ("custom",)


def test_custom_history_uses_local_calendar_boundaries_and_overlap():
    request = {"backfill_scope": "custom", "backfill_start_date": "2026-03-08", "backfill_end_date": "2026-03-08"}
    plan = freeze_backfill(request, confirmed_at=100, revision=2, timezone_id="America/New_York")
    assert plan["end_ts"] - plan["start_ts"] == 23 * 3600
    start = plan["start_ts"]
    item = SourceChange(object_id="r", version="v1", occurred_at=start - 1, payload={"end_time": start + 60})
    batch = SourceChangeBatch(changes=[item])
    check_backfill(batch, plan, "calendar")
    with pytest.raises(PermissionError):
        check_backfill(batch, plan, "notes")
    check_backfill(SourceChangeBatch(changes=[item.model_copy(update={"occurred_at": start})]), plan, "notes")


@pytest.mark.parametrize(("source_type", "settings", "selected", "other"), [
    ("calendar", {"selected_calendar_ids": ["work"]}, {"calendar_id": "work"}, {"calendar_id": "home"}),
    ("chrome_history", {"profile": "work"}, {"profile": "work"}, {"profile": "home"}),
    ("git_activity", {"repos": ["/work"]}, {"repo_path": "/work"}, {"repo_path": "/work/subrepo"}),
    ("photo_library_directory", {"source_paths": ["/work"]},
        {"member_paths": ["/work/image.jpg"]}, {"member_paths": ["/work/../home/image.jpg"]}),
])
def test_selection_rejects_unverified_or_outside_identities(source_type, settings, selected, other):
    from magi.awareness.source_ranges import check_source_scope

    change = SourceChange(object_id="x", version="1", payload=selected)
    check_source_scope(source_type, settings, [change])
    for bad in [{}, other]:
        with pytest.raises(PermissionError):
            check_source_scope(source_type, settings, [change, change.model_copy(update={"payload": bad})])


def test_browser_root_and_photo_representatives_are_bound_to_the_grant():
    from magi.awareness.source_ranges import check_source_scope

    with pytest.raises(PermissionError):
        check_source_scope("calendar", {"selected_calendar_ids": []}, [])
    with pytest.raises(PermissionError):
        check_source_scope("chrome_history", {"source_path": "/one"}, [
            SourceChange(object_id="x", version="1", payload={"profile": "Default", "profile_key": "another"}),
        ])
    change = SourceChange(object_id="x", version="1", occurred_at=10, payload={
        "member_paths": ["/work/image.jpg"], "first_capture_ts": 10, "last_capture_ts": 10,
        "capture_time_source": "exif", "representative_photos": [{"path": "/work/image.jpg"}],
    })
    settings = {"source_paths": ["/work"]}
    check_source_scope("photo_library_directory", settings, [change], bounded=True)
    for bad in [{"last_capture_ts": 20}, {"capture_time_source": "modified"},
                {"representative_photos": [{"path": "/personal/image.jpg"}]}]:
        with pytest.raises(PermissionError):
            check_source_scope("photo_library_directory", settings, [
                change.model_copy(update={"payload": {**change.payload, **bad}}),
            ], bounded=True)
