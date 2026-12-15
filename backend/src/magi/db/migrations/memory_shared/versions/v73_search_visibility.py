"""Fence historical search eligibility, including equal-count replacements."""

from alembic import op

revision = "v73_search_visibility"
down_revision = "v72_managed_images"
branch_labels = None
depends_on = None

# Only the revision is materialized. Do not replicate identities or deleted content.
_TABLES = (
    "memory_source_event_tombstones", "memory_projection_blocks", "memory_forget_evidence_events",
    "memory_forget_claim_rules", "memory_time_range_forget_barriers", "memory_corrections",
    "memory_correction_evidence_events", "memory_correction_evidence_fail_closed",
    "experience_feedback", "experiences", "experience_members",
)
_TRIGGERS = {
    f"visibility_{table}_{action}": f"""
    CREATE TRIGGER visibility_{table}_{action} AFTER {action} ON {table}
    BEGIN
        UPDATE history_visibility SET revision = revision + 1 WHERE singleton_id = 1;
    END"""
    for table in _TABLES for action in ("insert", "update", "delete")
}
_STATEMENTS = (
    "CREATE TABLE history_visibility(singleton_id INTEGER PRIMARY KEY CHECK(singleton_id=1), revision INTEGER NOT NULL)",
    "INSERT INTO history_visibility VALUES(1, 0)",
    *_TRIGGERS.values(),
)
SCHEMA_SQL = ";\n".join(_STATEMENTS) + ";"


def upgrade() -> None:
    for statement in _STATEMENTS:
        op.get_bind().exec_driver_sql(statement)


def downgrade() -> None:
    for name in _TRIGGERS:
        op.get_bind().exec_driver_sql(f"DROP TRIGGER {name}")
    op.get_bind().exec_driver_sql("DROP TABLE history_visibility")
