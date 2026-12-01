"""Verify the pending endpoint covers work between dequeue and vector publication."""

import asyncio

import pytest

from _shared.memory_stores import build_l1_store
from magi.api.routers.memory.helpers import build_embedding_pending
from magi.memory.l3.summary_store import L3SummaryStore


class ObservedQueue(asyncio.Queue):
    def __init__(self):
        super().__init__()
        self.waiting_for_item = asyncio.Event()

    async def get(self):
        if self.empty():
            self.waiting_for_item.set()
        return await super().get()


@pytest.mark.asyncio
@pytest.mark.parametrize("layer", ["l1", "l3"])
@pytest.mark.parametrize("exit_at", ["sentinel", "collect_cancel", "write_cancel", "write_error"])
async def test_pending_covers_queue_collection_and_write(tmp_path, layer, exit_at):
    if layer == "l1":
        store = build_l1_store(db_path=str(tmp_path / "l1.db"), embedding_service=object())
        processor = "_maybe_upsert_event_embeddings"
    else:
        store = L3SummaryStore(db_path=str(tmp_path / "l3.db"), embedding_service=object())
        processor = "_maybe_upsert_summary_embeddings"

    queue = ObservedQueue()
    store._embedding_queue = queue
    store._embedding_batch_size = 8
    store._embedding_batch_wait_seconds = 3600
    writing = asyncio.Event()
    release = asyncio.Event()

    async def write(batch):
        assert batch == ["first", "second"]
        writing.set()
        await release.wait()
        if exit_at == "write_error":
            raise ValueError("Embedding failed")

    setattr(store, processor, write)
    queue.put_nowait("first")
    worker = asyncio.create_task(store._run_embedding_worker())

    def pending():
        return build_embedding_pending(store.get_statistics())["pending"]

    try:
        await asyncio.wait_for(queue.waiting_for_item.wait(), timeout=2)
        assert queue.empty() and pending() == 1
        queue.waiting_for_item.clear()
        queue.put_nowait("second")
        await asyncio.wait_for(queue.waiting_for_item.wait(), timeout=2)
        assert queue.empty() and pending() == 2

        if exit_at == "collect_cancel":
            worker.cancel()
            with pytest.raises(asyncio.CancelledError):
                await worker
        else:
            queue.put_nowait(None)
            await asyncio.wait_for(writing.wait(), timeout=2)
            assert pending() == 2
            if exit_at == "write_cancel":
                worker.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await worker
            else:
                release.set()
                if exit_at == "write_error":
                    with pytest.raises(ValueError, match="Embedding failed"):
                        await worker
                else:
                    await worker

        await asyncio.wait_for(queue.join(), timeout=2)
        assert pending() == 0
        queue.put_nowait(None)
        await store._run_embedding_worker()
        await asyncio.wait_for(queue.join(), timeout=2)
        assert pending() == 0
    finally:
        worker.cancel()
        await asyncio.gather(worker, return_exceptions=True)
