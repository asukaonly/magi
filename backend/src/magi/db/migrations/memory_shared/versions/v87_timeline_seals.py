"""Hold reversible references outside of destructive memory withdrawal state."""

from alembic import op

revision = "v87_timeline_seals"
down_revision = "v86_timeline_reflections"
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
_TRIGGERS = {
    **{
        f"timeline_seals_{action}": f"""AFTER {action} ON timeline_seals
        BEGIN UPDATE history_visibility SET revision=revision+1,seal_revision=seal_revision+1
        WHERE singleton_id=1; END"""
        for action in ("insert", "delete", "update")
    },
    **{
        f"remove_seal_{table}": f"""AFTER INSERT ON {table} {condition}
        BEGIN DELETE FROM timeline_seals WHERE event_id=NEW.event_id AND entry_id IS NULL; END"""
        for table, condition in _BARRIERS.items()
    },
    "remove_sealed_entry": """AFTER DELETE ON manual_entries
        BEGIN DELETE FROM timeline_seals WHERE entry_id=OLD.entry_id; END""",
    "remove_deleted_seal": """AFTER UPDATE OF deleted_at ON manual_entries WHEN NEW.deleted_at IS NOT NULL
        BEGIN DELETE FROM timeline_seals WHERE entry_id=NEW.entry_id; END""",
    "move_sealed_entry": """AFTER UPDATE OF l1_event_id ON manual_entries
        WHEN NEW.l1_event_id IS NOT NULL AND NEW.l1_event_id IS NOT OLD.l1_event_id
        BEGIN UPDATE timeline_seals SET event_id=NEW.l1_event_id WHERE entry_id=NEW.entry_id; END""",
}
_STATEMENTS = (
    "ALTER TABLE history_visibility ADD COLUMN seal_revision INTEGER NOT NULL DEFAULT 0",
    """CREATE TABLE timeline_seals(
        position INTEGER PRIMARY KEY AUTOINCREMENT,
        seal_id TEXT NOT NULL UNIQUE, owner_id TEXT NOT NULL, event_id TEXT NOT NULL UNIQUE,
        entry_id TEXT UNIQUE, session_id TEXT, turn_id TEXT,
        CHECK ((session_id IS NULL) = (turn_id IS NULL)),
        UNIQUE (owner_id,session_id,turn_id)
    )""",
    "CREATE INDEX timeline_seals_owner ON timeline_seals(owner_id,position)",
    *(f"CREATE TRIGGER {name} {body}" for name, body in _TRIGGERS.items()),
)
SCHEMA_SQL = ";\n".join(_STATEMENTS) + ";"


def upgrade() -> None:
    for statement in _STATEMENTS:
        op.get_bind().exec_driver_sql(statement)


def downgrade() -> None:
    for name in _TRIGGERS:
        op.execute(f"DROP TRIGGER {name}")
    op.execute("DROP TABLE timeline_seals")
    op.execute("ALTER TABLE history_visibility DROP COLUMN seal_revision")
