"""Lifecycle module that wires the MediaSourceRegistry into bootstrap."""

from __future__ import annotations

from typing import TYPE_CHECKING

from ..core.logger import get_logger
from ..bootstrap.lifecycle import LifecycleModule

if TYPE_CHECKING:
    from ..bootstrap.context import RuntimeBootstrapContext

logger = get_logger("magi.media.lifecycle")


class MediaRegistryModule(LifecycleModule):
    """Bind dynamic source discovery after the plugin registry and L1 exist."""

    def __init__(self, context: "RuntimeBootstrapContext") -> None:
        super().__init__(
            name="runtime_media_registry",
            dependencies=("runtime_memory", "runtime_plugin_system"),
        )
        self._context = context

    async def init(self) -> None:
        from .source_registry import MediaSourceRegistry
        from .adapters import ObjectMediaSource

        unified_memory = getattr(self._context.memory, "unified_memory", None)
        l1_store = getattr(unified_memory, "l1", None) if unified_memory else None
        if l1_store is None:
            logger.warning(
                "MediaRegistryModule setup skipped: unified_memory.l1 unavailable",
            )
            return

        registry = MediaSourceRegistry()
        sources = self._context.plugins.source_objects
        if sources is not None:
            registry.register(ObjectMediaSource(l1_store=l1_store, source_types=sources.source_types))
        self._context.memory.media_source_registry = registry
        logger.info("MediaSourceRegistry initialized with source object discovery")

    async def shutdown(self) -> None:
        self._context.memory.media_source_registry = None
