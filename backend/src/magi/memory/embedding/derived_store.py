"""Single-worker vector lifecycle for derived memory stores."""

from __future__ import annotations

import asyncio
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Generic, Literal, TypeVar

from ..layer_settings import MemorySettingsGetter, async_embeddings_enabled, configured_vectors
from .embedding_pipeline import MemoryEmbeddingPipeline
from .embedding_service import MemoryEmbeddingService
from .ports import VectorIndex, VectorIndexFactory
from .sqlite_factory import SqliteVectorIndexFactory

Item = TypeVar("Item")


class DerivedEmbeddingStore(ABC, Generic[Item]):
    """Own the index and one queue. Each layer defines its batch and publication semantics."""

    def __init__(
        self,
        *,
        layer: Literal["l3", "l4"],
        db_path: str,
        embedding_service: MemoryEmbeddingService | None,
        vector_index_factory: VectorIndexFactory | None,
        memory_config_getter: MemorySettingsGetter | None,
        vector_enabled: bool,
        async_embeddings: bool,
    ) -> None:
        self.db_path = str(Path(db_path).expanduser())
        self._layer = layer
        self._embedding_service = embedding_service
        self._memory_config_getter = memory_config_getter
        self._default_vector_enabled = vector_enabled
        self._default_async_embeddings = async_embeddings
        indexes = vector_index_factory or SqliteVectorIndexFactory(l1_db_path=self.db_path, memory_db_path=self.db_path)
        self._vector_index: VectorIndex | None = (
            indexes.create(layer) if embedding_service is not None or vector_enabled else None
        )
        self._embedding_queue: asyncio.Queue[Item | None] | None = asyncio.Queue() if embedding_service is not None else None
        self._embedding_worker: asyncio.Task[None] | None = None
        self._embedding_active_count = 0
        self._embedding_mutation_lock = asyncio.Lock()
        self._operation_guard_factory: Callable[[], Any] | None = None
        self._initialized = False

    @abstractmethod
    async def _run_embedding_worker(self) -> None: ...

    def set_operation_guard_factory(self, factory: Callable[[], Any]) -> None:
        self._operation_guard_factory = factory

    @asynccontextmanager
    async def embedding_mutation_guard(self) -> AsyncIterator[None]:
        """Serialize vector publication and destructive cleanup in this layer."""
        async with self._embedding_mutation_lock:
            yield

    async def initialize(self, *, start_workers: bool = True) -> None:
        """Open the index after the shared memory migration has completed."""
        if not self._initialized:
            if self._vector_index is not None and self._embedding_service is not None:
                await self._vector_index.initialize()
            self._initialized = True
        if start_workers and self._embedding_queue is not None and self._embedding_worker is None:
            self._embedding_worker = asyncio.create_task(self._run_embedding_worker())

    async def shutdown(self) -> None:
        if self._embedding_queue is not None and self._embedding_worker is not None:
            await self._embedding_queue.put(None)
            await self._embedding_worker
            self._embedding_worker = None
        if self._vector_index is not None:
            await self._vector_index.close()
        self._initialized = False

    async def abort_for_clear(self) -> None:
        """Cancel embedding work and discard queued pre-clear work."""
        worker = self._embedding_worker
        if worker is not None:
            worker.cancel()
            await asyncio.gather(worker, return_exceptions=True)
        self._embedding_worker = None
        if self._embedding_queue is not None:
            self._embedding_queue = asyncio.Queue(maxsize=self._embedding_queue.maxsize)
        self._embedding_active_count = 0

    def get_statistics(self) -> dict[str, Any]:
        """Report the live queue and worker owned by this store."""
        return {
            "db_path": self.db_path,
            "vector_enabled": self._vectors_enabled(),
            "async_embeddings": self._async_embeddings_enabled(),
            "embedding_queue_size": self._embedding_queue.qsize() if self._embedding_queue is not None else 0,
            "embedding_active_count": self._embedding_active_count,
            "embedding_worker_running": self._embedding_worker is not None and not self._embedding_worker.done(),
        }

    def _embedding_pipeline(self, text_builder_version: str) -> MemoryEmbeddingPipeline | None:
        if self._embedding_service is None or self._vector_index is None:
            return None
        return MemoryEmbeddingPipeline(
            embedding_service=self._embedding_service, vector_index=self._vector_index,
            text_builder_version=text_builder_version,
        )

    def _vectors_enabled(self) -> bool:
        return self._embedding_service is not None and configured_vectors(
            self._memory_config_getter, self._layer, self._default_vector_enabled,
        )

    def _async_embeddings_enabled(self) -> bool:
        return async_embeddings_enabled(self._memory_config_getter, self._default_async_embeddings)
