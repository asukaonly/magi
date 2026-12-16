"""SQLite archive batches and their physical lifecycle."""

from __future__ import annotations

import asyncio
import json
import os
import re
import stat
from collections.abc import AsyncGenerator, Mapping
from typing import Any

from magi_plugin_sdk.fs import list_managed_directory_names, path_is_link, remove_managed_file

from ...core.async_cleanup import finish_cleanup
from ...core.sqlite import SqliteProfile, sqlite_transaction_async
from .retirement import discard_partial_transfers, verify_transfer
from ..embedding.ports import LocalVector
from .vectors import RetainedSource, RetainedVectors
from .sqlite_rebuild import projection_batches, publish_retained_vectors
from .sqlite_vectors import batch_day, encode_blocks, read_local
from .reader import ArchiveReader
from .schema import ARCHIVE_SCHEMA_SQL, DEVICE_INDEX_SQL


_MEMORY_ARCHIVE_FILE_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}\.db(?:-wal|-shm|-journal)?$")


class SqliteArchiveRepository(ArchiveReader):
    """Commit retained rows before the coordinator retires their active revisions."""

    async def read_vectors(
        self, versions: Mapping[str, float], *, profile_id: str, dimension: int,
    ) -> dict[str, list[LocalVector]]:
        return await asyncio.to_thread(read_local, self._archive_dir, versions, profile_id, dimension)

    def projection_batches(self) -> AsyncGenerator[list[RetainedSource], None]:
        return projection_batches(self._archive_dir, self._memory_db_path)

    async def publish_retained_vectors(
        self, sources: list[RetainedSource], vectors: RetainedVectors,
    ) -> None:
        await publish_retained_vectors(self._archive_dir, self._memory_db_path, sources, vectors)

    async def write_events(
        self, events: list[dict[str, Any]], *, archived_at: float, vectors: RetainedVectors | None,
    ) -> None:
        if not events:
            return
        archive_date = batch_day(archived_at)
        archive_db_path = self._archive_dir / f"{archive_date}.db"
        if self._archive_dir.is_symlink() or archive_db_path.is_symlink():
            raise OSError("Archive batch unavailable")
        async with sqlite_transaction_async(archive_db_path, profile=SqliteProfile(synchronous="FULL")) as db:
            for statement in ARCHIVE_SCHEMA_SQL["archived_l1_events"]:
                await db.execute(statement)
            blocks = encode_blocks(vectors) if vectors else []
            if blocks:
                for statement in DEVICE_INDEX_SQL["retained_vectors"]:
                    await db.execute(statement)
            # REPLACE does not fire delete triggers with recursive triggers off.
            # Delete explicitly, including when a replacement has no vectors.
            await db.executemany("DELETE FROM archived_l1_events WHERE event_id=?",
                                 [(event["event_id"],) for event in events])
            await db.executemany(
                """
                INSERT INTO archived_l1_events (
                    event_id, archived_date, archived_at, event_timestamp,
                    event_type, source, session_id, user_id, payload_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [(
                    event["event_id"],
                    archive_date,
                    float(archived_at),
                    float(event["timestamp"]),
                    str(event.get("event_type") or "unknown"),
                    str(event.get("source") or "unknown"),
                    event.get("session_id"),
                    event.get("user_id"),
                    json.dumps(event, ensure_ascii=False, separators=(",", ":")),
                ) for event in events],
            )

            if blocks:
                if not {row[0] for row in blocks}.issubset({event["event_id"] for event in events}):
                    raise ValueError("Vector block has no archived original")
                await db.executemany("INSERT INTO retained_vectors VALUES (?,?,?,?,?)", blocks)

    async def verify_transfer(self, events: list[dict[str, Any]], *, archived_at: float) -> None:
        await asyncio.to_thread(verify_transfer, self._archive_dir, events, archived_at)

    async def discard_partial_transfers(self, event_ids: list[str]) -> None:
        await finish_cleanup(asyncio.to_thread(discard_partial_transfers, self._archive_dir, event_ids))

    async def write_summaries(self, payloads: list[dict[str, Any]], *, archived_at: float) -> None:
        if not payloads:
            return
        archive_date = batch_day(archived_at)
        archive_db_path = self._archive_dir / f"{archive_date}.db"
        async with sqlite_transaction_async(archive_db_path, profile="mixed") as db:
            for statement in ARCHIVE_SCHEMA_SQL["archived_l3_summaries"]:
                await db.execute(statement)
            await db.executemany(
                """
                INSERT OR REPLACE INTO archived_l3_summaries (
                    summary_id, archived_date, archived_at, period_start,
                    period_end, summary_type, summary_category, payload_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [(
                    summary["summary_id"],
                    archive_date,
                    float(archived_at),
                    float(summary.get("period_start", archived_at)),
                    float(summary.get("period_end", archived_at)),
                    str(summary.get("summary_type") or "unknown"),
                    str(summary.get("summary_category") or "unknown"),
                    json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
                ) for payload in payloads if (summary := payload.get("summary")) and summary.get("summary_id")],
            )

    async def clear(self) -> None:
        await self.close()
        self._ensure_real_archive_directory()
        for name in list_managed_directory_names(self._archive_dir):
            if _MEMORY_ARCHIVE_FILE_PATTERN.fullmatch(name):
                remove_managed_file(self._archive_dir / name)

    def _ensure_real_archive_directory(self) -> None:
        """Replace an archive-directory link or file without entering its target."""

        try:
            archive_stat = os.lstat(self._archive_dir)
        except FileNotFoundError:
            archive_stat = None
        if archive_stat is not None:
            if path_is_link(self._archive_dir, path_stat=archive_stat) or not stat.S_ISDIR(
                archive_stat.st_mode
            ):
                remove_managed_file(self._archive_dir)
        self._archive_dir.mkdir(parents=True, exist_ok=True)
