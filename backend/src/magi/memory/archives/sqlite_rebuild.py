"""Bounded archive repair reads and conditional publication of local projections."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator
from hashlib import sha256
import json
from pathlib import Path
from typing import Any

import aiosqlite

from ..evidence import L1RetrievalScope
from ..retained_governance import blocked_source_references, history_references, source_forget_ranges
from .catalogue import MAX_PAYLOAD_BYTES, snapshot
from .ports import ArchiveGovernanceUnavailable
from .reader import _readonly
from .revisions import ArchiveRevisions
from .rows import ArchiveRows, TABLES
from .schema import DEVICE_INDEX_SQL
from .sqlite_vectors import batch_day, encode_blocks
from .vectors import RetainedSource, RetainedVectors


def _source(row: dict[str, Any], path: Path) -> RetainedSource | None:
    payload = row["payload_json"]
    if not isinstance(payload, str) or batch_day(row["archived_at"]) + ".db" != path.name:
        raise ValueError("Archive source unavailable")
    event = json.loads(payload)
    if not isinstance(event, dict) or event.get("event_id") != row["event_id"]:
        raise ValueError("Archive source identity mismatch")
    if event.get("deleted_at") is not None or (
        L1RetrievalScope.from_value(event["l1_retrieval_scope"]) is L1RetrievalScope.AUDIT_ONLY
    ):
        return None
    return RetainedSource(event, row["archived_at"], sha256(payload.encode()).digest())


async def _authorized(memory: Path, sources: list[RetainedSource]) -> list[RetainedSource]:
    if not sources:
        return []
    references = {row.key: history_references(row.event) for row in sources}
    async with _readonly(memory) as governance:
        await governance.execute("BEGIN")
        ranges = await source_forget_ranges(governance)
        blocked = await blocked_source_references(
            governance, tuple(ref for refs in references.values() for ref in refs),
        )
    if "*" in blocked:
        raise ArchiveGovernanceUnavailable("Cannot authorize retained vector repair")
    return [
        row for row in sources if blocked.isdisjoint(references[row.key])
        and not any(start <= row.event["timestamp"] <= end for start, end in ranges)
    ]


async def projection_batches(root: Path, memory: Path) -> AsyncGenerator[list[RetainedSource], None]:
    """Visit newest revisions first. Hold no SQLite snapshots while the encoder runs."""
    state = await asyncio.to_thread(snapshot, root)
    revisions = ArchiveRevisions(state.revision)
    try:
        for index, path in enumerate(state.paths):
            async with _readonly(path) as db:
                if not await db.execute_fetchall(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='archived_l1_events'"
                ):
                    continue
                before = None
                while True:
                    stream = ArchiveRows(db, TABLES["l1"], prefilter=False)
                    await db.execute("BEGIN")
                    async with stream.headers(None, None, None, before) as cursor:
                        rows = await stream.read(cursor, 32)
                    await db.rollback()
                    if not rows:
                        break
                    before = int(rows[-1]["scan_row"])
                    shadowed = await revisions.shadowed("l1", index, [row["event_id"] for row in rows])
                    yield await _authorized(memory, [
                        source for row in rows if row["event_id"] not in shadowed
                        and (source := _source(row, path)) is not None
                    ])
    finally:
        await revisions.close()


async def publish_retained_vectors(
    root: Path, memory: Path, sources: list[RetainedSource], vectors: RetainedVectors,
) -> None:
    """Replace whole blocks only if both source bytes and the retention revision still match."""
    if not sources:
        return
    day = batch_day(sources[0].archived_at)
    path = root / f"{day}.db"
    if any(batch_day(s.archived_at) != day for s in sources) or await asyncio.to_thread(
        lambda: root.is_symlink() or path.is_symlink()
    ):
        raise OSError("Archive batch unavailable")
    blocks = encode_blocks(vectors)
    expected = {row.key: (row.archived_at, row.fingerprint) for row in sources}
    if {row[0] for row in blocks} != expected.keys():
        raise ValueError("Incomplete retained vector publication")
    async with aiosqlite.connect(f"{path.absolute().as_uri()}?mode=rw", uri=True) as db:
        await db.execute("BEGIN IMMEDIATE")
        current = await db.execute_fetchall(
            """SELECT event_id, archived_at, payload_json FROM archived_l1_events
               WHERE event_id IN (SELECT value FROM json_each(?))
                 AND length(CAST(payload_json AS BLOB)) <= ?""",
            (json.dumps(list(expected)), MAX_PAYLOAD_BYTES),
        )
        if {key: (stamp, sha256(payload.encode()).digest()) for key, stamp, payload in current} != expected:
            raise RuntimeError("Retained original changed during vector repair")
        if len(await _authorized(memory, sources)) != len(sources):
            raise ArchiveGovernanceUnavailable("Retained vector authorization changed")
        for statement in DEVICE_INDEX_SQL["retained_vectors"]:
            await db.execute(statement)
        await db.executemany("INSERT OR REPLACE INTO retained_vectors VALUES (?,?,?,?,?)", blocks)
        await db.commit()
