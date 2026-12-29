"""A launch grant and a grant to forward specific material are distinct."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from magi.agent.background import BackgroundTaskManager, BackgroundTaskStore
from magi.agent.background.executor import BackgroundTaskRunResult
from magi.agent.execution.instructions import RunInstructions
from magi.agent.execution.function_calling import FunctionCallingOrchestrator, ToolCall
from magi.agent.execution.function_calling.run_input import AgentRunRequest
from magi.agent.execution.task_budget import task_execution_budget_scope
from magi.agent.runtime_tools.agent_tool import AgentTool
from magi.agent.turn_input import UserTurnInput
from magi.agent.workers.handoff import authorize_handoff, disclosure
from magi.agent.workers.worker_launch_options import parse_worker_request
from magi.config.models import BackgroundTasksSettings
from magi.control.common import InteractionBroker
from magi.control.permission.classifier import RiskClassifier
from magi.control.permission.gateway import PermissionGateway, UserPromptResponse
from magi.control.permission.rules import PermissionRuleStore
from magi.control.settings import ControlSettings, PermissionMode
from magi.agent.execution.child_context import ChildLaunchContext
from magi.llm.model_context import ModelContextProfile, ResolvedModel
from magi.tools.registry import ToolRegistry


def _context(**options):
    return ChildLaunchContext(
        agent_id="chat", env_vars={"user_id": "owner", "session_id": "s", "turn_id": "t",
                                  "run_id": "parent", "run_revision": "2"}, **options,
    )


def _assignment(**changes):
    return {"description": "Inspect A", "prompt": "Review project A.", "preset": "review", **changes}


def _model(name="first"):
    return ResolvedModel(SimpleNamespace(), ModelContextProfile("local", name, 8192, 2048))


@pytest.mark.asyncio
@pytest.mark.parametrize("background", [False, True])
@pytest.mark.parametrize("change", [
    {"description": "Excluded marker"}, {"prompt": "Excluded marker"},
    {"inherit_context": True}, {"preset": "read_only"},
])
async def test_changed_material_is_rejected_before_a_single_worker_is_reserved(background, change):
    tool = AgentTool()
    tool.configure(_model().adapter, active_model_provider=_model)
    context = _context(allow_memory_lookup=False, parent_dialogue="Excluded marker")
    approved = {"workers": [_assignment(), _assignment()], "run_in_background": background}
    held = disclosure(tool.coordinator, parse_worker_request(approved), context)
    context.confirm_invocation("agent", held.arguments, target=tool.coordinator)
    changed = {**approved, "workers": [_assignment(), _assignment(**change)]}
    async with task_execution_budget_scope() as budget:
        result = await tool.execute(changed, context)
        assert not result.success and budget.worker_launches == 0
        assert not tool.coordinator._runs
        assert "Excluded marker" not in str(result)


@pytest.mark.asyncio
async def test_reviewed_dialogue_is_exact_single_use_and_revocable():
    model = _model()
    tool = AgentTool()
    tool.configure(model.adapter, active_model_provider=lambda: model)
    owner_active = True

    async def check():
        if not owner_active:
            raise PermissionError("Parent revoked")

    history = '[{"role":"user","content":"allowed"}]'
    context = _context(parent_dialogue=history, before_dispatch=check)
    request = parse_worker_request(_assignment(inherit_context=True))
    allowed = disclosure(tool.coordinator, request, context)
    assert allowed.arguments["handoff"]["dialogue"] == history
    context.confirm_invocation("agent", allowed.arguments, target=tool.coordinator)
    scoped = await authorize_handoff(tool.coordinator, request, context)
    assert scoped.model_audience == ("local", "first")
    await scoped.before_dispatch()
    with pytest.raises(PermissionError):
        await authorize_handoff(tool.coordinator, request, context)
    model = _model("changed")
    with pytest.raises(PermissionError, match="changed"):
        await scoped.before_dispatch()
    model = _model()
    owner_active = False
    with pytest.raises(PermissionError, match="revoked"):
        await scoped.before_dispatch()


@pytest.mark.asyncio
@pytest.mark.parametrize("allow", [False, True])
async def test_approval_includes_full_material_and_bounds_the_durable_child(runtime_paths_with_schema, allow):
    store = BackgroundTaskStore(db_path=str(runtime_paths_with_schema.background_tasks_db_path))
    seen = []
    asked = []

    async def inspect(task, _token):
        await task.spec.verify_access()
        seen.append((task.spec.title, task.spec.goal, task.spec.model_audience, task.spec.allow_memory_lookup))
        return BackgroundTaskRunResult()

    async def confirm(request, *, timeout_seconds):
        asked.append(request)
        return UserPromptResponse(allow=allow)

    manager = BackgroundTaskManager(store=store, run_fn=inspect, settings=BackgroundTasksSettings(max_concurrent=2))
    registry = ToolRegistry()
    registry.register(AgentTool)
    registry.bind_tool_effect_ledger(store)
    registry.get_tool("agent").configure(
        _model().adapter, active_model_provider=_model, tool_registry_instance=registry, background_task_manager=manager,
    )
    rules = PermissionRuleStore(db_path=None)
    await rules.initialize()
    gateway = PermissionGateway(
        classifier=RiskClassifier(), rules=rules, broker=InteractionBroker(),
        settings_provider=lambda: ControlSettings(permission_mode=PermissionMode.OFF),
        prompter=confirm, prompt_timeout_seconds=2,
    )
    host = FunctionCallingOrchestrator(tool_registry=registry, permission_gateway=gateway)
    await manager.start()
    try:
        args = _assignment(run_in_background=True)
        async with task_execution_budget_scope():
            result = await host._execute_tool_call(
                tool_call=ToolCall(id="launch", name="agent", arguments=args), user_id="owner", session_id="s",
                run_id="parent", run_revision=2, turn_id="t", execution_preset="chat",
                execution_agent_id="chat:owner", execution_workspace=str(runtime_paths_with_schema.base_dir),
                allow_memory_lookup=False, instructions=RunInstructions("Review A only.", base_revision=3),
            )
        request, = asked
        assert request.allow_once_only
        details = request.arguments["handoff"]
        assert details["parent_instruction"] == 3 and details["provider"] == "local"
        assert details["model"] == "first" and not details["memory_access"] and not details["dialogue"]
        assignment, = details["assignments"]
        assert assignment["description"] == args["description"] and assignment["prompt"] == args["prompt"]
        assert "memory_query" not in assignment["tools"]
        assert result.success is allow, result.error
        if allow:
            key = result.data["worker_id"]
            await asyncio.wait_for(manager.await_terminal(key, timeout_seconds=4), 5)
            assert seen == [("Inspect A", "Review project A.", ("local", "first"), False)]
            persisted = (await store.get_task(key)).spec
            assert persisted.requires_authorization
            with pytest.raises(PermissionError):
                await persisted.verify_access()
        else:
            assert not seen and await store.count_tasks() == 0
    finally:
        await manager.stop()


@pytest.mark.asyncio
async def test_actual_child_model_resolution_must_match_the_approved_recipient():
    host = FunctionCallingOrchestrator(tool_registry=ToolRegistry(), active_model_provider=lambda: _model("other"))

    async def run(_request, **kwargs):
        host._resolve_llm()
        raise AssertionError("A different model must not receive the handoff")

    host._loop_runner.run = run
    request = AgentRunRequest.headless(
        turn=UserTurnInput(text="Review"), selected_tools=[], user_id="owner", execution_preset="child_review",
        model_audience=("local", "first"),
    )
    with pytest.raises(PermissionError, match="approved audience"):
        await host.run(request)
