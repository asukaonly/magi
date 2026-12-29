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


def _document(root: Path, policy: str) -> Path:
    path = root / "report" / "SKILL.md"
    path.parent.mkdir(exist_ok=True)
    path.write_text(
        "---\nname: report\ndescription: create a report\n" + policy + "\n---\ncontext $0"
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
        registry.exported_tool_name(name, skill=True)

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
    assert build_tools_parameter(registry, ["report"])[0]["function"]["name"] == "skill_report"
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
