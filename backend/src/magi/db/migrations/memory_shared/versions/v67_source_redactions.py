"""Queue previously withdrawn source revisions for cross-store redaction."""

from alembic import op

revision = "v67_source_redactions"
down_revision = "v66_promotion_counter"
branch_labels = None
depends_on = None


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS memory_pending_source_redactions (
    event_id TEXT PRIMARY KEY,
    block_source_item INTEGER NOT NULL CHECK(block_source_item IN (0, 1))
)
"""


def upgrade() -> None:
    db = op.get_bind()
    db.exec_driver_sql(SCHEMA_SQL)
    # Projection-only deletes and explicit re-imports have no durable event
    # barrier. Leave those rows and their original replay policy untouched.
    db.exec_driver_sql("""
        INSERT INTO memory_pending_source_redactions(event_id, block_source_item)
        SELECT r.item_event_id, MAX(CASE WHEN r.ref_type = 'source_item' THEN 1 ELSE 0 END)
        FROM memory_forget_operation_refs AS r
        JOIN memory_forget_operations AS o ON o.operation_id = r.operation_id
        JOIN memory_source_event_tombstones AS t ON t.event_id = r.item_event_id
        WHERE o.selector_kind IN ('source_records', 'known_events', 'entity', 'time_range', 'episode')
          AND r.item_event_id != '' AND r.ref_role = 'barrier'
          AND (
            r.ref_type IN ('source_item', 'idempotency')
            OR (o.selector_kind = 'source_records' AND r.ref_type = 'exact_event')
          )
        GROUP BY r.item_event_id
    """)
    # Stale temporal text can still mention removed members. Stale insight
    # metadata, by contrast, is required by pending correction jobs.
    db.exec_driver_sql("""
        UPDATE summaries
        SET content = '', key_topics = NULL, key_entities = NULL,
            sentiment_summary = NULL, change_and_pattern = NULL,
            generation_prompt = NULL, generation_reason = NULL,
            insight_metadata = NULL, essence_prose = NULL
        WHERE (derivation_state = 'retired' AND source_event_count = 0)
           OR (derivation_state = 'stale' AND summary_type = 'temporal')
    """)


def downgrade() -> None:
    op.drop_table("memory_pending_source_redactions")
