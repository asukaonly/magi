"""Only producers can assign an occurrence identity before storage."""

from __future__ import annotations

import pytest

from _shared.memory_stores import build_memory_store
from magi.events.domain_payloads import TaskContext, UserMessageReceived
from magi.events.events import Event, EventTypes
from magi.memory.event_translation import translate


def _message(message_id: str, *, event_id: str | None = None) -> Event:
    return Event(
        type=EventTypes.USER_MESSAGE_RECEIVED,
        source="chat",
        event_id=event_id,
        data=UserMessageReceived(
            message_id=message_id, content="hello", context=TaskContext("s", "t", None, "u"),
        ),
    )


def test_event_id_prefix_cannot_change_provenance():
    projected = translate(_message("message-1", event_id="calendar:synthetic"))
    assert projected.source == "chat"
    assert projected.event_id == "calendar:synthetic"
    assert projected.source_item_id == "message-1"


def test_distinct_occurrences_keep_the_same_admitted_message_identity():
    first, second = (translate(_message("101")) for _ in range(2))
    assert first.event_id != second.event_id
    assert first.idempotency_key == second.idempotency_key == "101"
    assert first.event_id != "101" and second.event_id != "101"


@pytest.mark.asyncio
@pytest.mark.parametrize("raw", [
    {"id": "forged", "type": EventTypes.USER_MESSAGE, "source": "chat", "data": {"content": "raw"}},
    Event(type=EventTypes.USER_MESSAGE, source="chat", data={"content": "raw"}),
    _message("typed-but-unprojected"),
])
async def test_storage_rejects_unprojected_records(tmp_path, raw):
    store = build_memory_store(
        l1_db_path=str(tmp_path / "l1.db"), memory_db_path=str(tmp_path / "memory.db"),
        persist_dir=str(tmp_path / "memories"), enable_l0=False, enable_l2=False,
        enable_l3=False, enable_l4=False,
    )
    await store.initialize(start_workers=False)
    try:
        with pytest.raises(TypeError, match="MemoryEvent"):
            await store.ingest_event(raw)
        assert await store.l1.count_events() == 0
        receipt = await store.ingest_event(translate(_message("actual")))
        assert receipt["l1_written"]
        assert await store.l1.count_events() == 1
    finally:
        await store.shutdown()
