"""Bind memory receipts to the actual change without copying user content."""

from alembic import op

revision = "v75_chat_changes"
down_revision = "v74_history_relations"
branch_labels = None
depends_on = None

_STATEMENTS = (
    """CREATE TABLE l2_chat_changes (
        event_id TEXT NOT NULL,
        change_id TEXT NOT NULL,
        action TEXT NOT NULL,
        assertion_id TEXT,
        previous_assertion_id TEXT,
        created_at REAL NOT NULL,
        dismissed_at REAL,
        PRIMARY KEY (event_id, change_id)
    ) WITHOUT ROWID""",
    """CREATE TRIGGER forget_chat_changes AFTER INSERT ON memory_source_event_tombstones
       BEGIN DELETE FROM l2_chat_changes WHERE event_id = NEW.event_id; END""",
)
SCHEMA_SQL = ";\n".join(_STATEMENTS) + ";"


def upgrade() -> None:
    for statement in _STATEMENTS:
        op.get_bind().exec_driver_sql(statement)


def downgrade() -> None:
    op.execute("DROP TRIGGER forget_chat_changes")
    op.execute("DROP TABLE l2_chat_changes")
