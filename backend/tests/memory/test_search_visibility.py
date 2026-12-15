"""Discovery snapshots must see changes that do not change the row count."""

import sqlite3

import pytest

from magi.memory.history_governance import search_visibility
from magi.memory.history_scan import HistoryScan
from magi.memory.l1.ports import EventHistoryQuery
from magi.memory.personal_history import HistoryChanged, PersonalHistory
from .test_durable_forgetting import _build_memory


async def test_visibility_fence_rejects_replace_rollback_and_restore(tmp_path):
    memory = _build_memory(tmp_path)
    await memory.initialize(start_workers=False)
    try:
        history = PersonalHistory(memory, user_id="u1", client_id="local-owner")
        scan = HistoryScan(history, EventHistoryQuery("u1", watermark=0), False, None)
        await scan.pin_discovery()
        assert scan.visibility[1]
        with sqlite3.connect(memory.memory_db_path) as db:
            db.execute("INSERT INTO memory_source_event_tombstones VALUES('first','op',1)")
            db.commit()
            current = await search_visibility(memory)
            assert not current[1]
            db.execute("UPDATE memory_source_event_tombstones SET event_id='second'")
            db.rollback()
            assert await search_visibility(memory) == current
            db.execute("UPDATE memory_source_event_tombstones SET event_id='second'")
            db.commit()
            assert (await search_visibility(memory))[0] > current[0]
            db.execute("DELETE FROM memory_source_event_tombstones")
        with pytest.raises(HistoryChanged):
            await scan.verify()
    finally:
        await memory.shutdown()
