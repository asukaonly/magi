"""Order visible messages across a user's active conversations."""
from alembic import op

revision = "v23_message_search"
down_revision = "v22_retired_turns"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""CREATE INDEX IF NOT EXISTS idx_chat_search_page
       ON chat_messages(user_id, created_at_ms DESC, sequence_no DESC, message_id DESC)
       WHERE is_visible = 1 AND replaced_by_message_id IS NULL""")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS idx_chat_search_page")
