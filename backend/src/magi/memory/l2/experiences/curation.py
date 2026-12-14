"""Atomic, owner-bound persistence for the timeline's confirmed event selections."""

from __future__ import annotations

from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
import hashlib
import json
import time
from typing import Any

import aiosqlite

from ....core.sqlite import sqlite_connection_async, sqlite_transaction_async
from ...application_errors import MemoryApplicationError
from .chapter_membership import clear_missing_chapter_links, reconcile_chapters
from .codec import experience_chapter_row_to_dict, experience_row_to_dict
from .experience_rows import _write_experience_chapters
from .experience_sources import _event_references_are_active
from .source_event_forgetting import retract_dependent_fields


def digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def unrelated_token(left: str, right: str) -> str:
    """A decision has no direction and keeps no copy of either original."""
    return "unrelated/" + digest(sorted((left, right)))


def require_version(expected: object, actual: object) -> None:
    if expected is None:
        raise MemoryApplicationError(reason="precondition_required", detail="Missing revision")
    if expected != actual:
        raise MemoryApplicationError(
            reason="conflict", detail="Selection changed. Reload before saving."
        )


def unavailable() -> MemoryApplicationError:
    return MemoryApplicationError(reason="not_found", detail="The requested record is unavailable")


def invalid(message: str) -> MemoryApplicationError:
    return MemoryApplicationError(reason="invalid_request", detail=message)


async def verify_refs(db: aiosqlite.Connection, refs: list[str]) -> None:
    if not refs or not await _event_references_are_active(db, refs):
        raise unavailable()


async def withdraw_generated(db: aiosqlite.Connection, key: str) -> None:
    """Retire the generated version while preserving independently written text."""
    await db.execute(
        """UPDATE experiences SET title=NULL, magi_interpretation=NULL, intent=NULL, outcome=NULL,
            narrative_score=0 WHERE experience_id=?""",
        (key,),
    )
    await db.execute(
        "DELETE FROM experience_dependencies WHERE experience_id=? AND field='review'", (key,)
    )


async def restrict_structure(db: aiosqlite.Connection, key: str, now: float) -> None:
    """Recompute a committed selection after a member or source withdrawal."""
    rows = list(
        await db.execute_fetchall(
            """SELECT member_id,occurred_at FROM experience_members
           WHERE experience_id=? AND member_type='event' AND role!='excluded' ORDER BY occurred_at,member_id""",
            (key,),
        )
    )
    refs_json = json.dumps(sorted({str(row[0]) for row in rows}))
    await withdraw_generated(db, key)
    await reconcile_chapters(db, key, (row[0] for row in rows), now)
    if not rows:
        await db.execute("DELETE FROM experience_dependencies WHERE experience_id=?", (key,))
        await db.execute("DELETE FROM experience_members WHERE experience_id=?", (key,))
        # No old commit may silently change from joining a target to creating a new one.
        await db.execute(
            """UPDATE experience_drafts SET target_experience_id=NULL,target_revision=NULL,
               detached=1,input_fingerprint='',updated_at=max(?,updated_at+0.001)
               WHERE target_experience_id=? AND status='editing'""",
            (now, key),
        )
        await db.execute(
            """UPDATE experiences SET status='invalidated',user_label=NULL,user_note=NULL,
               user_cover_asset_ref=NULL,user_pinned=0,source_event_count=0,updated_at=?,
               structure_revision=structure_revision+1 WHERE experience_id=?""",
            (now, key),
        )
        return
    affected = await db.execute_fetchall(
        """SELECT DISTINCT field FROM experience_dependencies
           WHERE experience_id=? AND event_id NOT IN (SELECT value FROM json_each(?))""",
        (key, refs_json),
    )
    await retract_dependent_fields(db, [(key, row[0]) for row in affected])
    times = [float(row[1]) for row in rows if row[1] is not None]
    if len(times) != len(rows):
        raise invalid("Missing occurrence time")
    await db.execute(
        """UPDATE experiences SET time_start=?,time_end=?,source_event_count=?,updated_at=?,
           structure_revision=structure_revision+1 WHERE experience_id=?""",
        (min(times), max(times), len(rows), now, key),
    )


@dataclass(frozen=True)
class CurationStore:
    """Writes run under the caller's memory maintenance guard."""

    path: str
    owner: str

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[aiosqlite.Connection]:
        async with sqlite_transaction_async(self.path) as db:
            await db.execute("BEGIN IMMEDIATE")
            yield db

    async def receipt(
        self, db: aiosqlite.Connection, request_id: str, payload: object, key: str
    ) -> str | None:
        """Reserve a request in the mutation transaction or return its committed identity."""
        fingerprint = digest(payload)
        previous = list(
            await db.execute_fetchall(
                "SELECT digest,experience_id FROM experience_receipts WHERE owner_id=? AND request_id=?",
                (self.owner, request_id),
            )
        )
        if previous:
            require_version(fingerprint, previous[0][0])
            if not previous[0][1]:
                raise unavailable()
            return str(previous[0][1])
        await db.execute(
            "INSERT INTO experience_receipts(owner_id,request_id,digest,experience_id) VALUES(?,?,?,?)",
            (self.owner, request_id, fingerprint, key),
        )
        return None

    async def replayed(self, request_id: str, payload: object) -> str | None:
        async with sqlite_connection_async(self.path) as db:
            rows = list(
                await db.execute_fetchall(
                    "SELECT digest,experience_id FROM experience_receipts WHERE owner_id=? AND request_id=?",
                    (self.owner, request_id),
                )
            )
            if not rows:
                return None
            require_version(digest(payload), rows[0][0])
            if not rows[0][1]:
                raise unavailable()
            return str(rows[0][1])

    async def snapshot(
        self,
        db: aiosqlite.Connection,
        key: str,
        *,
        hidden: bool = False,
    ) -> dict[str, Any]:
        rows = list(
            await db.execute_fetchall(
                """SELECT * FROM experiences WHERE experience_id=? AND owner_id=?
               AND (status='active' OR (? AND status='hidden'))""",
                (key, self.owner, hidden),
            )
        )
        if not rows:
            raise unavailable()
        item = experience_row_to_dict(rows[0])
        members = await db.execute_fetchall(
            """SELECT member_id,role FROM experience_members WHERE experience_id=? AND member_type='event'
               ORDER BY occurred_at,member_id""",
            (key,),
        )
        item["source_event_ids"] = [row[0] for row in members if row[1] != "excluded"]
        item["excluded_event_ids"] = [row[0] for row in members if row[1] == "excluded"]
        if len(item["source_event_ids"]) != item["source_event_count"]:
            raise unavailable()
        dependencies = await db.execute_fetchall(
            "SELECT DISTINCT event_id FROM experience_dependencies WHERE experience_id=?", (key,)
        )
        if not {row[0] for row in dependencies} <= set(item["source_event_ids"]):
            raise unavailable()
        await verify_refs(db, item["source_event_ids"])
        item["chapters"] = [
            experience_chapter_row_to_dict(row)
            for row in await db.execute_fetchall(
                "SELECT * FROM experience_chapters WHERE experience_id=? ORDER BY position",
                (key,),
            )
        ]
        return item

    async def read(self, key: str, *, hidden: bool = False) -> dict[str, Any]:
        async with sqlite_connection_async(self.path) as db:
            await db.execute("BEGIN")
            return await self.snapshot(db, key, hidden=hidden)

    async def apply(
        self,
        *,
        key: str,
        request_id: str,
        command: dict[str, Any],
        times: Mapping[str, float],
        review: str | None = None,
    ) -> None:
        async with self.transaction() as db:
            if await self.receipt(db, request_id, ["apply", key, command], key):
                return
            item = await self.snapshot(db, key, hidden=True)
            require_version(command.get("expected_structure_revision"), item["structure_revision"])
            require_version(command.get("expected_decision_revision"), item["decision_revision"])
            action = command["action"]
            if (item["status"] == "hidden") != (action == "unhide"):
                raise unavailable()
            ids = list(dict.fromkeys(command.get("event_ids") or []))
            now = time.time()
            if action in {"remove", "add", "restore"}:
                await self.change_members(db, item, action, ids, times, now)
            elif action == "chapters":
                await self.save_chapters(db, item, command["chapters"], now)
            elif action in {"complete", "reopen", "hide", "unhide"}:
                status = "hidden" if action == "hide" else "active"
                progress = {"complete": "completed", "reopen": "ongoing"}.get(
                    action, item["progress"]
                )
                await db.execute(
                    """UPDATE experiences SET progress=?,status=?,updated_at=?,decision_revision=decision_revision+1
                       WHERE experience_id=?""",
                    (progress, status, now, key),
                )
            elif action == "delete" and command.get("confirmed") is True:
                await db.executemany(
                    "INSERT OR IGNORE INTO experience_feedback(owner_id,kind,event_id) VALUES(?,'deleted',?)",
                    [(self.owner, ref) for ref in item["source_event_ids"]],
                )
                await db.execute("DELETE FROM experience_members WHERE experience_id=?", (key,))
                await restrict_structure(db, key, now)
            elif action in {"reject_review", "accept_review"}:
                if action == "accept_review" and not review:
                    raise invalid("Missing review")
                if action == "accept_review":
                    rows = list(
                        await db.execute_fetchall(
                            "SELECT content FROM experience_review_previews WHERE experience_id=? AND preview_id=?",
                            (key, command.get("preview_id")),
                        )
                    )
                    if not rows or json.loads(rows[0][0]).get("content") != review:
                        raise unavailable()
                await withdraw_generated(db, key)
                await db.execute(
                    """UPDATE experiences SET magi_interpretation=?,review_rejected=?,
                       decision_revision=decision_revision+1,updated_at=? WHERE experience_id=?""",
                    (review, action == "reject_review", now, key),
                )
                if review:
                    await db.executemany(
                        "INSERT INTO experience_dependencies(experience_id,field,event_id) VALUES(?,'review',?)",
                        [(key, ref) for ref in item["source_event_ids"]],
                    )
            else:
                raise invalid("Unsupported action or missing confirmation")

    async def change_members(
        self,
        db: aiosqlite.Connection,
        item: dict[str, Any],
        action: str,
        ids: list[str],
        times: Mapping[str, float],
        now: float,
    ) -> None:
        key = item["experience_id"]
        await verify_refs(db, ids)
        active = set(item["source_event_ids"])
        excluded = set(item["excluded_event_ids"])
        if action == "remove":
            if not set(ids) <= active or not active.difference(ids):
                raise invalid("Removal requires a remaining event")
            prior = {
                ref: chapter["chapter_id"]
                for chapter in item["chapters"]
                for ref in chapter["event_ids"]
            }
            await db.executemany(
                """UPDATE experience_members SET role='excluded',excluded_chapter_id=?
                   WHERE experience_id=? AND member_type='event' AND member_id=?""",
                [(prior.get(ref), key, ref) for ref in ids],
            )
        else:
            if action == "restore" and not set(ids) <= excluded:
                raise invalid("Only excluded events can be restored")
            if action == "add" and (excluded | active).intersection(ids):
                raise invalid("An existing selection requires explicit removal or restoration")
            if not set(ids) <= times.keys():
                raise unavailable()
            await db.executemany(
                """INSERT INTO experience_members(experience_id,member_type,member_id,role,confidence,added_at,occurred_at)
                   VALUES(?,'event',?,'core',1,?,?) ON CONFLICT(experience_id,member_type,member_id)
                   DO UPDATE SET role='core',occurred_at=excluded.occurred_at""",
                [(key, ref, now, times[ref]) for ref in ids],
            )
        await restrict_structure(db, key, now)

    async def save_chapters(
        self,
        db: aiosqlite.Connection,
        item: dict[str, Any],
        chapters: list[dict[str, Any]],
        now: float,
    ) -> None:
        ids = [ref for chapter in chapters for ref in chapter["event_ids"]]
        if len(set(ids)) != len(ids) or not set(ids) <= set(item["source_event_ids"]):
            raise invalid("Chapter membership must be disjoint and within the experience")
        if len({c["chapter_id"] for c in chapters}) != len(chapters):
            raise invalid("Duplicate chapter")
        key = item["experience_id"]
        await _write_experience_chapters(db, experience_id=key, chapters=chapters, now=now)
        await clear_missing_chapter_links(db, key)
        await withdraw_generated(db, key)
        await db.execute(
            "UPDATE experiences SET updated_at=?, structure_revision=structure_revision+1 WHERE experience_id=?",
            (now, key),
        )

    async def annotate(self, key: str, expected: str | None, edits: dict[str, Any]) -> None:
        async with self.transaction() as db:
            item = await self.snapshot(db, key)
            require_version(expected, item["annotation_revision"])
            allowed = {"user_label", "user_note", "user_pinned", "user_cover_asset_ref"}
            if not edits or set(edits) - allowed:
                raise invalid("Invalid annotation")
            if {"user_label", "user_note"}.intersection(edits):
                await withdraw_generated(db, key)
            fields = ",".join(f"{field}=?" for field in edits)
            # Pinning changes annotation concurrency and ordering, not the evidence
            # or the lifecycle of an existing continuation target.
            if set(edits) != {"user_pinned"}:
                fields += ",decision_revision=decision_revision+1"
            await db.execute(
                f"UPDATE experiences SET {fields},updated_at=? WHERE experience_id=?",
                (*edits.values(), time.time(), key),
            )
