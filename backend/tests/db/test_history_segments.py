"""The temporal catalogue follows the authoritative L1 event transaction."""
import sqlite3

from alembic import command

from magi.db.runner import _build_config, get_migration_target
from magi.memory.l1.ports import EventHistoryQuery
from magi.memory.l1.storage.events import SqliteMemoryEventRepository


async def test_backfill_rollback_dirty_intervals_and_drop(tmp_path):
    path = tmp_path / "l1.db"
    config = _build_config(get_migration_target("l1"), path)
    command.upgrade(config, "v9_source_facet_lookup")
    with sqlite3.connect(path) as db:
        db.executemany("""INSERT INTO fact_events (
            event_id,user_id,timestamp,created_at,event_type,source,memory_domain,author_type,content_type,content
        ) VALUES (?,'owner',?,0,'visit','reader',1,1,1,'hello')""", [('a', -0.1), ('b', 0), ('c', 604800)])
    command.upgrade(config, "head")
    port = SqliteMemoryEventRepository(str(path)).local_history
    scope = EventHistoryQuery("owner", watermark=3)
    assert await port.history_segment_revisions(scope) == [(604800, 1), (0, 1), (-604800, 1)]
    assert await port.history_segment_revisions(EventHistoryQuery("owner", 3, start=0, end=604800)) == [(0, 1)]
    with sqlite3.connect(path) as db:
        db.execute("UPDATE fact_events SET timestamp=1 WHERE event_id='a'")
        db.rollback()
        assert await port.history_revisions() == (1, 0)
        db.execute("UPDATE fact_events SET timestamp=1 WHERE event_id='a'")
        db.execute("INSERT INTO l1_event_embedding_state(event_id,updated_at) VALUES('c',1)")
        db.commit()
        assert await port.history_segment_revisions(scope) == [(604800, 3), (0, 2)]
        db.execute("UPDATE fact_events SET deleted_at=1 WHERE event_id='c'")
        db.execute("DELETE FROM fact_events WHERE event_id='b'")
        db.commit()
        assert await port.history_segment_revisions(scope) == [(0, 5)]
        assert await port.history_revisions() == (5, 3)
    command.downgrade(config, "v9_source_facet_lookup")
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT count(*) FROM fact_events").fetchone() == (2,)
