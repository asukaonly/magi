"""Read active history in the owner's stable occurrence order."""

from alembic import op

revision = "v8_owner_history_index"
down_revision = "v7_retention_scan_index"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "CREATE INDEX idx_fact_events_owner_history "
        "ON fact_events(user_id, timestamp, event_id) WHERE deleted_at IS NULL"
    )


def downgrade() -> None:
    op.execute("DROP INDEX idx_fact_events_owner_history")
