"""Exercise contextual admission with real tool schemas and scoped runtime stores."""

from _shared.capability_tools import dispatch_registered
from magi_plugin_sdk.run_trigger import RunTrigger
import json
from types import SimpleNamespace

import pytest

from agent.agent_run_helpers import run_agent
from agent.permission_helpers import AllowAllPermissionGateway
from magi.agent.background import (
    BackgroundTask,
    BackgroundTaskSpec,
    BackgroundTaskStatus,
    BackgroundTaskStore,
)
from magi.agent.execution.instructions import RunInstructions
from magi.agent.execution.capability_resolver import CapabilityResolver
from magi.agent.execution.function_calling import FunctionCallingOrchestrator, ToolCall
from magi.agent.execution.function_calling.run_input import AgentRunRequest
from magi.agent.execution.function_calling.step_models import FunctionCallingStepState
from magi.agent.execution.function_calling.tool_exposure import refresh_contextual_tools
from magi.agent.execution.function_calling.tools import build_tools_parameter
from magi.agent.execution.model_capabilities import ModelCapabilityProfile
from magi.agent.execution.reasoning import ReasoningPolicy, ReasoningPreference, ReasoningState
from magi.agent.execution.tool_metadata import resolve_tool_capability_metadata
from magi.agent.turn_input import UserTurnInput
from magi.config.models import ThinkingDepth
from magi.control.session_store import ControlSessionStore
from magi.tools.builtin.catalog import CORE_TOOL_CLASSES
from magi.bootstrap.runtime_tools import register_runtime_tools
from magi.tools.registry import ToolRegistry
from magi.core.tool_context import ToolExecutionContext


@pytest.fixture
def runtime(monkeypatch, runtime_paths_with_schema):
    registry = ToolRegistry()
    for tool_class in CORE_TOOL_CLASSES:
        registry.register(tool_class)
    register_runtime_tools(registry)
    control_store = ControlSessionStore()
    task_store = BackgroundTaskStore(
        db_path=str(runtime_paths_with_schema.background_tasks_db_path)
    )
    registry.bind_tool_effect_ledger(task_store)
    monkeypatch.setattr(
        "magi.agent.execution.function_calling.tool_exposure.resolve_control_session_store",
        lambda: control_store,
    )
    monkeypatch.setattr(
        "magi.control.tools.plan_mode_tool.resolve_control_session_store",
        lambda: control_store,
    )
    monkeypatch.setattr(
        "magi.agent.execution.function_calling.tool_exposure.resolve_background_task_manager",
        lambda: SimpleNamespace(store=task_store),
    )
    host = SimpleNamespace(
        tool_registry=registry,
        _build_tools_parameter=lambda names: build_tools_parameter(registry, names),
        provider_bridge=SimpleNamespace(resolve_effective_reasoning_depth=lambda depth: depth),
    )
    return host, control_store, task_store


def _request(**kwargs):
    return AgentRunRequest.headless(
        turn=UserTurnInput(text="Continue the task"),
        selected_tools=[],
        user_id="alice",
        session_id="session-a",
        execution_preset="chat",
        model_context_port=None,
        **kwargs,
    )


def _state(host, request, selected=None):
    names = (
        selected
        if selected is not None
        else list(CapabilityResolver(host.tool_registry).resolve().initial_exposed_tools)
    )
    return FunctionCallingStepState(
        instructions=RunInstructions(""),
        messages=[],
        effective_system_prompt=request.system_prompt,
        selected_tool_names=names,
        tools=host._build_tools_parameter(names),
        reasoning_policy=request.reasoning_policy,
        reasoning_state=ReasoningState.start(request.reasoning_policy),
    )


async def _task(store, *, user="alice", session="session-a", status=BackgroundTaskStatus.RUNNING):
    task = BackgroundTask.new(
        BackgroundTaskSpec(
            trigger=RunTrigger("agent_self", None, user, "background"),
            user_id=user,
            session_id=session,
            origin_turn_id="turn-a",
            title="Research",
            goal="Prepare a report",
        )
    )
    task.status = status
    await store.create_task(task)
    return task


@pytest.mark.asyncio
async def test_plan_exit_follows_live_session_state(runtime):
    host, store, _ = runtime
    request = _request()
    state = _state(host, request)
    await store.enter_plan_mode("session-b")
    await refresh_contextual_tools(host, state=state, run_input=request)
    assert "exit_plan_mode" not in state.selected_tool_names
    await store.enter_plan_mode("session-a")
    await refresh_contextual_tools(host, state=state, run_input=request)
    assert "exit_plan_mode" in state.contextual_resident_tools
    assert "exit_plan_mode" in {item["function"]["name"] for item in state.tools}
    await store.exit_plan_mode("session-a")
    await refresh_contextual_tools(host, state=state, run_input=request)
    assert "exit_plan_mode" not in state.selected_tool_names


@pytest.mark.asyncio
async def test_reasoning_control_requires_reachable_provider_change(runtime):
    host, _, _ = runtime
    request = _request()
    state = _state(host, request)
    host.provider_bridge.resolve_effective_reasoning_depth = lambda depth: ThinkingDepth.NONE
    await refresh_contextual_tools(host, state=state, run_input=request)
    assert "request_reasoning_depth" not in state.selected_tool_names
    # Adjacent settings may collapse, but MAX is reachable within the budget.
    host.provider_bridge.resolve_effective_reasoning_depth = lambda depth: (
        ThinkingDepth.MAX if depth is ThinkingDepth.MAX else ThinkingDepth.HIGH
    )
    await refresh_contextual_tools(host, state=state, run_input=request)
    assert "request_reasoning_depth" in state.selected_tool_names
    assert state.reasoning_state.escalation_count == 0
    while state.reasoning_state.escalate(
        request.reasoning_policy, reason="test", resolve=host.provider_bridge.resolve_effective_reasoning_depth,
    ):
        pass
    await refresh_contextual_tools(host, state=state, run_input=request)
    assert "request_reasoning_depth" not in state.selected_tool_names


@pytest.mark.asyncio
async def test_fixed_effort_applies_to_tool_followup_and_blocks_changed_connections(runtime, monkeypatch):
    from magi.core.reasoning import FixedReasoning, ReasoningEffort

    host, _, _ = runtime
    adapter = SimpleNamespace(
        model_name="gemini-4-neon", provider_name="gemini", provider_instance_id="g1",
        base_url="https://test.invalid/v1", provider_plan=None, _model_vendor_override=None,
    )
    orchestrator = FunctionCallingOrchestrator(
        tool_registry=host.tool_registry, llm_adapter=adapter, permission_gateway=AllowAllPermissionGateway(),
    )
    options = orchestrator.provider_bridge.reasoning_options()
    fixed = FixedReasoning(model_key=options.model_key, effort=ReasoningEffort.XHIGH)
    policy = ReasoningPolicy.from_preference(ReasoningPreference.AUTO, fixed=fixed)
    steps = []

    async def model_call(**kwargs):
        steps.append(kwargs)
        if len(steps) > 1:
            return {"content": "Ready."}
        call = ToolCall(id="time", name="current_time", arguments={})
        return {
            "assistant_message": {"role": "assistant", "content": "", "tool_calls": [
                {"id": "time", "type": "function", "function": {"name": "current_time", "arguments": "{}"}},
            ]},
            "tool_calls": [call],
        }

    monkeypatch.setattr(orchestrator, "_call_llm_with_tools", model_call)
    args = dict(turn=UserTurnInput(text="What is the current time?"), system_prompt="Answer briefly.",
                selected_tools=["current_time"], user_id="alice", session_id="session-a")
    outcome = await run_agent(orchestrator, **args, reasoning_policy=policy)
    assert outcome.succeeded
    assert [s["thinking_depth"] for s in steps] == [ThinkingDepth.XHIGH, ThinkingDepth.XHIGH]
    assert all("request_reasoning_depth" not in {t["function"]["name"] for t in s["tools"]} for s in steps)
    adapter.provider_instance_id = "g2"
    changed = await run_agent(orchestrator, **args, reasoning_policy=ReasoningPolicy.from_dict(policy.to_dict()))
    assert changed.status == "blocked" and changed.failure_reason == "reasoning_changed"
    assert len(steps) == 2
    assert (await run_agent(orchestrator, **args)).succeeded
    assert steps[-1]["thinking_depth"] is ThinkingDepth.LOW


@pytest.mark.asyncio
async def test_reasoning_decisions_reach_the_next_model_step(runtime, monkeypatch):
    from magi.llm.provider_bridge import LLMProviderBridge

    host, _, _ = runtime
    orchestrator = FunctionCallingOrchestrator(
        tool_registry=host.tool_registry,
        llm_adapter=SimpleNamespace(model_name="fake-model", provider_name="fake-provider"),
        permission_gateway=AllowAllPermissionGateway(),
    )
    monkeypatch.setattr(LLMProviderBridge, "resolve_effective_reasoning_depth", lambda self, depth: depth)
    steps = []

    async def model_call(**kwargs):
        steps.append(kwargs)
        if len(steps) > 1:
            return {"content": "Ready."}
        calls = [
            ToolCall(id=f"depth-{i}", name="request_reasoning_depth", arguments={"reason": reason})
            for i, reason in enumerate(("task_complexity", "conflicting_evidence"))
        ]
        return {
            "assistant_message": {
                "role": "assistant", "content": "",
                "tool_calls": [
                    {"id": c.id, "type": "function", "function": {
                        "name": c.name, "arguments": json.dumps(c.arguments),
                    }} for c in calls
                ],
            },
            "tool_calls": calls,
        }

    monkeypatch.setattr(orchestrator, "_call_llm_with_tools", model_call)
    outcome = await run_agent(
        orchestrator,
        turn=UserTurnInput(text="Continue with the analysis."),
        system_prompt="Provide a concise analysis.",
        selected_tools=["current_time"],
        user_id="alice",
        session_id="session-a",
        reasoning_policy=ReasoningPolicy.from_preference(ReasoningPreference.FAST),
    )

    assert outcome.succeeded
    assert [step["thinking_depth"] for step in steps] == [ThinkingDepth.NONE, ThinkingDepth.LOW]
    tool_messages = [m for m in steps[1]["messages"] if m["role"] == "tool"]
    assert [m["tool_call_id"] for m in tool_messages] == ["depth-0", "depth-1"]
    observations = [json.loads(m["content"]) for m in tool_messages]
    assert all(o["success"] for o in observations)
    approved, denied = [o["data"] for o in observations]
    assert approved["status"] == "approved"
    assert denied["status"] == "denied"
    assert approved["effective_depth"] == denied["effective_depth"] == "low"
    assert denied["next_action"] == "continue_at_current_depth"
    assert "request_reasoning_depth" not in {t["function"]["name"] for t in steps[1]["tools"]}


@pytest.mark.asyncio
async def test_task_admission_uses_owner_session_and_nonterminal_status(runtime):
    host, _, store = runtime
    request = _request()
    state = _state(host, request)
    await _task(store, user="bob")
    await _task(store, session="session-b")
    await _task(store, status=BackgroundTaskStatus.SUCCEEDED)
    await refresh_contextual_tools(host, state=state, run_input=request)
    assert "task_query" not in state.selected_tool_names
    own = await _task(store, status=BackgroundTaskStatus.SUSPENDED_WAITING_USER)
    await refresh_contextual_tools(host, state=state, run_input=request)
    assert "task_query" in state.selected_tool_names
    own.status = BackgroundTaskStatus.SUCCEEDED
    await store.update_task(own)
    await refresh_contextual_tools(host, state=state, run_input=request)
    assert "task_query" in state.selected_tool_names
    fresh_state = _state(host, request)
    await refresh_contextual_tools(host, state=fresh_state, run_input=request)
    assert "task_query" not in fresh_state.selected_tool_names


@pytest.mark.asyncio
async def test_child_and_toolless_models_do_not_gain_chat_controls(runtime):
    host, store, tasks = runtime
    await store.enter_plan_mode("session-a")
    await _task(tasks)
    child = _request(parent_run_id="parent")
    state = _state(host, child, selected=["file_read"])
    await refresh_contextual_tools(host, state=state, run_input=child)
    assert state.selected_tool_names == ["file_read"]
    toolless = _request(model_capabilities=ModelCapabilityProfile(supports_tool_calls=False))
    state = _state(host, toolless, selected=[])
    await refresh_contextual_tools(host, state=state, run_input=toolless)
    assert state.tools == []


@pytest.mark.asyncio
async def test_plan_mode_allows_discovery_and_queries_but_blocks_writes(runtime):
    host, store, _ = runtime
    await store.enter_plan_mode("session-a")
    for name in (
        "web-search",
        "web-fetch",
        "find-relevant-tools",
        "current_time",
        "environment_query",
        "task_query",
        "trace_query",
    ):
        effect = resolve_tool_capability_metadata(host.tool_registry, name).effect_class.value
        assert store.plan_allows("session-a", name, effect)
    for name in ("file_write", "bash", "batch_create", "schedule"):
        effect = resolve_tool_capability_metadata(host.tool_registry, name).effect_class.value
        assert not store.plan_allows("session-a", name, effect)


@pytest.mark.asyncio
async def test_plan_tools_update_actual_next_model_catalog(runtime, monkeypatch):
    host, store, _ = runtime
    orchestrator = FunctionCallingOrchestrator(
        tool_registry=host.tool_registry,
        llm_adapter=SimpleNamespace(model_name="fake-model", provider_name="fake-provider"),
        permission_gateway=AllowAllPermissionGateway(),
    )
    snapshots = []

    async def model_call(**kwargs):
        snapshots.append({tool["function"]["name"] for tool in kwargs["tools"]})
        if len(snapshots) == 3:
            return {"content": "Plan is ready."}
        name = "enter_plan_mode" if len(snapshots) == 1 else "exit_plan_mode"
        arguments = {} if len(snapshots) == 1 else {"plan": "Inspect, then implement."}
        call = ToolCall(id=f"call-{len(snapshots)}", name=name, arguments=arguments)
        return {
            "assistant_message": {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": call.id,
                        "type": "function",
                        "function": {"name": name, "arguments": "{}"},
                    }
                ],
            },
            "tool_calls": [call],
        }

    monkeypatch.setattr(orchestrator, "_call_llm_with_tools", model_call)
    outcome = await run_agent(
        orchestrator,
        turn=UserTurnInput(text="Plan the task"),
        system_prompt="Help plan the task.",
        selected_tools=["enter_plan_mode"],
        user_id="alice",
        session_id="session-a",
        max_iterations=4,
    )
    assert outcome.status == "completed"
    assert len(snapshots) == 3
    assert "exit_plan_mode" not in snapshots[0]
    assert "exit_plan_mode" in snapshots[1]
    assert "exit_plan_mode" not in snapshots[2]
    assert not store.plan_state("session-a").active


@pytest.mark.asyncio
async def test_history_query_stays_discoverable_without_active_tasks(runtime):
    host, _, _ = runtime
    result = await dispatch_registered(host.tool_registry,
        "find-relevant-tools",
        {"query": "task_query background task status result summary", "limit": 1},
        ToolExecutionContext(
            agent_id="chat", env_vars={"user_id": "alice", "session_id": "session-a"}
        ),
    )
    assert result.success
    assert result.data["recommended_tools"] == ["task_query"]
    for name in ("exit_plan_mode", "request_reasoning_depth"):
        result = await dispatch_registered(host.tool_registry,
            "find-relevant-tools",
            {"query": name, "limit": 2},
            ToolExecutionContext(agent_id="chat"),
        )
        assert name not in result.data["recommended_tools"]


@pytest.mark.asyncio
async def test_checkpoint_preserves_discovery_and_refreshes_contextual_controls(
    runtime, monkeypatch
):
    from magi.agent.execution.checkpoint import AgentRunCheckpoint

    host, _, _ = runtime
    request = _request()
    state = _state(
        host, request, selected=["enter_plan_mode", "exit_plan_mode", "trace_query", "task_query"]
    )
    checkpoint = AgentRunCheckpoint(
        instructions=RunInstructions(""),
        user_id="alice", session_id="session-a", turn_id=None,
        requires_authorization=False, allow_memory_lookup=True,
        run_id="restored-run",
        messages=[],
        effective_system_prompt=request.system_prompt,
        selected_tool_names=state.selected_tool_names,
        iteration=2,
        reasoning_policy=state.reasoning_policy,
        reasoning_state=state.reasoning_state,
        tool_expansion_count=2,
    )
    orchestrator = FunctionCallingOrchestrator(
        tool_registry=host.tool_registry,
        llm_adapter=SimpleNamespace(model_name="fake-model", provider_name="fake-provider"),
        permission_gateway=AllowAllPermissionGateway(),
    )
    snapshots = []

    async def model_call(**kwargs):
        snapshots.append({tool["function"]["name"] for tool in kwargs["tools"]})
        return {"content": "Restored."}

    monkeypatch.setattr(orchestrator, "_call_llm_with_tools", model_call)
    outcome = await orchestrator.run(_request(checkpoint=checkpoint))
    assert outcome.status == "completed"
    assert outcome.iterations == 3
    assert {"trace_query", "task_query"}.issubset(snapshots[0])
    assert "exit_plan_mode" not in snapshots[0]


@pytest.mark.asyncio
async def test_deferred_tools_can_be_discovered_sequentially_in_one_run(runtime, monkeypatch):
    from magi.agent.batch.tools.batch_create_tool import BatchCreateTool

    host, _, _ = runtime
    assert isinstance(host.tool_registry.get_tool("batch_create"), BatchCreateTool)
    orchestrator = FunctionCallingOrchestrator(
        tool_registry=host.tool_registry,
        llm_adapter=SimpleNamespace(model_name="fake-model", provider_name="fake-provider"),
        permission_gateway=AllowAllPermissionGateway(),
    )
    snapshots = []

    async def model_call(**kwargs):
        names = {tool["function"]["name"] for tool in kwargs["tools"]}
        snapshots.append(names)
        if len(snapshots) == 3:
            return {"content": "Capabilities ready."}
        query = (
            "trace_query execution traces tool failures logs"
            if len(snapshots) == 1
            else "batch_create long-running batch job homogeneous items"
        )
        call = ToolCall(
            id=f"discover-{len(snapshots)}",
            name="find-relevant-tools",
            arguments={
                "query": query,
                "limit": 1,
            },
        )
        return {
            "assistant_message": {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": call.id,
                        "type": "function",
                        "function": {"name": call.name, "arguments": "{}"},
                    }
                ],
            },
            "tool_calls": [call],
        }

    monkeypatch.setattr(orchestrator, "_call_llm_with_tools", model_call)
    resolution = CapabilityResolver(host.tool_registry).resolve()
    outcome = await run_agent(
        orchestrator,
        turn=UserTurnInput(text="Find the tools for reviewing and repeating a job"),
        system_prompt="Help with the task.",
        selected_tools=list(resolution.initial_exposed_tools),
        user_id="alice",
        session_id="session-a",
        max_iterations=4,
    )
    assert outcome.status == "completed"
    assert not {"trace_query", "batch_create"} & snapshots[0]
    assert "trace_query" in snapshots[1]
    assert {"trace_query", "batch_create"}.issubset(snapshots[2])


@pytest.mark.asyncio
@pytest.mark.parametrize("preset", ["skill", "child_review", "batch", "background"])
async def test_unattended_scope_filters_resumed_and_expanded_names(runtime, preset):
    from magi.agent.execution.checkpoint import AgentRunCheckpoint
    from magi.agent.execution.function_calling.loop_runner import FunctionCallingLoopRunner

    host, _, _ = runtime
    request = _request()
    policy = request.reasoning_policy
    restricted = ["bash", "file_write", "shell_job", "skill_test", "mcp__x__list", "system_settings"]
    checkpoint = AgentRunCheckpoint(
        instructions=RunInstructions(""),
        user_id="alice", session_id="session-a", turn_id=None,
        requires_authorization=False, allow_memory_lookup=False,
        run_id="resumed-child", messages=[], effective_system_prompt=request.system_prompt,
        selected_tool_names=restricted + ["file_read", "memory_query"], iteration=1,
        reasoning_policy=policy, reasoning_state=ReasoningState.start(policy),
    )
    child = AgentRunRequest.headless(
        turn=request.turn, user_id="alice", session_id="session-a", selected_tools=[],
        execution_preset=preset, checkpoint=checkpoint,
    )
    runtime_host = FunctionCallingOrchestrator(
        tool_registry=host.tool_registry, llm_adapter=SimpleNamespace(model_name="offline", provider_name="test"),
    )
    state = FunctionCallingLoopRunner(runtime_host)._build_initial_state(child)
    assert state.selected_tool_names == ["file_read"]
    assert [tool["function"]["name"] for tool in state.tools] == ["file_read"]
    state.selected_tool_names.extend(restricted + ["memory_query"])
    assert await refresh_contextual_tools(host, state=state, run_input=child)
    assert state.selected_tool_names == ["file_read"]


@pytest.mark.asyncio
@pytest.mark.parametrize("limit", [1, 2, 3])
async def test_explicit_write_and_verifier_travel_together_at_the_provider(runtime, limit):
    host, _, _ = runtime
    registry = host.tool_registry
    resolution = CapabilityResolver(registry).resolve(pinned_tools=["file_write"])
    runner = FunctionCallingOrchestrator(
        tool_registry=registry,
        llm_adapter=SimpleNamespace(model_name="offline", provider_name="test"),
        permission_gateway=AllowAllPermissionGateway(),
    )
    seen = []

    async def reply(**kwargs):
        seen.append({item["function"]["name"] for item in kwargs["tools"]})
        return {"content": "The capabilities are ready."}

    runner._call_llm_with_tools = reply
    result = await run_agent(
        runner, turn=UserTurnInput(text="Check your capabilities."), user_id="alice",
        system_prompt="Test", session_id="session-a",
        selected_tools=list(resolution.initial_exposed_tools),
        capability_resolution=resolution.to_event_payload(),
        model_capabilities=ModelCapabilityProfile(max_tool_schemas=limit),
    )
    if limit == 1:
        assert result.failure_reason == "tool_schema_limit_exceeded"
        assert seen == []
    else:
        assert result.status == "completed"
        assert seen == [{"file_write", "verify"} | ({"find-relevant-tools"} if limit == 3 else set())]


@pytest.mark.asyncio
async def test_missing_attachment_and_disappearing_verifier_fail_closed(runtime):
    from magi.agent.execution.checkpoint import AgentRunCheckpoint
    from magi.agent.execution.function_calling.loop_runner import FunctionCallingLoopRunner

    host, _, _ = runtime
    registry = host.tool_registry
    executor = FunctionCallingOrchestrator(
        tool_registry=registry,
        llm_adapter=SimpleNamespace(model_name="offline", provider_name="test"),
        permission_gateway=AllowAllPermissionGateway(),
    )

    async def no_provider(**_kwargs):
        pytest.fail("Missing pinned capabilities must fail before model dispatch")

    executor._call_llm_with_tools = no_provider
    missing = CapabilityResolver(registry).resolve(required_tools=["missing_asset_resolver"])
    assert missing.required_tools == ("missing_asset_resolver",)
    outcome = await run_agent(
        executor, turn=UserTurnInput(text="Inspect this file."), user_id="alice", session_id="session-a",
        selected_tools=list(missing.initial_exposed_tools), system_prompt="Test",
        capability_resolution=missing.to_event_payload(),
    )
    assert outcome.failure_reason == "required_tool_unavailable"

    resolution = CapabilityResolver(registry).resolve(pinned_tools=["file_edit"])
    request = _request()
    request.capability_resolution = resolution.to_event_payload()
    request.selected_tools = list(resolution.initial_exposed_tools)
    state = FunctionCallingLoopRunner(executor)._build_initial_state(request)
    state.reasoning_state = ReasoningState.start(request.reasoning_policy)
    checkpoint = executor._build_checkpoint(state, reason="suspend", note="")
    request.checkpoint = AgentRunCheckpoint.from_dict(checkpoint.to_dict())
    request.capability_resolution = {}
    assert request.checkpoint.required_tool_names == {"file_edit", "verify"}
    assert registry.unregister("verify")
    outcome = await executor.run(request)
    assert outcome.failure_reason == "required_tool_unavailable"


@pytest.mark.asyncio
@pytest.mark.parametrize("window", [8192, 16384, 128000])
@pytest.mark.parametrize("allow_write", [True, False])
async def test_discover_then_request_and_verify_real_workspace_write(runtime, tmp_path, window, allow_write):
    import json
    from agent.control.test_permission_gateway import _make_gateway, UserPromptResponse
    from magi.control.settings import PermissionMode
    from magi.llm.model_context import ModelContextProfile, ResolvedModel

    registry = runtime[0].tool_registry
    prompts = []
    target = tmp_path / "sample.json"

    async def decide(request, **_kwargs):
        prompts.append(request.tool_name)
        return UserPromptResponse(allow=allow_write or request.tool_name != "file_write")

    gateway, rules = await _make_gateway(mode=PermissionMode.ALL, prompter=decide)
    model = ResolvedModel(
        SimpleNamespace(model_name="offline", provider_name="test"),
        ModelContextProfile("test", "offline", window, 2048),
    )
    runner = FunctionCallingOrchestrator(
        tool_registry=registry, active_model_provider=lambda: model, permission_gateway=gateway,
    )
    seen = []

    async def reply(**kwargs):
        seen.append({tool["function"]["name"] for tool in kwargs["tools"]})
        if len(seen) == 1:
            name, params = "find-relevant-tools", {"query": "file_write", "limit": 1}
            assert "file_write" not in seen[0]
        elif len(seen) == 2:
            assert {"file_write", "verify"}.issubset(seen[1])
            assert "file_write" not in prompts
            name, params = "file_write", {"path": str(target), "content": '{"ready":true}'}
        elif len(seen) == 3 and allow_write:
            name, params = "verify", {"mode": "paths", "paths": [str(target)]}
        else:
            return {"content": "Verified." if allow_write else "Permission denied."}
        assert name in seen[-1]
        call = ToolCall(id=f"call-{len(seen)}", name=name, arguments=params)
        return {
            "assistant_message": {"role": "assistant", "content": "", "tool_calls": [{
                "id": call.id, "type": "function",
                "function": {"name": name, "arguments": json.dumps(params)},
            }]},
            "tool_calls": [call],
        }

    runner._call_llm_with_tools = reply
    resolution = CapabilityResolver(registry).resolve()
    try:
        result = await run_agent(
            runner, turn=UserTurnInput(text="Write sample.json and verify it."), user_id="alice",
            system_prompt="Test discovery", session_id="session-a",
            execution_workspace=str(tmp_path), selected_tools=list(resolution.initial_exposed_tools),
            capability_resolution=resolution.to_event_payload(),
            model_capabilities=ModelCapabilityProfile(max_tool_schemas=3),
            max_iterations=5,
        )
        assert prompts.count("file_write") == 1
        if allow_write:
            assert target.read_bytes() == b'{"ready":true}'
            assert result.status == "completed", result
            assert len(seen) == 4
        else:
            assert not target.exists()
            assert result.status == "blocked" and result.failure_reason == "action_denied"
            assert result.delivery_status == "none" and not result.effects.applied
        assert all(len(tools) <= 3 for tools in seen)
    finally:
        await rules.close()


@pytest.mark.asyncio
async def test_discovery_does_not_authorize_a_call_in_the_same_model_decision(runtime, tmp_path):
    import json

    class Gateway(AllowAllPermissionGateway):
        def __init__(self):
            self.seen = []

        async def gate(self, **kwargs):
            self.seen.append(kwargs["tool_name"])
            return await super().gate(**kwargs)

    gateway = Gateway()
    runner = FunctionCallingOrchestrator(
        tool_registry=runtime[0].tool_registry, permission_gateway=gateway,
        llm_adapter=SimpleNamespace(model_name="offline", provider_name="test"),
    )
    source = tmp_path / "input.txt"
    source.write_text("Example")
    decisions = 0

    async def reply(**kwargs):
        nonlocal decisions
        decisions += 1
        names = {item["function"]["name"] for item in kwargs["tools"]}
        if decisions == 1:
            assert "file_read" not in names
            calls = [
                ToolCall("discover", "find-relevant-tools", {"query": "file_read", "limit": 1}),
                ToolCall("premature", "file_read", {"path": str(source)}),
            ]
        elif decisions == 2:
            assert gateway.seen == ["find-relevant-tools"]
            assert "file_read" in names
            assert "TOOL_NOT_OFFERED" in str(kwargs["messages"])
            calls = [ToolCall("admitted", "file_read", {"path": str(source)})]
        else:
            assert "Example" in str(kwargs["messages"])
            return {"content": "Example"}
        return {
            "assistant_message": {"role": "assistant", "content": "", "tool_calls": [
                {"id": call.id, "type": "function",
                 "function": {"name": call.name, "arguments": json.dumps(call.arguments)}}
                for call in calls
            ]},
            "tool_calls": calls,
        }

    runner._call_llm_with_tools = reply
    outcome = await run_agent(
        runner, turn=UserTurnInput(text="Inspect the sample."), user_id="alice", session_id="session-a",
        system_prompt="Test", selected_tools=["find-relevant-tools"],
        execution_workspace=str(tmp_path), max_iterations=4,
    )
    assert outcome.status == "completed", outcome
    assert gateway.seen == ["find-relevant-tools", "file_read"]
    assert decisions == 3


@pytest.mark.asyncio
async def test_fast_chat_keeps_the_requested_minimum_for_the_wire(runtime, monkeypatch):
    host, _, _ = runtime
    orchestrator = FunctionCallingOrchestrator(
        tool_registry=host.tool_registry,
        llm_adapter=SimpleNamespace(model_name="gemini-helium", provider_name="gemini"),
        permission_gateway=AllowAllPermissionGateway(),
    )
    sent = []

    async def model_call(**kwargs):
        sent.append(kwargs["thinking_depth"])
        return {"content": "Ready."}

    monkeypatch.setattr(orchestrator, "_call_llm_with_tools", model_call)
    await run_agent(
        orchestrator, turn=UserTurnInput(text="What time is it?"),
        system_prompt="Provide a short response.", selected_tools=["current_time"],
        user_id="alice", session_id="session-a",
        reasoning_policy=ReasoningPolicy.from_preference(ReasoningPreference.FAST),
    )
    assert sent == [ThinkingDepth.NONE]
    assert orchestrator.provider_bridge.resolve_effective_reasoning_depth(sent[0]) is ThinkingDepth.LOW
