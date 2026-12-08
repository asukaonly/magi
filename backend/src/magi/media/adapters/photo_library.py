"""PhotoLibraryMediaSource — exposes photo-library plugin events as a MediaSource.

The plugin itself (plugins/photo-library/) writes L1 events with
source="photo_library" carrying asset refs and EXIF metadata. This
adapter reads those events through the L1 store's query_events API and
shapes them into the {ref, timestamp, ...} dicts the MediaSelector expects.

The adapter is intentionally tolerant of missing fields: any event that
doesn't carry a stable asset_ref is silently skipped (rather than crashing
the registry's collect_assets fan-out).
"""

from __future__ import annotations

from bisect import bisect_left
from typing import Any, Protocol


PHOTO_LIBRARY_SOURCE_FILTERS = (
    "photo_library",
    "photo_library_apple_photos",
    "photo_library_directory",
)


class _L1StoreProtocol(Protocol):
    async def query_events(self, **kwargs) -> list[dict[str, Any]]: ...


class PhotoLibraryMediaSource:
    """MediaSource adapter over photo_library L1 events."""

    source_id = "photo-library"

    def __init__(self, *, l1_store: _L1StoreProtocol) -> None:
        self._l1_store = l1_store

    async def windows_with_assets(self, windows: list[tuple[float, float]]) -> set[tuple[float, float]]:
        """Resolve several episode windows with bounded reads of canonical photo events."""
        if not windows:
            return set()
        events = await self._l1_store.query_events(
            source_filters=list(PHOTO_LIBRARY_SOURCE_FILTERS),
            start_time=min(start for start, _ in windows),
            end_time=max(end for _, end in windows),
            limit=500,
        )
        if len(events) == 500 and len(windows) > 1:
            middle = len(windows) // 2
            first = await self.windows_with_assets(windows[:middle])
            return first | await self.windows_with_assets(windows[middle:])
        times = sorted(
            float(event["timestamp"]) for event in events if extract_photo_library_asset_ref(event)
        )
        found = set()
        for start, end in windows:
            index = bisect_left(times, start)
            if index < len(times) and times[index] <= end:
                found.add((start, end))
        return found

    async def list_assets(self, *, start: float, end: float) -> list[dict]:
        try:
            events = await self._l1_store.query_events(
                source_filters=list(PHOTO_LIBRARY_SOURCE_FILTERS),
                start_time=start,
                end_time=end,
                limit=500,
            )
        except Exception:
            # If L1 is unavailable, return empty rather than crashing the
            # MediaSourceRegistry fan-out across all sources.
            return []

        out: list[dict] = []
        for ev in events or []:
            ref = extract_photo_library_asset_ref(ev)
            if not ref:
                continue
            ts = float(ev.get("timestamp") or 0.0)
            metadata = _event_metadata(ev)
            entry: dict = {
                "ref": ref,
                "timestamp": ts,
            }
            mime = ev.get("mime_type")
            if mime is not None:
                entry["mime_type"] = mime
            if isinstance(metadata, dict):
                # Surface known keys at the top level for selector convenience.
                for key in ("location", "people", "tags"):
                    if key in metadata:
                        entry[key] = metadata[key]
                representative_photo = _first_representative_photo(metadata)
                if representative_photo and "location" not in entry:
                    location = (
                        representative_photo.get("location_name")
                        or representative_photo.get("apple_photos_place_name")
                    )
                    if isinstance(location, str) and location.strip():
                        entry["location"] = location.strip()
            out.append(entry)
        return out


def _event_metadata(event: dict) -> dict[str, Any]:
    for key in ("metadata", "metadata_json"):
        value = event.get(key)
        if isinstance(value, dict):
            return value
    return {}


def _first_representative_photo(metadata: dict[str, Any]) -> dict[str, Any] | None:
    photos = metadata.get("representative_photos")
    if not isinstance(photos, list):
        return None
    for photo in photos:
        if isinstance(photo, dict):
            return photo
    return None


def extract_photo_library_asset_ref(event: dict) -> str | None:
    """Extract a stable ``photo-library://`` asset ref from a photo L1 event."""
    ref = event.get("asset_ref")
    if isinstance(ref, str) and ref.strip():
        return ref.strip()

    content_blocks = event.get("content_blocks")
    if isinstance(content_blocks, list) and content_blocks:
        first = content_blocks[0]
        if isinstance(first, dict):
            candidate = first.get("ref") or first.get("value")
            if isinstance(candidate, str) and candidate.startswith("photo-library://"):
                return candidate.strip()

    metadata = _event_metadata(event)
    representative_photo = _first_representative_photo(metadata)
    if representative_photo:
        asset_id = (
            representative_photo.get("asset_local_id")
            or representative_photo.get("local_identifier")
        )
        if isinstance(asset_id, str) and asset_id.strip():
            return f"photo-library://{asset_id.strip()}"

    return None
