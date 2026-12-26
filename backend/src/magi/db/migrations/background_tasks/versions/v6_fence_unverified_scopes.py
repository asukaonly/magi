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
    for table, column, prefix in (
        ("background_tasks", "spec_json", "$"),
        ("background_task_completion_intents", "task_json", "$.spec"),
    ):
        connection.exec_driver_sql(f"""
            UPDATE {table} SET {column} = json_set(
                {column},
                '{prefix}.requires_authorization', json('true'),
                '{prefix}.allow_memory_lookup', json('false'),
                '{prefix}.serial_task_ids', json('[]'),
                '{prefix}.execution_preset',
                    CASE WHEN json_extract({column}, '{prefix}.execution_preset') != 'chat'
                         THEN json_extract({column}, '{prefix}.execution_preset') ELSE 'background' END,
                '{prefix}.max_iterations',
                    CASE WHEN json_extract({column}, '{prefix}.max_iterations') > 0
                         THEN json_extract({column}, '{prefix}.max_iterations') ELSE 50 END,
                '{prefix}.timeout_seconds',
                    CASE WHEN json_extract({column}, '{prefix}.timeout_seconds') > 0
                         THEN json_extract({column}, '{prefix}.timeout_seconds') END
            )
        """)
    connection.exec_driver_sql("""
        UPDATE background_task_completion_intents
        SET state = 'discarded', claim_token = NULL, claimed_at = NULL,
            handled_at = CAST(strftime('%s','now') AS REAL)
        WHERE state IN ('pending', 'processing')
    """)


def downgrade() -> None:
    # An older executable ignores the authorization boundary on retry.
    if op.get_bind().exec_driver_sql("SELECT 1 FROM background_tasks LIMIT 1").first():
        raise RuntimeError("Cannot downgrade while background task history requires scoped dispatch")
