"""SQLite archive batches and their physical lifecycle."""

from __future__ import annotations

import json
import os
import re
import stat
from datetime import datetime, timezone
from typing import Any

from magi_plugin_sdk.fs import list_managed_directory_names, path_is_link, remove_managed_file

from ...core.sqlite import sqlite_transaction_async
from .reader import ArchiveReader
from .schema import ARCHIVE_SCHEMA_SQL


_MEMORY_ARCHIVE_FILE_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}\.db(?:-wal|-shm|-journal)?$")


class SqliteArchiveRepository(ArchiveReader):
    """Commit retained rows before the coordinator retires their active revisions."""

    async def write_events(self, events: list[dict[str, Any]], *, archived_at: float) -> None:
        if not events:
            return
        archive_date = datetime.fromtimestamp(archived_at, tz=timezone.utc).strftime("%Y-%m-%d")
        archive_db_path = self._archive_dir / f"{archive_date}.db"
        async with sqlite_transaction_async(archive_db_path, profile="mixed") as db:
            for statement in ARCHIVE_SCHEMA_SQL["archived_l1_events"]:
                await db.execute(statement)
            await db.executemany(
                """
                INSERT OR REPLACE INTO archived_l1_events (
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

    async def write_summaries(self, payloads: list[dict[str, Any]], *, archived_at: float) -> None:
        if not payloads:
            return
        archive_date = datetime.fromtimestamp(archived_at, tz=timezone.utc).strftime("%Y-%m-%d")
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
