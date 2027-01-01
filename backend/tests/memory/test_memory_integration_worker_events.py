"""Only canonical projected events enter the ordered memory queue."""

from __future__ import annotations

from _shared.memory_events import projected_event
import asyncio
from unittest.mock import AsyncMock

import pytest

from _shared.memory_stores import build_memory_store
from magi.bootstrap.context import RuntimeBootstrapContext
from magi.bootstrap.exports import build_capability_exports
from magi.chat.projector import ChatProjector
from magi.events.events import Event, EventTypes
from magi.events.in_memory_backend import InMemoryMessageBusBackend
from magi.memory.provider import get_memory_ingestion_statistics
from magi.memory.subscribers.memory_ingestion_subscriber import MemoryIngestionSubscriber


@pytest.mark.asyncio
async def test_subscription_failure_releases_every_acquired_handle():
    bus = AsyncMock()
    bus.subscribe.side_effect = ["s1", "s2", OSError("unavailable")]
    subscriber = MemoryIngestionSubscriber(event_bus=bus, unified_memory=AsyncMock())
    with pytest.raises(OSError, match="unavailable"):
        await subscriber.start()
    assert [call.args[0] for call in bus.unsubscribe.await_args_list] == ["s1", "s2"]
    assert subscriber.statistics()["subscription_count"] == 0


@pytest.mark.asyncio
async def test_one_typed_chat_event_is_counted_once_and_raw_runtime_events_are_ignored(tmp_path):
    memory = build_memory_store(
        l1_db_path=str(tmp_path / "l1.db"), memory_db_path=str(tmp_path / "memory.db"),
        persist_dir=str(tmp_path / "memory"), enable_l0=False, enable_l2=False,
        enable_l3=False, enable_l4=False,
    )
    await memory.initialize(start_workers=False)
    bus = InMemoryMessageBusBackend(num_workers=1)
    bus.bind_memory_operation_epoch(memory.memory_operation_epoch)
    await bus.start()
    subscriber = MemoryIngestionSubscriber(event_bus=bus, unified_memory=memory)
    context = RuntimeBootstrapContext()
    context.memory.unified_memory = memory
    module = next(item for item in build_capability_exports(context) if item.name == "runtime_memory_exports")
    await module.init()
    try:
        assert get_memory_ingestion_statistics() is None
        await subscriber.start()
        await subscriber.start()
        context.memory.ingestion_subscriber = subscriber
        projector = ChatProjector(event_bus=bus)
        for kind in ("CHAT_TOOL_LOOP_STEP", "TOOL_INTERACTION", "TOOL_INVOKED", EventTypes.ACTION_EXECUTED,
                     EventTypes.LOOP_STARTED, EventTypes.USER_MESSAGE, EventTypes.AI_RESPONSE):
            await bus.publish(Event(
                type=kind, data={"content": "raw", "user_id": "u", "session_id": "s"}, source="runtime",
            ))
        await projector.project_user_message(
            standalone_text=True,
            message_id="m", user_id="u", session_id="s", turn_id="t", content="Canary",
            created_at_ms=1710000000123,
        )
        await asyncio.wait_for(bus._queue.join(), 2.0)
        await subscriber.drain()
        stats = get_memory_ingestion_statistics()
        assert stats is not None and stats["subscription_count"] > 0
        assert stats["events_received"] == stats["events_processed"] == stats["l1_stored"] == 1
        assert stats["events_failed"] == 0
        stats.clear()
        assert await memory.l1.count_events() == 1
        assert get_memory_ingestion_statistics()["events_processed"] == 1
    finally:
        await subscriber.stop()
        context.memory.ingestion_subscriber = None
        await module.shutdown()
        await bus.stop()
        await memory.shutdown()


@pytest.mark.asyncio
@pytest.mark.parametrize("event_type", ["CHAT_TOOL_LOOP_STEP", "TOOL_INVOKED", "TOOL_INTERACTION"])
async def test_internal_tool_runtime_events_cannot_enter_l1_even_at_direct_ingress(tmp_path, event_type):
    memory = build_memory_store(
        l1_db_path=str(tmp_path / "l1.db"), memory_db_path=str(tmp_path / "memory.db"),
        persist_dir=str(tmp_path / "memory"), enable_l0=False, enable_l2=False,
        enable_l3=False, enable_l4=False,
    )
    await memory.initialize(start_workers=False)
    try:
        result = await memory.ingest_event(projected_event(
            event_type=event_type, source='runtime', author_type="system", content_type="observation",
            content="", user_id='u', session_id='s',
        ))
        assert not result["l1_written"]
        assert await memory.l1.count_events() == 0
    finally:
        await memory.shutdown()
