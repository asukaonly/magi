"""Event-bound, content-free receipts for changes committed by the memory writer."""

from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

import aiosqlite

from ...core.sqlite import sqlite_connection_async
from .batch_models import L2ProjectionLease
from .corrections.service import MemoryCorrectionConflictError
from .projection.fencing import assert_current_projection_attempt
from .projection.governance import active_projection_event_predicate
from .storage.database import CognitionDatabase
from .storage.rows import assertion_row_to_dict


def receipt_key(*parts: object) -> str:
    return hashlib.sha256(json.dumps(parts, separators=(",", ":")).encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class ChatAddressEdit:
    event_id: str
    change_id: str
    expected_assertion_id: str | None
    expected_updated_at: float | None
    proposal_id: str | None = None
    proposal_updated_at: float | None = None


async def record_chat_change(
    db: aiosqlite.Connection,
    *,
    event_id: str,
    assertion_id: str | None,
    previous_assertion_id: str | None,
    action: str,
    now: float,
) -> None:
    """Run inside the originating transaction. A replay must not undo dismissal."""
    await db.execute(
        """INSERT INTO l2_chat_changes
           (event_id, change_id, action, assertion_id, previous_assertion_id, created_at)
           VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(event_id, change_id) DO NOTHING""",
        (event_id, receipt_key(event_id, assertion_id, action), action, assertion_id, previous_assertion_id, now),
    )


async def check_chat_edit(
    db: aiosqlite.Connection, *, edit: ChatAddressEdit, current: aiosqlite.Row | None,
) -> None:
    """Fence a chat edit against concurrent changes to the name, source or proposal."""
    current_id = current["assertion_id"] if current else None
    current_version = current["updated_at"] if current else None
    if (current_id, current_version) != (edit.expected_assertion_id, edit.expected_updated_at):
        raise MemoryCorrectionConflictError("The address has changed")
    async with db.execute(
        f"""SELECT 1 FROM l2_projection_jobs j WHERE j.event_id = ? AND j.status = 'completed'
            AND {active_projection_event_predicate('j.event_id')}
            AND NOT EXISTS (SELECT 1 FROM l2_chat_changes
                            WHERE event_id = j.event_id AND change_id = ? AND dismissed_at IS NOT NULL)""",
        (edit.event_id, edit.change_id),
    ) as cursor:
        if not await cursor.fetchone():
            raise MemoryCorrectionConflictError("The chat proposal is no longer available")
    if edit.proposal_id:
        async with db.execute(
            """SELECT 1 FROM tom_trait_assertions
               WHERE assertion_id = ? AND updated_at = ? AND status = 'shadow'""",
            (edit.proposal_id, edit.proposal_updated_at),
        ) as cursor:
            if not await cursor.fetchone():
                raise MemoryCorrectionConflictError("The proposed address has changed")


async def record_chat_edit(
    db: aiosqlite.Connection, *, edit: ChatAddressEdit, assertion_id: str, now: float,
) -> None:
    await db.execute(
        """INSERT INTO l2_chat_changes (event_id, change_id, action, assertion_id, created_at)
           VALUES (?, ?, 'set', ?, ?) ON CONFLICT(event_id, change_id) DO UPDATE SET
           action = 'set', assertion_id = excluded.assertion_id, previous_assertion_id = NULL""",
        (edit.event_id, edit.change_id, assertion_id, now),
    )


@dataclass(frozen=True, slots=True)
class ChatChange:
    event_id: str
    change_id: str
    action: str
    assertion: dict[str, Any] | None = None
    previous_assertion_id: str | None = None


class ChatChangeRepository:
    def __init__(self, database: CognitionDatabase) -> None:
        self._database = database

    async def record_requests(self, event_ids: Iterable[str], *, leases: Iterable[L2ProjectionLease]) -> None:
        """Capture explicit retention of the original L1 event, even without an L2 claim."""
        await self._database.initialize()
        bound = tuple(leases)
        eligible = {lease.event_id for lease in bound}
        async with sqlite_connection_async(self._database.db_path) as db:
            await db.execute("BEGIN IMMEDIATE")
            if bound:
                await assert_current_projection_attempt(db, bound)
            for event_id in event_ids:
                if not bound or event_id in eligible:
                    await record_chat_change(
                        db, event_id=event_id, assertion_id=None, previous_assertion_id=None,
                        action="remember", now=time.time(),
                    )
            await db.commit()

    async def read(
        self, *, event_id: str, subject_id: str, allow_manual_address: bool = False,
    ) -> tuple[str, list[ChatChange]]:
        """Never reconstruct a change from a profile diff or unrelated evidence."""
        await self._database.initialize()
        async with sqlite_connection_async(self._database.db_path) as db:
            db.row_factory = aiosqlite.Row
            await db.execute("BEGIN")
            async with db.execute(
                f"""SELECT status FROM l2_projection_jobs j WHERE event_id = ?
                    AND {active_projection_event_predicate('j.event_id')}""", (event_id,),
            ) as cursor:
                job = await cursor.fetchone()
            if not job or job["status"] in {"pending", "queued", "running"}:
                return "pending", []
            if job["status"] != "completed":
                return ("failed" if job["status"] == "failed" else "empty"), []
            async with db.execute(
                """SELECT c.change_id, c.action, c.previous_assertion_id AS previous_id,
                          c.assertion_id AS target_id, c.dismissed_at, a.*
                   FROM l2_chat_changes c
                   LEFT JOIN tom_trait_assertions a ON c.assertion_id = a.assertion_id
                   WHERE c.event_id = ? ORDER BY c.created_at, c.change_id""", (event_id,),
            ) as cursor:
                rows = await cursor.fetchall()
            if not rows and allow_manual_address:
                async with db.execute(
                    """SELECT 1 FROM tom_trait_assertions WHERE entity_id = ?
                       AND trait_name = 'communication.address.preferred' LIMIT 1""", (subject_id,),
                ) as cursor:
                    if not await cursor.fetchone():
                        manual = ChatChange(event_id, receipt_key(event_id, None, "manual"), "manual")
                        return "ready", [manual]
        specific = any(row["target_id"] for row in rows)
        # A single rename may yield both a new name and a prohibition of the old one.
        renamed = any(
            row["trait_name"] == "communication.address.preferred" and row["action"] in {"set", "change", "correct"}
            for row in rows
        )
        changes = []
        now = time.time()
        for row in rows:
            if row["dismissed_at"] is not None or (renamed and row["action"] == "stop"):
                continue
            if not row["target_id"]:
                if not specific and row["action"] == "remember":
                    changes.append(ChatChange(event_id, row["change_id"], "remember"))
                continue
            if (
                row["entity_id"] != subject_id or row["entity_type"] != "user"
                or row["status"] not in {"active", "stable", "corroborated", "tentative", "shadow"}
                or row["validation_state"] not in {"stable", "corroborated", "tentative", "shadow"}
                or row["user_feedback"] == "rejected"
                or str(row["authority_ref"] or "").startswith("forget:")
                or (row["expires_at"] is not None and row["expires_at"] <= now)
                or (row["valid_from"] is not None and row["valid_from"] > now)
                or (row["valid_to"] is not None and row["valid_to"] <= now)
                or not str(row["trait_value"] or "").strip()
            ):
                continue
            changes.append(ChatChange(
                event_id, row["change_id"], row["action"], assertion_row_to_dict(row), row["previous_id"],
            ))
        return ("ready" if changes else "empty"), changes

    async def dismiss(self, change: ChatChange) -> None:
        """Hide only this receipt. Dismissal is not rejection of memory."""
        await self._database.initialize()
        async with sqlite_connection_async(self._database.db_path) as db:
            await db.execute("BEGIN IMMEDIATE")
            if change.action == "manual":
                await check_chat_edit(db, edit=ChatAddressEdit(change.event_id, change.change_id, None, None), current=None)
                await record_chat_change(
                    db, event_id=change.event_id, assertion_id=None, previous_assertion_id=None,
                    action="manual", now=time.time(),
                )
            target = change.assertion or {}
            result = await db.execute(
                """UPDATE l2_chat_changes SET dismissed_at = ?
                   WHERE event_id = ? AND change_id = ? AND action = ? AND dismissed_at IS NULL
                     AND (assertion_id IS NULL OR assertion_id IN (
                         SELECT assertion_id FROM tom_trait_assertions WHERE assertion_id = ? AND updated_at = ?))""",
                (time.time(), change.event_id, change.change_id, change.action,
                 target.get("assertion_id"), target.get("updated_at")),
            )
            if not result.rowcount:
                raise MemoryCorrectionConflictError("This receipt is no longer available")
            await db.commit()
