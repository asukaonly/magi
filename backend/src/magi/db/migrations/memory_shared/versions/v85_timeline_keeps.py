"""Keep an owner-approved timeline reference only while its chat original survives."""

from alembic import op

revision = "v85_timeline_keeps"
down_revision = "v84_diary_note_guard"
branch_labels = None
depends_on = None

_BARRIERS = {
    "memory_source_event_tombstones": "",
    "memory_forget_evidence_events": "",
    "memory_projection_blocks": (
        "WHEN NEW.block_kind = 'entity_projection' OR "
        "(NEW.block_kind = 'episode_formation' AND NEW.target_id LIKE 'time:%')"
    ),
}
_STATEMENTS = (
    """CREATE TABLE timeline_keeps (
        owner_id TEXT NOT NULL, event_id TEXT NOT NULL, occurred_at REAL NOT NULL,
        PRIMARY KEY(owner_id, event_id)
    ) WITHOUT ROWID""",
    "CREATE INDEX timeline_keeps_month ON timeline_keeps(owner_id, occurred_at)",
    "CREATE INDEX timeline_keeps_source ON timeline_keeps(event_id)",
    *(
        f"""CREATE TRIGGER unkeep_{table} AFTER INSERT ON {table} {condition}
          BEGIN DELETE FROM timeline_keeps WHERE event_id = NEW.event_id; END"""
        for table, condition in _BARRIERS.items()
    ),
)
SCHEMA_SQL = ";\n".join(_STATEMENTS) + ";"


def upgrade() -> None:
    for statement in _STATEMENTS:
        op.get_bind().exec_driver_sql(statement)


def downgrade() -> None:
    for table in _BARRIERS:
        op.execute(f"DROP TRIGGER unkeep_{table}")
    op.execute("DROP TABLE timeline_keeps")
