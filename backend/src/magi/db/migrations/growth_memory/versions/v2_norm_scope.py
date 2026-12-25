"""Bind relationship norms to a scope and preserve content-free withdrawal barriers."""

from __future__ import annotations

from alembic import op

revision = "v2"
down_revision = "v1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Preexisting statements have only private provenance. Never promote them
    # to a cross-persona permission or restriction during migration.
    op.get_bind().connection.executescript("""
        ALTER TABLE relationship_norms ADD COLUMN session_ref TEXT NOT NULL DEFAULT '';
        ALTER TABLE relationship_norms ADD COLUMN expires_at REAL;
        ALTER TABLE relationship_norms ADD COLUMN shared_limit TEXT NOT NULL DEFAULT '';
        CREATE INDEX idx_relationship_norm_rule ON relationship_norms(persona_id, user_id, category, session_ref, expires_at);
        CREATE INDEX idx_relationship_protections ON relationship_norms(user_id) WHERE shared_limit <> '';
        CREATE TABLE relationship_norm_blocks (
            persona_id TEXT NOT NULL,
            user_id TEXT NOT NULL,
            block_key TEXT NOT NULL,
            through REAL NOT NULL,
            PRIMARY KEY (persona_id, user_id, block_key)
        );
    """)


def downgrade() -> None:
    op.get_bind().connection.executescript("""
        DROP TABLE relationship_norm_blocks;
        DROP INDEX idx_relationship_protections;
        DROP INDEX idx_relationship_norm_rule;
        DELETE FROM relationship_norms WHERE expires_at IS NOT NULL;
        ALTER TABLE relationship_norms DROP COLUMN shared_limit;
        ALTER TABLE relationship_norms DROP COLUMN expires_at;
        ALTER TABLE relationship_norms DROP COLUMN session_ref;
    """)
