"""End-to-end: gateway commits L1 before publishing derived source projections."""

from __future__ import annotations

from _shared.memory_stores import build_memory_store
from _shared.db_schema import apply_chain_schema

import sqlite3
from contextlib import AsyncExitStack, closing
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from magi_plugin_sdk.context import PluginContext
from magi_plugin_sdk.runtime import PluginConnection

from magi.awareness.ingestion_gateway import SourceIngestionGateway
from magi.awareness.source_ingestion import SourceBatchIngestor
from magi.awareness.source_store import SourceStore
from magi.awareness.kg_write_queue import KnowledgeGraphWriteQueue
from magi.awareness.source_base import Source
from magi.awareness.source_output import (
    ActivityFacet,
    SourceActivity,
    SourceMemoryPolicy,
    SourceNarration,
    SourceOutput,
)
from magi.awareness.source_state import SourceStateWriteQueue
from magi.awareness.subscribers.source_state_update_subscriber import (
    SourceStateUpdateSubscriber,
)
from magi.timeline.subscribers.kg_subscriber import KGSubscriber
from magi.timeline.service import TimelineService
from magi.events.in_memory_backend import InMemoryMessageBusBackend
from magi.memory import SourceEventCommitter


class _PipelineSource(Source):
    source_id = "test.pipeline_source"
    source_type = "pipeline_test"
    memory_event_type = "PIPELINE_TEST"
    update_key_fields = ("id",)
    memory_policy = SourceMemoryPolicy(
        memory_domain="external_activity",
        ingest_target="l1_only",
        cognition_eligible=False,
        retention_class="permanent",
        importance_bias=0.5,
        author_type="external",
        content_type="observation",
    )

    async def build_output(self, item):
        return SourceOutput.from_dict(item["output"])


@pytest.fixture
async def cleanup():
    async with AsyncExitStack() as stack:
        yield stack


@pytest.mark.asyncio
async def test_source_ingest_commits_memory_before_derived_subscribers(tmp_path: Path, cleanup):
    """Publish committed events and read the same evidence through the day viewport."""
    bus = InMemoryMessageBusBackend()
    await bus.start()
    cleanup.push_async_callback(bus.stop)

    base = tmp_path
    apply_chain_schema("l1", str(base / "l1_events.db"))
    store = build_memory_store(
        l1_db_path=str(base / "l1_events.db"),
        memory_db_path=str(base / "memory.db"),
        persist_dir=str(base / "memories"),
        enable_l0=False,
        enable_l2=False,
        enable_l3=False,
        enable_l4=False,
        l2_batch_flush_interval_seconds=0,
    )
    await store.initialize()
    cleanup.push_async_callback(store.shutdown)
    bus.bind_memory_operation_epoch(store.memory_operation_epoch)

    committed_at_publish = []
    original_publish = bus.publish

    def persisted(event_id):
        with closing(sqlite3.connect(base / "l1_events.db")) as connection:
            return connection.execute(
                "SELECT event_id FROM fact_events WHERE event_id=?", (event_id,)
            ).fetchone()

    async def publish(event):
        from magi.events.events import EventTypes

        if event.type == EventTypes.SOURCE_EVENT_EMITTED:
            committed_at_publish.append((event.event_id, persisted(event.event_id)))
        return await original_publish(event)

    bus.publish = publish

    fake_state_store = MagicMock()
    fake_state_store.add_fingerprint_groups = AsyncMock()
    state_writer = SourceStateWriteQueue(source_state_store=fake_state_store)
    state_sub = SourceStateUpdateSubscriber(event_bus=bus, source_state_writer=state_writer)
    await state_sub.start()
    cleanup.push_async_callback(state_sub.stop)

    kg_writer = KnowledgeGraphWriteQueue(unified_memory=store)
    kg_sub = KGSubscriber(event_bus=bus, kg_writer=kg_writer)
    await kg_sub.start()
    cleanup.push_async_callback(kg_sub.stop)

    source = _PipelineSource()
    output = SourceOutput(
        source_type="pipeline_test",
        source_item_id="item-1",
        occurred_at=1700000000.0,
        captured_at=1700000001.0,
        activity=SourceActivity(
            source=ActivityFacet(
                code="pipeline_test",
                i18n_key="activity.source.pipeline_test",
                fallback="Pipeline Test",
            ),
            action=ActivityFacet(
                code="observe",
                i18n_key="activity.action.observe",
                fallback="Observed",
            ),
        ),
        narration=SourceNarration(body="something happened"),
    )

    gateway = SourceIngestionGateway(
        event_bus=bus,
        memory_committer=SourceEventCommitter(unified_memory=store),
    )
    connection = PluginConnection(
        connection_id="pipeline-account",
        plugin_id="pipeline",
        display_name="Pipeline",
        enabled=True,
    )
    context = PluginContext(connection, base / "state", base / "resources", MagicMock())
    source.bind_plugin_context(connection=connection, context=context)
    source_store = SourceStore(base / "sources.db")
    checkpoint = await source_store.checkpoint(connection, source.source_id, source.source_type)
    ingestor = SourceBatchIngestor(store=source_store, gateway=gateway)
    for cursor in ("initial", "replay"):
        batch = source.build_change_batch(
            [{"id": "item-1", "output": output.to_dict()}], next_cursor=cursor
        )
        pending = await source_store.stage_batch(connection, checkpoint, batch)
        checkpoint = await ingestor.ingest(
            connection=connection,
            source=source,
            pending=pending,
            boundary=await gateway.capture_ingestion_boundary(),
            rule_revision="test-package-revision",
            allowed_edge_whitelist=[],
        )
        assert checkpoint.cursor == cursor

    await bus.stop()
    await state_sub.drain()
    await kg_sub.drain()

    version = await source_store.version(checkpoint, batch.changes[0])
    envelope_event_id = version["receipt"]["event_id"]
    assert await store.l1.count_events() == 1
    assert committed_at_publish == [(envelope_event_id, (envelope_event_id,))]

    timeline = TimelineService(store)
    viewport = await timeline.get_viewport(
        scale="day", start=1699920000.0, end=1700006400.0, timezone="UTC",
    )
    cluster, = viewport["clusters"]
    assert cluster["source_event_ids"] == [envelope_event_id]
    assert "something happened" in cluster["summary"]

    # SourceState: fingerprint is scoped to its host-issued connection and source.
    fake_state_store.add_fingerprint_groups.assert_awaited_once()
    groups = fake_state_store.add_fingerprint_groups.await_args.args[0]
    source_key = f"{connection.connection_id}:{source.source_id}"
    assert set(groups) == {source_key}
    assert len(groups[source_key]) == 1
    assert kg_writer.get_stats().enqueued_count == 0
