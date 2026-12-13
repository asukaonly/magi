"""Preserve unfinished work without widening access after loss of its target."""

from alembic import op

revision = "v71_detached_drafts"
down_revision = "v70_chapter_restore"
branch_labels = None
depends_on = None

SCHEMA_SQL = "ALTER TABLE experience_drafts ADD COLUMN detached INTEGER NOT NULL DEFAULT 0 CHECK(detached IN (0,1));"


def upgrade() -> None:
    connection = op.get_bind()
    connection.exec_driver_sql("UPDATE experience_drafts SET status=status WHERE 0")
    connection.exec_driver_sql(SCHEMA_SQL)


def downgrade() -> None:
    connection = op.get_bind()
    connection.exec_driver_sql("UPDATE experience_drafts SET status=status WHERE 0")
    if connection.exec_driver_sql("SELECT 1 FROM experience_drafts WHERE detached=1 LIMIT 1").first():
        raise ValueError("Downgrade would widen access to detached drafts")
    connection.exec_driver_sql("ALTER TABLE experience_drafts DROP COLUMN detached")
