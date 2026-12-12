"""Bounded, account-specific source coverage independent of sync cursor progress."""

from __future__ import annotations

import asyncio
import hashlib
import json
from pathlib import Path
from typing import Any

from magi_plugin_sdk.runtime import SourceCoverage

from ..core.sqlite import sqlite_connection_async


async def update_windows(db: Any, connection: str, source: str, coverage: SourceCoverage) -> None:
    """Union uncertain intervals. Only verified, equally scoped windows can subtract."""
    scope = coverage.scope
    start, end = scope.start, scope.end
    if start is None or end is None:
        return
    key = [scope.query, sorted(scope.containers), sorted(scope.object_ids), sorted(coverage.fields)]
    selection = hashlib.sha256(json.dumps(key).encode()).hexdigest()
    owner = (connection, source, selection)
    where = "connection_id=? AND source_id=? AND selection=?"
    checked = coverage.checked_at
    complete = coverage.completeness == "complete" and not coverage.gaps
    rows = await db.execute_fetchall(
        f"SELECT start,end,checked_at FROM source_coverage_gaps WHERE {where} AND start<=? AND end>=?",
        (*owner, end, start),
    )
    parts = []
    for left, right, observed in rows:
        if complete and (left >= end or right <= start or observed > checked):
            continue
        await db.execute(f"DELETE FROM source_coverage_gaps WHERE {where} AND start=?", (*owner, left))
        if complete:
            if left < start:
                parts.append((left, start, observed))
            if right > end:
                parts.append((end, right, observed))
        else:
            start, end, checked = min(start, left), max(end, right), max(checked, observed)
    if not complete:
        parts.append((start, end, checked))
    for part in parts:
        await db.execute("INSERT INTO source_coverage_gaps VALUES (?,?,?,?,?,?)", (*owner, *part))


async def coverage_reports(
    path: Path, targets: dict[tuple[str, str], int], *, start: float | None = None, end: float | None = None,
) -> dict[tuple[str, str], dict[str, Any]]:
    """Read accepted summaries for current grants, without exposing selection text."""
    if not targets or not await asyncio.to_thread(path.is_file):
        return {}
    result: dict[tuple[str, str], dict[str, Any]] = {}
    async with sqlite_connection_async(path, profile="readonly") as db:
        if not await db.execute_fetchall("SELECT 1 FROM sqlite_master WHERE name='source_coverage_gaps'"):
            return {}
        rows = await db.execute_fetchall("""
            SELECT c.connection_id,c.source_id,a.revision,
                   json_extract(l.coverage_json,'$.completeness'),
                   json_extract(l.coverage_json,'$.scope.start'),json_extract(l.coverage_json,'$.scope.end'),
                   g.start,g.end
            FROM source_checkpoints c
            JOIN source_connections a USING(connection_id)
            LEFT JOIN source_coverage l USING(connection_id,source_id)
            LEFT JOIN source_coverage_gaps g ON g.connection_id=c.connection_id AND g.source_id=c.source_id
                AND (? IS NULL OR g.end>?) AND (? IS NULL OR g.start<?)
            WHERE a.disconnected=0 ORDER BY g.start
        """, (start, start, end, end))
    for connection, source, revision, latest, first, last, left, right in rows:
        owner = (connection, source)
        if targets.get(owner) != revision:
            continue
        report = result.setdefault(owner, {
            "latest": latest or "unknown", "start": first, "end": last, "gap_count": 0,
        })
        if left is not None:
            report["gap_count"] += 1
            report.setdefault("first_gap", {"start": left, "end": right})
    return result
