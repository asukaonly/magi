"""Index operational retention cutoffs for bounded cleanup."""

from alembic import op

revision = "v8"
down_revision = "v7"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE INDEX idx_command_retention ON runtime_commands(status, updated_at)")


def downgrade() -> None:
    op.execute("DROP INDEX idx_command_retention")
