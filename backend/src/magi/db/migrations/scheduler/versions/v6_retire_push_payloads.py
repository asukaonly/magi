"""Discard the contents of source jobs that will never be retried."""

from alembic import op

revision = "v6"
down_revision = "v5"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        UPDATE source_sync_jobs
        SET payload_json = json_remove(payload_json, '$.source_change', '$.backfill_page')
        WHERE status IN ('success', 'failed', 'cancelled')
          AND CASE WHEN json_valid(payload_json)
                   THEN json_type(payload_json, '$.source_change') IS NOT NULL
                     OR json_type(payload_json, '$.backfill_page') IS NOT NULL
                   ELSE 0 END
    """)


def downgrade() -> None:
    raise RuntimeError("Discarded source job content cannot be recovered")
