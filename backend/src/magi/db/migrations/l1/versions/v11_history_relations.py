"""Fence direct entity links independently of the text and vector catalogue."""

from alembic import op

revision = "v11_history_relations"
down_revision = "v10_history_segments"
branch_labels = None
depends_on = None


_TRIGGERS = {
    f"history_{table}_{action}": f"""AFTER {action} ON {table} BEGIN
        UPDATE l1_history_clock SET relation_revision=relation_revision+1;
    END"""
    for table in ("l1_event_entities", "l1_projected_event_entities")
    for action in ("insert", "update", "delete")
}


def upgrade() -> None:
    db = op.get_bind()
    db.exec_driver_sql("ALTER TABLE l1_history_clock ADD COLUMN relation_revision INTEGER NOT NULL DEFAULT 0")
    for name, body in _TRIGGERS.items():
        db.exec_driver_sql(f"CREATE TRIGGER {name} {body}")


def downgrade() -> None:
    for name in _TRIGGERS:
        op.execute(f"DROP TRIGGER {name}")
    op.execute("ALTER TABLE l1_history_clock DROP COLUMN relation_revision")
