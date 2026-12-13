"""Bounded, policy-checked experience and draft projections for personal readers."""

from __future__ import annotations

import json
from typing import Any

from ....core.sqlite import sqlite_connection_async
from ...history_governance import governance_revision
from ...personal_history import PersonalHistory
from .authority import authorized, evidence
from .codec import experience_row_to_dict
from .curation import digest, require_version, unavailable
from .curation_drafts import DraftStore

Row = dict[str, Any]


def version(item: Row) -> str:
    return digest(
        [
            item["experience_id"],
            item["structure_revision"],
            item["decision_revision"],
            item["annotation_revision"],
        ]
    )


def continuation(scope: object, offset: int) -> str:
    return f"{offset}.{digest([scope, offset])}"


def start_offset(scope: object, cursor: str | None) -> int:
    if cursor is None:
        return 0
    value = cursor.partition(".")[0]
    if not value.isdecimal() or len(value) > 12:
        raise unavailable()
    require_version(cursor, continuation(scope, int(value)))
    return int(value)


def _summary(item: Row, first: Row) -> Row:
    return {
        **{
            k: item[k]
            for k in (
                "experience_id",
                "user_label",
                "user_note",
                "user_cover_asset_ref",
                "user_pinned",
                "time_start",
                "time_end",
                "source_event_count",
                "progress",
                "status",
            )
        },
        "display_title": item["user_label"] or evidence(first)["content_preview"],
    }


def _draft_summary(item: Row) -> Row:
    return {
        k: item[k] for k in ("draft_id", "time_start", "time_end", "title", "user_cover_asset_ref")
    }


class ExperienceReader:
    def __init__(self, history: PersonalHistory):
        self.history = history
        self.store = DraftStore(history.memory.l2.db_path, history.user_id)

    async def collection(
        self,
        *,
        drafts: bool,
        status: str = "active",
        progress: str | None = None,
        limit: int,
        cursor: str | None,
    ) -> Row:
        revision = await governance_revision(self.history.memory)
        async with sqlite_connection_async(self.store.path) as db:
            await db.execute("BEGIN")
            base = "experience_drafts" if drafts else "experiences"
            where = "owner_id=? AND status=?"
            params = [self.store.owner, "editing" if drafts else status]
            if progress and not drafts:
                where += " AND progress=?"
                params.append(progress)
            count, latest = (
                await db.execute_fetchall(
                    f"SELECT count(*),max(updated_at) FROM {base} WHERE {where}", params
                )
            )[0]
            scope = [self.history.client_id, revision, base, params, count, latest]
            offset = start_offset(scope, cursor)
            columns = (
                "*"
                if drafts
                else """*, (SELECT json_group_array(member_id) FROM experience_members m
                  WHERE m.experience_id=experiences.experience_id AND member_type='event' AND role!='excluded') AS refs"""
            )
            order = (
                "updated_at DESC,draft_id"
                if drafts
                else "user_pinned DESC,time_end DESC,experience_id"
            )
            rows = await db.execute_fetchall(
                f"SELECT {columns} FROM {base} WHERE {where} ORDER BY {order} LIMIT ? OFFSET ?",
                (*params, limit, offset),
            )
            refs = [
                [v["event_id"] for v in json.loads(row["possible_evidence_json"])]
                if drafts
                else json.loads(row["refs"])
                for row in rows
            ]
        originals = (
            {
                event["event_id"]: event
                for event in await self.history.originals([k for group in refs for k in group])
            }
            if refs
            else {}
        )
        items = []
        for row, keys in zip(rows, refs, strict=True):
            if not keys or not set(keys) <= originals.keys():
                continue
            if drafts:
                items.append(_draft_summary(dict(row)))
            elif len(keys) == row["source_event_count"]:
                items.append(_summary(experience_row_to_dict(row), originals[keys[0]]))
        require_version(revision, await governance_revision(self.history.memory))
        next_offset = offset + len(rows)
        return {
            "items": items,
            "next_cursor": continuation(scope, next_offset) if next_offset < count else None,
        }

    async def detail(self, key: str, *, hidden: bool = False) -> Row:
        item = await self.store.read(key, hidden=hidden)
        refs = item["source_event_ids"]
        originals = await authorized(self.history, refs)
        removed = (
            await self.history.originals(item["excluded_event_ids"])
            if item["excluded_event_ids"]
            else []
        )
        require_version(version(item), version(await self.store.read(key, hidden=hidden)))
        review = item.get("magi_interpretation")
        if any(row["correction_status"] != "uncorrected" for row in originals.values()):
            review = None
        return {
            **_summary(item, originals[refs[0]]),
            **{
                k: item[k]
                for k in (
                    "decision_revision",
                    "structure_revision",
                    "annotation_revision",
                    "review_rejected",
                    "chapters",
                )
            },
            "version": version(item),
            "excluded_evidence": [evidence(row) for row in removed],
            "excluded_event_ids": [row["event_id"] for row in removed],
            "experience_review": {"content": review} if review else None,
        }

    async def members(self, key: str, *, hidden: bool, limit: int, cursor: str | None) -> Row:
        item = await self.store.read(key, hidden=hidden)
        revision = version(item)
        scope = [
            revision,
            self.history.client_id,
            hidden,
            await governance_revision(self.history.memory),
        ]
        offset = start_offset(scope, cursor)
        refs = item["source_event_ids"]
        originals = await authorized(self.history, refs)
        require_version(revision, version(await self.store.read(key, hidden=hidden)))
        page = [
            {**evidence(originals[k]), "correction_status": originals[k]["correction_status"]}
            for k in refs[offset : offset + limit]
        ]
        return {
            "items": page,
            "version": revision,
            "next_cursor": continuation(scope, offset + limit)
            if offset + limit < len(refs)
            else None,
        }

    async def draft(self, key: str) -> Row:
        item = await self.store.read_draft(key)
        originals = await authorized(self.history, item["offered"])
        require_version(item["revision"], (await self.store.read_draft(key))["revision"])
        return {
            **_draft_summary(item),
            **{k: item[k] for k in ("target_experience_id", "event_ids", "user_note", "revision")},
            "evidence": [evidence(originals[k]) for k in item["offered"]],
        }
