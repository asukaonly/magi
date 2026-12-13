"""Track bounded timeline indexing progress and review provenance."""

from alembic import op

revision = "v69_timeline_organization"
down_revision = "v68_experience_curation"
branch_labels = None
depends_on = None

_STATEMENTS = (
    """CREATE TABLE timeline_organization (
        owner_id TEXT PRIMARY KEY, enabled INTEGER NOT NULL DEFAULT 1, model_enabled INTEGER NOT NULL DEFAULT 0,
        policy TEXT NOT NULL DEFAULT '', sequence INTEGER NOT NULL DEFAULT 0, through_sequence INTEGER NOT NULL DEFAULT 0,
        updated_at REAL, failure TEXT, revision INTEGER NOT NULL DEFAULT 1
    )""",
    """CREATE TABLE timeline_object_events (
        owner_id TEXT NOT NULL, event_id TEXT NOT NULL, anchor TEXT NOT NULL, occurred_at REAL NOT NULL,
        PRIMARY KEY(owner_id,event_id)
    )""",
    "CREATE INDEX idx_timeline_object_anchor ON timeline_object_events(owner_id,anchor,occurred_at,event_id)",
    "CREATE INDEX idx_timeline_object_time ON timeline_object_events(owner_id,occurred_at,anchor)",
    "CREATE INDEX idx_timeline_object_event ON timeline_object_events(event_id)",
    """CREATE TABLE experience_review_previews (
        experience_id TEXT PRIMARY KEY, preview_id TEXT NOT NULL, fingerprint TEXT NOT NULL,
        content TEXT NOT NULL, created_at REAL NOT NULL
    )""",
    """CREATE TRIGGER timeline_index_forget AFTER INSERT ON memory_source_event_tombstones
        BEGIN
            DELETE FROM timeline_object_events WHERE event_id=NEW.event_id;
            DELETE FROM experience_review_previews WHERE experience_id IN
                (SELECT experience_id FROM experience_members WHERE member_type='event' AND member_id=NEW.event_id);
        END""",
    """CREATE TRIGGER timeline_review_withdraw AFTER UPDATE OF structure_revision,decision_revision,status ON experiences
        BEGIN DELETE FROM experience_review_previews WHERE experience_id=NEW.experience_id; END""",
    """CREATE TRIGGER timeline_review_delete AFTER DELETE ON experiences
        BEGIN DELETE FROM experience_review_previews WHERE experience_id=OLD.experience_id; END""",
)
SCHEMA_SQL = ";\n".join(_STATEMENTS) + ";"


def _start_write() -> None:
    # Python SQLite legacy transaction mode does not begin a transaction for DDL.
    # Keep trigger creation and the Alembic version update in the same transaction.
    op.get_bind().exec_driver_sql("UPDATE experiences SET status=status WHERE 0")


def upgrade() -> None:
    _start_write()
    for statement in _STATEMENTS:
        op.get_bind().exec_driver_sql(statement)


def downgrade() -> None:
    _start_write()
    for name in ("timeline_review_delete", "timeline_review_withdraw", "timeline_index_forget"):
        op.get_bind().exec_driver_sql(f"DROP TRIGGER {name}")
    for name in ("experience_review_previews", "timeline_object_events", "timeline_organization"):
        op.get_bind().exec_driver_sql(f"DROP TABLE {name}")
