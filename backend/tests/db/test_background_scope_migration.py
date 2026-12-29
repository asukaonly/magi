"""A v5 task and its frozen outreach snapshot carry no live authorization."""

from __future__ import annotations

import json
import sqlite3
from unittest.mock import AsyncMock

from alembic import command
import pytest

from magi_plugin_sdk.run_trigger import RunTrigger
from magi.agent.budget_root import TaskBudgetRoot

from magi.agent.background import (
    BackgroundTaskManager, BackgroundTaskSpec, BackgroundTaskStatus, BackgroundTaskStore,
)
from magi.agent.execution.checkpoint import AgentRunCheckpoint
from magi.agent.execution.instructions import RunInstructions
from magi.agent.execution.reasoning import ReasoningPolicy, ReasoningState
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
            assert original.spec.agent_run_checkpoint is None
            assert original.spec.budget_root is None
            assert len(await store.list_events("pending")) == 1
            assert not await store.list_pending_completions()
        finally:
            await manager.stop()
    run.assert_not_called()
    with sqlite3.connect(path) as db:
        assert db.execute("""
            SELECT DISTINCT task_max_llm_calls,task_llm_calls_used FROM background_tasks
        """).fetchall() == [(23, 7)]
        snapshots = db.execute("""
            SELECT state,task_json,intent_json,composed_body FROM background_task_completion_intents
            WHERE task_id='succeeded' ORDER BY attempt_index
        """).fetchall()
        assert [row[0] for row in snapshots] == ["discarded", "discarded", "handled", "discarded"]
        assert all(row[1:] == ("{}", None, None) for row in snapshots)
        db.execute("UPDATE background_tasks SET user_id='other' WHERE task_id='failed'")
    with pytest.raises(ValueError, match="persisted owner"):
        await store.get_task("failed")
    with pytest.raises(RuntimeError, match="Cannot downgrade"):
        command.downgrade(config, "v5")


@pytest.mark.parametrize("value", [0, -1, True, "4", 1.5])
def test_iteration_limit_never_silently_changes_on_restore(value):
    spec = BackgroundTaskSpec(trigger=RunTrigger("agent_self", None, "u", "background"), user_id="u", session_id="s", origin_turn_id="t", title="t", goal="g")
    with pytest.raises(ValueError, match="iteration"):
        BackgroundTaskSpec.from_dict({**spec.to_dict(), "max_iterations": value})

def test_unset_iteration_limit_round_trips_without_adding_a_step_cap():
    spec = BackgroundTaskSpec(trigger=RunTrigger("agent_self", None, "u", "background"), user_id="u", session_id="s", origin_turn_id="t", title="t", goal="g")
    assert spec.max_iterations is None
    assert BackgroundTaskSpec.from_dict(spec.to_dict()).max_iterations is None


def _checkpoint():
    policy = ReasoningPolicy()
    return AgentRunCheckpoint(
        run_id="r", user_id="u", session_id="s", turn_id="t", messages=[{"role": "user", "content": "private"}],
        effective_system_prompt="", iteration=2, reasoning_policy=policy, reasoning_state=ReasoningState.start(policy),
        instructions=RunInstructions("first\ninput", 4, ("follow up",)), blocked_attempts={"one": None, "two": "scope"},
        requires_authorization=False, allow_memory_lookup=True,
    ).to_dict()


@pytest.mark.asyncio
async def test_fence_only_unbound_handoffs_and_their_frozen_replies(tmp_path):
    path = tmp_path / "background_tasks.db"
    target = next(t for t in MIGRATION_TARGETS if t.name == "background_tasks")
    config = _build_config(target, path)
    command.upgrade(config, "v6")
    checkpoint = _checkpoint()
    spec = BackgroundTaskSpec(
        trigger=RunTrigger("agent_self", None, "u", "background"),
        user_id="u", session_id="s", origin_turn_id="t", title="t", goal="g", run_id="r",
        budget_root=TaskBudgetRoot("chat", "t"), agent_run_checkpoint=checkpoint, max_iterations=27,
    ).to_dict()
    spec.pop("model_audience")
    spec["trigger_source"] = "rule"
    with sqlite3.connect(path) as db:
        for key, root in (("missing", None), ("other", "other"), ("bound", "t")):
            stored = {**spec, "task_budget_root_turn_id": root}
            db.execute("""
                INSERT INTO background_tasks(
                    task_id,user_id,session_id,origin_turn_id,title,goal,status,spec_json,
                    created_at,updated_at,summary,task_max_llm_calls,task_llm_calls_used
                ) VALUES (?, 'u','s','t','t','g','succeeded',?,1,2,'result',41,11)
            """, (key, json.dumps(stored)))
            db.execute("""
                INSERT INTO background_task_completion_intents(
                    task_id, attempt_index, task_json, state, created_at, composed_body
                ) VALUES (?,0,?, 'processing',1,'reply')
            """, (key, json.dumps({"task_id": key, "attempt_index": 0, "status": "succeeded", "result_payload": {}, "created_at": 1, "updated_at": 2, "spec": stored})))

    command.upgrade(config, "head")
    store = BackgroundTaskStore(db_path=str(path))
    bound = await store.get_task("bound")
    assert bound.spec.agent_run_checkpoint == checkpoint
    assert bound.spec.budget_root == TaskBudgetRoot("chat", "t")
    for key in ("missing", "other"):
        row = await store.get_task(key)
        assert row.summary == "result" and row.spec.max_iterations == 27
        assert row.spec.agent_run_checkpoint is None and row.spec.budget_root is None
        assert row.spec.requires_authorization and not row.spec.allow_memory_lookup
        with pytest.raises(PermissionError):
            await row.spec.verify_access()
    with sqlite3.connect(path) as db:
        assert db.execute("""
            SELECT DISTINCT task_max_llm_calls, task_llm_calls_used FROM background_tasks
        """).fetchall() == [(41, 11)]
        assert db.execute("""
            SELECT state, composed_body FROM background_task_completion_intents WHERE task_id='bound'
        """).fetchone() == ("processing", "reply")
        assert db.execute("""
            SELECT DISTINCT state, task_json, composed_body
            FROM background_task_completion_intents WHERE task_id!='bound'
        """).fetchall() == [("discarded", "{}", None)]


@pytest.mark.asyncio
async def test_v8_cannot_infer_instruction_boundaries_or_replay_old_deliveries(tmp_path):
    path = tmp_path / "background_tasks.db"
    target = next(t for t in MIGRATION_TARGETS if t.name == "background_tasks")
    config = _build_config(target, path)
    command.upgrade(config, "v8")
    spec = BackgroundTaskSpec(
        trigger=RunTrigger("user_message", None, "u", "foreground"),
        user_id="u", session_id="s", origin_turn_id="t", title="t", goal="g", run_id="r",
        budget_root=TaskBudgetRoot("chat", "t"), agent_run_checkpoint=_checkpoint(),
    )
    invalid = ("old", "attempts", "blank", "revision", "owner", "scope")
    with sqlite3.connect(path) as db:
        for key in (*invalid, "current", "stale_message"):
            stored = spec.to_dict()
            checkpoint = stored["agent_run_checkpoint"]
            if key == "old":
                checkpoint.pop("instructions")
                checkpoint.update(owner_input="first\ninput\nfollow up", active_instruction_count=2, instruction_version=5)
            elif key == "attempts":
                checkpoint["failed_tool_call_fingerprints"] = list(checkpoint.pop("blocked_attempts"))
            elif key == "blank":
                checkpoint["instructions"]["follow_ups"] = [" "]
            elif key == "revision":
                checkpoint["instructions"]["base_revision"] = False
            elif key == "owner":
                checkpoint["user_id"] = "another"
            elif key == "scope":
                checkpoint["blocked_attempts"] = {"two": []}
            db.execute("""
                INSERT INTO background_tasks(
                    task_id,user_id,session_id,origin_turn_id,title,goal,status,spec_json,
                    created_at,updated_at,summary,task_max_llm_calls,task_llm_calls_used
                ) VALUES (?, 'u','s','t','t','g',?,?,1,2,'summary',41,11)
            """, (key, "pending" if key in invalid else "succeeded", json.dumps(stored)))
            if key == "stale_message":
                checkpoint.pop("instructions")
            frozen = {
                "task_id": key, "attempt_index": 0, "status": "succeeded", "spec": stored,
                "result_payload": {}, "created_at": 1, "updated_at": 2,
            }
            db.execute("""
                INSERT INTO background_task_completion_intents(
                    task_id, attempt_index, task_json, state, created_at, intent_json, composed_body, claim_token
                ) VALUES (?,0,?, 'pending',1,'{}','reply','claim')
            """, (key, json.dumps(frozen)))

    command.upgrade(config, "head")
    store = BackgroundTaskStore(db_path=str(path))
    run = AsyncMock()
    manager = BackgroundTaskManager(store=store, run_fn=run)
    await manager.start()
    try:
        for key in invalid:
            task = await store.get_task(key)
            assert task.status == BackgroundTaskStatus.CANCELLED and not task.started_at
            assert task.spec.trigger.trigger_type == "unverified" and not task.spec.allow_memory_lookup
            assert task.spec.agent_run_checkpoint is None and await manager.retry(key) is None
            assert task.spec.budget_root == TaskBudgetRoot("chat", "t")
        for key in ("current", "stale_message"):
            live = await store.get_task(key)
            assert live.spec.origin_matches and live.summary == "summary"
            resumed = AgentRunCheckpoint.from_dict(live.spec.agent_run_checkpoint)
            assert resumed.instructions == RunInstructions("first\ninput", 4, ("follow up",))
            assert resumed.blocked_attempts == {"one": None, "two": "scope"}
        assert [item.task.task_id for item in await store.list_pending_completions()] == ["current"]
    finally:
        await manager.stop()
    run.assert_not_called()
    with sqlite3.connect(path) as db:
        assert db.execute("""
            SELECT DISTINCT task_max_llm_calls,task_llm_calls_used FROM background_tasks
        """).fetchall() == [(41, 11)]
        assert db.execute("""
            SELECT DISTINCT state,task_json,intent_json,composed_body,claim_token
            FROM background_task_completion_intents WHERE task_id != 'current'
        """).fetchall() == [("discarded", "{}", None, None, None)]
