"""Tests for background-task bootstrap wiring (Phase 4c)."""

from __future__ import annotations

from unittest.mock import AsyncMock

from magi_plugin_sdk.run_trigger import RunTrigger
from magi.agent.execution.instructions import RunInstructions
from magi.config.models import BackgroundTasksSettings
import pytest

from magi.bootstrap.background_tasks import build_background_task_wiring
from magi.control.session_store import ControlSessionStore


# ----------------------------------------------------------------------
# build_background_task_wiring
# ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_background_wiring_launches_with_shared_store_and_limit(
    runtime_paths_with_schema, monkeypatch
):
    import asyncio
    from _shared.chat_handler import assembled_prompt, chat_context, chat_dependencies
    from magi.agent.task_agents.common import CapabilitySelection, UserMessagePayload
    from magi.agent.task_agents.handlers.contracts import ChatExecutionRequest
    from magi.agent.task_agents.handlers.handlers import AgentRunHandler
    from magi.chat.task_agent.turn_admission_service import ChatTurnAdmissionService
    from magi.config.constants import SYSTEM_PROMPT_CACHE_BOUNDARY
    from magi.context.contracts import PromptPackage
    import magi.bootstrap.background_tasks as bootstrap
    from magi.agent.run_triggers import build_user_message_trigger
    from magi.agent.task_agents.handlers.run_contracts import AgentRun
    from magi.control.cancel import null_cancel_token
    from magi.agent.background.executor import BackgroundTaskRunResult
    from magi.agent.execution.checkpoint import AgentRunCheckpoint
    from magi.agent.execution.reasoning import ReasoningPolicy, ReasoningState

    release, three_started = asyncio.Event(), asyncio.Event()
    active, peak, seen = 0, 0, []

    async def run(task, token):
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        seen.append(task.task_id)
        if active == 3:
            three_started.set()
        try:
            await release.wait()
            return BackgroundTaskRunResult(summary=task.spec.goal)
        finally:
            active -= 1

    monkeypatch.setattr(bootstrap, "build_background_run_fn", lambda **_: run)
    wiring = build_background_task_wiring(
        read_schedule=AsyncMock(return_value=None),
        store_db_path=str(runtime_paths_with_schema.background_tasks_db_path),
        llm_adapter=None,
        llm_pool=None,
        skill_runner=None,
        runtime_trace_store=None,
        chat_task_budget_store=None,
        run_plan_store=ControlSessionStore(),
        settings=BackgroundTasksSettings(max_concurrent=3),
    )
    deps = chat_dependencies()
    deps.context_service.build_prompt_package.return_value = PromptPackage(assembled_prompt(), SYSTEM_PROMPT_CACHE_BOUNDARY)
    handler = AgentRunHandler(deps)
    await wiring.manager.start()
    ids = []
    try:
        for index in range(4):
            policy = ReasoningPolicy()
            checkpoint = AgentRunCheckpoint(
                instructions=RunInstructions(f"goal-{index}"),
                user_id="owner", session_id="session", turn_id=f"turn-{index}",
                requires_authorization=False, allow_memory_lookup=True,
                run_id=f"run-{index}",
                messages=[{"role": "user", "content": f"goal-{index}"}],
                effective_system_prompt=f"system\n{SYSTEM_PROMPT_CACHE_BOUNDARY}",
                iteration=1,
                reasoning_policy=policy,
                reasoning_state=ReasoningState.start(policy),
            )
            trigger = build_user_message_trigger(
                source="api", requester="owner", content=f"goal-{index}", turn_id=f"turn-{index}",
            )
            context = chat_context(
                UserMessagePayload("owner", "session", f"goal-{index}", turn_id=checkpoint.turn_id),
                active_run=AgentRun("session", checkpoint.run_id, root_turn_id=checkpoint.turn_id, trigger=trigger),
            )
            request = await handler.build_request(ChatExecutionRequest(
                mode=None,
                context=context,
                admission=ChatTurnAdmissionService().resolve(context),
                capabilities=CapabilitySelection(),
            ))
            result = await wiring.launch_service.enqueue_from_request(
                request,
                trigger=trigger, checkpoint=checkpoint, cancel_token=null_cancel_token(),
            )
            ids.append(result.task_id)
        await asyncio.wait_for(three_started.wait(), 2)
        assert wiring.manager.active_count() == 3
        assert wiring.manager.store is wiring.store
        rows = [await wiring.store.get_task(task_id) for task_id in ids]
        assert [row.spec.goal for row in rows] == [f"goal-{i}" for i in range(4)]
        release.set()

        rows = await asyncio.gather(*(wiring.manager.await_terminal(task_id, timeout_seconds=3) for task_id in ids))
        assert all(row and row.status.value == "succeeded" for row in rows)
        assert peak == 3
        assert set(seen) == set(ids)
        assert [row.summary for row in rows] == [f"goal-{i}" for i in range(4)]
    finally:
        release.set()
        await wiring.manager.stop()


@pytest.mark.asyncio
async def test_attempt_deadline_covers_waits_and_overrides_the_default(runtime_paths_with_schema, monkeypatch):
    import asyncio
    from magi.scheduler.contracts import (
        ScheduleDefinition, ScheduledExecutionContext, ScheduledTargetState,
        ScheduledTargetType, TriggerDefinition, TriggerType,
    )

    import magi.bootstrap.background_tasks as bootstrap
    from magi.agent.background import BackgroundTaskSpec, BackgroundTaskStatus
    from magi.agent.background.executor import BackgroundTaskRunResult
    from magi.agent.scheduled_agent_task import build_background_spec_from_schedule
    from magi_plugin_sdk.deadline import remaining_seconds

    observed = {}
    cleaned = []

    async def run(task, token):
        observed[task.spec.goal] = remaining_seconds(60)
        if task.spec.goal == "queued":
            return BackgroundTaskRunResult(summary="finished")
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            # Even a task that tries to publish a result after expiry cannot succeed.
            with pytest.raises(asyncio.TimeoutError):
                await task.spec.verify_access()
            cleaned.append(task.spec.goal)
            return BackgroundTaskRunResult(summary="late")

    monkeypatch.setattr(bootstrap, "build_background_run_fn", lambda **_: run)
    schedules = {}

    async def read_schedule(key):
        return schedules.get(key)

    wiring = build_background_task_wiring(
        read_schedule=read_schedule,
        store_db_path=str(runtime_paths_with_schema.background_tasks_db_path),
        llm_adapter=None, llm_pool=None, skill_runner=None, runtime_trace_store=None,
        chat_task_budget_store=None, run_plan_store=ControlSessionStore(),
        settings=BackgroundTasksSettings(max_concurrent=2, default_task_timeout_seconds=2),
    )
    await wiring.manager.start()
    try:
        agent = ScheduledTargetType.USER_AGENT_TASK

        def schedule(key, **limits):
            schedules[key] = ScheduleDefinition(
                schedule_id=key, target_type=agent, target_key=key,
                trigger=TriggerDefinition(TriggerType.INTERVAL, {"seconds": 60}),
                target_payload={"prompt": key, **limits},
            )
            return build_background_spec_from_schedule(ScheduledExecutionContext(
                schedule=schedules[key],
                target_state=ScheduledTargetState(agent, key),
                runtime_dir=runtime_paths_with_schema.background_tasks_db_path.parent,
                triggered_at=1.0,
            ))

        first = await wiring.manager.enqueue(schedule("default"))
        second = await wiring.manager.enqueue(schedule("scheduled", timeout_seconds=1))
        last = await wiring.manager.enqueue(BackgroundTaskSpec(
            trigger=RunTrigger("agent_self", None, "owner", "background"),
            user_id="owner", session_id="session", origin_turn_id="queued", title="queued",
            goal="queued", timeout_seconds=1,
        ))
        for task in (second, first):
            final = await wiring.manager.await_terminal(task.task_id, timeout_seconds=5)
            assert final.status == BackgroundTaskStatus.FAILED and final.error == "timeout"
            assert not final.summary
        final = await wiring.manager.await_terminal(last.task_id, timeout_seconds=5)
        assert final.status == BackgroundTaskStatus.SUCCEEDED
        assert sorted(cleaned) == ["default", "scheduled"]
        assert 1 < observed["default"] <= 2
        assert 0 < observed["scheduled"] <= 1
        assert 0 < observed["queued"] <= 1
        assert remaining_seconds() is None
    finally:
        await wiring.manager.stop()
