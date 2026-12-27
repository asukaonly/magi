"""Discover time-anchored images projected by registered object stores."""

from __future__ import annotations

from bisect import bisect_left
from collections.abc import Callable
from typing import Any, Protocol

from ...events.source_presentation import source_photo


class _Events(Protocol):
    async def query_events(self, **kwargs: Any) -> list[dict[str, Any]]: ...


class ObjectMediaSource:
    """Use the source index for discovery. Never fetch bytes during selection."""

    source_id = "source-objects"

    def __init__(self, *, l1_store: _Events, source_types: Callable[[], list[str]]) -> None:
        self._l1_store = l1_store
        self._source_types = source_types

    async def _events(self, start: float, end: float) -> list[dict[str, Any]]:
        sources = self._source_types()
        if not sources:
            return []
        return await self._l1_store.query_events(
            source_filters=sources, start_time=start, end_time=end, limit=500,
        )

    async def windows_with_assets(self, windows: list[tuple[float, float]]) -> set[tuple[float, float]]:
        if not windows:
            return set()
        events = await self._events(min(start for start, _ in windows), max(end for _, end in windows))
        if len(events) == 500 and len(windows) > 1:
            middle = len(windows) // 2
            first = await self.windows_with_assets(windows[:middle])
            return first | await self.windows_with_assets(windows[middle:])
        times = sorted(image.occurred_at for event in events if (image := source_photo(event)))
        found = set()
        for start, end in windows:
            index = bisect_left(times, start)
            if index < len(times) and times[index] <= end:
                found.add((start, end))
        return found

    async def list_assets(self, *, start: float, end: float) -> list[dict[str, Any]]:
        assets = []
        for event in await self._events(start, end):
            if image := source_photo(event):
                entry = {"ref": image.asset_ref, "timestamp": image.occurred_at}
                if image.location:
                    entry["location"] = image.location
                assets.append(entry)
        return assets
