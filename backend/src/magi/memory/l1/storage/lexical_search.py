"""FTS5 and BM25 helpers for the canonical L1 event store."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Any, List, Tuple, cast

import aiosqlite

from .connection import event_connection
from ....utils.diagnostic_logging import full_content_logging_enabled
from .event_mapping import event_record_from_mapping
from ..retrieval.search_text import get_search_text
from ...event_retrieval import EventSearchScope
from ..ports import EventHistoryQuery
from .event_history import history_filter
from .event_queries import SqliteEventQueries
from ...hybrid_retrieval.fts_utils import (
    build_exact_fts_query,
    build_or_fts_query,
    build_stemmed_fts_query,
    escape_fts_query,
    tokenize_for_fts,
)

FACT_EVENTS_TABLE = "fact_events"

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class _Bm25SearchOptions:
    limit: int
    strict: bool
    scope: EventSearchScope | EventHistoryQuery


@dataclass(frozen=True)
class _Bm25PhaseResult:
    phase: str
    rows: list[tuple[Any, Any]]
    stemmed: str = ""


class SqliteEventLexicalSearch:
    """FTS5 indexing and BM25 search storage."""

    _db_path: str

    async def bm25_search(
        self,
        query: str,
        *,
        limit: int = 20,
        user_id: str | None = None,
        start_time: float | None = None,
        end_time: float | None = None,
        strict: bool = False,
        l1_retrieval_scopes: list[str] | None = None,
    ) -> List[Tuple[str, float]]:
        """Search L1 events via FTS5 BM25 ranking.

        Returns a list of (event_id, bm25_score) tuples ordered by relevance.
        Lower bm25 scores indicate higher relevance in SQLite FTS5.

        When *user_id* is provided the results are scoped to events owned by
        that user via a JOIN with the fact_events table.

        When *strict* is True the search uses exact token matching first
        (no prefix stemming) and skips the OR / relaxed fallback phases.
        This avoids noise from short prefix stems such as ``crow*`` matching
        unrelated words like *crowd* or *crowded*.
        """
        return await self.bm25_in_scope(
            query, limit=limit, strict=strict, scope=EventSearchScope(
                session_id=None, user_id=user_id, event_types=None, source_filters=None,
                domain_filters=None, exclude_domain=None, time_start=start_time, time_end=end_time,
                l1_retrieval_scopes=l1_retrieval_scopes,
            ),
        )

    async def bm25_in_scope(
        self, query: str, *, limit: int, strict: bool, scope: EventSearchScope | EventHistoryQuery,
    ) -> list[tuple[str, float]]:
        """Run every FTS phase under the same visibility and date constraints."""
        escaped = self._prepare_bm25_query(query)
        if not escaped or limit <= 0:
            return []
        options = _Bm25SearchOptions(limit, strict, scope)
        user_id = scope.user_id if isinstance(scope, EventHistoryQuery) else scope["user_id"]
        async with event_connection(self._db_path, profile="hot_write") as db:
            result = await self._run_bm25_search_phases(
                db,
                query=query,
                escaped=escaped,
                options=options,
            )
            self._log_bm25_result(result, escaped=escaped, user_id=user_id)
            return self._format_bm25_rows(result.rows)

    @staticmethod
    def _prepare_bm25_query(query: str) -> str:
        tokenized = tokenize_for_fts(query)
        if not tokenized:
            return ""
        return cast(str, escape_fts_query(tokenized))

    async def _run_bm25_search_phases(
        self,
        db: aiosqlite.Connection,
        *,
        query: str,
        escaped: str,
        options: _Bm25SearchOptions,
    ) -> _Bm25PhaseResult:
        required = await self._run_required_bm25_phases(
            db,
            escaped=escaped,
            options=options,
        )
        if required.rows or options.strict:
            return required
        relaxed = await self._run_relaxed_bm25_phases(
            db,
            query=query,
            escaped=escaped,
            options=options,
        )
        if relaxed.rows:
            return _Bm25PhaseResult(relaxed.phase, relaxed.rows, stemmed=required.stemmed)
        return required

    async def _run_required_bm25_phases(
        self,
        db: aiosqlite.Connection,
        *,
        escaped: str,
        options: _Bm25SearchOptions,
    ) -> _Bm25PhaseResult:
        if options.strict:
            exact = build_exact_fts_query(escaped)
            rows = await self._run_bm25_query_with_options(db, exact, options=options)
            if rows:
                return _Bm25PhaseResult("exact_and", rows)

        stemmed = build_stemmed_fts_query(escaped) or ""
        if stemmed:
            rows = await self._run_bm25_query_with_options(db, stemmed, options=options)
            if rows:
                return _Bm25PhaseResult("stemmed_and", rows, stemmed=stemmed)

        rows = await self._run_bm25_query_with_options(db, escaped, options=options)
        if rows:
            return _Bm25PhaseResult("original_and", rows, stemmed=stemmed)
        return _Bm25PhaseResult("none", [], stemmed=stemmed)

    async def _run_relaxed_bm25_phases(
        self,
        db: aiosqlite.Connection,
        *,
        query: str,
        escaped: str,
        options: _Bm25SearchOptions,
    ) -> _Bm25PhaseResult:
        for fallback_query in self._build_relaxed_fts_queries(query):
            rows = await self._run_bm25_query_with_options(db, fallback_query, options=options)
            if rows:
                return _Bm25PhaseResult("relaxed_phrase", rows)

        or_query = build_or_fts_query(escaped)
        if or_query and or_query != escaped:
            rows = await self._run_bm25_query_with_options(db, or_query, options=options)
            if rows:
                return _Bm25PhaseResult("or_fallback", rows)
        return _Bm25PhaseResult("none", [])

    async def _run_bm25_query_with_options(
        self,
        db: aiosqlite.Connection,
        match_query: str,
        *,
        options: _Bm25SearchOptions,
    ) -> list[tuple[Any, Any]]:
        if not match_query:
            return []
        scope = options.scope
        if isinstance(scope, EventHistoryQuery):
            where, values = history_filter(scope)
            args: list[Any] = [match_query, *values]
            constraint = " AND " + where
        else:
            clause = SqliteEventQueries._apply_search_filters(
                " AND deleted_at IS NULL", [match_query], **scope,
            )
            if clause is None:
                return []
            constraint, args = clause
        # Resolve only the matched events. Scope predicates must apply before
        # the phase decides whether to stop or try a more relaxed expression.
        sql = (
            "SELECT fts.event_id, bm25(l1_events_fts) AS score FROM l1_events_fts fts "
            "WHERE l1_events_fts MATCH ? AND EXISTS (SELECT 1 FROM fact_events "
            f"WHERE fact_events.event_id = fts.event_id{constraint}) "
            "ORDER BY score, fts.event_id LIMIT ?"
        )
        async with db.execute(sql, (*args, options.limit)) as cursor:
            return cast(list[tuple[Any, Any]], await cursor.fetchall())

    @staticmethod
    def _format_bm25_rows(rows: list[tuple[Any, Any]]) -> List[Tuple[str, float]]:
        return [(str(row[0]), float(row[1])) for row in rows]

    @staticmethod
    def _log_bm25_result(
        result: _Bm25PhaseResult,
        *,
        escaped: str,
        user_id: str | None,
    ) -> None:
        escaped_log = (
            escaped
            if full_content_logging_enabled()
            else f"[content omitted; {len(escaped)} chars]"
        )
        stemmed_log = (
            result.stemmed
            if full_content_logging_enabled()
            else f"[content omitted; {len(result.stemmed)} chars]"
        )
        logger.info(
            "BM25 search completed | phase=%s escaped=%r stemmed=%r " "result_count=%d user_id=%s",
            result.phase,
            escaped_log,
            stemmed_log,
            len(result.rows),
            user_id,
        )

    def _build_relaxed_fts_queries(self, query: str) -> list[str]:
        """Build fallback FTS queries for punctuation-heavy comparison prompts."""
        relaxed_queries: list[str] = []
        phrase_queries: list[str] = []
        for match in re.finditer(r"""["']([^"']{3,})["']""", str(query or "")):
            escaped_phrase = escape_fts_query(tokenize_for_fts(match.group(1)))
            if escaped_phrase:
                phrase_queries.append(f'"{escaped_phrase}"')
        if phrase_queries:
            deduped = list(dict.fromkeys(phrase_queries))
            relaxed_queries.append(" OR ".join(deduped))
        return relaxed_queries

    async def backfill_fts(self, *, batch_size: int = 500) -> int:
        """Backfill the FTS5 index from existing fact_events rows.

        Returns the number of rows indexed.
        """
        indexed = 0
        async with event_connection(self._db_path, profile="hot_write") as db:
            await db.execute("BEGIN IMMEDIATE")
            db.row_factory = aiosqlite.Row
            async with db.execute(f"""
                SELECT * FROM {FACT_EVENTS_TABLE}
                WHERE deleted_at IS NULL
                AND event_id NOT IN (SELECT event_id FROM l1_events_fts)
                """) as cursor:
                batch: list[tuple[str, str]] = []
                async for row in cursor:
                    event = event_record_from_mapping(dict(row)).event
                    batch.append((event.event_id, tokenize_for_fts(get_search_text(event))))
                    if len(batch) >= batch_size:
                        await db.executemany(
                            "INSERT INTO l1_events_fts(event_id, content) VALUES (?, ?)",
                            batch,
                        )
                        indexed += len(batch)
                        batch.clear()
                if batch:
                    await db.executemany(
                        "INSERT INTO l1_events_fts(event_id, content) VALUES (?, ?)",
                        batch,
                    )
                    indexed += len(batch)
            await db.commit()
        return indexed
