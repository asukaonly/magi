"""Keep one bounded historical read independent of ongoing source permissions."""

from __future__ import annotations

import hashlib
from datetime import date, datetime, time, timedelta
from pathlib import Path, PurePath, PurePosixPath, PureWindowsPath
from typing import Any
from zoneinfo import ZoneInfo

from magi_plugin_sdk.runtime import SourceChange, SourceChangeBatch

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


def _selection(settings: dict[str, Any], field: str) -> set[str]:
    values = settings.get(field)
    if not isinstance(values, list) or not values or not all(isinstance(v, str) and v.strip() for v in values):
        raise PermissionError("Select at least one source location before collecting")
    return set(values)


def _collector_repository(value: Any) -> PurePath:
    """Compare the collector's canonical names without resolving paths on the center."""
    if isinstance(value, str) and "\x00" not in value:
        path = PurePosixPath(value) if value.startswith("/") else PureWindowsPath(value)
        if path.is_absolute() and ".." not in path.parts:
            return path
    raise PermissionError("Collector must identify an absolute repository path")


def check_source_scope(
    source_type: str, settings: dict[str, Any], changes: list[SourceChange], *, bounded: bool = False,
    paired_collector: bool = False,
) -> None:
    """Match incoming identities to the connection, before queueing or recovery."""
    locations: set[Path] = set()
    calendars: set[str] = set()
    if source_type == "calendar":
        calendars = _selection(settings, "selected_calendar_ids")
    remote_repos: set[PurePath] = set()
    if source_type == "git_activity" and paired_collector:
        # A paired collector may own the only repository selection. Any
        # explicit center selection is an additional restriction.
        if settings.get("repos", []) != []:
            remote_repos = {_collector_repository(repo) for repo in _selection(settings, "repos")}
    elif source_type in {"git_activity", "photo_library_directory"}:
        field = "repos" if source_type == "git_activity" else "source_paths"
        locations = {Path(value).expanduser().resolve() for value in _selection(settings, field)}
    for change in changes:
        if change.operation == "delete":
            continue
        item = change.payload
        authorized = True
        if source_type == "calendar":
            authorized = item.get("calendar_id") in calendars
        elif source_type == "git_activity" and paired_collector:
            repo = _collector_repository(item.get("repo_path"))
            authorized = not remote_repos or repo in remote_repos
        elif source_type == "git_activity":
            path = item.get("repo_path")
            authorized = isinstance(path, str) and Path(path).is_absolute() and Path(path).resolve() in locations
        elif source_type == "chrome_history":
            profile = settings.get("profile") or "Default"
            authorized = item.get("profile") == profile
            if root := settings.get("source_path"):
                expected = hashlib.sha256(f"{root}:{profile}".encode()).hexdigest()
                authorized = authorized and item.get("profile_key") == expected
        elif source_type in {"photo_library_directory", "photo_library_apple_photos"}:
            paths = item.get("member_paths")
            authorized = isinstance(paths, list) and len(paths) == 1 and isinstance(paths[0], str)
            if authorized and locations:
                path = Path(paths[0])
                authorized = path.is_absolute() and bool(locations.intersection(path.resolve().parents))
            if authorized:
                authorized = all(
                    isinstance(photo, dict) and photo.get("path") == paths[0]
                    for photo in item.get("representative_photos", [])
                )
            if bounded:
                authorized = authorized and item.get("capture_time_source") in {"exif", "apple_photos"}
                authorized = authorized and change.occurred_at == item.get("first_capture_ts") == item.get("last_capture_ts")
        if not authorized:
            raise PermissionError("Source returned evidence outside the selected connection scope")
