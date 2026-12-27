"""Keep accepted task default versions independent of removable evidence."""

from alembic import op

revision = "v80_task_defaults"
down_revision = "v79_identity_evidence"
branch_labels = None
depends_on = None

SCHEMA_SQL = """
CREATE TABLE l4_task_defaults (
    slot_digest TEXT PRIMARY KEY CHECK(length(slot_digest) = 64),
    skill_id TEXT NOT NULL UNIQUE,
    accepted_at REAL NOT NULL,
    revision INTEGER NOT NULL CHECK(revision > 0)
) WITHOUT ROWID;
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(SCHEMA_SQL)


def downgrade() -> None:
    op.execute("DROP TABLE l4_task_defaults")
