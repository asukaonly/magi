"""Keep original references and order for explicitly saved historical albums."""

from alembic import op

revision = "v89_album_editions"
down_revision = "v88_sealed_turn_members"
branch_labels = None
depends_on = None

_BARRIERS = {
    "timeline_seals": "",
    "timeline_seal_members": "",
    "memory_source_event_tombstones": "",
    "memory_forget_evidence_events": "",
    "memory_correction_evidence_events": "",
    "experience_feedback": "WHEN NEW.kind NOT GLOB 'unrelated/*'",
    "memory_projection_blocks": (
        "WHEN NEW.block_kind='entity_projection' OR "
        "(NEW.block_kind='episode_formation' AND NEW.target_id LIKE 'time:%')"
    ),
}
_WITHDRAW = """DELETE FROM timeline_album_editions WHERE scope_key IN (
    SELECT scope_key FROM timeline_album_inputs WHERE event_id={}
)"""
_TRIGGERS = {
    "remove_album_inputs": """AFTER DELETE ON timeline_album_editions
        BEGIN DELETE FROM timeline_album_inputs WHERE scope_key=OLD.scope_key; END""",
    "remove_album_deleted_entry": f"""AFTER DELETE ON manual_entries
        BEGIN {_WITHDRAW.format("OLD.l1_event_id")}; END""",
    "remove_album_changed_entry": f"""AFTER UPDATE OF exclude_from_llm, pending_l1_event_id,
        delete_requested_at, deleted_at, l1_event_id ON manual_entries
        WHEN OLD.l1_event_id IS NOT NULL AND (
            NEW.l1_event_id IS NOT OLD.l1_event_id OR NEW.pending_l1_event_id IS NOT NULL
            OR NEW.exclude_from_llm != OLD.exclude_from_llm
            OR NEW.delete_requested_at IS NOT NULL OR NEW.deleted_at IS NOT NULL)
        BEGIN {_WITHDRAW.format("OLD.l1_event_id")}; END""",
    **{
        f"remove_album_{table}": f"""AFTER INSERT ON {table} {condition}
            BEGIN {_WITHDRAW.format("NEW.event_id")}; END"""
        for table, condition in _BARRIERS.items()
    },
}

_STATEMENTS = (
    """CREATE TABLE timeline_album_editions(
        scope_key TEXT PRIMARY KEY CHECK(length(scope_key)=64),
        version TEXT NOT NULL CHECK(length(version)=43),
        read_sources TEXT NOT NULL, model_sources TEXT NOT NULL,
        evidence_digest TEXT NOT NULL CHECK(length(evidence_digest)=64),
        passages TEXT NOT NULL
    ) WITHOUT ROWID""",
    """CREATE TABLE timeline_album_inputs(
        scope_key TEXT NOT NULL REFERENCES timeline_album_editions(scope_key) ON DELETE CASCADE,
        event_id TEXT NOT NULL, PRIMARY KEY(scope_key,event_id)
    ) WITHOUT ROWID""",
    "CREATE INDEX album_input_withdrawal ON timeline_album_inputs(event_id,scope_key)",
    *(f"CREATE TRIGGER {name} {body}" for name, body in _TRIGGERS.items()),
)
SCHEMA_SQL = ";\n".join(_STATEMENTS) + ";"


def upgrade() -> None:
    for statement in _STATEMENTS:
        op.get_bind().exec_driver_sql(statement)


def downgrade() -> None:
    for name in _TRIGGERS:
        op.execute(f"DROP TRIGGER {name}")
    op.execute("DROP TABLE timeline_album_inputs")
    op.execute("DROP TABLE timeline_album_editions")
