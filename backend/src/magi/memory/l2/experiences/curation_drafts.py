"""Private selections and transactional confirmation into direct event members."""

from __future__ import annotations

import json
import time
from typing import Any
from uuid import uuid4

import aiosqlite

from ....core.sqlite import sqlite_connection_async
from ...application_errors import MemoryApplicationError
from .curation import CurationStore, invalid, require_version, unavailable, unrelated_token, verify_refs


def target_revision(item: dict[str, Any]) -> int:
    return int(item["structure_revision"]) << 32 | int(item["decision_revision"])


class DraftStore(CurationStore):
    async def _draft(self, db: aiosqlite.Connection, key: str) -> dict[str, Any]:
        rows = list(
            await db.execute_fetchall(
                "SELECT * FROM experience_drafts WHERE draft_id=? AND owner_id=? AND status='editing'",
                (key, self.owner),
            )
        )
        if not rows:
            raise unavailable()
        item = dict(rows[0])
        item["calendar_offer"] = item["input_fingerprint"].startswith("calendar/")
        item["input_fingerprint"] = item["input_fingerprint"].removeprefix("calendar/")
        item["offered"] = [
            ref["event_id"] for ref in json.loads(item.pop("possible_evidence_json"))
        ]
        item["event_ids"] = json.loads(item.pop("selection_json"))
        if not set(item["event_ids"]) <= set(item["offered"]):
            raise unavailable()
        await verify_refs(db, item["offered"])
        # Millisecond integers survive the Rust JSON gateway and browser round-trip.
        item["revision"] = round(item.pop("updated_at") * 1000)
        item["user_note"] = item.pop("one_sentence_review")
        return item

    async def read_draft(self, key: str) -> dict[str, Any]:
        async with sqlite_connection_async(self.path) as db:
            return await self._draft(db, key)

    async def _target(self, db: aiosqlite.Connection, target: str | None) -> int | None:
        if not target:
            return None
        item = await self.snapshot(db, target)
        if item["progress"] != "ongoing":
            raise invalid("Reopen this experience before adding events")
        return target_revision(item)

    async def create_draft(
        self, request_id: str, body: dict[str, Any], times: dict[str, float]
    ) -> str:
        key = str(uuid4())
        async with self.transaction() as db:
            existing = await self.receipt(db, request_id, ["draft", body], key)
            if existing:
                await self._draft(db, existing)
                return existing
            now = time.time()
            refs = sorted(times, key=lambda ref: (times[ref], ref))
            await verify_refs(db, refs)
            target = body.get("target_experience_id")
            version = await self._target(db, target)
            fingerprint = body.get("input_fingerprint") or ""
            # Calendar offers honor "less" on confirmation even after leaving the original viewport.
            if fingerprint and (
                body.get("time_start") is not None or body.get("time_end") is not None
            ):
                fingerprint = f"calendar/{fingerprint}"
            await db.execute(
                """
                INSERT INTO experience_drafts(draft_id,owner_id,query_text,title,one_sentence_review,
                time_start,time_end,selection_json,possible_evidence_json,target_experience_id,target_revision,
                input_fingerprint,created_at,updated_at) VALUES(?,?,'','','',?,?,?,?,?,?,?,?,?)
                """,
                (
                    key,
                    self.owner,
                    min(times.values()),
                    max(times.values()),
                    json.dumps(refs),
                    json.dumps([{"event_id": ref} for ref in refs]),
                    target,
                    version,
                    fingerprint,
                    now,
                    now,
                ),
            )
        return key

    async def edit(
        self,
        key: str,
        expected: float | None,
        edits: dict[str, Any],
        times: dict[str, float],
        request_id: str | None = None,
    ) -> None:
        async with self.transaction() as db:
            item = await self._draft(db, key)
            if request_id and await self.receipt(
                db, request_id, ["edit", key, expected, edits], key
            ):
                return
            require_version(expected, item["revision"])
            if not edits or set(edits) - {
                "title",
                "user_note",
                "user_cover_asset_ref",
                "event_ids",
                "target_experience_id",
                "manual",
            }:
                raise invalid("Unsupported draft change")
            if "manual" in edits and (
                edits["manual"] is not True or not edits.get("event_ids")
                or "target_experience_id" not in edits or edits["target_experience_id"] is not None
            ):
                raise invalid("A manual draft needs an explicit selection and no target")
            item.update(edits)
            refs = list(dict.fromkeys(item["event_ids"]))
            if not refs or not set(refs) <= set(item["offered"]) or not set(refs) <= times.keys():
                raise invalid("Select at least one available draft event")
            target = item["target_experience_id"]
            version = (
                await self._target(db, target)
                if "target_experience_id" in edits
                else item["target_revision"]
            )
            revision = max(time.time(), (item["revision"] + 1) / 1000)
            await db.execute(
                """
                UPDATE experience_drafts SET title=?,one_sentence_review=?,user_cover_asset_ref=?,
                selection_json=?,time_start=?,time_end=?,target_experience_id=?,target_revision=?,updated_at=?,
                input_fingerprint=CASE WHEN ? THEN '' ELSE input_fingerprint END
                WHERE draft_id=?""",
                (
                    item["title"],
                    item["user_note"],
                    item["user_cover_asset_ref"],
                    json.dumps(refs),
                    min(times[ref] for ref in refs),
                    max(times[ref] for ref in refs),
                    target,
                    version,
                    revision,
                    bool(edits.get("manual")),
                    key,
                ),
            )

    async def discard(self, key: str, expected: float | None) -> None:
        async with self.transaction() as db:
            item = await self._draft(db, key)
            require_version(expected, item["revision"])
            await db.execute("DELETE FROM experience_drafts WHERE draft_id=?", (key,))

    async def completed(self, key: str, expected: float | None, request_id: str) -> str | None:
        return await self.replayed(request_id, ["confirm", key, expected])

    async def confirm(
        self,
        key: str,
        expected: float | None,
        request_id: str,
        times: dict[str, float],
        *,
        verified_fingerprint: str = "",
        verified_pairs: tuple[tuple[str, str], ...] = (),
    ) -> str:
        async with self.transaction() as db:
            target = str(uuid4())
            existing = await self.receipt(db, request_id, ["confirm", key, expected], target)
            if existing:
                await self.snapshot(db, existing)
                return existing
            draft = await self._draft(db, key)
            require_version(expected, draft["revision"])
            require_version(verified_fingerprint, draft["input_fingerprint"])
            if verified_fingerprint:
                # Recheck local decisions under the same lock that writes the new membership.
                refs_json = json.dumps(draft["offered"])
                blocked = await db.execute_fetchall(
                    """
                    SELECT 1 FROM timeline_organization WHERE owner_id=? AND NOT enabled
                    UNION ALL SELECT 1 FROM experience_feedback WHERE owner_id=? AND (? OR kind NOT GLOB 'less/*')
                        AND kind NOT GLOB 'unrelated/*'
                        AND event_id IN (SELECT value FROM json_each(?))
                    UNION ALL SELECT 1 FROM experience_feedback WHERE owner_id=?
                        AND kind IN (SELECT value FROM json_each(?))
                    UNION ALL SELECT 1 FROM experience_members m JOIN experiences e USING(experience_id)
                        WHERE e.owner_id=? AND m.member_type='event' AND m.member_id IN (SELECT value FROM json_each(?))
                    LIMIT 1""",
                    (
                        self.owner,
                        self.owner,
                        draft["calendar_offer"],
                        refs_json,
                        self.owner,
                        json.dumps([unrelated_token(*pair) for pair in verified_pairs]),
                        self.owner,
                        refs_json,
                    ),
                )
                if blocked:
                    raise MemoryApplicationError(
                        reason="conflict", detail="Suggestion was already handled"
                    )

            refs = draft["event_ids"]
            if not set(refs) <= times.keys():
                raise unavailable()
            now = time.time()
            if draft["target_experience_id"]:
                target = draft["target_experience_id"]
                item = await self.snapshot(db, target)
                require_version(draft["target_revision"], target_revision(item))
                if item["progress"] != "ongoing":
                    raise unavailable()
                await db.execute(
                    "UPDATE experience_receipts SET experience_id=? WHERE owner_id=? AND request_id=?",
                    (target, self.owner, request_id),
                )
            else:
                await db.execute(
                    """
                    INSERT INTO experiences(experience_id,owner_id,status,user_label,user_note,user_cover_asset_ref,
                        time_start,time_end,structure_revision,created_at,updated_at)
                    VALUES(?,?,'active',?,?,?,?,?,1,?,?)
                    """,
                    (
                        target,
                        self.owner,
                        draft["title"] or None,
                        draft["user_note"] or None,
                        draft["user_cover_asset_ref"],
                        draft["time_start"],
                        draft["time_end"],
                        now,
                        now,
                    ),
                )
                item = {"experience_id": target, "source_event_ids": [], "excluded_event_ids": []}
            await self.change_members(db, item, "add", refs, times, now)
            await db.execute("DELETE FROM experience_drafts WHERE draft_id=?", (key,))
            return target
