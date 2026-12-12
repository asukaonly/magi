"""Atomic maintenance of authorized, active source search text in SQLite."""

from __future__ import annotations

from collections import Counter
from collections.abc import Awaitable, Callable
import json
from pathlib import Path
from typing import Any

import aiosqlite
from magi_plugin_sdk.storage_models.event_search_text import get_search_text

from ...event_contracts import MemoryEvent
from ...evidence import EvidenceClass, EvidenceStatus, L1RetrievalScope
from ...hybrid_retrieval.fts_utils import tokenize_for_fts
from ...retained_governance import blocked_source_references, source_forget_ranges
from ...source_event_governance import memory_event_source_references
from .event_mapping import event_record_from_mapping

# The source owner either supplies the projection or a content-free omission reason.
Authorize = Callable[[MemoryEvent], Awaitable[dict[str, list[str]] | str]]


async def reindex_source_page(
    *,
    l1_path: Path,
    governance_path: Path,
    user_id: str,
    connection_id: str,
    authorize: Authorize,
    after_id: int,
    limit: int,
    apply: bool,
) -> dict[str, Any]:
    """Process one page under the offline worker lease. Never create a missing database."""
    if not user_id.strip() or not connection_id.strip() or not 1 <= limit <= 250 or after_id < 0:
        raise ValueError("Invalid source reindex scope or page size")
    counts: Counter[str] = Counter()
    mode = "rw" if apply else "ro"
    async with (
        aiosqlite.connect(f"{l1_path.as_uri()}?mode={mode}", uri=True) as db,
        aiosqlite.connect(f"{governance_path.as_uri()}?mode=ro", uri=True) as governance,
    ):
        db.row_factory = aiosqlite.Row
        await db.execute("BEGIN IMMEDIATE" if apply else "BEGIN")
        await governance.execute("BEGIN")
        ranges = await source_forget_ranges(governance)
        await blocked_source_references(governance, ())
        rows = list(await db.execute_fetchall(
            """SELECT * FROM fact_events WHERE user_id=? AND id>?
            AND CASE WHEN json_valid(metadata_json)
                THEN json_extract(metadata_json, '$.source_connection_id') END = ?
            ORDER BY id LIMIT ?""",
            (user_id, after_id, connection_id, limit + 1),
        ))
        for row in rows[:limit]:
            if (row["deleted_at"] is not None or row["l1_retrieval_scope"] != L1RetrievalScope.FACT_AUTHORITATIVE
                    or row["evidence_class"] != EvidenceClass.EXTERNAL_OBSERVATION
                    or row["evidence_status"] != EvidenceStatus.CLASSIFIED):
                counts["inactive"] += 1
                continue
            try:
                event = event_record_from_mapping(dict(row)).event
                references = memory_event_source_references(event)
                if (any(start <= event.timestamp <= end for start, end in ranges)
                        or await blocked_source_references(governance, references)):
                    counts["governed"] += 1
                    continue
                outcome = await authorize(event)
                if isinstance(outcome, str):
                    counts[outcome] += 1
                    continue
                if event.metadata_json is None:
                    counts["missing_snapshot"] += 1
                    continue
                event.metadata_json["projection"].update(outcome)
                metadata = json.dumps(event.metadata_json, allow_nan=False)
                content = tokenize_for_fts(get_search_text(event))
            except (ValueError, TypeError, KeyError, OverflowError, RecursionError):
                counts["invalid_snapshot"] += 1
                continue
            if not apply:
                counts["would_update"] += 1
                continue
            await db.execute("UPDATE fact_events SET metadata_json=? WHERE id=?", (metadata, row["id"]))
            await db.execute("DELETE FROM l1_events_fts WHERE event_id=?", (event.event_id,))
            await db.execute(
                "INSERT INTO l1_events_fts(event_id,content) VALUES (?,?)", (event.event_id, content),
            )
            counts["updated"] += 1
        if apply:
            await db.commit()
    return {
        "status": "applied" if apply else "preview", "scope": "active_sqlite_fts",
        "scanned": sum(counts.values()), "counts": dict(counts), "vectors": "unchanged",
        "next_after_id": rows[limit - 1]["id"] if len(rows) > limit else None,
    }
