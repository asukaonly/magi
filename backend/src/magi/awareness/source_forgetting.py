"""Remove source journal copies after exact event replay barriers have committed."""

from __future__ import annotations

import json
from collections import defaultdict
from typing import Any

from ..core.sqlite import sqlite_connection_async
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


async def forget_source_evidence(store: SourceStore, event_ids: list[str]) -> None:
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
        for connection, removed in revisions.items():
            await _remove_pending_copies(db, connection, removed)
        await db.commit()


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
        body["changes"] = remaining
        if coverage := body.get("coverage"):
            coverage["completeness"] = "partial"
            coverage["gaps"] = list(dict.fromkeys([*coverage.get("gaps", []), "governed_omissions"]))
        await db.execute(
            "UPDATE source_batches SET body = ? WHERE batch_id = ?",
            (json.dumps(body, ensure_ascii=False, separators=(",", ":")), batch_id),
        )
