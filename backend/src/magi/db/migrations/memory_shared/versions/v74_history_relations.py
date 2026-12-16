"""Isolate relationship changes from ordinary history visibility checks."""

from alembic import op

revision = "v74_history_relations"
down_revision = "v73_search_visibility"
branch_labels = None
depends_on = None


_COLUMNS = {
    "episodes": "episode_id,status",
    "episode_events": "episode_id,event_id,membership_role",
    "experience_dependencies": "experience_id,field,event_id",
}
_TRIGGERS = {
    f"history_{table}_{action.split()[0]}": f"""AFTER {action} ON {table} BEGIN
        UPDATE history_visibility SET relation_revision=relation_revision+1 WHERE singleton_id=1;
    END"""
    for table, columns in _COLUMNS.items()
    for action in ("insert", f"update of {columns}", "delete")
}
_STATEMENTS = (
    "ALTER TABLE history_visibility ADD COLUMN relation_revision INTEGER NOT NULL DEFAULT 0",
    *(f"CREATE TRIGGER {name} {body}" for name, body in _TRIGGERS.items()),
)
SCHEMA_SQL = ";\n".join(_STATEMENTS) + ";"


def upgrade() -> None:
    db = op.get_bind()
    for statement in _STATEMENTS:
        db.exec_driver_sql(statement)


def downgrade() -> None:
    for name in _TRIGGERS:
        op.execute(f"DROP TRIGGER {name}")
    op.execute("ALTER TABLE history_visibility DROP COLUMN relation_revision")
