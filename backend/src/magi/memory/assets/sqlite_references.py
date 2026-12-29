"""Authorize managed image references and release objects no owner retains."""

from __future__ import annotations

import asyncio
from collections import Counter
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
import json
import sqlite3
import time

from ...core.async_cleanup import finish_cleanup
from ...core.logger import get_logger
from ...core.sqlite import sqlite_connection_async, sqlite_transaction_async
from ..application_errors import MemoryApplicationError
from ..l2.experiences.curation_reader import ExperienceReader
from ..personal_history import HistoryChanged, PersonalHistory
from ..manual_entries.asset_ports import ImageAssetRepository, asset_io
from ..source_event_governance import source_occurrence_visible_predicate


logger = get_logger("magi.memory.assets")
_UPLOAD_LIFETIME_SECONDS = 24 * 60 * 60


class SqliteAssetReferenceRepository:
    def __init__(self, db_path: str, *, assets: ImageAssetRepository | None = None) -> None:
        self._path = db_path
        self._uploads = asyncio.Lock()
        self._claims: Counter[str] = Counter()
        self._assets = assets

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
                  AND NOT EXISTS (SELECT 1 FROM timeline_seals WHERE entry_id=entry.entry_id)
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
            if linked and await history.originals(linked, include_archived=True):
                return True
            if not candidates or not getattr(history.memory, "l2", None):
                return False
            reader = ExperienceReader(history)
            for key, draft in candidates:
                try:
                    if draft:
                        item = await reader.draft(key)
                    else:
                        item = await reader.detail(key)
                except MemoryApplicationError:
                    continue
                if item["user_cover_asset_ref"] == asset_ref:
                    return True
        except HistoryChanged:
            return False
        return False

    async def stage_upload(self, data: bytes, *, content_type: str, client_id: str) -> str:
        """Reserve the object before writing so even an interrupted upload expires."""
        if self._assets is None or not client_id:
            raise MemoryApplicationError(reason="unavailable", detail="Image storage is unavailable")
        ref = await asset_io(self._assets.reference_for, data, content_type=content_type)
        async with self._uploads:
            async with sqlite_transaction_async(self._path) as db:
                await db.execute(
                    """INSERT INTO pending_image_uploads (asset_ref,client_id,expires_at) VALUES (?,?,?)
                       ON CONFLICT (asset_ref,client_id) DO UPDATE SET expires_at=excluded.expires_at""",
                    (ref, client_id, time.time() + _UPLOAD_LIFETIME_SECONDS),
                )
            return await asset_io(self._assets.store_bytes, data, content_type=content_type)

    @asynccontextmanager
    async def claim_attachments(self, refs: list[str], *, history: PersonalHistory) -> AsyncIterator[list[int]]:
        """Pin admitted references while their new owner is being committed.

        A manual edit may itself trigger reclamation, so never hold the
        upload lock across the caller's operation. Failed edits keep their
        device reservations until retry or expiry.
        """
        async with self._uploads:
            missing = await self._unavailable_attachments(refs, history=history)
            if not missing:
                self._claims.update(refs)
        if missing:
            yield missing
            return
        try:
            yield []
            try:
                await finish_cleanup(self._confirm_attachments(refs, client_id=history.client_id))
            except (OSError, sqlite3.DatabaseError) as exc:
                logger.warning("Deferred upload reservation cleanup", error_type=type(exc).__name__)
        finally:
            for ref in refs:
                self._claims[ref] -= 1
                if not self._claims[ref]:
                    del self._claims[ref]

    async def _unavailable_attachments(self, refs: list[str], *, history: PersonalHistory) -> list[int]:
        """Require an existing visible owner or an upload from this device."""
        async with sqlite_connection_async(self._path) as db:
            available = await db.execute_fetchall(
                """SELECT asset_ref FROM pending_image_uploads
                   WHERE client_id=? AND expires_at>? AND asset_ref IN (SELECT value FROM json_each(?))
                   UNION SELECT asset_ref FROM timeline_cover_preferences
                   WHERE mode='asset' AND (source='custom_upload' OR (? AND source='current_period'))
                     AND asset_ref IN (SELECT value FROM json_each(?))""",
                (history.client_id, time.time(), json.dumps(refs), history.client_id == "local-owner", json.dumps(refs)),
            )
        known = {row[0] for row in available}
        for ref in set(refs) - known:
            if await self.is_visible_reference(ref, history=history):
                known.add(ref)
        return [index for index, ref in enumerate(refs) if ref not in known]

    async def _confirm_attachments(self, refs: list[str], *, client_id: str) -> None:
        """Consume only this device's reservations after a successful owner write."""
        async with sqlite_transaction_async(self._path) as db:
            await db.execute(
                "DELETE FROM pending_image_uploads WHERE client_id=? AND asset_ref IN (SELECT value FROM json_each(?))",
                (client_id, json.dumps(refs)),
            )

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

    async def reclaim_displaced_images(self) -> None:
        """Keep maintenance from reclaiming uncommitted equal-content uploads."""
        async with self._uploads:
            await self._drain_reclaims()

    async def _drain_reclaims(self) -> None:
        """Drain durable reclaims while serializing each owner recheck with writers."""
        if self._assets is None:
            return
        after = ""
        while True:
            async with sqlite_transaction_async(self._path) as db:
                await db.execute("BEGIN IMMEDIATE")
                now = time.time()
                await db.execute(
                    """INSERT OR IGNORE INTO experience_cover_reclaims(asset_ref)
                       SELECT asset_ref FROM pending_image_uploads WHERE expires_at<=?""", (now,),
                )
                await db.execute("DELETE FROM pending_image_uploads WHERE expires_at<=?", (now,))
                rows = await db.execute_fetchall(
                    """SELECT asset_ref FROM experience_cover_reclaims
                       WHERE asset_ref>? AND asset_ref NOT IN (SELECT value FROM json_each(?))
                       ORDER BY asset_ref LIMIT 64""",
                    (after, json.dumps(list(self._claims))),
                )
                if not rows:
                    return
                refs = [row[0] for row in rows]
                # Scan each owner table once per batch, including JSON attachments.
                owner_rows = await db.execute_fetchall(
                    """WITH batch(ref) AS (SELECT value FROM json_each(?))
                       SELECT user_cover_asset_ref FROM experiences
                           WHERE status!='invalidated' AND user_cover_asset_ref IN batch
                       UNION SELECT user_cover_asset_ref FROM experience_drafts
                           WHERE status='editing' AND user_cover_asset_ref IN batch
                       UNION SELECT asset_ref FROM timeline_cover_preferences
                           WHERE mode='asset' AND asset_ref IN batch
                       UNION SELECT representative_asset_ref FROM episodes
                           WHERE status!='invalidated' AND representative_asset_ref IN batch
                       UNION SELECT asset_ref FROM pending_image_uploads WHERE asset_ref IN batch
                       UNION SELECT asset.value FROM manual_entries AS entry, json_each(entry.attachments_json) AS asset
                           WHERE entry.deleted_at IS NULL AND asset.value IN batch""",
                    (json.dumps(refs),),
                )
                retained = {row[0] for row in owner_rows}
                completed = []
                for ref in refs:
                    if ref not in retained:
                        try:
                            await self._assets.release(ref)
                        except (OSError, RuntimeError) as exc:
                            # A busy file must not block forgetting unrelated content.
                            logger.warning("Deferred image release", error_type=type(exc).__name__)
                            continue
                    completed.append((ref,))
                await db.executemany("DELETE FROM experience_cover_reclaims WHERE asset_ref=?", completed)
                after = refs[-1]
                if len(rows) < 64:
                    return
