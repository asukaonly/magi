"""Check visible cover owners separately from physical file ownership."""

from __future__ import annotations

from pathlib import Path

from ...core.sqlite import sqlite_connection_async, sqlite_transaction_async
from ..l2.experiences.experience_sources import _active_experience_predicate, _draft_row_is_active
from ..manual_entries.asset_ports import asset_io
from ..manual_entries.asset_store import ManualEntryAssetStore
from ..source_event_governance import source_occurrence_visible_predicate


class SqliteAssetReferenceRepository:
    def __init__(self, db_path: str, *, media_root: Path | None = None) -> None:
        self._path = db_path
        self._assets = ManualEntryAssetStore(media_root=media_root) if media_root else None

    async def is_visible_reference(self, asset_ref: str) -> bool:
        """A hidden, rejected or withdrawn owner cannot grant an asset read."""
        visibility = source_occurrence_visible_predicate(
            "entry.event_at", barrier_alias="manual_asset_forget_range"
        )
        async with sqlite_connection_async(self._path) as db:
            await db.execute("BEGIN")
            rows = await db.execute_fetchall(
                f"""SELECT 1 FROM manual_entries AS entry
                WHERE entry.deleted_at IS NULL AND entry.delete_requested_at IS NULL
                  AND (entry.pending_l1_event_id IS NULL OR entry.pending_l1_predecessor_event_id IS NULL)
                  AND EXISTS (SELECT 1 FROM json_each(CASE WHEN json_valid(entry.attachments_json)
                    THEN entry.attachments_json ELSE '[]' END) attachment WHERE CAST(attachment.value AS TEXT)=?)
                  AND {visibility}
                UNION ALL SELECT 1 FROM experiences AS x
                WHERE x.status='active' AND x.user_cover_asset_ref=? AND {_active_experience_predicate("x")}
                LIMIT 1""",
                (asset_ref, asset_ref),
            )
            if rows:
                return True
            drafts = await db.execute_fetchall(
                f"""SELECT d.* FROM experience_drafts AS d
                   WHERE d.status='editing' AND d.user_cover_asset_ref=?
                     AND (d.target_experience_id IS NULL OR EXISTS (
                         SELECT 1 FROM experiences AS target WHERE target.experience_id=d.target_experience_id
                           AND target.status='active' AND {_active_experience_predicate("target")}
                     ))""",
                (asset_ref,),
            )
            for draft in drafts:
                if await _draft_row_is_active(db, draft):
                    return True
            return False

    async def reclaim_displaced_covers(self) -> None:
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
