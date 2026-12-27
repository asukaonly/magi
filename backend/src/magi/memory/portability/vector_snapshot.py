"""Derived SQLite vector state for vault snapshots and restore candidates."""

import re
import sqlite3

from ..l4.source_event_governance import workflow_predicate

VAULT_VECTOR_SPECS = {
    "l1": (("l1_event_chunk_vectors", "chunk_id", "l1_event_vec", True),),
    "memory_shared": (
        ("l2_entity_vectors", "entity_id", "l2_entity_vec", False),
        ("l2_edge_vectors", "entity_id", "l2_edge_vec", False),
        ("l3_summary_chunk_vectors", "chunk_id", "l3_summary_chunk_vec", False),
        ("l4_skill_chunk_vectors", "chunk_id", "l4_skill_chunk_vec", False),
    ),
}


def clear_snapshot_embedding_state(
    connection: sqlite3.Connection,
    *,
    target_name: str,
) -> None:
    """Discard derived vectors and queue eligible records for the destination index."""
    tables = {
        str(row[0])
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        ).fetchall()
    }
    for registry, _entity_column, vec_prefix, _partitioned in VAULT_VECTOR_SPECS[target_name]:
        roots = sorted(
            table
            for table in tables
            if re.fullmatch(rf"{re.escape(vec_prefix)}_[0-9a-f]{{12}}", table)
        )
        for table in roots:
            connection.execute(f'DROP TABLE "{table}"')
        if registry in tables:
            connection.execute(f'DELETE FROM "{registry}"')

    if target_name == "l1":
        for table in ("l1_event_chunks", "embedding_profiles"):
            if table in tables:
                connection.execute(f'DELETE FROM "{table}"')
        connection.execute(
            """
            UPDATE l1_event_embedding_state
            SET embedding_status = 2, embedding_profile_id = NULL,
                embedding_chunk_count = 0, last_embedded_at = NULL
            """
        )
        return

    for table in ("l3_summary_chunks", "l4_skill_chunks"):
        if table in tables:
            connection.execute(f'DELETE FROM "{table}"')
    connection.execute(
        """
        UPDATE knowledge_graph
        SET embedding_status = CASE WHEN status = 'active' THEN 'pending' ELSE 'disabled' END,
            embedding_profile_id = NULL, last_embedded_at = NULL
        """
    )
    for table in ("entity_catalog", "episodes"):
        connection.execute(
            f"""
            UPDATE "{table}"
            SET embedding_status = 'pending', embedding_profile_id = NULL,
                last_embedded_at = NULL
            """
        )
    connection.execute(
        """
        UPDATE summaries SET embedding_status = 'pending', embedding_profile_id = NULL,
            embedding_chunk_count = 0, last_embedded_at = NULL
        """
    )
    connection.execute(
        f"""
        UPDATE procedural_skills AS skills
        SET embedding_status = CASE WHEN {workflow_predicate()} THEN 'pending' ELSE 'disabled' END,
            embedding_profile_id = NULL, embedding_chunk_count = 0, last_embedded_at = NULL
        """
    )
