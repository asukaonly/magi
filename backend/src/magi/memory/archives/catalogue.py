"""Rebuildable occurrence directory for retained originals.

Only locators are kept, in a temporary SQLite database with a bounded page
cache. No content, model input, vector or authorization decision is cached.
"""
from __future__ import annotations

import asyncio
from collections import defaultdict
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
import re
import sqlite3
from threading import Lock
from typing import Any

from magi_plugin_sdk.storage_models.event_history import EventHistoryQuery

from .progress import catalogue_signature

ARCHIVE_NAME = re.compile(r"^\d{4}-\d{2}-\d{2}\.db$")
MAX_PAYLOAD_BYTES = 4 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class Occurrence:
    timestamp: float
    key: str
    file: int


@dataclass(frozen=True, slots=True)
class Snapshot:
    revision: bytes
    paths: tuple[Path, ...]


def snapshot(root: Path) -> Snapshot:
    if root.is_symlink():
        raise OSError("Archive root unavailable")
    try:
        paths = sorted((p for p in root.iterdir() if p.suffix == ".db"), reverse=True)
    except FileNotFoundError:
        paths = []
    if any(not ARCHIVE_NAME.fullmatch(p.name) or p.is_symlink() or not p.is_file() for p in paths):
        raise OSError("Archive batch unavailable")
    return Snapshot(catalogue_signature(paths), tuple(paths))


def _open(path: Path) -> sqlite3.Connection:
    if path.is_symlink() or path.parent.is_symlink():
        raise OSError("Archive batch unavailable")
    return sqlite3.connect(f"{path.absolute().as_uri()}?mode=ro", uri=True)


def _build(state: Snapshot) -> sqlite3.Connection:
    db = sqlite3.connect("", check_same_thread=False)
    try:
        db.execute("PRAGMA cache_size=-4096")
        db.execute("""CREATE TABLE latest (
            event_id TEXT PRIMARY KEY, occurred REAL NOT NULL, owner TEXT,
            source TEXT NOT NULL, file_number INTEGER NOT NULL
        ) WITHOUT ROWID""")
        with db:
            for index, path in enumerate(state.paths):
                with closing(_open(path)) as source:
                    tables = {r[0] for r in source.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                    if "archived_l1_events" not in tables:
                        if "archived_l3_summaries" not in tables:
                            raise OSError("Invalid archive")
                        continue
                    # Resolve duplicates before applying any filters. Even an
                    # unreadable newer revision must shadow an earlier one.
                    rows = source.execute("SELECT event_id,event_timestamp,user_id,source FROM archived_l1_events")
                    db.executemany(
                        "INSERT INTO latest VALUES (?,?,?,?,?) ON CONFLICT(event_id) DO NOTHING",
                        ((*row, index) for row in rows),
                    )
            db.execute("CREATE INDEX by_time ON latest(owner,occurred,event_id)")
            db.execute("CREATE INDEX by_source ON latest(owner,source,occurred,event_id)")
        return db
    except BaseException:
        db.close()
        raise


class ArchiveCatalogue:
    """Share one index across pages, rebuild only on a changed file/WAL set."""

    def __init__(self) -> None:
        self._lock = Lock()
        self._revision: bytes | None = None
        self._db: sqlite3.Connection | None = None

    def _close(self) -> None:
        with self._lock:
            if self._db is not None:
                self._db.close()
                self._db = None
                self._revision = None

    async def close(self) -> None:
        await asyncio.to_thread(self._close)

    def page(
        self, state: Snapshot, spec: EventHistoryQuery, ids: tuple[str, ...] | None, limit: int,
    ) -> list[Occurrence]:
        if not state.paths:
            return []
        where = ["owner=?"]
        args: list[Any] = [spec.user_id]
        before = spec.direction == "before"
        order = "DESC" if before else "ASC"
        if spec.source_type is not None:
            where.append("source=?")
            args.append(spec.source_type)
        if ids:
            where.append(f"event_id IN ({','.join('?' for _ in ids)})")
            args.extend(ids)
        if spec.start is not None and (before or not spec.seek or spec.seek[0] < spec.start):
            where.append("occurred >= ?")
            args.append(spec.start)
        if spec.end is not None and (not before or not spec.seek or spec.seek[0] >= spec.end):
            where.append("occurred < ?")
            args.append(spec.end)
        if spec.seek:
            where.append(f"(occurred,event_id) {'<' if before else '>'} (?,?)")
            args.extend(spec.seek)
        sql = ("SELECT occurred,event_id,file_number FROM latest WHERE " + " AND ".join(where)
               + f" ORDER BY occurred {order},event_id {order} LIMIT ?")
        with self._lock:
            if self._db is None or self._revision != state.revision:
                if self._db is not None:
                    self._db.close()
                    self._db = None
                self._db = _build(state)
                self._revision = state.revision
            return [Occurrence(*row) for row in self._db.execute(sql, (*args, limit))]


def load_originals(state: Snapshot, page: list[Occurrence]) -> list[sqlite3.Row]:
    """Hydrate one bounded page, opening each selected batch at most once."""
    groups: dict[int, list[str]] = defaultdict(list)
    for item in page:
        groups[item.file].append(item.key)
    records: dict[str, sqlite3.Row] = {}
    for index, keys in groups.items():
        with closing(_open(state.paths[index])) as source:
            source.row_factory = sqlite3.Row
            sql = ("SELECT event_id, archived_at, CASE WHEN length(CAST(payload_json AS BLOB)) <= ? "
                   "THEN payload_json END AS payload_json FROM archived_l1_events "
                   f"WHERE event_id IN ({','.join('?' for _ in keys)})")
            records.update((row["event_id"], row) for row in source.execute(sql, (MAX_PAYLOAD_BYTES, *keys)))
    if len(records) != len(page):
        raise OSError("Archive changed while reading")
    return [records[item.key] for item in page]
