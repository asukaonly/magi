from magi_plugin_sdk.run_trigger import RunTrigger
from magi.db.runner import run_upgrade_database
import time
from types import SimpleNamespace

import pytest

from magi.agent.background import BackgroundTaskSpec, BackgroundTaskStatus
from magi.agent.batch.contracts import BatchItemStatus, BatchJobStatus, BatchRunIdentity
from magi.agent.batch.driver import BatchDriver
from magi.agent.batch.store import BatchStore
from magi.agent.batch.tool_selection import (
    BatchToolSelectionError,
    default_batch_tool_names,
)


@pytest.fixture
def store(tmp_path):
    db = tmp_path / "batch.db"
    run_upgrade_database("batch", db)
    return BatchStore(db_path=str(db))


async def _job(store, n, **over):
    handler_config = over.pop("handler_config", {"prompt": "PROMPT-X"})
    job = await store.create_job(
        title="movies", owner="alice", origin_session_id="s", origin_turn_id="u",
        handler_config=handler_config, seed_spec=over.pop("seed_spec", {}), **over,
    )
    await store.add_items(job.job_id, [{"path": f"/{i}.mkv"} for i in range(n)])
    await store.set_job_status(job.job_id, BatchJobStatus.RUNNING)
    return await store.get_job(job.job_id)


class _FakeToolRegistry:
    def __init__(self, *extra_tools: str) -> None:
        self._tools = set(default_batch_tool_names()) | set(extra_tools)

    @staticmethod
    def resolve_tool_name(tool_name: str) -> str:
        return tool_name

    def get_tool(self, tool_name: str):
        return object() if tool_name in self._tools else None

    @staticmethod
    def is_skill(_skill_name: str) -> bool:
        return False


def _driver(manager, store, *, registry=None):
    return BatchDriver(
        manager,
        tool_registry=registry or _FakeToolRegistry(),
        store_factory=lambda: store,
    )


@pytest.mark.asyncio
async def test_kickoff_builds_correct_spec(store):
    job = await _job(store, 5, batch_size=2)
    enqueued = []

    class FakeManager:
        accepting_work = True
        max_concurrent = 4

        async def enqueue(self, spec, *, task_id):
            enqueued.append(spec)

    driver = _driver(FakeManager(), store)
    n = await driver.kickoff(job.job_id)

    assert n == 1  # default concurrency=1 → effective_N = min(1, 4-1) = 1 run
    assert len(enqueued) == 1
    spec = enqueued[0]
    assert "PROMPT-X" in spec.goal  # handler prompt injected
    assert job.job_id in spec.goal  # job_id for the write-back tool
    assert "batch_item_update" in spec.selected_tools  # write-back tool present
    assert spec.execution_preset == "batch"
    assert "file_read" in spec.selected_tools
    assert not set(spec.selected_tools) & {"bash", "powershell"}
    assert spec.user_id == "alice"  # identity from job
    # ADR-0004 P3: batch also speaks RunTrigger (additive).
    assert spec.trigger is not None
    assert spec.trigger.trigger_type == "batch"
    assert spec.trigger.requester == "alice"
    assert spec.trigger.correlation == [job.job_id]
    assert len(await store.list_by_status(job.job_id, BatchItemStatus.RUNNING)) == 2

    for item in await store.list_by_status(job.job_id, BatchItemStatus.RUNNING):
        assert item.item_id in spec.goal


@pytest.mark.asyncio
async def test_on_terminal_ignores_forged_batch_markers_without_persisted_identity(store):
    from unittest.mock import Mock, AsyncMock

    job = await _job(store, 2)
    items = await store.list_by_status(job.job_id, BatchItemStatus.PENDING)
    factory = Mock(return_value=store)
    manager = SimpleNamespace(enqueue=AsyncMock(), max_concurrent=4)
    driver = BatchDriver(manager, tool_registry=_FakeToolRegistry(), store_factory=factory)
    spec = BackgroundTaskSpec(
        trigger=RunTrigger("agent_self", None, "alice", "background"),
        user_id="alice",
        session_id="s",
        origin_turn_id="t",
        title="Explain a field",
        goal=f"BATCH_JOB_ID: {job.job_id}\nBATCH_LEASE_OWNER: real-looking-owner",
    )
    await driver.on_terminal(SimpleNamespace(spec=spec))
    factory.assert_not_called()
    manager.enqueue.assert_not_awaited()
    assert await store.list_by_status(job.job_id, BatchItemStatus.PENDING) == items
    assert (await store.get_job(job.job_id)).status == BatchJobStatus.RUNNING


class _Mgr:
    accepting_work = True

    async def get_task(self, task_id):
        return None

    def __init__(self, max_concurrent=4):
        self.max_concurrent = max_concurrent
        self.enqueued = []
    async def enqueue(self, spec, *, task_id):
        self.enqueued.append(spec)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "global_cap,requested,expected", [(None, 10, 1), (1, 10, 1), (4, 10, 3), (5, 10, 4), (4, 2, 2)]
)
async def test_kickoff_respects_configured_pool_and_requested_concurrency(
    store, global_cap, requested, expected, runtime_paths_with_schema
):
    from unittest.mock import AsyncMock
    from magi.agent.background import BackgroundTaskAdmissionBlockedError, BackgroundTaskManager, BackgroundTaskStore
    from magi.config.models import BackgroundTasksSettings

    settings = (
        BackgroundTasksSettings()
        if global_cap is None
        else BackgroundTasksSettings(max_concurrent=global_cap)
    )
    if global_cap is None:
        assert settings.max_concurrent == 2
    manager = BackgroundTaskManager(
        store=BackgroundTaskStore(db_path=str(runtime_paths_with_schema.background_tasks_db_path)),
        run_fn=AsyncMock(), settings=settings,
    )
    manager.enqueue = AsyncMock()
    job = await _job(store, 20, batch_size=2, concurrency=requested)
    driver = _driver(manager, store)
    with pytest.raises(BackgroundTaskAdmissionBlockedError):
        await driver.kickoff(job.job_id)
    assert not await store.lease_owners(job.job_id)
    await manager.start()
    try:
        assert await driver.kickoff(job.job_id) == expected
    finally:
        await manager.stop()
    assert manager.enqueue.await_count == expected
    running = await store.list_by_status(job.job_id, BatchItemStatus.RUNNING)
    assert len(running) == 2 * expected
    identities = [
        BatchRunIdentity.from_trigger(call.args[0].trigger)
        for call in manager.enqueue.await_args_list
    ]
    assert {identity.job_id for identity in identities} == {job.job_id}
    assert len({identity.lease_owner for identity in identities}) == expected
    assert {item.lease_owner for item in running} == {
        identity.lease_owner for identity in identities
    }


@pytest.mark.asyncio
async def test_resume_running_jobs_refills(store):
    job = await _job(store, 6, batch_size=2, concurrency=2)
    await store.set_job_status(job.job_id, BatchJobStatus.RUNNING)
    # simulate a crash mid-run: 2 items 'running' with a NON-expired lease
    # (a fresh lease taken just before the crash — the realistic case). Lease at
    # the real wall-clock now with the full TTL so the expiry is genuinely in the
    # FUTURE relative to resume's _now_ms() — i.e. reconcile_scan would NOT reclaim
    # it. Only a missing durable owner permits re-dispatch.
    await store.lease_next_batch(job.job_id, limit=2, lease_owner="dead", now_ms=int(time.time()*1000))
    mgr = _Mgr(max_concurrent=4)
    d = _driver(mgr, store)
    n = await d.resume_running_jobs()
    assert n == 1                              # one RUNNING job resumed
    assert len(mgr.enqueued) >= 1              # refilled at least one run despite non-expired lease
    # The orphaned items (their run died with the process) must be re-driven, NOT
    # left stranded under the dead lease. With reconcile-only resume the non-expired
    # lease is never reclaimed, so these 2 stay 'running' under lease_owner='dead'
    # forever. A missing durable owner can be released immediately.
    leftover_dead = [
        i for i in await store.list_by_status(job.job_id, BatchItemStatus.RUNNING)
        if i.lease_owner == "dead"
    ]
    assert leftover_dead == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "requested_tool",
    [
        "missing-tool",
        "bash", "powershell",
    ],
)
async def test_kickoff_rejects_invalid_tools_before_leasing(
    store,
    requested_tool,
):
    job = await _job(
        store,
        2,
        handler_config={"prompt": "PROMPT-X", "tools": [requested_tool]},
    )
    manager = _Mgr(max_concurrent=4)

    with pytest.raises(BatchToolSelectionError, match=requested_tool):
        await _driver(manager, store).kickoff(job.job_id)

    assert (await store.get_job(job.job_id)).status == BatchJobStatus.FAILED
    assert len(await store.list_by_status(job.job_id, BatchItemStatus.PENDING)) == 2
    assert manager.enqueued == []


@pytest.mark.asyncio
async def test_resume_rejects_stale_unavailable_tool_and_continues(store):
    job = await _job(
        store,
        2,
        handler_config={"prompt": "PROMPT-X", "tools": ["removed-plugin-tool"]},
    )
    await store.set_job_status(job.job_id, BatchJobStatus.RUNNING)
    healthy = await _job(store, 2, batch_size=1)
    await store.set_job_status(healthy.job_id, BatchJobStatus.RUNNING)
    manager = _Mgr(max_concurrent=4)

    resumed = await _driver(manager, store).resume_running_jobs()

    assert resumed == 1
    assert (await store.get_job(job.job_id)).status == BatchJobStatus.FAILED
    assert len(manager.enqueued) == 1
    assert BatchRunIdentity.from_trigger(manager.enqueued[0].trigger).job_id == healthy.job_id
    assert len(await store.list_by_status(job.job_id, BatchItemStatus.PENDING)) == 2
    assert len(await store.list_by_status(healthy.job_id, BatchItemStatus.RUNNING)) == 1


@pytest.mark.asyncio
async def test_terminal_uses_persisted_trigger_despite_goal_markers(store):
    job = await _job(store, 4, batch_size=1, concurrency=2, handler_config={
        "prompt": "BATCH_JOB_ID: wrong-job\nBATCH_LEASE_OWNER: wrong-owner",
    })
    manager = _Mgr()
    driver = _driver(manager, store)
    await driver.kickoff(job.job_id)
    first, sibling = manager.enqueued
    restored = BackgroundTaskSpec.from_dict(first.to_dict())
    first_identity = BatchRunIdentity.from_trigger(restored.trigger)
    sibling_identity = BatchRunIdentity.from_trigger(sibling.trigger)
    assert first_identity.job_id == job.job_id
    assert first_identity.lease_owner != sibling_identity.lease_owner

    terminal = SimpleNamespace(
        spec=restored, task_id=first_identity.lease_owner, status=BackgroundTaskStatus.FAILED, error="timeout",
    )
    await driver.on_terminal(terminal)
    await driver.on_terminal(terminal)

    running = await store.list_by_status(job.job_id, BatchItemStatus.RUNNING)
    owners = {item.lease_owner for item in running}
    assert first_identity.lease_owner not in owners
    assert sibling_identity.lease_owner in owners
    assert len(manager.enqueued) == 3


@pytest.mark.asyncio
async def test_batch_workspace_remains_bound_to_persisted_seed(store, tmp_path):
    root = tmp_path.resolve() / "workspace"
    root.mkdir()
    job = await _job(store, 1, seed_spec={"source": "fs", "root": str(root)})
    manager = _Mgr()
    driver = _driver(manager, store)
    assert await driver.kickoff(job.job_id) == 1
    spec = manager.enqueued[0]
    assert spec.workspace_path == str(root)
    task = SimpleNamespace(task_id=BatchRunIdentity.from_trigger(spec.trigger).lease_owner, spec=spec)
    await driver.verify_lease(task)
    root.rename(tmp_path / "original")
    root.symlink_to(tmp_path, target_is_directory=True)
    with pytest.raises(PermissionError, match="workspace"):
        await driver.verify_lease(task)

@pytest.mark.asyncio
async def test_handler_and_retry_debit_the_original_manifest(store, monkeypatch):
    from magi.agent.background import BackgroundTask
    from magi.agent.background.launch import build_background_run_fn
    from magi.agent.execution.function_calling import ExecutionOutcome
    from magi.agent.execution.task_budget import consume_task_llm_calls, current_task_budget
    from magi.bootstrap import background_tasks as bootstrap
    from magi.control.cancel import null_cancel_token
    from magi.control.session_store import ControlSessionStore

    monkeypatch.setattr(bootstrap, "default_batch_store", lambda: store)
    grants = []

    async def run(request):
        grants.append(current_task_budget().max_llm_calls)
        await consume_task_llm_calls()
        return ExecutionOutcome(
            status="completed", delivery_status="completed", content="No reported updates", iterations=1,
        )

    run_fn = build_background_run_fn(
        function_calling_orchestrator=SimpleNamespace(run=run), run_plan_store=ControlSessionStore(),
        batch_budget_provider=bootstrap._batch_budget,
    )
    tasks = []

    async def enqueue(spec, *, task_id):
        tasks.append(BackgroundTask.new(spec, task_id=task_id))

    driver = _driver(SimpleNamespace(accepting_work=True, max_concurrent=3, enqueue=enqueue), store)
    job = await _job(store, 1, max_attempts=2)
    await driver.kickoff(job.job_id)
    for _ in range(2):
        task = tasks.pop()
        await driver.verify_lease(task)
        await run_fn(task, null_cancel_token())
        task.status = BackgroundTaskStatus.FAILED
        await driver.on_terminal(task)
    assert grants == [30, 29]
    assert not tasks
    manifest = await store.get_job(job.job_id)
    assert manifest.status is BatchJobStatus.FAILED
    assert (manifest.max_llm_calls, manifest.llm_calls) == (30, 2)

@pytest.mark.asyncio
@pytest.mark.parametrize("reason", ["daily_background_token_budget_exceeded", "background_usage_unknown"])
async def test_daily_budget_pauses_the_job_without_spending_item_attempts(store, reason):
    from magi.agent.background import BackgroundTask

    tasks = []

    async def enqueue(spec, *, task_id):
        tasks.append(BackgroundTask.new(spec, task_id=task_id))

    driver = _driver(SimpleNamespace(max_concurrent=2, accepting_work=True, enqueue=enqueue), store)
    job = await _job(store, 1)
    await driver.kickoff(job.job_id)
    task = tasks.pop()
    task.status = BackgroundTaskStatus.FAILED
    task.error = reason
    await driver.on_terminal(task)
    assert not tasks
    assert (await store.get_job(job.job_id)).status is BatchJobStatus.PAUSED
    item, = await store.list_by_status(job.job_id, BatchItemStatus.PENDING)
    assert item.attempts == 0 and not item.lease_owner
    await store.set_paused(job.job_id, paused=False)
    await driver.on_terminal(task)
    assert (await store.get_job(job.job_id)).status is BatchJobStatus.RUNNING
