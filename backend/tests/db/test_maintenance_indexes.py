"""Exercise planner paths for background queries on upgraded databases."""

import sqlite3

from alembic import command

from magi.db.runner import MIGRATION_TARGETS, _build_config


def test_background_queries_use_maintenance_indexes(tmp_path):
    path = tmp_path / "memory.db"
    config = _build_config(next(t for t in MIGRATION_TARGETS if t.name == "memory_shared"), path)
    command.upgrade(config, "head")
    with sqlite3.connect(path) as db:
        for table, clause, index in (
            ("knowledge_graph", "status='active' AND embedding_status='pending' ORDER BY updated_at DESC LIMIT 200", "idx_kg_pending_embeddings"),
            ("procedural_skills", "deleted_at IS NULL AND circuit_breaker_state='open' AND circuit_breaker_opened_at < 123", "idx_l4_open_deadline"),
            ("procedural_skills", "deleted_at IS NULL AND circuit_breaker_state='half_open' AND last_used_at < 123", "idx_l4_half_open_idle"),
            ("procedural_skills", "deleted_at IS NULL AND pending_trace_count > 10", "idx_l4_skill_pending_count"),
            ("procedural_skills", "deleted_at IS NULL AND last_used_at < 123 AND total_attempts < 5", "idx_l4_skill_retention"),
            ("summaries", "summary_category='episodic' AND json_valid(insight_metadata) AND json_extract(insight_metadata, '$.source_episode_id') = 'x' ORDER BY updated_at DESC LIMIT 1", "idx_summary_episode_source"),
            ("summaries", "summary_category='episodic' AND json_valid(insight_metadata) AND json_extract(insight_metadata, '$.source_experience_id') = 'x' ORDER BY updated_at DESC LIMIT 1", "idx_summary_experience_source"),
        ):
            rows = db.execute(f"EXPLAIN QUERY PLAN SELECT * FROM {table} WHERE {clause}")
            assert any(index in row[3] for row in rows), index
    command.downgrade(config, "v63_assertion_source_evidence")
    with sqlite3.connect(path) as db:
        assert not db.execute("SELECT 1 FROM sqlite_master WHERE name='idx_kg_pending_embeddings'").fetchone()
