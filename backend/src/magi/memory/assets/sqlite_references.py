"""Check visible cover owners separately from physical file ownership."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
import json
from pathlib import Path
import sqlite3

from ...core.async_cleanup import finish_cleanup
from ...core.logger import get_logger
from ...core.sqlite import sqlite_connection_async, sqlite_transaction_async
from ..application_errors import MemoryApplicationError
from ..l2.experiences.curation_reader import ExperienceReader
from ..personal_history import HistoryChanged, PersonalHistory
from ..manual_entries.asset_ports import asset_io
from ..manual_entries.asset_store import ManualEntryAssetStore
from ..source_event_governance import source_occurrence_visible_predicate


logger = get_logger("magi.memory.assets")


class SqliteAssetReferenceRepository:
    def __init__(self, db_path: str, *, media_root: Path | None = None) -> None:
        self._path = db_path
        self._uploads = asyncio.Lock()
        self._assets = ManualEntryAssetStore(media_root=media_root) if media_root else None

    async def is_visible_reference(self, asset_ref: str, *, history: PersonalHistory) -> bool:
        """One currently authorized owner suffices even if others are hidden or private."""
        visibility = source_occurrence_visible_predicate(
            "entry.event_at", barrier_alias="manual_asset_forget_range"
        )
        async with sqlite_connection_async(self._path) as db:
            await db.execute("BEGIN")
            manual = await db.execute_fetchall(
                f"""SELECT entry.l1_event_id FROM manual_entries AS entry
                WHERE entry.deleted_at IS NULL AND entry.delete_requested_at IS NULL
                  AND (entry.pending_l1_event_id IS NULL OR entry.pending_l1_predecessor_event_id IS NULL)
                  AND EXISTS (SELECT 1 FROM json_each(CASE WHEN json_valid(entry.attachments_json)
                    THEN entry.attachments_json ELSE '[]' END) attachment WHERE CAST(attachment.value AS TEXT)=?)
                  AND {visibility}""",
                (asset_ref,),
            )
            if manual and history.client_id == "local-owner":
                return True
            candidates = await db.execute_fetchall(
                """SELECT experience_id,0 FROM experiences
                       WHERE status='active' AND user_cover_asset_ref=? AND owner_id=?
                   UNION ALL SELECT draft_id,1 FROM experience_drafts
                       WHERE status='editing' AND user_cover_asset_ref=? AND owner_id=?""",
                (asset_ref, history.user_id, asset_ref, history.user_id),
            )

        try:
            linked = [row[0] for row in manual if row[0]]
            if linked and await history.originals(linked):
                return True
            if not candidates or not getattr(history.memory, "l2", None):
                return False
            reader = ExperienceReader(history)
            for key, draft in candidates:
                try:
                    if draft:
                        item = await reader.draft(key)
                        if item["target_experience_id"]:
                            await reader.detail(item["target_experience_id"])
                    else:
                        item = await reader.detail(key)
                except MemoryApplicationError:
                    continue
                if item["user_cover_asset_ref"] == asset_ref:
                    return True
        except HistoryChanged:
            return False
        return False

    async def can_attach(self, asset_refs: list[str], *, history: PersonalHistory) -> bool:
        """A known file name alone cannot grant a new owner to a restricted cover."""
        async with sqlite_connection_async(self._path) as db:
            protected = await db.execute_fetchall(
                """WITH covers(ref) AS (
                    SELECT user_cover_asset_ref FROM experiences
                    UNION SELECT user_cover_asset_ref FROM experience_drafts
                    UNION SELECT asset_ref FROM experience_cover_reclaims
                )
                SELECT ref FROM covers WHERE ref IN (SELECT value FROM json_each(?))
                    AND NOT EXISTS (
                        SELECT 1 FROM timeline_cover_preferences
                        WHERE mode='asset' AND source IN ('current_period','custom_upload') AND asset_ref=ref
                    )""",
                (json.dumps(asset_refs),),
            )
        for row in protected:
            if not await self.is_visible_reference(row[0], history=history):
                return False
        return True

    @asynccontextmanager
    async def cover_upload(self, data: bytes, *, content_type: str) -> AsyncIterator[str]:
        """Reserve cleanup before writing, including cancellation or a conflicting edit."""
        if self._assets is None:
            raise MemoryApplicationError(reason="unavailable", detail="Image storage is unavailable")
        ref = await asset_io(self._assets.reference_for, data, content_type=content_type)
        async with self._uploads:
            async with sqlite_transaction_async(self._path) as db:
                await db.execute(
                    "INSERT OR IGNORE INTO experience_cover_reclaims(asset_ref) VALUES (?)", (ref,)
                )
            try:
                stored = await asset_io(self._assets.store_bytes, data, content_type=content_type)
                yield stored
            finally:
                try:
                    await finish_cleanup(self._drain_reclaims())
                except (OSError, RuntimeError, sqlite3.DatabaseError) as exc:
                    logger.warning("Deferred cover cleanup", error_type=type(exc).__name__)

    async def reclaim_displaced_covers(self) -> None:
        """Keep maintenance from reclaiming uncommitted equal-content uploads."""
        async with self._uploads:
            await self._drain_reclaims()

    async def _drain_reclaims(self) -> None:
        """Drain durable reclaims while serializing each owner recheck with writers."""
        if self._assets is None:
            return
        while True:
            async with sqlite_transaction_async(self._path) as db:
                await db.execute("BEGIN IMMEDIATE")
                rows = await db.execute_fetchall(
                    "SELECT asset_ref FROM experience_cover_reclaims ORDER BY asset_ref LIMIT 64"
                )
                for row in rows:
                    ref = str(row[0])
                    retained = await db.execute_fetchall(
                        """SELECT 1 FROM experiences WHERE status!='invalidated' AND user_cover_asset_ref=?
                           UNION ALL SELECT 1 FROM experience_drafts WHERE status='editing' AND user_cover_asset_ref=?
                           UNION ALL SELECT 1 FROM timeline_cover_preferences WHERE mode='asset' AND asset_ref=?
                           UNION ALL SELECT 1 FROM episodes WHERE status!='invalidated' AND representative_asset_ref=?
                           UNION ALL SELECT 1 FROM manual_entries AS entry, json_each(entry.attachments_json) AS asset
                               WHERE entry.deleted_at IS NULL AND asset.value=?
                           LIMIT 1""",
                        (ref, ref, ref, ref, ref),
                    )
                    if not retained:
                        await asset_io(self._assets.remove, ref)
                    await db.execute("DELETE FROM experience_cover_reclaims WHERE asset_ref=?", (ref,))
                if len(rows) < 64:
                    return
