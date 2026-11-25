"""Retained names, aliases, mentions and facets after a source event is forgotten."""

from __future__ import annotations

import json
from collections.abc import Iterable
from typing import Any

import aiosqlite

from ..storage.utils import confidence_after_evidence_removal, decode_stored_ids


async def forget_entity_evidence(
    db: aiosqlite.Connection,
    *,
    event_ids: tuple[str, ...],
    now: float,
) -> dict[str, int]:
    """Reconcile entity evidence on the caller's source-forget transaction."""
    async with db.execute(
        "SELECT review_id, evidence_event_ids FROM entity_identity_reviews"
    ) as cursor:
        reviews = await cursor.fetchall()
    for review in reviews:
        prior = decode_stored_ids(review["evidence_event_ids"])
        retained = [event_id for event_id in prior if event_id not in event_ids]
        if retained == prior:
            continue
        if not retained:
            await db.execute(
                "DELETE FROM entity_identity_reviews WHERE review_id = ?", (review["review_id"],)
            )
        else:
            await db.execute(
                "UPDATE entity_identity_reviews SET evidence_event_ids = ?, version = version + 1, updated_at = ? WHERE review_id = ?",
                (json.dumps(retained), now, review["review_id"]),
            )
    target_ids = set(event_ids)
    event_json = json.dumps(event_ids, ensure_ascii=False, separators=(",", ":"))
    async with db.execute(
        """
        SELECT * FROM entity_mentions AS mention
        WHERE EXISTS (
            SELECT 1
            FROM json_each(CASE
                WHEN json_valid(mention.evidence_event_ids)
                    THEN mention.evidence_event_ids
                ELSE '[]'
            END) AS evidence
            WHERE TRIM(CAST(evidence.value AS TEXT)) IN (
                SELECT CAST(value AS TEXT) FROM json_each(?)
            )
        )
        """,
        (event_json,),
    ) as cursor:
        mention_rows = await cursor.fetchall()
    affected_entity_ids = tuple(
        sorted(
            {
                str(row["resolved_entity_id"]).strip()
                for row in mention_rows
                if row["resolved_entity_id"] is not None and str(row["resolved_entity_id"]).strip()
            }
        )
    )
    for row in mention_rows:
        evidence_ids = decode_stored_ids(row["evidence_event_ids"])
        retained_ids = [event_id for event_id in evidence_ids if event_id not in target_ids]
        if not retained_ids:
            await db.execute(
                "DELETE FROM entity_mentions WHERE mention_id = ?",
                (row["mention_id"],),
            )
            continue
        await db.execute(
            """
            UPDATE entity_mentions
            SET evidence_event_ids = ?, evidence_text = mention_text
            WHERE mention_id = ?
            """,
            (json.dumps(retained_ids, ensure_ascii=False), row["mention_id"]),
        )

    event_name_rows = await _name_evidence_rows_for_events(db, event_json=event_json)
    name_entity_ids = {
        str(row["entity_id"]).strip() for row in event_name_rows if str(row["entity_id"]).strip()
    }
    affected_entity_ids = tuple(sorted(set(affected_entity_ids) | name_entity_ids))
    deleted_name_evidence = await db.execute(
        """
        DELETE FROM entity_name_evidence
        WHERE event_id IN (SELECT CAST(value AS TEXT) FROM json_each(?))
        """,
        (event_json,),
    )
    alias_count = await _reconcile_affected_aliases(
        db,
        evidence_rows=event_name_rows,
        entity_ids=affected_entity_ids,
        now=now,
    )

    async with db.execute(
        """
        SELECT * FROM entity_facets AS facet
        WHERE EXISTS (
            SELECT 1
            FROM json_each(CASE
                WHEN json_valid(facet.evidence_event_ids)
                    THEN facet.evidence_event_ids
                ELSE '[]'
            END) AS evidence
            WHERE TRIM(CAST(evidence.value AS TEXT)) IN (
                SELECT CAST(value AS TEXT) FROM json_each(?)
            )
        )
        """,
        (event_json,),
    ) as cursor:
        facet_rows = await cursor.fetchall()
    for row in facet_rows:
        evidence_ids = decode_stored_ids(row["evidence_event_ids"])
        retained_ids = [event_id for event_id in evidence_ids if event_id not in target_ids]
        if not retained_ids:
            await db.execute(
                """
                UPDATE entity_facets
                SET status = 'archived', evidence_event_ids = '[]', updated_at = ?
                WHERE facet_id = ?
                """,
                (now, row["facet_id"]),
            )
            continue
        await db.execute(
            """
            UPDATE entity_facets
            SET evidence_event_ids = ?, confidence = ?, updated_at = ?
            WHERE facet_id = ?
            """,
            (
                json.dumps(retained_ids, ensure_ascii=False),
                confidence_after_evidence_removal(
                    float(row["confidence"]),
                    retained_count=len(retained_ids),
                    original_count=max(len(evidence_ids), 1),
                ),
                now,
                row["facet_id"],
            ),
        )
    entity_count = await _reconcile_affected_entities(
        db,
        entity_ids=affected_entity_ids,
        now=now,
    )
    return {
        "entity_mentions": len(mention_rows),
        "entity_aliases": alias_count,
        "entity_name_evidence": max(int(deleted_name_evidence.rowcount or 0), 0),
        "entity_catalog": entity_count,
        "entity_facets": len(facet_rows),
    }


async def _reconcile_affected_entities(
    db: aiosqlite.Connection,
    *,
    entity_ids: tuple[str, ...],
    now: float,
) -> int:
    changed = 0
    for entity_id in entity_ids:
        async with db.execute(
            """
            SELECT 1
            WHERE EXISTS (
                SELECT 1 FROM entity_catalog
                WHERE entity_id = ? AND canonical_name_is_independent = 1
            ) OR EXISTS (
                SELECT 1 FROM entity_aliases
                WHERE entity_id = ? AND is_independent = 1
            ) OR EXISTS (
                SELECT 1 FROM entity_name_evidence
                WHERE entity_id = ?
            ) OR EXISTS (
                SELECT 1 FROM entity_mentions
                WHERE resolved_entity_id = ?
            ) OR EXISTS (
                SELECT 1 FROM entity_facets
                WHERE entity_id = ? AND status = 'active'
            ) OR EXISTS (
                SELECT 1 FROM knowledge_graph
                WHERE status = 'active' AND (subject_id = ? OR object_id = ?)
            ) OR EXISTS (
                SELECT 1 FROM tom_trait_assertions
                WHERE status NOT IN (
                    'superseded', 'archived', 'expired', 'user_rejected', 'shadow'
                ) AND (entity_id = ? OR target_entity_id = ?)
            )
            """,
            (
                entity_id,
                entity_id,
                entity_id,
                entity_id,
                entity_id,
                entity_id,
                entity_id,
                entity_id,
                entity_id,
            ),
        ) as cursor:
            has_support = await cursor.fetchone() is not None
        if not has_support:
            await db.execute(
                "DELETE FROM entity_name_evidence WHERE entity_id = ?",
                (entity_id,),
            )
            await db.execute(
                "DELETE FROM entity_aliases WHERE entity_id = ?",
                (entity_id,),
            )
            deleted = await db.execute(
                "DELETE FROM entity_catalog WHERE entity_id = ?",
                (entity_id,),
            )
            changed += max(int(deleted.rowcount or 0), 0)
            continue
        async with db.execute(
            """
            SELECT canonical_name, entity_type, canonical_name_is_independent
            FROM entity_catalog
            WHERE entity_id = ?
            """,
            (entity_id,),
        ) as cursor:
            catalog_row = await cursor.fetchone()
        if catalog_row is None:
            continue
        canonical_name = str(catalog_row["canonical_name"])
        canonical_is_independent = bool(catalog_row["canonical_name_is_independent"])
        if not canonical_is_independent:
            normalized_name = canonical_name.strip().casefold()
            async with db.execute(
                """
                SELECT display_name
                FROM entity_name_evidence
                WHERE entity_id = ? AND name_kind = 'canonical'
                  AND normalized_name = ?
                ORDER BY confidence DESC, updated_at DESC, event_id
                LIMIT 1
                """,
                (entity_id, normalized_name),
            ) as cursor:
                retained_current = await cursor.fetchone()
            if retained_current is None:
                async with db.execute(
                    """
                    SELECT display_name
                    FROM entity_name_evidence
                    WHERE entity_id = ? AND name_kind = 'canonical'
                    ORDER BY confidence DESC, updated_at DESC,
                             normalized_name, event_id
                    LIMIT 1
                    """,
                    (entity_id,),
                ) as cursor:
                    replacement = await cursor.fetchone()
                if replacement is not None:
                    canonical_name = str(replacement["display_name"])
                else:
                    async with db.execute(
                        """
                        SELECT mention_text
                        FROM entity_mentions
                        WHERE resolved_entity_id = ? AND TRIM(mention_text) != ''
                        ORDER BY COALESCE(confidence, 0.0) DESC, mention_id ASC
                        LIMIT 1
                        """,
                        (entity_id,),
                    ) as cursor:
                        retained_mention = await cursor.fetchone()
                    canonical_name = (
                        str(retained_mention["mention_text"])
                        if retained_mention is not None
                        else f"{str(catalog_row['entity_type']).replace('_', ' ')} entity"
                    )
        updated = await db.execute(
            """
            UPDATE entity_catalog
            SET canonical_name = ?,
                embedding_status = CASE
                    WHEN embedding_status = 'disabled' THEN 'disabled'
                    ELSE 'pending'
                END,
                embedding_profile_id = CASE
                    WHEN embedding_status = 'disabled' THEN embedding_profile_id
                    ELSE NULL
                END,
                last_embedded_at = CASE
                    WHEN embedding_status = 'disabled' THEN last_embedded_at
                    ELSE NULL
                END,
                updated_at = ?
            WHERE entity_id = ?
            """,
            (canonical_name, now, entity_id),
        )
        changed += max(int(updated.rowcount or 0), 0)
    return changed


async def _name_evidence_rows_for_events(
    db: aiosqlite.Connection,
    *,
    event_json: str,
) -> list[aiosqlite.Row]:
    async with db.execute(
        """
        SELECT entity_id, name_kind, normalized_name
        FROM entity_name_evidence
        WHERE event_id IN (SELECT CAST(value AS TEXT) FROM json_each(?))
        ORDER BY entity_id, name_kind, normalized_name
        """,
        (event_json,),
    ) as cursor:
        return list(await cursor.fetchall())


async def _reconcile_affected_aliases(
    db: aiosqlite.Connection,
    *,
    evidence_rows: Iterable[aiosqlite.Row],
    entity_ids: tuple[str, ...],
    now: float,
) -> int:
    affected_keys = {
        (str(row["entity_id"]), str(row["normalized_name"]))
        for row in evidence_rows
        if str(row["name_kind"]) == "alias"
    }
    if entity_ids:
        entity_json = json.dumps(entity_ids, ensure_ascii=False, separators=(",", ":"))
        async with db.execute(
            """
            SELECT alias.entity_id, alias.normalized_alias
            FROM entity_aliases AS alias
            WHERE alias.is_independent = 0
              AND alias.entity_id IN (
                  SELECT CAST(value AS TEXT) FROM json_each(?)
              )
              AND NOT EXISTS (
                  SELECT 1
                  FROM entity_name_evidence AS evidence
                  WHERE evidence.entity_id = alias.entity_id
                    AND evidence.name_kind = 'alias'
                    AND evidence.normalized_name = alias.normalized_alias
              )
            """,
            (entity_json,),
        ) as cursor:
            affected_keys.update(
                (str(row["entity_id"]), str(row["normalized_alias"]))
                for row in await cursor.fetchall()
            )
    changed = 0
    for entity_id, normalized_alias in sorted(affected_keys):
        async with db.execute(
            """
            SELECT is_independent
            FROM entity_aliases
            WHERE entity_id = ? AND normalized_alias = ?
            """,
            (entity_id, normalized_alias),
        ) as cursor:
            alias_row = await cursor.fetchone()
        if alias_row is None or bool(alias_row["is_independent"]):
            continue
        async with db.execute(
            """
            SELECT display_name, confidence
            FROM entity_name_evidence
            WHERE entity_id = ? AND name_kind = 'alias' AND normalized_name = ?
            ORDER BY confidence DESC, updated_at DESC, event_id
            LIMIT 1
            """,
            (entity_id, normalized_alias),
        ) as cursor:
            retained = await cursor.fetchone()
        if retained is None:
            retained = await _retained_legacy_alias_mention(
                db,
                entity_id=entity_id,
                normalized_alias=normalized_alias,
            )
        if retained is None:
            deleted = await db.execute(
                """
                DELETE FROM entity_aliases
                WHERE entity_id = ? AND normalized_alias = ?
                """,
                (entity_id, normalized_alias),
            )
            changed += max(int(deleted.rowcount or 0), 0)
            continue
        updated = await db.execute(
            """
            UPDATE entity_aliases
            SET alias_text = ?, confidence = ?, updated_at = ?
            WHERE entity_id = ? AND normalized_alias = ?
            """,
            (
                str(retained["display_name"]),
                float(retained["confidence"]),
                now,
                entity_id,
                normalized_alias,
            ),
        )
        changed += max(int(updated.rowcount or 0), 0)
    return changed


async def _retained_legacy_alias_mention(
    db: aiosqlite.Connection,
    *,
    entity_id: str,
    normalized_alias: str,
) -> dict[str, Any] | None:
    """Recover only exact Python-normalized support for a pre-ledger alias."""
    async with db.execute(
        """
        SELECT mention_text, normalized_surface, confidence
        FROM entity_mentions
        WHERE resolved_entity_id = ?
        ORDER BY COALESCE(confidence, 0.0) DESC, mention_id ASC
        """,
        (entity_id,),
    ) as cursor:
        rows = await cursor.fetchall()
    for row in rows:
        surfaces = {
            str(row["mention_text"] or "").strip().casefold(),
            str(row["normalized_surface"] or "").strip().casefold(),
        }
        if normalized_alias not in surfaces:
            continue
        return {
            "display_name": str(row["mention_text"]),
            "confidence": float(row["confidence"] or 0.0),
        }
    return None
