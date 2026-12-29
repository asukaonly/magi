"""Link a new authored note to one past original without copying that original."""

from alembic import op

revision = "v86_timeline_reflections"
down_revision = "v85_timeline_keeps"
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
    """CREATE TABLE timeline_reflections (
        entry_id TEXT PRIMARY KEY, owner_id TEXT NOT NULL, event_id TEXT NOT NULL
    ) WITHOUT ROWID""",
    "CREATE INDEX timeline_reflections_source ON timeline_reflections(event_id,owner_id)",
    *(
        f"""CREATE TRIGGER detach_reflection_{table} AFTER INSERT ON {table} {condition}
          BEGIN DELETE FROM timeline_reflections WHERE event_id = NEW.event_id; END"""
        for table, condition in _BARRIERS.items()
    ),
    """CREATE TRIGGER detach_reflection_note AFTER UPDATE OF delete_requested_at,deleted_at ON manual_entries
       WHEN NEW.deleted_at IS NOT NULL OR NEW.delete_requested_at IS NOT NULL
       BEGIN DELETE FROM timeline_reflections WHERE entry_id=NEW.entry_id OR event_id=OLD.l1_event_id; END""",
    """CREATE TRIGGER detach_removed_note AFTER DELETE ON manual_entries
       BEGIN DELETE FROM timeline_reflections WHERE entry_id=OLD.entry_id OR event_id=OLD.l1_event_id; END""",
    """CREATE TRIGGER detach_edited_original AFTER UPDATE OF l1_event_id ON manual_entries
       WHEN OLD.l1_event_id IS NOT NULL AND NEW.l1_event_id IS NOT OLD.l1_event_id
       BEGIN DELETE FROM timeline_reflections WHERE event_id=OLD.l1_event_id; END""",
)
SCHEMA_SQL = ";\n".join(_STATEMENTS) + ";"


def upgrade() -> None:
    for statement in _STATEMENTS:
        op.get_bind().exec_driver_sql(statement)


def downgrade() -> None:
    for table in _BARRIERS:
        op.execute(f"DROP TRIGGER detach_reflection_{table}")
    for name in ("detach_reflection_note", "detach_removed_note", "detach_edited_original"):
        op.execute(f"DROP TRIGGER {name}")
    op.execute("DROP TABLE timeline_reflections")
