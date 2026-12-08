"""Share overlapping row reads within one operation without caching results."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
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


@dataclass
class _ReadBatch:
    readers: dict[Path, _Reader] = field(default_factory=dict)
    paths: dict[Path, Path] = field(default_factory=dict)
    path_lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    async def resolve(self, path: Path) -> Path:
        async with self.path_lock:
            if path not in self.paths:
                self.paths[path] = await asyncio.to_thread(lambda: path.expanduser().resolve())
            return self.paths[path]


_batch: ContextVar[_ReadBatch | None] = ContextVar("sqlite_read_batch", default=None)


@contextmanager
def share_sqlite_reads() -> Iterator[None]:
    """Coalesce concurrent SELECTs per file for the duration of a request."""
    token = _batch.set(_ReadBatch())
    try:
        yield
    finally:
        _batch.reset(token)


async def fetch_sqlite_rows(
    db_path: str | Path, sql: str, parameters: Sequence[Any]
) -> Sequence[aiosqlite.Row]:
    """Execute a row query, releasing the worker when its last reader exits."""
    batch = _batch.get()
    if batch is None or str(db_path) == ":memory:":
        async with sqlite_connection_async(db_path, profile="readonly") as db:
            return await db.execute_fetchall(sql, parameters)

    path = await batch.resolve(Path(db_path))
    # Borrowers share one event loop. Publish the opening task before yielding again.
    reader = batch.readers.get(path)
    if reader is None:
        reader = _Reader(asyncio.create_task(connect_aiosqlite(path, profile="readonly")))
        batch.readers[path] = reader
    reader.users += 1
    try:
        db = await asyncio.shield(reader.opening)
        return await db.execute_fetchall(sql, parameters)
    finally:
        reader.users -= 1
        if reader.users == 0:
            del batch.readers[path]
            await finish_cleanup(reader.close())
