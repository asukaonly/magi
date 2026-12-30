"""Onboarding uses the same live persona as the chat runtime."""

import asyncio
from types import SimpleNamespace

import pytest
from dependency_injector import providers
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from magi.agent.runtime import TaskAgentManager, TaskAgentType
from magi.api.routers.personas import personas_router
from magi.api.routes import _PUBLIC_ROUTE_METHODS, _build_public_router
from magi.api.runtime_dependencies import get_api_runtime_dependencies
from magi.bootstrap.api_dependencies import build_api_runtime_dependencies
from magi.bootstrap.context import RuntimeBootstrapContext
from magi.chat.task_agent.chat_task_agent import ChatTaskAgent
from magi.core.container import get_container
from magi.core.initialization_state import InitializationStateStore
from magi.personality import active_persona, lifecycle
from magi.utils.runtime import get_runtime_paths


@pytest.fixture
async def persona_setup(monkeypatch, ensure_db_schema):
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
    monkeypatch.setattr(active_persona, "ACTIVE_PERSONA_LOCK", asyncio.Lock())
    module = lifecycle.PersonalityModule(context)
    app = FastAPI()
    public = _build_public_router(personas_router, _PUBLIC_ROUTE_METHODS["personas"])
    app.include_router(public, prefix="/api/personas")
    provider = providers.Factory(build_api_runtime_dependencies, context)
    with get_container().api_runtime_dependencies.override(provider):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            yield module, client
    await module.shutdown()


@pytest.mark.asyncio
@pytest.mark.parametrize("chat_ready", [True, False])
async def test_onboarding_activates_the_live_persona_with_or_without_chat(
    persona_setup, bound_chat_reader, chat_ready: bool,
) -> None:
    module, client = persona_setup
    await module.init()
    memory = get_api_runtime_dependencies().self_memory
    assert memory is not None
    assert memory.personality_name == "xiaoman"

    manager = TaskAgentManager(lambda agent_id: ChatTaskAgent(agent_id, memory=memory))
    runtime = None
    if chat_ready:
        await manager.ensure_agent(TaskAgentType.CHAT, "default")
        runtime = SimpleNamespace(get_task_agent_manager=lambda: manager)
    with get_container().agent_runtime.override(providers.Object(runtime)):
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


@pytest.mark.asyncio
async def test_choice_during_startup_survives_persona_publication(persona_setup, monkeypatch) -> None:
    module, client = persona_setup
    initializing = asyncio.Event()
    release = asyncio.Event()
    initialize = lifecycle.SelfMemory.init

    async def pause_initialization(self):
        initializing.set()
        await release.wait()
        await initialize(self)

    monkeypatch.setattr(lifecycle.SelfMemory, "init", pause_initialization)
    starting = asyncio.create_task(module.init())
    try:
        await asyncio.wait_for(initializing.wait(), timeout=3)
        assert get_api_runtime_dependencies().self_memory is None
        choices = (await client.get("/api/personas/")).json()["data"]
        selected = next(p["persona_id"] for p in choices if p["seed_slug"] == "qihao")
        switching = asyncio.create_task(client.put("/api/personas/active", json={"persona_id": selected}))
        completed, _ = await asyncio.wait({switching}, timeout=0.1)
    finally:
        release.set()
        await starting

    response = await asyncio.wait_for(switching, timeout=3)
    assert not completed, "Activation acknowledged before startup finished"
    assert response.status_code == 200, response.text
    assert response.json()["persona_id"] == selected
    assert (await client.get("/api/personas/active")).json()["persona_id"] == selected
    assert get_api_runtime_dependencies().self_memory.persona_id == selected
    assert active_persona.get_current_personality() == "qihao"


@pytest.mark.asyncio
async def test_failed_persona_startup_exposes_no_partial_memory(persona_setup, monkeypatch) -> None:
    module, _ = persona_setup

    async def fail_init(self):
        raise RuntimeError("Growth store unavailable")

    monkeypatch.setattr(lifecycle.SelfMemory, "init", fail_init)
    with pytest.raises(RuntimeError, match="Growth store unavailable"):
        await module.init()

    assert get_api_runtime_dependencies().self_memory is None
    assert active_persona.get_current_personality_config() is None
