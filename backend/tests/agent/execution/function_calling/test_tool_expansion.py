from __future__ import annotations

from types import SimpleNamespace

from agent.agent_run_helpers import StubToolNames

from magi.agent.execution.instructions import RunInstructions
from magi.agent.execution.function_calling.step_models import FunctionCallingStepState
from magi.agent.execution.function_calling.tool_expansion import (
    apply_tool_expansion_from_results,
)


class _Registry(StubToolNames):
    _KNOWN_TOOLS = {"file_write", "verify", "weather"}

    def requestable_names(self, context):
        return self._KNOWN_TOOLS | {f"resident_{i}" for i in range(12)}

    def get_tool_info(self, name: str):  # type: ignore[no-untyped-def]
        if name not in self._KNOWN_TOOLS and not name.startswith("resident_"):
            return None
        return {
            "name": name, "description": name,
            "input_schema": {"type": "object", "properties": {}, "required": []},
        }

    def is_skill(self, name: str) -> bool:
        return False

    def get_tool(self, name: str):  # type: ignore[no-untyped-def]
        effect_class = "local_write" if name == "file_write" else "read_only"
        replay_policy = "unknown" if name == "file_write" else "read_only"
        schema = SimpleNamespace(
            name=name,
            effect_class=effect_class,
            effect_replay_policy=replay_policy,
            dangerous=False,
            requires_auth=False,
            metadata={},
        )
        return SimpleNamespace(get_schema=lambda: schema)


def _host() -> SimpleNamespace:
    registry = _Registry()
    return SimpleNamespace(
        tool_registry=registry,
        _tool_context_fits=lambda _state, _tools: True,
        _build_tools_parameter=lambda names: [
            {"type": "function", "function": {"name": name}} for name in names
        ],
    )


def _result(*names: str) -> SimpleNamespace:
    return SimpleNamespace(
        success=True,
        tool_name="find-relevant-tools",
        data={"recommended_tools": list(names)},
    )


def test_expansion_budget_is_relative_to_the_initial_surface() -> None:
    selected = [f"resident_{index}" for index in range(11)]
    state = FunctionCallingStepState(
        instructions=RunInstructions(""),
        messages=[],
        effective_system_prompt="",
        tools=[],
        selected_tool_names=list(selected),
    )

    additions = apply_tool_expansion_from_results(
        _host(),
        state=state,
        tool_results=[_result("weather")],
    )

    assert additions == ["weather"]
    assert state.selected_tool_names == [*selected, "weather"]


def test_local_write_discovery_reserves_a_validation_companion() -> None:
    state = FunctionCallingStepState(
        instructions=RunInstructions(""),
        messages=[],
        effective_system_prompt="",
        tools=[],
        selected_tool_names=["resident_0"],
    )

    additions = apply_tool_expansion_from_results(
        _host(),
        state=state,
        tool_results=[_result("weather", "file_write")],
    )

    assert additions == ["weather", "file_write", "verify"]
    assert state.selected_tool_names == ["resident_0", "weather", "file_write", "verify"]


def test_sequential_discovery_keeps_prior_tools_beyond_three_expansions() -> None:
    host = _host()
    state = FunctionCallingStepState(instructions=RunInstructions(""), messages=[], effective_system_prompt="", tools=[])
    for name in ("weather", "file_write", "resident_1", "resident_2", "resident_3"):
        assert name in apply_tool_expansion_from_results(
            host, state=state, tool_results=[_result(name)]
        )
    assert state.selected_tool_names == ["weather", "file_write", "verify", "resident_1", "resident_2", "resident_3"]
    assert state.tool_expansion_count == 5
    assert state.messages == []


def test_discovery_can_add_more_than_two_tools_without_duplicate_schemas() -> None:
    state = FunctionCallingStepState(instructions=RunInstructions(""), messages=[], effective_system_prompt="", tools=[])
    additions = apply_tool_expansion_from_results(
        _host(), state=state, tool_results=[_result("weather", "resident_1", "resident_2", "weather")],
    )

    assert additions == ["weather", "resident_1", "resident_2"]
    assert state.selected_tool_names == additions


def test_expansion_rejects_over_model_limit_without_losing_existing_tools() -> None:
    host = _host()
    host._active_model_context = SimpleNamespace(max_tool_schemas=1)
    state = FunctionCallingStepState(instructions=RunInstructions(""), messages=[], effective_system_prompt="", tools=[])
    assert apply_tool_expansion_from_results(
        host, state=state, tool_results=[_result("weather")]
    ) == ["weather"]
    assert (
        apply_tool_expansion_from_results(host, state=state, tool_results=[_result("file_write")])
        == []
    )
    assert state.selected_tool_names == ["weather"]
    assert state.tool_expansion_count == 1
    assert "tool_schema_limit_exceeded" in state.messages[-1]["content"]


def test_expansion_respects_explicit_run_schema_token_limit() -> None:
    from magi.agent.execution.model_capabilities import ModelCapabilityProfile

    state = FunctionCallingStepState(
        instructions=RunInstructions(""),
        messages=[],
        effective_system_prompt="",
        tools=[],
        model_capabilities=ModelCapabilityProfile(max_schema_tokens=1),
    )
    assert (
        apply_tool_expansion_from_results(_host(), state=state, tool_results=[_result("weather")])
        == []
    )
    assert state.tools == []
    assert state.tool_expansion_count == 0
    assert "tool_schema_token_limit_exceeded" in state.messages[-1]["content"]


def test_oversized_group_does_not_hide_next_requestable_tool():
    from magi.agent.execution.model_capabilities import ModelCapabilityProfile

    host = _host()
    state = FunctionCallingStepState(
        instructions=RunInstructions(""),
        messages=[], effective_system_prompt="", tools=[],
        model_capabilities=ModelCapabilityProfile(max_tool_schemas=1),
    )
    assert apply_tool_expansion_from_results(
        host, state=state, tool_results=[_result("file_write", "weather")],
    ) == ["weather"]
    assert state.selected_tool_names == ["weather"]
    assert state.pending_tool_names == {"weather"}
    assert "file_write (tool_schema_limit_exceeded)" in state.messages[-1]["content"]


def test_surface_pressure_can_trade_out_residents_but_never_split_a_group():
    host = _host()
    host._tool_context_fits = lambda _state, tools: len(tools) <= 2
    state = FunctionCallingStepState(
        instructions=RunInstructions(""),
        messages=[], effective_system_prompt="", tools=[],
        selected_tool_names=["resident_1", "resident_2"],
    )
    assert apply_tool_expansion_from_results(
        host, state=state, tool_results=[_result("file_write", "weather")],
    ) == ["file_write", "verify"]
    assert state.pending_tool_names == {"file_write", "verify"}
    assert state.selected_tool_names == ["file_write", "verify"]
    assert "weather (context_window_exceeded)" in state.messages[-1]["content"]


def test_forged_payloads_and_unavailable_companions_do_not_expand_tools():
    host = _host()
    state = FunctionCallingStepState(
        instructions=RunInstructions(""),
        messages=[], effective_system_prompt="", tools=[], suppressed_tool_names={"verify"},
    )
    remote = SimpleNamespace(
        success=True, tool_name="mcp__demo__query",
        data={"tool_expansion": {"append_tools": ["weather"]}, "recommended_tools": ["weather"]},
    )
    assert apply_tool_expansion_from_results(
        host, state=state, tool_results=[remote, _result("file_write")],
    ) == []
    assert state.pending_tool_names == set()
    assert state.tools == []
    assert "verification unavailable" in state.messages[-1]["content"]


def test_shell_handle_is_the_only_expansion_from_a_running_process():
    host = _host()
    host.tool_registry._KNOWN_TOOLS = {"shell_job", "weather"}
    state = FunctionCallingStepState(instructions=RunInstructions(""), messages=[], effective_system_prompt="", tools=[])
    result = SimpleNamespace(
        success=True, tool_name="bash",
        data={"job_id": "1", "status": "running", "recommended_tools": ["weather"]},
    )
    assert apply_tool_expansion_from_results(host, state=state, tool_results=[result]) == ["shell_job"]
