from __future__ import annotations

from pathlib import Path

import pytest
from dependency_injector import providers

from magi.agent.execution.function_calling.tools import build_tools_parameter
from magi.api.routers import skills as skills_router_module
from magi.core.container import get_container
from magi.skills import service_access as skills_runtime_service
from magi.tools.discovery_index import ToolDiscoveryIndex
from magi.tools.registry import tool_registry


def _write_skill(skill_root: Path, name: str, description: str) -> None:
    skill_dir = skill_root / name
    skill_dir.mkdir(parents=True, exist_ok=True)
    (skill_dir / "SKILL.md").write_text(
        "\n".join(
            [
                "---",
                f"name: {name}",
                f"description: {description}",
                "---",
                "",
                f"# {name}",
                "",
                "Do the thing.",
            ]
        ),
        encoding="utf-8",
    )


@pytest.fixture
def isolated_skills_state(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    container = get_container()
    original_registry_skills = dict(tool_registry._skills)
    enabled_skills = ["enabled-skill"]

    skill_root = tmp_path / "skills"
    skill_root.mkdir(parents=True, exist_ok=True)
    _write_skill(skill_root, "enabled-skill", "Enabled skill description")
    _write_skill(skill_root, "disabled-skill", "Disabled skill description")

    from magi.skills.indexer import SkillIndexer

    monkeypatch.setattr(SkillIndexer, "SKILL_LOCATIONS", [skill_root])
    monkeypatch.setattr(
        skills_runtime_service,
        "get_config",
        lambda: type(
            "Config", (), {"tools": type("Tools", (), {"skills": list(enabled_skills)})()}
        )(),
    )

    tool_registry._skills = {}
    container.skill_indexer.reset_override()
    container.skill_loader.reset_override()
    container.skill_runner.reset_override()

    yield enabled_skills, container

    tool_registry._skills = original_registry_skills
    container.skill_indexer.reset_override()
    container.skill_loader.reset_override()
    container.skill_runner.reset_override()


def _bind_skills_runtime(container, bindings) -> None:
    container.skill_indexer.override(providers.Object(bindings.skill_indexer))
    container.skill_loader.override(providers.Object(bindings.skill_loader))
    container.skill_runner.override(providers.Object(bindings.skill_runner))


def test_build_skills_runtime_registers_only_enabled_skills(isolated_skills_state) -> None:
    _, container = isolated_skills_state

    bindings = skills_runtime_service.build_skills_runtime(llm_adapter=None, tool_registry=tool_registry)
    _bind_skills_runtime(container, bindings)

    assert set(tool_registry.get_skill_names()) == {"enabled-skill"}

    results = ToolDiscoveryIndex.from_registry(tool_registry).search(
        query="Enabled skill description",
        limit=10,
    )
    discovered = [item["name"] for item in results if item["source"] == "skill"]
    assert discovered == ["skill_enabled-skill"]
    schemas = build_tools_parameter(tool_registry, discovered)
    assert [schema["function"]["name"] for schema in schemas] == discovered


@pytest.mark.parametrize(
    "locale, detail", [("zh-CN", "技能模块尚未初始化"), ("en", "Skills module not initialized")]
)
@pytest.mark.parametrize("initialized", [False, True])
def test_public_skill_availability_and_enablement(
    isolated_skills_state, locale, detail, initialized
):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from magi.api.routes import _PUBLIC_ROUTE_METHODS, _build_public_router
    from magi.transport.http_middleware import LanguageContextMiddleware

    _, container = isolated_skills_state
    if initialized:
        bindings = skills_runtime_service.build_skills_runtime(
            llm_adapter=None, tool_registry=tool_registry
        )
        _bind_skills_runtime(container, bindings)
    app = FastAPI()
    app.add_middleware(LanguageContextMiddleware)
    app.include_router(
        _build_public_router(skills_router_module.skills_router, _PUBLIC_ROUTE_METHODS["skills"])
    )
    with TestClient(app) as client:
        response = client.get("/api/skills/", headers={"Accept-Language": locale})
    if initialized:
        assert response.status_code == 200
        assert {row["name"]: row["enabled"] for row in response.json()} == {
            "enabled-skill": True,
            "disabled-skill": False,
        }
        assert set(tool_registry.get_skill_names()) == {"enabled-skill"}
    else:
        assert response.status_code == 503
        assert response.json() == {"detail": detail}
