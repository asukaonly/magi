"""Publish exact, transactionally versioned time segments for local history reads."""

from alembic import op

revision = "v10_history_segments"
down_revision = "v9_source_facet_lookup"
branch_labels = None
depends_on = None

_WIDTH = 604800


def _start(column: str) -> str:
    # SQLite integer casts truncate toward zero, including before 1970.
    quotient = f"CAST({column} / {_WIDTH} AS INTEGER)"
    return f"({quotient} - ({column} < {quotient} * {_WIDTH})) * {_WIDTH}"


_ADD = f"""
    INSERT INTO l1_history_segments(since, revision, records)
        SELECT {_start('NEW.timestamp')}, revision, 1 FROM l1_history_clock WHERE NEW.deleted_at IS NULL
        ON CONFLICT(since) DO UPDATE SET revision=excluded.revision, records=records+1;
"""
_REMOVE = f"""
    UPDATE l1_history_segments SET records=records-1, revision=(SELECT revision FROM l1_history_clock)
        WHERE since={_start('OLD.timestamp')} AND OLD.deleted_at IS NULL;
    DELETE FROM l1_history_segments WHERE since={_start('OLD.timestamp')} AND records=0;
"""


def _trigger(table: str, action: str) -> str:
    # Publishing an initial embedding can proceed concurrently. Losing or
    # replacing an existing child must invalidate scoring already in flight.
    changed = "0" if action == "insert" else "1"
    if table == "l1_event_embedding_state" and action != "insert":
        changed = "(OLD.embedding_chunk_count > 0)"
    if table == "fact_events":
        body = (_REMOVE if action != "insert" else "") + (_ADD if action != "delete" else "")
    else:
        # Both the old and the new parent matter when a chunk moves.
        parents = {"insert": "NEW.event_id", "delete": "OLD.event_id"}.get(action, "NEW.event_id,OLD.event_id")
        body = f"""
            UPDATE l1_history_segments SET revision=(SELECT revision FROM l1_history_clock)
            WHERE since IN (SELECT {_start('timestamp')} FROM fact_events WHERE event_id IN ({parents}));
        """
    return f"""CREATE TRIGGER history_{table}_{action} AFTER {action} ON {table}
        BEGIN
            UPDATE l1_history_clock SET revision=revision+1, mutations=mutations+{changed};
            {body}
        END"""


_TABLES = ("fact_events", "l1_event_embedding_state", "l1_event_chunks")
_ACTIONS = ("insert", "delete", "update")


def upgrade() -> None:
    db = op.get_bind()
    db.exec_driver_sql("CREATE TABLE l1_history_clock(revision INTEGER NOT NULL, mutations INTEGER NOT NULL)")
    db.exec_driver_sql("INSERT INTO l1_history_clock VALUES(1,0)")
    db.exec_driver_sql("""CREATE TABLE l1_history_segments(
        since INTEGER PRIMARY KEY, revision INTEGER NOT NULL, records INTEGER NOT NULL)""")
    db.exec_driver_sql(f"""INSERT INTO l1_history_segments
        SELECT {_start('timestamp')},1,COUNT(*) FROM fact_events WHERE deleted_at IS NULL GROUP BY 1""")
    for table in _TABLES:
        for action in _ACTIONS:
            db.exec_driver_sql(_trigger(table, action))


def downgrade() -> None:
    for table in _TABLES:
        for action in _ACTIONS:
            op.execute(f"DROP TRIGGER history_{table}_{action}")
    op.execute("DROP TABLE l1_history_segments")
    op.execute("DROP TABLE l1_history_clock")
