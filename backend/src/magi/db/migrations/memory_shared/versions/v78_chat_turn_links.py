"""Keep inferred chat links independent of L2 and owned by their four originals."""

from alembic import op

revision = "v78_chat_turn_links"
down_revision = "v77_entity_index"
branch_labels = None
depends_on = None

_ENDPOINTS = ("source_user", "source_assistant", "target_user", "target_assistant")
_BARRIERS = {
    "memory_source_event_tombstones": "",
    "memory_forget_evidence_events": "",
    "memory_projection_blocks": (
        "WHEN NEW.block_kind = 'entity_projection' OR "
        "(NEW.block_kind = 'episode_formation' AND NEW.target_id LIKE 'time:%')"
    ),
}
_DELETE = " OR ".join(f"{column} = NEW.event_id" for column in _ENDPOINTS)
_STATEMENTS = (
    """CREATE TABLE chat_turn_links (
        source_user TEXT NOT NULL,
        source_assistant TEXT NOT NULL,
        target_user TEXT NOT NULL,
        target_assistant TEXT NOT NULL,
        relation TEXT NOT NULL CHECK(relation IN ('answers','continues','resumes')),
        source_seq INTEGER NOT NULL,
        target_seq INTEGER NOT NULL CHECK(target_seq < source_seq),
        PRIMARY KEY(source_user, target_user)
    ) WITHOUT ROWID""",
    *(f"CREATE INDEX chat_turn_links_{column} ON chat_turn_links({column},source_seq DESC,target_seq DESC)"
      for column in _ENDPOINTS),
    *(f"""CREATE TRIGGER unlink_chat_{table} AFTER INSERT ON {table} {condition}
          BEGIN DELETE FROM chat_turn_links WHERE {_DELETE}; END"""
      for table, condition in _BARRIERS.items()),
)
SCHEMA_SQL = ";\n".join(_STATEMENTS) + ";"


def upgrade() -> None:
    for statement in _STATEMENTS:
        op.get_bind().exec_driver_sql(statement)


def downgrade() -> None:
    for table in _BARRIERS:
        op.execute(f"DROP TRIGGER unlink_chat_{table}")
    op.execute("DROP TABLE chat_turn_links")
