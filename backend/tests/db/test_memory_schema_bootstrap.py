"""File publication, schema equivalence and isolation of test memory databases."""

from __future__ import annotations

import asyncio
import sqlite3
from contextlib import closing
from pathlib import Path

import aiosqlite
import pytest

from _shared import memory_schema
from magi.core.sqlite import connect_sqlite


def _snapshot(path: Path) -> tuple[tuple, bytes]:
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
        schema = db.execute(
            "SELECT type, name, tbl_name, sql FROM sqlite_schema ORDER BY type, name"
        ).fetchall()
        data = {}
        for kind, name, *_ in schema:
            if kind == "table":
                quoted = name.replace('"', '""')
                data[name] = db.execute(f'SELECT * FROM "{quoted}"').fetchall()
        # v65 seeds each independent catalog with a random revision.
        (key, revision), = data["entity_catalog_name_revision"]
        assert isinstance(revision, bytes) and len(revision) == 16
        data["entity_catalog_name_revision"] = [(key, None)]
        version = db.execute("PRAGMA user_version").fetchone()
        return (schema, data, version), revision


def _create_sentinel(path: Path) -> None:
    with closing(sqlite3.connect(path)) as db:
        db.executescript("CREATE TABLE sentinel(value); INSERT INTO sentinel VALUES (42);")


def test_existing_database_keeps_rows_and_fresh_database_matches_its_schema(tmp_path):
    existing = tmp_path / "existing.db"
    _create_sentinel(existing)
    asyncio.run(memory_schema.apply_memory_shared_schema(str(existing)))
    with closing(sqlite3.connect(existing)) as db:
        assert db.execute("SELECT * FROM sentinel").fetchall() == [(42,)]
        db.execute("DROP TABLE sentinel")

    fresh = tmp_path / "fresh.db"
    asyncio.run(memory_schema.apply_memory_shared_schema(str(fresh)))
    baseline, _ = _snapshot(existing)
    actual, _ = _snapshot(fresh)
    assert actual == baseline


def test_new_databases_are_independent_and_reopen_with_foreign_keys(tmp_path, monkeypatch):
    first, second = tmp_path / "a.db", tmp_path / "b.db"
    backup = aiosqlite.Connection.backup
    backups = []

    async def record(source, target):
        backups.append(source)
        await backup(source, target)

    monkeypatch.setattr(aiosqlite.Connection, "backup", record)

    async def initialize():
        await asyncio.gather(
            memory_schema.apply_memory_shared_schema(str(first)),
            memory_schema.apply_memory_shared_schema(str(second)),
        )

    asyncio.run(initialize())
    assert len(backups) == 2 and backups[0] is not backups[1]
    a, revision_a = _snapshot(first)
    b, revision_b = _snapshot(second)
    assert a == b and revision_a != revision_b
    with closing(connect_sqlite(first)) as db:
        assert db.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert db.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        db.execute("CREATE TABLE child(parent REFERENCES entity_catalog_name_revision(id))")
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("INSERT INTO child VALUES (2)")
        db.execute("INSERT INTO child VALUES (1)")
        db.commit()
    with closing(connect_sqlite(first)) as reader, closing(connect_sqlite(first)) as other:
        for db in (reader, other):
            assert db.execute("SELECT parent FROM child").fetchone()[0] == 1
    assert _snapshot(second) == (b, revision_b)


def test_concurrent_creator_keeps_its_original_database(tmp_path, monkeypatch):
    path = tmp_path / "shared.db"
    backup = aiosqlite.Connection.backup

    async def publish_competitor(source, target):
        await backup(source, target)
        await asyncio.to_thread(_create_sentinel, path)

    monkeypatch.setattr(aiosqlite.Connection, "backup", publish_competitor)
    with pytest.raises(FileExistsError):
        asyncio.run(memory_schema.apply_memory_shared_schema(str(path)))
    assert list(tmp_path.iterdir()) == [path]
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT name FROM sqlite_schema").fetchall() == [("sentinel",)]
        assert db.execute("SELECT * FROM sentinel").fetchall() == [(42,)]


@pytest.mark.parametrize("failure", [OSError, asyncio.CancelledError])
def test_interrupted_backup_cleans_up_and_can_retry(tmp_path, monkeypatch, failure):
    path = tmp_path / "retry.db"

    async def interrupt(source, target):
        if failure is OSError:
            raise OSError("Backup interrupted")
        await target.execute("CREATE TABLE partial(value)")
        asyncio.current_task().cancel()
        await asyncio.sleep(0)

    with monkeypatch.context() as patch:
        patch.setattr(aiosqlite.Connection, "backup", interrupt)
        with pytest.raises(failure):
            asyncio.run(memory_schema.apply_memory_shared_schema(str(path)))
    assert list(tmp_path.iterdir()) == []
    asyncio.run(memory_schema.apply_memory_shared_schema(str(path)))
    assert list(tmp_path.iterdir()) == [path]
    _snapshot(path)


@pytest.mark.parametrize("special", ["", ":memory:", "file::memory:?cache=shared"])
def test_special_inputs_preserve_per_script_connections(special, monkeypatch):
    connect = aiosqlite.connect
    opened = []

    def counted(database):
        opened.append(database)
        return connect(":memory:")

    monkeypatch.setattr(aiosqlite, "connect", counted)
    monkeypatch.setattr(memory_schema, "MEMORY_SHARED_MIGRATIONS", ("a", "b"))
    monkeypatch.setattr(memory_schema, "_migration_sql", lambda _: "CREATE TABLE t(x)")
    asyncio.run(memory_schema.apply_memory_shared_schema(special))
    assert opened == [special, special]
