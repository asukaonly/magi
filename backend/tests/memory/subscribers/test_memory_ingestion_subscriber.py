from __future__ import annotations
import asyncio
import pytest
from unittest.mock import AsyncMock, MagicMock

from magi.chat.projector import ChatProjector
from magi.memory.subscribers.memory_ingestion_subscriber import MemoryIngestionSubscriber
from magi.events.events import (
    Event,
    EventTypes,
    PUBLISHED_MEMORY_EPOCH_METADATA_KEY,
)
from magi.events.in_memory_backend import InMemoryMessageBusBackend
from magi.events.domain_payloads import (
    ToolInvocationCompleted,
    TaskContext,
    UserMessageReceived,
)
from magi.memory.operation_barrier import AsyncOperationBarrier


@pytest.fixture
def fake_bus():
    bus = MagicMock()
    bus.subscribe = AsyncMock(return_value="sub-id")
    bus.unsubscribe = AsyncMock(return_value=True)
    return bus


def _published_event(
    *,
    event_type: str,
    data,
    correlation_id: str | None = None,
) -> Event:
    return Event(
        type=event_type,
        data=data,
        correlation_id=correlation_id,
        metadata={PUBLISHED_MEMORY_EPOCH_METADATA_KEY: 0},
    )


@pytest.mark.asyncio
async def test_subscribes_to_all_canonical_event_types(fake_bus):
    unified = MagicMock()
    unified.memory_operation_epoch.return_value = 0
    unified.ingest_event = AsyncMock(return_value={"l1_written": False, "l4_skill_id": None})
    sub = MemoryIngestionSubscriber(event_bus=fake_bus, unified_memory=unified)
    await sub.start()
    types_subscribed = [c.args[0] for c in fake_bus.subscribe.await_args_list]
    expected = {
        EventTypes.TOOL_INVOCATION_COMPLETED,
        EventTypes.SPAN_COMPLETED,
        EventTypes.USER_MESSAGE_RECEIVED,
        EventTypes.ASSISTANT_RESPONSE_PRODUCED,
        EventTypes.TASK_STARTED,
        EventTypes.TASK_COMPLETED,
        EventTypes.TASK_FAILED,
        EventTypes.SKILL_INVOCATION_COMPLETED,
    }
    assert set(types_subscribed) == expected


@pytest.mark.asyncio
async def test_translates_and_calls_ingest(fake_bus):
    unified = MagicMock()
    unified.memory_operation_epoch.return_value = 0
    unified.ingest_event = AsyncMock(return_value={"l1_written": False, "l4_skill_id": None})
    sub = MemoryIngestionSubscriber(event_bus=fake_bus, unified_memory=unified)
    await sub.start()

    payload = ToolInvocationCompleted(
        tool_name="x",
        tool_category="external_tool",
        success=True,
        duration_ms=1.0,
        started_at=1.0,
        finished_at=2.0,
        args_summary=None,
        result_summary=None,
        error=None,
        context=TaskContext("s", "t", None, "u"),
    )
    await sub._on_event(
        _published_event(
            event_type=EventTypes.TOOL_INVOCATION_COMPLETED,
            data=payload,
            correlation_id="c",
        )
    )
    await sub.drain()

    unified.ingest_event.assert_awaited_once()
    me = unified.ingest_event.await_args.args[0]
    assert me.event_type == EventTypes.ACTION_EXECUTED
    assert me.source_item_id == "x"


@pytest.mark.asyncio
async def test_ingestion_runs_in_background_and_stop_drains_active_work(fake_bus):
    entered, release, finished, drain_entered = (asyncio.Event() for _ in range(4))
    handles = [f"subscription-{index}" for index in range(8)]
    fake_bus.subscribe.side_effect = handles
    unified = MagicMock()

    async def ingest(event, *, expected_epoch):
        assert expected_epoch == 0
        assert event.content == "inflight canary"
        entered.set()
        await release.wait()
        finished.set()
        return {"l1_written": True, "l4_skill_id": None}

    unified.ingest_event = ingest
    sub = MemoryIngestionSubscriber(event_bus=fake_bus, unified_memory=unified)
    await sub.start()
    real_drain = sub.drain

    async def observed_drain():
        drain_entered.set()
        await real_drain()

    sub.drain = observed_drain
    stop_task = None
    try:
        await asyncio.wait_for(
            sub._on_event(
                _published_event(
                    event_type=EventTypes.USER_MESSAGE_RECEIVED,
                    data=UserMessageReceived(
                        message_id="msg-1", content="inflight canary", context=TaskContext("s", "t", None, "u")
                    ),
                )
            ),
            timeout=1,
        )
        await asyncio.wait_for(entered.wait(), timeout=1)
        assert not finished.is_set()
        stop_task = asyncio.create_task(sub.stop())
        await asyncio.wait_for(drain_entered.wait(), timeout=1)
        assert not stop_task.done()
        assert [call.args[0] for call in fake_bus.unsubscribe.await_args_list] == handles
        release.set()
        await asyncio.wait_for(stop_task, timeout=1)
        assert finished.is_set()
    finally:
        release.set()
        if stop_task is not None:
            await stop_task
        else:
            await sub.stop()


@pytest.mark.asyncio
async def test_translation_returning_none_is_skipped(fake_bus):
    unified = MagicMock()
    unified.memory_operation_epoch.return_value = 0
    unified.ingest_event = AsyncMock(return_value={"l1_written": False, "l4_skill_id": None})
    sub = MemoryIngestionSubscriber(event_bus=fake_bus, unified_memory=unified)
    await sub.start()

    await sub._on_event(_published_event(event_type="UnknownDomainEvent", data=None))
    await sub.drain()

    unified.ingest_event.assert_not_awaited()


@pytest.mark.asyncio
async def test_slow_ingestion_backpressures_delivery_in_order():
    bus = InMemoryMessageBusBackend(num_workers=1, handler_timeout_seconds=0.01)
    entered, release = asyncio.Event(), asyncio.Event()
    written = []

    async def ingest(event, *, expected_epoch):
        entered.set()
        await release.wait()
        written.append(event.content)
        return {"l1_written": True, "l4_skill_id": None}

    memory = MagicMock()
    memory.ingest_event = ingest
    bus.bind_memory_operation_epoch(lambda: 0)
    sub = MemoryIngestionSubscriber(event_bus=bus, unified_memory=memory)
    sub._queue = asyncio.Queue(maxsize=1)
    await sub.start()
    await bus.start()
    try:
        for i in range(4):
            assert await bus.publish(_published_event(
                event_type=EventTypes.USER_MESSAGE_RECEIVED,
                data=UserMessageReceived(message_id=f"msg-{i}", content=str(i), context=TaskContext("s", str(i), None, "u")),
            ))
        await asyncio.wait_for(entered.wait(), 1)
        await asyncio.sleep(0.05)
        assert sub._queue.qsize() == 1
        release.set()
        await asyncio.wait_for(bus._queue.join(), 2)
        await sub.drain()
        assert written == ["0", "1", "2", "3"]
    finally:
        release.set()
        await sub.stop()
        await bus.stop()


@pytest.mark.asyncio
async def test_ingest_failure_is_swallowed(fake_bus):
    unified = MagicMock()
    unified.memory_operation_epoch.return_value = 0
    unified.ingest_event = AsyncMock(side_effect=[RuntimeError("ingest broke"), {"l1_written": True, "l4_skill_id": None}])
    sub = MemoryIngestionSubscriber(event_bus=fake_bus, unified_memory=unified)
    await sub.start()

    payload = UserMessageReceived(message_id="msg-3", content="hi", context=TaskContext("s", "t", None, "u"))
    await sub._on_event(_published_event(event_type=EventTypes.USER_MESSAGE_RECEIVED, data=payload))
    await sub.drain()  # must not raise

    unified.ingest_event.assert_awaited_once()
    assert unified.ingest_event.await_args.args[0].content == "hi"
    healthy = UserMessageReceived(
        message_id="msg-4", content="after failure", context=TaskContext("s", "t2", None, "u")
    )
    await sub._on_event(_published_event(event_type=EventTypes.USER_MESSAGE_RECEIVED, data=healthy))
    await sub.drain()
    assert sub.statistics()["events_failed"] == 1
    assert sub.statistics()["l1_stored"] == 1
    assert [call.args[0].content for call in unified.ingest_event.await_args_list] == [
        "hi",
        "after failure",
    ]
    await sub.stop()


@pytest.mark.asyncio
@pytest.mark.parametrize("invalid_epoch", [None, True, -1, "0"])
async def test_missing_or_invalid_publication_epoch_is_rejected(
    fake_bus,
    invalid_epoch,
):
    unified = MagicMock()
    unified.ingest_event = AsyncMock(return_value={"l1_written": False, "l4_skill_id": None})
    sub = MemoryIngestionSubscriber(event_bus=fake_bus, unified_memory=unified)
    payload = UserMessageReceived(
        message_id="msg-5", content="must not be ingested",
        context=TaskContext("s", "t", None, "u"),
    )
    metadata = {} if invalid_epoch is None else {PUBLISHED_MEMORY_EPOCH_METADATA_KEY: invalid_epoch}

    await sub._on_event(
        Event(
            type=EventTypes.USER_MESSAGE_RECEIVED,
            data=payload,
            metadata=metadata,
        )
    )
    await sub.drain()

    unified.ingest_event.assert_not_awaited()
    assert sub.statistics()["events_failed"] == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("projection_kind", ["user", "assistant"])
async def test_pre_clear_queued_chat_projection_is_dropped_and_new_projection_is_kept(
    projection_kind: str,
):
    class EpochMemory:
        def __init__(self) -> None:
            self.epoch = 0
            self.barrier = AsyncOperationBarrier()
            self.written: list[tuple[str, str, int]] = []

        def memory_operation_epoch(self) -> int:
            return self.epoch

        async def ingest_event(self, event, *, expected_epoch: int):
            async with self.barrier.operation():
                if expected_epoch != self.epoch:
                    return {"skipped": True}
                self.written.append((event.event_type, event.content, expected_epoch))
                return {"l1_written": True, "l4_skill_id": None}

    memory = EpochMemory()
    bus = InMemoryMessageBusBackend(
        num_workers=1,
        handler_timeout_seconds=5.0,
    )
    bus.bind_memory_operation_epoch(memory.memory_operation_epoch)
    sub = MemoryIngestionSubscriber(event_bus=bus, unified_memory=memory)
    projector = ChatProjector(event_bus=bus)
    blocker_started = asyncio.Event()
    blocker_release = asyncio.Event()

    async def _blocker(_event: Event) -> None:
        blocker_started.set()
        await blocker_release.wait()

    await bus.subscribe("BlockerEvent", _blocker)
    await sub.start()
    await bus.start()

    async def _project(*, message_id: str, turn_id: str, content: str) -> None:
        common = {
            "message_id": message_id,
            "user_id": "u",
            "session_id": "s",
            "turn_id": turn_id,
            "content": content,
            "created_at_ms": 1000,
        }
        if projection_kind == "user":
            await projector.project_user_message(**common)
        else:
            await projector.project_assistant_message(**common)

    try:
        assert await bus.publish(Event(type="BlockerEvent", data={}))
        await asyncio.wait_for(blocker_started.wait(), timeout=1.0)

        await _project(
            message_id="before-clear",
            turn_id="turn-before",
            content="private content before clear",
        )
        async with memory.barrier.exclusive():
            memory.epoch += 1
            blocker_release.set()
            await _project(
                message_id="after-clear",
                turn_id="turn-after",
                content="new content after clear",
            )

        assert bus._queue is not None
        await asyncio.wait_for(bus._queue.join(), timeout=1.0)
        await sub.drain()

        expected_type = (
            EventTypes.USER_MESSAGE if projection_kind == "user" else EventTypes.AI_RESPONSE
        )
        assert memory.written == [
            (expected_type, "new content after clear", 1),
        ]
    finally:
        blocker_release.set()
        await sub.stop()
        await bus.stop()
