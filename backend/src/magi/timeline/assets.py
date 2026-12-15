"""Resolve timeline locators only through their authorized, current owners."""

from __future__ import annotations

from magi_plugin_sdk.objects import ObjectData

from ..media.objects import EventImage, SourceImageReader
from ..memory.assets import AssetReferenceRepository
from ..memory.manual_entries.asset_ports import ImageAssetRepository, asset_io
from ..memory.manual_entries.asset_types import ASSET_SCHEME
from ..memory.personal_history import HistoryChanged, PersonalHistory
from .cover_preferences import TimelineCoverRepository


class TimelineAssets:
    def __init__(
        self, *, uploads: ImageAssetRepository | None, references: AssetReferenceRepository | None,
        covers: TimelineCoverRepository | None, sources: SourceImageReader | None,
    ) -> None:
        self._uploads = uploads
        self._references = references
        self._covers = covers
        self._sources = sources

    async def _visible(self, ref: str, history: PersonalHistory) -> bool:
        if self._references and await self._references.is_visible_reference(ref, history=history):
            return True
        return self._covers is not None and await self._covers.references_asset(
            ref, custom_only=history.client_id != "local-owner",
        )

    async def read(self, ref: str, history: PersonalHistory) -> ObjectData | None:
        """Recheck visibility after I/O so a concurrent revocation wins."""
        if self._uploads and ref.startswith(f"{ASSET_SCHEME}://"):
            if not await self._visible(ref, history):
                return None
            result = await asset_io(self._uploads.resolve, ref)
            return result if result and await self._visible(ref, history) else None

        event_id = EventImage.event_for_ref(ref)
        if not event_id or not self._sources:
            return None
        try:
            originals = await history.originals([event_id], include_archived=True)
            image = EventImage.from_event(originals[0]) if originals else None
            if not image or image.asset_ref != ref:
                return None
            result = await self._sources.read(image)
            if result is None:
                return None
            current = await history.originals([event_id], include_archived=True)
            return result if current and EventImage.from_event(current[0]) == image else None
        except HistoryChanged:
            return None
