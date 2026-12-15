"""Device-local state excluded from private backup and restore candidates."""

from __future__ import annotations

import re
import sqlite3

PORTABILITY_OPERATIONAL_TABLES = (
    "vector_projection_operations",
    "vector_projection_entries",
    "vector_projection_collections",
    "vector_projection_namespaces",
    "embedding_rebuild_job_layers",
    "embedding_rebuild_jobs",
    "l2_event_entity_link_outbox",
    "l2_projection_jobs",
    "l2_promotion_seen",
    "l2_promotion_counter",
    "memory_derivation_jobs",
    "memory_retention_scan_cursors",
    "timeline_object_events",
    "experience_review_previews",
    "experience_cover_reclaims",
    "pending_image_uploads",
    "place_geocode_cache",
)


def clear_snapshot_table(connection: sqlite3.Connection, table: str) -> None:
    if not re.fullmatch(r"[a-z0-9_]+", table):
        raise ValueError("Unsafe SQLite table name")
    row = connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)
    ).fetchone()
    if row is not None:
        connection.execute(f'DELETE FROM "{table}"')


def clear_portability_operational_state(connection: sqlite3.Connection) -> None:
    """Remove task queues and rebuildable caches excluded from memory backups."""

    for table in PORTABILITY_OPERATIONAL_TABLES:
        clear_snapshot_table(connection, table)
    if connection.execute(
        "SELECT 1 FROM sqlite_schema WHERE type='table' AND name='timeline_organization'"
    ).fetchone():
        # Retain explicit preferences. A new event store must establish its own watermark.
        connection.execute(
            """UPDATE timeline_organization SET policy='', sequence=0, through_sequence=0,
               updated_at=NULL, failure=NULL"""
        )
