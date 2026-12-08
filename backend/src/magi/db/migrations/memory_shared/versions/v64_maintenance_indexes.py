"""Index bounded candidates for background memory maintenance."""

from alembic import op

revision = "v64_maintenance_indexes"
down_revision = "v63_assertion_source_evidence"
branch_labels = None
depends_on = None


_INDEXES = {
    "idx_kg_pending_embeddings": "knowledge_graph(embedding_status, status, updated_at DESC) WHERE status='active' AND embedding_status='pending'",
    "idx_l4_open_deadline": "procedural_skills(circuit_breaker_opened_at) WHERE deleted_at IS NULL AND circuit_breaker_state='open'",
    "idx_l4_half_open_idle": "procedural_skills(circuit_breaker_state, last_used_at) WHERE deleted_at IS NULL AND circuit_breaker_state='half_open'",
    "idx_l4_skill_retention": "procedural_skills(last_used_at, total_attempts) WHERE deleted_at IS NULL",
    "idx_l4_skill_pending_count": "procedural_skills(pending_trace_count) WHERE deleted_at IS NULL",
    "idx_summary_episode_source": """
        summaries(json_extract(insight_metadata, '$.source_episode_id'), updated_at DESC)
        WHERE summary_category='episodic' AND json_valid(insight_metadata)
    """,
    "idx_summary_experience_source": """
        summaries(json_extract(insight_metadata, '$.source_experience_id'), updated_at DESC)
        WHERE summary_category='episodic' AND json_valid(insight_metadata)
    """,
}

SCHEMA_SQL = ";".join(f"CREATE INDEX IF NOT EXISTS {name} ON {definition}" for name, definition in _INDEXES.items())


def upgrade() -> None:
    for name, definition in _INDEXES.items():
        op.execute(f"CREATE INDEX IF NOT EXISTS {name} ON {definition}")


def downgrade() -> None:
    for name in _INDEXES:
        op.execute(f"DROP INDEX {name}")
