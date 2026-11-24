"""Dynamic per-(persona, user) shared relationship norms stored in growth_memory.db."""

from __future__ import annotations

import hashlib
import json
import logging
import time
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from ..core.sqlite import secure_compact_sqlite, sqlite_connection_async
from ..memory.source_event_governance import (
    chat_session_source_reference,
    normalize_source_event_ids,
)

logger = logging.getLogger(__name__)

ALLOWED_NORM_CATEGORIES = frozenset({"style", "boundary", "shared_moment"})
MAX_NORMS_PER_PAIR = 5
MAX_NORM_CONTENT_CHARS = 160
MAX_NORM_EVIDENCE_CHARS = 240


@dataclass(frozen=True, slots=True)
class RelationshipNorm:
    """One concise relational norm or shared moment learned between persona and user."""

    norm_id: str
    persona_id: str
    user_id: str
    category: str
    content: str
    evidence_text: str
    confidence: float
    created_at: float
    updated_at: float


class _GrowthNormsHost(Protocol):
    persona_id: str

    @property
    def _expanded_db_path(self) -> str: ...


def _normalize_norm_key(content: str) -> str:
    return "".join(str(content or "").split()).casefold()


def _stable_norm_id(persona_id: str, user_id: str, category: str, content: str) -> str:
    digest = hashlib.sha256(
        f"{persona_id}\0{user_id}\0{category}\0{_normalize_norm_key(content)}".encode("utf-8")
    ).hexdigest()
    return f"norm_{digest[:24]}"


def _decode_source_refs(raw: str | None) -> list[str]:
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return []
    if not isinstance(parsed, list):
        return []
    return list(normalize_source_event_ids(str(item) for item in parsed))


async def forget_relationship_norms_for_sources(
    db_path: str | Path,
    references: Iterable[str],
) -> int:
    """Delete relationship norms sourced from any forgotten event, turn, or chat session."""
    normalized = list(normalize_source_event_ids(references))
    if not normalized:
        return 0
    expanded = Path(db_path).expanduser()
    if not expanded.is_file():
        return 0

    refs_json = json.dumps(normalized, ensure_ascii=False, separators=(",", ":"))
    deleted = 0
    async with sqlite_connection_async(str(expanded)) as db:
        async with db.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'relationship_norms'"
        ) as cursor:
            if await cursor.fetchone() is None:
                return 0
        cursor = await db.execute(
            """
            DELETE FROM relationship_norms
            WHERE source_turn_id IN (SELECT CAST(value AS TEXT) FROM json_each(?))
               OR source_session_ref IN (SELECT CAST(value AS TEXT) FROM json_each(?))
               OR EXISTS (
                   SELECT 1
                   FROM json_each(
                       CASE
                           WHEN json_valid(source_refs_json) THEN source_refs_json
                           ELSE '[]'
                       END
                   ) AS ref
                   WHERE CAST(ref.value AS TEXT) IN (SELECT CAST(value AS TEXT) FROM json_each(?))
               )
            """,
            (refs_json, refs_json, refs_json),
        )
        deleted = max(0, int(cursor.rowcount or 0))
        await db.commit()

    if deleted > 0:
        await secure_compact_sqlite(str(expanded))
    return deleted


class GrowthNormsMixin:
    """CRUD, bounded pruning, and source forgetting for dynamic relationship norms."""

    async def list_norms(self, user_id: str, *, limit: int = MAX_NORMS_PER_PAIR) -> list[RelationshipNorm]:
        host = self._norms_host
        uid = str(user_id or "").strip()
        if not uid or limit <= 0:
            return []
        async with sqlite_connection_async(host._expanded_db_path) as db:
            async with db.execute(
                """
                SELECT norm_id, persona_id, user_id, category, content,
                       evidence_text, confidence, created_at, updated_at
                FROM relationship_norms
                WHERE persona_id = ? AND user_id = ?
                ORDER BY
                    CASE WHEN category = 'boundary' THEN 0 ELSE 1 END ASC,
                    updated_at DESC,
                    confidence DESC
                LIMIT ?
                """,
                (host.persona_id, uid, int(limit)),
            ) as cursor:
                rows = await cursor.fetchall()
        return [
            RelationshipNorm(
                norm_id=str(row[0]),
                persona_id=str(row[1]),
                user_id=str(row[2]),
                category=str(row[3]),
                content=str(row[4]),
                evidence_text=str(row[5] or ""),
                confidence=float(row[6]),
                created_at=float(row[7]),
                updated_at=float(row[8]),
            )
            for row in rows
        ]

    async def upsert_norm(
        self,
        *,
        user_id: str,
        category: str,
        content: str,
        evidence_text: str = "",
        confidence: float = 0.8,
        outcome_id: str | None = None,
        effect_kind: str | None = None,
        source_turn_id: str = "",
        source_session_id: str = "",
        source_event_ids: Iterable[str] = (),
        now: float | None = None,
    ) -> RelationshipNorm | None:
        """Persist one validated relationship norm, deduplicating and capping at 5 per pair."""
        host = self._norms_host
        uid = str(user_id or "").strip()
        cat = str(category or "").strip().lower()
        text = " ".join(str(content or "").split()).strip()[:MAX_NORM_CONTENT_CHARS]
        evidence = " ".join(str(evidence_text or "").split()).strip()[:MAX_NORM_EVIDENCE_CHARS]
        if not uid or cat not in ALLOWED_NORM_CATEGORIES or not text:
            return None
        score = max(0.0, min(1.0, float(confidence)))
        current_ts = time.time() if now is None else float(now)
        norm_id = _stable_norm_id(host.persona_id, uid, cat, text)
        normalized_key = _normalize_norm_key(text)

        clean_turn_id = str(source_turn_id or "").strip()
        clean_session_id = str(source_session_id or "").strip()
        session_ref = (
            chat_session_source_reference(user_id=uid, session_id=clean_session_id)
            if clean_session_id
            else ""
        )
        incoming_refs = list(
            normalize_source_event_ids(
                ref
                for ref in (clean_turn_id, session_ref, *(str(item) for item in source_event_ids))
                if str(ref or "").strip()
            )
        )

        async with sqlite_connection_async(host._expanded_db_path) as db:
            await db.execute("BEGIN IMMEDIATE")
            if outcome_id and effect_kind:
                async with db.execute(
                    """
                    SELECT 1 FROM persona_outcome_receipts
                    WHERE persona_id = ? AND outcome_id = ? AND effect_kind = ?
                    """,
                    (host.persona_id, outcome_id, effect_kind),
                ) as cursor:
                    if await cursor.fetchone() is not None:
                        return None

            async with db.execute(
                """
                SELECT norm_id, category, content, confidence, created_at, updated_at,
                       source_turn_id, source_session_ref, source_refs_json
                FROM relationship_norms
                WHERE persona_id = ? AND user_id = ?
                ORDER BY updated_at DESC, confidence DESC
                """,
                (host.persona_id, uid),
            ) as cursor:
                existing_rows = await cursor.fetchall()

            matched_id: str | None = None
            created_at = current_ts
            merged_refs = list(incoming_refs)
            resolved_turn_id = clean_turn_id
            resolved_session_ref = session_ref
            for row in existing_rows:
                if _normalize_norm_key(str(row[2])) == normalized_key:
                    matched_id = str(row[0])
                    created_at = float(row[4])
                    existing_refs = _decode_source_refs(str(row[8] or ""))
                    merged_refs = list(normalize_source_event_ids([*existing_refs, *incoming_refs]))
                    if not resolved_turn_id:
                        resolved_turn_id = str(row[6] or "")
                    if not resolved_session_ref:
                        resolved_session_ref = str(row[7] or "")
                    break

            target_id = matched_id or norm_id
            source_refs_json = json.dumps(merged_refs, ensure_ascii=False, separators=(",", ":"))
            await db.execute(
                """
                INSERT INTO relationship_norms
                    (norm_id, persona_id, user_id, category, content,
                     evidence_text, confidence, source_turn_id, source_session_ref,
                     source_refs_json, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(norm_id) DO UPDATE SET
                    category = excluded.category,
                    content = excluded.content,
                    evidence_text = CASE
                        WHEN excluded.evidence_text != '' THEN excluded.evidence_text
                        ELSE relationship_norms.evidence_text
                    END,
                    confidence = MAX(relationship_norms.confidence, excluded.confidence),
                    source_turn_id = CASE
                        WHEN excluded.source_turn_id != '' THEN excluded.source_turn_id
                        ELSE relationship_norms.source_turn_id
                    END,
                    source_session_ref = CASE
                        WHEN excluded.source_session_ref != '' THEN excluded.source_session_ref
                        ELSE relationship_norms.source_session_ref
                    END,
                    source_refs_json = excluded.source_refs_json,
                    updated_at = excluded.updated_at
                """,
                (
                    target_id,
                    host.persona_id,
                    uid,
                    cat,
                    text,
                    evidence,
                    score,
                    resolved_turn_id,
                    resolved_session_ref,
                    source_refs_json,
                    created_at,
                    current_ts,
                ),
            )

            # Enforce bounded cap per (persona_id, user_id): protect explicit boundaries first,
            # then keep newest/highest-confidence items up to MAX_NORMS_PER_PAIR.
            async with db.execute(
                """
                SELECT norm_id
                FROM relationship_norms
                WHERE persona_id = ? AND user_id = ?
                ORDER BY
                    CASE WHEN category = 'boundary' THEN 0 ELSE 1 END ASC,
                    updated_at DESC,
                    confidence DESC
                """,
                (host.persona_id, uid),
            ) as cursor:
                ordered_ids = [str(row[0]) for row in await cursor.fetchall()]
            for overflow_id in ordered_ids[MAX_NORMS_PER_PAIR:]:
                await db.execute("DELETE FROM relationship_norms WHERE norm_id = ?", (overflow_id,))

            if outcome_id and effect_kind:
                await db.execute(
                    "INSERT INTO persona_outcome_receipts VALUES (?, ?, ?, ?, ?)",
                    (host.persona_id, outcome_id, effect_kind, uid, current_ts),
                )

            await db.commit()

        return RelationshipNorm(
            norm_id=target_id,
            persona_id=host.persona_id,
            user_id=uid,
            category=cat,
            content=text,
            evidence_text=evidence,
            confidence=score,
            created_at=created_at,
            updated_at=current_ts,
        )

    async def delete_norm(self, user_id: str, norm_id: str) -> bool:
        """Delete one relationship norm owned by this persona and user."""
        host = self._norms_host
        uid = str(user_id or "").strip()
        nid = str(norm_id or "").strip()
        if not uid or not nid:
            return False
        async with sqlite_connection_async(host._expanded_db_path) as db:
            cursor = await db.execute(
                """
                DELETE FROM relationship_norms
                WHERE norm_id = ? AND persona_id = ? AND user_id = ?
                """,
                (nid, host.persona_id, uid),
            )
            await db.commit()
            return int(cursor.rowcount or 0) > 0

    async def forget_norm_sources(self, references: Iterable[str]) -> int:
        """Delete norms referencing any forgotten event, turn, or chat session."""
        return await forget_relationship_norms_for_sources(
            self._norms_host._expanded_db_path,
            references,
        )

    @property
    def _norms_host(self) -> _GrowthNormsHost:
        return self  # type: ignore[return-value]


__all__ = [
    "ALLOWED_NORM_CATEGORIES",
    "GrowthNormsMixin",
    "MAX_NORMS_PER_PAIR",
    "MAX_NORM_CONTENT_CHARS",
    "RelationshipNorm",
    "forget_relationship_norms_for_sources",
]
