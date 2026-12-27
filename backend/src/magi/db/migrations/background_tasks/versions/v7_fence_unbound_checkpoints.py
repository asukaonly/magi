"""Retire private continuations that have no matching chat budget."""

from alembic import op

revision = "v7"
down_revision = "v6"
branch_labels = None
depends_on = None

_UNBOUND = """
    json_extract(spec_json, '$.agent_run_checkpoint') IS NOT NULL AND (
        json_extract(spec_json, '$.task_budget_root_turn_id') IS NOT origin_turn_id
        OR trim(origin_turn_id) = ''
        OR json_extract(spec_json, '$.task_budget_root_task_id') IS NOT NULL
    )
"""


def upgrade() -> None:
    # A historical run id or origin never grants authority to draw on a chat turn.
    # Scrub delivery snapshots first so the operation remains safe to repeat.
    connection = op.get_bind()
    connection.exec_driver_sql(f"""
        UPDATE background_task_completion_intents
        SET state = CASE WHEN state = 'handled' THEN 'handled' ELSE 'discarded' END,
            task_json = '{{}}', intent_json = NULL, composed_body = NULL,
            claim_token = NULL, claimed_at = NULL,
            handled_at = COALESCE(handled_at, CAST(strftime('%s','now') AS REAL))
        WHERE task_id IN (SELECT task_id FROM background_tasks WHERE {_UNBOUND})
    """)
    connection.exec_driver_sql(f"""
        UPDATE background_tasks
        SET spec_json = json_set(
            spec_json, '$.requires_authorization', json('true'),
            '$.allow_memory_lookup', json('false'), '$.origin_owner_ref', NULL,
            '$.agent_run_checkpoint', NULL, '$.task_budget_root_turn_id', NULL,
            '$.task_budget_root_task_id', NULL
        )
        WHERE {_UNBOUND}
    """)


def downgrade() -> None:
    if op.get_bind().exec_driver_sql("""
        SELECT 1 FROM background_tasks
        WHERE json_extract(spec_json, '$.max_iterations') IS NULL
           OR json_extract(spec_json, '$.task_budget_root_task_id') IS NOT NULL
        LIMIT 1
    """).first():
        raise RuntimeError("Cannot downgrade while background tasks require shared budget policy")
