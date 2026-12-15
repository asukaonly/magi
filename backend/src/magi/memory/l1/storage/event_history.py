"""SQLite keyset and literal matching for owner history."""
from __future__ import annotations

from typing import Any

import aiosqlite

from ...event_contracts import MemoryDomain
from ...evidence import L1RetrievalScope
from ...hybrid_retrieval.fts_utils import tokenize_for_fts
from ..ports import HISTORY_SCAN_SIZE, EventHistoryBatch, EventHistoryQuery, EventHistoryRow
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
        # The index also contains derived terms. Verify each hit against the original
        # title/body in the owner reader. Literal fallback covers unsegmented short
        # words, missing index rows and titles outside the indexed source projection.
        tokenized = tokenize_for_fts(query.text)
        match = '"' + tokenized.replace('"', '""') + '"'
        clauses.append(
            "(event_id IN (SELECT event_id FROM l1_events_fts WHERE l1_events_fts MATCH ?) "
            "OR instr(lower(content), lower(?)) > 0 OR "
            f"instr(lower(COALESCE(json_extract({metadata}, '$.activity_snapshot.title'), "
            f"json_extract({metadata}, '$.title'))), lower(?)) > 0)"
        )
        args.extend((match, query.text, query.text))
    return " AND ".join(clauses), args


# Bound the reader's variable-size data separately from its row count. Always
# allow one complete original to advance the seek without truncating evidence.
_HISTORY_TEXT_BYTES = 1024 * 1024
_DOMAIN_LABELS = {int(value): value.label for value in MemoryDomain}
_SCOPE_LABELS = {int(value): value.label for value in L1RetrievalScope}


async def projected_history_batch(
    db_path: str, sql: str, args: tuple[Any, ...],
) -> EventHistoryBatch:
    """Decode only ranking, ownership and governance fields for a bounded page."""
    rows: list[EventHistoryRow] = []
    size = 0
    async with event_connection(db_path, profile="readonly") as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(sql, args) as cursor:
            async for raw in cursor:
                if len(rows) == HISTORY_SCAN_SIZE:
                    return EventHistoryBatch(rows, more=True)
                values = dict(raw)
                metadata = values["metadata_json"]
                size += len(values["content"].encode()) + len((metadata or "").encode())
                if rows and size > _HISTORY_TEXT_BYTES:
                    return EventHistoryBatch(rows, more=True)
                values["metadata_json"] = decode_event_metadata(metadata)
                values["memory_domain"] = _DOMAIN_LABELS[values["memory_domain"]]
                values["l1_retrieval_scope"] = _SCOPE_LABELS[values["l1_retrieval_scope"]]
                values["embedding_chunk_count"] = values["embedding_chunk_count"] or 0
                rows.append(EventHistoryRow(**values))
    return EventHistoryBatch(rows, more=False)
