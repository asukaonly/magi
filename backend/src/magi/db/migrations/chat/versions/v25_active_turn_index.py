"""Exclude all closed chat turns from the active-page index."""
from alembic import op

revision = "v25_active_turn_index"
down_revision = "v24_task_continuation"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("DROP INDEX idx_chat_turns_active_page")
    op.execute("""
        CREATE INDEX idx_chat_turns_active_page ON chat_turns(user_id, session_id)
        WHERE status NOT IN ('blocked', 'cancelled', 'completed', 'discarded', 'failed',
                             'interrupted', 'merged', 'partial', 'superseded', 'uncertain')
    """)


def downgrade() -> None:
    op.execute("DROP INDEX idx_chat_turns_active_page")
    op.execute("""
        CREATE INDEX idx_chat_turns_active_page ON chat_turns(user_id, session_id)
        WHERE status NOT IN ('completed', 'failed', 'cancelled', 'discarded', 'superseded')
    """)
