"""SQLite keyset and literal matching for owner history."""
from __future__ import annotations

from typing import Any

from pydantic import ConfigDict, TypeAdapter

from ...event_contracts import MemoryDomain
from ...evidence import L1RetrievalScope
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
        # Keep the occurrence index as the driver. Token search is a separate
        # ranking path and cannot prove a Unicode substring match.
        # A JSON title key needs its quoted name or a Unicode escape. Skip
        # parsing title-free metadata, but always verify the actual key path.
        clauses.append(r"""(
            instr(magi_casefold(content), ?) > 0 OR
            CASE WHEN (instr(metadata_json, '"title"') OR instr(metadata_json, '\u'))
                      AND json_valid(metadata_json)
                 THEN instr(magi_casefold(COALESCE(
                     NULLIF(json_extract(metadata_json, '$.activity_snapshot.title'), ''),
                     json_extract(metadata_json, '$.title')
                 )), ?) > 0
                 ELSE 0 END
        )""")
        folded = query.text.casefold()
        args.extend((folded, folded))
    return " AND ".join(clauses), args


# Bound the reader's variable-size data separately from its row count. Always
# allow one complete original to advance the seek without truncating evidence.
_HISTORY_TEXT_BYTES = 1024 * 1024
_DOMAIN_LABELS = {int(value): value.label for value in MemoryDomain}
_SCOPE_LABELS = {int(value): value.label for value in L1RetrievalScope}

# Derive both the SQL projection and conversion positions from the same
# contract. Avoid constructing a name-to-value mapping for every original.
HISTORY_COLUMNS = ", ".join(EventHistoryRow._fields)
_HISTORY_ROW = TypeAdapter(EventHistoryRow, config=ConfigDict(strict=True, allow_inf_nan=False))
_CONTENT = EventHistoryRow._fields.index("content")
_METADATA = EventHistoryRow._fields.index("metadata_json")
_DOMAIN = EventHistoryRow._fields.index("memory_domain")
_SCOPE = EventHistoryRow._fields.index("l1_retrieval_scope")
_CHUNKS = EventHistoryRow._fields.index("embedding_chunk_count")


async def projected_history_batch(
    db_path: str, sql: str, args: tuple[Any, ...], *, casefold: bool,
) -> EventHistoryBatch:
    """Decode only ranking, ownership and governance fields for a bounded page."""
    rows: list[EventHistoryRow] = []
    size = 0
    async with event_connection(db_path, profile="readonly", casefold=casefold) as db:
        async with db.execute(sql, args) as cursor:
            async for raw in cursor:
                if len(rows) == HISTORY_SCAN_SIZE:
                    return EventHistoryBatch(rows, more=True)
                metadata = raw[_METADATA]
                size += len(raw[_CONTENT].encode()) + len((metadata or "").encode())
                if rows and size > _HISTORY_TEXT_BYTES:
                    return EventHistoryBatch(rows, more=True)
                values = list(raw)
                values[_METADATA] = decode_event_metadata(metadata)
                values[_DOMAIN] = _DOMAIN_LABELS[raw[_DOMAIN]]
                values[_SCOPE] = _SCOPE_LABELS[raw[_SCOPE]]
                values[_CHUNKS] = raw[_CHUNKS] or 0
                # Validate once while constructing the typed row, including for in-process readers.
                rows.append(_HISTORY_ROW.validate_python(values))
    return EventHistoryBatch(rows, more=False)
