"""Persist local album arrangements and their full dependency set without source text."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import aiosqlite

from ..core.sqlite import sqlite_connection_async, sqlite_transaction_async
from .history_governance import visibility_revision
from .l2.experiences.curation import verify_refs
from .personal_history import HistoryChanged


async def _visible(db: aiosqlite.Connection) -> tuple[Any, ...]:
    (row,) = await db.execute_fetchall(
        "SELECT revision FROM history_visibility WHERE singleton_id=1"
    )
    return (row[0], *await visibility_revision(db))


async def album_revision(memory: Any) -> tuple[Any, ...]:
    """An omission and undo also invalidate earlier approvals, including in-flight saves."""
    async with sqlite_connection_async(memory.memory_db_path, profile="readonly") as db:
        await db.execute("BEGIN")
        return (memory.memory_operation_epoch(), *await _visible(db))


@dataclass(frozen=True, slots=True)
class EditionInfo:
    version: str
    read_sources: str
    model_sources: str


@dataclass(frozen=True, slots=True)
class Edition:
    info: EditionInfo
    evidence_digest: str
    passages: str
    inputs: frozenset[str]


async def _info(db: aiosqlite.Connection, key: str) -> EditionInfo | None:
    rows = await db.execute_fetchall(
        "SELECT version,read_sources,model_sources FROM timeline_album_editions WHERE scope_key=?",
        (key,),
    )
    row = next(iter(rows), None)
    return EditionInfo(*row) if row else None


class EditionStore:
    """Operate on a single owner, authenticated device, calendar month and zone."""

    def __init__(self, path: str, key: str) -> None:
        self.path = path
        self.key = key

    async def info(self) -> EditionInfo | None:
        async with sqlite_connection_async(self.path, profile="readonly") as db:
            return await _info(db, self.key)

    async def read(self, version: str) -> Edition:
        async with sqlite_connection_async(self.path, profile="readonly") as db:
            await db.execute("BEGIN")
            info = await _info(db, self.key)
            if not info or info.version != version:
                raise HistoryChanged
            (row,) = await db.execute_fetchall(
                "SELECT evidence_digest,passages FROM timeline_album_editions WHERE scope_key=?",
                (self.key,),
            )
            inputs = await db.execute_fetchall(
                "SELECT event_id FROM timeline_album_inputs WHERE scope_key=?",
                (self.key,),
            )
        return Edition(info, row[0], row[1], frozenset(event[0] for event in inputs))

    async def replace(
        self,
        previous: str | None,
        edition: Edition,
        revision: tuple[Any, ...],
    ) -> None:
        """Compare-and-swap both version and visibility in the same write transaction."""
        async with sqlite_transaction_async(self.path) as db:
            await db.execute("BEGIN IMMEDIATE")
            current = await _info(db, self.key)
            version = current.version if current else None
            if version != previous or revision[1:] != await _visible(db):
                raise HistoryChanged
            await verify_refs(db, list(edition.inputs))
            if current:
                await db.execute(
                    "DELETE FROM timeline_album_editions WHERE scope_key=?", (self.key,)
                )
            await db.execute(
                """INSERT INTO timeline_album_editions
                   (scope_key,version,read_sources,model_sources,evidence_digest,passages)
                   VALUES(?,?,?,?,?,?)""",
                (
                    self.key,
                    edition.info.version,
                    edition.info.read_sources,
                    edition.info.model_sources,
                    edition.evidence_digest,
                    edition.passages,
                ),
            )
            await db.executemany(
                "INSERT INTO timeline_album_inputs(scope_key,event_id) VALUES(?,?)",
                [(self.key, event_id) for event_id in edition.inputs],
            )

    async def remove(self, version: str) -> None:
        async with sqlite_transaction_async(self.path) as db:
            cursor = await db.execute(
                "DELETE FROM timeline_album_editions WHERE scope_key=? AND version=?",
                (self.key, version),
            )
            if cursor.rowcount != 1:
                raise HistoryChanged
