"""A v7 coarse source must never become proof of an interactive grant."""
from __future__ import annotations

import json
import sqlite3
from unittest.mock import AsyncMock

import pytest
from alembic import command

from magi.agent.background import BackgroundTaskManager, BackgroundTaskStatus, BackgroundTaskStore
from magi.agent.background.presentation import BackgroundTaskView
from magi.db.runner import MIGRATION_TARGETS, _build_config


def _v7(key):
    source, kind, preset, priority = "user", "user_message", "background", "foreground"
    correlation, payload = [], {}
    if key.startswith("scheduled"):
        source, kind, preset, priority = "schedule", "scheduled", "scheduled", "background"
        correlation = ["origin" if key == "scheduled" else "another"]
        payload = {"cadence": "once", "revision": 1}
    if key.startswith("batch"):
        source, kind, preset, priority = "rule", "batch", "batch", "background"
        correlation, payload = ["job"], {"lease_owner": "batch"}
    if key == "child":
        preset = "child_explore"
    trigger = {
        "trigger_type": kind, "priority": priority, "requester": "owner", "source_channel": None,
        "correlation": correlation, "payload": payload, "ingress": None,
    }
    if key == "wrong_owner":
        trigger["requester"] = "guest"
    if key in ("requester", "priority"):
        trigger.pop(key)
    return {
        "user_id": "owner", "session_id": "session", "origin_turn_id": "origin", "title": "T",
        "goal": "private", "execution_preset": preset, "run_id": key, "serial_task_ids": [],
        "requires_authorization": False, "allow_memory_lookup": preset == "background",
        "max_iterations": None, "trigger_source": "manual" if key == "contradiction" else source,
        "trigger": None if key == "coarse" else trigger,
    }


@pytest.mark.asyncio
async def test_both_persisted_origins_change_together_without_granting_access(tmp_path):
    path = tmp_path / "background_tasks.db"
    cfg = _build_config(next(t for t in MIGRATION_TARGETS if t.name == "background_tasks"), path)
    command.upgrade(cfg, "v7")
    valid = ("chat", "scheduled", "batch", "snapshot")
    unverified = ("coarse", "requester", "priority", "wrong_owner", "child", "contradiction", "batch_lease", "scheduled_id")
    with sqlite3.connect(path) as db:
        for key in valid + unverified:
            spec = _v7(key)
            db.execute("""
                INSERT INTO background_tasks(
                    task_id,user_id,session_id,origin_turn_id,title,goal,status,spec_json,
                    created_at,updated_at,task_max_llm_calls,task_llm_calls_used
                ) VALUES (?, 'owner','session','origin','T','private',?,?,1,2,25,8)
            """, (key, "succeeded" if key in valid else "pending", json.dumps(spec)))
            if key == "snapshot":
                spec["trigger"]["requester"] = "another"
            data = {"task_id": key, "attempt_index": 0, "status": "succeeded", "result_payload": {}, "created_at": 1, "updated_at": 2, "spec": spec}
            db.execute("""
                INSERT INTO background_task_completion_intents(
                    task_id, attempt_index, task_json, state, created_at, intent_json, composed_body, claim_token
                ) VALUES (?,0,?,'pending',1,'{}','previous answer','token')
            """, (key, json.dumps(data)))
    command.upgrade(cfg, "head")
    store = BackgroundTaskStore(db_path=str(path))
    run = AsyncMock()
    manager = BackgroundTaskManager(store=store, run_fn=run)
    await manager.start()
    try:
        for key in unverified:
            task = await store.get_task(key)
            assert task.spec.trigger.trigger_type == "unverified"
            assert not task.spec.origin_matches and not task.spec.allow_memory_lookup
            assert task.status == BackgroundTaskStatus.CANCELLED and not task.started_at
            assert await manager.retry(key) is None
            view = BackgroundTaskView.from_task(task, can_retry=manager.can_retry(task))
            assert view.cancel_reason == "origin_review" and not view.spec.goal and not view.can_retry
        for key in valid:
            task = await store.get_task(key)
            assert task.spec.origin_matches and task.spec.interactive_request == (key in ("chat", "snapshot"))
        completions = await store.list_pending_completions()
        assert {c.task.task_id for c in completions} == {"chat", "scheduled", "batch"}
        assert all(c.task.spec.origin_matches and c.composed_body == "previous answer" for c in completions)
    finally:
        await manager.stop()
    run.assert_not_called()
    with sqlite3.connect(path) as db:
        assert db.execute("""
            SELECT DISTINCT task_max_llm_calls,task_llm_calls_used FROM background_tasks
        """).fetchall() == [(25, 8)]
        assert not db.execute("""
            SELECT task_id FROM background_tasks WHERE instr(spec_json,'trigger_source')
            UNION SELECT task_id FROM background_task_completion_intents WHERE instr(task_json,'trigger_source')
        """).fetchall()
        assert db.execute("""
            SELECT DISTINCT task_json,intent_json,composed_body,claim_token
            FROM background_task_completion_intents WHERE state='discarded'
        """).fetchall() == [("{}", None, None, None)]
