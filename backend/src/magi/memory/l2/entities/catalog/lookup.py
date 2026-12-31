"""Read current names and categories for opaque catalog references."""

from __future__ import annotations

import json
from collections.abc import Iterable

from magi.core.sqlite_reads import fetch_sqlite_rows


async def get_entity_labels(db_path: str, entity_ids: Iterable[str]) -> dict[str, tuple[str, str]]:
    """Keep the requested reference while following merges to the current catalog row."""
    ids = list(dict.fromkeys(entity_ids))
    if not ids:
        return {}
    rows = await fetch_sqlite_rows(
        db_path,
        """SELECT requested.value, catalog.canonical_name, catalog.entity_type
           FROM json_each(?) AS requested
           LEFT JOIN entity_identity_redirects AS redirects ON redirects.source_entity_id = requested.value
           JOIN entity_catalog AS catalog ON catalog.entity_id = COALESCE(redirects.target_entity_id, requested.value)
           WHERE TRIM(catalog.canonical_name) != ''""",
        (json.dumps(ids),),
    )
    return {key: (name, category) for key, name, category in rows}


async def get_canonical_names(db_path: str, entity_ids: Iterable[str]) -> dict[str, str]:
    """Return only names that resolve through the catalog."""
    labels = await get_entity_labels(db_path, entity_ids)
    return {key: name for key, (name, _) in labels.items()}
