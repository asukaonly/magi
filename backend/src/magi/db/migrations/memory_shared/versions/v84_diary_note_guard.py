"""Withdraw diaries as soon as a note mutation supersedes their evidence."""

from alembic import op

revision = "v84_diary_note_guard"
down_revision = "v83_diary_evidence"
branch_labels = None
depends_on = None

# Keep the old event links for normal cross-store cleanup. Marking the diary
# stale also clears its slices through the summary-state trigger in v83.
_WITHDRAW = """
    UPDATE summaries SET derivation_state='stale'
    WHERE derivation_state='current' AND summary_type='temporal'
      AND CASE WHEN json_valid(insight_metadata)
               THEN json_type(insight_metadata, '$.diary_input_fingerprint')='text' END
      AND summary_id IN (SELECT summary_id FROM summary_event_links WHERE event_id IN ({}))
"""
_INELIGIBLE = """({0}.exclude_from_llm != 0 OR {0}.pending_l1_event_id IS NOT NULL
                  OR {0}.delete_requested_at IS NOT NULL OR {0}.deleted_at IS NOT NULL)"""
_TRIGGER = f"""
    CREATE TRIGGER diary_note_withdrawn
    AFTER UPDATE OF exclude_from_llm, pending_l1_event_id, delete_requested_at, deleted_at, l1_event_id
    ON manual_entries
    WHEN OLD.l1_event_id IS NOT NULL
      AND (NEW.l1_event_id IS NOT OLD.l1_event_id OR {_INELIGIBLE.format("NEW")})
    BEGIN {_WITHDRAW.format("OLD.l1_event_id")}; END
"""
_BACKFILL = _WITHDRAW.format(
    "SELECT n.l1_event_id FROM manual_entries n WHERE n.l1_event_id IS NOT NULL AND " + _INELIGIBLE.format("n")
)
SCHEMA_SQL = _TRIGGER + ";"


def upgrade() -> None:
    db = op.get_bind()
    db.exec_driver_sql(_TRIGGER)
    db.exec_driver_sql(_BACKFILL)


def downgrade() -> None:
    op.get_bind().exec_driver_sql("DROP TRIGGER diary_note_withdrawn")
