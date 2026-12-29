from magi.db.runner import run_upgrade_database
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from magi.agent.batch.contracts import BatchItemStatus, BatchJobStatus, ItemOutcome
from magi.agent.batch.store import BatchStore
from magi.agent.batch.tool_selection import default_batch_tool_names
from magi.agent.batch.tools import (
    _runtime,
    batch_control_tool,
    batch_create_tool,
    batch_item_update_tool,
    batch_review_tool,
)
from magi.tools.schema import ToolExecutionContext


@pytest.fixture
def store(tmp_path, monkeypatch):
    db = tmp_path / "batch.db"
    run_upgrade_database("batch", db)
    s = BatchStore(db_path=str(db))
    for mod in (batch_control_tool, batch_create_tool, batch_item_update_tool, batch_review_tool):
        monkeypatch.setattr(mod, "default_batch_store", lambda: s)
    manager = SimpleNamespace(
        max_concurrent=3, accepting_work=True, enqueue=AsyncMock(), get_task=AsyncMock(return_value=None),
    )
    monkeypatch.setattr(_runtime, "get_optional_background_task_manager", lambda: manager)
    return s


def _ctx(task_id=None, workspace="/tmp", **env):
    return ToolExecutionContext(
        agent_id="a", workspace=str(workspace), task_id=task_id,
        execution_preset="batch" if task_id else "chat",
        env_vars={"user_id": "local_user", "session_id": "s1", **env},
    )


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


def _batch_create_tool(*extra_tools: str) -> batch_create_tool.BatchCreateTool:
    tool = batch_create_tool.BatchCreateTool()
    tool._tool_registry_ref = _FakeToolRegistry(*extra_tools)
    return tool


async def _seed_job(store, n_inputs):
    job = await store.create_job(
        title="t", owner="local_user", origin_session_id="s1", origin_turn_id="",
        handler_config={"prompt": "Review titles"}, seed_spec={},
    )
    await store.add_items(job.job_id, [{"path": f"/{i}"} for i in range(n_inputs)])
    await store.set_job_status(job.job_id, BatchJobStatus.RUNNING)
    return job


@pytest.mark.asyncio
async def test_batch_create_persists_matching_seeds_and_admits_runs(store, tmp_path):
    (tmp_path / "a.mkv").write_text("")
    (tmp_path / "b.mkv").write_text("")
    (tmp_path / "c.txt").write_text("")

    tool = _batch_create_tool()
    res = await tool.execute(
        {
            "handler_prompt": "Suggest names",
            "seed_spec": {"source": "fs", "root": str(tmp_path), "patterns": ["*.mkv"]},
        },
        _ctx(workspace=tmp_path, user_id="local_user", session_id="s1", turn_id="u1"),
    )
    assert res.success
    job_id = res.data["job_id"]
    assert res.data["total_items"] == 2
    job = await store.get_job(job_id)
    assert job.owner == "local_user" and job.origin_session_id == "s1"
    assert job.status == BatchJobStatus.RUNNING
    pending = await store.list_by_status(job_id, BatchItemStatus.RUNNING)
    assert sorted(item.input["path"] for item in pending) == [
        str(tmp_path / "a.mkv"),
        str(tmp_path / "b.mkv"),
    ]
    assert res.data["started"] == 1
    assert job.origin_turn_id == "u1"


@pytest.mark.asyncio
async def test_batch_create_bad_seed(store):
    tool = _batch_create_tool()
    res = await tool.execute(
        {"handler_prompt": "Check files", "seed_spec": {"source": "prompt"}}, _ctx()
    )
    assert not res.success
    assert res.error_code == "INVALID_PARAMETERS"


@pytest.mark.asyncio
async def test_batch_item_update_writes_back(store):
    job = await _seed_job(store, 2)
    leased = await store.lease_next_batch(job.job_id, limit=2, lease_owner="A", now_ms=1)
    tool = batch_item_update_tool.BatchItemUpdateTool()
    res = await tool.execute(
        {"job_id": job.job_id, "updates": [
            {"item_id": leased[0].item_id, "status": "done", "result": {"new": "X"}},
            {"item_id": leased[1].item_id, "status": "needs_review", "review_reason": "?"},
        ]},
        _ctx(task_id="A"),
    )
    assert res.success and res.data["applied"] == 2
    assert (await store.get_item(job.job_id, leased[0].item_id)).status == BatchItemStatus.DONE


@pytest.mark.asyncio
async def test_batch_item_update_bad_status(store):
    job = await _seed_job(store, 1)
    tool = batch_item_update_tool.BatchItemUpdateTool()
    res = await tool.execute(
        {"job_id": job.job_id, "updates": [{"item_id": "x", "status": "bogus"}]}, _ctx()
    )
    assert not res.success
    assert res.error_code == "INVALID_PARAMETERS"


@pytest.mark.asyncio
async def test_batch_review_approve_and_skip(store, monkeypatch):
    job = await _seed_job(store, 2)
    leased = await store.lease_next_batch(job.job_id, limit=2, lease_owner="A", now_ms=1)
    await store.update_items(job.job_id, [
        ItemOutcome(item_id=leased[0].item_id, status=BatchItemStatus.NEEDS_REVIEW, review_reason="?"),
        ItemOutcome(item_id=leased[1].item_id, status=BatchItemStatus.NEEDS_REVIEW, review_reason="?"),
    ], lease_owner="A")
    await store.settle_lease(job.job_id, "A")
    await store.set_job_status(job.job_id, BatchJobStatus.RECONCILING)
    tool = batch_review_tool.BatchReviewTool()
    tool._tool_registry_ref = _FakeToolRegistry()
    versioned = await store.review_page(job.job_id, after="", limit=2)
    first = {"job_id": job.job_id, "item_id": leased[0].item_id, "decision": "approve",
             "review_version": versioned[0].updated_at_ms}
    assert not (await tool.execute(first, _ctx(task_id="foreign"))).success
    assert not (await tool.execute(first, _ctx(user_id="other"))).success
    assert not (await tool.execute(first, _ctx(session_id="other"))).success
    r1 = await tool.execute(first, _ctx())
    assert r1.data["started"] == 1
    assert (await store.get_job(job.job_id)).status is BatchJobStatus.RUNNING
    assert (await tool.execute(first, _ctx())).error_code == "STALE_BATCH_REVIEW"
    r2 = await tool.execute({"job_id": job.job_id, "item_id": leased[1].item_id, "decision": "skip",
                             "review_version": versioned[1].updated_at_ms}, _ctx())
    assert r1.data["applied"] is True and r2.data["applied"] is True
    assert (await store.get_item(job.job_id, leased[0].item_id)).status == BatchItemStatus.RUNNING
    assert (await store.get_item(job.job_id, leased[1].item_id)).status == BatchItemStatus.SKIPPED


@pytest.mark.asyncio
async def test_batch_create_inline_handler_prompt(store, tmp_path):
    (tmp_path / "a.mkv").write_text("")
    tool = _batch_create_tool()
    res = await tool.execute(
        {"handler_prompt": "Rename each file to 'Title (Year)'.",
         "seed_spec": {"source": "fs", "root": str(tmp_path), "patterns": ["*.mkv"]}},
        _ctx(workspace=tmp_path, user_id="local_user"),
    )
    assert res.success
    job = await store.get_job(res.data["job_id"])
    assert job.handler_config.get("prompt") == "Rename each file to 'Title (Year)'."


@pytest.mark.asyncio
async def test_batch_create_requires_handler(store):
    tool = _batch_create_tool()
    res = await tool.execute({"seed_spec": {"source": "fs", "root": "/tmp", "patterns": ["*.x"]}}, _ctx())
    assert not res.success
    assert res.error_code == "INVALID_PARAMETERS"


@pytest.mark.asyncio
@pytest.mark.parametrize("requested,expected", [(None, 3), (5, 5)])
async def test_batch_create_persists_default_or_explicit_concurrency(
    store, tmp_path, requested, expected
):
    (tmp_path / "a.mkv").write_text("")
    params = {
        "handler_prompt": "Rename each file.",
        "seed_spec": {"source": "fs", "root": str(tmp_path), "patterns": ["*.mkv"]},
    }
    if requested is not None:
        params["concurrency"] = requested
    result = await _batch_create_tool().execute(params, _ctx(workspace=tmp_path, user_id="local_user"))
    assert result.success
    assert result.data["total_items"] == 1
    assert (await store.get_job(result.data["job_id"])).concurrency == expected


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "requested_tool",
    [
        "missing-tool",
        "bash", "powershell",
    ],
)
async def test_batch_create_rejects_unavailable_tool_override_before_persisting(
    store,
    tmp_path,
    requested_tool,
):
    (tmp_path / "a.txt").write_text("")
    tool = _batch_create_tool()

    result = await tool.execute(
        {
            "handler_prompt": "Process each file.",
            "tools": [requested_tool],
            "seed_spec": {
                "source": "fs",
                "root": str(tmp_path),
                "patterns": ["*.txt"],
            },
        },
        _ctx(workspace=tmp_path, user_id="local_user"),
    )

    assert result.success is False
    assert result.error_code == "INVALID_PARAMETERS"
    assert requested_tool in (result.error or "")
    for status in BatchJobStatus:
        assert await store.list_jobs_by_status(status) == []


@pytest.mark.asyncio
async def test_batch_create_persists_canonical_valid_tool_override(store, tmp_path):
    (tmp_path / "a.txt").write_text("")
    tool = _batch_create_tool("file_read")

    result = await tool.execute(
        {
            "handler_prompt": "Read each file.",
            "tools": ["file_read", "file_read"],
            "seed_spec": {
                "source": "fs",
                "root": str(tmp_path),
                "patterns": ["*.txt"],
            },
        },
        _ctx(workspace=tmp_path, user_id="local_user"),
    )

    assert result.success is True
    job = await store.get_job(result.data["job_id"])
    assert job.handler_config["tools"] == ["file_read", "batch_item_update"]


@pytest.mark.asyncio
@pytest.mark.parametrize("context", [
    _ctx(), _ctx(task_id="other"), _ctx(task_id="A", user_id="other"), _ctx(task_id="A", session_id="s2"),
])
async def test_update_does_not_trust_supplied_lease_or_job(context, store):
    job = await _seed_job(store, 1)
    item, = await store.lease_next_batch(job.job_id, limit=1, lease_owner="A")
    result = await batch_item_update_tool.BatchItemUpdateTool().execute(
        {"job_id": job.job_id, "lease_owner": "A", "updates": [{"item_id": item.item_id, "status": "done"}]},
        context,
    )
    assert not result.success
    assert await store.get_item(job.job_id, item.item_id) == item


@pytest.mark.asyncio
@pytest.mark.parametrize("decision", ["approve", "override", "skip"])
@pytest.mark.parametrize("restart", [True, False])
async def test_versioned_review_wakes_or_closes_job(store, monkeypatch, decision, restart):
    from magi.agent.batch.driver import BatchDriver

    job = await _seed_job(store, 1)
    item, = await store.lease_next_batch(job.job_id, limit=1, lease_owner="first")
    await store.settle_lease(job.job_id, "first", cancelled=True)
    await store.set_job_status(job.job_id, BatchJobStatus.RECONCILING)
    manager = SimpleNamespace(max_concurrent=2, accepting_work=True, enqueue=AsyncMock())
    monkeypatch.setattr(_runtime, "get_optional_background_task_manager", lambda: manager)
    registry = _FakeToolRegistry()
    control = batch_control_tool.BatchControlTool()
    control._tool_registry_ref = registry
    status = await control.execute({"job_id": job.job_id, "action": "status"}, _ctx())
    review, = status.data["review_items"]
    assert (status.data["model_calls"], status.data["model_call_limit"]) == (0, 30)
    tool = batch_review_tool.BatchReviewTool()
    tool._tool_registry_ref = registry
    parameters = {
        "job_id": job.job_id, "item_id": item.item_id, "decision": decision,
        "review_version": review["review_version"], "data": {"name": "corrected"},
    }
    if restart:
        monkeypatch.setattr(batch_review_tool, "wake_job", AsyncMock(side_effect=RuntimeError("process lost")))
        with pytest.raises(RuntimeError, match="process lost"):
            await tool.execute(parameters, _ctx())
        manager.enqueue.assert_not_called()
        reopened = BatchStore(db_path=store._db_path)
        await BatchDriver(manager, tool_registry=registry, store_factory=lambda: reopened).resume_running_jobs()
    else:
        assert (await tool.execute(parameters, _ctx())).success
    if decision == "skip":
        assert (await store.get_job(job.job_id)).status == BatchJobStatus.DONE
        manager.enqueue.assert_not_called()
    else:
        manager.enqueue.assert_awaited_once()
        spec = manager.enqueue.await_args.args[0]
        assert "corrected" in spec.goal
        await store.settle_lease(job.job_id, manager.enqueue.await_args.kwargs["task_id"], cancelled=True)
        assert (await store.get_item(job.job_id, item.item_id)).status == BatchItemStatus.NEEDS_REVIEW
    assert (await tool.execute(parameters, _ctx())).error_code == "STALE_BATCH_REVIEW"


@pytest.mark.asyncio
async def test_pause_fences_all_claims_until_resume_and_drain(store, monkeypatch):
    from magi.agent.background import BackgroundTaskStatus
    from magi.agent.batch.driver import BatchDriver

    job = await _seed_job(store, 18)
    registry = _FakeToolRegistry()
    manager = SimpleNamespace(
        max_concurrent=3, accepting_work=True, enqueue=AsyncMock(), get_task=AsyncMock(), cancel=AsyncMock(),
    )
    driver = BatchDriver(manager, tool_registry=registry, store_factory=lambda: store)
    monkeypatch.setattr(_runtime, "get_optional_background_task_manager", lambda: manager)
    await driver.kickoff(job.job_id)
    call = manager.enqueue.await_args
    task = SimpleNamespace(
        task_id=call.kwargs["task_id"], spec=call.args[0], status=BackgroundTaskStatus.RUNNING,
    )
    manager.get_task.return_value = task
    control = batch_control_tool.BatchControlTool()
    control._tool_registry_ref = registry
    pause = {"job_id": job.job_id, "action": "pause"}
    resume = {"job_id": job.job_id, "action": "resume"}
    assert not (await control.execute(pause, _ctx(session_id="other"))).success
    await driver.verify_lease(task)
    assert (await control.execute(pause, _ctx())).data["status"] == "paused"
    manager.cancel.assert_awaited_once_with(task.task_id, reason="batch_paused")
    with pytest.raises(PermissionError):
        await driver.verify_lease(task)
    assert (await control.execute(resume, _ctx())).error_code == "BATCH_DRAINING"
    task.status = BackgroundTaskStatus.CANCELLED
    await driver.on_terminal(task)
    await driver.resume_running_jobs()
    assert manager.enqueue.await_count == 1
    assert (await control.execute(resume, _ctx())).success
    assert manager.enqueue.await_count == 2
    assert await store.status_counts(job.job_id) == {"needs_review": 15, "running": 3}


@pytest.mark.asyncio
@pytest.mark.parametrize("manager", [None, SimpleNamespace(accepting_work=False)])
async def test_disabled_background_preserves_status_without_admitting_any_command(store, tmp_path, monkeypatch, manager):
    monkeypatch.setattr(_runtime, "get_optional_background_task_manager", lambda: manager)
    params = {"handler_prompt": "Review files", "seed_spec": {"source": "fs", "root": str(tmp_path)}}
    created = await _batch_create_tool().execute(params, _ctx(workspace=tmp_path))
    assert not created.success and created.error_code == "UNAVAILABLE"
    for status in BatchJobStatus:
        assert await store.list_jobs_by_status(status) == []
    job = await _seed_job(store, 1)
    await store.lease_next_batch(job.job_id, limit=1, lease_owner="first")
    await store.settle_lease(job.job_id, "first", cancelled=True)
    await store.set_paused(job.job_id, paused=True)
    control = batch_control_tool.BatchControlTool()
    status = {"job_id": job.job_id, "action": "status"}
    before = await control.execute(status, _ctx())
    item, = before.data["review_items"]
    assert before.data["status"] == "paused"
    assert before.data["effective_concurrency"] is None
    review = await batch_review_tool.BatchReviewTool().execute({
        "job_id": job.job_id, "item_id": item["item_id"], "review_version": item["review_version"],
        "decision": "approve",
    }, _ctx())
    assert not review.success and review.error_code == "UNAVAILABLE"
    resumed = await control.execute({**status, "action": "resume"}, _ctx())
    assert not resumed.success and resumed.error_code == "UNAVAILABLE"
    assert (await control.execute(status, _ctx())).data == before.data


@pytest.mark.asyncio
async def test_failed_or_cancelled_dispatch_fences_manifest_and_releases_uncommitted_lease(store, tmp_path):
    import asyncio

    params = {"handler_prompt": "Review files", "seed_spec": {"source": "fs", "root": str(tmp_path),
                                                               "patterns": ["*.txt"]}}
    (tmp_path / "a.txt").write_text("input")
    manager = _runtime.get_optional_background_task_manager()
    manager.enqueue.side_effect = [RuntimeError("unavailable"), asyncio.CancelledError()]
    result = await _batch_create_tool().execute(params, _ctx(workspace=tmp_path))
    assert not result.success and result.error_code == "BATCH_DISPATCH_FAILED"
    assert result.data["status"] == "paused"
    job_id = result.data["job_id"]
    assert not await store.lease_owners(job_id)
    control = batch_control_tool.BatchControlTool()
    control._tool_registry_ref = _FakeToolRegistry()
    with pytest.raises(asyncio.CancelledError):
        await control.execute({"action": "resume", "job_id": job_id}, _ctx())
    assert not await store.lease_owners(job_id)
    assert (await store.get_job(job_id)).status == BatchJobStatus.PAUSED
    assert await store.status_counts(job_id) == {"pending": 1}


@pytest.mark.asyncio
async def test_batch_creation_requires_a_foreground_owner(store, tmp_path):
    params = {"handler_prompt": "Review files", "seed_spec": {"source": "fs", "root": str(tmp_path)}}
    for attrs in ({"user_id": ""}, {"session_id": ""}, {"task_id": "worker"}):
        result = await _batch_create_tool().execute(params, _ctx(workspace=tmp_path, **attrs))
        assert not result.success and result.error_code == "PERMISSION_DENIED"
    for status in BatchJobStatus:
        assert await store.list_jobs_by_status(status) == []


@pytest.mark.asyncio
async def test_only_declared_handlers_and_explicit_tool_selection_are_supported(store, tmp_path):
    tool = _batch_create_tool()
    params = {
        "handler_prompt": "Review file names", "tools": [],
        "seed_spec": {"source": "fs", "root": str(tmp_path), "patterns": ["*.txt"]},
    }
    (tmp_path / "a.txt").write_text("input")
    for invalid in ({"handler_ref": "skill"}, {"handler_config": {"dry_run": True}},
                    {"handler_prompt": "   "}, {"concurrency": 0}):
        result = await tool.execute({**params, **invalid}, _ctx(workspace=tmp_path))
        assert not result.success and result.error_code == "INVALID_PARAMETERS"
    for status in BatchJobStatus:
        assert await store.list_jobs_by_status(status) == []
    assert (await tool.execute(params, _ctx(workspace=tmp_path))).success
    task = _runtime.get_optional_background_task_manager().enqueue.await_args.args[0]
    assert task.selected_tools == ["batch_item_update"]
    assert task.goal.startswith("Review file names")


@pytest.mark.asyncio
@pytest.mark.parametrize("key", ["  ", ["nested"], {"bad": 1}, 42])
async def test_invalid_dedup_key_fails_before_reporting(store, key):
    job = await _seed_job(store, 1)
    [leased] = await store.lease_next_batch(job.job_id, limit=1, lease_owner="A", now_ms=1)
    result = await batch_item_update_tool.BatchItemUpdateTool().execute(
        {"job_id": job.job_id, "updates": [
            {"item_id": leased.item_id, "status": "done", "result": {"dedup_key": key}},
        ]}, _ctx(task_id="A"),
    )
    assert result.error_code == "INVALID_PARAMETERS"
    assert await store.status_counts(job.job_id) == {"running": 1}


@pytest.mark.asyncio
async def test_report_schema_rejects_invalid_nested_updates_before_any_write(store):
    from jsonschema import Draft202012Validator
    tool = batch_item_update_tool.BatchItemUpdateTool()
    schema = Draft202012Validator(tool.schema.json_input_schema())
    job = await _seed_job(store, 2)
    first, second = await store.lease_next_batch(job.job_id, limit=2, lease_owner="A", now_ms=1)
    for extra in ({"status": "pending"}, {"result": "not an object"}, {"lease_owner": "A"}, {"error": [1]}):
        params = {"job_id": job.job_id, "updates": [
            {"item_id": first.item_id, "status": "done"},
            {"item_id": second.item_id, "status": "done", **extra},
        ]}
        assert not schema.is_valid(params)
        assert not (await tool.validate_parameters(params))[0]
        result = await tool.execute(params, _ctx(task_id="A"))
        assert result.error_code == "INVALID_PARAMETERS"
        assert await store.status_counts(job.job_id) == {"running": 2}


@pytest.mark.asyncio
@pytest.mark.parametrize("pool,expected", [(1, 1), (2, 1), (3, 2), (4, 3), (8, 7), (12, 8)])
async def test_effective_concurrency_matches_admission_and_tracks_pool_changes(store, tmp_path, pool, expected):
    manager = _runtime.get_optional_background_task_manager()
    manager.max_concurrent = pool
    for i in range(124):
        (tmp_path / f"{i}.mkv").touch()
    context = _ctx(workspace=tmp_path)
    created = await _batch_create_tool().execute({
        "handler_prompt": "Review each item.",
        "seed_spec": {"source": "fs", "root": str(tmp_path), "patterns": ["*.mkv"]},
        "concurrency": 8,
    }, context)
    assert created.success
    assert created.data["requested_concurrency"] == 8
    assert created.data["started"] == created.data["effective_concurrency"] == expected
    assert manager.enqueue.await_count == expected
    manager.max_concurrent = 2
    control = batch_control_tool.BatchControlTool()
    status = await control.execute({"action": "status", "job_id": created.data["job_id"]}, context)
    assert status.success
    assert status.data["active_runs"] == expected
    assert status.data["requested_concurrency"] == 8
    assert status.data["effective_concurrency"] == 1
