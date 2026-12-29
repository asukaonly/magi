"""Current, owner-scoped task defaults and their source lineage."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from hashlib import sha256
import json
import math
import re
import time
from typing import Any
import unicodedata
import uuid

import aiosqlite

from ...config.memory_models import MemoryL4Settings
from ...core.sqlite import sqlite_connection_async
from ..source_event_governance import normalize_source_event_ids
from .source_event_governance import (
    TASK_PREFERENCE_CATEGORY,
    active_skill_predicate,
    link_skill_source_event,
    skill_accepts_source_event,
)
from .table_names import SKILL_EVENT_LINKS_TABLE


def _task_words(value: str) -> str:
    """Match literal task names with width, case and word boundaries normalized."""
    text = unicodedata.normalize("NFKC", value).casefold()
    text = re.sub(r"([\u3400-\u9fff\u3040-\u30ff\uac00-\ud7af])", r" \1 ", text)
    words = re.findall(r"[^\W_]+[+#]*", text)
    return " " + " ".join(words) + " " if words else ""


def _digest(parts: tuple[str, ...]) -> str:
    return sha256(json.dumps(parts, ensure_ascii=False).encode()).hexdigest()


@dataclass(frozen=True)
class _TaskSlot:
    dimension: str
    digest: str
    scope_digest: str
    previous: str | None


async def _resolve_slots(
    db: aiosqlite.Connection, *, scope: tuple[str, ...], nominated: str | tuple[str, ...], statement: str, accepted_at: float,
    operation: str,
) -> tuple[_TaskSlot, ...] | None:
    """Resolve a partial observation only within one accepted task history."""
    scope_digest = _digest(scope)
    unnamed = _digest((*scope, ""))
    rows = tuple(await db.execute_fetchall(
        f"""SELECT current.slot_digest, current.accepted_at, skills.skill_id,
                   json_extract(skills.optimized_params, '$.dimension') AS dimension,
                   skills.optimized_prompt
            FROM l4_task_defaults AS current
            LEFT JOIN procedural_skills AS skills
              ON skills.skill_id=current.skill_id AND skills.skill_category=?
              AND {active_skill_predicate('skills')}
            WHERE current.scope_digest=?""",
        (TASK_PREFERENCE_CATEGORY, scope_digest),
    ))
    # A scope key hashes four components. An aspect key always hashes five,
    # even when the task has an unnamed default. Neither depends on retained text.
    if any(row["slot_digest"] == scope_digest and accepted_at <= row["accepted_at"] for row in rows):
        return None
    if operation == "withdraw_scope":
        return (_TaskSlot("", scope_digest, scope_digest, None),)
    rows = tuple(row for row in rows if row["slot_digest"] != scope_digest)
    words = _task_words(statement)
    matches = {
        row["dimension"] for row in rows
        if row["dimension"] and _task_words(row["dimension"]) in words
    }
    if isinstance(nominated, tuple):
        # An enumerated withdrawal is all-or-nothing and only names existing aspects.
        if operation != "withdraw" or set(nominated) != matches or len(matches) != len(nominated):
            return None
        return tuple(_TaskSlot(name, _digest((*scope, _task_words(name))), scope_digest, None) for name in nominated)
    if len(matches) > 1 or (nominated and matches and _task_words(nominated) != _task_words(next(iter(matches)))):
        return None
    if operation == "withdraw" and not nominated and not matches:
        if not any(row["skill_id"] and row["slot_digest"] == unnamed for row in rows):
            return None
    dimension = next(iter(matches), nominated)
    aspect = _task_words(dimension)
    digest = _digest((*scope, aspect))
    previous = None
    for row in rows:
        if not row["skill_id"]:
            # An erased statement can no longer disambiguate a late, unlabelled observation.
            if accepted_at <= row["accepted_at"] and (not aspect or row["slot_digest"] == unnamed):
                return None
        elif row["slot_digest"] == unnamed and aspect and aspect in _task_words(row["optimized_prompt"]):
            if accepted_at <= row["accepted_at"]:
                return None
            previous = row["skill_id"]
    return (_TaskSlot(dimension, digest, scope_digest, previous),)


async def _retire_scope(db: aiosqlite.Connection, scope_digest: str, accepted_at: float) -> None:
    """Remove superseded content and lineage atomically with the scope version."""
    retired = """SELECT skill_id FROM l4_task_defaults
                 WHERE scope_digest=? AND slot_digest<>scope_digest AND accepted_at<=?"""
    params = (scope_digest, accepted_at)
    await db.execute(f"DELETE FROM {SKILL_EVENT_LINKS_TABLE} WHERE skill_id IN ({retired})", params)
    await db.execute(f"DELETE FROM procedural_skills WHERE skill_id IN ({retired})", params)
    await db.execute(
        "DELETE FROM l4_task_defaults WHERE scope_digest=? AND slot_digest<>scope_digest AND accepted_at<=?",
        params,
    )


async def _persist_slot(
    db: aiosqlite.Connection, slot: _TaskSlot, *, params: dict[str, str], sources: list[str],
    accepted_at: float, preference: str, confidence: float, now: float,
) -> str | None:
    """Apply one resolved aspect inside the enclosing statement's transaction."""
    operation = params["operation"]
    params["dimension"] = slot.dimension
    digest = slot.digest
    async with db.execute(
        "SELECT accepted_at FROM l4_task_defaults WHERE slot_digest=?", (digest,),
    ) as cursor:
        version = await cursor.fetchone()
    if version is not None and accepted_at <= version[0]:
        return None

    if operation == "withdraw_scope":
        await _retire_scope(db, slot.scope_digest, accepted_at)
    if slot.previous:
        # Promote the old task-wide slot without leaving a second active instruction.
        if version is not None:
            await db.execute(f"DELETE FROM {SKILL_EVENT_LINKS_TABLE} WHERE skill_id=?", (slot.previous,))
            await db.execute("DELETE FROM procedural_skills WHERE skill_id=?", (slot.previous,))
            await db.execute("DELETE FROM l4_task_defaults WHERE skill_id=?", (slot.previous,))
        else:
            await db.execute(
                "UPDATE l4_task_defaults SET slot_digest=? WHERE skill_id=?", (digest, slot.previous),
            )

    async with db.execute(
        f"""SELECT skills.skill_id, optimized_prompt, optimized_params, source_event_ids
            FROM l4_task_defaults AS current JOIN procedural_skills AS skills USING(skill_id)
            WHERE current.slot_digest=? AND skill_category=? AND {active_skill_predicate('skills')}""",
        (digest, TASK_PREFERENCE_CATEGORY),
    ) as cursor:
        old = await cursor.fetchone()
    skill_id = str(old["skill_id"]) if old is not None else f"task_pref_{uuid.uuid4().hex}"
    lineage = sources
    if old is not None:
        if old["optimized_prompt"] == preference and json.loads(old["optimized_params"])["operation"] == operation:
            lineage = normalize_source_event_ids((*json.loads(old["source_event_ids"]), *sources))
        else:
            # A replacement is independently authorized. Retain no superseded evidence.
            await db.execute(f"DELETE FROM {SKILL_EVENT_LINKS_TABLE} WHERE skill_id=?", (skill_id,))

    await db.execute(
        """INSERT INTO procedural_skills(
            skill_id, skill_name, skill_category, skill_type, proficiency, total_attempts,
            optimized_prompt, optimized_params, source_event_ids, created_at, updated_at, embedding_status
        ) VALUES (?, ?, ?, ?, ?, 1, ?, ?, ?, ?, ?, 'disabled')
        ON CONFLICT(skill_id) DO UPDATE SET
            proficiency=excluded.proficiency, total_attempts=total_attempts+1,
            optimized_prompt=excluded.optimized_prompt, optimized_params=excluded.optimized_params,
            source_event_ids=excluded.source_event_ids, updated_at=excluded.updated_at""",
        (skill_id, skill_id, TASK_PREFERENCE_CATEGORY, TASK_PREFERENCE_CATEGORY, confidence,
         preference, json.dumps(params, ensure_ascii=False), json.dumps(lineage[-100:]), now, now),
    )
    for source in sources:
        await link_skill_source_event(db, skill_id=skill_id, event_id=source, created_at=now)
    await db.execute(
        """INSERT INTO l4_task_defaults(slot_digest, skill_id, accepted_at, revision, scope_digest)
           VALUES (?, ?, ?, 1, ?)
           ON CONFLICT(slot_digest) DO UPDATE SET skill_id=excluded.skill_id,
               accepted_at=excluded.accepted_at, revision=revision+1, scope_digest=excluded.scope_digest""",
        (digest, skill_id, accepted_at, slot.scope_digest),
    )
    return skill_id


class L4TaskPreferenceMixin:
    """Persist only the latest accepted instruction for each task aspect."""

    db_path: str

    def _learning_settings(self) -> MemoryL4Settings | None:
        raise NotImplementedError

    async def initialize(self) -> None:
        raise NotImplementedError

    async def record_task_preference(
        self,
        *,
        user_id: str,
        persona_id: str,
        task_category: str,
        task_scope: str,
        dimension: str | tuple[str, ...],
        preference: str,
        turn_id: str,
        accepted_at: float,
        operation: str = "set",
        confidence: float = 1.0,
        session_id: str = "",
        source_event_ids: Iterable[str] = (),
        post_turn_effect_key: str | None = None,
    ) -> str | None:
        """Apply a complete instruction or its withdrawal, ordered by host acceptance time."""
        owner, persona, category = user_id.strip(), persona_id.strip(), task_category.strip()
        words = _task_words(task_scope)
        if isinstance(dimension, tuple):
            if operation != "withdraw" or len(dimension) < 2 or not all(map(_task_words, dimension)):
                return None
        else:
            dimension = dimension.strip()
            if dimension and not _task_words(dimension):
                return None
        if (
            not all((owner, persona, category, words, preference.strip(), turn_id.strip()))
            or operation not in {"set", "withdraw", "withdraw_scope"}
            or (operation == "withdraw_scope" and dimension)
            or not math.isfinite(accepted_at) or accepted_at <= 0
            or not 0 <= confidence <= 1
        ):
            return None
        sources = normalize_source_event_ids((turn_id, *source_event_ids))
        params = {
            "user_id": owner, "persona_id": persona, "task_category": category,
            "task_scope": task_scope.strip(), "scope_words": words,
            "operation": operation, "session_id": session_id, "turn_id": turn_id,
        }
        await self.initialize()
        settings: MemoryL4Settings | None = self._learning_settings()
        if settings is None or not settings.enabled:
            return None
        async with sqlite_connection_async(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            await db.execute("BEGIN IMMEDIATE")
            if post_turn_effect_key:
                async with db.execute(
                    "SELECT result_json FROM post_turn_effect_receipts WHERE effect_key=?", (post_turn_effect_key,),
                ) as cursor:
                    receipt = await cursor.fetchone()
                if receipt is not None:
                    return str(json.loads(receipt[0])["skill_id"])
            for source in sources:
                if not await skill_accepts_source_event(db, event_id=source):
                    return None

            slots = await _resolve_slots(
                db, scope=(owner, persona, category, words), nominated=dimension,
                statement=preference, accepted_at=accepted_at, operation=operation,
            )
            if not slots:
                return None
            now = time.time()
            written = []
            for slot in slots:
                skill_id = await _persist_slot(
                    db, slot, params=dict(params), sources=list(sources), accepted_at=accepted_at,
                    preference=preference, confidence=confidence, now=now,
                )
                if not skill_id:
                    await db.rollback()
                    return None
                written.append(skill_id)
            skill_id = written[0]
            if post_turn_effect_key:
                await db.execute("INSERT INTO post_turn_effect_receipts VALUES (?, ?, ?)",
                                 (post_turn_effect_key, json.dumps({"skill_id": skill_id}), now))
            settings = self._learning_settings()
            if settings is None or not settings.enabled:
                return None
            await db.commit()
            return skill_id

    async def get_task_preferences(
        self, *, user_id: str, persona_id: str, task_category: str, context_text: str, limit: int = 4,
    ) -> list[dict[str, Any]]:
        """Match owner, persona, category and literal task before filling the prompt budget."""
        owner, persona, category = user_id.strip(), persona_id.strip(), task_category.strip()
        words = _task_words(context_text)
        if not all((owner, persona, category, words)) or limit < 1:
            return []
        settings: MemoryL4Settings | None = self._learning_settings()
        if settings is None or not settings.enabled:
            return []
        await self.initialize()
        async with sqlite_connection_async(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            rows = await db.execute_fetchall(
                f"""SELECT skills.*, current.accepted_at, current.revision
                    FROM l4_task_defaults AS current
                    JOIN procedural_skills AS skills ON skills.skill_id=current.skill_id
                    WHERE skills.skill_category=? AND {active_skill_predicate('skills')}
                      AND json_extract(optimized_params, '$.user_id')=?
                      AND json_extract(optimized_params, '$.persona_id')=?
                      AND json_extract(optimized_params, '$.task_category')=?
                      AND json_extract(optimized_params, '$.operation')='set'
                      AND instr(?, nullif(json_extract(optimized_params, '$.scope_words'), '')) > 0
                    ORDER BY current.accepted_at DESC, skills.skill_id
                    LIMIT ?""",
                (TASK_PREFERENCE_CATEGORY, owner, persona, category, words, limit),
            )
        return [_preference(row) for row in rows]


def _preference(row: aiosqlite.Row) -> dict[str, Any]:
    params = json.loads(row["optimized_params"])
    return {
        "skill_id": row["skill_id"], "skill_category": TASK_PREFERENCE_CATEGORY,
        "task_category": params["task_category"], "task_scope": params["task_scope"],
        "dimension": params["dimension"], "summary": row["optimized_prompt"],
        "revision": row["revision"], "accepted_at": row["accepted_at"],
        "confidence": row["proficiency"], "source_event_ids": json.loads(row["source_event_ids"]),
    }
