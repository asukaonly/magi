"""Retire untraceable diary prose and tie generated episode text to its source diary."""

from alembic import op

revision = "v83_diary_evidence"
down_revision = "v82_task_scope"
branch_labels = None
depends_on = None

# A previous diary could use non-members and even events from adjacent days.
# Reconstructing its sources from the current day's membership would be unsafe.
_UNTRACED = """
    summary_type='temporal' AND (
        insight_key GLOB 'diary-day-*'
        OR CASE WHEN json_valid(insight_metadata)
                THEN json_type(insight_metadata, '$.diary_input_fingerprint')='text' END
    ) AND CASE WHEN json_valid(source_event_ids)
               THEN coalesce(json_array_length(source_event_ids), 0)=0 ELSE 1 END
"""
_CLEAR = "UPDATE episodes SET slice_narrative=NULL, slice_sensory_detail=NULL, diary_summary_id=NULL"
_BY_SOURCE = f"""{_CLEAR} WHERE diary_summary_id IN
    (SELECT summary_id FROM summary_event_links WHERE event_id=NEW.event_id)"""
_TRIGGERS = {
    "diary_summary_retired": f"""
        AFTER UPDATE OF derivation_state, review_state ON summaries
        WHEN NEW.derivation_state!='current' OR NEW.review_state='rejected'
        BEGIN {_CLEAR} WHERE diary_summary_id=OLD.summary_id; END""",
    "diary_summary_deleted": f"""
        AFTER DELETE ON summaries
        BEGIN {_CLEAR} WHERE diary_summary_id=OLD.summary_id; END""",
    # A durable barrier can precede physical cleanup by multiple transactions.
    "diary_source_withdrawn": f"""
        AFTER INSERT ON memory_source_event_tombstones
        BEGIN {_BY_SOURCE}; END""",
    "diary_source_blocked": f"""
        AFTER INSERT ON memory_projection_blocks
        WHEN NEW.block_kind='entity_projection'
          OR (NEW.block_kind='episode_formation' AND NEW.target_id LIKE 'time:%')
        BEGIN {_BY_SOURCE}; END""",
}
_STATEMENTS = (
    "ALTER TABLE episodes ADD COLUMN diary_summary_id TEXT",
    "CREATE INDEX idx_episodes_diary ON episodes(diary_summary_id) WHERE diary_summary_id IS NOT NULL",
    # Only generated diary slices used these columns. Preserve owner annotations.
    f"{_CLEAR} WHERE coalesce(slice_narrative,'')!='' OR coalesce(slice_sensory_detail,'')!=''",
    f"DELETE FROM l3_summaries_fts WHERE summary_id IN (SELECT summary_id FROM summaries WHERE {_UNTRACED})",
    f"DELETE FROM l3_summary_chunks WHERE summary_id IN (SELECT summary_id FROM summaries WHERE {_UNTRACED})",
    f"""UPDATE summaries SET derivation_state='retired', content='', essence_prose=NULL,
               generation_prompt=NULL, embedding_status='disabled', embedding_profile_id=NULL,
               embedding_chunk_count=0, last_embedded_at=NULL,
               insight_metadata=CASE
                   WHEN NOT json_valid(insight_metadata) THEN NULL
                   WHEN json_type(insight_metadata,'$.review_history')='array' THEN
                       json_set(json_remove(insight_metadata, '$.diary_input_fingerprint'), '$.review_history',
                           (SELECT json_group_array(json_remove(value,'$.content','$.source_event_ids'))
                            FROM json_each(insight_metadata, '$.review_history') WHERE type='object'))
                   ELSE json_remove(insight_metadata, '$.diary_input_fingerprint', '$.review_history') END
           WHERE {_UNTRACED}""",
    *(f"CREATE TRIGGER {name} {definition}" for name, definition in _TRIGGERS.items()),
)
SCHEMA_SQL = ";\n".join(_STATEMENTS) + ";"


def upgrade() -> None:
    for statement in _STATEMENTS:
        op.get_bind().exec_driver_sql(statement)


def downgrade() -> None:
    for name in _TRIGGERS:
        op.get_bind().exec_driver_sql(f"DROP TRIGGER {name}")
    op.get_bind().exec_driver_sql("DROP INDEX idx_episodes_diary")
    op.get_bind().exec_driver_sql("ALTER TABLE episodes DROP COLUMN diary_summary_id")
