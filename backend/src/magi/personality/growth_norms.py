"""Dynamic per-(persona, user) shared relationship norms stored in growth_memory.db."""

from __future__ import annotations

import asyncio

import hashlib
import json
import logging
import time
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import aiosqlite

from ..core.sqlite import secure_compact_sqlite, sqlite_connection_async
from ..memory.source_event_governance import normalize_source_event_ids
from .source_evidence import persona_source_refs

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
    return " ".join(str(content or "").split()).casefold()


def _stable_norm_id(persona_id: str, user_id: str, category: str, content: str) -> str:
    digest = hashlib.sha256(
        f"{persona_id}\0{user_id}\0{category}\0{_normalize_norm_key(content)}".encode("utf-8")
    ).hexdigest()
    return f"norm_{digest[:24]}"


async def forget_relationship_norms_for_sources(
    db_path: str | Path, references: Iterable[str],
) -> int:
    """Withdraw matching confirmations and project each remaining norm from its evidence."""
    forgotten = set(normalize_source_event_ids(references))
    if not forgotten or not await asyncio.to_thread(Path(db_path).is_file):
        return 0
    async with sqlite_connection_async(db_path) as db:
        await db.execute("BEGIN IMMEDIATE")
        changed = await withdraw_norm_sources(db, forgotten)
        await db.commit()
    # A retry after a crash between commit and compaction must also scrub old pages.
    await secure_compact_sqlite(db_path)
    return changed


async def withdraw_norm_sources(db: aiosqlite.Connection, forgotten: set[str]) -> int:
    rows = await db.execute_fetchall(
        """SELECT norm_id, evidence_entries_json FROM relationship_norms
           WHERE EXISTS (
               SELECT 1 FROM json_each(evidence_entries_json) entry,
                             json_each(entry.value, '$.refs') ref
               WHERE ref.value IN (SELECT value FROM json_each(?))
           )""", (json.dumps(sorted(forgotten)),),
    )
    for norm_id, raw in rows:
        remaining = [item for item in json.loads(raw) if forgotten.isdisjoint(item["refs"])]
        if remaining:
            latest = remaining[-1]
            await db.execute(
                """UPDATE relationship_norms SET content=?, evidence_text=?, category=?,
                   confidence=?, created_at=?, updated_at=?, evidence_entries_json=? WHERE norm_id=?""",
                (latest["content"], latest["quote"], latest["category"], max(e["score"] for e in remaining),
                 remaining[0]["at"], latest["at"], json.dumps(remaining, ensure_ascii=False), norm_id),
            )
        else:
            await db.execute("DELETE FROM relationship_norms WHERE norm_id=?", (norm_id,))
    return len(rows)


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

        refs = persona_source_refs(uid, source_session_id, source_turn_id, source_event_ids)
        entry = {"refs": list(refs), "content": text, "quote": evidence, "category": cat,
                 "score": score, "at": current_ts}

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

            rows = await db.execute_fetchall(
                """SELECT norm_id, content, evidence_entries_json FROM relationship_norms
                   WHERE persona_id=? AND user_id=?""", (host.persona_id, uid),
            )
            target_id = norm_id
            entries = []
            for existing_id, existing_content, raw in rows:
                if _normalize_norm_key(existing_content) == normalized_key:
                    target_id = existing_id
                    entries = json.loads(raw)
                    break
            entries = [item for item in entries if item["refs"] != entry["refs"]]
            entries.append(entry)
            entries.sort(key=lambda item: item["at"])
            latest = entries[-1]
            created_at = entries[0]["at"]
            projected_confidence = max(item["score"] for item in entries)
            await db.execute(
                """INSERT INTO relationship_norms
                   (norm_id, persona_id, user_id, category, content, evidence_text, confidence,
                    evidence_entries_json, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(norm_id) DO UPDATE SET category=excluded.category,
                   content=excluded.content, evidence_text=excluded.evidence_text,
                   confidence=excluded.confidence, evidence_entries_json=excluded.evidence_entries_json,
                   created_at=excluded.created_at, updated_at=excluded.updated_at""",
                (target_id, host.persona_id, uid, latest["category"], latest["content"], latest["quote"],
                 projected_confidence, json.dumps(entries, ensure_ascii=False),
                 created_at, latest["at"]),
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

        if target_id not in ordered_ids[:MAX_NORMS_PER_PAIR]:
            return None
        return RelationshipNorm(
            norm_id=target_id,
            persona_id=host.persona_id,
            user_id=uid,
            category=latest["category"],
            content=latest["content"],
            evidence_text=latest["quote"],
            confidence=projected_confidence,
            created_at=created_at,
            updated_at=latest["at"],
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
        """Withdraw confirmations that reference a forgotten event, turn, or chat session."""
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
