"""Source visibility and integrity checks for derived experiences."""

from __future__ import annotations

import json
from typing import Any, Iterable

import aiosqlite

from ...source_event_governance import (
    normalize_source_event_ids,
    source_event_time_range_block_ids,
    source_event_time_range_block_predicate,
    source_event_tombstone_ids,
)
from .experience_rows import (
    _member_value,
)
from .models import ExperienceMemberWrite
from .source_event_forgetting import (
    collect_experience_draft_source_references,
)

_DERIVABLE_EXPERIENCE_STATUSES = {"candidate", "active"}


_DERIVABLE_SEED_STATUSES = {"candidate", "accepted"}


def _active_event_reference_predicate(event_id_sql: str) -> str:
    """Return SQL that keeps L1 while rejecting forgotten derived use."""
    return f"""
        NOT EXISTS (
            SELECT 1
            FROM memory_source_event_tombstones AS source_tombstones
            WHERE source_tombstones.event_id = {event_id_sql}
        )
        AND NOT EXISTS (
            SELECT 1
            FROM memory_projection_blocks AS time_blocks
            WHERE time_blocks.event_id = {event_id_sql}
              AND {source_event_time_range_block_predicate("time_blocks")}
        )
    """


def _active_episode_reference_predicate(episode_id_sql: str) -> str:
    """Return SQL for an active episode whose evidence remains derivable."""
    return f"""
        EXISTS (
            SELECT 1
            FROM episodes AS governed_episode
            WHERE governed_episode.episode_id = {episode_id_sql}
              AND governed_episode.status = 'active'
              AND NOT EXISTS (
                  SELECT 1
                  FROM memory_projection_blocks AS episode_blocks
                  WHERE episode_blocks.block_kind = 'episode_formation'
                    AND episode_blocks.target_id = governed_episode.episode_id
              )
              AND NOT EXISTS (
                  SELECT 1
                  FROM episode_events AS governed_member
                  WHERE governed_member.episode_id = governed_episode.episode_id
                    AND NOT ({_active_event_reference_predicate("governed_member.event_id")})
              )
        )
    """


def _active_summary_reference_predicate(summary_id_sql: str) -> str:
    """Return SQL for a current summary with no governed source occurrence."""
    return f"""
        EXISTS (
            SELECT 1
            FROM summaries AS governed_summary
            WHERE governed_summary.summary_id = {summary_id_sql}
              AND governed_summary.derivation_state = 'current'
              AND json_valid(governed_summary.source_event_ids)
              AND json_type(governed_summary.source_event_ids) = 'array'
              AND NOT EXISTS (
                  SELECT 1
                  FROM json_each(governed_summary.source_event_ids) AS summary_source
                  WHERE summary_source.type != 'text'
                     OR TRIM(CAST(summary_source.value AS TEXT)) = ''
                     OR NOT ({_active_event_reference_predicate("TRIM(CAST(summary_source.value AS TEXT))")})
              )
        )
    """


def _active_source_reference_predicate(ref_type_sql: str, ref_id_sql: str) -> str:
    """Return SQL for supported experience source reference kinds."""
    return f"""
        (
            ({ref_type_sql} = 'event' AND {_active_event_reference_predicate(ref_id_sql)})
            OR ({ref_type_sql} = 'episode' AND {_active_episode_reference_predicate(ref_id_sql)})
            OR ({ref_type_sql} = 'summary' AND {_active_summary_reference_predicate(ref_id_sql)})
            OR {ref_type_sql} NOT IN ('event', 'episode', 'summary')
        )
    """


def _active_member_predicate(alias: str) -> str:
    return _active_source_reference_predicate(
        f"{alias}.member_type",
        f"{alias}.member_id",
    )


def _active_seed_evidence_predicate(alias: str) -> str:
    return _active_source_reference_predicate(
        f"{alias}.ref_type",
        f"{alias}.ref_id",
    )


def _active_experience_predicate(alias: str) -> str:
    """Hide an experience while any included source is governed."""
    return f"""
        (
        {alias}.status NOT IN ('candidate', 'active', 'hidden')
        OR (
        NOT EXISTS (
            SELECT 1
            FROM experience_members AS governed_member
            WHERE governed_member.experience_id = {alias}.experience_id
              AND governed_member.role != 'excluded'
              AND NOT ({_active_member_predicate("governed_member")})
        )
        AND NOT EXISTS (
            SELECT 1 FROM experience_dependencies AS dependency
            WHERE dependency.experience_id = {alias}.experience_id
              AND NOT ({_active_event_reference_predicate("dependency.event_id")})
        )
        AND NOT EXISTS (
            SELECT 1
            FROM experience_chapters AS governed_chapter
            WHERE governed_chapter.experience_id = {alias}.experience_id
              AND (
                  NOT json_valid(governed_chapter.event_ids_json)
                  OR json_type(governed_chapter.event_ids_json) != 'array'
                  OR NOT json_valid(governed_chapter.episode_ids_json)
                  OR json_type(governed_chapter.episode_ids_json) != 'array'
                  OR EXISTS (
                      SELECT 1
                      FROM json_each(governed_chapter.event_ids_json) AS chapter_event
                      WHERE chapter_event.type != 'text'
                         OR TRIM(CAST(chapter_event.value AS TEXT)) = ''
                         OR NOT ({_active_event_reference_predicate("TRIM(CAST(chapter_event.value AS TEXT))")})
                  )
                  OR EXISTS (
                      SELECT 1
                      FROM json_each(governed_chapter.episode_ids_json) AS chapter_episode
                      WHERE chapter_episode.type != 'text'
                         OR TRIM(CAST(chapter_episode.value AS TEXT)) = ''
                         OR NOT ({_active_episode_reference_predicate("TRIM(CAST(chapter_episode.value AS TEXT))")})
                  )
              )
        )
        )
        )
    """


async def _event_references_are_active(
    db: aiosqlite.Connection,
    event_ids: Iterable[str],
) -> bool:
    normalized = normalize_source_event_ids(event_ids)
    if not normalized:
        return True
    return not (
        await source_event_tombstone_ids(db, normalized)
        or await source_event_time_range_block_ids(db, normalized)
    )


async def _episode_references_are_active(
    db: aiosqlite.Connection,
    episode_ids: Iterable[str],
) -> bool:
    for episode_id in normalize_source_event_ids(episode_ids):
        async with db.execute(
            f"SELECT 1 WHERE {_active_episode_reference_predicate('?')}",
            (episode_id,),
        ) as cursor:
            if await cursor.fetchone() is None:
                return False
    return True


async def _draft_row_is_active(db: aiosqlite.Connection, row: aiosqlite.Row) -> bool:
    try:
        chapters = json.loads(row["chapters_json"])
        possible_evidence = json.loads(row["possible_evidence_json"])
        excluded_evidence = json.loads(row["excluded_evidence_json"])
        episode_ids, event_ids = collect_experience_draft_source_references(
            chapters=chapters,
            possible_evidence=possible_evidence,
            excluded_evidence=excluded_evidence,
        )
        selected = json.loads(row["selection_json"])
        if not isinstance(selected, list) or not all(isinstance(item, str) and item.strip() for item in selected):
            return False
        event_ids.update(selected)
    except (KeyError, TypeError, ValueError, json.JSONDecodeError):
        return False
    return await _event_references_are_active(
        db,
        event_ids,
    ) and await _episode_references_are_active(db, episode_ids)


async def _seed_row_is_active(db: aiosqlite.Connection, row: aiosqlite.Row) -> bool:
    ref_type = str(row["source_ref_type"] or "").strip()
    ref_id = str(row["source_ref_id"] or "").strip()
    try:
        if ref_type == "episode_group":
            if not await _episode_references_are_active(db, ref_id.split(",")):
                return False
        elif ref_type in {"episode", "event", "summary"}:
            await _assert_source_reference_is_active(db, ref_type=ref_type, ref_id=ref_id)
    except ValueError:
        return False
    async with db.execute(
        f"""
        SELECT 1
        FROM experience_seed_evidence AS governed_evidence
        WHERE governed_evidence.seed_id = ?
          AND governed_evidence.role != 'excluded'
          AND NOT ({_active_seed_evidence_predicate("governed_evidence")})
        LIMIT 1
        """,
        (str(row["seed_id"]),),
    ) as cursor:
        return await cursor.fetchone() is None


async def _assert_source_reference_is_active(
    db: aiosqlite.Connection,
    *,
    ref_type: str,
    ref_id: str,
) -> None:
    """Reject terminal or forgotten source references inside the write transaction."""
    normalized_ref_id = str(ref_id or "").strip()
    if not normalized_ref_id:
        raise ValueError("Experience source reference is required")
    if ref_type == "episode":
        async with db.execute(
            f"""
            SELECT 1
            WHERE {_active_episode_reference_predicate("?")}
            """,
            (normalized_ref_id,),
        ) as cursor:
            if await cursor.fetchone() is None:
                raise ValueError(f"Episode is not active: {normalized_ref_id}")
        return
    if ref_type == "event":
        if await source_event_tombstone_ids(
            db,
            [normalized_ref_id],
        ) or await source_event_time_range_block_ids(db, [normalized_ref_id]):
            raise ValueError(f"Event has been forgotten: {normalized_ref_id}")
        return
    if ref_type == "summary":
        async with db.execute(
            f"SELECT 1 WHERE {_active_summary_reference_predicate('?')}",
            (normalized_ref_id,),
        ) as cursor:
            if await cursor.fetchone() is None:
                raise ValueError(f"Summary is not active: {normalized_ref_id}")


async def _assert_episode_group_is_active(
    db: aiosqlite.Connection,
    source_ref_id: str,
) -> None:
    episode_ids = [
        episode_id.strip()
        for episode_id in str(source_ref_id or "").split(",")
        if episode_id.strip()
    ]
    if not episode_ids:
        raise ValueError("Experience episode group is empty")
    for episode_id in episode_ids:
        await _assert_source_reference_is_active(
            db,
            ref_type="episode",
            ref_id=episode_id,
        )


async def _assert_seed_is_promotable(
    db: aiosqlite.Connection,
    *,
    seed_id: str,
) -> None:
    db.row_factory = aiosqlite.Row
    async with db.execute(
        """
        SELECT status, source_ref_type, source_ref_id
        FROM experience_seeds WHERE seed_id = ?
        """,
        (seed_id,),
    ) as cursor:
        seed = await cursor.fetchone()
    if seed is None or str(seed["status"] or "") not in {"candidate", "accepted"}:
        raise ValueError(f"Experience seed is not promotable: {seed_id}")

    source_ref_type = str(seed["source_ref_type"] or "").strip()
    source_ref_id = str(seed["source_ref_id"] or "").strip()
    if source_ref_type == "episode_group":
        await _assert_episode_group_is_active(db, source_ref_id)
    elif source_ref_type in {"episode", "event", "summary"}:
        await _assert_source_reference_is_active(
            db,
            ref_type=source_ref_type,
            ref_id=source_ref_id,
        )

    async with db.execute(
        """
        SELECT ref_type, ref_id
        FROM experience_seed_evidence
        WHERE seed_id = ? AND role != 'excluded'
        """,
        (seed_id,),
    ) as cursor:
        evidence_rows = await cursor.fetchall()
    for row in evidence_rows:
        ref_type = str(row["ref_type"] or "")
        if ref_type in {"episode", "event", "summary"}:
            await _assert_source_reference_is_active(
                db,
                ref_type=ref_type,
                ref_id=str(row["ref_id"] or ""),
            )


async def _assert_seed_reference_is_active(
    db: aiosqlite.Connection,
    *,
    seed_id: str,
) -> None:
    db.row_factory = aiosqlite.Row
    async with db.execute(
        "SELECT * FROM experience_seeds WHERE seed_id = ?",
        (seed_id,),
    ) as cursor:
        seed = await cursor.fetchone()
    if (
        seed is None
        or str(seed["status"] or "") in {"rejected", "stale"}
        or not await _seed_row_is_active(db, seed)
    ):
        raise ValueError(f"Experience seed is not active: {seed_id}")


async def _experience_source_seed_is_active(
    db: aiosqlite.Connection,
    row: aiosqlite.Row,
) -> bool:
    seed_id = str(row["source_seed_id"] or "").strip()
    if not seed_id:
        return True
    try:
        await _assert_seed_reference_is_active(db, seed_id=seed_id)
    except ValueError:
        return False
    return True


async def _experience_row_is_active(
    db: aiosqlite.Connection,
    *,
    experience_id: str,
    require_derivable: bool = False,
) -> bool:
    db.row_factory = aiosqlite.Row
    async with db.execute(
        f"""
        SELECT * FROM experiences AS experience
        WHERE experience.experience_id = ?
          AND {_active_experience_predicate("experience")}
        """,
        (experience_id,),
    ) as cursor:
        row = await cursor.fetchone()
    if row is None:
        return False
    status = str(row["status"] or "")
    if status not in _DERIVABLE_EXPERIENCE_STATUSES:
        return not require_derivable
    return await _experience_source_seed_is_active(db, row)


async def _assert_member_sources_are_active(
    db: aiosqlite.Connection,
    members: Iterable[ExperienceMemberWrite | dict[str, Any]],
) -> None:
    for member in members:
        member_type = str(_member_value(member, "member_type", "") or "").strip()
        member_id = str(_member_value(member, "member_id", "") or "").strip()
        if member_type in {"episode", "event"}:
            await _assert_source_reference_is_active(
                db,
                ref_type=member_type,
                ref_id=member_id,
            )


async def _assert_draft_sources_are_active(
    db: aiosqlite.Connection,
    *,
    chapters: Any,
    possible_evidence: Any,
    excluded_evidence: Any,
) -> None:
    episode_ids, event_ids = collect_experience_draft_source_references(
        chapters=chapters,
        possible_evidence=possible_evidence,
        excluded_evidence=excluded_evidence,
    )
    for episode_id in sorted(episode_ids):
        await _assert_source_reference_is_active(
            db,
            ref_type="episode",
            ref_id=episode_id,
        )
    for event_id in sorted(event_ids):
        await _assert_source_reference_is_active(
            db,
            ref_type="event",
            ref_id=event_id,
        )


async def _read_experience_counts(
    db: aiosqlite.Connection, experience_id: str,
) -> tuple[int, int]:
    """Count active source memberships in the current transaction."""
    active_episode_member = _active_member_predicate("member")
    async with db.execute(
        f"""
        SELECT COUNT(DISTINCT member.member_id)
        FROM experience_members AS member
        WHERE member.experience_id = ?
          AND member.member_type = 'episode'
          AND member.role != 'excluded'
          AND {active_episode_member}
        """,
        (experience_id,),
    ) as cursor:
        episode_row = await cursor.fetchone()
    active_episode_ref = _active_source_reference_predicate(
        "em.member_type",
        "em.member_id",
    )
    active_event_ref = _active_event_reference_predicate("em.member_id")
    async with db.execute(
        f"""
        SELECT COUNT(DISTINCT source_event_id)
        FROM (
            SELECT ee.event_id AS source_event_id
            FROM experience_members em
            JOIN episode_events ee ON ee.episode_id = em.member_id
            WHERE em.experience_id = ?
              AND em.member_type = 'episode'
              AND em.role != 'excluded'
              AND {active_episode_ref}
              AND {_active_event_reference_predicate("ee.event_id")}
            UNION
            SELECT em.member_id AS source_event_id
            FROM experience_members em
            WHERE em.experience_id = ?
              AND em.member_type = 'event'
              AND em.role != 'excluded'
              AND {active_event_ref}
        )
        """,
        (experience_id, experience_id),
    ) as cursor:
        event_row = await cursor.fetchone()
    source_episode_count = int(episode_row[0]) if episode_row else 0
    source_event_count = int(event_row[0]) if event_row else 0
    return source_episode_count, source_event_count
