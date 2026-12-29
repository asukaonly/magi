"""Exercise upgrade, withdrawal and downgrade of an existing reversible turn."""

from contextlib import closing
import sqlite3

from alembic import command

from magi.db.runner import MIGRATION_TARGETS, _build_config


def test_upgrade_preserves_owner_and_handle_while_withdrawing_the_original(tmp_path):
    path = tmp_path / "memory.db"
    target = next(item for item in MIGRATION_TARGETS if item.name == "memory_shared")
    config = _build_config(target, path)
    command.upgrade(config, "v87_timeline_seals")
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("""INSERT INTO timeline_seals(seal_id,owner_id,event_id,session_id,turn_id)
                   VALUES ('handle','owner','first','session','turn')""")
    command.upgrade(config, "v88_sealed_turn_members")
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("PRAGMA foreign_keys=ON")
        assert db.execute("SELECT event_id FROM timeline_seals").fetchall() == [("first",)]
        db.executemany(
            "INSERT INTO timeline_seal_members VALUES (?, 'handle')", [("first",), ("reply",)]
        )
        db.execute("INSERT INTO memory_source_event_tombstones VALUES ('first','forget',1)")
        assert db.execute("SELECT owner_id,seal_id,event_id FROM timeline_seals").fetchall() == [
            ("owner", "handle", "reply")
        ]
        assert not db.execute("PRAGMA foreign_key_check(timeline_seal_members)").fetchall()
    command.downgrade(config, "v87_timeline_seals")
    with closing(sqlite3.connect(path)) as db, db:
        assert db.execute("SELECT event_id FROM timeline_seals").fetchall() == [("reply",)]
        db.execute("INSERT INTO memory_source_event_tombstones VALUES ('reply','forget',2)")
        assert not db.execute("SELECT 1 FROM timeline_seals").fetchall()
    command.upgrade(config, "v88_sealed_turn_members")
    with closing(sqlite3.connect(path)) as db:
        assert not db.execute("SELECT 1 FROM timeline_seal_members").fetchall()
