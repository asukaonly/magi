"""Add session-scoped micro-state carryover table to emotional_state.db."""

from __future__ import annotations

from alembic import op

revision = "v3_session_micro_states"
down_revision = "v2_outcome_receipts"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS session_micro_states (
            persona_id TEXT NOT NULL,
            session_id TEXT NOT NULL,
            state_tag TEXT NOT NULL,
            reason TEXT NOT NULL,
            ttl_turns INTEGER NOT NULL,
            updated_at REAL NOT NULL,
            PRIMARY KEY (persona_id, session_id)
        )
        """
    )
    op.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_session_micro_states_updated
            ON session_micro_states(updated_at DESC)
        """
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS idx_session_micro_states_updated")
    op.execute("DROP TABLE IF EXISTS session_micro_states")
