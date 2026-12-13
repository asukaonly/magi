"""Test records for exercising source withdrawal and invalidation with arbitrary evidence."""

from __future__ import annotations

import time
from typing import Any, Iterable

import aiosqlite

from magi.core.sqlite import sqlite_connection_async
from magi.memory.l2.experiences.codec import (
    experience_seed_evidence_row_to_dict,
    experience_seed_row_to_dict,
)
from magi.memory.l2.experiences.experience_rows import (
    _ALLOWED_SEED_UPDATE_FIELDS,
    _SEED_EVIDENCE_REF_TYPES,
    _SEED_EVIDENCE_ROLES,
    _SEED_LIST_FIELDS,
    _SEED_STATUSES,
    _SEED_TYPES,
    _json_list,
    _seed_evidence_value,
)
from magi.memory.l2.experiences.experience_sources import (
    _DERIVABLE_SEED_STATUSES,
    _active_seed_evidence_predicate,
    _assert_episode_group_is_active,
    _assert_source_reference_is_active,
    _seed_row_is_active,
)
from magi.memory.l2.experiences.models import ExperienceSeedEvidenceWrite
from magi.memory.l2.storage.database import CognitionDatabase


class SeedRows:
    """Build and inspect raw test rows outside the product command path."""

    def __init__(self, database: CognitionDatabase) -> None:
        self._database = database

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
        """Create a durable experience seed."""
        if seed_type not in _SEED_TYPES:
            raise ValueError(f"Unsupported experience seed_type: {seed_type}")
        if status not in _SEED_STATUSES:
            raise ValueError(f"Unsupported experience seed status: {status}")
        if not seed_id.strip():
            raise ValueError("Experience seed_id is required")
        now = time.time()
        await self._database.initialize()
        async with sqlite_connection_async(self._database.db_path) as db:
            await db.execute("BEGIN IMMEDIATE")
            try:
                normalized_source_type = str(source_ref_type or "").strip()
                normalized_source_id = str(source_ref_id or "").strip()
                if normalized_source_type == "episode_group":
                    normalized_source_id = ",".join(
                        dict.fromkeys(
                            episode_id.strip()
                            for episode_id in normalized_source_id.split(",")
                            if episode_id.strip()
                        )
                    )
                    await _assert_episode_group_is_active(db, normalized_source_id)
                elif normalized_source_type in {"episode", "event", "summary"}:
                    await _assert_source_reference_is_active(
                        db,
                        ref_type=normalized_source_type,
                        ref_id=normalized_source_id,
                    )
                await db.execute(
                    """
                    INSERT INTO experience_seeds(
                        seed_id, seed_type, status, title, description,
                        anchor_entity_ids, anchor_place_ids, anchor_topic_keys,
                        time_start, time_end, confidence, created_by,
                        source_ref_type, source_ref_id, promoted_experience_id,
                        created_at, updated_at, last_evaluated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        seed_id,
                        seed_type,
                        status,
                        title,
                        description,
                        _json_list(anchor_entity_ids),
                        _json_list(anchor_place_ids),
                        _json_list(anchor_topic_keys),
                        time_start,
                        time_end,
                        confidence,
                        created_by,
                        normalized_source_type or None,
                        normalized_source_id or None,
                        None,
                        now,
                        now,
                        None,
                    ),
                )
                await db.commit()
            except BaseException:
                await db.rollback()
                raise
        return seed_id

    async def get_experience_seed(self, *, seed_id: str) -> dict[str, Any] | None:
        """Return one experience seed by ID."""
        await self._database.initialize()
        async with sqlite_connection_async(self._database.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                "SELECT * FROM experience_seeds WHERE seed_id = ?",
                (seed_id,),
            ) as cursor:
                row = await cursor.fetchone()
            if (
                row is not None
                and str(row["status"] or "") in _DERIVABLE_SEED_STATUSES
                and not await _seed_row_is_active(db, row)
            ):
                row = None
        return experience_seed_row_to_dict(row) if row else None

    async def list_experience_seeds(
        self,
        *,
        status: str | None = None,
        statuses: list[str] | None = None,
        seed_type: str | None = None,
        limit: int | None = 50,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        """List experience seeds with optional filters."""
        await self._database.initialize()
        query = "SELECT * FROM experience_seeds WHERE 1=1"
        args: list[Any] = []
        if status:
            query += " AND status = ?"
            args.append(status)
        if statuses:
            placeholders = ", ".join("?" for _ in statuses)
            query += f" AND status IN ({placeholders})"
            args.extend(statuses)
        if seed_type:
            query += " AND seed_type = ?"
            args.append(seed_type)
        query += " ORDER BY created_at DESC, updated_at DESC"

        async with sqlite_connection_async(self._database.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(query, tuple(args)) as cursor:
                rows = await cursor.fetchall()
            active_rows = [
                row
                for row in rows
                if str(row["status"] or "") not in _DERIVABLE_SEED_STATUSES
                or await _seed_row_is_active(db, row)
            ]
        page = active_rows[max(0, int(offset)) : None if limit is None else max(0, int(offset)) + max(1, int(limit))]
        return [experience_seed_row_to_dict(row) for row in page]

    async def update_experience_seed(
        self,
        *,
        seed_id: str,
        expected_statuses: Iterable[str] | None = None,
        **fields: Any,
    ) -> bool:
        """Update mutable experience seed fields."""
        updates = {
            key: value for key, value in fields.items() if key in _ALLOWED_SEED_UPDATE_FIELDS
        }
        if not updates:
            return False
        if "status" in updates and updates["status"] not in _SEED_STATUSES:
            raise ValueError(f"Unsupported experience seed status: {updates['status']}")
        for field in _SEED_LIST_FIELDS:
            if field in updates and isinstance(updates[field], list):
                updates[field] = _json_list(updates[field])
        updates["updated_at"] = time.time()
        set_clause = ", ".join(f"{key} = ?" for key in updates)
        where_clause = "seed_id = ?"
        if "status" in updates and updates["status"] != "stale":
            # A later review action must not revive a seed after evidence retraction.
            where_clause += " AND status != 'stale'"
        values = list(updates.values()) + [seed_id]
        normalized_expected = tuple(
            dict.fromkeys(
                str(item).strip() for item in (expected_statuses or ()) if str(item).strip()
            )
        )
        if normalized_expected:
            placeholders = ", ".join("?" for _ in normalized_expected)
            where_clause += f" AND status IN ({placeholders})"
            values.extend(normalized_expected)

        await self._database.initialize()
        async with sqlite_connection_async(self._database.db_path) as db:
            db.row_factory = aiosqlite.Row
            await db.execute("BEGIN IMMEDIATE")
            try:
                async with db.execute(
                    "SELECT * FROM experience_seeds WHERE seed_id = ?",
                    (seed_id,),
                ) as current_cursor:
                    current = await current_cursor.fetchone()
                if current is None:
                    await db.rollback()
                    return False
                next_status = str(updates.get("status", current["status"]) or "")
                if next_status in _DERIVABLE_SEED_STATUSES and not await _seed_row_is_active(
                    db, current
                ):
                    raise ValueError(f"Experience seed is no longer active: {seed_id}")
                if "source_ref_type" in updates or "source_ref_id" in updates:
                    source_ref_type = str(
                        updates.get("source_ref_type", current["source_ref_type"]) or ""
                    ).strip()
                    source_ref_id = str(
                        updates.get("source_ref_id", current["source_ref_id"]) or ""
                    ).strip()
                    if source_ref_type == "episode_group":
                        await _assert_episode_group_is_active(db, source_ref_id)
                    elif source_ref_type in {"episode", "event", "summary"}:
                        await _assert_source_reference_is_active(
                            db,
                            ref_type=source_ref_type,
                            ref_id=source_ref_id,
                        )
                cursor = await db.execute(
                    f"UPDATE experience_seeds SET {set_clause} WHERE {where_clause}",
                    tuple(values),
                )
                await db.commit()
                return cursor.rowcount > 0
            except BaseException:
                await db.rollback()
                raise

    async def add_experience_seed_evidence(
        self,
        *,
        seed_id: str,
        evidence: Iterable[ExperienceSeedEvidenceWrite | dict[str, Any]],
    ) -> int:
        """Add evidence references for a seed. Returns newly inserted count."""
        await self._database.initialize()
        now = time.time()
        added = 0
        async with sqlite_connection_async(self._database.db_path) as db:
            db.row_factory = aiosqlite.Row
            await db.execute("BEGIN IMMEDIATE")
            try:
                async with db.execute(
                    "SELECT * FROM experience_seeds WHERE seed_id = ?",
                    (seed_id,),
                ) as cursor:
                    seed_row = await cursor.fetchone()
                if (
                    seed_row is None
                    or str(seed_row["status"] or "") not in _DERIVABLE_SEED_STATUSES
                    or not await _seed_row_is_active(db, seed_row)
                ):
                    raise ValueError(f"Experience seed no longer accepts evidence: {seed_id}")
                for item in evidence:
                    ref_type = str(_seed_evidence_value(item, "ref_type", "") or "").strip()
                    ref_id = str(_seed_evidence_value(item, "ref_id", "") or "").strip()
                    role = str(_seed_evidence_value(item, "role", "support") or "support").strip()
                    confidence = float(_seed_evidence_value(item, "confidence", 0.5) or 0.0)
                    reason = _seed_evidence_value(item, "reason")
                    if ref_type not in _SEED_EVIDENCE_REF_TYPES:
                        raise ValueError(
                            f"Unsupported experience seed evidence ref_type: {ref_type}"
                        )
                    if role not in _SEED_EVIDENCE_ROLES:
                        raise ValueError(f"Unsupported experience seed evidence role: {role}")
                    if not ref_id:
                        raise ValueError("Experience seed evidence ref_id is required")
                    if ref_type in {"episode", "event", "summary"}:
                        await _assert_source_reference_is_active(
                            db,
                            ref_type=ref_type,
                            ref_id=ref_id,
                        )
                    cursor = await db.execute(
                        """
                        INSERT OR IGNORE INTO experience_seed_evidence(
                            seed_id, ref_type, ref_id, role, confidence, reason, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        (seed_id, ref_type, ref_id, role, confidence, reason, now),
                    )
                    added += int(cursor.rowcount > 0)
                await db.commit()
            except BaseException:
                await db.rollback()
                raise
        return added

    async def list_experience_seed_evidence(
        self,
        *,
        seed_id: str,
        limit: int = 500,
    ) -> list[dict[str, Any]]:
        """List evidence references for a seed."""
        await self._database.initialize()
        async with sqlite_connection_async(self._database.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                "SELECT * FROM experience_seeds WHERE seed_id = ?",
                (seed_id,),
            ) as seed_cursor:
                seed = await seed_cursor.fetchone()
            if seed is None or (
                str(seed["status"] or "") in _DERIVABLE_SEED_STATUSES
                and not await _seed_row_is_active(db, seed)
            ):
                return []
            async with db.execute(
                f"""
                SELECT * FROM experience_seed_evidence AS evidence
                WHERE evidence.seed_id = ?
                  AND {_active_seed_evidence_predicate("evidence")}
                ORDER BY
                    created_at ASC,
                    CASE role
                        WHEN 'trigger' THEN 0
                        WHEN 'included' THEN 1
                        WHEN 'support' THEN 2
                        WHEN 'candidate' THEN 3
                        WHEN 'boundary' THEN 4
                        WHEN 'excluded' THEN 5
                        ELSE 6
                    END,
                    ref_type ASC,
                    ref_id ASC
                LIMIT ?
                """,
                (seed_id, limit),
            ) as cursor:
                rows = await cursor.fetchall()
        return [experience_seed_evidence_row_to_dict(row) for row in rows]
