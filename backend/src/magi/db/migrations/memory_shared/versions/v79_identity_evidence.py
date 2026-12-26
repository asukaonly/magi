"""Scope identity invalidation to the complete set of affected source events."""

from alembic import op

revision = "v79_identity_evidence"
down_revision = "v78_chat_turn_links"
branch_labels = None
depends_on = None

_STATEMENTS = (
    """CREATE TABLE entity_identity_evidence (
        operation_id TEXT NOT NULL REFERENCES entity_identity_operations(operation_id) ON DELETE CASCADE,
        event_digest TEXT NOT NULL CHECK(length(event_digest) IN (0, 64)),
        PRIMARY KEY(operation_id, event_digest)
    ) WITHOUT ROWID""",
    """CREATE INDEX identity_by_event ON entity_identity_evidence(event_digest, operation_id)""",
)
SCHEMA_SQL = ";\n".join(_STATEMENTS) + ";"


def upgrade() -> None:
    for statement in _STATEMENTS:
        op.get_bind().exec_driver_sql(statement)


def downgrade() -> None:
    op.execute("DROP TABLE entity_identity_evidence")
