"""A plugin cache reset must not change the memory replay identity."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from magi_plugin_sdk.runtime import PluginConnection, SourceChange, SourceChangeBatch

from magi.awareness.source_ingestion import SourceBatchIngestor
from magi.awareness.source_store import SourceStore
from magi.memory.source_ingestion import SourceIngestionBoundary


@pytest.mark.asyncio
async def test_source_revision_key_survives_connection_cache_clear(tmp_path):
    store = SourceStore(tmp_path / "sources.db")
    gateway = AsyncMock()
    gateway.ingest.return_value = SimpleNamespace(
        ingested=True, event_id="submitted", stats={"memory_outcome": "persisted"},
    )
    ingestor = SourceBatchIngestor(store=store, gateway=gateway)

    async def collect(account="personal", version="one", source_id="documents", object_id="private-name"):
        owner = PluginConnection(connection_id=account, plugin_id="notes", display_name=account, enabled=True)
        checkpoint = await store.checkpoint(owner, source_id, "notes")
        change = SourceChange(object_id=object_id, version=version, payload={"text": "private-name"})
        pending = await store.stage_batch(owner, checkpoint, SourceChangeBatch(changes=[change]))
        source = SimpleNamespace(
            source_id=source_id, connection=owner, context=SimpleNamespace(resources_dir=tmp_path),
            fetch_item=AsyncMock(return_value=change.payload),
            build_output=AsyncMock(return_value=SimpleNamespace(
                source_type="notes", raw_payload_ref=None, domain_payload={}, provenance={}, to_dict=lambda: {},
            )),
            extract_metadata=AsyncMock(return_value=SimpleNamespace(task_proposals=[])),
        )
        await ingestor.ingest(
            connection=owner, source=source, pending=pending, boundary=SourceIngestionBoundary(0, 0, 0),
            rule_revision="pkg", allowed_edge_whitelist=[],
        )
        return gateway.ingest.await_args.kwargs["host_idempotency_key"]

    original = await collect()
    assert "private-name" not in original
    await store.clear_user_content(connection_id="personal")
    assert await collect() == original
    assert await collect(version="two") != original
    assert await collect(account="other") != original
    assert await collect(object_id="other") != original
    assert await collect(source_id="other") != original
