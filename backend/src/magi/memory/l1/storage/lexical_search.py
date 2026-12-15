"""FTS5 and BM25 helpers for the canonical L1 event store."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, replace
from typing import Any, List, Tuple, cast

import aiosqlite

from .connection import event_connection
from ....utils.diagnostic_logging import full_content_logging_enabled
from .event_mapping import event_record_from_mapping
from ..retrieval.search_text import get_search_text
from ...event_retrieval import EventSearchScope
from ..ports import EventHistoryQuery, EventLexicalPage, EventLexicalQuery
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
    offset: int = 0
    phase: int = 0


@dataclass(frozen=True)
class _Bm25PhaseResult:
    phase: str
    rows: list[tuple[Any, Any]]
    stemmed: str = ""
    index: int = 0
    next_phase: int | None = None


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
        result = await self._search(
            query, limit=limit, strict=strict, scope=EventSearchScope(
                session_id=None, user_id=user_id, event_types=None, source_filters=None,
                domain_filters=None, exclude_domain=None, time_start=start_time, time_end=end_time,
                l1_retrieval_scopes=l1_retrieval_scopes,
            ),
        )

        return self._format_bm25_rows(result.rows)

    async def bm25_in_scope(self, query: EventLexicalQuery) -> EventLexicalPage:
        scope = query.history if query.history is not None else query.scope
        if scope is None:
            raise ValueError("Missing lexical scope")
        result = await self._search(
            query.text, limit=query.limit, offset=query.offset, strict=query.strict, scope=scope, phase=query.phase,
        )
        return EventLexicalPage(self._format_bm25_rows(result.rows), result.index, result.next_phase)

    async def _search(
        self, query: str, *, limit: int, strict: bool, scope: EventSearchScope | EventHistoryQuery,
        offset: int = 0, phase: int = 0,
    ) -> _Bm25PhaseResult:
        """Run every FTS phase under the same visibility and date constraints."""
        escaped = self._prepare_bm25_query(query)
        if not escaped or limit <= 0:
            return _Bm25PhaseResult("none", [], index=phase)
        options = _Bm25SearchOptions(limit, strict, scope, offset, phase)
        user_id = scope.user_id if isinstance(scope, EventHistoryQuery) else scope["user_id"]
        casefold = isinstance(scope, EventHistoryQuery) and bool(scope.text)
        async with event_connection(self._db_path, profile="readonly", casefold=casefold) as db:
            await db.execute("BEGIN")
            result = await self._run_bm25_search_phases(
                db,
                query=query,
                escaped=escaped,
                options=options,
            )
            self._log_bm25_result(result, escaped=escaped, user_id=user_id)
            return result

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
        stemmed = build_stemmed_fts_query(escaped) or ""
        phases: list[tuple[str, str]] = []
        if options.strict:
            phases.append(("exact_and", build_exact_fts_query(escaped)))
        if stemmed:
            phases.append(("stemmed_and", stemmed))
        phases.append(("original_and", escaped))
        if not options.strict:
            phases.extend(("relaxed_phrase", phrase) for phrase in self._build_relaxed_fts_queries(query))
            or_query = build_or_fts_query(escaped)
            if or_query and or_query != escaped:
                phases.append(("or_fallback", or_query))

        for index in range(options.phase, len(phases)):
            phase, expression = phases[index]
            rows = await self._run_bm25_query_with_options(db, expression, options=options)
            # An exhausted page must not relax to a different expression.
            if rows or (options.offset and await self._run_bm25_query_with_options(
                db, expression, options=replace(options, limit=1, offset=0),
            )):
                following = index + 1 if index + 1 < len(phases) else None
                return _Bm25PhaseResult(phase, rows, stemmed=stemmed, index=index, next_phase=following)
        return _Bm25PhaseResult("none", [], stemmed=stemmed, index=options.phase)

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
            "ORDER BY score, fts.event_id LIMIT ? OFFSET ?"
        )
        async with db.execute(sql, (*args, options.limit, options.offset)) as cursor:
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
