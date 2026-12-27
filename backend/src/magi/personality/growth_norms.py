"""Relationship norms, explicit user boundaries and content-free replay protection."""

from __future__ import annotations

import asyncio
import hashlib
import json
import math
import sys
import time
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

import aiosqlite

from ..core.sqlite import secure_compact_sqlite, sqlite_connection_async
from ..memory.source_event_governance import chat_session_source_reference, normalize_source_event_ids
from .relationship_boundaries import NormScope, decision_identity, norm_scope
from .source_evidence import persona_source_refs

ALLOWED_NORM_CATEGORIES = frozenset({"style", "boundary", "shared_moment"})
MAX_SOFT_NORMS_PER_PAIR = 5
MAX_NORM_CONTENT_CHARS = 1_600


@dataclass(frozen=True, slots=True)
class RelationshipNorm:
    """One effective norm. Only internal consumers receive confirmation identities."""

    norm_id: str
    persona_id: str
    user_id: str
    category: str
    content: str
    evidence_text: str
    confidence: float
    created_at: float
    updated_at: float
    source_groups: tuple[tuple[str, ...], ...] = ()
    source_persona_id: str = ""
    shared_limit: str = ""


@dataclass(frozen=True, slots=True)
class NormRevocation:
    """A receipt for an explicit withdrawal, never a renderable instruction."""

    norm_id: str


class _GrowthNormsHost(Protocol):
    persona_id: str

    @property
    def _expanded_db_path(self) -> str: ...


def _digest(*parts: str) -> str:
    return hashlib.sha256("\0".join(parts).encode("utf-8")).hexdigest()


def _rule_block(key: str, session_ref: str, expiry: float | None) -> str:
    return _digest("scope", key, session_ref, str(expiry))


def _source_blocks(refs: Iterable[str]) -> list[str]:
    # Removing one rule never blocks independent turns in the same session.
    return [_digest("source", ref) for ref in refs if not ref.startswith("chat-session:v1:")]


async def _block(
    db: aiosqlite.Connection, owner: str, uid: str, refs: Iterable[str],
    *, rule: str = "", through: float = 0,
) -> None:
    entries = [(owner, uid, key, sys.float_info.max) for key in _source_blocks(refs)]
    if rule:
        entries.append((owner, uid, rule, through))
    if entries:
        await db.executemany(
            """INSERT INTO relationship_norm_blocks VALUES(?,?,?,?)
               ON CONFLICT(persona_id,user_id,block_key)
               DO UPDATE SET through=max(through, excluded.through)""", entries,
        )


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
    await secure_compact_sqlite(db_path)
    return changed


async def withdraw_norm_sources(db: aiosqlite.Connection, forgotten: set[str]) -> int:
    rows = await db.execute_fetchall(
        """SELECT norm_id, evidence_entries_json, persona_id, user_id FROM relationship_norms
           WHERE EXISTS (
               SELECT 1 FROM json_each(evidence_entries_json) entry,
                             json_each(entry.value, '$.refs') ref
               WHERE ref.value IN (SELECT value FROM json_each(?))
           )""", (json.dumps(sorted(forgotten)),),
    )
    for norm_id, raw, owner, uid in rows:
        entries = json.loads(raw)
        remaining = [item for item in entries if forgotten.isdisjoint(item["refs"])]
        await _block(db, owner, uid, (
            ref for item in entries if not forgotten.isdisjoint(item["refs"]) for ref in item["refs"]
        ))
        if remaining:
            latest = remaining[-1]
            await db.execute(
                """UPDATE relationship_norms SET content=?, evidence_text=?, category=?,
                   confidence=?, created_at=?, updated_at=?, evidence_entries_json=?,
                   shared_limit=? WHERE norm_id=?""",
                (latest["content"], latest["quote"], latest["category"], max(e["score"] for e in remaining),
                 remaining[0]["at"], latest["at"], json.dumps(remaining, ensure_ascii=False),
                 latest.get("shared_limit", ""), norm_id),
            )
        else:
            await db.execute("DELETE FROM relationship_norms WHERE norm_id=?", (norm_id,))
    return len(rows)


async def effective_relationship_norms(
    db_path: str | Path, *, user_id: str, persona_id: str,
    session_id: str = "", now: float | None = None,
) -> list[RelationshipNorm]:
    """Resolve restrictions for one runtime recipient without sharing another pair's story."""
    return await _read_norms(db_path, user_id, persona_id, session_id, now, limit=None)


async def _read_norms(
    db_path: str | Path, uid: str, owner: str, session_id: str | None,
    now: float | None, *, limit: int | None,
) -> list[RelationshipNorm]:
    if not uid or (limit is not None and limit <= 0) or not await asyncio.to_thread(Path(db_path).is_file):
        return []
    management = session_id is None
    ref = chat_session_source_reference(user_id=uid, session_id=session_id) if session_id else ""
    at = time.time() if now is None else now
    async with sqlite_connection_async(db_path, profile="readonly") as db:
        rows = await db.execute_fetchall(
            """SELECT norm_id, category, CASE WHEN persona_id=:owner THEN content ELSE shared_limit END,
                      CASE WHEN persona_id=:owner THEN evidence_text ELSE '' END,
                      confidence, created_at, updated_at,
                      CASE WHEN :manage THEN '[]' ELSE
                        (SELECT json_group_array(json_extract(value, '$.refs')) FROM json_each(evidence_entries_json)
                         WHERE relationship_norms.persona_id=:owner
                           OR json_extract(value, '$.shared_limit')=relationship_norms.shared_limit)
                      END, persona_id, shared_limit
               FROM relationship_norms
               WHERE user_id=:uid AND (persona_id=:owner OR (:runtime AND shared_limit <> ''))
                     AND (:manage OR session_ref='' OR session_ref=:session)
                     AND (expires_at IS NULL OR expires_at > :at)
                     AND (:manage OR updated_at <= :at)
               ORDER BY category='boundary' DESC, updated_at DESC, confidence DESC, norm_id""",
            {"owner": owner, "uid": uid, "manage": management, "runtime": not management,
             "session": ref, "at": at},
        )
    output: list[RelationshipNorm] = []
    seen: set[str] = set()
    for nid, category, text, evidence, score, created, updated, raw, source, shared in rows:
        own = source == owner
        # A temporary decision only shadows the same action in its own window.
        if own and not management:
            key, _ = decision_identity(text, category)
            if key in seen:
                continue
            seen.add(key)
        groups = tuple(tuple(group) for group in json.loads(raw))
        output.append(RelationshipNorm(
            nid if own else "limit_" + _digest(owner, nid)[:24],
            owner, uid, category, text, evidence, score, created, updated, groups,
            "" if management else source, "" if management else shared,
        ))
    return output if limit is None else output[:limit]


async def _accept_revision(
    db: aiosqlite.Connection, *, owner: str, uid: str, scope: NormScope, category: str, norm_id: str,
    refs: tuple[str, ...], at: float,
) -> str | None:
    """Serialize same-action revisions by occurrence time, never by worker arrival."""
    rule = _rule_block(scope.key, scope.session_ref, scope.expires_at)
    blocks = await db.execute_fetchall(
        """SELECT 1 FROM relationship_norm_blocks
           WHERE persona_id=? AND user_id=? AND through>=?
           AND block_key IN (SELECT value FROM json_each(?)) LIMIT 1""",
        (owner, uid, at, json.dumps([rule, *_source_blocks(refs)])),
    )
    if blocks:
        return None
    rows = await db.execute_fetchall(
        """SELECT norm_id, updated_at, evidence_entries_json, content FROM relationship_norms
           WHERE persona_id=? AND user_id=? AND category=? AND session_ref=? AND expires_at IS ?
           ORDER BY updated_at DESC, norm_id""",
        (owner, uid, category, scope.session_ref, scope.expires_at),
    )
    previous = []
    for existing, updated, raw, content in rows:
        key, polarity = decision_identity(content, category)
        if key != scope.key:
            continue
        if scope.revoke and polarity != scope.polarity:
            # An old quoted permission cannot withdraw a newer prohibition.
            return None
        if not scope.revoke and polarity == scope.polarity:
            norm_id = existing
            continue
        if updated >= at:
            return None
        previous.append((existing, updated, raw))
    if previous or scope.revoke:
        # End the former version without copying its evidence into the replacement.
        # Forgetting the replacement must not restore a withdrawn permission.
        await _block(db, owner, uid, (
            ref for _, _, raw in previous for entry in json.loads(raw) for ref in entry["refs"]
        ), rule=rule, through=at if scope.revoke else math.nextafter(at, -math.inf))
        await db.executemany("DELETE FROM relationship_norms WHERE norm_id=?", [(row[0],) for row in previous])
    return norm_id


class GrowthNormsMixin:
    """Owner-scoped relationship state backed by independent source confirmations."""

    async def list_norms(
        self, user_id: str, *, limit: int | None = None, session_id: str | None = None,
        now: float | None = None,
    ) -> list[RelationshipNorm]:
        """Default to inspection. Pass a session (or an empty string) for runtime use."""
        host = self._norms_host
        return await _read_norms(
            host._expanded_db_path, user_id.strip(), host.persona_id, session_id, now, limit=limit,
        )

    async def upsert_norm(
        self, *, user_id: str, category: str, content: str, evidence_text: str = "",
        confidence: float = 0.8, outcome_id: str | None = None, effect_kind: str | None = None,
        source_turn_id: str = "", source_session_id: str = "", source_event_ids: Iterable[str] = (),
        now: float | None = None, private_only: bool = False,
    ) -> RelationshipNorm | NormRevocation | None:
        """Apply a validated statement and its replay receipt in one write transaction."""
        host = self._norms_host
        uid = str(user_id or "").strip()
        owner = host.persona_id
        cat = str(category or "").strip().lower()
        text = str(content or "").strip()
        evidence = str(evidence_text or "").strip()
        if max(len(text), len(evidence)) > MAX_NORM_CONTENT_CHARS:
            return None
        if not uid or cat not in ALLOWED_NORM_CATEGORIES or not text:
            return None
        score = max(0.0, min(1.0, float(confidence)))
        at = time.time() if now is None else float(now)
        session_ref = chat_session_source_reference(
            user_id=uid, session_id=source_session_id,
        ) if source_session_id else ""
        scope = norm_scope(text, category=cat, session_ref=session_ref, accepted_at=at)
        if not scope:
            return None
        parts = [owner, uid, cat, " ".join(text.split()).casefold()]
        if cat == "boundary":
            parts = [owner, uid, cat, scope.key, "revoke" if scope.revoke else scope.polarity]
        if scope.expires_at is not None:
            parts.extend([scope.session_ref, str(scope.expires_at)])
        refs = persona_source_refs(uid, source_session_id, source_turn_id, source_event_ids)
        # Confirmations retain the active row ID. An independent reintroduction
        # after withdrawal must not be deletable by an old management view.
        nid = "norm_" + _digest(*parts, *refs, str(at))[:24]
        entry = {"refs": list(refs), "content": text, "quote": evidence, "category": cat,
                 "score": score, "at": at, "shared_limit": scope.shared_limit if not private_only and evidence == text else ""}

        async with sqlite_connection_async(host._expanded_db_path) as db:
            await db.execute("BEGIN IMMEDIATE")
            if outcome_id and effect_kind:
                receipt = await db.execute(
                    "INSERT OR IGNORE INTO persona_outcome_receipts VALUES (?, ?, ?, ?, ?)",
                    (owner, outcome_id, effect_kind, uid, at),
                )
                if not receipt.rowcount:
                    return None
            accepted = await _accept_revision(
                db, owner=owner, uid=uid, scope=scope, category=cat, norm_id=nid, refs=refs, at=at,
            )
            if accepted is None:
                return None
            nid = accepted
            if scope.revoke:
                await db.commit()
                return NormRevocation(nid)

            rows = await db.execute_fetchall(
                "SELECT evidence_entries_json FROM relationship_norms WHERE norm_id=?", (nid,),
            )
            entries: list[dict[str, Any]] = json.loads(rows[0][0]) if rows else []
            entries = [item for item in entries if item["refs"] != entry["refs"]]
            entries.append(entry)
            entries.sort(key=lambda item: item["at"])
            latest = entries[-1]
            created_at = entries[0]["at"]
            projected_confidence = max(item["score"] for item in entries)
            await db.execute(
                """INSERT INTO relationship_norms
                   (norm_id, persona_id, user_id, category, content, evidence_text, confidence,
                    evidence_entries_json, created_at, updated_at, session_ref, expires_at, shared_limit)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(norm_id) DO UPDATE SET category=excluded.category,
                   content=excluded.content, evidence_text=excluded.evidence_text,
                   confidence=excluded.confidence, evidence_entries_json=excluded.evidence_entries_json,
                   created_at=excluded.created_at, updated_at=excluded.updated_at,
                   shared_limit=excluded.shared_limit""",
                (nid, owner, uid, latest["category"], latest["content"], latest["quote"],
                 projected_confidence, json.dumps(entries, ensure_ascii=False),
                 created_at, latest["at"], scope.session_ref, scope.expires_at,
                 latest.get("shared_limit", "")),
            )

            overflow = await db.execute_fetchall(
                """SELECT norm_id FROM relationship_norms
                   WHERE persona_id=? AND user_id=? AND category <> 'boundary'
                   ORDER BY updated_at DESC, confidence DESC, norm_id
                   LIMIT -1 OFFSET ?""",
                (owner, uid, MAX_SOFT_NORMS_PER_PAIR),
            )
            if overflow:
                await db.executemany("DELETE FROM relationship_norms WHERE norm_id=?", overflow)
            await db.commit()

        if any(row[0] == nid for row in overflow):
            return None
        return RelationshipNorm(nid, owner, uid, latest["category"], latest["content"], latest["quote"],
                                projected_confidence, created_at, latest["at"])

    async def delete_norm(self, user_id: str, norm_id: str) -> bool:
        """Delete a user-visible norm and prevent delayed replays of its withdrawn version."""
        host = self._norms_host
        uid, nid = user_id.strip(), norm_id.strip()
        if not uid or not nid:
            return False
        async with sqlite_connection_async(host._expanded_db_path) as db:
            await db.execute("BEGIN IMMEDIATE")
            rows = await db.execute_fetchall(
                """SELECT content, category, session_ref, expires_at, updated_at, evidence_entries_json FROM relationship_norms
                   WHERE norm_id=? AND persona_id=? AND user_id=?""", (nid, host.persona_id, uid),
            )
            if not rows:
                return False
            text, category, session, expiry, updated, raw = rows[0]
            key, _ = decision_identity(text, category)
            await _block(db, host.persona_id, uid, (
                ref for item in json.loads(raw) for ref in item["refs"]
            ), rule=_rule_block(key, session, expiry), through=max(time.time(), updated))
            await db.execute("DELETE FROM relationship_norms WHERE norm_id=?", (nid,))
            await db.commit()
        await secure_compact_sqlite(host._expanded_db_path)
        return True

    async def forget_norm_sources(self, references: Iterable[str]) -> int:
        """Withdraw confirmations that reference a forgotten event, turn, or chat session."""
        return await forget_relationship_norms_for_sources(self._norms_host._expanded_db_path, references)

    @property
    def _norms_host(self) -> _GrowthNormsHost:
        return self  # type: ignore[return-value]


__all__ = [
    "ALLOWED_NORM_CATEGORIES", "GrowthNormsMixin", "MAX_SOFT_NORMS_PER_PAIR", "MAX_NORM_CONTENT_CHARS",
    "RelationshipNorm", "effective_relationship_norms", "forget_relationship_norms_for_sources",
]
