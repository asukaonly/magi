"""Share overlapping row reads within one operation without caching results."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import aiosqlite

from .async_cleanup import finish_cleanup
from .sqlite import connect_aiosqlite, sqlite_connection_async


@dataclass
class _Reader:
    opening: asyncio.Task[aiosqlite.Connection]
    users: int = 0

    async def close(self) -> None:
        try:
            db = await self.opening
        except Exception:
            # A failed open already closed its resources and reached its borrowers.
            return
        await db.close()


_batch: ContextVar[dict[Path, _Reader] | None] = ContextVar("sqlite_read_batch", default=None)


@contextmanager
def share_sqlite_reads() -> Iterator[None]:
    """Coalesce concurrent SELECTs per file for the duration of a request."""
    token = _batch.set({})
    try:
        yield
    finally:
        _batch.reset(token)


async def fetch_sqlite_rows(
    db_path: str | Path, sql: str, parameters: Sequence[Any]
) -> Sequence[aiosqlite.Row]:
    """Execute a row query, releasing the worker when its last reader exits."""
    readers = _batch.get()
    if readers is None:
        async with sqlite_connection_async(db_path, profile="readonly") as db:
            return await db.execute_fetchall(sql, parameters)

    # Borrowers share one event loop. Publish the opening task before yielding.
    path = Path(db_path)
    reader = readers.get(path)
    if reader is None:
        reader = _Reader(asyncio.create_task(connect_aiosqlite(path, profile="readonly")))
        readers[path] = reader
    reader.users += 1
    try:
        db = await asyncio.shield(reader.opening)
        return await db.execute_fetchall(sql, parameters)
    finally:
        reader.users -= 1
        if reader.users == 0:
            del readers[path]
            await finish_cleanup(reader.close())
