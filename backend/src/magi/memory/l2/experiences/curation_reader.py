"""Bounded, policy-checked experience and draft projections for personal readers."""

from __future__ import annotations

import json
from typing import Any

from ....core.sqlite import sqlite_connection_async
from ...history_governance import governance_revision
from ...personal_history import PersonalHistory
from .authority import (
    authorized,
    authorized_experiences,
    evidence,
    experience_cards,
    experience_title,
)
from .codec import experience_row_to_dict
from .curation import digest, require_version, unavailable
from .curation_drafts import DraftStore, target_revision
from .reading_images import image_candidates, member_images

Row = dict[str, Any]
SHORT_SECTION_SIZE = 8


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
        **experience_title(item["user_label"], first),
    }


def _draft_summary(
    item: Row, offered: list[str], originals: dict[str, Row], selected: set[str], blocked: set[str]
) -> Row:
    additions = selected - blocked
    # An all-blocked draft can still be redirected to another destination.
    candidates = additions or selected
    first = next(ref for ref in offered if ref in candidates)
    return {
        **{
            k: item[k]
            for k in ("draft_id", "time_start", "time_end", "title", "user_cover_asset_ref")
        },
        "source_event_count": len(additions),
        **experience_title(item["title"], originals[first]),
    }


def _sections(item: Row) -> dict[str | None, list[str]]:
    """Preserve chapter order and use occurrence order inside each chapter."""
    sections: dict[str | None, list[str]] = {
        chapter["chapter_id"]: [] for chapter in item["chapters"]
    }
    assignments = {
        ref: chapter["chapter_id"] for chapter in item["chapters"] for ref in chapter["event_ids"]
    }
    if not assignments.keys() <= set(item["source_event_ids"]):
        raise unavailable()
    for ref in item["source_event_ids"]:
        sections.setdefault(assignments.get(ref), []).append(ref)
    return sections


def _reading_sections(
    item: Row, originals: dict[str, Row], focus: str | None, images: dict[str, list[Row]]
) -> list[Row]:
    """Read short sections in full. Sample long sections in order, retaining the requested member."""
    result = []
    for chapter, refs in _sections(item).items():
        if not refs:
            continue
        candidates = image_candidates(images, refs)
        if len(refs) <= SHORT_SECTION_SIZE:
            selected = set(refs)
        else:
            selected = {refs[0], refs[len(refs) // 3], refs[2 * len(refs) // 3], refs[-1]}
            if focus is not None:
                selected.add(focus)
        result.append(
            {
                "chapter_id": chapter,
                "count": len(refs),
                "records": [evidence(originals[ref]) for ref in refs if ref in selected],
                **({"images": candidates} if candidates else {}),
            }
        )
    return result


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
            if drafts and self.history.client_id != "local-owner":
                where += " AND detached=0"
            if progress and not drafts:
                where += " AND progress=?"
                params.append(progress)
            count, latest = (
                list(
                    await db.execute_fetchall(
                        f"SELECT count(*),max(updated_at) FROM {base} WHERE {where}", params
                    )
                )
            )[0]
            scope = [self.history.client_id, revision, base, params, count, latest]
            offset = start_offset(scope, cursor)
            order = (
                "updated_at DESC,draft_id"
                if drafts
                else "user_pinned DESC,time_end DESC,experience_id"
            )
            rows = list(
                await db.execute_fetchall(
                    f"SELECT * FROM {base} WHERE {where} ORDER BY {order} LIMIT ? OFFSET ?",
                    (*params, limit, offset),
                )
            )
            blocked: dict[str, set[str]] = {}
            if drafts and any(row["target_experience_id"] for row in rows):
                # Count only the chosen originals that can be added. Existing and
                # explicitly excluded members must both stay out of that number.
                for draft_id, ref in await db.execute_fetchall(
                    """SELECT d.draft_id, m.member_id FROM experience_drafts d
                       JOIN json_each(d.selection_json) s
                       JOIN experience_members m ON m.experience_id=d.target_experience_id
                         AND m.member_type='event' AND m.member_id=s.value
                       WHERE d.owner_id=? AND d.draft_id IN (SELECT value FROM json_each(?))""",
                    (self.store.owner, json.dumps([row["draft_id"] for row in rows])),
                ):
                    blocked.setdefault(draft_id, set()).add(ref)
        if drafts:
            refs = [
                [v["event_id"] for v in json.loads(row["possible_evidence_json"])] for row in rows
            ]
            keys = list(dict.fromkeys(k for group in refs for k in group))
            originals = (
                {row["event_id"]: row for row in await self.history.originals(keys)} if keys else {}
            )
            targets = list(
                {row["target_experience_id"] for row in rows if row["target_experience_id"]}
            )
            readable = {
                item["experience_id"]
                for item in await experience_cards(
                    self.history, event_ids=[], experience_ids=targets
                )
            }
            items = []
            for row, group in zip(rows, refs, strict=True):
                if row["target_experience_id"] and row["target_experience_id"] not in readable:
                    continue
                selected = set(json.loads(row["selection_json"]))
                if not selected or not selected <= set(group) <= originals.keys():
                    continue
                items.append(
                    _draft_summary(
                        dict(row), group, originals, selected, blocked.get(row["draft_id"], set())
                    )
                )
        else:
            matches = await authorized_experiences(
                self.history,
                [experience_row_to_dict(row) for row in rows],
                include_chapters=True,
                include_images=True,
            )
            items = [
                {
                    **_summary(match.item, match.first),
                    "latest_evidence": evidence(match.latest),
                    "chapter_titles": [chapter["title"] for chapter in match.chapters],
                    **({"cover_candidates": list(match.cover_candidates)} if match.cover_candidates else {}),
                }
                for match in matches
            ]
        require_version(revision, await governance_revision(self.history.memory))
        next_offset = offset + len(rows)
        return {
            "items": items,
            "next_cursor": continuation(scope, next_offset) if next_offset < count else None,
        }

    async def detail(
        self, key: str, *, hidden: bool = False, focus_event_id: str | None = None
    ) -> Row:
        revision = await governance_revision(self.history.memory)
        item = await self.store.read(key, hidden=hidden)
        refs = item["source_event_ids"]
        originals = await authorized(self.history, refs)
        images = await member_images(self.store.path, originals)
        candidates = image_candidates(images, refs)
        removed = (
            await self.history.originals(item["excluded_event_ids"])
            if item["excluded_event_ids"]
            else []
        )
        require_version(version(item), version(await self.store.read(key, hidden=hidden)))
        require_version(revision, await governance_revision(self.history.memory))
        review = item.get("magi_interpretation")
        if any(row["correction_status"] != "uncorrected" for row in originals.values()):
            review = None
        return {
            **_summary(item, originals[refs[0]]),
            "source_event_ids": refs,
            "reading_sections": _reading_sections(item, originals, focus_event_id, images),
            **({"cover_candidates": candidates} if candidates else {}),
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

    async def members(
        self,
        key: str,
        *,
        hidden: bool,
        limit: int,
        cursor: str | None,
        chapter_id: str | None = None,
        unassigned: bool = False,
        focus_event_id: str | None = None,
    ) -> Row:
        item = await self.store.read(key, hidden=hidden)
        revision = version(item)
        scope = [
            revision,
            self.history.client_id,
            hidden,
            chapter_id,
            unassigned,
            await governance_revision(self.history.memory),
        ]
        offset = start_offset(scope, cursor)
        refs = item["source_event_ids"]
        originals = await authorized(self.history, refs)
        require_version(revision, version(await self.store.read(key, hidden=hidden)))
        if chapter_id is not None or unassigned:
            sections = _sections(item)
            if chapter_id not in sections:
                raise unavailable()
            refs = sections[chapter_id]
        if focus_event_id is not None:
            if focus_event_id not in refs:
                raise unavailable()
            offset = refs.index(focus_event_id) // limit * limit
        page = [evidence(originals[k]) for k in refs[offset : offset + limit]]
        return {
            "items": page,
            "version": revision,
            "previous_cursor": continuation(scope, offset - limit) if offset >= limit else None,
            "next_cursor": continuation(scope, offset + limit)
            if offset + limit < len(refs)
            else None,
        }

    async def draft_inputs(self, key: str) -> tuple[Row, dict[str, Row]]:
        item = await self.store.read_draft(key)
        if item["detached"] and self.history.client_id != "local-owner":
            raise unavailable()
        item["target_changed"] = False
        item["target_members"] = {"existing": [], "excluded": []}
        if item["target_experience_id"]:
            target = await self.detail(item["target_experience_id"])
            item["target_changed"] = item["target_revision"] != target_revision(target)
            offered = set(item["offered"])
            item["target_members"] = {
                "existing": [ref for ref in target["source_event_ids"] if ref in offered],
                "excluded": [ref for ref in target["excluded_event_ids"] if ref in offered],
            }
        originals = await authorized(self.history, item["offered"])
        require_version(item["revision"], (await self.store.read_draft(key))["revision"])
        return item, originals

    async def draft(self, key: str) -> Row:
        item, originals = await self.draft_inputs(key)
        selected = set(item["event_ids"])
        blocked = set(item["target_members"]["existing"]) | set(item["target_members"]["excluded"])
        return {
            **_draft_summary(item, item["offered"], originals, selected, blocked),
            "suggestion": bool(item["input_fingerprint"]),
            "target_changed": item["target_changed"],
            "target_members": item["target_members"],
            **{k: item[k] for k in ("target_experience_id", "event_ids", "user_note", "revision")},
            "evidence": [evidence(originals[k]) for k in item["offered"]],
        }
