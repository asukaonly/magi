"""SQL filters for text search and exact evidence membership."""

from __future__ import annotations

import json
from typing import Any, Iterable, Literal


def normalized_search_query(query: str | None) -> str:
    """Return the normalized query used by SQL LIKE filters."""
    return str(query or "").strip().casefold()


def escaped_like_pattern(query: str) -> str:
    """Escape wildcard characters before building a LIKE pattern."""
    escaped = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def build_like_search_clause(fields: Iterable[str], query: str | None) -> tuple[str, list[Any]]:
    """Build a safe case-insensitive LIKE clause for the supplied SQL fields."""
    normalized = normalized_search_query(query)
    field_list = [field for field in fields if field]
    if not normalized or not field_list:
        return "", []

    pattern = escaped_like_pattern(normalized)
    clauses = [
        f"LOWER(CAST(COALESCE({field}, '') AS TEXT)) LIKE ? ESCAPE '\\'"
        for field in field_list
    ]
    return f" AND ({' OR '.join(clauses)})", [pattern] * len(clauses)


def evidence_filter(
    column: Literal["evidence_events", "evidence_event_ids", "source_event_ids"],
    event_ids: list[str] | None,
) -> tuple[str, list[str]]:
    """Match exact event IDs before ordering or pagination. An empty selection matches nothing."""
    if event_ids is None:
        return "", []
    if not event_ids:
        return " AND 0", []
    return f""" AND EXISTS (
        SELECT 1 FROM json_each(
            CASE WHEN json_valid({column}) THEN {column} ELSE '[]' END
        ) AS evidence
        WHERE evidence.value IN (SELECT value FROM json_each(?))
    )""", [json.dumps(event_ids)]
