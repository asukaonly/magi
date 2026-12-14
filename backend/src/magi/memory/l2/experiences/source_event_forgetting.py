"""Transactional retraction of experiences, episodes and drafts derived from forgotten events."""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from typing import Any

import aiosqlite

from ...source_event_governance import normalize_source_event_ids
from ..storage.utils import decode_stored_ids


async def forget_experience_evidence(
    db: aiosqlite.Connection,
    *,
    event_ids: tuple[str, ...],
    now: float,
) -> dict[str, int]:
    """Retract drafts and dependent recaps within the caller's source-forget transaction."""
    event_json = json.dumps(event_ids)
    affected_episodes = await _episode_ids_for_events(db, event_json)
    # A draft can reference only the episode. Capture its members before detaching them.
    deleted_drafts = await _delete_drafts_for_known_references(
        db,
        event_ids=set(event_ids),
        episode_ids={item.strip() for item in affected_episodes},
    )
    affected_summaries = await _select_ids(
        db,
        """
        SELECT DISTINCT summaries.summary_id
        FROM summaries
        WHERE EXISTS (
            SELECT 1 FROM summary_event_links AS links
            WHERE links.summary_id = summaries.summary_id
              AND links.event_id IN (SELECT CAST(value AS TEXT) FROM json_each(?))
        ) OR EXISTS (
            SELECT 1
            FROM json_each(CASE
                WHEN json_valid(summaries.source_event_ids)
                    THEN summaries.source_event_ids
                ELSE '[]'
            END) AS source
            WHERE CAST(source.value AS TEXT) IN (
                SELECT CAST(value AS TEXT) FROM json_each(?)
            )
        )
        """,
        (event_json, event_json),
    )
    episode_json = json.dumps(affected_episodes)
    affected_experiences = await _select_ids(
        db,
        """
        SELECT DISTINCT experience_id FROM experience_members
        WHERE (member_type = 'event' AND member_id IN (
            SELECT CAST(value AS TEXT) FROM json_each(?)
        )) OR (member_type = 'episode' AND member_id IN (
            SELECT CAST(value AS TEXT) FROM json_each(?)
        ))
        UNION
        SELECT DISTINCT experience_id FROM experience_key_events
        WHERE event_id IN (SELECT CAST(value AS TEXT) FROM json_each(?))
        UNION
        SELECT DISTINCT experience_id FROM experience_dependencies
        WHERE event_id IN (SELECT CAST(value AS TEXT) FROM json_each(?))
        UNION
        SELECT DISTINCT experience_id FROM experience_chapters AS chapter
        WHERE EXISTS (
            SELECT 1
            FROM json_each(CASE
                WHEN json_valid(chapter.event_ids_json)
                    THEN chapter.event_ids_json
                ELSE '[]'
            END) AS event_ref
            WHERE CAST(event_ref.value AS TEXT) IN (
                SELECT CAST(value AS TEXT) FROM json_each(?)
            )
        ) OR EXISTS (
            SELECT 1
            FROM json_each(CASE
                WHEN json_valid(chapter.episode_ids_json)
                    THEN chapter.episode_ids_json
                ELSE '[]'
            END) AS episode_ref
            WHERE CAST(episode_ref.value AS TEXT) IN (
                SELECT CAST(value AS TEXT) FROM json_each(?)
            )
        )
        """,
        (event_json, episode_json, event_json, event_json, event_json, episode_json),
    )
    # A review may carry only an experience link and still depend on its lost field.
    affected_summaries.extend(await _select_ids(
        db,
        """
        SELECT summary_id FROM summaries
        WHERE json_valid(insight_metadata) AND json_extract(insight_metadata, '$.source_experience_id')
          IN (SELECT value FROM json_each(?))
        """,
        (json.dumps(affected_experiences),),
    ))
    summary_json = json.dumps(affected_summaries)
    affected_seeds = await _select_ids(
        db,
        """
        SELECT DISTINCT seed_id FROM experience_seed_evidence
        WHERE (ref_type = 'event' AND ref_id IN (
            SELECT CAST(value AS TEXT) FROM json_each(?)
        )) OR (ref_type = 'episode' AND ref_id IN (
            SELECT CAST(value AS TEXT) FROM json_each(?)
        )) OR (ref_type = 'summary' AND ref_id IN (
            SELECT CAST(value AS TEXT) FROM json_each(?)
        ))
        UNION
        SELECT DISTINCT seed_id FROM experience_seeds
        WHERE (source_ref_type = 'event' AND source_ref_id IN (
            SELECT CAST(value AS TEXT) FROM json_each(?)
        )) OR (source_ref_type = 'episode' AND source_ref_id IN (
            SELECT CAST(value AS TEXT) FROM json_each(?)
        )) OR (source_ref_type = 'summary' AND source_ref_id IN (
            SELECT CAST(value AS TEXT) FROM json_each(?)
        ))
        """,
        (
            event_json,
            episode_json,
            summary_json,
            event_json,
            episode_json,
            summary_json,
        ),
    )
    seed_json = json.dumps(affected_seeds)
    affected_experiences.extend(
        experience_id
        for experience_id in await _select_ids(
            db,
            """
            SELECT experience_id FROM experiences
            WHERE source_seed_id IN (
                SELECT CAST(value AS TEXT) FROM json_each(?)
            )
            """,
            (seed_json,),
        )
        if experience_id not in affected_experiences
    )

    await db.execute(
        """
        DELETE FROM episode_events
        WHERE event_id IN (SELECT CAST(value AS TEXT) FROM json_each(?))
        """,
        (event_json,),
    )
    await db.execute(
        """
        DELETE FROM experience_members
        WHERE (member_type = 'event' AND member_id IN (
            SELECT CAST(value AS TEXT) FROM json_each(?)
        )) OR (member_type = 'episode' AND member_id IN (
            SELECT CAST(value AS TEXT) FROM json_each(?)
        ))
        """,
        (event_json, episode_json),
    )
    await db.execute(
        """
        DELETE FROM experience_key_events
        WHERE event_id IN (SELECT CAST(value AS TEXT) FROM json_each(?))
        """,
        (event_json,),
    )
    await _revoke_field_sources(db, event_json, affected_experiences)
    await _remove_forgotten_chapter_refs(
        db,
        experience_ids=affected_experiences,
        event_ids=set(event_ids),
        episode_ids=set(affected_episodes),
        now=now,
    )
    await db.execute(
        """
        DELETE FROM experience_seed_evidence
        WHERE (ref_type = 'event' AND ref_id IN (
            SELECT CAST(value AS TEXT) FROM json_each(?)
        )) OR (ref_type = 'episode' AND ref_id IN (
            SELECT CAST(value AS TEXT) FROM json_each(?)
        )) OR (ref_type = 'summary' AND ref_id IN (
            SELECT CAST(value AS TEXT) FROM json_each(?)
        ))
        """,
        (event_json, episode_json, summary_json),
    )
    await db.execute(
        """
        UPDATE summaries
        SET derivation_state = 'retired', updated_at = ?
        WHERE summary_id IN (
            SELECT CAST(value AS TEXT) FROM json_each(?)
        )
        """,
        (now, summary_json),
    )
    await db.execute(
        """
        DELETE FROM l3_summaries_fts
        WHERE summary_id IN (
            SELECT CAST(value AS TEXT) FROM json_each(?)
        )
        """,
        (summary_json,),
    )

    for episode_id in affected_episodes:
        async with db.execute(
            "SELECT COUNT(*) FROM episode_events WHERE episode_id = ?",
            (episode_id,),
        ) as cursor:
            row = await cursor.fetchone()
        source_count = int(row[0]) if row else 0
        await db.execute(
            """
            UPDATE episodes
            SET status = 'invalidated', source_event_count = ?,
                embedding_status = 'pending', embedding_profile_id = NULL,
                last_embedded_at = NULL, last_recomputed_at = ?, updated_at = ?
            WHERE episode_id = ?
            """,
            (source_count, now, now, episode_id),
        )
        await db.execute("DELETE FROM episodes_fts WHERE episode_id = ?", (episode_id,))

    await invalidate_experiences_after_member_removal(
        db,
        experience_ids=affected_experiences,
        now=now,
    )

    for seed_id in affected_seeds:
        await db.execute(
            """
            UPDATE experience_seeds
            SET status = 'stale',
                title = CASE WHEN created_by = 'user' THEN title ELSE NULL END,
                description = NULL,
                source_ref_type = CASE
                    WHEN (source_ref_type = 'event' AND source_ref_id IN (
                        SELECT CAST(value AS TEXT) FROM json_each(?)
                    )) OR (source_ref_type = 'episode' AND source_ref_id IN (
                        SELECT CAST(value AS TEXT) FROM json_each(?)
                    )) OR (source_ref_type = 'summary' AND source_ref_id IN (
                        SELECT CAST(value AS TEXT) FROM json_each(?)
                    )) THEN NULL ELSE source_ref_type END,
                source_ref_id = CASE
                    WHEN (source_ref_type = 'event' AND source_ref_id IN (
                        SELECT CAST(value AS TEXT) FROM json_each(?)
                    )) OR (source_ref_type = 'episode' AND source_ref_id IN (
                        SELECT CAST(value AS TEXT) FROM json_each(?)
                    )) OR (source_ref_type = 'summary' AND source_ref_id IN (
                        SELECT CAST(value AS TEXT) FROM json_each(?)
                    )) THEN NULL ELSE source_ref_id END,
                updated_at = ?, last_evaluated_at = ?
            WHERE seed_id = ?
            """,
            (
                event_json,
                episode_json,
                summary_json,
                event_json,
                episode_json,
                summary_json,
                now,
                now,
                seed_id,
            ),
        )

    return {
        "experience_drafts": deleted_drafts,
        "episodes": len(affected_episodes),
        "experiences": len(affected_experiences),
        "experience_seeds": len(affected_seeds),
    }


async def _select_ids(
    db: aiosqlite.Connection,
    query: str,
    args: tuple[Any, ...],
) -> list[str]:
    async with db.execute(query, args) as cursor:
        return list(dict.fromkeys(str(row[0]) for row in await cursor.fetchall() if row[0]))


async def _episode_ids_for_events(db: aiosqlite.Connection, event_json: str) -> list[str]:
    return await _select_ids(
        db,
        """
        SELECT DISTINCT episode_id FROM episode_events
        WHERE event_id IN (SELECT CAST(value AS TEXT) FROM json_each(?))
        """,
        (event_json,),
    )


async def _revoke_field_sources(
    db: aiosqlite.Connection, event_json: str, experience_ids: list[str],
) -> None:
    """Remove source-derived edits even after the event left the member list."""
    # Reimportable withdrawals deliberately leave no permanent tombstone to fire the trigger.
    await db.execute(
        "DELETE FROM timeline_object_events WHERE event_id IN (SELECT value FROM json_each(?))",
        (event_json,),
    )
    await db.execute(
        """DELETE FROM experience_feedback WHERE event_id IN (SELECT value FROM json_each(?))
           OR (owner_id,kind) IN (
               SELECT owner_id,kind FROM experience_feedback WHERE kind GLOB 'unrelated/*'
               AND event_id IN (SELECT value FROM json_each(?))
           )""",
        (event_json, event_json),
    )
    await db.execute(
        "UPDATE experience_receipts SET experience_id='' WHERE experience_id IN (SELECT value FROM json_each(?))",
        (json.dumps(experience_ids),),
    )
    affected = await db.execute_fetchall(
        """SELECT DISTINCT experience_id, field FROM experience_dependencies
           WHERE event_id IN (SELECT value FROM json_each(?))""",
        (event_json,),
    )
    await retract_dependent_fields(db, [(row[0], row[1]) for row in affected])


async def retract_dependent_fields(
    db: aiosqlite.Connection, affected: list[tuple[str, str]],
) -> None:
    """A field loses all its provenance when any required source is withdrawn."""
    if not affected:
        return
    for column in ("user_label", "user_note", "user_cover_asset_ref"):
        keys = [(key,) for key, field in affected if field == column]
        if keys:
            await db.executemany(
                f"""UPDATE experiences SET {column}=NULL, decision_revision=decision_revision+1
                    WHERE experience_id=?""",
                keys,
            )
    await db.executemany(
        "DELETE FROM experience_dependencies WHERE experience_id=? AND field=?", affected
    )


async def _remove_forgotten_chapter_refs(
    db: aiosqlite.Connection,
    *,
    experience_ids: Iterable[str],
    event_ids: set[str],
    episode_ids: set[str],
    now: float,
) -> None:
    for experience_id in experience_ids:
        async with db.execute(
            """
            SELECT chapter_id, event_ids_json, episode_ids_json, owner_id
            FROM experience_chapters JOIN experiences USING(experience_id) WHERE experience_id = ?
            """,
            (experience_id,),
        ) as cursor:
            rows = await cursor.fetchall()
        for row in rows:
            chapter_event_ids = decode_stored_ids(row[1])
            chapter_episode_ids = decode_stored_ids(row[2])
            if row[3]:
                # Curated chapters are hand-written. restrict_structure intersects their
                # membership with surviving originals later in this same transaction.
                continue
            await db.execute(
                """
                UPDATE experience_chapters
                SET event_ids_json = ?, episode_ids_json = ?, updated_at = ?,
                    title = CASE WHEN ? THEN '' ELSE title END,
                    summary = CASE WHEN ? THEN '' ELSE summary END
                WHERE experience_id = ? AND chapter_id = ?
                """,
                (
                    json.dumps(
                        [event_id for event_id in chapter_event_ids if event_id not in event_ids],
                        ensure_ascii=False,
                    ),
                    json.dumps(
                        [
                            episode_id
                            for episode_id in chapter_episode_ids
                            if episode_id not in episode_ids
                        ],
                        ensure_ascii=False,
                    ),
                    now,
                    bool(event_ids.intersection(chapter_event_ids)),
                    bool(event_ids.intersection(chapter_event_ids)),
                    experience_id,
                    str(row[0]),
                ),
            )


async def invalidate_experiences_after_member_removal(
    db: aiosqlite.Connection,
    *,
    experience_ids: Iterable[str],
    now: float,
) -> None:
    """Hide outdated recaps and recount the remaining members in the same transaction."""
    from .curation import restrict_structure

    for experience_id in experience_ids:
        owners = await db.execute_fetchall(
            "SELECT owner_id FROM experiences WHERE experience_id=?", (experience_id,)
        )
        if any(row[0] for row in owners):
            # Explicit L1 selections survive a change to an auxiliary episode.
            await restrict_structure(db, experience_id, now)
            continue
        source_episode_count, source_event_count = await _experience_source_counts(
            db,
            experience_id=experience_id,
        )
        await db.execute(
            """
            UPDATE experiences
            SET status = 'invalidated', source_episode_count = ?,
                source_event_count = ?, last_recomputed_at = ?, updated_at = ?
            WHERE experience_id = ?
            """,
            (source_episode_count, source_event_count, now, now, experience_id),
        )


async def _experience_source_counts(
    db: aiosqlite.Connection,
    *,
    experience_id: str,
) -> tuple[int, int]:
    async with db.execute(
        """
        SELECT COUNT(DISTINCT member_id) FROM experience_members
        WHERE experience_id = ? AND member_type = 'episode' AND role != 'excluded'
        """,
        (experience_id,),
    ) as cursor:
        episode_row = await cursor.fetchone()
    async with db.execute(
        """
        SELECT COUNT(DISTINCT event_id) FROM (
            SELECT episode_events.event_id
            FROM experience_members
            JOIN episode_events ON episode_events.episode_id = experience_members.member_id
            WHERE experience_members.experience_id = ?
              AND experience_members.member_type = 'episode'
              AND experience_members.role != 'excluded'
            UNION
            SELECT member_id AS event_id FROM experience_members
            WHERE experience_id = ? AND member_type = 'event' AND role != 'excluded'
        )
        """,
        (experience_id, experience_id),
    ) as cursor:
        event_row = await cursor.fetchone()
    return (
        int(episode_row[0]) if episode_row else 0,
        int(event_row[0]) if event_row else 0,
    )


async def delete_experience_drafts_for_source_events(
    db: aiosqlite.Connection,
    *,
    event_ids: Iterable[str],
) -> int:
    """Delete drafts that copy any supplied event or one of its episodes.

    This helper accepts an existing transaction so the L2 source-forget path can
    run it before removing ``episode_events`` memberships.
    """
    return await delete_experience_drafts_for_source_references(
        db,
        event_ids=event_ids,
    )


async def delete_experience_drafts_for_source_references(
    db: aiosqlite.Connection,
    *,
    event_ids: Iterable[str] = (),
    episode_ids: Iterable[str] = (),
) -> int:
    """Delete drafts that copy any supplied event or episode reference."""
    normalized = normalize_source_event_ids(event_ids)
    affected_episode_ids = {
        str(episode_id).strip() for episode_id in episode_ids if str(episode_id).strip()
    }
    if normalized:
        episode_ids_for_events = await _episode_ids_for_events(db, json.dumps(normalized))
        affected_episode_ids.update(item.strip() for item in episode_ids_for_events)
    return await _delete_drafts_for_known_references(
        db,
        event_ids=set(normalized),
        episode_ids=affected_episode_ids,
    )


async def _delete_drafts_for_known_references(
    db: aiosqlite.Connection,
    *,
    event_ids: set[str],
    episode_ids: set[str],
) -> int:
    if not event_ids and not episode_ids:
        return 0
    async with db.execute("""
        SELECT draft_id, chapters_json, possible_evidence_json,
               excluded_evidence_json, selection_json
        FROM experience_drafts
        """) as cursor:
        rows = await cursor.fetchall()

    affected_draft_ids: list[str] = []
    for row in rows:
        draft_id = str(row[0])
        referenced_event_ids: set[str] = set()
        referenced_episode_ids: set[str] = set()
        selected, valid = _decode_reference_field(row[4])
        if valid:
            valid = all(isinstance(item, str) and item.strip() for item in selected)
            referenced_event_ids.update(_reference_ids(selected))
        for raw_value in row[1:4]:
            decoded, field_valid = _decode_reference_field(raw_value)
            valid = valid and field_valid
            if field_valid:
                _collect_references(
                    decoded,
                    event_ids=referenced_event_ids,
                    episode_ids=referenced_episode_ids,
                )
        if (
            not valid
            or referenced_event_ids.intersection(event_ids)
            or referenced_episode_ids.intersection(episode_ids)
        ):
            affected_draft_ids.append(draft_id)

    if not affected_draft_ids:
        return 0
    await db.execute(
        "UPDATE experience_receipts SET experience_id='' WHERE experience_id IN (SELECT value FROM json_each(?))",
        (json.dumps(affected_draft_ids),),
    )
    await db.executemany(
        "DELETE FROM experience_drafts WHERE draft_id = ?",
        [(draft_id,) for draft_id in affected_draft_ids],
    )
    return len(affected_draft_ids)


def collect_experience_draft_source_references(
    *,
    chapters: Any,
    possible_evidence: Any,
    excluded_evidence: Any,
) -> tuple[set[str], set[str]]:
    """Return every episode and event reference copied into a draft."""
    event_ids: set[str] = set()
    episode_ids: set[str] = set()
    for value in (chapters, possible_evidence, excluded_evidence):
        if not isinstance(value, list):
            raise ValueError("Experience draft evidence fields must be lists")
        _collect_references(
            value,
            event_ids=event_ids,
            episode_ids=episode_ids,
        )
    return episode_ids, event_ids


def _decode_reference_field(value: Any) -> tuple[Any, bool]:
    try:
        decoded = json.loads(value) if isinstance(value, str) else value
    except (TypeError, json.JSONDecodeError):
        return None, False
    if not isinstance(decoded, list):
        return None, False
    return decoded, True


def _collect_references(
    value: Any,
    *,
    event_ids: set[str],
    episode_ids: set[str],
) -> None:
    if isinstance(value, Mapping):
        ref_type = str(value.get("ref_type") or "").strip()
        ref_id = _clean_id(value.get("ref_id"))
        if ref_type == "event" and ref_id:
            event_ids.add(ref_id)
        elif ref_type == "episode" and ref_id:
            episode_ids.add(ref_id)

        for key, nested in value.items():
            if key in {"event_id", "event_ids"}:
                event_ids.update(_reference_ids(nested))
            elif key in {"episode_id", "episode_ids"}:
                episode_ids.update(_reference_ids(nested))
            if isinstance(nested, (Mapping, list, tuple)):
                _collect_references(
                    nested,
                    event_ids=event_ids,
                    episode_ids=episode_ids,
                )
        return
    if isinstance(value, (list, tuple)):
        for item in value:
            _collect_references(
                item,
                event_ids=event_ids,
                episode_ids=episode_ids,
            )


def _reference_ids(value: Any) -> set[str]:
    values = value if isinstance(value, (list, tuple, set)) else [value]
    return {cleaned for item in values if (cleaned := _clean_id(item))}


def _clean_id(value: Any) -> str:
    if value is None or isinstance(value, (Mapping, list, tuple, set)):
        return ""
    return str(value).strip()


__all__ = [
    "collect_experience_draft_source_references",
    "forget_experience_evidence",
    "invalidate_experiences_after_member_removal",
    "retract_dependent_fields",
    "delete_experience_drafts_for_source_events",
    "delete_experience_drafts_for_source_references",
]
