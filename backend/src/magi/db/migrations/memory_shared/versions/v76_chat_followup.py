"""Bind a pending chat timing hint to its distinct predecessor."""

from alembic import op

revision = "v76_chat_followup"
down_revision = "v75_chat_changes"
branch_labels = None
depends_on = None

_STATEMENTS = (
    "ALTER TABLE l2_projection_jobs ADD COLUMN chat_followup_of TEXT",
    """CREATE INDEX idx_l2_pending_followup ON l2_projection_jobs(chat_followup_of)
       WHERE chat_followup_of IS NOT NULL""",
    """CREATE TRIGGER forget_chat_followup AFTER INSERT ON memory_source_event_tombstones
       BEGIN
           UPDATE l2_projection_jobs SET chat_followup_of = NULL
           WHERE chat_followup_of = NEW.event_id OR event_id = NEW.event_id;
       END""",
)
SCHEMA_SQL = ";\n".join(_STATEMENTS) + ";"


def upgrade() -> None:
    for statement in _STATEMENTS:
        op.get_bind().exec_driver_sql(statement)


def downgrade() -> None:
    op.execute("DROP TRIGGER forget_chat_followup")
    op.execute("DROP INDEX idx_l2_pending_followup")
    op.execute("ALTER TABLE l2_projection_jobs DROP COLUMN chat_followup_of")
