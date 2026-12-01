"""Async embedding worker helpers for L1 event embeddings."""

from __future__ import annotations

from typing import cast

from ...embedding.batch_worker import run_embedding_batch_worker
from ...event_contracts import MemoryEvent
from .common import L1EventEmbeddingHostProtocol


class L1EventEmbeddingWorkerMixin:
    """Own L1 embedding scheduling and async batch worker behavior."""

    async def _schedule_event_embedding(self, event: MemoryEvent) -> None:
        host = cast(L1EventEmbeddingHostProtocol, self)
        if not host._vectors_enabled():
            return
        queue = host._embedding_queue
        if queue is not None and host._async_embeddings_enabled():
            await queue.put(event)
            return
        await host._maybe_upsert_event_embedding(event)

    async def _run_embedding_worker(self) -> None:
        host = cast(L1EventEmbeddingHostProtocol, self)
        await run_embedding_batch_worker(host, host._embedding_queue, host._maybe_upsert_event_embeddings)
