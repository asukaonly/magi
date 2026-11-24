"""Add dynamic per-persona relationship norms table to growth_memory.db."""

from __future__ import annotations

from alembic import op

revision = "v4_relationship_norms"
down_revision = "v3_persona_reflections"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS relationship_norms (
            norm_id TEXT PRIMARY KEY,
            persona_id TEXT NOT NULL,
            user_id TEXT NOT NULL,
            category TEXT NOT NULL,
            content TEXT NOT NULL,
            evidence_text TEXT NOT NULL DEFAULT '',
            confidence REAL NOT NULL DEFAULT 0.8,
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL,
            CHECK (category IN ('style', 'boundary', 'shared_moment'))
        )
        """
    )
    op.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_relationship_norms_owner
            ON relationship_norms(persona_id, user_id, updated_at DESC)
        """
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS idx_relationship_norms_owner")
    op.execute("DROP TABLE IF EXISTS relationship_norms")
