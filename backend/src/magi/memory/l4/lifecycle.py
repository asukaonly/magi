"""Lifecycle and runtime configuration helpers for L4 procedural memory."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from ...config.memory_models import MemoryL4Settings
from ..layer_settings import MemorySettingsGetter, async_embeddings_enabled, configured_vectors, read_memory_settings
from ...core.sqlite import sqlite_connection_async


class L4ProceduralLifecycleMixin:
    """Initialize procedural-memory storage and resolve runtime feature flags."""

    db_path: str
    _initialized: bool
    _embedding_queue: Any | None
    _embedding_worker: Any | None
    _vector_index: Any | None
    _memory_config_getter: MemorySettingsGetter | None
    _embedding_service: Any | None
    _default_vector_enabled: bool
    _default_async_embeddings: bool
    _operation_guard_factory: Any | None

    def set_operation_guard_factory(self, factory: Any) -> None:
        """Bind the unified clear barrier used by embedding batches."""
        self._operation_guard_factory = factory

    async def initialize(self, *, start_workers: bool = True) -> None:
        """Create the procedural memory schema."""
        if self._initialized:
            if (
                start_workers
                and self._embedding_queue is not None
                and self._embedding_worker is None
            ):
                self._embedding_worker = asyncio.create_task(
                    self._run_embedding_worker()
                )
            return

        await asyncio.to_thread(Path(self.db_path).parent.mkdir, parents=True, exist_ok=True)
        async with sqlite_connection_async(self.db_path) as db:
            if self._vector_index is not None and self._embedding_service is not None:
                await self._vector_index.initialize()
            await db.commit()
        if start_workers and self._embedding_queue is not None and self._embedding_worker is None:
            self._embedding_worker = asyncio.create_task(self._run_embedding_worker())
        self._initialized = True

    async def shutdown(self) -> None:
        if self._embedding_queue is not None and self._embedding_worker is not None:
            await self._embedding_queue.put(None)
            await self._embedding_worker
            self._embedding_worker = None
        if self._vector_index is not None:
            await self._vector_index.close()

    async def abort_for_clear(self) -> None:
        """Cancel embedding work and discard queued pre-clear skills."""
        worker = self._embedding_worker
        if worker is not None and not worker.done():
            worker.cancel()
        if worker is not None:
            await asyncio.gather(worker, return_exceptions=True)
        self._embedding_worker = None
        if self._embedding_queue is not None:
            self._embedding_queue = asyncio.Queue(maxsize=self._embedding_queue.maxsize)
        self._embedding_active_count = 0

    def _learning_settings(self) -> MemoryL4Settings | None:
        """An unavailable configured policy never grants permission to learn."""
        if self._memory_config_getter is None:
            return MemoryL4Settings()
        config = read_memory_settings(self._memory_config_getter)
        return config.l4 if config is not None else None

    def _vectors_enabled(self) -> bool:
        return self._embedding_service is not None and configured_vectors(
            self._memory_config_getter, "l4", self._default_vector_enabled,
        )

    def _async_embeddings_enabled(self) -> bool:
        return async_embeddings_enabled(self._memory_config_getter, self._default_async_embeddings)


__all__ = ["L4ProceduralLifecycleMixin"]
