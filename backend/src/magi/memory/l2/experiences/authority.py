"""Cross-check the entire experience against the requesting reader's original events."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from ....core.sqlite import sqlite_connection_async
from ...personal_history import PersonalHistory, history_event
from .codec import experience_row_to_dict
from .curation import digest, unavailable
from .reading_images import image_candidates, member_images


MemberFilter = Callable[[dict[str, Any]], bool]


def evidence(event: dict[str, Any]) -> dict[str, Any]:
    brief = history_event(event)
    return {
        "event_id": event["event_id"],
        "timestamp": event["timestamp"],
        "source": event["source"],
        "content_preview": brief["title"] or brief["summary"],
        **({"compact_title": brief["compact_title"]} if "compact_title" in brief else {}),
        "correction_status": brief["correction_status"],
    }


def experience_title(label: str | None, first: dict[str, Any]) -> dict[str, str]:
    """Only an automatically borrowed title inherits the original's correction marker."""
    return {
        "display_title": label or evidence(first)["content_preview"],
        "title_correction_status": "uncorrected" if label else first["correction_status"],
    }


async def authorized(history: PersonalHistory, refs: list[str]) -> dict[str, dict[str, Any]]:
    if not refs:
        raise unavailable()
    by_id = {row["event_id"]: row for row in await history.originals(refs)}
    if set(refs) != by_id.keys():
        raise unavailable()
    return by_id


async def experience_cards(
    history: PersonalHistory, *, event_ids: list[str], query: str = "",
    experience_ids: list[str] | None = None, limit: int | None = None,
    member_filter: MemberFilter | None = None,
) -> list[dict[str, Any]]:
    """Join exact members in bulk and authorize complete lineage before exposing a preview."""
    path = getattr(getattr(history.memory, "l2", None), "db_path", None)
    if not path or not (event_ids or query or experience_ids):
        return []
    selection = """
        SELECT e.* FROM experiences e
        WHERE e.owner_id=? AND e.status='active'
        AND (e.experience_id IN (SELECT value FROM json_each(?))
          OR (?!='' AND (instr(lower(user_label),lower(?)) OR instr(lower(user_note),lower(?))))
          OR e.experience_id IN (SELECT experience_id FROM experience_members
              WHERE member_type='event' AND role!='excluded' AND member_id IN (SELECT value FROM json_each(?))))
        ORDER BY e.user_pinned DESC, e.time_end DESC, e.experience_id
    """
    async with sqlite_connection_async(path, profile="readonly") as db:
        rows = await db.execute_fetchall(
            selection, (history.user_id, json.dumps(experience_ids or []), query, query, query, json.dumps(event_ids)),
        )
    matches = await authorized_experiences(
        history, [experience_row_to_dict(row) for row in rows], include_chapters=True, member_filter=member_filter,
    )
    cards = []
    for match in matches:
        item = match.item
        key = item["experience_id"]
        title = experience_title(item["user_label"], match.first)
        note = item["user_note"]
        cards.append({
            "experience_id": key, "title": title["display_title"], "time_start": item["time_start"], "time_end": item["time_end"],
            "title_correction_status": title["title_correction_status"],
            "text": (note or title["display_title"])[:400],
            "attribution": "user" if note or item["user_label"] else "record",
            "version": digest([key, item["structure_revision"], item["decision_revision"], item["annotation_revision"]]),
            "source_event_ids": match.event_ids,
            "chapters": match.chapters,
        })
        if limit is not None and len(cards) >= limit:
            break
    return cards


@dataclass(frozen=True)
class AuthorizedExperience:
    item: dict[str, Any]
    first: dict[str, Any]
    latest: dict[str, Any]
    event_ids: list[str]
    chapters: list[dict[str, Any]]
    matching_evidence: tuple[dict[str, Any], ...] = ()
    cover_candidates: tuple[dict[str, Any], ...] = ()


async def confirmed_anchor_groups(
    history: PersonalHistory, origin: str, *, in_scope: MemberFilter,
) -> list[AuthorizedExperience]:
    """Require every member of a direct association to qualify in the selected scope."""
    async with sqlite_connection_async(history.memory.l2.db_path, profile="readonly") as db:
        rows = await db.execute_fetchall(
            """SELECT e.* FROM experience_members m JOIN experiences e USING(experience_id)
               WHERE m.member_type='event' AND m.member_id=? AND m.role!='excluded'
               AND e.status='active' AND e.owner_id=?""", (origin, history.user_id),
        )
    return await authorized_experiences(
        history, [experience_row_to_dict(row) for row in rows], require_each_member=in_scope,
    )


async def authorized_experiences(
    history: PersonalHistory, items: list[dict[str, Any]], *, include_chapters: bool = False,
    member_filter: MemberFilter | None = None, include_matching_evidence: bool = False,
    require_each_member: MemberFilter | None = None, include_images: bool = False,
) -> list[AuthorizedExperience]:
    """Recheck every member, field dependency and revision for a page of candidates."""
    if not items:
        return []
    path = history.memory.l2.db_path
    async with sqlite_connection_async(path, profile="readonly") as db:
        await db.execute("BEGIN")
        keys = json.dumps([item["experience_id"] for item in items])
        refs: dict[str, list[str]] = {item["experience_id"]: [] for item in items}
        dependencies: dict[str, set[str]] = {key: set() for key in refs}
        chapters: dict[str, list[dict[str, Any]]] = {key: [] for key in refs}
        for key, member in await db.execute_fetchall(
            """SELECT experience_id,member_id FROM experience_members
               WHERE member_type='event' AND role!='excluded' AND experience_id IN (SELECT value FROM json_each(?))
               ORDER BY experience_id,occurred_at,member_id""", (keys,),
        ):
            refs[key].append(member)
        for key, event_id in await db.execute_fetchall(
            "SELECT experience_id,event_id FROM experience_dependencies WHERE experience_id IN (SELECT value FROM json_each(?))",
            (keys,),
        ):
            dependencies[key].add(event_id)
        if include_chapters:
            for key, chapter, title, members in await db.execute_fetchall(
                """SELECT experience_id,chapter_id,title,event_ids_json FROM experience_chapters
                   WHERE experience_id IN (SELECT value FROM json_each(?)) ORDER BY experience_id,position""", (keys,),
            ):
                chapters[key].append({"chapter_id": chapter, "title": title, "event_ids": json.loads(members)})
    requested = list(dict.fromkeys(ref for group in refs.values() for ref in group))
    originals = {row["event_id"]: row for row in await history.originals(requested)}
    images = await member_images(path, originals) if include_images else {}
    # Reject changes made while the remote or local L1 provider checked the originals.
    async with sqlite_connection_async(path, profile="readonly") as db:
        versions = {
            row[0]: tuple(row[1:]) for row in await db.execute_fetchall(
                """SELECT experience_id,structure_revision,decision_revision,updated_at,status FROM experiences
                   WHERE owner_id=? AND status IN ('active','hidden') AND experience_id IN (SELECT value FROM json_each(?))""",
                (history.user_id, keys),
            )
        }
    matches = []
    for item in items:
        key = item["experience_id"]
        ids = refs[key]
        members = set(ids)
        if item["owner_id"] != history.user_id or not ids or len(members) != len(ids):
            continue
        if len(members) != item["source_event_count"] or not dependencies[key] <= members:
            continue
        if not members <= originals.keys() or versions.get(key) != (
            item["structure_revision"], item["decision_revision"], item["updated_at"], item["status"],
        ):
            continue
        if require_each_member and not all(require_each_member(originals[ref]) for ref in ids):
            continue
        # A single authorized member must satisfy every scope constraint.
        selected: tuple[dict[str, Any], ...] = ()
        if member_filter:
            matching = (originals[ref] for ref in ids if member_filter(originals[ref]))
            if include_matching_evidence:
                selected = tuple(evidence(row) for row in matching)
                if not selected:
                    continue
            elif next(matching, None) is None:
                continue
        matches.append(AuthorizedExperience(
            item=item, first=originals[ids[0]], event_ids=ids, matching_evidence=selected,
            latest=max((originals[k] for k in ids), key=lambda row: (row["timestamp"], row["event_id"])),
            chapters=[chapter for chapter in chapters[key] if set(chapter["event_ids"]) <= members],
            cover_candidates=tuple(image_candidates(images, ids)) if include_images else (),
        ))
    return matches


async def search_experiences(
    history: PersonalHistory, *, query: str, limit: int, event_ids: list[str], member_filter: MemberFilter,
) -> list[dict[str, Any]]:
    if limit <= 0:
        return []
    cards = await experience_cards(history, event_ids=event_ids, query=query, limit=limit, member_filter=member_filter)
    matches = []
    for card in cards:
        members = set(card["source_event_ids"])
        # Only link to an original already visible on this page. A match on
        # the user's label or note alone should open the overview.
        focus = next((ref for ref in event_ids if ref in members), None)
        matches.append({
            **{key: card[key] for key in ("experience_id", "title", "title_correction_status", "time_start", "time_end")},
            "focus_event_id": focus,
        })
    return matches


async def intersect_episode_members(
    history: PersonalHistory, *, episode_ids: list[str], event_ids: list[str],
) -> dict[str, set[str]]:
    """Resolve actual episode membership for the events present in this view."""
    if not episode_ids or not event_ids:
        return {}
    async with sqlite_connection_async(history.memory.l2.db_path, profile="readonly") as db:
        rows = await db.execute_fetchall(
            """SELECT episode_id,event_id FROM episode_events
               WHERE episode_id IN (SELECT value FROM json_each(?))
                 AND event_id IN (SELECT value FROM json_each(?)) AND membership_role != 'excluded'""",
            (json.dumps(episode_ids), json.dumps(event_ids)),
        )
    linked: dict[str, set[str]] = {}
    for episode_id, event_id in rows:
        linked.setdefault(episode_id, set()).add(event_id)
    return linked
