"""Resolve timeline locators only through their authorized, current owners."""

from __future__ import annotations

import asyncio
from functools import partial

from magi_plugin_sdk.objects import ObjectData

from ..media.source_presentation import source_facts
from ..media.objects import EventImage, ImageTransform, SourceImageReader
from ..media.thumbnails import thumbnail
from ..memory.assets import AssetReferenceRepository
from ..memory.manual_entries.asset_ports import ImageAssetRepository
from ..memory.manual_entries.asset_types import ASSET_SCHEME, parse_asset_ref
from ..memory.personal_history import HistoryChanged, PersonalHistory
from ..memory.sealed_originals import seal_state
from .cover_preferences import TimelineCoverRepository

_THUMBNAIL_EDGES = {"256": 256, "640": 640, "1280": 1280}


class TimelineAssets:
    def __init__(
        self, *, uploads: ImageAssetRepository | None, references: AssetReferenceRepository | None,
        covers: TimelineCoverRepository | None, sources: SourceImageReader | None,
    ) -> None:
        self._uploads = uploads
        self._references = references
        self._covers = covers
        self._sources = sources
        self._preview_slots = asyncio.Semaphore(2)

    async def _visible(self, ref: str, history: PersonalHistory) -> bool:
        if self._references and await self._references.is_visible_reference(ref, history=history):
            return True
        return self._covers is not None and await self._covers.references_asset(
            ref, custom_only=history.client_id != "local-owner" or (await seal_state(history.memory))[1],
        )

    async def read(self, ref: str, history: PersonalHistory) -> ObjectData | None:
        """Only unwrap one preview, then apply the original asset's access policy."""
        if not ref.startswith("thumbnail://"):
            return await self._read_original(ref, history)
        size, _, original = ref.removeprefix("thumbnail://").partition("/")
        edge = _THUMBNAIL_EDGES.get(size)
        if edge is None or not (parse_asset_ref(original) or EventImage.event_for_ref(original)):
            return None
        # Limit the number of full-resolution originals resident during conversion.
        async with self._preview_slots:
            return await self._read_original(original, history, partial(thumbnail, edge=edge))

    async def _read_original(
        self, ref: str, history: PersonalHistory, transform: ImageTransform | None = None,
    ) -> ObjectData | None:
        """Recheck visibility after I/O and conversion so a concurrent revocation wins."""
        if self._uploads and ref.startswith(f"{ASSET_SCHEME}://"):
            if not await self._visible(ref, history):
                return None
            result = await self._uploads.read(ref)
            if result is not None and transform is not None:
                result = await transform(result)
            return result if result and await self._visible(ref, history) else None

        event_id = EventImage.event_for_ref(ref)
        if not event_id or not self._sources:
            return None
        try:
            originals = await history.originals([event_id], include_archived=True)
            facts = source_facts(originals[0]) if originals else None
            if not facts or not facts.image or facts.image.asset_ref != ref:
                return None
            result = await self._sources.read(facts.image, transform=transform)
            if result is None:
                return None
            current = await history.originals([event_id], include_archived=True)
            return result if current and source_facts(current[0]) == facts else None
        except HistoryChanged:
            return None
