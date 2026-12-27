"""Separate the observation window, ingestion progress and delivery budget."""

from alembic import op

revision = "v3_watch_progress"
down_revision = "v2_attention_watches"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE attention_watches ADD COLUMN scan_after INTEGER NOT NULL DEFAULT 0 CHECK(scan_after>=0)")
    op.execute("ALTER TABLE attention_watches ADD COLUMN last_attempt_at REAL")
    op.execute("ALTER TABLE attention_watches ADD COLUMN has_backlog INTEGER NOT NULL DEFAULT 0 CHECK(has_backlog IN (0,1))")
    # A capture timestamp cannot be converted to an ingestion position. Only
    # active windows need a new bounded scan. updated_at is the window start.
    op.execute("""UPDATE attention_watches SET
        last_attempt_at=last_checked_at,
        has_backlog=(status='active' AND last_checked_at IS NOT NULL),
        check_status=CASE WHEN status='active' THEN 'waiting' ELSE check_status END,
        last_checked_at=CASE WHEN status='active' THEN NULL ELSE last_checked_at END""")
    op.execute("ALTER TABLE attention_watches DROP COLUMN cursor_time")
    op.execute("ALTER TABLE attention_watches DROP COLUMN cursor_id")


def downgrade() -> None:
    op.execute("ALTER TABLE attention_watches ADD COLUMN cursor_time REAL NOT NULL DEFAULT 0")
    op.execute("ALTER TABLE attention_watches ADD COLUMN cursor_id TEXT NOT NULL DEFAULT ''")
    op.execute("""UPDATE attention_watches SET cursor_time=updated_at,
        check_status=CASE WHEN status='active' THEN 'waiting' ELSE check_status END""")
    for name in ("scan_after", "last_attempt_at", "has_backlog"):
        op.drop_column("attention_watches", name)
