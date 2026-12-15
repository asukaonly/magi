"""SQLite aggregate reads that never materialize full event bodies or metadata."""
from __future__ import annotations

import aiosqlite

from ...evidence import L1RetrievalScope
from ..overview_contracts import EventOverview, EventOverviewCount, EventOverviewPreview, EventOverviewQuery
from ..ports import EventHistoryQuery
from .connection import event_connection
from .event_history import history_filter


async def read_event_overview(db_path: str, query: EventOverviewQuery) -> EventOverview:
    if not query.retrieval_scopes:
        return EventOverview()
    bucket = "CASE " + " ".join(
        f"WHEN timestamp < ? THEN {index}" for index in range(len(query.boundaries) - 1)
    ) + " END"
    scopes = [int(L1RetrievalScope.from_value(value)) for value in query.retrieval_scopes]
    start, end = query.boundaries[0], query.boundaries[-1]
    if query.owner_id is not None and query.watermark is not None:
        index = "idx_fact_events_owner_history"
        where, params = history_filter(EventHistoryQuery(query.owner_id, query.watermark, start=start, end=end))
        # Mirror PersonalHistory's local owner check before counting any row.
        where += """ AND CASE
            WHEN metadata_json IS NULL THEN 1
            WHEN NOT json_valid(metadata_json) THEN 0
            WHEN json_type(metadata_json) != 'object' THEN 0
            WHEN json_type(metadata_json, '$.memory_owner_user_id') IS NULL THEN 1
            ELSE json_extract(metadata_json, '$.memory_owner_user_id') = ? END"""
        params.append(query.owner_id)
    else:
        index = "idx_fact_events_timestamp"
        where = "deleted_at IS NULL AND timestamp >= ? AND timestamp < ?"
        params = [start, end]
    where += f" AND l1_retrieval_scope IN ({','.join('?' for _ in scopes)})"
    args = [*query.boundaries[1:], *params, *scopes]
    for group in query.term_groups:
        if group:
            where += " AND (" + " OR ".join("instr(magi_casefold(content || ' ' || source), ?) > 0" for _ in group) + ")"
            args.extend(term.casefold() for term in group)
    # The retrieval-scope index places user_id before timestamp. With no user
    # predicate it scans all years of history again for every calendar window.
    scoped = (
        f"SELECT event_id, timestamp, source, importance_score, {bucket} AS bucket "
        f"FROM fact_events INDEXED BY {index} WHERE {where}"
    )
    async with event_connection(db_path, profile="readonly") as db:
        db.row_factory = aiosqlite.Row
        if query.term_groups:
            await db.create_function("magi_casefold", 1, str.casefold, deterministic=True)
        await db.execute("BEGIN")
        async with db.execute(
            f"WITH scoped AS ({scoped}) SELECT bucket, source, COUNT(*) AS count FROM scoped GROUP BY bucket, source",
            args,
        ) as cursor:
            counts = [EventOverviewCount(**dict(row)) for row in await cursor.fetchall()]
        # Take one representative from each source before returning to the same
        # source. Only the bounded winners need body and JSON extraction.
        sql = f"""WITH scoped AS ({scoped}), per_source AS (
            SELECT *, ROW_NUMBER() OVER (
                PARTITION BY bucket, source ORDER BY importance_score DESC, timestamp DESC, event_id
            ) AS source_rank FROM scoped
        ), ranked AS (
            SELECT *, ROW_NUMBER() OVER (
                PARTITION BY bucket ORDER BY source_rank, importance_score DESC, timestamp DESC, event_id
            ) AS rank FROM per_source
        ) SELECT r.bucket, r.event_id, r.timestamp, r.source, r.importance_score,
            SUBSTR(COALESCE(json_extract(e.metadata_json, '$.activity_snapshot.title'), ''), 1, 160) AS title,
            SUBSTR(COALESCE(json_extract(e.metadata_json, '$.activity_snapshot.summary'), e.content, ''), 1, 400) AS summary
        FROM ranked r JOIN fact_events e ON e.event_id = r.event_id
        WHERE r.rank <= ? ORDER BY r.bucket, r.rank"""
        async with db.execute(sql, [*args, query.previews_per_bucket]) as cursor:
            previews = [EventOverviewPreview(**dict(row)) for row in await cursor.fetchall()]
    return EventOverview(counts=counts, previews=previews)
