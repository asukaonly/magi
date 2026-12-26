"""Require a fresh grant for pre-upgrade tasks and retire unbound deliveries."""

from __future__ import annotations

from alembic import op

revision = "v6"
down_revision = "v5"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # A v5 checkpoint never proved the speaker or the intended audience. Preserve
    # historical content and counters, but never mint a grant from persisted data.
    connection = op.get_bind()
    connection.exec_driver_sql("""
        UPDATE background_tasks SET spec_json = json_set(
            spec_json,
            '$.requires_authorization', json('true'),
            '$.allow_memory_lookup', json('false'),
            '$.origin_owner_ref', NULL,
            '$.serial_task_ids', json('[]'),
            '$.execution_preset',
                CASE WHEN json_extract(spec_json, '$.execution_preset') != 'chat'
                     THEN json_extract(spec_json, '$.execution_preset') ELSE 'background' END,
            '$.max_iterations',
                CASE WHEN json_extract(spec_json, '$.max_iterations') > 0
                     THEN json_extract(spec_json, '$.max_iterations') ELSE 50 END,
            '$.timeout_seconds',
                CASE WHEN json_extract(spec_json, '$.timeout_seconds') > 0
                     THEN json_extract(spec_json, '$.timeout_seconds') END
        )
    """)
    # The task row owns history. Completion attempts own only temporary
    # delivery material and must clear it when their claim becomes terminal.
    connection.exec_driver_sql("""
        UPDATE background_task_completion_intents
        SET state = CASE WHEN state = 'handled' THEN 'handled' ELSE 'discarded' END,
            task_json = '{}', intent_json = NULL, composed_body = NULL,
            claim_token = NULL, claimed_at = NULL,
            handled_at = COALESCE(handled_at, CAST(strftime('%s','now') AS REAL))
    """)


def downgrade() -> None:
    # An older executable ignores the authorization boundary on retry.
    if op.get_bind().exec_driver_sql("SELECT 1 FROM background_tasks LIMIT 1").first():
        raise RuntimeError("Cannot downgrade while background task history requires scoped dispatch")
