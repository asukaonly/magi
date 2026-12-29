"""Task accounting in the authenticated trace uses only the admitted chat root."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import aiosqlite

import httpx
import pytest
from fastapi import FastAPI
from magi_plugin_sdk.storage_models.identities import identity_key

from _shared.chat_stores import build_chat_reader
from magi.api.routers import messages_content
from magi.api.routes import register_api_routes
from magi.api.runtime_dependencies import ApiRuntimeDependencies
from magi.chat.storage.sqlite_store import SqliteChatRepository
from magi.core.container import get_container
from magi.llm.usage_store import LLMUsageStore
from magi.runtime_trace.chat_trace.read_service import ChatTraceReadService
from magi.runtime_trace.store import RuntimeTraceStore


@pytest.fixture
async def trace_usage(runtime_paths_with_schema, monkeypatch):
    paths = runtime_paths_with_schema
    chat = SqliteChatRepository(db_path=str(paths.chat_db_path), runtime_paths=paths)
    await chat.initialize()
    journal = RuntimeTraceStore(db_path=str(paths.runtime_trace_db_path))
    await journal.initialize()
    store = LLMUsageStore(paths.llm_usage_db_path)
    try:
        for turn_id, session in (("root", "session"), ("follow", "session"), ("foreign", "other")):
            await chat.create_user_turn_once(
                user_id="owner", session_id=session, turn_id=turn_id, message_text="hello",
                created_at_ms=1000, request_fingerprint=turn_id,
                runtime_envelope={"source": "api", "user_id": "owner", "session_id": session,
                                  "turn_id": turn_id, "message": "hello", "attachments": []},
            )
            for kind in ("chat", "background"):
                key = f"{kind}-{turn_id}"
                await store.record_call({
                    "provider": "fixture", "model": key, "request_id": key, "dispatch_id": key,
                    "decision_id": "decision", "request_kind": "chat", "root_kind": kind,
                    "root_id": turn_id, "branch_id": "private-branch", "usage_available": True,
                    "total_tokens": 11, "attempt": 1, "cost_usd": 0.03125, "cost_currency": "CNY",
                })
        reader = build_chat_reader(runtime_paths=paths)
        traces = ChatTraceReadService()
        traces._runtime_trace_db_path = paths.runtime_trace_db_path
        monkeypatch.setattr(messages_content, "require_chat_read_service", lambda: reader)
        monkeypatch.setattr(messages_content, "get_chat_trace_read_service", lambda: traces)
        with get_container().api_runtime_dependencies.override(ApiRuntimeDependencies(llm_usage_store=store)):
            app = FastAPI()
            register_api_routes(app)
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                yield SimpleNamespace(
                    client=client, journal=journal, store=store, traces=traces, chat_path=paths.chat_db_path,
                )
    finally:
        await journal.shutdown()
        await chat.shutdown()


async def _trace(env, *admissions):
    scope = dict(run_id="run", turn_id="follow", user_id="owner", session_id="session")
    await env.journal.insert_run_manifest({**scope, "created_at_ms": 1001})
    for index, (kind, root) in enumerate(admissions, start=1):
        await env.journal.append_run_event({
            **scope, "sequence": index, "event_id": f"start-{index}",
            "event_type": "run_started" if index == 1 else "run_resumed",
            "payload": {"root_kind": kind, "root_id": root}, "created_at_ms": 1001 + index,
        })
    return {key: value for key, value in scope.items() if key != "run_id"}


@pytest.mark.asyncio
async def test_accepted_root_not_viewed_turn_owns_the_usage(trace_usage):
    env = trace_usage
    params = await _trace(env, ("chat", "root"), ("chat", "root"))
    result = await env.client.get("/api/messages/trace", params={**params, "root_id": "foreign"})
    assert result.status_code == 200
    body = result.json()
    assert body["trace"]["turn_id"] == "follow"
    usage = body["task_usage"]
    assert usage["observed_decisions"] == 1 and usage["dispatches"] == 1
    assert usage["cost_by_currency"] == [{"currency": "CNY", "amount": 0.03125}]
    assert usage["groups"][0]["model"] == "chat-root"
    assert "private-branch" not in result.text and "root_id" not in result.text
    assert "chat-root" not in str(await env.traces.aget_execution_detail(**params))
    for key in ("session_id", "user_id", "turn_id"):
        rejected = (await env.client.get("/api/messages/trace", params={**params, key: "elsewhere"})).json()
        assert rejected["success"] is False and rejected["task_usage"] is None and rejected["trace"] is None
    await env.store.clear_user_content()
    cleared = (await env.client.get("/api/messages/trace", params=params)).json()
    assert cleared["success"] is True and cleared["task_usage"] is None


@pytest.mark.asyncio
@pytest.mark.parametrize("admissions", [
    [("chat", "")], [("background", "root")], [("chat", "foreign")], [("chat", "unknown")],
    [("chat", "root"), ("chat", "follow")], [("chat", "root"), ("local", "root")],
])
async def test_unprovable_roots_never_supply_chat_usage(trace_usage, admissions):
    params = await _trace(trace_usage, *admissions)
    result = await trace_usage.client.get("/api/messages/trace", params=params)
    assert result.status_code == 200
    assert result.json()["success"] is True
    assert result.json()["task_usage"] is None


@pytest.mark.asyncio
@pytest.mark.parametrize("retired", ["root", "follow"])
async def test_retirement_during_usage_read_invalidates_accounting(trace_usage, monkeypatch, retired):
    env = trace_usage
    params = await _trace(env, ("chat", "root"))
    read = env.store.get_task_usage

    async def retire_before_return(**scope):
        report = await read(**scope)
        assert report is not None
        async with aiosqlite.connect(env.chat_path) as db:
            await db.execute(
                "INSERT INTO chat_retired_turns(turn_key, retired_at_ms) VALUES (?, ?)",
                (identity_key("chat-turn", retired), 1005),
            )
            await db.commit()
        return report

    monkeypatch.setattr(env.store, "get_task_usage", retire_before_return)
    result = await env.client.get("/api/messages/trace", params=params)
    assert result.status_code == 200
    assert result.json()["task_usage"] is None


@pytest.mark.asyncio
@pytest.mark.parametrize("state", ["unbound", "error", "same_turn"])
async def test_usage_is_optional_and_absence_never_creates_a_zero(trace_usage, monkeypatch, state, caplog):
    env = trace_usage
    params = await _trace(env, ("chat", "follow"))
    if state == "unbound":
        monkeypatch.setattr(messages_content, "get_api_runtime_dependencies", ApiRuntimeDependencies)
    if state == "error":
        read = AsyncMock(side_effect=RuntimeError("private ledger content 913452"))
        monkeypatch.setattr(env.store, "get_task_usage", read)
    response = await env.client.get("/api/messages/trace", params=params)
    body = response.json()
    assert response.status_code == 200 and body["success"]
    assert body["trace"]["summary"]["turn_id"] == "follow"
    if state == "same_turn":
        assert body["task_usage"]["groups"][0]["model"] == "chat-follow"
    else:
        assert body["task_usage"] is None
    assert "private ledger content 913452" not in response.text + caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize("wrong", ["user_id", "session_id", "turn_id", "summary"])
async def test_a_different_trace_cannot_supply_details_or_accounting(trace_usage, monkeypatch, wrong):
    env = trace_usage
    params = await _trace(env, ("chat", "follow"))
    snapshot = await env.traces.aget_trace_snapshot(**params)
    assert snapshot is not None
    if wrong == "summary":
        snapshot.summary.turn_id = "other"
    else:
        setattr(snapshot, wrong, "other")
    monkeypatch.setattr(env.traces, "aget_trace_snapshot", AsyncMock(return_value=snapshot))
    ledger = AsyncMock()
    monkeypatch.setattr(env.store, "get_task_usage", ledger)
    response = await env.client.get("/api/messages/trace", params=params)
    assert response.status_code == 200
    assert response.json() == {**params, "success": False, "trace": None, "task_usage": None}
    ledger.assert_not_awaited()
