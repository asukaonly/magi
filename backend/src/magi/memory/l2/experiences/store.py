"""Persistence and membership of accepted L2 experiences."""

from __future__ import annotations

import json
from typing import Any, Iterable

import aiosqlite

from ....core.sqlite import sqlite_connection_async
from ...source_event_governance import normalize_source_event_ids
from ..storage.database import CognitionDatabase
from .codec import (
    experience_chapter_row_to_dict,
    experience_member_row_to_dict,
    experience_row_to_dict,
)
from .experience_sources import (
    _DERIVABLE_EXPERIENCE_STATUSES,
    _active_episode_reference_predicate,
    _active_experience_predicate,
    _active_member_predicate,
    _assert_source_reference_is_active,
    _experience_row_is_active,
    _experience_source_seed_is_active,
)
from .source_event_forgetting import delete_experience_drafts_for_source_events


class ExperienceRepository:
    """Read confirmed experience records and enforce source withdrawals."""

    def __init__(self, database: CognitionDatabase) -> None:
        self._database = database

    async def summary_sources_are_active(
        self,
        *,
        db: aiosqlite.Connection,
        experience_id: str | None,
        episode_ids: Iterable[str],
    ) -> bool:
        """Check summary sources inside the caller's write transaction."""
        normalized_episode_ids = tuple(
            dict.fromkeys(
                str(episode_id).strip() for episode_id in episode_ids if str(episode_id).strip()
            )
        )
        normalized_experience_id = str(experience_id or "").strip()
        if normalized_experience_id:
            async with db.execute(
                f"""
                SELECT 1 FROM experiences AS experience
                WHERE experience.experience_id = ? AND experience.status = 'active'
                  AND experience.review_rejected = 0 AND experience.owner_id = ''
                  AND {_active_experience_predicate("experience")}
                """,
                (normalized_experience_id,),
            ) as cursor:
                if await cursor.fetchone() is None:
                    return False
        if not normalized_episode_ids:
            return True

        episode_json = json.dumps(
            normalized_episode_ids,
            ensure_ascii=False,
            separators=(",", ":"),
        )
        active_episode_predicate = _active_episode_reference_predicate("episode.episode_id")
        if normalized_experience_id:
            query = f"""
                SELECT COUNT(DISTINCT episode.episode_id)
                FROM episodes AS episode
                JOIN experience_members AS member
                  ON member.member_type = 'episode'
                 AND member.member_id = episode.episode_id
                WHERE episode.status = 'active'
                  AND {active_episode_predicate}
                  AND member.experience_id = ?
                  AND member.role != 'excluded'
                  AND episode.episode_id IN (
                      SELECT CAST(value AS TEXT) FROM json_each(?)
                  )
            """
            args: tuple[Any, ...] = (normalized_experience_id, episode_json)
        else:
            query = f"""
                SELECT COUNT(DISTINCT episode.episode_id)
                FROM episodes AS episode
                WHERE episode.status = 'active'
                  AND {active_episode_predicate}
                  AND episode.episode_id IN (
                      SELECT CAST(value AS TEXT) FROM json_each(?)
                  )
            """
            args = (episode_json,)
        async with db.execute(query, args) as cursor:
            row = await cursor.fetchone()
        return bool(row and int(row[0]) == len(normalized_episode_ids))

    async def validate_experience_sources(
        self,
        *,
        episode_ids: Iterable[str] = (),
        event_ids: Iterable[str] = (),
    ) -> None:
        """Fail when selected evidence is terminal or globally forgotten."""
        await self._database.initialize()
        async with sqlite_connection_async(self._database.db_path) as db:
            await db.execute("BEGIN IMMEDIATE")
            try:
                for episode_id in dict.fromkeys(str(item).strip() for item in episode_ids):
                    if episode_id:
                        await _assert_source_reference_is_active(
                            db,
                            ref_type="episode",
                            ref_id=episode_id,
                        )
                for event_id in dict.fromkeys(str(item).strip() for item in event_ids):
                    if event_id:
                        await _assert_source_reference_is_active(
                            db,
                            ref_type="event",
                            ref_id=event_id,
                        )
                await db.commit()
            except BaseException:
                await db.rollback()
                raise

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

    async def get_experience(self, *, experience_id: str) -> dict[str, Any] | None:
        """Return one experience by ID."""
        await self._database.initialize()
        async with sqlite_connection_async(self._database.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                f"""
                SELECT * FROM experiences AS experience
                WHERE experience.experience_id = ?
                  AND {_active_experience_predicate("experience")}
                """,
                (experience_id,),
            ) as cursor:
                row = await cursor.fetchone()
            if (
                row is not None
                and str(row["status"] or "") in _DERIVABLE_EXPERIENCE_STATUSES
                and not await _experience_source_seed_is_active(db, row)
            ):
                row = None
        if row is None:
            return None
        experience = experience_row_to_dict(row)
        experience["chapters"] = await self.list_experience_chapters(experience_id=experience_id)
        return experience

    async def list_experiences(
        self,
        *,
        status: str | None = None,
        statuses: list[str] | None = None,
        time_start: float | None = None,
        time_end: float | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        """List experiences with optional status and time-window filters."""
        await self._database.initialize()
        query = f"""
            SELECT * FROM experiences AS experience
            WHERE {_active_experience_predicate("experience")}
        """
        args: list[Any] = []
        if status:
            query += " AND status = ?"
            args.append(status)
        if statuses:
            placeholders = ", ".join("?" for _ in statuses)
            query += f" AND status IN ({placeholders})"
            args.extend(statuses)
        if time_start is not None:
            query += " AND time_end >= ?"
            args.append(time_start)
        if time_end is not None:
            query += " AND time_start <= ?"
            args.append(time_end)
        query += " ORDER BY time_start DESC, time_end DESC"

        async with sqlite_connection_async(self._database.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(query, tuple(args)) as cursor:
                rows = await cursor.fetchall()
            active_rows = [
                row
                for row in rows
                if str(row["status"] or "") not in _DERIVABLE_EXPERIENCE_STATUSES
                or await _experience_source_seed_is_active(db, row)
            ]
        page = active_rows[max(0, int(offset)) : max(0, int(offset)) + max(1, int(limit))]
        return [experience_row_to_dict(row) for row in page]

    async def linked_experiences(
        self, *, owner: str, event_ids: list[str], experience_ids: list[str], limit: int,
    ) -> list[dict[str, Any]]:
        """Resolve selected IDs or visible originals to current, complete event memberships."""
        if not owner or not (event_ids or experience_ids):
            return []
        await self._database.initialize()
        async with sqlite_connection_async(self._database.db_path) as db:
            db.row_factory = aiosqlite.Row
            rows = await db.execute_fetchall(
                f"""SELECT x.*,
                    (SELECT json_group_array(m.member_id) FROM experience_members m
                     WHERE m.experience_id=x.experience_id AND m.role!='excluded'
                       AND m.member_type='event') AS ids,
                    (SELECT count(*) FROM experience_dependencies d
                     WHERE d.experience_id=x.experience_id AND d.field='review') AS review_count
                    FROM experiences x WHERE x.status='active' AND x.owner_id=?
                    AND (x.experience_id IN (SELECT value FROM json_each(?)) OR x.experience_id IN (
                        SELECT experience_id FROM experience_members
                        WHERE member_type='event' AND role!='excluded'
                          AND member_id IN (SELECT value FROM json_each(?))
                    )) AND {_active_experience_predicate("x")}
                    AND NOT EXISTS (SELECT 1 FROM experience_members m WHERE m.experience_id=x.experience_id
                        AND m.role!='excluded' AND m.member_type!='event')
                    AND NOT EXISTS (SELECT 1 FROM experience_dependencies d
                        WHERE d.experience_id=x.experience_id AND NOT EXISTS (
                            SELECT 1 FROM experience_members m WHERE m.experience_id=x.experience_id
                            AND m.member_type='event' AND m.member_id=d.event_id AND m.role!='excluded'))
                    ORDER BY x.user_pinned DESC, x.time_end DESC, x.experience_id LIMIT ?""",
                (owner, json.dumps(experience_ids), json.dumps(event_ids), limit),
            )
        items = []
        for row in rows:
            ids = sorted(json.loads(row["ids"]))
            if ids and len(ids) == row["source_event_count"]:
                item = experience_row_to_dict(row)
                if row["review_count"] != len(ids) or item["review_rejected"] or item["user_note"]:
                    item["magi_interpretation"] = None
                items.append({**item, "source_event_ids": ids})
        return items

    async def list_experience_members(
        self, *, experience_id: str, limit: int = 500
    ) -> list[dict[str, Any]]:
        """List source memberships for an experience."""
        await self._database.initialize()
        async with sqlite_connection_async(self._database.db_path) as db:
            db.row_factory = aiosqlite.Row
            if not await _experience_row_is_active(db, experience_id=experience_id):
                return []
            async with db.execute(
                f"""
                SELECT * FROM experience_members AS member
                WHERE member.experience_id = ?
                  AND {_active_member_predicate("member")}
                ORDER BY added_at ASC
                LIMIT ?
                """,
                (experience_id, limit),
            ) as cursor:
                rows = await cursor.fetchall()
        return [experience_member_row_to_dict(row) for row in rows]

    async def count_experience_members(self, *, experience_id: str) -> int:
        """Count non-excluded source memberships for an experience."""
        await self._database.initialize()
        async with sqlite_connection_async(self._database.db_path) as db:
            if not await _experience_row_is_active(db, experience_id=experience_id):
                return 0
            async with db.execute(
                f"""
                SELECT COUNT(*) FROM experience_members AS member
                WHERE member.experience_id = ? AND member.role != 'excluded'
                  AND {_active_member_predicate("member")}
                """,
                (experience_id,),
            ) as cursor:
                row = await cursor.fetchone()
        return int(row[0]) if row else 0


__all__ = ["ExperienceRepository"]
