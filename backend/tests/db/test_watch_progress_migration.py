"""Capture-time positions must never be mistaken for ingestion sequence numbers."""

from pathlib import Path
import sqlite3

from alembic import command

from magi.db.runner import MIGRATION_TARGETS, _build_config


def test_watch_migration_keeps_effects_and_reopens_only_active_windows(tmp_path: Path) -> None:
    path = tmp_path / "tasks.db"
    cfg = _build_config(next(item for item in MIGRATION_TARGETS if item.name == "personal_tasks"), path)
    command.upgrade(cfg, "v2_attention_watches")
    with sqlite3.connect(path) as db:
        db.executemany(
            """INSERT INTO attention_watches(
                   id,user_id,fields_json,version,status,created_at,updated_at,cursor_time,
                   cursor_id,last_checked_at,check_status,result_json
               ) VALUES (?, 'user','{}',3,?,100,300,330,'old',400,?,?)""",
            [("pending", "active", "checking", None), ("paused", "paused", "waiting", None),
             ("done", "matched", "matched", "kept")],
        )
        db.execute("INSERT INTO attention_watch_attempts VALUES(1,'user','pending',400)")
        db.execute("INSERT INTO attention_watch_receipts VALUES('user','request','hash','pending')")
    command.upgrade(cfg, "head")
    with sqlite3.connect(path) as db:
        assert db.execute(
            """SELECT status,version,updated_at,scan_after,last_checked_at,last_attempt_at,
                      has_backlog,check_status,result_json FROM attention_watches ORDER BY id"""
        ).fetchall() == [
            ("matched", 3, 300, 0, 400, 400, 0, "matched", "kept"),
            ("paused", 3, 300, 0, 400, 400, 0, "waiting", None),
            ("active", 3, 300, 0, None, 400, 1, "waiting", None),
        ]
        assert db.execute("SELECT DISTINCT source_bindings_json FROM attention_watches").fetchall() == [("{}",)]
        assert "cursor_time" not in {row[1] for row in db.execute("PRAGMA table_info(attention_watches)")}
    command.downgrade(cfg, "v2_attention_watches")
    command.upgrade(cfg, "head")
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT COUNT(*) FROM attention_watch_attempts").fetchone() == (1,)
        assert db.execute("SELECT COUNT(*) FROM attention_watch_receipts").fetchone() == (1,)


def test_reminder_delivery_migration_defaults_existing_items_and_constrains_values(tmp_path: Path) -> None:
    path = tmp_path / "tasks.db"
    cfg = _build_config(next(item for item in MIGRATION_TARGETS if item.name == "personal_tasks"), path)
    command.upgrade(cfg, "v4_watch_sources")
    with sqlite3.connect(path) as db:
        db.execute(
            """INSERT INTO personal_items(
                   id,user_id,kind,title,body_md,status,timezone,references_json,origin,
                   version,created_at,updated_at,reminder_revision,reminder_synced_revision,
                   reminder_delivered_revision
               ) VALUES ('item-1','local_user','action','Drink water','','active','UTC','[]','user',1,10,10,1,1,0)"""
        )
    command.upgrade(cfg, "head")
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT reminder_delivery FROM personal_items WHERE id='item-1'").fetchone() == ("notify",)
        try:
            db.execute("UPDATE personal_items SET reminder_delivery='invalid' WHERE id='item-1'")
        except sqlite3.IntegrityError:
            pass
        else:
            raise AssertionError("CHECK constraint must reject unknown reminder_delivery values")
    command.downgrade(cfg, "v4_watch_sources")
    with sqlite3.connect(path) as db:
        assert "reminder_delivery" not in {row[1] for row in db.execute("PRAGMA table_info(personal_items)")}
    command.upgrade(cfg, "head")
