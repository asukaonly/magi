"""Retire automated advice, preserving user defaults and execution statistics."""

from alembic import op

revision = "v81_l4_attempts"
down_revision = "v80_task_defaults"
branch_labels = None
depends_on = None

_GENERATED = "skill_category IN ('tool', 'workflow') AND optimized_prompt IS NOT NULL"
STATEMENTS = (
    "DELETE FROM l4_skills_fts WHERE skill_id IN (SELECT skill_id FROM procedural_skills WHERE skill_category='task_preference')",
    "UPDATE procedural_skills SET embedding_status='disabled' WHERE skill_category='task_preference'",
    # Keep searchable tool names and categories, without any generated advice.
    f"""UPDATE l4_skills_fts
        SET content=(SELECT skill_name || ' ' || skill_category FROM procedural_skills
                     WHERE skill_id=l4_skills_fts.skill_id)
        WHERE skill_id IN (SELECT skill_id FROM procedural_skills WHERE {_GENERATED})""",
    f"""DELETE FROM l4_skill_chunks
        WHERE skill_id IN (SELECT skill_id FROM procedural_skills WHERE {_GENERATED})""",
    f"""UPDATE procedural_skills
        SET optimized_prompt=NULL, embedding_profile_id=NULL, embedding_chunk_count=0,
            last_embedded_at=NULL,
            embedding_status=CASE WHEN embedding_status='disabled' THEN 'disabled' ELSE 'pending' END
        WHERE {_GENERATED}""",
    "DROP INDEX idx_l4_pending_traces",
    "DROP INDEX idx_l4_skill_pending_count",
    "ALTER TABLE l4_execution_traces DROP COLUMN strategy_processed_at",
    "ALTER TABLE procedural_skills DROP COLUMN pending_trace_count",
    "ALTER TABLE procedural_skills DROP COLUMN strategy_revision",
    "ALTER TABLE procedural_skills DROP COLUMN optimization_score",
    "ALTER TABLE procedural_skills DROP COLUMN context_affinity",
)
SCHEMA_SQL = ";\n".join(STATEMENTS) + ";"


def upgrade() -> None:
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    # Restore the prior schema. Discarded generated advice is not recoverable.
    op.execute("ALTER TABLE procedural_skills ADD COLUMN context_affinity TEXT")
    op.execute("ALTER TABLE procedural_skills ADD COLUMN optimization_score REAL")
    op.execute("ALTER TABLE procedural_skills ADD COLUMN strategy_revision INTEGER NOT NULL DEFAULT 0")
    op.execute("ALTER TABLE procedural_skills ADD COLUMN pending_trace_count INTEGER NOT NULL DEFAULT 0")
    op.execute("ALTER TABLE l4_execution_traces ADD COLUMN strategy_processed_at REAL")
    op.execute("CREATE INDEX idx_l4_pending_traces ON l4_execution_traces(skill_id, strategy_processed_at, created_at)")
    op.execute("CREATE INDEX idx_l4_skill_pending_count ON procedural_skills(pending_trace_count) WHERE deleted_at IS NULL")
