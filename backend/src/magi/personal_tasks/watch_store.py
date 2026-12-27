"""Watch persistence mixed into the existing personal-task store."""

import hashlib
import json
import time
from uuid import uuid4

from ..core.sqlite import SqliteProfile, secure_compact_sqlite, sqlite_connection_async
from .models import TaskConflictError, TaskNotFoundError
from .watch_models import AttentionWatch, WatchFields, WatchMutation, WatchMutationResult

_PROFILE = SqliteProfile(synchronous="FULL")


def watch_from_row(row: dict) -> AttentionWatch:
    return AttentionWatch(
        **json.loads(row["fields_json"]),
        **{
            key: row[key]
            for key in (
                "id",
                "version",
                "status",
                "created_at",
                "updated_at",
                "last_checked_at",
                "has_backlog",
                "check_status",
            )
        },
        result=json.loads(row["result_json"]) if row["result_json"] else None,
    )


class PersonalWatchStoreMixin:
    db_path: str

    async def watch_rows(self, user_id: str, *, offset: int = 0, limit: int = 51) -> list[dict]:
        async with sqlite_connection_async(self.db_path) as db:
            cursor = await db.execute(
                "SELECT * FROM attention_watches WHERE user_id=? ORDER BY updated_at DESC,id LIMIT ? OFFSET ?",
                (user_id, limit, offset),
            )
            return [dict(row) for row in await cursor.fetchall()]

    async def review_watch_rows(self, user_id: str, *, limit: int) -> list[dict]:
        """Select recent prepared changes. The caller must reopen their originals."""
        async with sqlite_connection_async(self.db_path) as db:
            cursor = await db.execute(
                """SELECT w.* FROM attention_watches w
                   LEFT JOIN personal_items p ON p.id=json_extract(w.fields_json,'$.item_id') AND p.user_id=w.user_id
                   WHERE w.user_id=? AND w.status='matched' AND w.result_json IS NOT NULL
                     AND COALESCE(json_extract(w.fields_json,'$.expires_at')>?,1)
                     AND (json_extract(w.fields_json,'$.item_id') IS NULL OR p.status NOT IN ('completed','cancelled'))
                   ORDER BY w.last_checked_at DESC,w.id LIMIT ?""", (user_id, time.time(), limit),
            )
            return [dict(row) for row in await cursor.fetchall()]

    async def watch_row(self, user_id: str, identity: str) -> dict:
        async with sqlite_connection_async(self.db_path) as db:
            cursor = await db.execute(
                "SELECT * FROM attention_watches WHERE user_id=? AND id=?", (user_id, identity)
            )
            row = await cursor.fetchone()
            if row is None:
                raise TaskNotFoundError("Attention watch not found")
            return dict(row)

    async def active_watch_rows(self, user_id: str) -> list[dict]:
        async with sqlite_connection_async(self.db_path) as db:
            cursor = await db.execute(
                "SELECT * FROM attention_watches WHERE user_id=? AND status='active' ORDER BY COALESCE(last_checked_at,0),id",
                (user_id,),
            )
            return [dict(row) for row in await cursor.fetchall()]

    async def mutate_watch(
        self, user_id: str, command: WatchMutation, *, start_after: int | None, source_bindings: dict[str, str],
    ) -> WatchMutationResult:
        digest = hashlib.sha256(command.model_dump_json().encode()).hexdigest()
        now = time.time()
        async with sqlite_connection_async(self.db_path, profile=_PROFILE) as db:
            await db.execute("PRAGMA secure_delete=ON")
            await db.execute("BEGIN IMMEDIATE")
            receipt = await (
                await db.execute(
                    "SELECT * FROM attention_watch_receipts WHERE user_id=? AND request_id=?",
                    (user_id, command.request_id),
                )
            ).fetchone()
            if receipt:
                if receipt["request_hash"] != digest:
                    raise TaskConflictError("Request ID was used for a different watch change")
                row = await (
                    await db.execute(
                        "SELECT * FROM attention_watches WHERE user_id=? AND id=?",
                        (user_id, receipt["watch_id"]),
                    )
                ).fetchone()
                return WatchMutationResult(
                    watch=watch_from_row(dict(row)) if row else None, replayed=True
                )
            identity = command.watch_id or str(uuid4())
            row = await (
                await db.execute(
                    "SELECT * FROM attention_watches WHERE user_id=? AND id=?", (user_id, identity)
                )
            ).fetchone()
            if command.action != "create":
                if row is None:
                    raise TaskNotFoundError("Attention watch not found")
                if row["version"] != command.expected_version:
                    raise TaskConflictError("Attention watch changed; refresh before editing")
            if command.action == "delete":
                await db.execute("DELETE FROM attention_watches WHERE id=?", (identity,))
            else:
                if command.fields is not None:
                    fields = command.fields
                    fields_json = fields.model_dump_json()
                    bindings_json = json.dumps(source_bindings)
                else:
                    if row is None:
                        raise ValueError("A new watch requires complete fields")
                    fields_json = row["fields_json"]
                    fields = WatchFields.model_validate_json(fields_json)
                    bindings_json = row["source_bindings_json"]
                status = {
                    "create": "active",
                    "update": "active",
                    "pause": "paused",
                    "resume": "active",
                    "stop": "stopped",
                }[command.action]
                if status == "active":
                    if start_after is None:
                        raise ValueError("A new watch window requires an ingestion position")
                    if fields.expires_at and fields.expires_at <= now:
                        raise ValueError("Choose a future expiry before resuming this watch")
                    if fields.item_id:
                        parent = await (
                            await db.execute(
                                "SELECT status FROM personal_items WHERE user_id=? AND id=?",
                                (user_id, fields.item_id),
                            )
                        ).fetchone()
                        if not parent or parent[0] in {"completed", "cancelled"}:
                            raise ValueError("The linked personal item must still be open")
                    count = await (
                        await db.execute(
                            "SELECT COUNT(*) FROM attention_watches WHERE user_id=? AND status='active' AND id!=?",
                            (user_id, identity),
                        )
                    ).fetchone()
                    if count is None:
                        raise RuntimeError("Could not check the active watch limit")
                    if count[0] >= 10:
                        raise ValueError(
                            "Pause another watch before adding more than ten active watches"
                        )
                if command.action == "create":
                    await db.execute(
                        "INSERT INTO attention_watches (id,user_id,fields_json,version,status,created_at,updated_at,scan_after,source_bindings_json) VALUES (?,?,?,1,?,?,?,?,?)",
                        (identity, user_id, fields_json, status, now, now, start_after, bindings_json),
                    )
                elif command.action in {"update", "resume"}:
                    await db.execute(
                        "UPDATE attention_watches SET fields_json=?,version=version+1,status=?,updated_at=?,scan_after=?,source_bindings_json=?,last_attempt_at=NULL,has_backlog=0,result_json=NULL,evidence_json='{}',check_status='waiting',last_checked_at=NULL WHERE id=?",
                        (fields_json, status, now, start_after, bindings_json, identity),
                    )
                else:
                    await db.execute(
                        "UPDATE attention_watches SET version=version+1,status=?,updated_at=?,has_backlog=0,check_status='waiting',result_json=NULL,evidence_json='{}' WHERE id=?",
                        (status, now, identity),
                    )
            await db.execute(
                "INSERT INTO attention_watch_receipts VALUES (?,?,?,?)",
                (user_id, command.request_id, digest, identity),
            )
            row = await (
                await db.execute("SELECT * FROM attention_watches WHERE id=?", (identity,))
            ).fetchone()
            await db.commit()
        if command.action in {"delete", "update", "resume"}:
            await secure_compact_sqlite(self.db_path)
        return WatchMutationResult(watch=watch_from_row(dict(row)) if row else None)

    async def reserve_watch_check(self, row: dict) -> float | None:
        """Charge one check and claim the exact saved position in one transaction."""
        now = time.time()
        async with sqlite_connection_async(self.db_path, profile=_PROFILE) as db:
            await db.execute("BEGIN IMMEDIATE")
            counts = await (
                await db.execute(
                    "SELECT COUNT(*),SUM(watch_id=?) FROM attention_watch_attempts WHERE user_id=? AND created_at>?",
                    (row["id"], row["user_id"], now - 86400),
                )
            ).fetchone()
            if counts is None:
                raise RuntimeError("Could not check the watch review budget")
            admitted = counts[0] < 20 and (counts[1] or 0) < 2
            cursor = await db.execute(
                """UPDATE attention_watches SET last_attempt_at=?, check_status=?, has_backlog=1
                   WHERE id=? AND user_id=? AND version=? AND status='active' AND scan_after=?
                   AND last_attempt_at IS ? AND (last_attempt_at IS NULL OR last_attempt_at<=?)""",
                (now, "checking" if admitted else "deferred", row["id"], row["user_id"],
                 row["version"], row["scan_after"], row["last_attempt_at"], now - 3600),
            )
            if not cursor.rowcount:
                return None
            if admitted:
                await db.execute("DELETE FROM attention_watch_attempts WHERE created_at<=?", (now - 86400,))
                await db.execute(
                    "INSERT INTO attention_watch_attempts(user_id,watch_id,created_at) VALUES (?,?,?)",
                    (row["user_id"], row["id"], now),
                )
            await db.commit()
            return now if admitted else None

    async def finish_watch_check(
        self, row: dict, *, after: int, has_backlog: bool,
        result: str | None, evidence: dict[str, str], governance: str,
    ) -> None:
        """Only completed checks may advance coverage or publish a prepared result."""
        now = time.time()
        async with sqlite_connection_async(self.db_path, profile=_PROFILE) as db:
            await db.execute(
                """UPDATE attention_watches
                   SET scan_after=?, has_backlog=?, result_json=?, evidence_json=?, governance_revision=?,
                       check_status=?, last_checked_at=?, last_attempt_at=?,
                       status=CASE WHEN ? THEN 'matched' ELSE status END
                   WHERE id=? AND user_id=? AND version=? AND status='active'
                     AND scan_after=? AND last_attempt_at IS ?
                     AND COALESCE(json_extract(fields_json,'$.expires_at')>?,1)""",
                (after, int(has_backlog and result is None), result, json.dumps(evidence), governance,
                 "matched" if result else "waiting" if has_backlog else "no_match", now, now, int(result is not None),
                 row["id"], row["user_id"], row["version"], row["scan_after"], row["last_attempt_at"], now),
            )
            await db.commit()

    async def interrupt_watch_check(self, row: dict, status: str) -> None:
        """Leave the observation position and last successful check unchanged."""
        async with sqlite_connection_async(self.db_path, profile=_PROFILE) as db:
            await db.execute(
                """UPDATE attention_watches SET check_status=?, last_attempt_at=?,
                       has_backlog=CASE WHEN ? THEN 1 ELSE has_backlog END
                   WHERE id=? AND user_id=? AND version=? AND status='active'
                     AND scan_after=? AND last_attempt_at IS ?""",
                (status, time.time(), int(status == "needs_review"), row["id"], row["user_id"], row["version"],
                 row["scan_after"], row["last_attempt_at"]),
            )
            await db.commit()

    async def invalidate_watch_result(self, row: dict) -> None:
        async with sqlite_connection_async(self.db_path) as db:
            await db.execute("PRAGMA secure_delete=ON")
            await db.execute(
                "UPDATE attention_watches SET result_json=NULL,evidence_json='{}',check_status='invalidated' WHERE id=? AND version=?",
                (row["id"], row["version"]),
            )
            await db.commit()

    async def forget_watch_events(self, event_ids: list[str]) -> None:
        async with sqlite_connection_async(self.db_path) as db:
            await db.execute("PRAGMA secure_delete=ON")
            cursor = await db.execute(
                "UPDATE attention_watches SET result_json=NULL,evidence_json='{}',check_status='invalidated' WHERE EXISTS (SELECT 1 FROM json_each(evidence_json) WHERE key IN (SELECT value FROM json_each(?)))",
                (json.dumps(event_ids),),
            )
            await db.commit()
        if cursor.rowcount:
            await secure_compact_sqlite(self.db_path)

    async def watch_parent_open(self, user_id: str, item_id: str) -> bool:
        """A delayed notification must still have an open parent task."""
        async with sqlite_connection_async(self.db_path) as db:
            async with db.execute(
                "SELECT 1 FROM personal_items WHERE user_id=? AND id=? AND status NOT IN ('completed','cancelled')",
                (user_id, item_id),
            ) as cursor:
                return await cursor.fetchone() is not None

    async def expire_watches(self, user_id: str) -> None:
        async with sqlite_connection_async(self.db_path) as db:
            await db.execute(
                "UPDATE attention_watches SET status=CASE WHEN json_extract(fields_json,'$.expires_at')<=? THEN 'expired' ELSE 'stopped' END,version=version+1,has_backlog=0,check_status='waiting' WHERE user_id=? AND status IN ('active','paused') AND (json_extract(fields_json,'$.expires_at')<=? OR (json_extract(fields_json,'$.item_id') IS NOT NULL AND NOT EXISTS (SELECT 1 FROM personal_items WHERE id=json_extract(fields_json,'$.item_id') AND user_id=attention_watches.user_id AND status NOT IN ('completed','cancelled'))))",
                (time.time(), user_id, time.time()),
            )
            await db.commit()
