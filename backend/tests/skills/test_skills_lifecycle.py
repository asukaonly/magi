from __future__ import annotations

from types import SimpleNamespace

import pytest

from magi.bootstrap.context import RuntimeBootstrapContext
from magi.skills.lifecycle import SkillsModule


@pytest.mark.asyncio
async def test_skills_module_populates_shared_runtime(monkeypatch: pytest.MonkeyPatch) -> None:
    from unittest.mock import Mock
    from magi.tools.lifecycle import ToolsModule

    context = RuntimeBootstrapContext()
    context.core.config = SimpleNamespace(features=SimpleNamespace(enable_skills=True))
    context.llm.llm_adapter = object()

    fake_indexer = object()
    fake_loader = object()
    fake_runner = object()
    context.skills.skill_indexer = fake_indexer
    context.skills.skill_loader = fake_loader
    captured: dict[str, object] = {}

    build_count = 0

    def _fake_build_skills_runtime(
        llm_adapter=None,
        permission_gateway_provider=None,
        active_model_provider=None,
        scenario_llm_pool=None,
        *,
        tool_registry,
        orchestrator_factory=None,
        agent_run_request_factory=None,
        skill_indexer=None,
        skill_loader=None,
    ):
        nonlocal build_count
        build_count += 1
        captured["llm_adapter"] = llm_adapter
        captured["permission_gateway_provider"] = permission_gateway_provider
        captured["active_model_provider"] = active_model_provider
        captured["scenario_llm_pool"] = scenario_llm_pool
        captured["tool_registry"] = tool_registry
        captured["orchestrator_factory"] = orchestrator_factory
        captured["agent_run_request_factory"] = agent_run_request_factory
        captured["skill_indexer"] = skill_indexer
        captured["skill_loader"] = skill_loader
        return SimpleNamespace(
            skill_indexer=fake_indexer,
            skill_loader=fake_loader,
            skill_runner=fake_runner,
        )

    monkeypatch.setattr(
        "magi.skills.lifecycle.build_skills_runtime",
        _fake_build_skills_runtime,
    )

    fake_registry = object()
    fake_orchestrator_factory = object()
    fake_agent_run_request_factory = object()
    module = SkillsModule(
        context,
        tool_registry=fake_registry,
        orchestrator_factory=fake_orchestrator_factory,
        agent_run_request_factory=fake_agent_run_request_factory,
    )
    await module.init()

    assert context.skills.skill_indexer is fake_indexer
    assert context.skills.skill_loader is fake_loader
    assert context.skills.skill_runner is fake_runner
    assert captured["llm_adapter"] is context.llm.llm_adapter
    assert callable(captured["permission_gateway_provider"])
    assert captured["tool_registry"] is fake_registry
    assert captured["orchestrator_factory"] is fake_orchestrator_factory
    assert captured["agent_run_request_factory"] is fake_agent_run_request_factory
    assert captured["skill_indexer"] is fake_indexer
    assert captured["skill_loader"] is fake_loader

    agent_tool = SimpleNamespace(configure=Mock())
    registry = SimpleNamespace(get_tool=Mock(return_value=agent_tool))
    monkeypatch.setattr("magi.tools.registry.tool_registry", registry)
    await ToolsModule(context).init()
    registry.get_tool.assert_called_once_with("agent")
    agent_tool.configure.assert_called_once_with(
        llm_adapter=context.llm.llm_adapter, tool_registry_instance=registry
    )
    assert build_count == 1
    assert context.skills.skill_indexer is fake_indexer
    assert context.skills.skill_loader is fake_loader
    assert context.skills.skill_runner is fake_runner
    await module.shutdown()
    assert context.skills.skill_runner is None
