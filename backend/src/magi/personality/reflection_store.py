"""Persistence for bounded reflection runs and user-suppressed thoughts."""

from collections.abc import Awaitable, Callable
import hashlib
import json
import time

import aiosqlite

from ..core.sqlite import sqlite_connection_async, secure_compact_sqlite
from .reflection_lineage import ReflectionLineage
from .reflection_models import PersonaReflection, ReflectionDraft


class ReflectionStore:
    def __init__(self, db_path: str) -> None:
        self.db_path = db_path

    async def forget_events(self, event_ids: list[str]) -> None:
        if not event_ids:
            return
        async with sqlite_connection_async(self.db_path) as db:
            await db.execute(
                # An incomplete manifest cannot prove a forgotten input was absent.
                """DELETE FROM persona_reflections WHERE CASE
                     WHEN NOT json_valid(evidence_json) THEN 1
                     WHEN json_type(evidence_json, '$.events') IS NOT 'object' THEN 1
                     WHEN json_type(evidence_json, '$.parents') IS NOT 'array' THEN 1
                     WHEN json_type(evidence_json, '$.references') IS NOT 'array' THEN 1
                     ELSE EXISTS (SELECT 1 FROM json_each(evidence_json, '$.events')
                                  WHERE key IN (SELECT value FROM json_each(?1)))
                       OR EXISTS (SELECT 1 FROM json_each(evidence_json, '$.references')
                                  WHERE value IN (SELECT value FROM json_each(?1))) END""",
                (json.dumps(event_ids),),
            )
            await db.commit()
        # A retry may follow a crash after commit but before physical cleanup.
        await secure_compact_sqlite(self.db_path)

    async def rows(
        self, user_id: str, persona_id: str, *, limit: int = 100, active_only: bool = False,
        persona_revision: float | None = None,
    ) -> list[dict]:
        """Select the current identity before limiting results. Governance can still inspect every revision."""
        async with sqlite_connection_async(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                "SELECT * FROM persona_reflections WHERE user_id=? AND persona_id=? AND (?=0 OR status='active') "
                "AND (? IS NULL OR persona_revision=?) "
                "ORDER BY created_at DESC, id DESC LIMIT ?",
                (user_id, persona_id, active_only, persona_revision, persona_revision, limit),
            )
            return [dict(row) for row in await cursor.fetchall()]

    @staticmethod
    def thought(row: dict) -> PersonaReflection:
        return PersonaReflection(
            **json.loads(row["content_json"]), id=row["id"], persona_id=row["persona_id"],
            created_at=row["created_at"], status=row["status"],
        )

    async def reserve(self, user_id: str, persona_id: str, run_key: str, *, daily_limit: int) -> bool:
        now = time.time()
        async with sqlite_connection_async(self.db_path) as db:
            await db.execute("BEGIN IMMEDIATE")
            (usage,) = await db.execute_fetchall(
                "SELECT COALESCE(SUM(attempts),0) FROM persona_reflection_runs WHERE user_id=? AND created_at>?",
                (user_id, now - 86400),
            )
            if usage[0] >= daily_limit:
                return False
            cursor = await db.execute("SELECT status, created_at FROM persona_reflection_runs WHERE run_key=?", (run_key,))
            previous = await cursor.fetchone()
            if previous and (previous[0] == "completed" or now - previous[1] < 3600):
                return False
            await db.execute(
                "INSERT INTO persona_reflection_runs (run_key,user_id,persona_id,created_at,status) VALUES (?, ?, ?, ?, 'running') "
                "ON CONFLICT(run_key) DO UPDATE SET created_at=excluded.created_at, status='running', attempts=attempts+1",
                (run_key, user_id, persona_id, now),
            )
            await db.commit()
            return True

    async def finish(self, run_key: str, status: str) -> None:
        async with sqlite_connection_async(self.db_path) as db:
            await db.execute("UPDATE persona_reflection_runs SET status=? WHERE run_key=?", (status, run_key))
            await db.commit()

    async def last_run(self, user_id: str, persona_id: str) -> dict | None:
        async with sqlite_connection_async(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                "SELECT created_at, status FROM persona_reflection_runs WHERE user_id=? AND persona_id=? ORDER BY created_at DESC LIMIT 1",
                (user_id, persona_id),
            )
            row = await cursor.fetchone()
            return dict(row) if row else None

    async def claim_share(self, user_id: str, persona_id: str, identity: str) -> bool:
        now = time.time()
        async with sqlite_connection_async(self.db_path) as db:
            await db.execute("BEGIN IMMEDIATE")
            cursor = await db.execute("SELECT 1 FROM persona_reflections WHERE user_id=? AND shared_at>? LIMIT 1", (user_id, now - 86400))
            if await cursor.fetchone():
                return False
            cursor = await db.execute(
                "UPDATE persona_reflections SET shared_at=? WHERE id=? AND user_id=? AND persona_id=? AND status='active' AND shared_at IS NULL",
                (now, identity, user_id, persona_id),
            )
            await db.commit()
            return cursor.rowcount > 0

    async def publish(
        self, user_id: str, persona_id: str, *, run_key: str, drafts: list[ReflectionDraft],
        lineage: ReflectionLineage, persona_revision: float, governance_revision: str,
        still_current: Callable[[], Awaitable[bool]],
    ) -> bool:
        """Keep the reviewed batch and its supersessions invisible until the last policy check."""
        # One active entry per topic. Only reviewed drafts can claim the first slot.
        topics: dict[str, ReflectionDraft] = {}
        for draft in drafts:
            topics.setdefault(draft.topic.strip().casefold(), draft)

        async with sqlite_connection_async(self.db_path) as db:
            await db.execute("BEGIN IMMEDIATE")
            for topic, draft in topics.items():
                identity = hashlib.sha256(f"{run_key}:{topic}".encode()).hexdigest()
                cursor = await db.execute(
                    "SELECT 1 FROM persona_reflections WHERE user_id=? AND persona_id=? AND topic=? AND status='dismissed'",
                    (user_id, persona_id, topic),
                )
                if await cursor.fetchone():
                    continue
                await db.execute(
                    "UPDATE persona_reflections SET status='stale' WHERE user_id=? AND persona_id=? AND topic=? "
                    "AND id!=? AND status='active' AND persona_revision=?",
                    (user_id, persona_id, topic, identity, persona_revision),
                )
                await db.execute(
                    "INSERT INTO persona_reflections "
                    "(id,user_id,persona_id,topic,content_json,evidence_json,persona_revision,governance_revision,created_at) "
                    "VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO NOTHING",
                    (identity, user_id, persona_id, topic, draft.model_dump_json(), lineage.model_dump_json(),
                     persona_revision, governance_revision, time.time()),
                )
            if not await still_current():
                await db.rollback()
                return False
            await db.commit()
            return True

    async def set_status(self, user_id: str, persona_id: str, identity: str, status: str) -> bool:
        async with sqlite_connection_async(self.db_path) as db:
            await db.execute("BEGIN IMMEDIATE")
            cursor = await db.execute(
                "UPDATE persona_reflections SET status=? WHERE user_id=? AND persona_id=? AND id=? AND status!='dismissed'",
                (status, user_id, persona_id, identity),
            )
            if status == "dismissed" and cursor.rowcount:
                await db.execute(
                    """UPDATE persona_reflections SET status='stale'
                       WHERE user_id=? AND persona_id=? AND status='active' AND
                       CASE WHEN json_valid(evidence_json) THEN EXISTS (
                           SELECT 1 FROM json_each(evidence_json, '$.parents') WHERE value=?
                       ) ELSE 1 END""",
                    (user_id, persona_id, identity),
                )
            await db.commit()
            return cursor.rowcount > 0
