"""Atomic, persona-scoped effects of accepted conversation outcomes."""

from __future__ import annotations

import hashlib
import json
import time
from datetime import datetime
from typing import Mapping

import aiosqlite

from ..core.sqlite import sqlite_connection_async
from .growth_models import InteractionType, MilestoneType, RelationshipProfile


def relationship_depth(profile: RelationshipProfile, now: float) -> float:
    """Calculate relationship depth without reading or modifying storage."""
    duration_days = (now - profile.first_interaction) / 86400
    value = (
        0.3 * min(1.0, profile.total_interactions / 100)
        + 0.2 * min(1.0, duration_days / 365)
        + 0.15 * len([count for count in profile.interaction_types.values() if count > 0]) / len(InteractionType)
        + 0.15 * (profile.sentiment_score + 1) / 2
        + 0.2 * profile.trust_level
    )
    return min(1.0, max(0.0, value))


def _decode_active_dates(raw: str | None) -> list[str]:
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return []
    if not isinstance(parsed, list):
        return []
    return sorted({str(item).strip() for item in parsed if str(item).strip()})


def _record_active_date(active_dates: list[str], timestamp: float) -> list[str]:
    day = datetime.fromtimestamp(timestamp).strftime("%Y-%m-%d")
    return sorted({*(str(item).strip() for item in active_dates if str(item).strip()), day})


async def _read_relationship(db: aiosqlite.Connection, persona_id: str, user_id: str) -> RelationshipProfile | None:
    async with db.execute(
        "SELECT user_id, depth, first_interaction, last_interaction, total_interactions, "
        "interaction_types, sentiment_score, trust_level, notes, active_dates "
        "FROM relationships WHERE persona_id = ? AND user_id = ?",
        (persona_id, user_id),
    ) as cursor:
        row = await cursor.fetchone()
    if row is None:
        return None
    return RelationshipProfile(
        user_id=str(row[0]), depth=float(row[1]), first_interaction=float(row[2]),
        last_interaction=float(row[3]), total_interactions=int(row[4]),
        interaction_types=json.loads(row[5]), sentiment_score=float(row[6]),
        trust_level=float(row[7]), notes=json.loads(row[8]),
        active_dates=_decode_active_dates(row[9]),
    )


async def _save_relationship(db: aiosqlite.Connection, persona_id: str, profile: RelationshipProfile, now: float) -> None:
    await db.execute(
        """INSERT INTO relationships (
            user_id, depth, first_interaction, last_interaction, total_interactions,
            interaction_types, sentiment_score, trust_level, notes, updated_at, persona_id, active_dates
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(persona_id, user_id) DO UPDATE SET
            depth=excluded.depth, first_interaction=excluded.first_interaction,
            last_interaction=excluded.last_interaction, total_interactions=excluded.total_interactions,
            interaction_types=excluded.interaction_types, sentiment_score=excluded.sentiment_score,
            trust_level=excluded.trust_level, notes=excluded.notes, updated_at=excluded.updated_at,
            active_dates=excluded.active_dates""",
        (profile.user_id, profile.depth, profile.first_interaction, profile.last_interaction,
         profile.total_interactions, json.dumps(profile.interaction_types), profile.sentiment_score,
         profile.trust_level, json.dumps(profile.notes), now, persona_id, json.dumps(profile.active_dates)),
    )


async def _milestone(db: aiosqlite.Connection, *, persona_id: str, user_id: str, kind: MilestoneType,
                     title: str, description: str, metadata: dict, now: float,
                     source_refs: tuple[str, ...] = ()) -> None:
    identity = json.dumps([persona_id, user_id, kind.value, title], ensure_ascii=False)
    milestone_id = "milestone_once_" + hashlib.sha256(identity.encode()).hexdigest()[:32]
    group = sorted(set(source_refs))
    rows = await db.execute_fetchall(
        "SELECT id, source_groups_json FROM milestones WHERE persona_id=? AND user_id=? AND type=? AND title=?",
        (persona_id, user_id, kind.value, title),
    )
    if rows:
        if group:
            groups = json.loads(rows[0]["source_groups_json"])
            if group not in groups:
                groups.append(group)
                await db.execute("UPDATE milestones SET source_groups_json=? WHERE id=?",
                                 (json.dumps(groups), rows[0]["id"]))
        return
    await db.execute(
        """INSERT INTO milestones (id, type, title, description, timestamp, metadata, persona_id,
                                   user_id, source_groups_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (milestone_id, kind.value, title, description, now, json.dumps(metadata), persona_id,
         user_id, json.dumps([group] if group else [])),
    )
    await _increment_counter(db, "total_milestones", now)


async def withdraw_milestone_sources(db: aiosqlite.Connection, forgotten: set[str]) -> None:
    """Withdraw source groups inside the growth-memory forgetting transaction."""
    rows = await db.execute_fetchall(
        """SELECT id, source_groups_json FROM milestones WHERE EXISTS (
               SELECT 1 FROM json_each(source_groups_json) evidence, json_each(evidence.value) ref
               WHERE ref.value IN (SELECT value FROM json_each(?)))""", (json.dumps(sorted(forgotten)),),
    )
    for milestone_id, raw in rows:
        groups = [group for group in json.loads(raw) if forgotten.isdisjoint(group)]
        if groups:
            await db.execute("UPDATE milestones SET source_groups_json=? WHERE id=?", (json.dumps(groups), milestone_id))
        else:
            await db.execute("DELETE FROM milestones WHERE id=?", (milestone_id,))
            await db.execute(
                """UPDATE growth_statistics SET value=CAST(MAX(0, CAST(value AS INTEGER) - 1) AS TEXT),
                   updated_at=? WHERE key='total_milestones'""", (time.time(),),
            )


async def _increment_counter(db: aiosqlite.Connection, key: str, now: float) -> None:
    await db.execute(
        """INSERT INTO growth_statistics (key, value, updated_at) VALUES (?, '1', ?)
        ON CONFLICT(key) DO UPDATE SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT),
            updated_at = excluded.updated_at""", (key, now),
    )


class GrowthOutcomePersistenceMixin:
    """Apply one accepted outcome atomically within the growth database."""

    persona_id: str
    _expanded_db_path: str
    _relationship_cache: dict[str, RelationshipProfile]

    async def apply_turn_outcome(
        self, *, outcome_id: str, user_id: str, outcome: str,
        sentiment: float, notes: str, milestones: Mapping[str, str],
        now: float | None = None, source_refs: tuple[str, ...] = (),
    ) -> bool:
        """Commit relationship, statistics, milestones and receipt together."""
        if not outcome_id.strip() or not user_id.strip():
            raise ValueError("Growth outcome and user identities are required")
        current_ts = time.time() if now is None else float(now)
        async with sqlite_connection_async(self._expanded_db_path) as db:
            await db.execute("BEGIN IMMEDIATE")
            if await self._has_outcome_receipt(db, outcome_id, "interaction"):
                self._relationship_cache.pop(user_id, None)
                return False
            profile = await _read_relationship(db, self.persona_id, user_id)
            if profile is None:
                profile = RelationshipProfile(user_id, 0, current_ts, current_ts, 0, {}, 0, 0.5, [])
            profile.total_interactions += 1
            profile.first_interaction = min(profile.first_interaction, current_ts)
            profile.last_interaction = max(profile.last_interaction, current_ts)
            profile.active_dates = _record_active_date(profile.active_dates, current_ts)
            profile.interaction_types["chat"] = profile.interaction_types.get("chat", 0) + 1
            profile.sentiment_score = 0.8 * profile.sentiment_score + 0.2 * sentiment
            if outcome == "success":
                profile.trust_level = min(1.0, profile.trust_level + 0.02)
            elif outcome == "failure":
                profile.trust_level = max(0.0, profile.trust_level - 0.01)
            profile.depth = relationship_depth(profile, current_ts)
            if notes:
                profile.notes = (profile.notes + [f"[{datetime.fromtimestamp(current_ts):%Y-%m-%d}] {notes}"])[-20:]
            await _save_relationship(db, self.persona_id, profile, current_ts)
            await _increment_counter(db, "total_interactions", current_ts)
            await self._record_relationship_milestones(db, profile, current_ts)
            for key, description in milestones.items():
                await _milestone(db, persona_id=self.persona_id, user_id=user_id, kind=MilestoneType.SPECIAL,
                                 title=key, description=f"Persona milestone: {description}", metadata={}, now=current_ts, source_refs=source_refs)
            await self._record_outcome_receipt(db, outcome_id, "interaction", user_id, current_ts)
            await db.commit()
        self._relationship_cache.pop(user_id, None)
        return True

    async def apply_relationship_signal(
        self, *, outcome_id: str, effect_kind: str, user_id: str,
        trust_delta: float = 0, milestone_key: str = "", description: str = "",
        source_refs: tuple[str, ...] = (),
    ) -> bool:
        """Commit one grounded observer signal and its receipt together."""
        if not outcome_id.strip() or not effect_kind.strip() or not user_id.strip():
            raise ValueError("Relationship signal identities are required")
        effect = f"observer:{effect_kind}"
        now = time.time()
        async with sqlite_connection_async(self._expanded_db_path) as db:
            await db.execute("BEGIN IMMEDIATE")
            if await self._has_outcome_receipt(db, outcome_id, effect):
                self._relationship_cache.pop(user_id, None)
                return False
            if trust_delta:
                profile = await _read_relationship(db, self.persona_id, user_id)
                if profile is not None:
                    profile.trust_level = max(0.0, min(1.0, profile.trust_level + trust_delta))
                    profile.depth = relationship_depth(profile, now)
                    await _save_relationship(db, self.persona_id, profile, now)
            if milestone_key:
                await _milestone(db, persona_id=self.persona_id, user_id=user_id, kind=MilestoneType.SPECIAL,
                                 title=milestone_key, description=f"Persona milestone: {description}", metadata={}, now=now, source_refs=source_refs)
            await self._record_outcome_receipt(db, outcome_id, effect, user_id, now)
            await db.commit()
        self._relationship_cache.pop(user_id, None)
        return True

    async def _has_outcome_receipt(self, db: aiosqlite.Connection, outcome_id: str, effect: str) -> bool:
        async with db.execute(
            "SELECT 1 FROM persona_outcome_receipts WHERE persona_id=? AND outcome_id=? AND effect_kind=?",
            (self.persona_id, outcome_id, effect),
        ) as cursor:
            return await cursor.fetchone() is not None

    async def _record_outcome_receipt(self, db: aiosqlite.Connection, outcome_id: str,
                                      effect: str, user_id: str, now: float) -> None:
        await db.execute("INSERT INTO persona_outcome_receipts VALUES (?, ?, ?, ?, ?)",
                         (self.persona_id, outcome_id, effect, user_id, now))

    async def _record_relationship_milestones(self, db: aiosqlite.Connection,
                                            profile: RelationshipProfile, now: float) -> None:
        user_id = profile.user_id
        entries: list[tuple[str, str, dict]] = []
        if profile.total_interactions == 1:
            entries.append((f"First Meeting: {user_id}", f"First interaction with user {user_id}", {"user_id": user_id}))
        for threshold, title in ((0.3, "Acquaintance"), (0.5, "Friend"), (0.7, "Close Friend"), (0.9, "Best Friend")):
            if profile.depth >= threshold:
                entries.append((f"{title}: {user_id}", f"Relationship with {user_id} reached {title} level (depth: {profile.depth:.2f})",
                                {"user_id": user_id, "depth": profile.depth}))
        if profile.total_interactions in {10, 50, 100, 500, 1000}:
            count = profile.total_interactions
            entries.append((f"{count} Interactions: {user_id}", f"Reached {count} interactions with {user_id}",
                            {"user_id": user_id, "count": count}))
        for title, description, metadata in entries:
            await _milestone(db, persona_id=self.persona_id, user_id=user_id, kind=MilestoneType.RELATIONSHIP,
                             title=title, description=description, metadata=metadata, now=now)
