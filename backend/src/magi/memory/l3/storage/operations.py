"""Persistence operations for the L3 summary store."""

from __future__ import annotations

import hashlib
import json
import math
import time
import uuid
from typing import Any, Awaitable, Callable, Dict, List, Optional, Protocol, cast

import aiosqlite

from ....core.sqlite import sqlite_connection_async
from ....core.sqlite_reads import fetch_sqlite_rows
from ...sql_search import build_like_search_clause
from ...embedding.embedding_text_builders import build_l3_embedding_text
from ...embedding.ports import VectorIndex
from ...hybrid_retrieval.fts_utils import tokenize_for_fts
from ...operation_barrier import optional_operation_guard
from ...source_event_governance import (
    govern_source_events_by_time_range,
    source_event_derivation_block_ids,
    source_event_tombstone_ids,
)
from ..evidence.links import (
    build_summary_event_link_rows,
    build_summary_task_link_rows,
    normalize_event_ids,
    row_to_summary_event_link,
    row_to_summary_task_link,
)
from ..models import L3Candidate
from ..source_event_governance import active_summary_predicate
from .schema import SUMMARY_CHUNKS_TABLE
from .serialization import decode_optional_json, encode_optional_json, row_to_summary_dict

_UNRESOLVED_EXISTING_SUMMARY = object()


class ForgottenSummarySourceEventError(RuntimeError):
    """Raised when a summary write references globally forgotten evidence."""


class SummaryWriteGuardRejected(RuntimeError):
    """Raised when a source becomes inactive before summary persistence."""


def _decode_summary_source_event_ids(value: Any) -> tuple[list[str], bool]:
    """Decode stored summary evidence without trusting malformed legacy data."""
    try:
        decoded = json.loads(value) if isinstance(value, str) else value
    except (TypeError, json.JSONDecodeError):
        return [], True
    if not isinstance(decoded, list):
        return [], True
    if any(not isinstance(event_id, str) or not event_id.strip() for event_id in decoded):
        return [], True
    return list(dict.fromkeys(event_id.strip() for event_id in decoded)), False


class _L3SummaryPersistenceHostProtocol(Protocol):
    db_path: str
    _embedding_service: Any | None
    _initialized: bool
    _operation_guard_factory: Any | None
    _vector_index: VectorIndex | None

    async def initialize(self) -> None: ...

    async def resolve_evidence_timestamps(
        self,
        event_ids: List[str],
    ) -> Dict[str, float]: ...

    def embedding_mutation_guard(self) -> Any: ...

    async def _detach_summary_embedding_on_connection(
        self,
        db: aiosqlite.Connection,
        *,
        summary_id: str,
    ) -> list[str]: ...

    async def _delete_summary_vectors_unlocked(self, chunk_ids: List[str]) -> None: ...

    async def _schedule_summary_embedding(self, summary: Dict[str, Any]) -> None: ...

    def _bump_mutation_version(self) -> None: ...


def _summary_from_new_candidate(
    candidate: L3Candidate,
    *,
    insight_key: str | None,
    now: float,
) -> Dict[str, Any]:
    return {
        "summary_id": f"summary_{uuid.uuid4().hex}",
        "summary_type": str(candidate.summary_type),
        "summary_category": str(candidate.summary_category),
        "period_start": now,
        "period_end": now,
        "content": candidate.content,
        "key_topics": [],
        "key_entities": [],
        "sentiment_summary": None,
        "change_and_pattern": None,
        "source_event_ids": list(candidate.source_event_ids),
        "source_event_count": len(candidate.source_event_ids),
        "importance_aggregate": 0.0,
        "event_type_distribution": {},
        "generated_by_model": "rule-summary",
        "generation_prompt": None,
        "generation_reason": f"{candidate.summary_type}:{candidate.summary_category}",
        "insight_key": insight_key,
        "review_state": candidate.review_state,
        "insight_metadata": dict(candidate.insight_metadata or {}),
        "narrative_style": "default",
        "essence_prose": None,
        "source_revision": 0,
        "derivation_state": "current",
        "created_at": now,
        "updated_at": now,
    }


class L3SummaryPersistenceMixin:
    """Summary row persistence, listing, deletion, and evidence link helpers."""

    async def forget_source_events(self, event_ids: List[str]) -> int:
        """Hide summaries derived from deleted L1 events and remove their evidence."""
        host = cast(_L3SummaryPersistenceHostProtocol, self)
        normalized = list(dict.fromkeys(normalize_event_ids(event_ids)))
        if not normalized:
            return 0
        target_ids = set(normalized)
        candidate_json = json.dumps(normalized, ensure_ascii=False, separators=(",", ":"))

        async with optional_operation_guard(host._operation_guard_factory):
            await host.initialize()
            async with host.embedding_mutation_guard():
                async with sqlite_connection_async(host.db_path) as db:
                    async with db.execute(
                        f"""
                        SELECT chunks.chunk_id
                        FROM {SUMMARY_CHUNKS_TABLE} AS chunks
                        JOIN summaries ON summaries.summary_id = chunks.summary_id
                        WHERE EXISTS (
                            SELECT 1 FROM summary_event_links AS links
                            WHERE links.summary_id = summaries.summary_id
                              AND links.event_id IN (
                                  SELECT CAST(value AS TEXT) FROM json_each(?)
                              )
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
                        (candidate_json, candidate_json),
                    ) as cursor:
                        chunk_ids = [str(row[0]) for row in await cursor.fetchall()]

                # Delete vectors before changing durable rows. A vector failure keeps the
                # source event visible so the complete operation can be retried safely.
                await host._delete_summary_vectors_unlocked(chunk_ids)

                async with sqlite_connection_async(host.db_path) as db:
                    db.row_factory = aiosqlite.Row
                    await db.execute("BEGIN IMMEDIATE")
                    try:
                        async with db.execute(
                            """
                            SELECT * FROM summaries
                            WHERE EXISTS (
                                SELECT 1 FROM summary_event_links AS links
                                WHERE links.summary_id = summaries.summary_id
                                  AND links.event_id IN (
                                      SELECT CAST(value AS TEXT) FROM json_each(?)
                                  )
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
                            ORDER BY summary_id
                            """,
                            (candidate_json, candidate_json),
                        ) as cursor:
                            summaries = await cursor.fetchall()

                        now = time.time()
                        for summary in summaries:
                            summary_id = str(summary["summary_id"])
                            async with db.execute(
                                """
                                SELECT event_id FROM summary_event_links
                                WHERE summary_id = ? ORDER BY created_at, event_id
                                """,
                                (summary_id,),
                            ) as cursor:
                                link_ids = [str(row[0]) for row in await cursor.fetchall()]
                            source_ids, malformed = _decode_summary_source_event_ids(
                                summary["source_event_ids"]
                            )
                            retained_ids = (
                                []
                                if malformed
                                else [
                                    event_id
                                    for event_id in dict.fromkeys([*source_ids, *link_ids])
                                    if event_id not in target_ids
                                ]
                            )
                            await db.execute(
                                """
                                DELETE FROM summary_event_links
                                WHERE summary_id = ? AND event_id IN (
                                    SELECT CAST(value AS TEXT) FROM json_each(?)
                                )
                                """,
                                (summary_id, candidate_json),
                            )
                            await host._detach_summary_embedding_on_connection(
                                db,
                                summary_id=summary_id,
                            )
                            await db.execute(
                                "DELETE FROM l3_summaries_fts WHERE summary_id = ?",
                                (summary_id,),
                            )
                            await db.execute(
                                """
                                UPDATE summaries
                                SET source_event_ids = ?, source_event_count = ?,
                                    derivation_state = ?, updated_at = ?
                                WHERE summary_id = ?
                                """,
                                (
                                    json.dumps(retained_ids, ensure_ascii=False),
                                    len(retained_ids),
                                    "stale" if retained_ids else "retired",
                                    now,
                                    summary_id,
                                ),
                            )
                        await db.commit()
                    except Exception:
                        await db.rollback()
                        raise
        if summaries:
            host._bump_mutation_version()
        return len(summaries)

    async def count_summaries(
        self,
        *,
        start_time: Optional[float] = None,
        end_time: Optional[float] = None,
        query: str | None = None,
        summary_type: str | None = None,
        summary_category: str | None = None,
    ) -> int:
        """Count summaries, optionally filtered by creation time."""
        host = cast(_L3SummaryPersistenceHostProtocol, self)
        await host.initialize()
        search_query = query
        sql = f"SELECT COUNT(*) FROM summaries WHERE {active_summary_predicate()}"
        args: list[Any] = []
        if summary_type:
            sql += " AND summary_type = ?"
            args.append(summary_type)
        if summary_category:
            sql += " AND summary_category = ?"
            args.append(summary_category)
        if start_time is not None:
            sql += " AND created_at >= ?"
            args.append(float(start_time))
        if end_time is not None:
            sql += " AND created_at < ?"
            args.append(float(end_time))
        search_sql, search_args = build_like_search_clause(
            [
                "summary_id",
                "summary_type",
                "summary_category",
                "content",
                "key_topics",
                "key_entities",
                "sentiment_summary",
                "change_and_pattern",
                "source_event_ids",
                "generated_by_model",
                "generation_prompt",
                "generation_reason",
                "insight_key",
                "review_state",
                "insight_metadata",
                "narrative_style",
                "essence_prose",
            ],
            search_query,
        )
        sql += search_sql
        args.extend(search_args)
        async with sqlite_connection_async(host.db_path) as db:
            async with db.execute(sql, tuple(args)) as cursor:
                row = await cursor.fetchone()
        return int(row[0]) if row else 0

    async def list_summaries(
        self,
        *,
        limit: int = 100,
        offset: int = 0,
        query: str | None = None,
        summary_type: str | None = None,
        summary_category: str | None = None,
        start_time: float | None = None,
        end_time: float | None = None,
    ) -> List[Dict[str, Any]]:
        """List summaries ordered by recency, optionally overlapping [start_time, end_time]."""
        host = cast(_L3SummaryPersistenceHostProtocol, self)
        await host.initialize()
        sql = f"SELECT * FROM summaries WHERE {active_summary_predicate()}"
        args: list[Any] = []
        if summary_type:
            sql += " AND summary_type = ?"
            args.append(summary_type)
        if summary_category:
            sql += " AND summary_category = ?"
            args.append(summary_category)
        if start_time is not None:
            sql += " AND COALESCE(period_end, period_start, updated_at) >= ?"
            args.append(float(start_time))
        if end_time is not None:
            sql += " AND COALESCE(period_start, period_end, updated_at) <= ?"
            args.append(float(end_time))
        search_sql, search_args = build_like_search_clause(
            [
                "summary_id",
                "summary_type",
                "summary_category",
                "content",
                "key_topics",
                "key_entities",
                "sentiment_summary",
                "change_and_pattern",
                "source_event_ids",
                "generated_by_model",
                "generation_prompt",
                "generation_reason",
                "insight_key",
                "review_state",
                "insight_metadata",
                "narrative_style",
                "essence_prose",
            ],
            query,
        )
        sql += search_sql
        args.extend(search_args)
        sql += " ORDER BY updated_at DESC LIMIT ? OFFSET ?"
        args.extend([int(limit), int(offset)])
        rows = await fetch_sqlite_rows(host.db_path, sql, args)
        return [self._row_to_dict(row) for row in rows]

    async def list_summaries_by_category(
        self,
        *,
        summary_categories: List[str],
        period_start: Optional[float] = None,
        period_end: Optional[float] = None,
        limit: int | None = 20,
    ) -> List[Dict[str, Any]]:
        """List summaries scoped to one or more summary_category values within a window."""
        host = cast(_L3SummaryPersistenceHostProtocol, self)
        await host.initialize()
        normalized = [str(c).strip() for c in summary_categories if str(c).strip()]
        if not normalized:
            return []
        placeholders = ", ".join("?" for _ in normalized)
        sql = f"""
            SELECT * FROM summaries
            WHERE {active_summary_predicate()}
              AND summary_category IN ({placeholders})
        """
        args: List[Any] = list(normalized)
        if period_start is not None:
            sql += " AND period_end >= ?"
            args.append(float(period_start))
        if period_end is not None:
            sql += " AND period_start <= ?"
            args.append(float(period_end))
        sql += " ORDER BY period_end DESC, updated_at DESC, summary_id LIMIT ?"
        args.append(-1 if limit is None else int(limit))
        async with sqlite_connection_async(host.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(sql, tuple(args)) as cursor:
                rows = await cursor.fetchall()
        return [self._row_to_dict(row) for row in rows]

    async def list_summaries_older_than(
        self,
        *,
        older_than: float,
        limit: int = 1000,
        after: tuple[float, str] | None = None,
    ) -> List[Dict[str, Any]]:
        """List summaries whose covered time window ended before a cutoff."""
        host = cast(_L3SummaryPersistenceHostProtocol, self)
        await host.initialize()
        after_clause = "AND (period_end, summary_id) > (?, ?)" if after is not None else ""
        args: list[Any] = [float(older_than)]
        if after is not None:
            args.extend(after)
        args.append(int(limit))
        async with sqlite_connection_async(host.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                f"""
                SELECT *
                FROM summaries
                WHERE {active_summary_predicate()} AND period_end < ?
                  {after_clause}
                ORDER BY period_end ASC, summary_id ASC
                LIMIT ?
                """,
                tuple(args),
            ) as cursor:
                rows = await cursor.fetchall()
        return [self._row_to_dict(row) for row in rows]

    async def delete_summary(self, summary_id: str, *, expected_updated_at: float | None = None) -> bool:
        """Delete one summary together with its search/vector artifacts."""
        return bool(await self.delete_summaries({summary_id: expected_updated_at}))

    async def delete_summaries(self, expected: dict[str, float | None]) -> int:
        """Retire matching revisions and their search/vector artifacts as a batch."""
        if not expected:
            return 0
        host = cast(_L3SummaryPersistenceHostProtocol, self)
        await host.initialize()
        async with sqlite_connection_async(host.db_path) as db:
            await db.execute("BEGIN IMMEDIATE")
            rows = await db.execute_fetchall(
                """SELECT s.summary_id FROM json_each(?) requested
                   JOIN summaries s ON s.summary_id = requested.key
                   WHERE requested.value IS NULL OR s.updated_at = requested.value""",
                (json.dumps(expected),),
            )
            if not rows:
                return 0
            ids = json.dumps([row[0] for row in rows])
            selected = "summary_id IN (SELECT value FROM json_each(?))"
            chunks = await db.execute_fetchall(
                f"SELECT chunk_id FROM {SUMMARY_CHUNKS_TABLE} WHERE {selected}", (ids,),
            )
            for table in (
                "summary_event_links", "summary_task_links", SUMMARY_CHUNKS_TABLE,
                "l3_summaries_fts", "summaries",
            ):
                await db.execute(f"DELETE FROM {table} WHERE {selected}", (ids,))
            await db.commit()

        if host._vector_index is not None:
            for (chunk_id,) in chunks:
                await host._vector_index.delete_entity(entity_id=str(chunk_id))
        host._bump_mutation_version()
        return len(rows)

    async def clear(self) -> int:
        """Delete all summaries."""
        host = cast(_L3SummaryPersistenceHostProtocol, self)
        if not host._initialized:
            await host.initialize()
        async with host.embedding_mutation_guard():
            async with sqlite_connection_async(host.db_path) as db:
                async with db.execute("SELECT COUNT(*) FROM summaries") as cursor:
                    row = await cursor.fetchone()
                    count = int(row[0]) if row else 0
                await db.execute("DELETE FROM summary_event_links")
                await db.execute("DELETE FROM summary_task_links")
                await db.execute("DELETE FROM summaries")
                await db.execute(f"DELETE FROM {SUMMARY_CHUNKS_TABLE}")
                await db.execute("DELETE FROM l3_summaries_fts")
                await db.execute("DELETE FROM daily_mood_aggregate")
                await db.commit()
            if host._vector_index is not None:
                await host._vector_index.clear()
                if host._embedding_service is None:
                    await host._vector_index.close()
        host._bump_mutation_version()
        return count

    async def upsert_candidate(
        self,
        *,
        candidate: L3Candidate,
        source_task_ids: Optional[list[str]] = None,
        summary_overrides: Optional[Dict[str, Any]] = None,
        write_guard: Callable[[aiosqlite.Connection], Awaitable[bool]] | None = None,
    ) -> Dict[str, Any]:
        """Persist a structured L3 candidate and its evidence links.

        When ``candidate.insight_key`` is set, an existing summary with the same
        insight_key is reused: ``summary_id`` / ``created_at`` are preserved,
        ``source_event_ids`` are merged (existing order first, new ids appended),
        and ``insight_metadata`` is merged (new values overwrite). This realizes
        the design contract that recurring insights upsert by ``insight_key``
        instead of producing a new row each time the gate fires.
        """
        host = cast(_L3SummaryPersistenceHostProtocol, self)
        detached_chunk_ids: list[str] = []
        async with optional_operation_guard(host._operation_guard_factory):
            await host.initialize()
            async with host.embedding_mutation_guard():
                async with sqlite_connection_async(host.db_path) as db:
                    db.row_factory = aiosqlite.Row
                    await db.execute("BEGIN IMMEDIATE")
                    try:
                        if write_guard is not None and not await write_guard(db):
                            raise SummaryWriteGuardRejected(
                                "Summary sources changed before persistence"
                            )
                        insight_key = (candidate.insight_key or "").strip() or None
                        existing_summary = (
                            await self._find_summary_by_insight_key_on_connection(
                                db,
                                insight_key,
                            )
                            if insight_key is not None
                            else None
                        )
                        if existing_summary is not None:
                            detached_chunk_ids = await host._detach_summary_embedding_on_connection(
                                db,
                                summary_id=str(existing_summary["summary_id"]),
                            )
                        summary = await self.upsert_candidate_on_connection(
                            db,
                            candidate=candidate,
                            source_task_ids=source_task_ids or [],
                            summary_overrides=summary_overrides,
                            resolved_existing_summary=existing_summary,
                        )
                        await db.commit()
                    except Exception:
                        await db.rollback()
                        raise
                await host._delete_summary_vectors_unlocked(detached_chunk_ids)
        await host._schedule_summary_embedding(summary)
        return summary

    async def upsert_candidate_on_connection(
        self,
        db: aiosqlite.Connection,
        *,
        candidate: L3Candidate,
        source_task_ids: list[str],
        summary_overrides: Optional[Dict[str, Any]] = None,
        resolved_existing_summary: Optional[Dict[str, Any]] | object = (
            _UNRESOLVED_EXISTING_SUMMARY
        ),
    ) -> Dict[str, Any]:
        """Persist a candidate and evidence links in the caller transaction."""
        now = time.time()
        insight_key = (candidate.insight_key or "").strip() or None
        if resolved_existing_summary is _UNRESOLVED_EXISTING_SUMMARY:
            existing_summary = (
                await self._find_summary_by_insight_key_on_connection(db, insight_key)
                if insight_key is not None
                else None
            )
        else:
            existing_summary = cast(Optional[Dict[str, Any]], resolved_existing_summary)
        if existing_summary is not None:
            existing_summary = await self._without_governed_summary_sources(
                db,
                existing_summary,
            )
        summary = self._build_candidate_summary(
            candidate=candidate,
            existing_summary=existing_summary,
            insight_key=insight_key,
            now=now,
            summary_overrides=summary_overrides,
        )
        fingerprint = hashlib.sha256(json.dumps({
            "category": summary["summary_category"],
            "type": summary["summary_type"],
            "insight_key": insight_key,
            "event_ids": sorted(set((summary_overrides or {}).get("source_event_ids", candidate.source_event_ids))),
            "task_ids": sorted(set(source_task_ids)),
        }, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        summary["insight_metadata"]["generation_input_fingerprint"] = fingerprint
        async with db.execute(
            """
            SELECT * FROM summaries
            WHERE EXISTS (
                SELECT 1 FROM json_each(summaries.insight_metadata, '$.rejected_input_fingerprints')
                WHERE value = ?
            )
            LIMIT 1
            """,
            (fingerprint,),
        ) as cursor:
            rejected_input = await cursor.fetchone()
        if rejected_input is not None:
            return self._row_to_dict(rejected_input)
        await self._store_summary_on_connection(db, summary)
        await self._replace_candidate_links_on_connection(
            db,
            summary=summary,
            candidate=candidate,
            source_task_ids=source_task_ids,
        )
        return summary

    @staticmethod
    async def _without_governed_summary_sources(
        db: aiosqlite.Connection,
        existing_summary: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Drop blocked old evidence before merging an independent replacement."""
        existing_event_ids = normalize_event_ids(existing_summary.get("source_event_ids") or [])
        blocked_event_ids = await source_event_tombstone_ids(db, existing_event_ids)
        blocked_event_ids.update(await source_event_derivation_block_ids(db, existing_event_ids))
        if not blocked_event_ids:
            return existing_summary
        filtered = dict(existing_summary)
        filtered_event_ids = [
            event_id for event_id in existing_event_ids if event_id not in blocked_event_ids
        ]
        filtered["source_event_ids"] = filtered_event_ids
        filtered["source_event_count"] = len(filtered_event_ids)
        return filtered

    def _build_candidate_summary(
        self,
        *,
        candidate: L3Candidate,
        existing_summary: Optional[Dict[str, Any]],
        insight_key: str | None,
        now: float,
        summary_overrides: Optional[Dict[str, Any]],
    ) -> Dict[str, Any]:
        if existing_summary is not None:
            summary = self._summary_from_existing_candidate(
                candidate=candidate,
                existing_summary=existing_summary,
                insight_key=insight_key,
                now=now,
            )
        else:
            summary = _summary_from_new_candidate(candidate, insight_key=insight_key, now=now)
        if summary_overrides:
            summary.update(summary_overrides)
        summary.setdefault("summary_id", f"summary_{uuid.uuid4().hex}")
        summary.setdefault("created_at", now)
        summary["updated_at"] = float(summary.get("updated_at") or now)
        return summary

    def _summary_from_existing_candidate(
        self,
        *,
        candidate: L3Candidate,
        existing_summary: Dict[str, Any],
        insight_key: str | None,
        now: float,
    ) -> Dict[str, Any]:
        merged_event_ids = self._merge_source_event_ids(
            existing_summary.get("source_event_ids") or [],
            candidate.source_event_ids,
        )
        merged_metadata = self._merge_insight_metadata(
            existing_summary.get("insight_metadata"),
            candidate.insight_metadata,
        )
        return {
            "summary_id": existing_summary["summary_id"],
            "summary_type": str(candidate.summary_type),
            "summary_category": str(candidate.summary_category),
            "period_start": float(existing_summary.get("period_start") or now),
            "period_end": now,
            "content": candidate.content,
            "key_topics": list(existing_summary.get("key_topics") or []),
            "key_entities": list(existing_summary.get("key_entities") or []),
            "sentiment_summary": existing_summary.get("sentiment_summary"),
            "change_and_pattern": existing_summary.get("change_and_pattern"),
            "source_event_ids": merged_event_ids,
            "source_event_count": len(merged_event_ids),
            "importance_aggregate": float(existing_summary.get("importance_aggregate") or 0.0),
            "event_type_distribution": dict(existing_summary.get("event_type_distribution") or {}),
            "generated_by_model": existing_summary.get("generated_by_model") or "rule-summary",
            "generation_prompt": existing_summary.get("generation_prompt"),
            "generation_reason": existing_summary.get("generation_reason")
            or f"{candidate.summary_type}:{candidate.summary_category}",
            "insight_key": insight_key,
            "review_state": candidate.review_state or existing_summary.get("review_state"),
            "insight_metadata": merged_metadata,
            "narrative_style": str(existing_summary.get("narrative_style") or "default"),
            "essence_prose": existing_summary.get("essence_prose"),
            "source_revision": int(existing_summary.get("source_revision") or 0),
            "derivation_state": "current",
            "created_at": float(existing_summary.get("created_at") or now),
            "updated_at": now,
        }

    async def _replace_candidate_links_on_connection(
        self,
        db: aiosqlite.Connection,
        *,
        summary: Dict[str, Any],
        candidate: L3Candidate,
        source_task_ids: list[str],
    ) -> None:
        """Replace candidate evidence links in the caller transaction."""
        link_event_ids = list(summary.get("source_event_ids") or [])
        if not link_event_ids:
            link_event_ids = list(candidate.source_event_ids)
        await self._replace_summary_event_links_on_connection(
            db,
            str(summary["summary_id"]),
            link_event_ids,
        )
        await self._replace_summary_task_links_on_connection(
            db,
            str(summary["summary_id"]),
            source_task_ids,
        )

    async def diary_matches_input(self, insight_key: str, fingerprint: str) -> bool:
        """Check a completed diary against its current source prompt."""
        host = cast(_L3SummaryPersistenceHostProtocol, self)
        await host.initialize()
        async with sqlite_connection_async(host.db_path) as db:
            rows = await db.execute_fetchall(
                f"SELECT 1 FROM summaries WHERE insight_key=? AND {active_summary_predicate()} "
                "AND json_extract(insight_metadata, '$.diary_input_fingerprint')=? LIMIT 1",
                (insight_key, fingerprint),
            )
            return bool(rows)

    async def _find_summary_by_insight_key(self, insight_key: str) -> Optional[Dict[str, Any]]:
        host = cast(_L3SummaryPersistenceHostProtocol, self)
        async with sqlite_connection_async(host.db_path) as db:
            db.row_factory = aiosqlite.Row
            return await self._find_summary_by_insight_key_on_connection(db, insight_key)

    async def _find_summary_by_insight_key_on_connection(
        self,
        db: aiosqlite.Connection,
        insight_key: str,
    ) -> Optional[Dict[str, Any]]:
        """Find an insight-key match using the caller connection."""
        async with db.execute(
            "SELECT * FROM summaries WHERE insight_key = ? LIMIT 1",
            (insight_key,),
        ) as cursor:
            row = await cursor.fetchone()
        if row is None:
            return None
        return self._row_to_dict(row)

    @staticmethod
    def _merge_source_event_ids(existing: List[Any], incoming: List[Any]) -> List[str]:
        merged: List[str] = []
        seen: set[str] = set()
        for source in (existing, incoming):
            for raw in source or []:
                text = str(raw).strip()
                if not text or text in seen:
                    continue
                seen.add(text)
                merged.append(text)
        return merged

    @staticmethod
    def _merge_insight_metadata(existing: Any, incoming: Any) -> Dict[str, Any]:
        merged: Dict[str, Any] = {}
        if isinstance(existing, dict):
            merged.update(existing)
        if isinstance(incoming, dict):
            merged.update(incoming)
        return merged

    async def list_summary_event_links(self, summary_id: str) -> List[Dict[str, Any]]:
        """Return event links for a summary."""
        host = cast(_L3SummaryPersistenceHostProtocol, self)
        await host.initialize()
        async with sqlite_connection_async(host.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                """
                SELECT link_id, summary_id, event_id, link_role, evidence_weight, created_at
                FROM summary_event_links
                WHERE summary_id = ?
                ORDER BY created_at ASC
                """,
                (summary_id,),
            ) as cursor:
                rows = await cursor.fetchall()
        return [row_to_summary_event_link(row) for row in rows]

    async def list_summary_task_links(self, summary_id: str) -> List[Dict[str, Any]]:
        """Return task links for a summary."""
        host = cast(_L3SummaryPersistenceHostProtocol, self)
        await host.initialize()
        async with sqlite_connection_async(host.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                """
                SELECT link_id, summary_id, task_id, link_role, created_at
                FROM summary_task_links
                WHERE summary_id = ?
                ORDER BY created_at ASC
                """,
                (summary_id,),
            ) as cursor:
                rows = await cursor.fetchall()
        return [row_to_summary_task_link(row) for row in rows]

    async def get_archive_links(
        self, summary_ids: list[str],
    ) -> tuple[dict[str, list[dict[str, Any]]], dict[str, list[dict[str, Any]]]]:
        """Read event and task memberships from the same archive snapshot."""
        event_links: dict[str, list[dict[str, Any]]] = {}
        task_links: dict[str, list[dict[str, Any]]] = {}
        if not summary_ids:
            return event_links, task_links
        host = cast(_L3SummaryPersistenceHostProtocol, self)
        await host.initialize()
        ids = json.dumps(summary_ids)
        async with sqlite_connection_async(host.db_path) as db:
            db.row_factory = aiosqlite.Row
            await db.execute("BEGIN")
            for table, convert, result in (
                ("summary_event_links", row_to_summary_event_link, event_links),
                ("summary_task_links", row_to_summary_task_link, task_links),
            ):
                rows = await db.execute_fetchall(
                    f"""SELECT * FROM {table} WHERE summary_id IN (SELECT value FROM json_each(?))
                        ORDER BY created_at, link_id""", (ids,),
                )
                for row in rows:
                    result.setdefault(row["summary_id"], []).append(convert(row))
        return event_links, task_links

    async def get_episodic_summary_by_episode_id(self, episode_id: str) -> Optional[Dict[str, Any]]:
        """Return the most recent L3 episodic summary linked to an L2 episode."""
        host = cast(_L3SummaryPersistenceHostProtocol, self)
        await host.initialize()
        async with sqlite_connection_async(host.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                f"""
                SELECT * FROM summaries
                WHERE {active_summary_predicate()}
                  AND summary_category = 'episodic'
                  AND json_valid(insight_metadata)
                  AND json_extract(insight_metadata, '$.source_episode_id') = ?
                ORDER BY updated_at DESC
                LIMIT 1
                """,
                (episode_id,),
            ) as cursor:
                row = await cursor.fetchone()
        return self._row_to_dict(row) if row is not None else None

    async def get_episodic_summary_by_experience_id(
        self, experience_id: str
    ) -> Optional[Dict[str, Any]]:
        """Return the most recent L3 episodic summary linked to an L2 experience."""
        host = cast(_L3SummaryPersistenceHostProtocol, self)
        await host.initialize()
        async with sqlite_connection_async(host.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                f"""
                SELECT * FROM summaries
                WHERE {active_summary_predicate()}
                  AND summary_category = 'episodic'
                  AND json_valid(insight_metadata)
                  AND json_extract(insight_metadata, '$.source_experience_id') = ?
                ORDER BY updated_at DESC
                LIMIT 1
                """,
                (experience_id,),
            ) as cursor:
                row = await cursor.fetchone()
        return self._row_to_dict(row) if row is not None else None

    async def filter_linked_event_ids(self, event_ids: list[str]) -> list[str]:
        """Return the subset of event ids that are already covered by summary links."""
        host = cast(_L3SummaryPersistenceHostProtocol, self)
        await host.initialize()
        normalized_ids = normalize_event_ids(event_ids)
        if not normalized_ids:
            return []

        covered: set[str] = set()
        async with sqlite_connection_async(host.db_path) as db:
            for start in range(0, len(normalized_ids), 500):
                batch = normalized_ids[start:start + 500]
                placeholders = ", ".join("?" for _ in batch)
                async with db.execute(
                    f"""
                    SELECT DISTINCT event_id
                    FROM summary_event_links AS links
                    JOIN summaries ON summaries.summary_id = links.summary_id
                    WHERE {active_summary_predicate("summaries")}
                      AND links.event_id IN ({placeholders})
                    """,
                    batch,
                ) as cursor:
                    covered.update(str(row[0]) for row in await cursor.fetchall())
        return [event_id for event_id in normalized_ids if event_id in covered]

    async def _store_summary(self, summary: Dict[str, Any]) -> None:
        host = cast(_L3SummaryPersistenceHostProtocol, self)
        async with sqlite_connection_async(host.db_path) as db:
            await self._store_summary_on_connection(db, summary)
            await db.commit()
        await host._schedule_summary_embedding(summary)

    async def _store_summary_on_connection(
        self,
        db: aiosqlite.Connection,
        summary: Dict[str, Any],
    ) -> None:
        """Store one summary row and its search text in the caller transaction."""
        host = cast(_L3SummaryPersistenceHostProtocol, self)
        source_event_ids = normalize_event_ids(summary.get("source_event_ids") or [])
        source_timestamps = await host.resolve_evidence_timestamps(source_event_ids)
        for event_id, observed_at in source_timestamps.items():
            await govern_source_events_by_time_range(
                db,
                event_ids=(event_id,),
                observed_from=observed_at,
            )
        unresolved_event_ids = [
            event_id for event_id in source_event_ids if event_id not in source_timestamps
        ]
        if unresolved_event_ids:
            try:
                fallback_start = float(summary["period_start"])
                fallback_end = float(summary["period_end"])
            except (KeyError, TypeError, ValueError) as exc:
                raise ForgottenSummarySourceEventError(
                    "Summary sources require a valid occurrence period"
                ) from exc
            if not math.isfinite(fallback_start) or not math.isfinite(fallback_end):
                raise ForgottenSummarySourceEventError(
                    "Summary sources require a valid occurrence period"
                )
            await govern_source_events_by_time_range(
                db,
                event_ids=unresolved_event_ids,
                observed_from=fallback_start,
                observed_to=fallback_end,
            )
        forgotten_event_ids = await source_event_tombstone_ids(db, source_event_ids)
        projection_blocked_event_ids = await source_event_derivation_block_ids(
            db,
            source_event_ids,
        )
        if forgotten_event_ids or projection_blocked_event_ids:
            raise ForgottenSummarySourceEventError(
                "Summary source events were forgotten before persistence"
            )
        insight_key_raw = summary.get("insight_key")
        insight_key: str | None = None
        if isinstance(insight_key_raw, str):
            stripped = insight_key_raw.strip()
            insight_key = stripped or None
        review_state_raw = summary.get("review_state")
        review_state = str(review_state_raw).strip() if isinstance(review_state_raw, str) else None
        review_state = review_state or None
        insight_metadata = self._encode_optional_json(summary.get("insight_metadata"))
        narrative_style = str(summary.get("narrative_style") or "default")
        essence_prose_raw = summary.get("essence_prose")
        essence_prose = str(essence_prose_raw) if essence_prose_raw else None
        await db.execute(
            """
            INSERT OR REPLACE INTO summaries(
                summary_id, summary_type, summary_category, period_start, period_end,
                content, key_topics, key_entities, sentiment_summary, change_and_pattern, source_event_ids,
                source_event_count, importance_aggregate, event_type_distribution,
                generated_by_model, generation_prompt, generation_reason,
                insight_key, review_state, insight_metadata,
                narrative_style, essence_prose,
                embedding_chunk_count, last_embedded_at, source_revision,
                derivation_state, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                summary["summary_id"],
                summary["summary_type"],
                summary["summary_category"],
                float(summary["period_start"]),
                float(summary["period_end"]),
                summary["content"],
                json.dumps(summary["key_topics"], ensure_ascii=False),
                json.dumps(summary["key_entities"], ensure_ascii=False),
                self._encode_optional_json(summary["sentiment_summary"]),
                self._encode_optional_json(summary.get("change_and_pattern")),
                json.dumps(summary["source_event_ids"], ensure_ascii=False),
                int(summary["source_event_count"]),
                float(summary["importance_aggregate"]),
                json.dumps(summary["event_type_distribution"], ensure_ascii=False),
                summary["generated_by_model"],
                summary["generation_prompt"],
                summary["generation_reason"],
                insight_key,
                review_state,
                insight_metadata,
                narrative_style,
                essence_prose,
                int(summary.get("embedding_chunk_count") or 0),
                (
                    float(summary["last_embedded_at"])
                    if summary.get("last_embedded_at") is not None
                    else None
                ),
                int(summary.get("source_revision") or 0),
                str(summary.get("derivation_state") or "current"),
                float(summary["created_at"]),
                float(summary["updated_at"]),
            ),
        )
        tokenized = tokenize_for_fts(build_l3_embedding_text(summary))
        await db.execute(
            "DELETE FROM l3_summaries_fts WHERE summary_id = ?",
            (summary["summary_id"],),
        )
        await db.execute(
            "INSERT INTO l3_summaries_fts(summary_id, content) VALUES (?, ?)",
            (summary["summary_id"], tokenized),
        )
        cast(_L3SummaryPersistenceHostProtocol, self)._bump_mutation_version()

    async def _replace_summary_event_links(self, summary_id: str, event_ids: list[str]) -> None:
        host = cast(_L3SummaryPersistenceHostProtocol, self)
        async with sqlite_connection_async(host.db_path) as db:
            await self._replace_summary_event_links_on_connection(db, summary_id, event_ids)
            await db.commit()

    async def _replace_summary_event_links_on_connection(
        self,
        db: aiosqlite.Connection,
        summary_id: str,
        event_ids: list[str],
    ) -> None:
        """Replace event evidence links in the caller transaction."""
        now = time.time()
        await db.execute("DELETE FROM summary_event_links WHERE summary_id = ?", (summary_id,))
        if event_ids:
            await db.executemany(
                """
                INSERT INTO summary_event_links(
                    link_id, summary_id, event_id, link_role, evidence_weight, created_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                build_summary_event_link_rows(
                    summary_id=summary_id,
                    event_ids=event_ids,
                    created_at=now,
                ),
            )

    async def _replace_summary_task_links(self, summary_id: str, task_ids: list[str]) -> None:
        host = cast(_L3SummaryPersistenceHostProtocol, self)
        async with sqlite_connection_async(host.db_path) as db:
            await self._replace_summary_task_links_on_connection(db, summary_id, task_ids)
            await db.commit()

    async def _replace_summary_task_links_on_connection(
        self,
        db: aiosqlite.Connection,
        summary_id: str,
        task_ids: list[str],
    ) -> None:
        """Replace task evidence links in the caller transaction."""
        now = time.time()
        await db.execute("DELETE FROM summary_task_links WHERE summary_id = ?", (summary_id,))
        if task_ids:
            await db.executemany(
                """
                INSERT INTO summary_task_links(
                    link_id, summary_id, task_id, link_role, created_at
                ) VALUES (?, ?, ?, ?, ?)
                """,
                build_summary_task_link_rows(
                    summary_id=summary_id,
                    task_ids=task_ids,
                    created_at=now,
                ),
            )

    def _row_to_dict(self, row: aiosqlite.Row) -> Dict[str, Any]:
        return row_to_summary_dict(row)

    def _encode_optional_json(self, value: Any) -> str | None:
        return encode_optional_json(value)

    def _decode_optional_json(self, value: Any) -> Any:
        return decode_optional_json(value)


__all__ = [
    "ForgottenSummarySourceEventError",
    "L3SummaryPersistenceMixin",
    "SummaryWriteGuardRejected",
]
