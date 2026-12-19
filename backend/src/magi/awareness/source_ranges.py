"""Keep one bounded historical read independent of ongoing source permissions."""

from __future__ import annotations

import copy
import hashlib
import json
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from pathlib import Path, PurePath, PurePosixPath, PureWindowsPath
from typing import Any
from zoneinfo import ZoneInfo

from magi_plugin_sdk.runtime import SourceChange, SourceChangeBatch

from ..utils.calendar_timezone import local_calendar_timezone_id

_DAYS = {"last_7_days": 7, "last_30_days": 30}
_BROWSER = "browser_history"


class MissingObservationTimeError(ValueError):
    """A timed source returned an upsert without its required event time."""


def collection_scope(source_type: str, metadata: dict[str, Any], *, pushed: bool = False) -> str:
    """Select the host policy from the registered contribution, never from its payload."""
    if metadata.get("capability_id") == _BROWSER:
        if pushed:
            raise PermissionError("Browser visits require a scoped pull")
        return _BROWSER
    return source_type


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
            if change.payload or change.resources:
                raise ValueError("Source deletions cannot contain payloads or resources")
            continue
        item = change.payload
        if source_type in _TIMED_SOURCES and change.occurred_at is None:
            raise MissingObservationTimeError("Source omitted the observation time (SourceChange.occurred_at).")
        if source_type == _BROWSER:
            url = item.get("url")
            if not isinstance(url, str) or not url.strip():
                raise ValueError("Source omitted the visited URL. Privacy rules cannot be verified.")
        authorized = True
        if source_type == "calendar":
            calendar_id = item.get("calendar_id")
            authorized = isinstance(calendar_id, str) and calendar_id in calendars
        elif source_type == "git_activity" and paired_collector:
            repo = _collector_repository(item.get("repo_path"))
            authorized = not remote_repos or repo in remote_repos
        elif source_type == "git_activity":
            path = item.get("repo_path")
            authorized = isinstance(path, str) and Path(path).is_absolute() and Path(path).resolve() in locations
        elif source_type == _BROWSER:
            profile = item.get("profile")
            timestamp = item.get("visit_time")
            authorized = (
                isinstance(profile, str) and bool(profile.strip())
                and (not settings.get("profile") or profile == settings["profile"])
                and type(timestamp) in (int, float) and timestamp == change.occurred_at
            )
            if root := settings.get("source_path"):
                expected = hashlib.sha256(f"{root}:{profile}".encode()).hexdigest()
                authorized = authorized and item.get("profile_key") == expected
        elif source_type in {"photo_library_directory", "photo_library_apple_photos"}:
            paths = item.get("member_paths")
            photos = item.get("representative_photos", [])
            if not isinstance(paths, list) or len(paths) != 1 or not isinstance(paths[0], str) or not isinstance(photos, list):
                raise PermissionError("The source did not identify one photo asset")
            member = paths[0]
            if locations:
                asset = Path(member)
                authorized = asset.is_absolute() and bool(locations.intersection(asset.resolve().parents))
            authorized = authorized and all(
                isinstance(photo, dict) and photo.get("path") == member for photo in photos
            )
            if bounded:
                authorized = authorized and item.get("capture_time_source") in {"exif", "apple_photos"}
                authorized = authorized and change.occurred_at == item.get("first_capture_ts") == item.get("last_capture_ts")
        if not authorized:
            raise PermissionError("Source returned evidence outside the selected connection scope")

_SELECTION_KEYS = {
    _BROWSER: ("source_path", "profile"),
    "netease_music": ("db_path",),
    "git_activity": ("repos",),
    "photo_library_directory": ("source_paths",),
    "photo_library_apple_photos": ("photos_library_path",),
}


_TIMED_SOURCES = frozenset(_SELECTION_KEYS) | {"calendar", "system_media"}


def live_selection(
    source_type: str, grant: dict[str, Any], confirmed_at: float,
) -> tuple[str, float | None] | None:
    """Key the live position to the selected locations and original date policy."""
    if source_type not in _SELECTION_KEYS:
        return None
    selection = {}
    for key in _SELECTION_KEYS[source_type]:
        value = grant.get(key)
        selection[key] = sorted(value) if isinstance(value, list) else value
    policy = grant.get("initial_sync_policy")
    selection["policy"] = policy
    first = None
    if policy == "from_now" and source_type == _BROWSER:
        first = confirmed_at
    elif policy == "lookback_days":
        days = max(1, int(grant["initial_sync_lookback_days"]))
        selection["days"] = days
        name = local_calendar_timezone_id()
        if not name:
            raise ValueError("A known service time zone is required for source history")
        zone = ZoneInfo(name)
        start = datetime.fromtimestamp(confirmed_at, zone).date() - timedelta(days=days - 1)
        first = datetime.combine(start, time.min, zone).timestamp()
    elif policy == "custom_range" and source_type != _BROWSER:
        selection["start"] = grant.get("initial_sync_start_date")
        selection["end"] = grant.get("initial_sync_end_date")
    elif source_type == _BROWSER and policy != "full":
        raise PermissionError("Select a browser history range before collecting")
    key = hashlib.sha256(json.dumps(selection, sort_keys=True).encode()).hexdigest()
    return key, first


@dataclass(slots=True)
class SourceSyncSettings:
    package_settings: dict[str, Any]
    allowed_edge_whitelist: list[str]
    limit: int


def extract_backfill_sync_request(payload: dict[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(payload, dict):
        return None
    request = payload.get("sync_request")
    if not isinstance(request, dict):
        return None
    if request.get("mode") != "backfill":
        return None
    return dict(request)


def apply_backfill_sync_request(
    *,
    settings: SourceSyncSettings,
    source_type: str,
    sync_request: dict[str, Any],
) -> SourceSyncSettings:
    package_settings = copy.deepcopy(settings.package_settings)
    sources_settings = package_settings.get("sources")
    if not isinstance(sources_settings, dict):
        sources_settings = {}
        package_settings["sources"] = sources_settings
    source_settings = sources_settings.get(source_type)
    if not isinstance(source_settings, dict):
        source_settings = {}
    else:
        source_settings = dict(source_settings)
    sources_settings[source_type] = source_settings

    for key in ("initial_sync_start_ts", "initial_sync_end_ts", "initial_sync_start_date", "initial_sync_end_date"):
        source_settings.pop(key, None)
    if sync_request["backfill_scope"] != "full":
        source_settings["initial_sync_start_ts"] = sync_request["start_ts"]
        source_settings["initial_sync_end_ts"] = sync_request["end_ts"]
    if sync_request.get("backfill_scope") == "custom":
        source_settings["initial_sync_policy"] = "custom_range"
        source_settings.pop("initial_sync_lookback_days", None)
        start_date = normalize_optional_date(sync_request.get("backfill_start_date"))
        end_date = normalize_optional_date(sync_request.get("backfill_end_date"))
        if start_date is not None:
            source_settings["initial_sync_start_date"] = start_date
        if end_date is not None:
            source_settings["initial_sync_end_date"] = end_date
    elif sync_request.get("backfill_scope") == "full":
        source_settings["initial_sync_policy"] = "full"
        source_settings.pop("initial_sync_lookback_days", None)
    else:
        source_settings["initial_sync_policy"] = "lookback_days"
        days = sync_request.get("backfill_days")
        if days is not None:
            source_settings["initial_sync_lookback_days"] = int(days)

    return SourceSyncSettings(
        package_settings=package_settings,
        allowed_edge_whitelist=settings.allowed_edge_whitelist,
        limit=settings.limit,
    )


def normalize_optional_date(value: object) -> str | None:
    normalized = str(value or "").strip()
    return normalized or None


def merge_sync_request_stats(
    stats: dict[str, Any] | None,
    sync_request: dict[str, Any] | None,
) -> dict[str, Any] | None:
    if sync_request is None:
        return stats
    merged = dict(stats or {})
    merged["sync_request"] = dict(sync_request)
    return merged
