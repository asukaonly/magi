"""Remove source journal copies after exact event replay barriers have committed."""

from __future__ import annotations

import json
from collections import defaultdict
from typing import Any

from ..core.sqlite import sqlite_connection_async
from ..memory.source_event_governance import source_revision_identity
from .source_store import SourceStore, source_object_identity


async def source_evidence_revisions(store: SourceStore, event_ids: list[str]) -> list[tuple[str, str, str]]:
    """Resolve withdrawn event IDs without exposing raw object names to memory."""
    await store.initialize()
    async with sqlite_connection_async(store.db_path) as db:
        rows = await db.execute_fetchall(
            """
            SELECT json_extract(receipt_json, '$.event_id'), connection_id, source_id, object_id, version
            FROM source_versions
            WHERE json_extract(receipt_json, '$.event_id') IN (
                SELECT CAST(value AS TEXT) FROM json_each(?)
            )
            """,
            (json.dumps(event_ids),),
        )
    return [
        (event_id, source_object_identity(connection_id, source_id, object_id), version)
        for event_id, connection_id, source_id, object_id, version in rows
    ]


async def forget_source_evidence(
    store: SourceStore, event_ids: list[str], revision_keys: set[str],
) -> None:
    """Discard only the receipts owned by these events, including pending payloads."""
    if not event_ids:
        return
    await store.initialize()
    async with sqlite_connection_async(store.db_path) as db:
        await db.execute("BEGIN IMMEDIATE")
        rows = await db.execute_fetchall(
            """
            SELECT connection_id, source_id, object_id, version, evidence_id
            FROM source_versions
            WHERE json_extract(receipt_json, '$.event_id') IN (
                SELECT CAST(value AS TEXT) FROM json_each(?)
            )
            """,
            (json.dumps(event_ids),),
        )
        if revision_keys:
            # The L1 write can finish before the receipt reaches this database.
            # Include only pending revisions bound to those exact L1 records.
            pending = await db.execute_fetchall(
                """
                SELECT connection_id, source_id, object_id, version, evidence_id
                FROM source_versions
                WHERE json_extract(receipt_json, '$.event_id') IS NULL
                  AND receipt_json IS NULL AND accepted = 0 AND operation = 'upsert'
                """
            )
            rows = [
                *rows, *(row for row in pending
                         if source_revision_identity(source_object_identity(*row[:3]), row[3]) in revision_keys),
            ]
        revisions: dict[tuple[str, str], set[tuple[str, str]]] = defaultdict(set)
        for connection_id, source_id, object_id, version, evidence_id in rows:
            key = (connection_id, source_id, object_id, version)
            revisions[(connection_id, source_id)].add((object_id, version))
            await store._revoke_owned_resources(db, key)
            await db.execute(
                "DELETE FROM source_resources WHERE connection_id = ? AND resource_id = ? AND is_evidence = 1",
                (connection_id, evidence_id),
            )
            # A different version may already be current for this object.
            for table in ("source_objects", "source_versions"):
                await db.execute(
                    f"DELETE FROM {table} WHERE connection_id = ? AND source_id = ? AND object_id = ? AND version = ?",
                    key,
                )
        released = []
        for connection, removed in revisions.items():
            if store.on_object_release is not None:
                sources = await db.execute_fetchall(
                    "SELECT source_type FROM source_checkpoints WHERE connection_id=? AND source_id=?", connection,
                )
                if sources:
                    released.extend((connection[0], sources[0][0], connection[1], *ref) for ref in removed)
            await _remove_pending_copies(db, connection, removed)
            await _remove_coverage_identifiers(db, connection, removed)
        await db.commit()
    if store.on_object_release is not None:
        for args in released:
            await store.on_object_release(*args)


async def _remove_pending_copies(
    db: Any, connection: tuple[str, str], removed: set[tuple[str, str]],
) -> None:
    rows = await db.execute_fetchall(
        "SELECT batch_id, body FROM source_batches WHERE connection_id = ? AND source_id = ?", connection,
    )
    for batch_id, encoded in rows:
        body = json.loads(encoded)
        remaining = [
            item for item in body["changes"] if (item["object_id"], item["version"]) not in removed
        ]
        if len(remaining) == len(body["changes"]):
            continue
        removed_count = len(body["changes"]) - len(remaining)
        body["changes"] = remaining
        prior = (body.get("stats") or {}).get("privacy_dropped", 0)
        body["stats"] = {"privacy_dropped": removed_count + (prior if isinstance(prior, int) else 0)}
        if coverage := body.get("coverage"):
            _redact_coverage(coverage)
        await db.execute(
            "UPDATE source_batches SET body = ? WHERE batch_id = ?",
            (json.dumps(body, ensure_ascii=False, separators=(",", ":")), batch_id),
        )


def _redact_coverage(coverage: dict[str, Any]) -> None:
    coverage["completeness"] = "partial"
    coverage["gaps"] = ["governed_omissions"]
    coverage.setdefault("scope", {}).update(object_ids=[], query="", containers=[])


async def _remove_coverage_identifiers(
    db: Any, connection: tuple[str, str], removed: set[tuple[str, str]],
) -> None:
    rows = await db.execute_fetchall(
        "SELECT coverage_json FROM source_coverage WHERE connection_id = ? AND source_id = ?", connection,
    )
    if not rows:
        return
    coverage = json.loads(rows[0][0])
    selected = coverage.get("scope", {}).get("object_ids", [])
    if selected and set(selected).isdisjoint(item for item, _ in removed):
        return
    _redact_coverage(coverage)
    await db.execute(
        "UPDATE source_coverage SET coverage_json = ? WHERE connection_id = ? AND source_id = ?",
        (json.dumps(coverage, separators=(",", ":")), *connection),
    )
