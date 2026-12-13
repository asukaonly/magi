"""Persistence and membership of accepted L2 experiences."""

from __future__ import annotations

import json
import math
import time
from typing import Any, Iterable

import aiosqlite

from ....core.sqlite import sqlite_connection_async, sqlite_transaction_async
from ..storage.database import CognitionDatabase
from .codec import (
    experience_chapter_row_to_dict,
    experience_member_row_to_dict,
    experience_row_to_dict,
)
from .experience_drafts import (
    ExperienceDraftRepository,
)
from .experience_rows import (
    _ALLOWED_UPDATE_FIELDS,
    _EXPERIENCE_INSERT_SQL,
    _LIST_FIELDS,
    _MEMBER_ROLES,
    _MEMBER_TYPES,
    _experience_insert_values,
    _experience_member_insert_values,
    _json_list,
    _member_value,
)
from .experience_seeds import (
    ExperienceSeedRepository,
)
from .experience_sources import (
    _DERIVABLE_EXPERIENCE_STATUSES,
    _active_episode_reference_predicate,
    _active_experience_predicate,
    _active_member_predicate,
    _assert_member_sources_are_active,
    _assert_seed_is_promotable,
    _assert_seed_reference_is_active,
    _assert_source_reference_is_active,
    _experience_row_is_active,
    _experience_source_seed_is_active,
    _read_experience_counts,
)
from .models import ExperienceMemberWrite, ExperienceSeedEvidenceWrite


class ExperienceRepository:
    """Create, update, list, and curate L2 experiences."""

    def __init__(self, database: CognitionDatabase) -> None:
        self._database = database
        self.drafts = ExperienceDraftRepository(database)
        self.seeds = ExperienceSeedRepository(database)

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
        return await self.drafts.forget_experience_drafts_for_source_events(event_ids)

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
        return await self.drafts.create_experience_draft(
            draft_id=draft_id,
            query_text=query_text,
            title=title,
            one_sentence_review=one_sentence_review,
            time_start=time_start,
            time_end=time_end,
            chapters=chapters,
            possible_evidence=possible_evidence,
            excluded_evidence=excluded_evidence,
            status=status,
        )

    async def get_experience_draft(self, *, draft_id: str) -> dict[str, Any] | None:
        return await self.drafts.get_experience_draft(draft_id=draft_id)

    async def list_experience_drafts(
        self,
        *,
        status: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        return await self.drafts.list_experience_drafts(status=status, limit=limit, offset=offset)

    async def update_experience_draft(
        self,
        *,
        draft_id: str,
        expected_updated_at: float | None = None,
        expected_status: str | None = None,
        **updates: Any,
    ) -> bool:
        return await self.drafts.update_experience_draft(
            draft_id=draft_id,
            expected_updated_at=expected_updated_at,
            expected_status=expected_status,
            **updates,
        )

    async def edit_experience_draft(
        self, *, draft_id: str, expected_updated_at: float, **updates: Any,
    ) -> dict[str, Any] | None:
        return await self.drafts.edit_experience_draft(
            draft_id=draft_id,
            expected_updated_at=expected_updated_at,
            **updates,
        )

    async def replace_experience_chapters(
        self,
        *,
        experience_id: str,
        chapters: list[dict[str, Any]],
        expected_status: str | None = None,
    ) -> bool:
        return await self.drafts.replace_experience_chapters(
            experience_id=experience_id,
            chapters=chapters,
            expected_status=expected_status,
        )

    async def list_experience_chapters(self, *, experience_id: str) -> list[dict[str, Any]]:
        return await self.drafts.list_experience_chapters(experience_id=experience_id)

    async def create_experience_seed(
        self,
        *,
        seed_id: str,
        seed_type: str,
        status: str = "candidate",
        title: str | None = None,
        description: str | None = None,
        anchor_entity_ids: list[str] | None = None,
        anchor_place_ids: list[str] | None = None,
        anchor_topic_keys: list[str] | None = None,
        time_start: float | None = None,
        time_end: float | None = None,
        confidence: float = 0.0,
        created_by: str = "system",
        source_ref_type: str | None = None,
        source_ref_id: str | None = None,
    ) -> str:
        return await self.seeds.create_experience_seed(
            seed_id=seed_id,
            seed_type=seed_type,
            status=status,
            title=title,
            description=description,
            anchor_entity_ids=anchor_entity_ids,
            anchor_place_ids=anchor_place_ids,
            anchor_topic_keys=anchor_topic_keys,
            time_start=time_start,
            time_end=time_end,
            confidence=confidence,
            created_by=created_by,
            source_ref_type=source_ref_type,
            source_ref_id=source_ref_id,
        )

    async def get_experience_seed(self, *, seed_id: str) -> dict[str, Any] | None:
        return await self.seeds.get_experience_seed(seed_id=seed_id)

    async def list_experience_seeds(
        self,
        *,
        status: str | None = None,
        statuses: list[str] | None = None,
        seed_type: str | None = None,
        limit: int | None = 50,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        return await self.seeds.list_experience_seeds(
            status=status,
            statuses=statuses,
            seed_type=seed_type,
            limit=limit,
            offset=offset,
        )

    async def update_experience_seed(
        self,
        *,
        seed_id: str,
        expected_statuses: Iterable[str] | None = None,
        **fields: Any,
    ) -> bool:
        return await self.seeds.update_experience_seed(
            seed_id=seed_id,
            expected_statuses=expected_statuses,
            **fields,
        )

    async def add_experience_seed_evidence(
        self,
        *,
        seed_id: str,
        evidence: Iterable[ExperienceSeedEvidenceWrite | dict[str, Any]],
    ) -> int:
        return await self.seeds.add_experience_seed_evidence(seed_id=seed_id, evidence=evidence)

    async def list_experience_seed_evidence(
        self,
        *,
        seed_id: str,
        limit: int = 500,
    ) -> list[dict[str, Any]]:
        return await self.seeds.list_experience_seed_evidence(seed_id=seed_id, limit=limit)

    async def create_experience(
        self,
        *,
        experience_id: str,
        time_start: float,
        time_end: float,
        status: str = "candidate",
        title: str | None = None,
        experience_type: str | None = None,
        intent: str | None = None,
        outcome: str | None = None,
        magi_interpretation: str | None = None,
        narrative_score: float = 0.0,
        primary_entity_ids: list[str] | None = None,
        primary_place_ids: list[str] | None = None,
        primary_topic_keys: list[str] | None = None,
        source_episode_count: int = 0,
        source_event_count: int = 0,
        source_seed_id: str | None = None,
        parent_experience_id: str | None = None,
        merged_into_experience_id: str | None = None,
        user_label: str | None = None,
        user_note: str | None = None,
        user_cover_asset_ref: str | None = None,
        user_pinned: bool = False,
        validate_source_seed: bool = False,
    ) -> str:
        """Create a new experience row."""
        await self._database.initialize()
        now = time.time()
        row = dict(
            experience_id=experience_id,
            status=status,
            title=title,
            time_start=time_start,
            time_end=time_end,
            experience_type=experience_type,
            intent=intent,
            outcome=outcome,
            magi_interpretation=magi_interpretation,
            narrative_score=narrative_score,
            primary_entity_ids=primary_entity_ids,
            primary_place_ids=primary_place_ids,
            primary_topic_keys=primary_topic_keys,
            source_episode_count=source_episode_count,
            source_event_count=source_event_count,
            source_seed_id=source_seed_id,
            parent_experience_id=parent_experience_id,
            merged_into_experience_id=merged_into_experience_id,
            user_label=user_label,
            user_note=user_note,
            user_cover_asset_ref=user_cover_asset_ref,
            user_pinned=user_pinned,
            created_at=now,
            updated_at=now,
            last_recomputed_at=None,
        )
        await self._insert_experience_row(
            row,
            validate_source_seed=validate_source_seed,
        )
        return experience_id

    async def _insert_experience_row(
        self,
        row: dict[str, Any],
        *,
        validate_source_seed: bool,
    ) -> None:
        async with sqlite_connection_async(self._database.db_path) as db:
            await db.execute("BEGIN IMMEDIATE")
            try:
                source_seed_id = str(row.get("source_seed_id") or "").strip()
                if source_seed_id:
                    if validate_source_seed:
                        await _assert_seed_is_promotable(db, seed_id=source_seed_id)
                    else:
                        await _assert_seed_reference_is_active(db, seed_id=source_seed_id)
                await db.execute(_EXPERIENCE_INSERT_SQL, _experience_insert_values(row))
                await db.commit()
            except BaseException:
                await db.rollback()
                raise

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

    async def annotate_experience(
        self, *, experience_id: str, expected_revision: str, **fields: Any,
    ) -> dict[str, Any] | None:
        """Conditionally edit user annotations and return the committed snapshot."""
        allowed = {"user_label", "user_note", "user_cover_asset_ref", "user_pinned"}
        if not fields or not set(fields).issubset(allowed):
            raise ValueError("Unsupported experience annotation fields")
        updates = dict(fields)
        if "user_pinned" in updates:
            updates["user_pinned"] = int(bool(updates["user_pinned"]))
        await self._database.initialize()
        async with sqlite_connection_async(self._database.db_path) as db:
            db.row_factory = aiosqlite.Row
            await db.execute("BEGIN IMMEDIATE")
            try:
                if not await _experience_row_is_active(db, experience_id=experience_id):
                    await db.rollback()
                    return None
                async with db.execute("SELECT * FROM experiences WHERE experience_id = ?", (experience_id,)) as cursor:
                    row = await cursor.fetchone()
                current = experience_row_to_dict(row)
                if current["annotation_revision"] != expected_revision:
                    await db.rollback()
                    return None
                updates["updated_at"] = max(time.time(), math.nextafter(current["updated_at"], math.inf))
                assignments = ", ".join(f"{key} = ?" for key in updates)
                await db.execute(f"UPDATE experiences SET {assignments} WHERE experience_id = ?", (*updates.values(), experience_id))
                async with db.execute("SELECT * FROM experiences WHERE experience_id = ?", (experience_id,)) as cursor:
                    saved = experience_row_to_dict(await cursor.fetchone())
                async with db.execute("SELECT * FROM experience_chapters WHERE experience_id = ? ORDER BY position ASC", (experience_id,)) as cursor:
                    saved["chapters"] = [experience_chapter_row_to_dict(row) for row in await cursor.fetchall()]
                await db.commit()
                return saved
            except BaseException:
                await db.rollback()
                raise

    async def update_experience(
        self,
        *,
        experience_id: str,
        expected_status: str | None = None,
        **fields: Any,
    ) -> bool:
        """Update mutable experience fields when its current status matches."""
        updates = {key: value for key, value in fields.items() if key in _ALLOWED_UPDATE_FIELDS}
        if not updates:
            return False
        for field in _LIST_FIELDS:
            if field in updates and isinstance(updates[field], list):
                updates[field] = _json_list(updates[field])
        if "user_pinned" in updates:
            updates["user_pinned"] = 1 if updates["user_pinned"] else 0
        updates["updated_at"] = time.time()
        set_clause = ", ".join(f"{key} = ?" for key in updates)
        where_clause = "experience_id = ?"
        values = list(updates.values()) + [experience_id]
        if expected_status is not None:
            where_clause += " AND status = ?"
            values.append(str(expected_status))

        await self._database.initialize()
        async with sqlite_connection_async(self._database.db_path) as db:
            await db.execute("BEGIN IMMEDIATE")
            try:
                if "source_seed_id" in updates:
                    source_seed_id = str(updates["source_seed_id"] or "").strip()
                    if source_seed_id:
                        await _assert_seed_reference_is_active(db, seed_id=source_seed_id)
                cursor = await db.execute(
                    f"UPDATE experiences SET {set_clause} WHERE {where_clause}",
                    tuple(values),
                )
                await db.commit()
                return cursor.rowcount > 0
            except BaseException:
                await db.rollback()
                raise

    async def add_experience_members(
        self,
        *,
        experience_id: str,
        members: Iterable[ExperienceMemberWrite | dict[str, Any]],
        expected_status: str | None = None,
    ) -> int:
        """Add source episode/event memberships. Returns newly inserted count."""
        await self._database.initialize()
        normalized_members = list(members)
        now = time.time()
        added = 0
        async with sqlite_connection_async(self._database.db_path) as db:
            await db.execute("BEGIN IMMEDIATE")
            try:
                if expected_status is not None:
                    async with db.execute(
                        "SELECT 1 FROM experiences WHERE experience_id = ? AND status = ?",
                        (experience_id, expected_status),
                    ) as cursor:
                        if await cursor.fetchone() is None:
                            await db.rollback()
                            return 0
                if not await _experience_row_is_active(
                    db,
                    experience_id=experience_id,
                    require_derivable=True,
                ):
                    raise ValueError(f"Experience sources are no longer active: {experience_id}")
                await _assert_member_sources_are_active(db, normalized_members)
                for index, member in enumerate(normalized_members):
                    member_type = str(_member_value(member, "member_type", "") or "").strip()
                    member_id = str(_member_value(member, "member_id", "") or "").strip()
                    role = str(_member_value(member, "role", "core") or "core").strip()
                    confidence = float(_member_value(member, "confidence", 0.5) or 0.0)
                    if member_type not in _MEMBER_TYPES:
                        raise ValueError(f"Unsupported experience member_type: {member_type}")
                    if role not in _MEMBER_ROLES:
                        raise ValueError(f"Unsupported experience member role: {role}")
                    if not member_id:
                        raise ValueError("Experience member_id is required")
                    cursor = await db.execute(
                        """
                        INSERT OR IGNORE INTO experience_members(
                            experience_id, member_type, member_id, role, confidence, added_at
                        ) VALUES (?, ?, ?, ?, ?, ?)
                        """,
                        (
                            experience_id,
                            member_type,
                            member_id,
                            role,
                            confidence,
                            now + index * 0.000001,
                        ),
                    )
                    added += int(cursor.rowcount > 0)
                await db.commit()
            except BaseException:
                await db.rollback()
                raise
        return added

    async def replace_experience_members(
        self,
        *,
        experience_id: str,
        members: Iterable[ExperienceMemberWrite | dict[str, Any]],
        expected_status: str | None = None,
    ) -> int:
        """Replace all source memberships in one transaction."""
        await self._database.initialize()
        values = _experience_member_insert_values(
            members,
            experience_id=experience_id,
            added_at=time.time(),
        )
        async with sqlite_transaction_async(self._database.db_path) as db:
            if expected_status is not None:
                async with db.execute(
                    "SELECT 1 FROM experiences WHERE experience_id = ? AND status = ?",
                    (experience_id, expected_status),
                ) as cursor:
                    if await cursor.fetchone() is None:
                        return 0
            if not await _experience_row_is_active(
                db,
                experience_id=experience_id,
                require_derivable=True,
            ):
                raise ValueError(f"Experience sources are no longer active: {experience_id}")
            await _assert_member_sources_are_active(
                db,
                [
                    {
                        "member_type": value[1],
                        "member_id": value[2],
                    }
                    for value in values
                ],
            )
            await db.execute(
                "DELETE FROM experience_members WHERE experience_id = ?",
                (experience_id,),
            )
            await db.executemany(
                """
                INSERT INTO experience_members(
                    experience_id, member_type, member_id, role, confidence, added_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                values,
            )
        return len(values)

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

    async def recompute_experience_counts(self, *, experience_id: str) -> dict[str, int]:
        """Recompute source episode and distinct source event counts."""
        await self._database.initialize()
        now = time.time()
        async with sqlite_connection_async(self._database.db_path) as db:
            await db.execute("BEGIN IMMEDIATE")
            try:
                if not await _experience_row_is_active(
                    db,
                    experience_id=experience_id,
                    require_derivable=True,
                ):
                    await db.rollback()
                    return {"source_episode_count": 0, "source_event_count": 0}
                source_episode_count, source_event_count = await _read_experience_counts(db, experience_id)
                await db.execute(
                    """
                    UPDATE experiences
                    SET source_episode_count = ?,
                        source_event_count = ?,
                        last_recomputed_at = ?,
                        updated_at = ?
                    WHERE experience_id = ?
                    """,
                    (source_episode_count, source_event_count, now, now, experience_id),
                )
                await db.commit()
            except BaseException:
                await db.rollback()
                raise
        return {
            "source_episode_count": source_episode_count,
            "source_event_count": source_event_count,
        }


__all__ = ["ExperienceRepository"]
