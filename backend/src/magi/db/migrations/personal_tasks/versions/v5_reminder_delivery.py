"""Store the explicit delivery channel for personal task reminders."""

from alembic import op

revision = "v5_reminder_delivery"
down_revision = "v4_watch_sources"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE personal_items "
        "ADD COLUMN reminder_delivery TEXT NOT NULL DEFAULT 'notify' "
        "CHECK (reminder_delivery IN ('notify', 'chat'))"
    )


def downgrade() -> None:
    op.drop_column("personal_items", "reminder_delivery")
