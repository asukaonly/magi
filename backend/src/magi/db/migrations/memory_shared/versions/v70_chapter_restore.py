"""Remember the prior manual chapter only for explicitly excluded members."""

from alembic import op

revision = "v70_chapter_restore"
down_revision = "v69_timeline_organization"
branch_labels = None
depends_on = None

SCHEMA_SQL = "ALTER TABLE experience_members ADD COLUMN excluded_chapter_id TEXT;"


def upgrade() -> None:
    connection = op.get_bind()
    connection.exec_driver_sql("UPDATE experience_members SET role=role WHERE 0")
    connection.exec_driver_sql(SCHEMA_SQL)


def downgrade() -> None:
    connection = op.get_bind()
    connection.exec_driver_sql("UPDATE experience_members SET role=role WHERE 0")
    if connection.exec_driver_sql(
        "SELECT 1 FROM experience_members WHERE excluded_chapter_id IS NOT NULL LIMIT 1"
    ).first():
        raise ValueError("Downgrade would discard chapter restoration decisions")
    connection.exec_driver_sql("ALTER TABLE experience_members DROP COLUMN excluded_chapter_id")
