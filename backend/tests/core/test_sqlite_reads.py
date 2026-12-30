"""Verify per-request SQLite read sharing, cancellation and isolation."""

import asyncio
import sqlite3
from unittest.mock import AsyncMock

import pytest

from magi.core import sqlite_reads


async def _gather_overlapping(monkeypatch, *requests, reads):
    """Start borrowing only when every path has completed real filesystem resolution."""
    resolve = sqlite_reads._ReadBatch.resolve
    ready = asyncio.Event()

    async def resolve_together(batch, path):
        nonlocal reads
        resolved = await resolve(batch, path)
        reads -= 1
        if reads == 0:
            ready.set()
        await ready.wait()
        return resolved

    with monkeypatch.context() as patch:
        patch.setattr(sqlite_reads._ReadBatch, "resolve", resolve_together)
        return await asyncio.wait_for(asyncio.gather(*requests), timeout=10)


@pytest.mark.asyncio
async def test_overlapping_reads_share_only_within_one_batch_and_file(tmp_path, monkeypatch):
    opened = AsyncMock(wraps=sqlite_reads.connect_aiosqlite)
    monkeypatch.setattr(sqlite_reads, "connect_aiosqlite", opened)
    first = tmp_path / "first.db"
    second = tmp_path / "second.db"
    for path, value in [(first, 1), (second, 2)]:
        with sqlite3.connect(path) as db:
            db.execute("CREATE TABLE items(value INTEGER)")
            db.execute("INSERT INTO items VALUES (?)", (value,))

    async def read(path):
        rows = await sqlite_reads.fetch_sqlite_rows(path, "SELECT value FROM items", ())
        return rows[0]["value"]

    async def request():
        with sqlite_reads.share_sqlite_reads():
            return await asyncio.gather(read(first), read(second), read(first))

    results = await _gather_overlapping(monkeypatch, request(), request(), reads=6)
    assert results == [[1, 2, 1], [1, 2, 1]]
    assert opened.await_count == 4
    with sqlite3.connect(first) as db:
        db.execute("UPDATE items SET value = 3")
    assert await _gather_overlapping(monkeypatch, request(), reads=3) == [[3, 2, 3]]
    assert opened.await_count == 6


@pytest.mark.asyncio
@pytest.mark.parametrize("keep_reader", [False, True])
async def test_cancelled_reader_does_not_leak_or_cancel_shared_open(monkeypatch, tmp_path, keep_reader):
    opening = asyncio.Event()
    resume = asyncio.Event()
    connection = AsyncMock()
    connection.execute_fetchall.return_value = [(1,)]

    async def delayed_open(*args, **kwargs):
        opening.set()
        await resume.wait()
        return connection

    monkeypatch.setattr(sqlite_reads, "connect_aiosqlite", delayed_open)
    with sqlite_reads.share_sqlite_reads():
        def read():
            return asyncio.create_task(sqlite_reads.fetch_sqlite_rows(tmp_path / "db", "SELECT 1", ()))

        first = read()
        survivor = read() if keep_reader else None
        await opening.wait()
        first.cancel()
        resume.set()
        with pytest.raises(asyncio.CancelledError):
            await first
        if survivor is not None:
            assert await survivor == [(1,)]
    connection.close.assert_awaited_once()


@pytest.mark.asyncio
async def test_failed_open_can_be_retried_in_the_same_request(tmp_path, monkeypatch):
    db = AsyncMock()
    db.execute_fetchall.return_value = [(1,)]
    opened = AsyncMock(side_effect=[sqlite3.OperationalError("open failed"), db])
    monkeypatch.setattr(sqlite_reads, "connect_aiosqlite", opened)
    path = tmp_path / "db"
    with sqlite_reads.share_sqlite_reads():
        with pytest.raises(sqlite3.OperationalError, match="open failed"):
            await sqlite_reads.fetch_sqlite_rows(path, "SELECT 1", ())
        assert await sqlite_reads.fetch_sqlite_rows(path, "SELECT 1", ()) == [(1,)]
    db.close.assert_awaited_once()


@pytest.mark.asyncio
async def test_batch_uses_canonical_file_keys_and_keeps_memory_databases_private(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    path = tmp_path / "items.db"
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE items(value INTEGER)")
        db.execute("INSERT INTO items VALUES (7)")

    opened = AsyncMock(wraps=sqlite_reads.connect_aiosqlite)
    monkeypatch.setattr(sqlite_reads, "connect_aiosqlite", opened)
    with sqlite_reads.share_sqlite_reads():
        for alias in ["items.db", "~/items.db", path]:
            rows = await sqlite_reads.fetch_sqlite_rows(alias, "SELECT value FROM items", ())
            assert rows[0]["value"] == 7
        assert [call.args[0] for call in opened.await_args_list] == [path.resolve()] * 3
        opened.reset_mock()
        queries = [
            sqlite_reads.fetch_sqlite_rows(alias, "SELECT value FROM items", ())
            for alias in ["items.db", "~/items.db", path]
        ]
        results = await _gather_overlapping(monkeypatch, *queries, reads=len(queries))
        assert [rows[0]["value"] for rows in results] == [7, 7, 7]
        rows = await sqlite_reads.fetch_sqlite_rows(":memory:", "PRAGMA database_list", ())
        assert rows[0]["file"] == ""
    opened.assert_awaited_once_with(path.resolve(), profile="readonly")
    assert not (tmp_path / ":memory:").exists()


@pytest.mark.asyncio
async def test_read_only_scope_protects_sync_async_and_nested_tasks_without_blocking_other_writers(tmp_path):
    from contextlib import closing

    from magi.core.read_session import read_session
    from magi.core.sqlite import connect_sqlite, sqlite_connection_async, sqlite_read_only_scope

    path = tmp_path / "file with #.db"
    with closing(connect_sqlite(path)) as db:
        db.execute("CREATE TABLE items(value INTEGER)")

    async def independent_write():
        async with sqlite_connection_async(path) as db:
            await db.execute("INSERT INTO items VALUES (1)")
            await db.commit()

    async def verify(profile):
        async with sqlite_connection_async(path, profile=profile) as db:
            assert (await db.execute_fetchall("PRAGMA query_only"))[0][0] == 1
            with pytest.raises(sqlite3.OperationalError):
                await db.execute("INSERT INTO items VALUES (2)")
            await db.execute("PRAGMA query_only=OFF")
            with pytest.raises(sqlite3.OperationalError):
                await db.execute("UPDATE items SET value=3")

    other = asyncio.create_task(independent_write())
    async with read_session():
        with sqlite_read_only_scope():
            await other
            with sqlite_read_only_scope():
                await verify("readonly")
            await asyncio.gather(verify("hot_write"), verify("default"))
            with closing(connect_sqlite(path)) as db:
                assert db.execute("SELECT value FROM items").fetchone()[0] == 1
                with pytest.raises(sqlite3.OperationalError):
                    db.execute("DELETE FROM items")
            missing = tmp_path / "absent" / "db"
            with pytest.raises(sqlite3.OperationalError):
                async with sqlite_connection_async(missing):
                    pytest.fail("Missing file opened")
            assert not missing.parent.exists()
    await independent_write()
    with closing(connect_sqlite(path)) as db:
        assert db.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 2
