"""Older scheduler databases gain retry receipts without changing definitions."""

import sqlite3

from alembic import command
from alembic.script import ScriptDirectory

from magi.db.runner import MIGRATION_TARGETS, _build_config


def test_existing_scheduler_upgrade_preserves_definitions(tmp_path):
    target = next(item for item in MIGRATION_TARGETS if item.name == "scheduler")
    path = tmp_path / "scheduler.db"
    config = _build_config(target, path)
    command.upgrade(config, "v2")
    with sqlite3.connect(path) as connection:
        connection.execute("DROP TABLE schedule_creation_receipts")
        connection.execute("""
            INSERT INTO schedules VALUES ('existing', 'user_agent_task', 'existing',
            'interval', '{"seconds":60}', '{}', '{}', 1, 'existing', 10, 20)
        """)
    command.upgrade(config, "head")
    with sqlite3.connect(path) as connection:
        assert connection.execute("SELECT updated_at FROM schedules WHERE schedule_id = 'existing'").fetchone() == (20,)
        assert connection.execute("SELECT COUNT(*) FROM interval_restart_deadlines").fetchone() == (0,)
        assert connection.execute("SELECT COUNT(*) FROM schedule_creation_receipts").fetchone() == (0,)
        assert connection.execute("SELECT version_num FROM alembic_version").fetchone() == (ScriptDirectory.from_config(config).get_current_head(),)


def test_schedule_upgrade_preserves_desktop_and_system_jobs_and_fences_payload_authority(tmp_path):
    target = next(item for item in MIGRATION_TARGETS if item.name == "scheduler")
    path = tmp_path / "scheduler.db"
    config = _build_config(target, path)
    command.upgrade(config, "v6")
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE apscheduler_jobs (id TEXT PRIMARY KEY)")
        db.executemany("""
            INSERT INTO schedules VALUES (?, ?, ?, 'interval', '{"seconds":60}', ?, '{}', 1, ?, 10, 20)
        """, [
            ("desktop", "user_agent_task", "desktop", '{"prompt":"desktop"}', "desktop"),
            ("chat", "user_agent_task", "chat", '{"prompt":"old","workspace_path":"/"}', "a-job"),
            ("system", "memory_l1_maintenance", "system", '{"user_id":"other"}', "system"),
        ])
        db.executemany("INSERT INTO apscheduler_jobs VALUES (?)", [("a-job",), ("desktop",), ("system",)])
    command.upgrade(config, "head")
    with sqlite3.connect(path) as db:
        assert dict(db.execute("SELECT schedule_id, enabled FROM schedules")) == {"desktop": 1, "chat": 0, "system": 1}
        assert list(db.execute("SELECT id FROM apscheduler_jobs ORDER BY id")) == [("desktop",), ("system",)]
        old = db.execute("SELECT target_payload, updated_at FROM schedules WHERE schedule_id='chat'").fetchone()
        assert old == ('{"prompt":"old","workspace_path":"/"}', 21)
