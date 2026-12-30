"""Onboarding uses the same live persona as the chat runtime."""

from types import SimpleNamespace

import pytest
from dependency_injector import providers
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from magi.agent.runtime import TaskAgentManager, TaskAgentType
from magi.api.routers.personas import personas_router
from magi.api.routes import _PUBLIC_ROUTE_METHODS, _build_public_router
from magi.bootstrap.api_dependencies import build_api_runtime_dependencies
from magi.bootstrap.context import RuntimeBootstrapContext
from magi.chat.task_agent.chat_task_agent import ChatTaskAgent
from magi.core.container import get_container
from magi.core.initialization_state import InitializationStateStore
from magi.personality import active_persona, lifecycle
from magi.utils.runtime import get_runtime_paths


@pytest.mark.asyncio
@pytest.mark.parametrize("chat_ready", [True, False])
async def test_onboarding_activates_the_live_persona_with_or_without_chat(
    monkeypatch, ensure_db_schema, bound_chat_reader, chat_ready: bool,
) -> None:
    paths = get_runtime_paths()
    ensure_db_schema("emotional", paths.emotional_db_path)
    ensure_db_schema("growth_memory", paths.growth_db_path)
    context = RuntimeBootstrapContext()
    context.core.runtime_paths = paths
    context.core.initialization_state = InitializationStateStore(paths.initialization_state_db_path)
    await context.core.initialization_state.initialize()
    context.core.current_personality = "xiaoman"
    monkeypatch.setattr(lifecycle, "get_preferred_language", lambda: "zh-CN")
    monkeypatch.setattr(active_persona, "_current_slug", "")
    monkeypatch.setattr(active_persona, "_current_config", None)
    module = lifecycle.PersonalityModule(context)
    await module.init()
    memory = context.personality.self_memory
    assert memory is not None
    assert memory.personality_name == "xiaoman"

    manager = TaskAgentManager(lambda agent_id: ChatTaskAgent(agent_id, memory=memory))
    runtime = None
    if chat_ready:
        await manager.ensure_agent(TaskAgentType.CHAT, "default")
        runtime = SimpleNamespace(get_task_agent_manager=lambda: manager)
    container = get_container()
    app = FastAPI()
    app.include_router(_build_public_router(personas_router, _PUBLIC_ROUTE_METHODS["personas"]), prefix="/api/personas")
    with (
        container.api_runtime_dependencies.override(providers.Factory(build_api_runtime_dependencies, context)),
        container.agent_runtime.override(providers.Object(runtime)),
    ):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            assert (await client.post("/api/personas/seed?locale=zh")).status_code == 200
            choices = (await client.get("/api/personas/")).json()["data"]
            ids = {item["seed_slug"]: item["persona_id"] for item in choices}
            for slug in ("xiaoman", "qihao", "xiaoman"):
                selected = ids[slug]
                response = await client.put("/api/personas/active", json={"persona_id": selected})
                assert response.status_code == 200, response.text
                assert response.json()["persona_id"] == selected
                assert (await client.get("/api/personas/active")).json()["persona_id"] == selected
                assert memory.persona_id == selected
                assert active_persona.get_current_personality() == memory.personality_name == slug
                assert active_persona.get_current_personality_config() == await memory.get_core_personality()
    await module.shutdown()
