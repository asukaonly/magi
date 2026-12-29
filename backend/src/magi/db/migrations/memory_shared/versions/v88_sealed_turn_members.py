"""Keep a chat turn sealed while at least one of its originals survives."""

from alembic import op

revision = "v88_sealed_turn_members"
down_revision = "v87_timeline_seals"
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
    """CREATE TABLE timeline_seal_members(
        event_id TEXT PRIMARY KEY, seal_id TEXT NOT NULL REFERENCES timeline_seals(seal_id)
            ON DELETE CASCADE
    ) WITHOUT ROWID""",
    "CREATE INDEX timeline_seal_turn ON timeline_seal_members(seal_id,event_id)",
    """CREATE TRIGGER track_sealed_turn_member AFTER INSERT ON timeline_seal_members
       BEGIN UPDATE history_visibility SET revision=revision+1,seal_revision=seal_revision+1
       WHERE singleton_id=1; END""",
    """CREATE TRIGGER remove_sealed_turn_members AFTER DELETE ON timeline_seals
       BEGIN DELETE FROM timeline_seal_members WHERE seal_id=OLD.seal_id; END""",
    *(
        stmt
        for table, condition in _BARRIERS.items()
        for stmt in (
            f"DROP TRIGGER remove_seal_{table}",
            f"""CREATE TRIGGER remove_seal_{table} AFTER INSERT ON {table} {condition}
        BEGIN
            DELETE FROM timeline_seal_members WHERE event_id=NEW.event_id;
            UPDATE timeline_seals SET event_id=(
                SELECT m.event_id FROM timeline_seal_members m
                WHERE m.seal_id=timeline_seals.seal_id ORDER BY m.event_id LIMIT 1
            ) WHERE event_id=NEW.event_id AND turn_id IS NOT NULL AND EXISTS(
                SELECT 1 FROM timeline_seal_members m WHERE m.seal_id=timeline_seals.seal_id
            );
            DELETE FROM timeline_seals WHERE event_id=NEW.event_id AND entry_id IS NULL;
        END""",
        )
    ),
)
SCHEMA_SQL = ";\n".join(_STATEMENTS) + ";"


def upgrade() -> None:
    for statement in _STATEMENTS:
        op.get_bind().exec_driver_sql(statement)


def downgrade() -> None:
    for table, condition in _BARRIERS.items():
        op.execute(f"DROP TRIGGER remove_seal_{table}")
        op.execute(f"""CREATE TRIGGER remove_seal_{table} AFTER INSERT ON {table} {condition}
            BEGIN DELETE FROM timeline_seals WHERE event_id=NEW.event_id AND entry_id IS NULL; END""")
    op.execute("DROP TRIGGER remove_sealed_turn_members")
    op.execute("DROP TRIGGER track_sealed_turn_member")
    op.execute("DROP TABLE timeline_seal_members")
