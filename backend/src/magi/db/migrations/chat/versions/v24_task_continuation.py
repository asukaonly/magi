"""Allow one detached execution of a chat root across all devices."""
from alembic import op

revision = "v24_task_continuation"
down_revision = "v23_message_search"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""ALTER TABLE chat_task_execution_budgets
        ADD COLUMN continuation_claimed INTEGER NOT NULL DEFAULT 0
        CHECK (continuation_claimed IN (0, 1))""")


def downgrade() -> None:
    op.execute("ALTER TABLE chat_task_execution_budgets DROP COLUMN continuation_claimed")
