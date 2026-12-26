"""Fence scheduled work whose origin came from mutable target arguments."""

from alembic import op
import sqlalchemy as sa

revision = "v7"
down_revision = "v6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Scope in model-written payloads cannot be promoted to host authorization.
    connection = op.get_bind()
    match = """
        target_type = 'user_agent_task' AND (
            json_type(target_payload, '$.workspace_path') IS NOT NULL
            OR json_type(target_payload, '$.user_id') IS NOT NULL
            OR json_type(target_payload, '$.session_id') IS NOT NULL
            OR json_type(target_payload, '$.allow_memory_lookup') IS NOT NULL
            OR json_type(metadata, '$.owner_kind') = 'agent_created'
        )
    """
    if sa.inspect(connection).has_table("apscheduler_jobs"):
        connection.exec_driver_sql(
            f"DELETE FROM apscheduler_jobs WHERE id IN (SELECT COALESCE(job_id, schedule_id) FROM schedules WHERE {match})"
        )
    connection.exec_driver_sql(f"UPDATE schedules SET enabled = 0, updated_at = updated_at + 1 WHERE {match}")


def downgrade() -> None:
    # No schema change. Re-enabling jobs must remain an explicit user action.
    pass
