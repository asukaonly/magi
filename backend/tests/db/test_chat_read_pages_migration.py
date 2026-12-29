"""Read revisions invalidate cached pages for every persisted read-model mutation."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from alembic import command

from magi.db.runner import MIGRATION_TARGETS, _build_config
from magi.chat.storage.relational_read.pagination import read_revision


def test_v18_preserves_rows_and_adds_revision_triggers(tmp_path: Path) -> None:
    path = tmp_path / "chat.db"
    target = next(target for target in MIGRATION_TARGETS if target.name == "chat")
    config = _build_config(target, path)
    command.upgrade(config, "v17")
    with sqlite3.connect(path) as conn:
        conn.execute(
            "INSERT INTO chat_sessions(session_id,user_id,title,created_at_ms,updated_at_ms) VALUES ('chat','user','Original',1,1)"
        )
    command.upgrade(config, "v18")
    with sqlite3.connect(path) as conn:
        conn.row_factory = sqlite3.Row
        assert conn.execute("SELECT title FROM chat_sessions").fetchone()[0] == "Original"
        revision = read_revision(conn, "user", "chat")
        listing = read_revision(conn, "user", "")
        conn.execute("UPDATE chat_sessions SET title='Renamed'")
        assert read_revision(conn, "user", "chat") != revision
        assert read_revision(conn, "user", "") != listing
        conn.execute(
            """INSERT INTO chat_messages(message_id,session_id,user_id,role,message_kind,content_text,created_at_ms,sequence_no)
                        VALUES ('message','chat','user','user','user_text','Hello',1,1)"""
        )
        revision = read_revision(conn, "user", "chat")
        conn.execute("UPDATE chat_messages SET label_json='{}'")
        assert read_revision(conn, "user", "chat") != revision
        revision = read_revision(conn, "user", "chat")
        conn.execute("DELETE FROM chat_messages")
        assert read_revision(conn, "user", "chat") != revision
        conn.execute(
            "INSERT INTO chat_turns(turn_id,session_id,user_id,status,response_mode,created_at_ms,updated_at_ms) VALUES ('turn','chat','user','running','final_only',1,1)"
        )
        revision = read_revision(conn, "user", "chat")
        conn.execute("UPDATE chat_turns SET status='completed'")
        assert read_revision(conn, "user", "chat") != revision
        revision = read_revision(conn, "user", "chat")
        conn.execute(
            """INSERT INTO chat_context_usage_snapshots(turn_id,session_id,user_id,used_tokens,context_window,input_capacity,compaction_threshold,measurement,updated_at_ms)
                        VALUES ('turn','chat','user',1,10,10,9,'actual',1)"""
        )
        assert read_revision(conn, "user", "chat") != revision
        revision = read_revision(conn, "user", "chat")
        listing = read_revision(conn, "user", "")
        conn.execute("DELETE FROM chat_sessions")
        assert read_revision(conn, "user", "chat") != revision
        assert read_revision(conn, "user", "") != listing
    command.downgrade(config, "v17")
    with sqlite3.connect(path) as conn:
        assert (
            conn.execute(
                "SELECT name FROM sqlite_master WHERE name='chat_read_revisions'"
            ).fetchone()
            is None
        )
        conn.execute(
            "INSERT INTO chat_sessions(session_id,user_id,title,created_at_ms,updated_at_ms) VALUES ('new','user','New',1,1)"
        )


def test_v25_rebuilds_the_active_turn_index_without_touching_history(tmp_path: Path) -> None:
    from magi_chat_storage.turn_activity import ACTIVE_TURN_PREDICATE

    path = tmp_path / "history.db"
    target = next(value for value in MIGRATION_TARGETS if value.name == "chat")
    config = _build_config(target, path)
    command.upgrade(config, "v24_task_continuation")
    with sqlite3.connect(path) as db:
        db.execute("""
            INSERT INTO chat_sessions(session_id,user_id,title,created_at_ms,updated_at_ms)
            VALUES ('chat','user','Original',1,1)
        """)
        db.executemany("""
            INSERT INTO chat_turns(turn_id,session_id,user_id,status,response_mode,created_at_ms,updated_at_ms)
            VALUES (?,'chat','user',?,'final_only',1,2)
        """, [(value, value) for value in ("running", "partial", "uncertain", "merged", "interrupted", "blocked")])
        before = db.execute("SELECT * FROM chat_turns ORDER BY turn_id").fetchall()
        revision = db.execute("SELECT * FROM chat_read_revisions ORDER BY scope").fetchall()
    statement = "SELECT 1 FROM chat_turns WHERE user_id = ? AND session_id = ? AND " + ACTIVE_TURN_PREDICATE + " LIMIT 1"
    command.upgrade(config, "v25_active_turn_index")
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT * FROM chat_turns ORDER BY turn_id").fetchall() == before
        assert db.execute("SELECT * FROM chat_read_revisions ORDER BY scope").fetchall() == revision
        plans = db.execute("EXPLAIN QUERY PLAN " + statement, ("user", "chat")).fetchall()
        assert any("idx_chat_turns_active_page" in str(row) for row in plans)
        assert db.execute(statement, ("user", "chat")).fetchone() == (1,)
        db.execute("UPDATE chat_turns SET status = 'partial' WHERE status = 'running'")
        assert db.execute(statement, ("user", "chat")).fetchone() is None
    command.downgrade(config, "v24_task_continuation")
    with sqlite3.connect(path) as db:
        sql, = db.execute("SELECT sql FROM sqlite_master WHERE name = 'idx_chat_turns_active_page'").fetchone()
        assert "partial" not in sql
        assert db.execute("SELECT count(*) FROM chat_turns").fetchone() == (len(before),)
