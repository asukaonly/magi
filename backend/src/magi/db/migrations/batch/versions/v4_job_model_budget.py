"""Count model calls across all leases of one manifest."""

from alembic import op
import sqlalchemy as sa

revision = "v4"
down_revision = "v3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("batch_job", sa.Column("max_llm_calls", sa.Integer(), nullable=True))
    op.add_column("batch_job", sa.Column("llm_calls", sa.Integer(), nullable=False, server_default="0"))
    op.create_table(
        "batch_lease_budget",
        sa.Column("job_id", sa.Text(), nullable=False),
        sa.Column("lease_owner", sa.Text(), primary_key=True),
        sa.Column("max_llm_calls", sa.Integer(), nullable=False),
        sa.Column("llm_calls", sa.Integer(), nullable=False, server_default="0"),
        sa.CheckConstraint("llm_calls >= 0 AND llm_calls <= max_llm_calls"),
    )
    # Previous attempts have no attributable usage. Require an explicit resume
    # for pending work and never replay an unconfirmed in-flight item.
    op.execute("""
        UPDATE batch_job SET status = 'paused'
        WHERE status = 'running' AND EXISTS (
            SELECT 1 FROM batch_item WHERE batch_item.job_id = batch_job.job_id
                AND (attempts > 0 OR lease_owner IS NOT NULL)
        )
    """)
    op.execute("""
        UPDATE batch_item SET lease_owner = NULL,
            review_reason = CASE WHEN status = 'running' THEN 'unmetered_attempt' ELSE review_reason END,
            status = CASE WHEN status = 'running' THEN 'needs_review' ELSE status END,
            updated_at_ms = updated_at_ms + 1
        WHERE lease_owner IS NOT NULL
    """)


def downgrade() -> None:
    op.drop_table("batch_lease_budget")
    with op.batch_alter_table("batch_job") as batch:
        batch.drop_column("llm_calls")
        batch.drop_column("max_llm_calls")
