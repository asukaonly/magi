"""The cross-session page must not require a sort of all matching text."""

import sqlite3
from contextlib import closing
from pathlib import Path

from alembic import command
from magi_chat_storage.relational_read.message_search import MessageSearchReader

from magi.chat.storage.sqlite_database import SqliteChatReadConnection
from magi.db.runner import MIGRATION_TARGETS, _build_config


def test_search_uses_ordered_index_after_upgrade(tmp_path: Path) -> None:
    db_path = tmp_path / "chat.db"
    target = next(target for target in MIGRATION_TARGETS if target.name == "chat")
    config = _build_config(target, db_path)
    command.upgrade(config, "v22_retired_turns")
    with closing(sqlite3.connect(db_path)) as conn:
        conn.execute(
            "INSERT INTO chat_sessions(session_id,user_id,title,created_at_ms,updated_at_ms) "
            "VALUES ('session','owner','Session',1,1)"
        )
        conn.execute(
            "INSERT INTO chat_messages(message_id,session_id,user_id,role,message_kind,"
            "content_text,is_visible,created_at_ms,sequence_no) "
            "VALUES ('m1','session','owner','user','user_text','Already here',1,1,1)"
        )
        conn.commit()

    command.upgrade(config, "v23_message_search")
    queries: list[str] = []
    with closing(SqliteChatReadConnection(db_path)) as adapter:
        adapter._connection.set_trace_callback(queries.append)
        reader = MessageSearchReader(db_path.exists, lambda: adapter)
        assert reader.search("owner", "here")["hits"][0]["message_id"] == "m1"
        query = next(sql for sql in queries if "ORDER BY m.created_at_ms" in sql)
        plan = adapter.execute("EXPLAIN QUERY PLAN " + query).fetchall()
        assert any("idx_chat_search_page" in row["detail"] for row in plan)
        assert not any("TEMP B-TREE" in row["detail"] for row in plan)

    command.downgrade(config, "v22_retired_turns")
    with closing(sqlite3.connect(db_path)) as conn:
        assert not conn.execute("SELECT 1 FROM sqlite_master WHERE name='idx_chat_search_page'").fetchone()
        assert conn.execute("SELECT content_text FROM chat_messages").fetchone() == ("Already here",)
