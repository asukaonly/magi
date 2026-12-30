"""User commands and model tools have distinct skill policies."""

from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from agent.permission_helpers import AllowAllPermissionGateway
from magi.agent.execution.instructions import RunInstructions
from magi.agent.execution.function_calling import FunctionCallingOrchestrator, ToolCall
from magi.agent.execution.function_calling.tools import build_tools_parameter
from magi.commands.registry import CommandRegistry
from magi.control.permission import PermissionDecision, PermissionOutcome
from magi.skills.expander import expand_skill
from magi.skills.indexer import SkillIndexer
from magi.skills.loader import SkillLoader
from magi.skills.plugin_registry import PluginSkillRegistry
from magi.skills.runner import SkillRunner
from magi.tools.discovery_index import ToolDiscoveryIndex
from magi.tools.registry import ToolRegistry


def _document(root: Path, policy: str, name: str = "report") -> Path:
    path = root / name / "SKILL.md"
    path.parent.mkdir(exist_ok=True)
    path.write_text(
        f"---\nname: {name}\ndescription: create a report\n" + policy + "\n---\ncontext $0"
    )
    return path


async def _call(registry, runner, gateway, name="report"):
    host = FunctionCallingOrchestrator(
        tool_registry=registry, skill_runner=runner, permission_gateway=gateway,
    )
    return await host._execute_tool_call(
        instructions=RunInstructions(""),
        tool_call=ToolCall(id="model", name=f"skill_{name}", arguments={"arg": "ok"}),
        user_id="owner", session_id="session", turn_id="turn", execution_preset="chat",
        execution_agent_id="chat", execution_workspace=None, run_id="root",
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("plugin", [True, False])
async def test_user_only_skill_has_no_model_entry_point(tmp_path, monkeypatch, plugin):
    _document(tmp_path, "disable-model-invocation: true\nuser-invocable: true")
    registry = ToolRegistry()
    indexer = SkillIndexer([tmp_path / "empty"] if plugin else [tmp_path])
    name = "package:report" if plugin else "report"
    if plugin:
        PluginSkillRegistry(registry, indexer).register(
            "package", "report", Path("report"), plugin_dir=tmp_path
        )
    registry.register_skill_index(indexer.scan_all())
    loader = SkillLoader(indexer)
    monkeypatch.setattr("magi.commands.registry.get_enabled_skill_names", lambda: {name})
    commands = CommandRegistry(tool_registry=registry, skill_indexer_provider=lambda: indexer)
    assert [d.name for d in commands.list_descriptors() if d.kind == "skill"] == [name]
    assert expand_skill(skill_name=name, loader=loader, arguments=["user"]).rendered_prompt.strip() == "context user"
    assert not registry.get_skill_names()
    assert not registry.get_all_tools_info()
    assert not ToolDiscoveryIndex.from_registry(registry).search(query="report", limit=3)
    assert build_tools_parameter(registry, [name, "/" + name, "skill_" + name]) == []
    with pytest.raises(KeyError):
        registry.exported_tool_name(f"skill_{name}")

    runner = AsyncMock()
    gateway = AsyncMock()
    result = await _call(registry, runner, gateway, name)
    assert not result.success and result.error_code == "CAPABILITY_UNAVAILABLE"
    runner.execute.assert_not_awaited()
    gateway.gate.assert_not_awaited()
    assert not (await SkillRunner(loader=loader).execute(name)).success


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["deny", "unload", "disable", "fork", "allow"])
async def test_permission_and_live_policy_apply_at_dispatch(tmp_path, change):
    _document(tmp_path, "allowed-tools: [bash]\nuser-invocable: false")
    registry = ToolRegistry()
    indexer = SkillIndexer([tmp_path])
    registry.register_skill_index(indexer.scan_all())
    assert build_tools_parameter(registry, ["skill_report"])[0]["function"]["name"] == "skill_report"
    runner = SkillRunner(loader=SkillLoader(indexer), tool_registry=registry)
    runner._execute_fork = AsyncMock()

    class Gateway(AllowAllPermissionGateway):
        async def gate(self, **kwargs):
            assert not kwargs["skill_preapproved"]
            assert kwargs["session_id"] == "session"
            if change == "deny":
                return PermissionDecision(
                    request_id="deny", outcome=PermissionOutcome.DENIED,
                    source="test", reason="disabled",
                )
            if change == "unload":
                registry.register_skill_index({})
            if change == "disable":
                _document(tmp_path, "disable-model-invocation: true")
            if change == "fork":
                _document(tmp_path, "context: fork")
            return await super().gate(**kwargs)

    result = await _call(registry, runner, Gateway())
    assert result.success is (change == "allow")
    if change == "allow":
        assert result.data.strip() == "context ok"
    if change == "deny":
        assert result.error_code == "PERMISSION_DENIED"
    runner._execute_fork.assert_not_awaited()


@pytest.mark.asyncio
async def test_skill_and_builtin_with_same_name_are_independently_callable(tmp_path):
    from magi.agent.execution.capability_resolver import CapabilityResolver
    from magi.agent.execution.function_calling.step_models import FunctionCallingStepState
    from magi.agent.execution.function_calling.tool_expansion import apply_tool_expansion_from_results
    from magi.control.common import InteractionBroker
    from magi.control.permission.classifier import RiskClassifier
    from magi.control.permission.gateway import PermissionGateway
    from magi.control.permission.rules import PermissionRuleStore
    from magi.control.settings import ControlSettings
    from magi.tools.builtin.find_relevant_tools_tool import FindRelevantToolsTool
    from magi.tools.builtin.verify_tool import VerifyTool

    registry = ToolRegistry()
    registry.register(FindRelevantToolsTool)
    registry.register(VerifyTool)
    _document(tmp_path, "", "find-relevant-tools")
    _document(tmp_path, "", "verify")
    indexer = SkillIndexer([tmp_path])
    registry.register_skill_index(indexer.scan_all())
    rules = PermissionRuleStore(db_path=None)
    await rules.initialize()
    host = FunctionCallingOrchestrator(
        tool_registry=registry,
        skill_runner=SkillRunner(loader=SkillLoader(indexer), tool_registry=registry),
        permission_gateway=PermissionGateway(
            classifier=RiskClassifier(), rules=rules, broker=InteractionBroker(), settings_provider=ControlSettings,
        ),
    )
    initial = CapabilityResolver(registry).resolve()
    selected = list(initial.initial_exposed_tools)
    state = FunctionCallingStepState(
        messages=[], effective_system_prompt="", instructions=RunInstructions(""),
        selected_tool_names=selected, tools=build_tools_parameter(registry, selected),
    )
    assert [entry["function"]["name"] for entry in state.tools] == ["find-relevant-tools"]

    async def dispatch(name, arguments):
        return await host._execute_tool_call(
            instructions=state.instructions, tool_call=ToolCall(id=name, name=name, arguments=arguments),
            user_id="owner", session_id="session", turn_id="turn", execution_preset="chat",
            execution_agent_id="chat", execution_workspace=str(tmp_path), run_id="root",
        )

    result = await dispatch("find-relevant-tools", {"query": "verify"})
    assert result.success, result.error
    added = apply_tool_expansion_from_results(host, state=state, tool_results=[result])
    assert added == ["verify", "skill_verify"]
    assert {entry["function"]["name"] for entry in state.tools} == {
        "find-relevant-tools", "verify", "skill_verify",
    }
    (tmp_path / "test.json").write_text("{}")
    check = await dispatch("verify", {"paths": ["test.json"]})
    assert check.success, check.error
    skill = await dispatch("skill_verify", {"query": "ok"})
    assert skill.success, skill.error
    assert skill.data.strip() == "context ok"


@pytest.mark.asyncio
@pytest.mark.parametrize("allowed", ["verify", "skill_verify"])
async def test_discovery_filters_tool_and_skill_separately(tmp_path, allowed):
    from magi.core.tool_context import ToolExecutionContext
    from magi.tools.builtin.verify_tool import VerifyTool
    from magi.tools.discovery_service import DiscoveryService, list_capabilities

    registry = ToolRegistry()
    registry.register(VerifyTool)
    _document(tmp_path, "", "verify")
    registry.register_skill_index(SkillIndexer([tmp_path]).scan_all())
    context = ToolExecutionContext(agent_id="chat", may_request_tool=lambda name: name == allowed)
    assert registry.requestable_names(context) == {allowed}
    inventory = list_capabilities(registry, context, {})
    assert bool(inventory.tools) is (allowed == "verify")
    assert bool(inventory.skills) is (allowed == "skill_verify")
    result = await DiscoveryService().search(registry, context, "verify", 2)
    assert result.exported_names == (allowed,)
    assert [row["name"] for row in result.recommendations] == [allowed]


def test_tool_cannot_register_with_reserved_skill_name():
    from magi.tools.builtin.verify_tool import VerifyTool

    with pytest.raises(ValueError, match="reserved skill prefix"):
        ToolRegistry().register(VerifyTool, registered_name="skill_verify")
