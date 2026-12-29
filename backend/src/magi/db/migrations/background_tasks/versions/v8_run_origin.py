"""Keep one provable launch origin and retire ambiguous dispatch and delivery."""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from alembic import op

revision = "v8"
down_revision = "v7"
branch_labels = None
depends_on = None

# Frozen v7 mapping. A coarse source alone cannot identify a requester, a
# parent, a scheduler instruction, or a lease.
_SOURCES = {
    "user_message": "user", "user_steer": "user", "user_retract": "user", "external_inbound": "user",
    "scheduled": "schedule", "batch": "rule", "source_event": "rule", "agent_self": "rule",
    "child_run_completed": "rule", "background_resume": "manual",
}


def _verified(spec: dict[str, Any], row: Mapping[str, Any]) -> bool:
    trigger = spec.get("trigger")
    if not isinstance(trigger, dict) or any(
        spec.get(key) != row[key] for key in ("user_id", "session_id", "origin_turn_id")
    ):
        return False
    kind = trigger.get("trigger_type")
    preset = spec.get("execution_preset")
    correlation = trigger.get("correlation", [])
    priority = trigger.get("priority")
    payload = trigger.get("payload", {})
    if (
        not isinstance(kind, str) or kind not in _SOURCES or _SOURCES[kind] != spec.get("trigger_source")
        or trigger.get("requester") != row["user_id"]
        or priority not in ("foreground", "background", "deferred")
        or not isinstance(correlation, list) or any(not isinstance(item, str) for item in correlation)
        or not isinstance(payload, dict) or not isinstance(trigger.get("source_channel"), (str, type(None)))
        or not isinstance(spec.get("allow_memory_lookup"), bool)
        or not isinstance(spec.get("requires_authorization"), bool)
    ):
        return False
    if kind in ("scheduled", "batch"):
        if preset != kind or priority == "foreground" or spec["allow_memory_lookup"]:
            return False
        if kind == "scheduled":
            return correlation == [row["origin_turn_id"]] and bool(row["origin_turn_id"].strip())
        return (
            len(correlation) == 1 and bool(correlation[0].strip())
            and payload.get("lease_owner") == row["task_id"]
        )
    # Child runs and forked commands had no typed parent/command in v7.
    return preset == "background"


def _normalize(spec: dict[str, Any], row: Mapping[str, Any]) -> dict[str, Any]:
    verified = _verified(spec, row)
    spec.pop("trigger_source", None)
    spec.setdefault("model_audience", None)
    if not verified:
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
    return spec


def upgrade() -> None:
    connection = op.get_bind()
    # Read the immutable v7 task alongside each attempt before converting
    # either table. Never restore a frozen message under a different origin.
    for row in connection.exec_driver_sql("""
        SELECT i.task_id, i.attempt_index, i.task_json, i.state,
               t.spec_json, t.user_id, t.session_id, t.origin_turn_id
        FROM background_task_completion_intents i
        LEFT JOIN background_tasks t ON t.task_id = i.task_id
    """).mappings():
        key = (row["task_id"], row["attempt_index"])
        if row["state"] in ("pending", "processing") and row["spec_json"] is not None:
            try:
                task = json.loads(row["task_json"])
            except json.JSONDecodeError:
                task = None
            spec = json.loads(row["spec_json"])
            if (
                isinstance(task, dict) and task.get("task_id") == row["task_id"]
                and task.get("attempt_index") == row["attempt_index"]
                and task.get("status") in ("succeeded", "partial", "cancelled", "failed")
                and isinstance(task.get("result_payload"), dict)
                and all(type(task.get(name)) in (int, float) for name in ("created_at", "updated_at"))
                and task.get("spec") == spec and _verified(spec, row)
            ):
                task["spec"] = _normalize(spec, row)
                connection.exec_driver_sql("""
                    UPDATE background_task_completion_intents SET task_json = ?
                    WHERE task_id = ? AND attempt_index = ?
                """, (json.dumps(task, ensure_ascii=False), *key))
                continue
        connection.exec_driver_sql("""
            UPDATE background_task_completion_intents
            SET state = CASE WHEN state = 'handled' THEN 'handled' ELSE 'discarded' END,
                task_json = '{}', intent_json = NULL, composed_body = NULL,
                claim_token = NULL, claimed_at = NULL,
                handled_at = COALESCE(handled_at, CAST(strftime('%s','now') AS REAL))
            WHERE task_id = ? AND attempt_index = ?
        """, key)
    for row in connection.exec_driver_sql("""
        SELECT task_id, user_id, session_id, origin_turn_id, spec_json FROM background_tasks
    """).mappings():
        spec = _normalize(json.loads(row["spec_json"]), row)
        connection.exec_driver_sql(
            "UPDATE background_tasks SET spec_json = ? WHERE task_id = ?",
            (json.dumps(spec, ensure_ascii=False), row["task_id"]),
        )


def downgrade() -> None:
    if op.get_bind().exec_driver_sql("SELECT 1 FROM background_tasks LIMIT 1").first():
        raise RuntimeError("Cannot downgrade tasks with structured origins")
