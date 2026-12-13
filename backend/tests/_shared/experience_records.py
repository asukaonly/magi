"""Construct raw membership graphs for memory governance tests."""

from __future__ import annotations

import time
from typing import Any, Iterable

from magi.core.sqlite import sqlite_connection_async
from magi.memory.l2.experiences.experience_rows import (
    _ALLOWED_UPDATE_FIELDS,
    _EXPERIENCE_INSERT_SQL,
    _LIST_FIELDS,
    _MEMBER_ROLES,
    _MEMBER_TYPES,
    _experience_insert_values,
    _json_list,
    _member_value,
)
from magi.memory.l2.experiences.experience_sources import (
    _assert_member_sources_are_active,
    _assert_seed_is_promotable,
    _assert_seed_reference_is_active,
    _experience_row_is_active,
    _read_experience_counts,
)
from magi.memory.l2.experiences.models import ExperienceMemberWrite
from magi.memory.l2.storage.database import CognitionDatabase
from magi.memory.l2.store import L2CognitionStore

from .experience_drafts import DraftRows
from .experience_seeds import SeedRows


class ExperienceRecords:
    """Seed source graphs that cannot be created through the Timeline UI."""

    def __init__(self, store: L2CognitionStore) -> None:
        self._database = CognitionDatabase(store.db_path, store.initialize)
        self.drafts = DraftRows(self._database)
        self.seeds = SeedRows(self._database)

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
