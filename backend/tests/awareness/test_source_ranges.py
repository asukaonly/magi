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
