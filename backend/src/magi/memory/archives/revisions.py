"""Content-free duplicate suppression for resumable physical batch reads."""
from __future__ import annotations

import asyncio
from hashlib import sha256
import sqlite3
from threading import Lock

from .progress import ArchiveCursorExpired, ArchiveCursors


class ArchiveRevisions:
    """Share one incremental shadow index across reads of a fixed catalogue.

    File numbers increase towards older batches. An ID is a primary key within
    its batch, so replaying a page is safe and only a smaller file number can
    suppress a row. Observe every identity before applying any search filter.
    """

    def __init__(self, signature: bytes) -> None:
        self.signature = signature
        self.cursors = ArchiveCursors()
        self._lock = Lock()
        self._db: sqlite3.Connection | None = None
        self._closed = False

    def _observe(self, layer: str, index: int, keys: list[str]) -> set[str]:
        tokens = {sha256(f"{layer}/{key}".encode()).digest(): key for key in keys}
        with self._lock:
            if self._closed:
                raise ArchiveCursorExpired
            if self._db is None:
                self._db = sqlite3.connect("", check_same_thread=False)
                self._db.execute("PRAGMA cache_size=-2048")
                self._db.execute("CREATE TABLE observed (id BLOB PRIMARY KEY, batch INTEGER NOT NULL) WITHOUT ROWID")
            db = self._db
            with db:
                db.executemany(
                    """INSERT INTO observed VALUES (?,?) ON CONFLICT(id) DO UPDATE SET
                       batch=excluded.batch WHERE excluded.batch < observed.batch""",
                    ((token, index) for token in tokens),
                )
                if not index:
                    return set()
                sql = f"SELECT id FROM observed WHERE batch < ? AND id IN ({','.join('?' for _ in tokens)})"
                return {tokens[row[0]] for row in db.execute(sql, (index, *tokens))}

    async def shadowed(self, layer: str, index: int, keys: list[str]) -> set[str]:
        return await asyncio.to_thread(self._observe, layer, index, keys)

    def _close(self) -> None:
        with self._lock:
            self._closed = True
            if self._db is not None:
                self._db.close()
                self._db = None

    async def close(self) -> None:
        await asyncio.to_thread(self._close)
