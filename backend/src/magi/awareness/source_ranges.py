"""Keep one bounded historical read independent of ongoing source permissions."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from magi_plugin_sdk.runtime import SourceChangeBatch

from ..utils.calendar_timezone import local_calendar_timezone_id

_DAYS = {"last_7_days": 7, "last_30_days": 30}


def freeze_backfill(
    request: dict[str, Any], *, revision: int, confirmed_at: float, timezone_id: str | None = None,
) -> dict[str, Any]:
    """Resolve natural days once, retaining the same seconds through all retries."""
    scope = request["backfill_scope"]
    frozen = {**request, "connection_revision": revision}
    if scope == "full":
        return frozen
    name = timezone_id or local_calendar_timezone_id()
    if not name:
        raise ValueError("A known service time zone is required for dated source history")
    zone = ZoneInfo(name)
    if scope == "custom":
        start = date.fromisoformat(request["backfill_start_date"])
        last = date.fromisoformat(request["backfill_end_date"])
        if start > last or last == date.max:
            raise ValueError("Invalid source history interval")
        end_ts = datetime.combine(last + timedelta(days=1), time.min, zone).timestamp()
    else:
        days = _DAYS[scope]
        frozen["backfill_days"] = days
        start = datetime.fromtimestamp(confirmed_at, zone).date() - timedelta(days=days - 1)
        end_ts = confirmed_at
    return {
        **frozen, "timezone": name,
        "start_ts": datetime.combine(start, time.min, zone).timestamp(), "end_ts": end_ts,
    }


def check_backfill(batch: SourceChangeBatch, request: dict[str, Any], source_type: str) -> None:
    """Reject a nonconforming page before journaling any of its contents."""
    if request["backfill_scope"] == "full":
        return
    start, end = request["start_ts"], request["end_ts"]
    for change in batch.changes:
        when = change.occurred_at
        if when is not None and start <= when < end:
            continue
        if source_type == "calendar" and when is not None and when < start:
            until = change.payload.get("end_time")
            if isinstance(until, (float, int)) and until > start:
                continue
        raise PermissionError("Source returned an unverified time or a record outside the authorized interval")
