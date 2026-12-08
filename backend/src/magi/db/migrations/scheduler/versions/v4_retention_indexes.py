"""Index operational retention cutoffs for bounded cleanup."""

from alembic import op

revision = "v4"
down_revision = "v3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE INDEX idx_execution_retention ON schedule_executions(status, COALESCE(finished_at, started_at, created_at))")
    op.execute("CREATE INDEX idx_source_job_retention ON source_sync_jobs(status, COALESCE(finished_at, started_at, created_at))")


def downgrade() -> None:
    op.execute("DROP INDEX idx_execution_retention")
    op.execute("DROP INDEX idx_source_job_retention")
