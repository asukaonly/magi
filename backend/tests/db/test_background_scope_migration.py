"""A v5 task and its frozen outreach snapshot carry no live authorization."""

from __future__ import annotations

import json
import sqlite3
from unittest.mock import AsyncMock

from alembic import command
import pytest

from magi.agent.background import (
    BackgroundTaskManager, BackgroundTaskSpec, BackgroundTaskStatus, BackgroundTaskStore,
)
from magi.db.runner import MIGRATION_TARGETS, _build_config


@pytest.mark.asyncio
async def test_restart_fences_v5_scope_and_preserves_history_and_budgets(tmp_path):
    path = tmp_path / "background_tasks.db"
    target = next(t for t in MIGRATION_TARGETS if t.name == "background_tasks")
    config = _build_config(target, path)
    command.upgrade(config, "v5")
    # Deliberately author the persisted v5 schema without using the new serializer.
    spec = {
        "user_id": "owner", "session_id": "session", "origin_turn_id": "origin",
        "title": "Title", "goal": "Goal", "execution_preset": "chat", "run_id": "run",
        "agent_run_checkpoint": {"run_id": "run", "messages": ["private"]},
        "max_iterations": 17, "timeout_seconds": 42,
    }
    with sqlite3.connect(path) as db:
        for state in ("pending", "running", "cancelling", "succeeded", "failed"):
            db.execute("""
                INSERT INTO background_tasks(
                    task_id,user_id,session_id,origin_turn_id,title,goal,status,spec_json,
                    created_at,updated_at,summary,task_max_llm_calls,task_llm_calls_used
                ) VALUES (?, 'owner','session','origin','Title','Goal',?,?,1,2,?,23,7)
            """, (state, state, json.dumps(spec), "original answer" if state == "succeeded" else None))
        for index, state in enumerate(("pending", "processing", "handled", "discarded")):
            data = {"task_id": "succeeded", "attempt_index": index, "status": "succeeded", "spec": spec}
            db.execute("""
                INSERT INTO background_task_completion_intents(
                    task_id, attempt_index, task_json, state, created_at, composed_body
                ) VALUES ('succeeded',?,?,?,1,'private delivery')
            """, (index, json.dumps(data), state))

    command.upgrade(config, "head")
    store = BackgroundTaskStore(db_path=str(path))
    run = AsyncMock()
    for _ in range(2):
        manager = BackgroundTaskManager(store=store, run_fn=run)
        await manager.start()
        try:
            assert await store.list_pending_ids() == []
            for key in ("pending", "cancelling", "running", "failed", "succeeded"):
                row = await store.get_task(key)
                assert row.spec.requires_authorization and not row.spec.allow_memory_lookup
                assert row.spec.max_iterations == 17 and row.spec.timeout_seconds == 42
                assert await manager.retry(key) is None
                with pytest.raises(PermissionError):
                    await row.spec.verify_access()
            assert (await store.get_task("pending")).cancel_reason == "authorization_expired"
            assert (await store.get_task("pending")).started_at is None
            assert (await store.get_task("cancelling")).status == BackgroundTaskStatus.CANCELLED
            assert (await store.get_task("running")).error == "backend_restart"
            original = await store.get_task("succeeded")
            assert original.summary == "original answer"
            assert original.spec.agent_run_checkpoint == spec["agent_run_checkpoint"]
            assert len(await store.list_events("pending")) == 1
            assert {c.task.task_id for c in await store.list_pending_completions()} == {
                "pending", "running", "cancelling",
            }
        finally:
            await manager.stop()
    run.assert_not_called()
    with sqlite3.connect(path) as db:
        assert db.execute("""
            SELECT DISTINCT task_max_llm_calls,task_llm_calls_used FROM background_tasks
        """).fetchall() == [(23, 7)]
        snapshots = db.execute("""
            SELECT state,task_json FROM background_task_completion_intents
            WHERE task_id='succeeded' ORDER BY attempt_index
        """).fetchall()
        assert [s for s, _ in snapshots] == ["discarded", "discarded", "handled", "discarded"]
        for _, snapshot in snapshots:
            assert BackgroundTaskSpec.from_dict(json.loads(snapshot)["spec"]).requires_authorization
        db.execute("UPDATE background_tasks SET user_id='other' WHERE task_id='failed'")
    with pytest.raises(ValueError, match="persisted owner"):
        await store.get_task("failed")
    with pytest.raises(RuntimeError, match="Cannot downgrade"):
        command.downgrade(config, "v5")


@pytest.mark.parametrize("value", [0, -1, True, "4", None])
def test_iteration_limit_never_silently_changes_on_restore(value):
    spec = BackgroundTaskSpec(user_id="u", session_id="s", origin_turn_id="t", title="t", goal="g")
    with pytest.raises(ValueError, match="iteration"):
        BackgroundTaskSpec.from_dict({**spec.to_dict(), "max_iterations": value})
