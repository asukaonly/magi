"""Admission and revocation of connection-bound source object reads."""

from __future__ import annotations

import asyncio
import sqlite3
from dataclasses import dataclass
from typing import Any

from magi_plugin_sdk.objects import MAX_OBJECT_BYTES, ObjectData, ObjectStore, SourceObjectRef
from magi_plugin_sdk.runtime import PluginConnection, SourceChange

from ..core.logger import get_logger
from ..media.objects import EventImage, ImageTransform
from ..plugins.connections import PluginConnectionStore
from ..plugins.operation_execution import plugin_runtime_operation
from ..plugins.sources import SourceRegistry
from .source_privacy import change_privacy
from .source_ranges import check_source_scope
from .source_store import SourceStore

logger = get_logger(__name__)
_IMAGE_TYPES = {"image/jpeg", "image/png", "image/webp", "image/gif", "image/heic", "image/heif"}


@dataclass(frozen=True)
class _Binding:
    connection: PluginConnection
    settings: dict[str, Any]
    store: ObjectStore[SourceObjectRef]


class SourceObjects:
    """Route only to the original, still-enabled source and accepted version."""

    def __init__(self, registry: SourceRegistry, connections: PluginConnectionStore, journal: SourceStore) -> None:
        self._registry = registry
        self._connections = connections
        self._journal = journal

    def _binding(self, connection_id: str, source_type: str, source_id: str) -> _Binding | None:
        current = self._registry.resolve_source(source_type, connection_id=connection_id)
        if current is None:
            return None
        plugin_id, _, source, spec = current
        store = getattr(source, "object_store", None)
        if store is None or spec.metadata.get("local_source_id") != source_id:
            return None
        connection = self._connections.get(connection_id)
        if (not connection.enabled or connection.plugin_id != plugin_id or connection != source.connection
                or self._connections.collector_binding(connection_id, source_type)):
            return None
        defaults = spec.metadata.get("default_settings", {})
        grants = connection.settings.get("sources", {})
        settings = grants.get(source_type, {}) if isinstance(grants, dict) else None
        if not isinstance(settings, dict) or not isinstance(defaults, dict):
            return None
        if (settings.get("enabled", defaults.get("enabled", True)) is not True
                or settings.get("allow_query", defaults.get("allow_query", True)) is not True):
            return None
        return _Binding(connection, settings, store)

    def source_types(self) -> list[str]:
        """Restrict media discovery to registered sources with an object store."""
        return sorted({
            spec.metadata["source_type"]
            for spec in self._registry.list_specs()
            if spec.metadata.get("source_type")
            and getattr(self._registry.get_source(spec.source_id), "object_store", None) is not None
        })

    async def _admit(self, image: EventImage) -> tuple[_Binding, SourceObjectRef] | None:
        binding = await asyncio.to_thread(self._binding, image.connection_id, image.source_type, image.source_id)
        if binding is None or binding.connection.plugin_id != image.plugin_id:
            return None
        ref = await self._journal.accepted_object(
            binding.connection, source_type=image.source_type, source_id=image.source_id,
            object_id=image.object_id, version=image.version, event_id=image.event_id,
            evidence_id=image.evidence_id,
        )
        if ref is None:
            return None
        observation = SourceChange(
            object_id=image.object_id, version=image.version, occurred_at=image.occurred_at, payload=ref["evidence"],
        )
        await asyncio.to_thread(check_source_scope, image.source_type, binding.settings, [observation])
        if change_privacy(observation).action == "drop":
            return None
        return binding, ref

    async def read(
        self, image: EventImage, *, transform: ImageTransform | None = None,
    ) -> ObjectData | None:
        try:
            async with plugin_runtime_operation():
                admitted = await self._admit(image)
                if admitted is None:
                    return None
                binding, ref = admitted
                result = await binding.store.read(ref)
                if result is None:
                    return None
                data, media_type = result
                if (not isinstance(data, bytes) or not 0 < len(data) <= MAX_OBJECT_BYTES
                        or media_type not in _IMAGE_TYPES):
                    return None
                if transform is not None:
                    result = await transform((data, media_type))
                    if result is None:
                        return None
                current = await self._admit(image)
                if current is None or current[0].store is not binding.store or current[0].connection != binding.connection:
                    return None
                return result
        except (OSError, RuntimeError, KeyError, TypeError, ValueError, sqlite3.DatabaseError) as exc:
            logger.warning("Source object unavailable", error_type=type(exc).__name__)
            return None

    async def release(self, connection_id: str, source_type: str, source_id: str, object_id: str, version: str) -> None:
        """Notify a live owner only after the journal has revoked this reference."""
        try:
            current = self._registry.resolve_source(source_type, connection_id=connection_id)
            if current is None or getattr(current[2], "object_store", None) is None:
                return
            async with plugin_runtime_operation():
                binding = await asyncio.to_thread(self._binding, connection_id, source_type, source_id)
                if binding is not None:
                    await binding.store.release({"object_id": object_id, "version": version, "evidence": {}})
        except Exception as exc:
            # A missing or failed external owner must never undo host revocation.
            logger.warning("Source object release unavailable", error_type=type(exc).__name__)
