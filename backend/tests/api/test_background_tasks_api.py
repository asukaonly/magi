"""Tests for the /api/background-tasks router."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from pathlib import Path

import httpx
import pytest
from dependency_injector import providers
from fastapi import FastAPI
from fastapi.testclient import TestClient

from magi_plugin_sdk.run_trigger import RunTrigger
from magi.agent.budget_root import TaskBudgetRoot
from magi.agent.background import (
    BackgroundTask,
    BackgroundTaskEvent,
    BackgroundTaskSpec,
    BackgroundTaskStatus,
    BackgroundTaskStore,
)
from magi.agent.background.executor import BackgroundTaskRunResult
from magi.agent.background.manager import BackgroundTaskManager
from magi.api.routers import background_tasks as background_tasks_module
from magi.api.routers.background_tasks import background_tasks_router
from magi.api.routes import _PUBLIC_ROUTE_METHODS, _build_public_router
from magi.config.models import BackgroundTasksSettings
from magi.control.cancel import CancelToken
from magi.core.container import get_container


class _FakeManager:
    """Manager stub exposing the bits the router needs."""

    @staticmethod
    def can_retry(task: BackgroundTask) -> bool:
        return task.status is BackgroundTaskStatus.FAILED and not task.spec.requires_authorization

    def __init__(self, store: BackgroundTaskStore) -> None:
        self._store = store
        self.cancel_calls: list[tuple[str, str]] = []
        self.retry_calls: list[str] = []
        self._cancel_ok = True
        self._retry_task: BackgroundTask | None = None

    @property
    def store(self) -> BackgroundTaskStore:
        return self._store

    async def cancel(self, task_id: str, *, reason: str = "user_requested") -> bool:
        self.cancel_calls.append((task_id, reason))
        return self._cancel_ok

    def set_cancel_ok(self, value: bool) -> None:
        self._cancel_ok = value

    async def retry(self, task_id: str) -> BackgroundTask | None:
        self.retry_calls.append(task_id)
        return self._retry_task

    def set_retry_task(self, task: BackgroundTask | None) -> None:
        self._retry_task = task


def _make_spec(**overrides) -> BackgroundTaskSpec:
    defaults: dict = dict(
        user_id="u1",
        session_id="s1",
        origin_turn_id="t1",
        title="Demo",
        goal="Do things",
        selected_tools=[],
    )
    defaults.update(overrides)
    defaults.setdefault("trigger", RunTrigger("agent_self", None, defaults["user_id"], "background"))
    return BackgroundTaskSpec(**defaults)


def _public_app() -> FastAPI:
    app = FastAPI()
    app.include_router(
        _build_public_router(background_tasks_router, _PUBLIC_ROUTE_METHODS["background_tasks"]),
        prefix="/api/background-tasks",
    )
    return app


@pytest.fixture()
def client(tmp_path: Path, monkeypatch):
    store = BackgroundTaskStore(db_path=str(tmp_path / "bg.db"))
    manager = _FakeManager(store)
    monkeypatch.setattr(
        background_tasks_module,
        "resolve_background_task_manager",
        lambda: manager,
    )
    return TestClient(_public_app()), manager, store


async def _seed(store: BackgroundTaskStore, *, status=BackgroundTaskStatus.PENDING):
    task = BackgroundTask.new(_make_spec())
    task.status = status
    await store.create_task(task)
    return task


@pytest.mark.asyncio
async def test_list_counts_waiting_and_queued_tasks_in_the_requested_scope(runtime_paths_with_schema):
    store = BackgroundTaskStore(db_path=str(runtime_paths_with_schema.background_tasks_db_path))
    started = asyncio.Event()
    release = asyncio.Event()

    async def run_fn(task: BackgroundTask, token: CancelToken) -> BackgroundTaskRunResult:
        started.set()
        await release.wait()
        return BackgroundTaskRunResult()

    manager = BackgroundTaskManager(store=store, run_fn=run_fn, settings=BackgroundTasksSettings(max_concurrent=1))
    await manager.start()
    try:
        waiting = await manager.enqueue(_make_spec())
        await asyncio.wait_for(started.wait(), timeout=5)
        assert await manager.suspend_waiting_user(waiting.task_id, request_id="ask-1")
        assert manager.active_count() == 0

        with get_container().background_task_manager.override(providers.Object(manager)):
            transport = httpx.ASGITransport(app=_public_app())
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                path = "/api/background-tasks"
                snapshot = (await client.get(path, params={"user_id": "u1", "limit": 1})).json()
                assert snapshot["tasks"][0]["status"] == "suspended_waiting_user"
                assert snapshot["active_count"] == 1

                started.clear()
                await manager.enqueue(_make_spec(user_id="u2", origin_turn_id="t2"))
                await asyncio.wait_for(started.wait(), timeout=5)
                await manager.enqueue(_make_spec(session_id="s2", origin_turn_id="t3"))
                await _seed(store, status=BackgroundTaskStatus.SUCCEEDED)
                assert manager.active_count() == 1
                page = (await client.get(path, params={"user_id": "u1", "limit": 1})).json()
                assert len(page["tasks"]) == 1
                assert page["active_count"] == 2
                assert page["total"] == 3
                scope = {"user_id": "u1", "session_id": "s1"}
                scoped = (await client.get(path, params={**scope, "offset": 5})).json()
                assert scoped == {"tasks": [], "total": 2, "active_count": 1}
                finished = (await client.get(path, params={**scope, "status": "succeeded"})).json()
                assert finished["active_count"] == 0
                assert finished["total"] == 1
    finally:
        release.set()
        await manager.stop()


@pytest.mark.parametrize("statuses,active_count", [
    pytest.param([], 0, id="empty"),
    pytest.param(list(BackgroundTaskStatus), 4, id="all-states"),
])
def test_list_returns_tasks_and_active_count(client, statuses, active_count):
    tc, _manager, store = client
    tasks = [asyncio.run(_seed(store, status=status)) for status in statuses]
    response = tc.get("/api/background-tasks")
    assert response.status_code == 200
    data = response.json()
    assert {row["task_id"]: row["status"] for row in data["tasks"]} == {
        task.task_id: task.status.value for task in tasks
    }
    assert data["active_count"] == active_count
    assert data["total"] == len(tasks)


def test_list_applies_limit_offset_and_reports_total(client):
    tc, _manager, store = client

    async def seed():
        first = await _seed(store, status=BackgroundTaskStatus.SUCCEEDED)
        second = await _seed(store, status=BackgroundTaskStatus.SUCCEEDED)
        third = await _seed(store, status=BackgroundTaskStatus.SUCCEEDED)
        return first, second, third

    first, second, third = asyncio.run(seed())
    response = tc.get("/api/background-tasks", params={"limit": 1, "offset": 1})
    assert response.status_code == 200
    data = response.json()
    assert data["total"] == 3
    assert len(data["tasks"]) == 1
    assert data["tasks"][0]["task_id"] == second.task_id


def test_list_filters_by_status(client):
    tc, _manager, store = client

    async def seed():
        await _seed(store, status=BackgroundTaskStatus.SUCCEEDED)
        await _seed(store, status=BackgroundTaskStatus.PENDING)

    asyncio.run(seed())
    response = tc.get("/api/background-tasks", params={"status": "pending"})
    data = response.json()
    assert len(data["tasks"]) == 1
    assert data["tasks"][0]["status"] == "pending"


def test_list_rejects_invalid_status(client):
    tc, *_ = client
    response = tc.get("/api/background-tasks", params={"status": "bogus"})
    assert response.status_code == 400


def test_get_returns_task_and_events(client):
    tc, _manager, store = client

    async def seed():
        task = await _seed(store, status=BackgroundTaskStatus.RUNNING)
        other = await _seed(store)
        events = [
            BackgroundTaskEvent.progress(task_id=task.task_id, attempt_index=0,
                                         message="first", payload={"step": 1}),
            BackgroundTaskEvent.progress(task_id=task.task_id, attempt_index=0,
                                         message="second", payload={"step": 2}),
        ]
        for index, event in enumerate(events):
            event.created_at = 100.0 + index
        for event in reversed(events):
            await store.append_event(event)
        await store.append_event(BackgroundTaskEvent.progress(
            task_id=other.task_id, attempt_index=0, message="unrelated",
        ))
        return task, events

    task, events = asyncio.run(seed())
    response = tc.get(f"/api/background-tasks/{task.task_id}")
    assert response.status_code == 200
    data = response.json()
    assert data["task"]["task_id"] == task.task_id
    assert [event["message"] for event in data["events"]] == ["first", "second"]
    assert [event["event_id"] for event in data["events"]] == [event.event_id for event in events]
    assert not any("payload" in event for event in data["events"])


def test_get_returns_404_for_unknown_id(client):
    tc, *_ = client
    response = tc.get("/api/background-tasks/nope")
    assert response.status_code == 404


@pytest.mark.parametrize("body,reason", [
    pytest.param({"reason": "user_click"}, "user_click", id="explicit"),
    pytest.param(None, "user_requested", id="omitted"),
])
def test_cancel_invokes_manager_with_reason(client, body, reason):
    tc, manager, store = client
    task = asyncio.run(_seed(store, status=BackgroundTaskStatus.RUNNING))
    response = tc.post(f"/api/background-tasks/{task.task_id}/cancel", json=body)
    assert response.status_code == 200
    assert manager.cancel_calls == [(task.task_id, reason)]
    assert response.json()["task"]["task_id"] == task.task_id
    assert "working_context" not in response.json()["task"]["spec"]


def test_cancel_returns_404_for_unknown(client):
    tc, manager, _store = client
    manager.set_cancel_ok(False)
    response = tc.post("/api/background-tasks/nope/cancel")
    assert response.status_code == 404


def test_cancel_returns_409_when_not_cancellable(client):
    tc, manager, store = client

    async def seed():
        return await _seed(store, status=BackgroundTaskStatus.SUCCEEDED)

    task = asyncio.run(seed())
    manager.set_cancel_ok(False)
    response = tc.post(f"/api/background-tasks/{task.task_id}/cancel")
    assert response.status_code == 409


def test_retry_returns_manager_attempt(client):
    tc, manager, store = client
    task = asyncio.run(_seed(store, status=BackgroundTaskStatus.FAILED))
    retried = replace(task, attempt_index=task.attempt_index + 1,
                      status=BackgroundTaskStatus.PENDING, error=None)
    manager.set_retry_task(retried)
    response = tc.post(f"/api/background-tasks/{task.task_id}/retry")
    assert response.status_code == 200
    assert manager.retry_calls == [task.task_id]
    assert response.json()["task"]["attempt_index"] == retried.attempt_index
    assert response.json()["task"]["can_retry"] is False
    assert response.json()["task"]["attempt_index"] == 1
    assert response.json()["task"]["status"] == "pending"


def test_retry_returns_409_when_not_retriable(client):
    tc, manager, store = client

    async def seed():
        return await _seed(store, status=BackgroundTaskStatus.RUNNING)

    task = asyncio.run(seed())
    manager.set_retry_task(None)
    response = tc.post(f"/api/background-tasks/{task.task_id}/retry")
    assert response.status_code == 409


def test_dismiss_deletes_terminal_row(client):
    tc, _manager, store = client

    async def seed():
        task = await _seed(store, status=BackgroundTaskStatus.SUCCEEDED)
        other = await _seed(store, status=BackgroundTaskStatus.SUCCEEDED)
        for row in (task, other):
            await store.append_event(BackgroundTaskEvent.progress(
                task_id=row.task_id, attempt_index=0, message=row.task_id,
            ))
        return task, other

    task, other = asyncio.run(seed())
    response = tc.post(f"/api/background-tasks/{task.task_id}/dismiss")
    assert response.status_code == 200
    assert response.json() == {"deleted": True, "task_id": task.task_id}

    async def read_back():
        reopened = BackgroundTaskStore(db_path=store.db_path)
        assert await reopened.get_task(task.task_id) is None
        assert await reopened.list_events(task.task_id) == []
        assert await reopened.get_task(other.task_id) is not None
        assert [event.message for event in await reopened.list_events(other.task_id)] == [other.task_id]

    asyncio.run(read_back())
    assert tc.get(f"/api/background-tasks/{task.task_id}").status_code == 404
    listing = tc.get("/api/background-tasks").json()
    assert [row["task_id"] for row in listing["tasks"]] == [other.task_id]
    assert listing["total"] == 1


def test_dismiss_rejects_non_terminal(client):
    tc, _manager, store = client

    async def seed():
        return await _seed(store, status=BackgroundTaskStatus.RUNNING)

    task = asyncio.run(seed())
    response = tc.post(f"/api/background-tasks/{task.task_id}/dismiss")
    assert response.status_code == 409


def test_retry_rejected_by_admission_returns_conflict(client):
    from magi.agent.background import BackgroundTaskAdmissionBlockedError
    from unittest.mock import AsyncMock

    tc, manager, _ = client
    manager.retry = AsyncMock(side_effect=BackgroundTaskAdmissionBlockedError("disabled"))
    response = tc.post("/api/background-tasks/blocked/retry")
    assert response.status_code == 409
    assert "admission_blocked" not in response.text


@pytest.mark.parametrize(("revision", "problem"), [(None, "origin_review"), (0, "failed"), (4, "failed")])
def test_list_and_detail_never_export_a_recovery_snapshot(client, revision, problem):
    import json

    tc, manager, store = client
    task = BackgroundTask.new(_make_spec(
        run_id="run-1", origin_owner_ref="PRIVATE sender", requires_authorization=True,
        goal="PRIVATE model instruction", execution_preset="child_explore", parent_run_id="PRIVATE parent",
        parent_run_revision=revision,
        trigger=RunTrigger("child_run", None, "u1", "foreground", ["PRIVATE parent"]),
        workspace_path="PRIVATE path", working_context="PRIVATE working",
        ephemeral_context="PRIVATE ephemeral", system_prompt="PRIVATE system",
        budget_root=TaskBudgetRoot("chat", "t1"),
        agent_run_checkpoint={"run_id": "run-1", "messages": ["PRIVATE user"]},
        context_sources=({"observation": "PRIVATE fact"},),
    ))
    task.status = BackgroundTaskStatus.FAILED
    task.error = "PRIVATE upstream details"
    task.result_payload = {
        "iterations": 4, "snapshot": "PRIVATE checkpoint", "error_text": "PRIVATE error",
        "call_usage": {"charged": 30, "limit": 60, "id": "PRIVATE root"},
        "effects": {"applied": 0, "failed_no_effect": 1, "uncertain": 0, "other": "PRIVATE action"},
        "stop_reason": "PRIVATE diagnostics",
        "tool_failures": [{"arguments": "PRIVATE call"}], "attachments": [{"data": "PRIVATE bytes"}],
    }

    async def seed():
        await store.create_task(task)
        await store.append_event(BackgroundTaskEvent.transition(
            task_id=task.task_id, attempt_index=0, from_status=BackgroundTaskStatus.RUNNING,
            to_status=task.status, message=task.error, payload={"details": "PRIVATE event"},
        ))
        return await store.get_task(task.task_id)

    recovered = asyncio.run(seed())
    assert recovered.spec.agent_run_checkpoint == task.spec.agent_run_checkpoint
    listing = tc.get("/api/background-tasks").json()["tasks"][0]
    detail = tc.get(f"/api/background-tasks/{task.task_id}").json()
    assert listing == detail["task"]
    assert "PRIVATE" not in json.dumps(detail)
    assert not listing["can_retry"]
    assert listing["execution"] == {
        "iterations": 4, "tool_failures": 1, "attachments": 1,
        "call_usage": {"charged": 30, "limit": 60}, "stop_reason": None,
        "effects": {"applied": 0, "failed_no_effect": 1, "uncertain": 0},
    }
    assert recovered.spec.parent_run_revision == revision
    assert recovered.spec.origin_matches == (revision is not None)
    assert listing["error"] == problem
    assert listing["spec"]["trigger_type"] == "child_run"
    assert "parent_run_revision" not in listing["spec"]
    assert "origin_owner_ref" not in listing["spec"] and "result_payload" not in listing
    assert "payload" not in detail["events"][0]
