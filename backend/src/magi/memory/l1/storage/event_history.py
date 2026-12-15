"""SQLite keyset and literal matching for owner history."""
from __future__ import annotations

from typing import Any

from ...event_contracts import MemoryDomain
from ...evidence import L1RetrievalScope
from ...hybrid_retrieval.fts_utils import tokenize_for_fts
from ..ports import EventHistoryQuery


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
