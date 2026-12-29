"""Interleaved background parents must never share dialogue or model observations."""

from __future__ import annotations

from magi_plugin_sdk.run_trigger import RunTrigger
from _shared.chat_inputs import accept_chat_input
from magi.agent.budget_root import TaskBudgetRoot
from magi.config.models import BackgroundTasksSettings
import asyncio
import json
from types import SimpleNamespace

import pytest

from agent.permission_helpers import AllowAllPermissionGateway
from magi.agent.execution.capability_resolver import CapabilityResolver
from magi.agent.execution.function_calling import FunctionCallingOrchestrator
from magi.bootstrap.runtime_tools import register_runtime_tools
from magi.tools.builtin.catalog import CORE_TOOL_CLASSES
from magi.tools.registry import ToolRegistry
from magi.agent.background import (
    BackgroundTaskManager,
    BackgroundTaskSpec,
    BackgroundTaskStore,
    build_background_run_fn,
    TERMINAL_BACKGROUND_TASK_STATUSES,
)
from magi.agent.execution.function_calling import ToolCall
from magi.chat.storage.sqlite_store import SqliteChatRepository
from magi.control.session_store import ControlSessionStore
from magi.db.runner import run_upgrade_database


@pytest.mark.asyncio
@pytest.mark.parametrize("other_user", ["demo", "different"])
@pytest.mark.parametrize("chat_origin", [False, True])
async def test_parent_context_survives_interleaved_shared_orchestrator(tmp_path, other_user, chat_origin):
    root = tmp_path
    for key in ("background_tasks", "chat", "runtime_trace"):
        run_upgrade_database(key, root / (key + ".db"))
    store = BackgroundTaskStore(db_path=str(root / "background_tasks.db"))
    chat = SqliteChatRepository(db_path=str(root / "chat.db"))
    plans = ControlSessionStore(db_path=root / "runtime_trace.db")
    await plans.initialize()
    registry = ToolRegistry()
    for tool in CORE_TOOL_CLASSES:
        registry.register(tool)
    register_runtime_tools(registry)
    registry.bind_tool_effect_ledger(store)
    gateway = AllowAllPermissionGateway()
    host = FunctionCallingOrchestrator(
        tool_registry=registry,
        permission_gateway=gateway,
        llm_adapter=SimpleNamespace(model_name="offline", provider_name="test"),
    )
    runner = build_background_run_fn(
        function_calling_orchestrator=host,
        run_plan_store=plans,
        chat_task_budget_store=chat,
        background_task_budget_store=store,
    )
    manager = BackgroundTaskManager(store=store, run_fn=runner, settings=BackgroundTasksSettings(max_concurrent=2))
    registry.get_tool("agent").configure(
        llm_adapter=None,
        tool_registry_instance=registry,
        background_task_manager=manager,
    )
    first_waiting = asyncio.Event()
    second_entered = asyncio.Event()
    calls = []

    async def model(**kwargs):
        session = kwargs["session_id"]
        if kwargs["execution_preset"].startswith("child_"):
            messages = str(kwargs["messages"])
            calls.append(("orange-peel" in messages, "blue-berries" in messages))
            return {
                "content": json.dumps(
                    dict(
                        result_status="success",
                        summary="done",
                        findings=[],
                        evidence=[],
                        records=[],
                        gaps=[],
                        next_steps=[],
                    )
                )
            }
        if session == "session-B":
            second_entered.set()
            return {"content": "Done B."}
        if kwargs["iteration"] != 1:
            return {"content": "Done A."}
        first_waiting.set()
        await asyncio.wait_for(second_entered.wait(), 10)
        args = dict(
            action="launch",
            description="Fruit summary",
            prompt="Summarize the requested fruit.",
            inherit_context=True,
            run_in_background=True,
        )
        call = ToolCall(id="child-request", name="agent", arguments=args)
        return {
            "assistant_message": {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": call.id,
                        "type": "function",
                        "function": {"name": call.name, "arguments": json.dumps(args)},
                    }
                ],
            },
            "tool_calls": [call],
        }

    host._call_llm_with_tools = model
    names = list(CapabilityResolver(registry).resolve().initial_exposed_tools)

    async def enqueue(label, goal):
        await accept_chat_input(chat,
            session_id="session-" + label,
            user_id="demo" if label == "A" else other_user,
            turn_id="turn-" + label,
            message_text=goal,
            created_at_ms=100,
        )
        return await manager.enqueue(
            BackgroundTaskSpec(
                trigger=RunTrigger("agent_self", None, "demo" if label == "A" else other_user, "background"),
                user_id="demo" if label == "A" else other_user,
                session_id="session-" + label,
                run_id="run-" + label,
                origin_turn_id="turn-" + label,
                budget_root=TaskBudgetRoot("chat", "turn-" + label) if chat_origin else None,
                title=label,
                goal=goal,
                workspace_path=str(root),
                selected_tools=names,
            )
        )

    await manager.start()
    try:
        parent = await enqueue("A", "orange-peel")
        await asyncio.wait_for(first_waiting.wait(), 10)
        await enqueue("B", "blue-berries")
        for _ in range(200):
            rows = await store.list_tasks()
            if len(rows) == 3 and all(
                row.status in TERMINAL_BACKGROUND_TASK_STATUSES for row in rows
            ):
                break
            await asyncio.sleep(0.05)
        assert len(rows) == 3 and all(row.status.value == "succeeded" for row in rows)
        (child,) = [row for row in rows if row.spec.parent_run_id]
        assert child.spec.parent_run_id == "run-A"
        expected = TaskBudgetRoot("chat", "turn-A") if chat_origin else TaskBudgetRoot("background", parent.task_id)
        assert child.spec.budget_root == expected
        owner = chat if chat_origin else store
        usage = await owner.ensure_task_execution_budget(
            root_turn_id=expected.key, max_llm_calls=90, max_worker_launches=90,
        )
        assert usage[3] == 1
        assert child.spec.user_id == "demo" and child.spec.session_id == "session-A"
        assert "orange-peel" in child.spec.ephemeral_context
        assert "blue-berries" not in child.spec.ephemeral_context
        assert calls == [(True, False)]
    finally:
        await manager.stop()
        await plans.shutdown()


@pytest.mark.asyncio
async def test_withdrawal_during_inference_discards_late_answer(monkeypatch):
    from magi.agent.execution.function_calling.run_input import AgentRunRequest
    from magi.agent.turn_input import UserTurnInput
    import httpx
    from magi.llm import OpenAIAdapter

    active = True
    dispatched = []

    async def verify():
        if not active:
            raise PermissionError("Audience changed")

    async def infer(_transport, request):
        nonlocal active
        dispatched.append(request.url.host)
        active = False
        return httpx.Response(200, json={
            "id": "reply", "object": "chat.completion", "created": 1, "model": "test",
            "choices": [{"index": 0, "finish_reason": "stop", "message": {
                "role": "assistant", "content": "withheld",
            }}],
        })

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", infer)
    adapter = OpenAIAdapter(api_key="test", model="test", base_url="https://test.invalid")
    host = FunctionCallingOrchestrator(
        tool_registry=ToolRegistry(), permission_gateway=AllowAllPermissionGateway(), llm_adapter=adapter,
    )
    async with adapter._client:
        outcome = await host.run(AgentRunRequest.headless(
            turn=UserTurnInput(text="test"), selected_tools=[], user_id="owner", before_dispatch=verify,
        ))
    assert dispatched == ["test.invalid"]
    assert outcome.status == "blocked" and outcome.failure_reason == "authorization_changed"
    assert "withheld" not in str(outcome.to_dict())
