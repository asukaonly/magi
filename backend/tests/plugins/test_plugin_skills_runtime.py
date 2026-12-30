from functools import partial
from pathlib import Path

import pytest

from _shared.provider_tools import provider_tools
from magi.agent.execution.function_calling import FunctionCallingOrchestrator, ToolCall
from magi.agent.execution.function_calling.tools import build_tools_parameter
from magi.agent.execution.instructions import RunInstructions
from magi.control.common import InteractionBroker
from magi.control.permission.classifier import RiskClassifier
from magi.control.permission.contracts import PermissionRule, PermissionScope
from magi.control.permission.gateway import PermissionGateway
from magi.control.permission.rules import PermissionRuleStore
from magi.control.settings import ControlSettings
from magi.core.tool_context import ToolExecutionContext
from magi.skills.indexer import SkillIndexer
from magi.skills.loader import SkillLoader
from magi.skills.plugin_registry import PluginSkillRegistry
from magi.skills.runner import SkillRunner
from magi.tools.discovery_service import DiscoveryService
from magi.tools.registry import ToolRegistry


def test_packaged_skill_load_refresh_unload_and_owner_isolation(tmp_path):
    root = tmp_path / "plugin"
    skill = root / "skills" / "summarize"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text(
        "---\nname: summarize\ndescription: Summarize notes\n---\nSummarize $ARGUMENTS.\n"
    )
    indexer = SkillIndexer(skill_locations=[tmp_path / "empty"])
    loader = SkillLoader(indexer)
    tools = ToolRegistry()
    registry = PluginSkillRegistry(tools, indexer)
    old = registry.register(
        "package",
        "summarize",
        Path("skills/summarize"),
        plugin_dir=root,
        connection_id="conn_a",
    )
    assert tools.is_skill("conn_a:summarize")
    assert "Summarize" in loader.load_skill("conn_a:summarize").prompt_template
    assert not build_tools_parameter(tools, ["/conn_a:summarize", "conn_a:summarize"])
    alias = build_tools_parameter(tools, ["skill_conn_a:summarize"])[0]["function"]["name"]
    assert ":" not in alias and len(alias) <= 64
    assert tools.resolve_tool_name(alias) == "skill_conn_a:summarize"
    tools.register_skill_index({})
    assert tools.is_skill("conn_a:summarize")
    with pytest.raises(ValueError):
        registry.register("package", "summarize", skill, plugin_dir=root, connection_id="conn_a")
    old()
    assert loader.load_skill("conn_a:summarize") is None
    assert tools.resolve_tool_name(alias) == alias
    registry.register("package", "summarize", skill, plugin_dir=root, connection_id="conn_a")
    old()
    assert loader.load_skill("conn_a:summarize") is not None
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "SKILL.md").write_text((skill / "SKILL.md").read_text())
    with pytest.raises(ValueError, match="inside its package"):
        registry.register("package", "summarize", outside, plugin_dir=root)


@pytest.mark.asyncio
async def test_packaged_skill_alias_uses_connection_permissions_at_dispatch(tmp_path):
    skill = tmp_path / "summarize"
    skill.mkdir()
    (skill / "SKILL.md").write_text(
        "---\nname: summarize\ndescription: Summarize notes\n---\nSummarize $0.\n"
    )
    indexer = SkillIndexer(skill_locations=[tmp_path / "empty"])
    tools = ToolRegistry()
    registry = PluginSkillRegistry(tools, indexer)
    for connection in ("conn_a", "conn_b"):
        registry.register("package", "summarize", skill, plugin_dir=tmp_path, connection_id=connection)
    rules = PermissionRuleStore(db_path=None)
    await rules.initialize()
    gateway = PermissionGateway(
        classifier=RiskClassifier(), rules=rules, broker=InteractionBroker(), settings_provider=ControlSettings,
    )
    context = ToolExecutionContext(
        agent_id="chat", may_request_tool=partial(gateway.may_request_tool, session_id="session"),
    )
    discovery = DiscoveryService()
    found = await discovery.search(tools, context, "summarize", 2)
    selected = [row["name"] for row in found.recommendations]
    aliases = dict(zip(selected, found.exported_names, strict=True))
    assert set(aliases) == {"skill_conn_a:summarize", "skill_conn_b:summarize"}
    assert len(set(aliases.values())) == 2
    native = await provider_tools(tools, selected)
    assert {entry["name"] for entry in native} == set(aliases.values())
    functions = await provider_tools(tools, selected, provider="openai")
    assert {entry["function"]["name"] for entry in functions} == set(aliases.values())

    host = FunctionCallingOrchestrator(
        tool_registry=tools, permission_gateway=gateway,
        skill_runner=SkillRunner(loader=SkillLoader(indexer), tool_registry=tools),
    )
    await rules.add(PermissionRule(
        rule_id="deny-a", tool_name="skill_conn_a:summarize", scope=PermissionScope.SESSION,
        matcher={}, allow=False,
    ), session_id="session")
    filtered = await discovery.search(tools, context, "summarize", 2)
    assert filtered.exported_names == (aliases["skill_conn_b:summarize"],)

    async def execute(name):
        return await host._execute_tool_call(
            instructions=RunInstructions(""),
            tool_call=ToolCall(id=name, name=name, arguments={"query": "notes"}),
            user_id="owner", session_id="session", turn_id="turn", execution_preset="chat",
            execution_agent_id="chat", execution_workspace=str(tmp_path), run_id="root",
        )

    denied = await execute(aliases["skill_conn_a:summarize"])
    assert not denied.success and denied.error_code == "PERMISSION_DENIED"
    allowed = await execute(aliases["skill_conn_b:summarize"])
    assert allowed.success and allowed.data.strip() == "Summarize notes."
