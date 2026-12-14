"""The owner history index supports both initial reads and keyset paging."""

from dataclasses import replace
import sqlite3

from alembic import command

from magi.db.runner import _build_config, get_migration_target
from magi.memory.l1.ports import EventHistoryQuery
from magi.memory.l1.storage.event_queries import _history_statement


def test_owner_history_index_preserves_order_and_avoids_page_sorts(tmp_path):
    path = tmp_path / "l1.db"
    config = _build_config(get_migration_target("l1"), path)
    command.upgrade(config, "v7_retention_scan_index")
    with sqlite3.connect(path) as db:
        db.executemany(
            """INSERT INTO fact_events (
                   event_id, user_id, timestamp, deleted_at, created_at, event_type,
                   source, memory_domain, author_type, content_type, content
               ) VALUES (?, ?, ?, ?, 0, 'visit', 'browser', 1, 1, 1, 'content')""",
            [
                ("a", "owner", 10, None), ("b", "owner", 10, None),
                ("c", "owner", 11, None), ("d", "owner", 11, 12),
                ("e", "other", 10, None), ("f", "owner", 10, None),
            ],
        )
    command.upgrade(config, "head")
    first = EventHistoryQuery(user_id="owner", watermark=5, limit=2)
    with sqlite3.connect(path) as db:
        db.row_factory = sqlite3.Row
        for spec, expected in (
            (first, ["c", "b"]),
            (replace(first, seek=(10, "b")), ["a"]),
            (replace(first, direction="after", seek=(10, "a")), ["b", "c"]),
            (replace(first, source_type="browser", start=10, end=11), ["b", "a"]),
        ):
            sql, args = _history_statement(spec)
            plan = [row[3] for row in db.execute("EXPLAIN QUERY PLAN " + sql, args)]
            assert any("idx_fact_events_owner_history" in row for row in plan)
            assert not any("TEMP B-TREE" in row for row in plan)
            assert [row["event_id"] for row in db.execute(sql, args)] == expected
    command.downgrade(config, "v7_retention_scan_index")
    with sqlite3.connect(path) as db:
        assert db.execute(
            "SELECT name FROM sqlite_master WHERE name='idx_fact_events_owner_history'"
        ).fetchone() is None
        assert db.execute("SELECT COUNT(*) FROM fact_events").fetchone()[0] == 6
