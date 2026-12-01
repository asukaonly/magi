"""Draft and chapter persistence for L2 experiences."""

from __future__ import annotations

import json
import math
import time
from typing import Any, Iterable

import aiosqlite

from ....core.sqlite import sqlite_connection_async, sqlite_transaction_async
from ...source_event_governance import (
    normalize_source_event_ids,
)
from ..storage.database import CognitionDatabase
from .codec import (
    experience_chapter_row_to_dict,
    experience_draft_row_to_dict,
)
from .experience_rows import (
    _DRAFT_JSON_FIELDS,
    _DRAFT_STATUSES,
    _write_experience_chapters,
)
from .experience_sources import (
    _assert_draft_sources_are_active,
    _draft_row_is_active,
    _experience_row_is_active,
)
from .source_event_forgetting import (
    delete_experience_drafts_for_source_events,
)


class ExperienceDraftRepository:
    """Draft and chapter persistence for L2 experiences."""

    def __init__(self, database: CognitionDatabase) -> None:
        self._database = database

    async def forget_experience_drafts_for_source_events(
        self,
        event_ids: Iterable[str],
    ) -> int:
        """Delete drafts whose copied evidence includes deleted source events."""
        normalized = normalize_source_event_ids(event_ids)
        if not normalized:
            return 0
        await self._database.initialize()
        async with sqlite_connection_async(self._database.db_path) as db:
            await db.execute("BEGIN IMMEDIATE")
            try:
                deleted = await delete_experience_drafts_for_source_events(
                    db,
                    event_ids=normalized,
                )
                await db.commit()
            except Exception:
                await db.rollback()
                raise
        return deleted

    async def create_experience_draft(
        self,
        *,
        draft_id: str,
        query_text: str,
        title: str,
        one_sentence_review: str,
        time_start: float,
        time_end: float,
        chapters: list[dict[str, Any]],
        possible_evidence: list[dict[str, Any]],
        excluded_evidence: list[dict[str, Any]] | None = None,
        status: str = "editing",
    ) -> str:
        """Persist one user-editable experience draft."""
        if status not in _DRAFT_STATUSES:
            raise ValueError(f"Unsupported experience draft status: {status}")
        if not draft_id.strip() or not query_text.strip() or not title.strip():
            raise ValueError("Experience draft id, query, and title are required")
        now = time.time()
        await self._database.initialize()
        async with sqlite_connection_async(self._database.db_path) as db:
            await db.execute("BEGIN IMMEDIATE")
            try:
                await _assert_draft_sources_are_active(
                    db,
                    chapters=chapters,
                    possible_evidence=possible_evidence,
                    excluded_evidence=excluded_evidence or [],
                )
                await db.execute(
                    """
                    INSERT INTO experience_drafts(
                        draft_id, status, query_text, title, one_sentence_review,
                        time_start, time_end, chapters_json, possible_evidence_json,
                        excluded_evidence_json, created_experience_id, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?)
                    """,
                    (
                        draft_id,
                        status,
                        query_text.strip(),
                        title.strip(),
                        one_sentence_review.strip(),
                        float(time_start),
                        float(time_end),
                        json.dumps(chapters, ensure_ascii=False),
                        json.dumps(possible_evidence, ensure_ascii=False),
                        json.dumps(excluded_evidence or [], ensure_ascii=False),
                        now,
                        now,
                    ),
                )
                await db.commit()
            except BaseException:
                await db.rollback()
                raise
        return draft_id

    async def get_experience_draft(self, *, draft_id: str) -> dict[str, Any] | None:
        """Return one experience draft."""
        await self._database.initialize()
        async with sqlite_connection_async(self._database.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                "SELECT * FROM experience_drafts WHERE draft_id = ?",
                (draft_id,),
            ) as cursor:
                row = await cursor.fetchone()
            if row is not None and not await _draft_row_is_active(db, row):
                row = None
        return experience_draft_row_to_dict(row) if row else None

    async def list_experience_drafts(
        self,
        *,
        status: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        """List experience drafts ordered by latest edit."""
        await self._database.initialize()
        query = "SELECT * FROM experience_drafts WHERE 1=1"
        args: list[Any] = []
        if status:
            if status not in _DRAFT_STATUSES:
                raise ValueError(f"Unsupported experience draft status: {status}")
            query += " AND status = ?"
            args.append(status)
        query += " ORDER BY updated_at DESC"
        async with sqlite_connection_async(self._database.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(query, tuple(args)) as cursor:
                rows = await cursor.fetchall()
            active_rows = [row for row in rows if await _draft_row_is_active(db, row)]
        page = active_rows[max(0, int(offset)) : max(0, int(offset)) + max(1, int(limit))]
        return [experience_draft_row_to_dict(row) for row in page]

    async def update_experience_draft(
        self,
        *,
        draft_id: str,
        expected_updated_at: float | None = None,
        expected_status: str | None = None,
        **updates: Any,
    ) -> bool:
        """Update editable draft fields, optionally guarded by its timestamp."""
        if not updates:
            return False
        return await self._write_experience_draft(
            draft_id=draft_id, expected_updated_at=expected_updated_at,
            expected_status=expected_status, **updates,
        ) is not None

    async def edit_experience_draft(
        self, *, draft_id: str, expected_updated_at: float, **updates: Any,
    ) -> dict[str, Any] | None:
        """Return an atomic receipt for a conditional user edit."""
        return await self._write_experience_draft(
            draft_id=draft_id, expected_updated_at=expected_updated_at,
            expected_status="editing", **updates,
        )

    async def _write_experience_draft(
        self, *, draft_id: str, expected_updated_at: float | None,
        expected_status: str | None, **updates: Any,
    ) -> dict[str, Any] | None:
        allowed = {
            "status",
            "query_text",
            "title",
            "one_sentence_review",
            "time_start",
            "time_end",
            "chapters",
            "possible_evidence",
            "excluded_evidence",
            "user_cover_asset_ref",
            "created_experience_id",
        }
        invalid = set(updates) - allowed
        if invalid:
            raise ValueError(f"Unsupported experience draft fields: {sorted(invalid)}")
        if "status" in updates and updates["status"] not in _DRAFT_STATUSES:
            raise ValueError(f"Unsupported experience draft status: {updates['status']}")
        reference_updates = {key: updates[key] for key in _DRAFT_JSON_FIELDS if key in updates}
        columns: list[str] = []
        values: list[Any] = []
        for key, value in updates.items():
            columns.append(f"{_DRAFT_JSON_FIELDS.get(key, key)} = ?")
            values.append(
                json.dumps(value, ensure_ascii=False) if key in _DRAFT_JSON_FIELDS else value
            )
        await self._database.initialize()
        async with sqlite_connection_async(self._database.db_path) as db:
            await db.execute("BEGIN IMMEDIATE")
            try:
                async with db.execute(
                    """
                    SELECT *
                    FROM experience_drafts WHERE draft_id = ?
                    """,
                    (draft_id,),
                ) as current_cursor:
                    current = await current_cursor.fetchone()
                if current is None:
                    await db.rollback()
                    return None
                if (
                    (expected_updated_at is not None and current["updated_at"] != expected_updated_at)
                    or (expected_status is not None and current["status"] != expected_status)
                ):
                    await db.rollback()
                    return None
                try:
                    reference_fields = {
                        key: json.loads(current[column]) for key, column in _DRAFT_JSON_FIELDS.items()
                    }
                except (TypeError, json.JSONDecodeError) as exc:
                    raise ValueError("Experience draft evidence is malformed") from exc
                reference_fields.update(reference_updates)
                await _assert_draft_sources_are_active(db, **reference_fields)
                if columns:
                    columns.append("updated_at = ?")
                    values.extend([max(time.time(), math.nextafter(current["updated_at"], math.inf)), draft_id])
                    await db.execute(
                        f"UPDATE experience_drafts SET {', '.join(columns)} WHERE draft_id = ?",
                        tuple(values),
                    )
                async with db.execute("SELECT * FROM experience_drafts WHERE draft_id = ?", (draft_id,)) as cursor:
                    snapshot = experience_draft_row_to_dict(await cursor.fetchone())
                await db.commit()
            except BaseException:
                await db.rollback()
                raise
        return snapshot

    async def replace_experience_chapters(
        self,
        *,
        experience_id: str,
        chapters: list[dict[str, Any]],
        expected_status: str | None = None,
    ) -> bool:
        """Replace the user-facing chapter structure for an experience."""
        now = time.time()
        await self._database.initialize()
        async with sqlite_transaction_async(self._database.db_path) as db:
            if expected_status is not None:
                async with db.execute(
                    """
                    SELECT 1 FROM experiences
                    WHERE experience_id = ? AND status = ?
                    """,
                    (experience_id, expected_status),
                ) as cursor:
                    if await cursor.fetchone() is None:
                        return False
            if not await _experience_row_is_active(
                db,
                experience_id=experience_id,
                require_derivable=True,
            ):
                raise ValueError(f"Experience sources are no longer active: {experience_id}")
            await _assert_draft_sources_are_active(
                db,
                chapters=chapters,
                possible_evidence=[],
                excluded_evidence=[],
            )
            await _write_experience_chapters(db, experience_id=experience_id, chapters=chapters, now=now)
        return True

    async def list_experience_chapters(self, *, experience_id: str) -> list[dict[str, Any]]:
        """List the durable chapter structure for an experience."""
        await self._database.initialize()
        async with sqlite_connection_async(self._database.db_path) as db:
            db.row_factory = aiosqlite.Row
            if not await _experience_row_is_active(db, experience_id=experience_id):
                return []
            async with db.execute(
                """
                SELECT * FROM experience_chapters AS chapter
                WHERE chapter.experience_id = ?
                ORDER BY position ASC
                """,
                (experience_id,),
            ) as cursor:
                rows = await cursor.fetchall()
        return [experience_chapter_row_to_dict(row) for row in rows]
