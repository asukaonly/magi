"""Full L2 source references required for external vector processing."""

from __future__ import annotations

import json
from collections import defaultdict

from ...core.sqlite import sqlite_connection_async


async def entity_evidence(db_path: str, entity_ids: list[str]) -> dict[str, list[str]]:
    """Include evidence for aliases as well as canonical names."""
    result: dict[str, list[str]] = defaultdict(list)
    unresolved: set[str] = set()
    async with sqlite_connection_async(db_path) as db:
        async with db.execute(
            """
            WITH selected AS (SELECT value AS entity_id FROM json_each(?)),
            rendered AS (
                SELECT entity_id, 'canonical' AS kind, canonical_name AS name
                FROM entity_catalog JOIN selected USING (entity_id)
                UNION ALL
                SELECT entity_id, 'alias' AS kind, alias_text AS name
                FROM entity_aliases JOIN selected USING (entity_id)
            )
            SELECT rendered.entity_id, evidence.event_id
            FROM rendered LEFT JOIN entity_name_evidence evidence
                ON evidence.entity_id = rendered.entity_id AND evidence.name_kind = rendered.kind
               AND evidence.display_name = rendered.name
            """,
            (json.dumps(entity_ids),),
        ) as cursor:
            async for entity_id, event_id in cursor:
                if event_id is None:
                    unresolved.add(str(entity_id))
                else:
                    result[str(entity_id)].append(str(event_id))
    return {key: ids for key, ids in result.items() if key not in unresolved}


async def edge_evidence(db_path: str, edge_ids: list[str]) -> dict[str, list[str]]:
    """Resolve the full ledger, visible evidence and both entity names in one read."""
    support: dict[str, set[str]] = defaultdict(set)
    names: dict[str, set[str]] = defaultdict(set)
    counts: dict[str, int] = {}
    unresolved: set[str] = set()
    async with sqlite_connection_async(db_path) as db:
        async with db.execute(
            """
            WITH selected AS (
                SELECT triple_id, claim_fingerprint, evidence_event_ids,
                       observation_count, subject_id, object_id
                FROM knowledge_graph
                WHERE triple_id IN (SELECT value FROM json_each(?)) AND status = 'active'
            )
            SELECT triple_id, observation_count, ledger.event_id, 0
            FROM selected
            JOIN memory_claim_evidence_events ledger USING (claim_fingerprint)
            WHERE ledger.target_kind = 'edge' AND ledger.support_withdrawn_at IS NULL
            UNION ALL
            SELECT triple_id, observation_count, evidence.value, 0
            FROM selected JOIN json_each(selected.evidence_event_ids) evidence
            WHERE evidence.type = 'text'
            UNION ALL
            SELECT triple_id, observation_count, names.event_id, 1
            FROM selected JOIN entity_catalog catalog ON catalog.entity_id IN (subject_id, object_id)
            LEFT JOIN entity_name_evidence names
                ON names.entity_id = catalog.entity_id AND names.name_kind = 'canonical'
               AND names.display_name = catalog.canonical_name
            """,
            (json.dumps(edge_ids),),
        ) as cursor:
            async for triple_id, observations, event_id, is_name in cursor:
                key = str(triple_id)
                if event_id is None:
                    unresolved.add(key)
                    continue
                counts[key] = int(observations or 0)
                (names if is_name else support)[key].add(str(event_id))
    return {
        key: list(ids | names[key]) for key, ids in support.items()
        if key not in unresolved and len(ids) >= counts[key]
    }
