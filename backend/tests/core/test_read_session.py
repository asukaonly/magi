"""Read sessions pool idle SQLite handles for one owner and drain on cancellation."""

import asyncio
from contextlib import closing
import sqlite3
import sys
import threading

import aiosqlite
import pytest

from magi.core.read_session import read_session
from magi.core.sqlite import connect_sqlite, sqlite_connection_async, sqlite_transaction_async


@pytest.fixture
def path(tmp_path):
    target = tmp_path / "history.db"
    with closing(connect_sqlite(target)) as db:
        db.execute("CREATE TABLE originals(value TEXT)")
    return target


def _borrow(path):
    return sqlite_connection_async(path, profile="readonly")


async def test_reuse_ends_the_snapshot_and_never_borrows_a_writer(path):
    async with read_session():
        async with _borrow(path) as reader:
            await reader.execute("BEGIN")
            assert not await reader.execute_fetchall("SELECT * FROM originals")
            async with sqlite_transaction_async(path) as writer:
                assert writer is not reader
                await writer.execute("INSERT INTO originals VALUES ('fresh')")
            assert not await reader.execute_fetchall("SELECT * FROM originals")
        async with _borrow(path) as fresh:
            assert fresh is reader and not fresh.in_transaction
            assert (await fresh.execute_fetchall("SELECT * FROM originals"))[0]["value"] == "fresh"
            with pytest.raises(sqlite3.OperationalError, match="readonly"):
                await fresh.execute("DELETE FROM originals")
    with pytest.raises(ValueError, match="no active connection"):
        await reader.execute("SELECT 1")


async def test_nested_reads_and_inherited_tasks_never_share_active_handles(path):
    async def child():
        async with _borrow(path) as db:
            return db

    async with read_session():
        async with _borrow(path) as db:
            async with _borrow(path) as inner:
                assert db is not inner
        inherited = await asyncio.create_task(child())
        with pytest.raises(ValueError, match="no active connection"):
            await inherited.execute("SELECT 1")
        async with _borrow(path) as current:
            assert current in (db, inner)
        async with read_session():
            async with _borrow(path) as nested:
                assert nested is not current
        async with _borrow(path) as again:
            assert again is current


async def test_error_drops_reader_with_an_unfinished_transaction(path):
    async with read_session():
        with pytest.raises(sqlite3.OperationalError, match="no such table"):
            async with _borrow(path) as interrupted:
                await interrupted.execute("BEGIN")
                await interrupted.execute("SELECT * FROM missing")
        async with _borrow(path) as next_reader:
            assert next_reader is not interrupted
            assert not next_reader.in_transaction


@pytest.mark.skipif(sys.platform == "win32", reason="Windows locks open files")
async def test_replaced_file_never_returns_its_old_data(path):
    async with read_session():
        async with _borrow(path) as db:
            assert not await db.execute_fetchall("SELECT * FROM originals")
        path.rename(path.with_suffix(".old"))
        with pytest.raises(sqlite3.OperationalError, match="replaced"):
            async with _borrow(path):
                pytest.fail("Cannot serve a stale database")


async def test_cancel_busy_reader_retires_it_before_next_borrow(path):
    started, release = asyncio.Event(), threading.Event()
    loop = asyncio.get_running_loop()
    retired = []

    def slow_read():
        loop.call_soon_threadsafe(started.set)
        if not release.wait(5):
            raise RuntimeError("Test did not release the in-flight read")
        return 1

    async def request():
        async with read_session():
            async with _borrow(path) as first:
                await first.create_function("slow_read", 0, slow_read)
            try:
                async with _borrow(path) as busy:
                    assert busy is first
                    await busy.execute_fetchall("SELECT slow_read()")
            except asyncio.CancelledError:
                with pytest.raises(ValueError, match="no active connection"):
                    await first.execute("SELECT 1")
                async with _borrow(path) as fresh:
                    assert fresh is not first
                    retired.append(first)
                raise

    task = asyncio.create_task(request())
    try:
        await asyncio.wait_for(started.wait(), 3)
        for _ in range(2):
            task.cancel()
            await asyncio.sleep(0)
            assert not task.done()
        async with _borrow(path) as independent:
            assert (await independent.execute_fetchall("SELECT 1"))[0][0] == 1
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert len(retired) == 1
    finally:
        release.set()
        await asyncio.gather(task, return_exceptions=True)


async def test_exit_drains_all_idle_readers_before_propagating_cancellation(path, monkeypatch):
    other = path.with_suffix(".other")
    other.touch()
    entered, release = asyncio.Event(), asyncio.Event()
    closed = []
    close = aiosqlite.Connection.close

    async def delayed_close(connection):
        entered.set()
        await release.wait()
        await close(connection)
        closed.append(connection)

    monkeypatch.setattr(aiosqlite.Connection, "close", delayed_close)

    async def request():
        async with read_session():
            for key in (path, other):
                async with _borrow(key) as db:
                    await db.execute_fetchall("SELECT 1")

    task = asyncio.create_task(request())
    try:
        await asyncio.wait_for(entered.wait(), 3)
        for _ in range(2):
            task.cancel()
            await asyncio.sleep(0)
            assert not task.done()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert len(closed) == 2
    finally:
        release.set()
        await asyncio.gather(task, return_exceptions=True)
