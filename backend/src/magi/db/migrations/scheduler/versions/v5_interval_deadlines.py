"""Remember recurring deadlines while runtime contributors are detached."""

from alembic import op

revision = "v5"
down_revision = "v4"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE interval_restart_deadlines (
            cadence_hash TEXT PRIMARY KEY,
            next_run_at REAL NOT NULL
        )
    """)


def downgrade() -> None:
    op.execute("DROP TABLE interval_restart_deadlines")
