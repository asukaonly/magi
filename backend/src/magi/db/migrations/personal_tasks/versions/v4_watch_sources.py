"""Bind each approved watch window to its original connected accounts."""

from alembic import op

revision = "v4_watch_sources"
down_revision = "v3_watch_progress"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # No previous label proves ownership of a connected account. An explicit
    # edit can establish a new binding. Local originals need no connection.
    op.execute("ALTER TABLE attention_watches ADD COLUMN source_bindings_json TEXT NOT NULL DEFAULT '{}'")


def downgrade() -> None:
    op.drop_column("attention_watches", "source_bindings_json")
