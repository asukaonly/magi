"""SQLite keyset and literal matching for owner history."""
from __future__ import annotations

from collections.abc import Callable
import sqlite3
from typing import Any, Protocol, TypeVar, cast

from pydantic import ConfigDict, TypeAdapter

from ...event_contracts import MemoryDomain
from ...evidence import L1RetrievalScope
from ..ports import HISTORY_SCAN_SIZE, EventHistoryQuery, EventHistoryRow
from .connection import event_connection
from .event_mapping import decode_event_metadata


def history_filter(query: EventHistoryQuery) -> tuple[str, list[Any]]:
    clauses = [
        "deleted_at IS NULL", "user_id = ?", "id <= ?", "l1_retrieval_scope != ?",
        "memory_domain NOT IN (?, ?)",
    ]
    args: list[Any] = [
        query.user_id, query.watermark, int(L1RetrievalScope.AUDIT_ONLY),
        int(MemoryDomain.RUNTIME_TELEMETRY), int(MemoryDomain.SYSTEM_CONTROL),
    ]
    # SQLite can drive the range scan from the fixed timestamp instead of
    # the compound seek key, revisiting every prior page. Drop only a bound
    # implied by the seek. A seek at the exclusive end still needs that end.
    start, end = query.start, query.end
    if query.seek is not None:
        if query.direction == "before" and end is not None and query.seek[0] < end:
            end = None
        if query.direction == "after" and start is not None and query.seek[0] >= start:
            start = None
    if start is not None:
        clauses.append("timestamp >= ?")
        args.append(start)
    if end is not None:
        clauses.append("timestamp < ?")
        args.append(end)
    if query.seek is not None:
        op = "<" if query.direction == "before" else ">"
        clauses.append(f"(timestamp, event_id) {op} (?, ?)")
        args.extend(query.seek)
    if query.source_type is not None:
        clauses.append("source = ?")
        args.append(query.source_type)
    metadata = "CASE WHEN json_valid(metadata_json) THEN metadata_json END"
    if query.source_connection_id is not None:
        clauses.append(f"json_extract({metadata}, '$.source_connection_id') = ?")
        args.append(query.source_connection_id)
    if query.text:
        # Keep the occurrence index as the driver. Token search is a separate
        # ranking path and cannot prove a Unicode substring match.
        # A JSON title key needs its quoted name or a Unicode escape. Skip
        # parsing title-free metadata, but always verify the actual key path.
        match = r"""
            instr(magi_casefold(content), ?) > 0 OR
            CASE WHEN (instr(metadata_json, '"title"') OR instr(metadata_json, '\u'))
                      AND json_valid(metadata_json)
                 THEN instr(magi_casefold(COALESCE(
                     NULLIF(json_extract(metadata_json, '$.activity_snapshot.title'), ''),
                     json_extract(metadata_json, '$.title')
                 )), ?) > 0
                 ELSE 0 END
        """
        folded = query.text.casefold()
        args.extend((folded, folded))
        if query.source_label_facets:
            # Probe only indexed facets of this event, never arbitrary plugin payloads.
            names = ", ".join("?" for _ in query.source_label_facets)
            match += f"""
                OR EXISTS (
                    SELECT 1 FROM l1_source_facets sf
                    WHERE sf.event_id = fact_events.event_id AND sf.source = fact_events.source
                      AND sf.facet_name IN ({names})
                      AND instr(magi_casefold(sf.text_value), ?) > 0
                )
                OR instr(magi_casefold(json_extract({metadata}, '$.media_object.location')), ?) > 0
            """
            args.extend((*query.source_label_facets, folded, folded))
        clauses.append(f"({match})")
    return " AND ".join(clauses), args


# Bound the reader's variable-size data separately from its row count. Always
# allow one complete original to advance the seek without truncating evidence.
_HISTORY_TEXT_BYTES = 1024 * 1024
_DOMAIN_LABELS = {int(value): value.label for value in MemoryDomain}
_SCOPE_LABELS = {int(value): value.label for value in L1RetrievalScope}

# Derive both the SQL projection and conversion positions from the same
# contract. Avoid constructing a name-to-value mapping for every original.
_FIELDS = ", ".join(EventHistoryRow._fields)
HISTORY_COLUMNS = _FIELDS + ", 0 AS visible_single"
# history_filter already checks the parent. Verify the expected child in
# the same statement, without a second join back to the visible fact.
LOCAL_HISTORY_COLUMNS = _FIELDS + """,
    CASE WHEN embedding_chunk_count = 1 THEN EXISTS (
        SELECT 1 FROM l1_event_chunks c
        WHERE c.chunk_id = fact_events.event_id || '::chunk-0'
          AND c.event_id = fact_events.event_id AND c.chunk_index = 0
    ) ELSE 0 END AS visible_single"""
_HISTORY_ROW = TypeAdapter(EventHistoryRow, config=ConfigDict(strict=True, allow_inf_nan=False))
_CONTENT = EventHistoryRow._fields.index("content")
_METADATA = EventHistoryRow._fields.index("metadata_json")
_DOMAIN = EventHistoryRow._fields.index("memory_domain")
_SCOPE = EventHistoryRow._fields.index("l1_retrieval_scope")
_CHUNKS = EventHistoryRow._fields.index("embedding_chunk_count")
_Row = TypeVar("_Row")


class _PageFull(Exception):
    """The next row belongs to the following keyset page."""


class _ProjectionCursor(Protocol):
    """SQLite accepts any row factory callable. aiosqlite types only classes."""

    row_factory: Callable[[sqlite3.Cursor, tuple[Any, ...]], object]


async def projected_history_batch(
    db_path: str, sql: str, args: tuple[Any, ...], *, casefold: bool,
    project: Callable[[EventHistoryRow, int, bool], _Row],
) -> tuple[list[_Row], bool]:
    """Decode only ranking, ownership and governance fields for a bounded page."""
    rows: list[_Row] = []
    size = 0

    def capture(_: sqlite3.Cursor, raw: tuple[Any, ...]) -> None:
        nonlocal size
        if len(rows) == HISTORY_SCAN_SIZE:
            raise _PageFull
        metadata = raw[_METADATA]
        payload = len(raw[_CONTENT].encode()) + len((metadata or "").encode())
        size += payload
        if rows and size > _HISTORY_TEXT_BYTES:
            raise _PageFull
        values = list(raw)
        single = values.pop() == 1
        values[_METADATA] = {} if metadata == "{}" else decode_event_metadata(metadata)
        values[_DOMAIN] = _DOMAIN_LABELS[raw[_DOMAIN]]
        values[_SCOPE] = _SCOPE_LABELS[raw[_SCOPE]]
        values[_CHUNKS] = raw[_CHUNKS] or 0
        rows.append(project(_HISTORY_ROW.validate_python(values), payload, single))

    async with event_connection(db_path, profile="readonly", casefold=casefold) as db:
        async with db.execute(sql, args) as cursor:
            # Apply both limits on the SQLite worker before another original
            # is materialized. Only this cursor may carry this page's state.
            cast(_ProjectionCursor, cursor).row_factory = capture
            try:
                await cursor.fetchall()
            except _PageFull:
                return rows, True
    return rows, False
