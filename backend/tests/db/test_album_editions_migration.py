"""Saved albums withdraw by their complete input set, independently of the original stores."""

from contextlib import closing
import sqlite3

from alembic import command
import pytest

from magi.db.runner import MIGRATION_TARGETS, _build_config
from magi.memory.shared_clear import clear_shared_structured_memory


def _populate(db):
    for label in "abc":
        db.execute(
            "INSERT INTO timeline_album_editions VALUES (?,?,?,?,?,?)",
            (label * 64, label * 43, '["chat"]', '["chat"]', "f" * 64, "[[1]]"),
        )
        db.executemany(
            "INSERT INTO timeline_album_inputs VALUES (?,?)",
            [(label * 64, label + "-member"), (label * 64, label + "-unselected")],
        )


@pytest.mark.parametrize("foreign_keys", [0, 1])
def test_upgrade_selective_cleanup_and_downgrade(tmp_path, foreign_keys):
    path = tmp_path / "memory.db"
    target = next(item for item in MIGRATION_TARGETS if item.name == "memory_shared")
    config = _build_config(target, path)
    command.upgrade(config, "v88_sealed_turn_members")
    command.upgrade(config, "v89_album_editions")
    with closing(sqlite3.connect(path)) as db, db:
        db.execute(f"PRAGMA foreign_keys={foreign_keys}")
        _populate(db)
        db.execute("INSERT INTO memory_source_event_tombstones VALUES ('a-unselected','forget',1)")
        db.execute("""INSERT INTO timeline_seals(seal_id,owner_id,event_id)
                   VALUES ('handle','owner','related')""")
        db.execute("INSERT INTO timeline_seal_members VALUES ('b-member','handle')")
        assert db.execute("SELECT scope_key FROM timeline_album_editions").fetchall() == [
            ("c" * 64,)
        ]
        assert db.execute("SELECT COUNT(*) FROM timeline_album_inputs").fetchone() == (2,)
        assert not db.execute("PRAGMA foreign_key_check(timeline_album_inputs)").fetchall()
    command.downgrade(config, "v88_sealed_turn_members")
    with closing(sqlite3.connect(path)) as db:
        assert not db.execute(
            "SELECT name FROM sqlite_master WHERE name LIKE 'timeline_album_%'"
        ).fetchall()
        assert db.execute("SELECT event_id FROM timeline_seals").fetchall() == [("related",)]
    command.upgrade(config, "v89_album_editions")
    with closing(sqlite3.connect(path)) as db:
        assert not db.execute("SELECT 1 FROM timeline_album_inputs").fetchall()


async def test_full_memory_clear_owns_reference_only_editions(tmp_path):
    path = tmp_path / "memory.db"
    target = next(item for item in MIGRATION_TARGETS if item.name == "memory_shared")
    command.upgrade(_build_config(target, path), "head")
    with closing(sqlite3.connect(path)) as db, db:
        _populate(db)
    await clear_shared_structured_memory(str(path))
    with closing(sqlite3.connect(path)) as db:
        assert not db.execute("SELECT 1 FROM timeline_album_editions").fetchall()
        assert not db.execute("SELECT 1 FROM timeline_album_inputs").fetchall()
