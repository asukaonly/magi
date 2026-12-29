"""Retire continuations without individual owner inputs and scoped retry evidence."""
from __future__ import annotations

import json
from typing import Any

from alembic import op

revision = "v9"
down_revision = "v8"
branch_labels = None
depends_on = None


def _verified(spec: dict[str, Any]) -> bool:
    # Neither model history nor newline-separated text can prove inbox boundaries.
    checkpoint = spec.get("agent_run_checkpoint")
    if checkpoint is None:
        return True
    if not isinstance(checkpoint, dict):
        return False
    inputs = checkpoint.get("instructions")
    attempts = checkpoint.get("blocked_attempts")
    return (
        checkpoint.get("run_id") == spec.get("run_id")
        and checkpoint.get("user_id") == spec.get("user_id")
        and checkpoint.get("session_id") == spec.get("session_id")
        and checkpoint.get("turn_id") == spec.get("origin_turn_id")
        and isinstance(inputs, dict)
        and isinstance(inputs.get("initial"), str)
        and type(inputs.get("base_revision")) is int and inputs["base_revision"] >= 0
        and isinstance(inputs.get("follow_ups"), list)
        and all(isinstance(text, str) and text.strip() for text in inputs["follow_ups"])
        and isinstance(attempts, dict)
        and all(scope is None or isinstance(scope, str) for scope in attempts.values())
    )


def upgrade() -> None:
    connection = op.get_bind()
    # An attempt can still hold a private copy of an earlier checkpoint even
    # after the current task has been retired. Check both copies independently.
    for row in connection.exec_driver_sql("""
        SELECT i.task_id, i.attempt_index, i.task_json, t.spec_json
        FROM background_task_completion_intents i
        LEFT JOIN background_tasks t ON t.task_id = i.task_id
    """).mappings():
        spec = json.loads(row["spec_json"]) if row["spec_json"] is not None else None
        try:
            task = json.loads(row["task_json"])
        except json.JSONDecodeError:
            task = None
        snapshot = task.get("spec") if isinstance(task, dict) else None
        if (
            isinstance(task, dict) and task.get("task_id") == row["task_id"]
            and task.get("attempt_index") == row["attempt_index"]
            and isinstance(snapshot, dict) and snapshot == spec and _verified(snapshot)
        ):
            continue
        connection.exec_driver_sql("""
            UPDATE background_task_completion_intents
            SET state = CASE WHEN state = 'handled' THEN 'handled' ELSE 'discarded' END,
                task_json = '{}', intent_json = NULL, composed_body = NULL,
                claim_token = NULL, claimed_at = NULL,
                handled_at = COALESCE(handled_at, CAST(strftime('%s','now') AS REAL))
            WHERE task_id = ? AND attempt_index = ?
        """, (row["task_id"], row["attempt_index"]))

    for row in connection.exec_driver_sql("""
        SELECT task_id, user_id, spec_json FROM background_tasks
        WHERE json_extract(spec_json, '$.agent_run_checkpoint') IS NOT NULL
    """).mappings():
        spec = json.loads(row["spec_json"])
        if _verified(spec):
            continue
        spec.update(
            trigger={
                "trigger_type": "unverified", "priority": "deferred", "requester": row["user_id"],
                "source_channel": None, "correlation": [], "payload": {}, "ingress": None,
            },
            requires_authorization=True,
            allow_memory_lookup=False,
            origin_owner_ref=None,
            model_audience=None,
            agent_run_checkpoint=None,
        )
        connection.exec_driver_sql(
            "UPDATE background_tasks SET spec_json = ? WHERE task_id = ?",
            (json.dumps(spec, ensure_ascii=False), row["task_id"]),
        )


def downgrade() -> None:
    if op.get_bind().exec_driver_sql("SELECT 1 FROM background_tasks LIMIT 1").first():
        raise RuntimeError("Cannot downgrade tasks after retiring unverified continuation inputs")
