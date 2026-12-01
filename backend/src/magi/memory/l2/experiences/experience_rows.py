"""Relational fields and codecs for experience persistence."""

from __future__ import annotations

import json
from typing import Any, Iterable

import aiosqlite

from .models import ExperienceMemberWrite, ExperienceSeedEvidenceWrite

_LIST_FIELDS = {
    "primary_entity_ids",
    "primary_place_ids",
    "primary_topic_keys",
}


_ALLOWED_UPDATE_FIELDS = {
    "status",
    "title",
    "time_start",
    "time_end",
    "experience_type",
    "intent",
    "outcome",
    "magi_interpretation",
    "narrative_score",
    "primary_entity_ids",
    "primary_place_ids",
    "primary_topic_keys",
    "source_episode_count",
    "source_event_count",
    "source_seed_id",
    "parent_experience_id",
    "merged_into_experience_id",
    "user_label",
    "user_note",
    "user_cover_asset_ref",
    "user_pinned",
    "last_recomputed_at",
}


_EXPERIENCE_INSERT_COLUMNS = (
    "experience_id",
    "status",
    "title",
    "time_start",
    "time_end",
    "experience_type",
    "intent",
    "outcome",
    "magi_interpretation",
    "narrative_score",
    "primary_entity_ids",
    "primary_place_ids",
    "primary_topic_keys",
    "source_episode_count",
    "source_event_count",
    "source_seed_id",
    "parent_experience_id",
    "merged_into_experience_id",
    "user_label",
    "user_note",
    "user_cover_asset_ref",
    "user_pinned",
    "created_at",
    "updated_at",
    "last_recomputed_at",
)


_EXPERIENCE_INSERT_SQL = f"""
    INSERT INTO experiences({", ".join(_EXPERIENCE_INSERT_COLUMNS)})
    VALUES ({", ".join("?" for _ in _EXPERIENCE_INSERT_COLUMNS)})
"""


_MEMBER_TYPES = {"episode", "event"}


_MEMBER_ROLES = {"core", "supporting", "context", "excluded"}


_SEED_LIST_FIELDS = {
    "anchor_entity_ids",
    "anchor_place_ids",
    "anchor_topic_keys",
}


_ALLOWED_SEED_UPDATE_FIELDS = {
    "status",
    "title",
    "description",
    "anchor_entity_ids",
    "anchor_place_ids",
    "anchor_topic_keys",
    "time_start",
    "time_end",
    "confidence",
    "created_by",
    "source_ref_type",
    "source_ref_id",
    "promoted_experience_id",
    "last_evaluated_at",
}


_SEED_TYPES = {"manual", "project", "repeated_goal"}


_SEED_STATUSES = {"candidate", "accepted", "rejected", "promoted", "stale"}


_SEED_EVIDENCE_REF_TYPES = {"episode", "event", "entity", "summary"}


_SEED_EVIDENCE_ROLES = {"trigger", "support", "candidate", "included", "excluded", "boundary"}


_DRAFT_STATUSES = {"editing", "completed", "discarded"}


_DRAFT_JSON_FIELDS = {
    "chapters": "chapters_json",
    "possible_evidence": "possible_evidence_json",
    "excluded_evidence": "excluded_evidence_json",
}


async def _write_experience_chapters(
    db: aiosqlite.Connection, *, experience_id: str,
    chapters: list[dict[str, Any]], now: float,
) -> None:
    """Write ordered chapters within the caller's transaction."""
    await db.execute(
        "DELETE FROM experience_chapters WHERE experience_id = ?",
        (experience_id,),
    )
    await db.executemany(
        """
        INSERT INTO experience_chapters(
            experience_id, chapter_id, position, title, summary,
            time_start, time_end, episode_ids_json, event_ids_json,
            created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        [
            (
                experience_id,
                str(chapter.get("chapter_id") or f"chapter-{index + 1}"),
                index,
                str(chapter.get("title") or "").strip(),
                str(chapter.get("summary") or "").strip(),
                chapter.get("time_start"),
                chapter.get("time_end"),
                json.dumps(chapter.get("episode_ids") or [], ensure_ascii=False),
                json.dumps(chapter.get("event_ids") or [], ensure_ascii=False),
                now,
                now,
            )
            for index, chapter in enumerate(chapters)
        ],
    )


def _json_list(values: list[str] | None) -> str:
    return json.dumps(values or [], ensure_ascii=False)


def _experience_insert_values(row: dict[str, Any]) -> tuple[Any, ...]:
    return tuple(
        _experience_insert_value(column, row.get(column)) for column in _EXPERIENCE_INSERT_COLUMNS
    )


def _experience_insert_value(column: str, value: Any) -> Any:
    if column in _LIST_FIELDS:
        return _json_list(value)
    if column == "user_pinned":
        return 1 if value else 0
    return value


def _member_value(
    member: ExperienceMemberWrite | dict[str, Any], key: str, default: Any = None
) -> Any:
    if isinstance(member, ExperienceMemberWrite):
        return getattr(member, key, default)
    return member.get(key, default)


def _experience_member_insert_values(
    members: Iterable[ExperienceMemberWrite | dict[str, Any]],
    *,
    experience_id: str,
    added_at: float,
) -> list[tuple[str, str, str, str, float, float]]:
    values: list[tuple[str, str, str, str, float, float]] = []
    seen: set[tuple[str, str]] = set()
    for member in members:
        member_type = str(_member_value(member, "member_type", "") or "").strip()
        member_id = str(_member_value(member, "member_id", "") or "").strip()
        role = str(_member_value(member, "role", "core") or "core").strip()
        confidence = float(_member_value(member, "confidence", 0.5) or 0.0)
        if member_type not in _MEMBER_TYPES:
            raise ValueError(f"Unsupported experience member_type: {member_type}")
        if role not in _MEMBER_ROLES:
            raise ValueError(f"Unsupported experience member role: {role}")
        if not member_id:
            raise ValueError("Experience member_id is required")
        member_key = (member_type, member_id)
        if member_key in seen:
            continue
        seen.add(member_key)
        values.append(
            (
                experience_id,
                member_type,
                member_id,
                role,
                confidence,
                added_at + len(values) * 0.000001,
            )
        )
    return values


def _seed_evidence_value(
    evidence: ExperienceSeedEvidenceWrite | dict[str, Any],
    key: str,
    default: Any = None,
) -> Any:
    if isinstance(evidence, ExperienceSeedEvidenceWrite):
        return getattr(evidence, key, default)
    return evidence.get(key, default)
