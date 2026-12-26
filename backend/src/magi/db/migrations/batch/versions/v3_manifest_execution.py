"""Keep verified handler inputs and transfer outstanding leases to review."""

from alembic import op
import sqlalchemy as sa

revision = "v3"
down_revision = "v2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # The old reference was a hint in the generated prompt, never a skill invocation.
    op.execute("""
        UPDATE batch_job SET handler_config = json_set(handler_config, '$.source_skill', handler_ref)
        WHERE handler_ref NOT IN ('inline', '')
    """)
    op.execute("""
        UPDATE batch_job SET status = CASE
            WHEN status != 'planning' AND trim(owner) != '' AND trim(origin_session_id) != ''
                AND json_type(handler_config, '$.prompt') = 'text'
                AND trim(json_extract(handler_config, '$.prompt')) != ''
                AND json_type(seed_spec, '$.root') = 'text' AND trim(json_extract(seed_spec, '$.root')) != ''
            THEN 'paused'
            ELSE 'failed'
        END
        WHERE status NOT IN ('done', 'failed')
    """)
    # Previous tasks do not carry the current admission and workspace evidence.
    op.execute("""
        UPDATE batch_item SET lease_owner = NULL,
            review_reason = CASE WHEN status = 'running' THEN 'Interrupted by manifest upgrade' ELSE review_reason END,
            status = CASE WHEN status = 'running' THEN 'needs_review' ELSE status END,
            updated_at_ms = updated_at_ms + 1
        WHERE lease_owner IS NOT NULL OR status = 'running'
    """)
    with op.batch_alter_table("batch_job") as batch:
        batch.drop_column("handler_ref")
    with op.batch_alter_table("batch_item") as batch:
        batch.drop_column("lease_expires_at_ms")


def downgrade() -> None:
    # Restore the previous shape without resurrecting retired ownership or approvals.
    with op.batch_alter_table("batch_item") as batch:
        batch.add_column(sa.Column("lease_expires_at_ms", sa.Integer(), nullable=True))
    with op.batch_alter_table("batch_job") as batch:
        batch.add_column(sa.Column("handler_ref", sa.Text(), nullable=False, server_default="inline"))
    op.execute("""
        UPDATE batch_job SET handler_ref = json_extract(handler_config, '$.source_skill'),
            handler_config = json_remove(handler_config, '$.source_skill')
        WHERE json_type(handler_config, '$.source_skill') = 'text'
    """)
