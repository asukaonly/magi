"""Locate the first eligible ingress retry without sorting the pending backlog."""

from alembic import op

revision = "v15"
down_revision = "v14"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE INDEX idx_ingress_pending_deadline
        ON plugin_ingress_events(status, next_attempt_at_ms) WHERE status='pending'
    """)


def downgrade() -> None:
    op.execute("DROP INDEX idx_ingress_pending_deadline")
