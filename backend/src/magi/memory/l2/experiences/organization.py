"""Durable, content-free index of approved timeline object references."""

from __future__ import annotations

import json
import time
from typing import Any

import aiosqlite

from ....core.sqlite import sqlite_connection_async
from ...history_governance import governance_revision
from ...l1.maintenance_contracts import EvidenceBackfillQuery
from ...personal_history import PersonalHistory
from .curation import CurationStore, digest, invalid, require_version, unrelated_token, verify_refs

Row = dict[str, Any]

# Use identical predicates to prove a surface has no omissions and to
# identify the omitted originals within a batch.
_FEEDBACK = """SELECT event_id FROM experience_feedback
    WHERE owner_id=? AND kind NOT GLOB 'unrelated/*'
      AND (? OR kind NOT GLOB 'less/*')"""
_MEMBERS = """SELECT m.member_id FROM experience_members m JOIN experiences e USING(experience_id)
    WHERE e.owner_id=? AND m.member_type='event'
      AND (? OR e.status!='active' OR m.role='excluded')"""


class OrganizationStore(CurationStore):
    async def state(self) -> Row:
        async with sqlite_connection_async(self.path) as db:
            rows = list(
                await db.execute_fetchall(
                    "SELECT * FROM timeline_organization WHERE owner_id=?", (self.owner,)
                )
            )
        return (
            dict(rows[0])
            if rows
            else dict(
                enabled=True,
                model_enabled=False,
                policy="",
                sequence=0,
                through_sequence=0,
                updated_at=None,
                failure=None,
                revision=1,
            )
        )

    async def configure(
        self, *, enabled: bool | None = None, model_enabled: bool | None = None
    ) -> None:
        async with self.transaction() as db:
            await db.execute(
                "INSERT OR IGNORE INTO timeline_organization(owner_id) VALUES(?)", (self.owner,)
            )
            await db.execute(
                """UPDATE timeline_organization SET enabled=coalesce(?,enabled),
                model_enabled=coalesce(?,model_enabled),revision=revision+1 WHERE owner_id=?""",
                (enabled, model_enabled, self.owner),
            )
            if enabled is False or model_enabled is False:
                await db.execute(
                    """DELETE FROM experience_review_previews WHERE experience_id IN
                    (SELECT experience_id FROM experiences WHERE owner_id=?)""",
                    (self.owner,),
                )

    async def failure(self, expected: int) -> None:
        async with self.transaction() as db:
            await db.execute(
                "INSERT OR IGNORE INTO timeline_organization(owner_id) VALUES(?)", (self.owner,)
            )
            await db.execute(
                """UPDATE timeline_organization SET failure='history_unavailable' WHERE owner_id=?
                             AND revision=?""",
                (self.owner, expected),
            )

    async def checkpoint(
        self, history: PersonalHistory, policy_version: str, state: Row
    ) -> tuple[Row, tuple[Any, ...]]:
        """Compare the last committed page with the current history, without reading event bodies."""
        generation, through = await history.memory.l1.history_watermark()
        revision = await governance_revision(history.memory)
        policy = digest([generation, revision[2:], policy_version])
        reset = state["policy"] != policy or state["sequence"] > through
        after = 0 if reset else state["sequence"]
        return {
            "policy": policy,
            "reset": reset,
            "after": after,
            "revision": state["revision"],
            "through": through,
        }, revision

    async def scan(
        self,
        history: PersonalHistory,
        policy_version: str,
        sources: tuple[str, ...],
        limit: int = 250,
    ) -> tuple[Row, list[Row]]:
        batch, revision = await self.checkpoint(history, policy_version, await self.state())
        items = await history.memory.l1.event_repository.scan_evidence_backfill(
            EvidenceBackfillQuery(user_id=self.owner, source_filters=sources),
            after=batch["after"],
            through=batch["through"],
            limit=limit,
        )
        if any(item.record is None for item in items):
            raise ValueError("Unreadable original event")
        ids = [item.event_id for item in items]
        rows = await history.originals(ids) if ids else []
        require_version(revision, await governance_revision(history.memory))
        batch.update(ids=ids, next=items[-1].sequence if len(items) == limit else batch["through"])
        return batch, rows

    async def publish(self, batch: Row, index: list[tuple[str, str, float]]) -> None:
        async with self.transaction() as db:
            await db.execute(
                "INSERT OR IGNORE INTO timeline_organization(owner_id) VALUES(?)", (self.owner,)
            )
            row = (
                list(
                    await db.execute_fetchall(
                        "SELECT revision,enabled,sequence FROM timeline_organization WHERE owner_id=?",
                        (self.owner,),
                    )
                )
            )[0]
            require_version(batch["revision"], row["revision"])
            require_version(True, bool(row["enabled"]))
            if batch["reset"]:
                await db.execute(
                    "DELETE FROM timeline_object_events WHERE owner_id=?", (self.owner,)
                )
            else:
                require_version(batch["after"], row["sequence"])
                await db.execute(
                    """DELETE FROM timeline_object_events WHERE owner_id=?
                    AND event_id IN (SELECT value FROM json_each(?))""",
                    (self.owner, json.dumps(batch["ids"])),
                )
            if index:
                await verify_refs(db, [ref for ref, _, _ in index])
                await db.executemany(
                    "INSERT INTO timeline_object_events(owner_id,event_id,anchor,occurred_at) VALUES(?,?,?,?)",
                    [(self.owner, *values) for values in index],
                )
            await db.execute(
                """UPDATE timeline_organization SET policy=?,sequence=?,through_sequence=?,
                failure=NULL,revision=revision+1,updated_at=CASE WHEN ? THEN ? ELSE updated_at END WHERE owner_id=?""",
                (
                    batch["policy"],
                    batch["next"],
                    batch["through"],
                    batch["next"] == batch["through"],
                    time.time(),
                    self.owner,
                ),
            )

    async def respond(self, action: str, ids: list[str], feedback_kind: str | None) -> None:
        """Scope each decision to one unordered evidence set. Keep no source text."""
        pair = action == "unrelated" or (action == "undo" and feedback_kind == "unrelated")
        if pair and (len(ids) != 2 or ids[0] == ids[1]):
            raise invalid("Choose two distinct originals")
        ids = sorted(set(ids))
        async with self.transaction() as db:
            await verify_refs(db, ids)
            if pair:
                token = unrelated_token(ids[0], ids[1])
                if action == "undo":
                    await db.execute(
                        "DELETE FROM experience_feedback WHERE owner_id=? AND kind=?",
                        (self.owner, token),
                    )
                else:
                    await db.executemany(
                        "INSERT OR IGNORE INTO experience_feedback(owner_id,kind,event_id) VALUES(?,?,?)",
                        [(self.owner, token, key) for key in ids],
                    )
            elif action == "undo":
                if feedback_kind not in {"less", "dismiss"}:
                    raise invalid("Choose the decision to undo")
                await db.executemany(
                    "DELETE FROM experience_feedback WHERE owner_id=? AND kind GLOB ? AND event_id=?",
                    [(self.owner, feedback_kind + "/*", key) for key in ids],
                )
            elif action in {"less", "dismiss"}:
                # The prefix selects the surface. The digest keeps distinct decisions
                # separate when late arrivals cause formerly separate groups to join.
                token = f"{action}/{digest(ids)}"
                await db.executemany(
                    """INSERT OR IGNORE INTO experience_feedback(owner_id,kind,event_id)
                    SELECT ?,?,? WHERE NOT EXISTS (SELECT 1 FROM experience_feedback
                        WHERE owner_id=? AND kind GLOB ? AND event_id=?)""",
                    [(self.owner, token, key, self.owner, action + "/*", key) for key in ids],
                )
            else:
                raise invalid("Unknown feedback action")

    async def history_relation_revision(self) -> int:
        """Read the active episode and confirmed experience dependency fence."""
        async with sqlite_connection_async(self.path, profile="readonly") as db:
            (row,) = await db.execute_fetchall("SELECT relation_revision FROM history_visibility WHERE singleton_id=1")
        return int(row[0])

    async def anchor_rejections(self, origin: str) -> set[tuple[str, str]]:
        """Build an internal suppression set. No pair may admit or disclose an original."""
        async with sqlite_connection_async(self.path, profile="readonly") as db:
            rows = await db.execute_fetchall(
                """SELECT peer.event_id FROM experience_feedback decision
                   JOIN experience_feedback peer USING(owner_id,kind)
                   WHERE decision.owner_id=? AND decision.event_id=?
                     AND decision.kind GLOB 'unrelated/*' AND peer.event_id!=decision.event_id""",
                (self.owner, origin),
            )
        return {(min(origin, row[0]), max(origin, row[0])) for row in rows}

    async def unrelated_pairs(self, ids: list[str]) -> set[tuple[str, str]]:
        """Return only pairs whose two endpoints belong to the current authorized scope."""
        if len(ids) < 2:
            return set()
        async with sqlite_connection_async(self.path, profile="readonly") as db:
            rows = await db.execute_fetchall(
                """SELECT MIN(event_id),MAX(event_id) FROM experience_feedback
                   WHERE owner_id=? AND kind GLOB 'unrelated/*'
                   AND event_id IN (SELECT value FROM json_each(?))
                   GROUP BY kind HAVING count(*)=2""",
                (self.owner, json.dumps(ids)),
            )
        return {(row[0], row[1]) for row in rows}

    async def decisions(
        self, before: int | None, limit: int
    ) -> list[tuple[int, str, list[str]]]:
        async with sqlite_connection_async(self.path) as db:
            rows = await db.execute_fetchall(
                """
                SELECT MAX(rowid),kind,json_group_array(event_id) FROM experience_feedback
                WHERE owner_id=? AND (kind GLOB 'less/*' OR kind GLOB 'dismiss/*' OR kind GLOB 'unrelated/*')
                GROUP BY kind HAVING (? IS NULL OR MAX(rowid) < ?)
                ORDER BY MAX(rowid) DESC LIMIT ?""",
                (self.owner, before, before, limit),
            )
        return [(row[0], row[1].partition("/")[0], json.loads(row[2])) for row in rows]

    async def has_discovery_omissions(self, db: aiosqlite.Connection) -> bool:
        """Check the explicit reader's surface within the caller's visibility snapshot."""
        (row,) = await db.execute_fetchall(
            f"SELECT EXISTS({_FEEDBACK}) OR EXISTS({_MEMBERS})",
            (self.owner, False, self.owner, False),
        )
        return bool(row[0])

    async def omitted_previews(
        self, ids: list[str], *, unsaved_only: bool = False, calendar: bool = True
    ) -> set[str]:
        """Apply preview decisions before ranking. Offers must also skip saved records."""
        if not ids:
            return set()
        async with sqlite_connection_async(self.path, profile="readonly") as db:
            rows = await db.execute_fetchall(
                f"""
                WITH requested AS (SELECT value AS id FROM json_each(?))
                {_FEEDBACK} AND event_id IN (SELECT id FROM requested)
                UNION
                {_MEMBERS} AND m.member_id IN (SELECT id FROM requested)
                """,
                (json.dumps(ids), self.owner, calendar, self.owner, unsaved_only),
            )
        return {row[0] for row in rows}

    async def anchors(
        self,
        start: float | None,
        end: float | None,
        offset: int,
        limit: int,
        *,
        reset: bool,
        pending: list[tuple[str, str, float]],
        anchor: str | None = None,
        target: str | None = None,
    ) -> dict[str, list[Row]]:
        async with sqlite_connection_async(self.path) as db:
            rows = list(
                await db.execute_fetchall(
                    """
                WITH indexed AS (
                    SELECT * FROM timeline_object_events WHERE owner_id=? AND NOT ? AND (? IS NULL OR anchor=?)
                    UNION
                    SELECT ?,json_extract(value,'$[0]'),json_extract(value,'$[1]'),json_extract(value,'$[2]')
                        FROM json_each(?)
                ), selected AS (
                    SELECT anchor, max(CASE WHEN (? IS NULL OR occurred_at>=?)
                        AND (? IS NULL OR occurred_at<?) THEN occurred_at END) AS last_seen
                    FROM indexed WHERE owner_id=? AND (? IS NULL OR anchor IN (
                        SELECT i.anchor FROM indexed i JOIN experience_members m ON m.member_id=i.event_id
                        JOIN experiences e USING(experience_id)
                        WHERE m.member_type='event' AND m.role!='excluded' AND e.owner_id=?
                          AND e.experience_id=? AND e.status='active' AND e.progress='ongoing'
                    )) GROUP BY anchor
                    HAVING last_seen IS NOT NULL AND count(*) > 1
                        AND date(min(occurred_at),'unixepoch','localtime')
                            <> date(max(occurred_at),'unixepoch','localtime')
                    ORDER BY last_seen DESC,anchor LIMIT ? OFFSET ?
                )
                SELECT t.event_id,t.anchor,t.occurred_at,f.kind,m.experience_id,m.role,
                    e.status,e.progress,e.structure_revision,e.decision_revision
                FROM selected JOIN indexed t USING(anchor)
                LEFT JOIN experience_feedback f ON f.owner_id=t.owner_id AND f.event_id=t.event_id
                    AND f.kind NOT GLOB 'unrelated/*'
                LEFT JOIN experience_members m ON m.member_id=t.event_id AND m.member_type='event'
                LEFT JOIN experiences e ON e.experience_id=m.experience_id AND e.owner_id=t.owner_id
                WHERE t.owner_id=? ORDER BY selected.last_seen DESC,t.anchor,t.occurred_at,t.event_id
                """,
                    (
                        self.owner,
                        reset,
                        anchor,
                        anchor,
                        self.owner,
                        json.dumps(
                            [entry for entry in pending if anchor is None or entry[1] == anchor]
                        ),
                        start,
                        start,
                        end,
                        end,
                        self.owner,
                        target,
                        self.owner,
                        target,
                        limit,
                        offset,
                        self.owner,
                    ),
                )
            )
        result: dict[str, list[Row]] = {}
        for row in rows:
            result.setdefault(row["anchor"], []).append(dict(row))
        return result
