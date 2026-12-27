from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
import uuid

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from magi.api.routers import personas as personas_module
from magi.api.routers.personas import personas_router
from magi.personality.persona_repository import PersonaRepository


_SAMPLE_CONFIG = json.dumps(
    {
        "meta": {"group": "test", "order": 1},
        "name": "Trace Persona",
        "description": "Persona used by active switch characterization.",
        "avatar": "trace.jpg",
        "identity_core": {
            "identity_statement": "A traceable persona used by tests.",
            "values_loved": ["Detail"],
            "values_rejected": ["Guesswork"],
        },
        "idiolect": {"sentence_style": "Conversational"},
        "registers": {"chat": {"behavior": "Listen carefully."}},
    }
)


def test_set_active_persona_updates_registry_and_live_prompt_state(tmp_path, monkeypatch) -> None:
    repo = PersonaRepository(str(tmp_path / "persona_registry.db"))
    asyncio.run(repo.init())
    persona_id = asyncio.run(repo.create(_SAMPLE_CONFIG, locale="en", slug="trace_persona"))

    state_calls: list[tuple[str, str]] = []
    reload_calls: list[tuple[str, str, str | None]] = []

    def fake_set_current_personality(slug, *, config=None):
        state_calls.append((slug, config.name if config is not None else ""))

    class _FakeMemory:
        async def reload_personality(self, slug, *, personality_config=None, persona_id=None):
            reload_calls.append(
                (slug, personality_config.name if personality_config is not None else "", persona_id)
            )

    class _FakeManager:
        async def ensure_agent(self, task_agent_type, agent_id):
            _ = (task_agent_type, agent_id)
            return SimpleNamespace(memory=_FakeMemory())

    class _FakeRuntime:
        def get_task_agent_manager(self):
            return _FakeManager()

    monkeypatch.setattr(personas_module, "_get_repo", lambda: repo)
    monkeypatch.setattr("magi.personality.active_persona.set_current_personality", fake_set_current_personality)
    monkeypatch.setattr(
        "magi.core.runtime_bindings.get_optional_agent_runtime",
        lambda: _FakeRuntime(),
    )

    app = FastAPI()
    app.include_router(personas_router, prefix="/api/personas")

    response = TestClient(app).put("/api/personas/active", json={"persona_id": persona_id})

    assert response.status_code == 200
    assert response.json()["persona_id"] == persona_id
    assert asyncio.run(repo.get_active_id()) == persona_id
    assert state_calls == [("trace_persona", "Trace Persona")]
    assert reload_calls == [("trace_persona", "Trace Persona", persona_id)]


@pytest.mark.asyncio
async def test_concurrent_active_switches_finish_with_the_latest_persona(
    tmp_path,
    monkeypatch,
) -> None:
    repo = PersonaRepository(str(tmp_path / "persona_registry.db"))
    await repo.init()
    first_id = await repo.create(_SAMPLE_CONFIG, locale="en", slug="first_persona")
    second_config = json.loads(_SAMPLE_CONFIG)
    second_config["name"] = "Second Persona"
    second_id = await repo.create(
        json.dumps(second_config),
        locale="en",
        slug="second_persona",
    )

    first_reload_started = asyncio.Event()
    release_first_reload = asyncio.Event()
    second_reload_finished = asyncio.Event()
    global_slugs: list[str] = []
    memory_slugs: list[str] = []

    def fake_set_current_personality(slug, *, config=None):
        _ = config
        global_slugs.append(slug)

    class _FakeMemory:
        async def reload_personality(self, slug, *, personality_config=None, persona_id=None):
            _ = (personality_config, persona_id)
            if slug == "first_persona":
                first_reload_started.set()
                await release_first_reload.wait()
            memory_slugs.append(slug)
            if slug == "second_persona":
                second_reload_finished.set()

    class _FakeManager:
        async def ensure_agent(self, task_agent_type, agent_id):
            _ = (task_agent_type, agent_id)
            return SimpleNamespace(memory=_FakeMemory())

    class _FakeRuntime:
        def get_task_agent_manager(self):
            return _FakeManager()

    monkeypatch.setattr(personas_module, "_get_repo", lambda: repo)
    monkeypatch.setattr(
        "magi.personality.active_persona.set_current_personality",
        fake_set_current_personality,
    )
    monkeypatch.setattr(
        "magi.core.runtime_bindings.get_optional_agent_runtime",
        lambda: _FakeRuntime(),
    )
    request = SimpleNamespace(headers={})

    first_switch = asyncio.create_task(
        personas_module.set_active_persona(
            request,
            personas_module.ActivePersonaRequest(persona_id=first_id),
        )
    )
    await first_reload_started.wait()
    second_switch = asyncio.create_task(
        personas_module.set_active_persona(
            request,
            personas_module.ActivePersonaRequest(persona_id=second_id),
        )
    )
    try:
        await asyncio.wait_for(second_reload_finished.wait(), timeout=0.1)
    except TimeoutError:
        pass
    release_first_reload.set()

    first_response, second_response = await asyncio.gather(first_switch, second_switch)

    assert first_response.persona_id == first_id
    assert second_response.persona_id == second_id
    assert await repo.get_active_id() == second_id
    assert global_slugs[-1] == "second_persona"
    assert memory_slugs[-1] == "second_persona"


def test_set_active_persona_rolls_back_when_live_reload_fails(tmp_path, monkeypatch) -> None:
    repo = PersonaRepository(str(tmp_path / "persona_registry.db"))
    asyncio.run(repo.init())
    previous_id = asyncio.run(
        repo.create(_SAMPLE_CONFIG, locale="en", slug="previous_persona")
    )
    target_config = json.loads(_SAMPLE_CONFIG)
    target_config["name"] = "Target Persona"
    target_id = asyncio.run(
        repo.create(
            json.dumps(target_config),
            locale="en",
            slug="target_persona",
        )
    )
    asyncio.run(repo.set_active(previous_id))

    global_slugs: list[str] = []
    reload_slugs: list[str] = []

    def fake_set_current_personality(slug, *, config=None):
        _ = config
        global_slugs.append(slug)

    class _FakeMemory:
        async def reload_personality(self, slug, *, personality_config=None, persona_id=None):
            _ = (personality_config, persona_id)
            reload_slugs.append(slug)
            if slug == "target_persona":
                raise RuntimeError("reload failed")

    class _FakeManager:
        async def ensure_agent(self, task_agent_type, agent_id):
            _ = (task_agent_type, agent_id)
            return SimpleNamespace(memory=_FakeMemory())

    class _FakeRuntime:
        def get_task_agent_manager(self):
            return _FakeManager()

    monkeypatch.setattr(personas_module, "_get_repo", lambda: repo)
    monkeypatch.setattr(
        "magi.personality.active_persona.set_current_personality",
        fake_set_current_personality,
    )
    monkeypatch.setattr(
        "magi.core.runtime_bindings.get_optional_agent_runtime",
        lambda: _FakeRuntime(),
    )
    client = _build_client(repo, monkeypatch)

    response = client.put(
        "/api/personas/active",
        json={"persona_id": target_id},
        headers={"Accept-Language": "en"},
    )

    assert response.status_code == 503
    assert response.json()["detail"] == "Failed to activate persona"
    assert asyncio.run(repo.get_active_id()) == previous_id
    assert global_slugs == ["target_persona", "previous_persona"]
    assert reload_slugs == ["target_persona", "previous_persona"]


def test_set_active_persona_succeeds_before_runtime_is_bound(tmp_path, monkeypatch) -> None:
    repo = PersonaRepository(str(tmp_path / "persona_registry.db"))
    asyncio.run(repo.init())
    persona_id = asyncio.run(
        repo.create(_SAMPLE_CONFIG, locale="en", slug="pre_runtime_persona")
    )
    cache_slugs: list[str] = []

    def fake_set_current_personality(slug, *, config=None):
        _ = config
        cache_slugs.append(slug)

    monkeypatch.setattr(personas_module, "_get_repo", lambda: repo)
    monkeypatch.setattr(
        "magi.personality.active_persona.set_current_personality",
        fake_set_current_personality,
    )
    monkeypatch.setattr(
        "magi.core.runtime_bindings.get_optional_agent_runtime",
        lambda: None,
    )
    client = _build_client(repo, monkeypatch)

    response = client.put("/api/personas/active", json={"persona_id": persona_id})

    assert response.status_code == 200
    assert response.json()["persona_id"] == persona_id
    assert asyncio.run(repo.get_active_id()) == persona_id
    assert cache_slugs == ["pre_runtime_persona"]


@pytest.mark.asyncio
async def test_cancelled_active_switch_restores_previous_persona(tmp_path, monkeypatch) -> None:
    repo = PersonaRepository(str(tmp_path / "persona_registry.db"))
    await repo.init()
    previous_id = await repo.create(
        _SAMPLE_CONFIG,
        locale="en",
        slug="previous_cancel_persona",
    )
    target_config = json.loads(_SAMPLE_CONFIG)
    target_config["name"] = "Cancelled Target"
    target_id = await repo.create(
        json.dumps(target_config),
        locale="en",
        slug="cancelled_target_persona",
    )
    await repo.set_active(previous_id)

    reload_started = asyncio.Event()
    global_slugs: list[str] = []
    memory_slugs: list[str] = []

    def fake_set_current_personality(slug, *, config=None):
        _ = config
        global_slugs.append(slug)

    class _FakeMemory:
        async def reload_personality(self, slug, *, personality_config=None, persona_id=None):
            _ = (personality_config, persona_id)
            if slug == "cancelled_target_persona":
                reload_started.set()
                await asyncio.Event().wait()
            memory_slugs.append(slug)

    class _FakeManager:
        async def ensure_agent(self, task_agent_type, agent_id):
            _ = (task_agent_type, agent_id)
            return SimpleNamespace(memory=_FakeMemory())

    class _FakeRuntime:
        def get_task_agent_manager(self):
            return _FakeManager()

    monkeypatch.setattr(personas_module, "_get_repo", lambda: repo)
    monkeypatch.setattr(
        "magi.personality.active_persona.set_current_personality",
        fake_set_current_personality,
    )
    monkeypatch.setattr(
        "magi.core.runtime_bindings.get_optional_agent_runtime",
        lambda: _FakeRuntime(),
    )
    request = SimpleNamespace(headers={})
    switch_task = asyncio.create_task(
        personas_module.set_active_persona(
            request,
            personas_module.ActivePersonaRequest(persona_id=target_id),
        )
    )
    await reload_started.wait()

    switch_task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await switch_task

    assert await repo.get_active_id() == previous_id
    assert global_slugs == ["cancelled_target_persona", "previous_cancel_persona"]
    assert memory_slugs == ["previous_cancel_persona"]


@pytest.mark.asyncio
async def test_cancelled_active_switch_after_registry_write_restores_previous_persona(
    tmp_path,
    monkeypatch,
) -> None:
    repo = PersonaRepository(str(tmp_path / "persona_registry.db"))
    await repo.init()
    previous_id = await repo.create(
        _SAMPLE_CONFIG,
        locale="en",
        slug="previous_registry_persona",
    )
    target_config = json.loads(_SAMPLE_CONFIG)
    target_config["name"] = "Registry Target"
    target_id = await repo.create(
        json.dumps(target_config),
        locale="en",
        slug="registry_target_persona",
    )
    await repo.set_active(previous_id)

    registry_write_finished = asyncio.Event()
    release_registry_write = asyncio.Event()
    cache_slugs: list[str] = []
    live_memory_slug = "previous_registry_persona"
    original_set_active = repo.set_active

    async def blocking_set_active(persona_id: str) -> None:
        await original_set_active(persona_id)
        if persona_id == target_id:
            registry_write_finished.set()
            await release_registry_write.wait()

    def fake_set_current_personality(slug, *, config=None):
        _ = config
        cache_slugs.append(slug)

    class _FakeMemory:
        async def reload_personality(self, slug, *, personality_config=None, persona_id=None):
            nonlocal live_memory_slug
            _ = (personality_config, persona_id)
            live_memory_slug = slug

    class _FakeManager:
        async def ensure_agent(self, task_agent_type, agent_id):
            _ = (task_agent_type, agent_id)
            return SimpleNamespace(memory=_FakeMemory())

    class _FakeRuntime:
        def get_task_agent_manager(self):
            return _FakeManager()

    monkeypatch.setattr(repo, "set_active", blocking_set_active)
    monkeypatch.setattr(personas_module, "_get_repo", lambda: repo)
    monkeypatch.setattr(
        "magi.personality.active_persona.set_current_personality",
        fake_set_current_personality,
    )
    monkeypatch.setattr(
        "magi.core.runtime_bindings.get_optional_agent_runtime",
        lambda: _FakeRuntime(),
    )
    request = SimpleNamespace(headers={})
    switch_task = asyncio.create_task(
        personas_module.set_active_persona(
            request,
            personas_module.ActivePersonaRequest(persona_id=target_id),
        )
    )
    await registry_write_finished.wait()

    switch_task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await switch_task

    assert await repo.get_active_id() == previous_id
    assert cache_slugs == ["previous_registry_persona"]
    assert live_memory_slug == "previous_registry_persona"


def test_list_personas_can_include_soft_deleted_records(tmp_path, monkeypatch) -> None:
    repo = PersonaRepository(str(tmp_path / "persona_registry.db"))
    asyncio.run(repo.init())
    persona_id = asyncio.run(repo.create(_SAMPLE_CONFIG, locale="en", slug="deleted_persona"))
    asyncio.run(repo.delete(persona_id))

    client = _build_client(repo, monkeypatch)

    default_response = client.get("/api/personas/")
    include_deleted_response = client.get("/api/personas/?include_deleted=true")

    assert default_response.status_code == 200
    assert default_response.json()["data"] == []
    assert include_deleted_response.status_code == 200
    deleted_items = include_deleted_response.json()["data"]
    assert len(deleted_items) == 1
    assert deleted_items[0]["persona_id"] == persona_id
    assert deleted_items[0]["deleted_at"] is not None


def _build_client(repo: PersonaRepository, monkeypatch) -> TestClient:
    monkeypatch.setattr(personas_module, "_get_repo", lambda: repo)
    app = FastAPI()
    from magi.api.routes import _PUBLIC_ROUTE_METHODS, _build_public_router

    app.include_router(_build_public_router(personas_router, _PUBLIC_ROUTE_METHODS["personas"]), prefix="/api/personas")
    return TestClient(app)


@pytest.mark.parametrize(
    "method, path, kwargs, status, detail",
    [
        ("GET", "/api/personas/missing", {}, 404, "未找到人格"),
        (
            "POST",
            "/api/personas/",
            {"json": {"config_json": "{bad", "locale": "zh"}},
            400,
            "人格配置 JSON 无效",
        ),
    ],
)
def test_persona_public_request_errors(tmp_path, monkeypatch, method, path, kwargs, status, detail):
    repo = PersonaRepository(str(tmp_path / "persona_registry.db"))
    asyncio.run(repo.init())
    client = _build_client(repo, monkeypatch)
    response = client.request(method, path, headers={"Accept-Language": "zh-CN"}, **kwargs)
    assert response.status_code == status
    assert response.json()["detail"] == detail


@pytest.mark.parametrize("config", [{}, [], {"name": "Only a name"}, {"name": 1}])
def test_incomplete_persona_cannot_be_created_or_replace_a_saved_draft(tmp_path, monkeypatch, config):
    repo = PersonaRepository(str(tmp_path / "personas.db"))
    client = _build_client(repo, monkeypatch)
    invalid = {"config_json": json.dumps(config)}
    assert client.post("/api/personas/", json=invalid).status_code == 422
    assert client.get("/api/personas/").json()["data"] == []
    original = client.post("/api/personas/", json={"config_json": _SAMPLE_CONFIG}).json()["data"]
    url = f"/api/personas/{original['persona_id']}"
    for patch in [invalid, {"name": "  "}]:
        assert client.put(url, json={**patch, "expected_updated_at": original["updated_at"]}).status_code == 422
    assert client.get(url).json()["data"] == original


def test_freeform_registry_activates_renames_edits_and_copies_exact_text(tmp_path, monkeypatch):
    repo = PersonaRepository(str(tmp_path / "personas.db"))
    client = _build_client(repo, monkeypatch)
    live = []
    monkeypatch.setattr("magi.core.runtime_bindings.get_optional_agent_runtime", lambda: None)
    monkeypatch.setattr("magi.personality.active_persona.set_current_personality", lambda slug, config: live.append(config))
    text = "Kai 喜欢风。  \r\n  * 去 海 边\n\n"
    draft = {"name": "Kai", "identity_core": {"prompt_mode": "freeform", "identity_statement": text}}
    payload = {"persona_id": str(uuid.uuid4()), "config_json": json.dumps(draft)}
    original = client.post("/api/personas/", json=payload)
    assert original.status_code == 201
    saved = original.json()["data"]
    assert client.post("/api/personas/", json=payload).json()["data"] == saved
    assert saved["config"]["identity_core"]["identity_statement"] == text
    assert saved["config"]["registers"] == {} and saved["config"]["bootstrap"] is None
    pid = saved["persona_id"]
    url = f"/api/personas/{pid}"
    revision = asyncio.run(repo.get(pid)).identity_revision
    assert client.put("/api/personas/active", json={"persona_id": pid}).status_code == 200
    assert live[-1].to_dict() == saved["config"]
    rename = client.put(url, json={"name": "Lin", "expected_updated_at": saved["updated_at"]})
    renamed = rename.json()["data"]
    assert renamed["config"] == {**saved["config"], "name": "Lin"}
    assert asyncio.run(repo.get(pid)).identity_revision == revision

    changed = renamed["config"]
    changed["identity_core"]["identity_statement"] = text + " "
    edit = {"expected_updated_at": renamed["updated_at"], "config_json": json.dumps(changed)}
    edited = client.put(url, json=edit).json()["data"]
    assert edited["persona_id"] == pid and edited["config"] == changed == live[-1].to_dict()
    assert asyncio.run(repo.get(pid)).identity_revision > revision
    assert client.put(url, json=edit).status_code == 409
    copied = client.post("/api/personas/", json={"config_json": json.dumps(changed)}).json()["data"]
    assert copied["persona_id"] != pid and copied["config"] == changed
    assert client.get("/api/personas/active").json()["persona_id"] == pid
    assert client.get(url).json()["data"] == edited


def test_freeform_registry_rejects_missing_blank_oversized_or_mixed_drafts(tmp_path, monkeypatch):
    repo = PersonaRepository(str(tmp_path / "personas.db"))
    client = _build_client(repo, monkeypatch)
    identity = {"identity_statement": "Text", "prompt_mode": "freeform"}
    base = {"name": "Kai", "identity_core": identity}
    original = client.post("/api/personas/", json={"config_json": json.dumps(base)}).json()["data"]
    url = f"/api/personas/{original['persona_id']}"
    for config in (
        {"identity_core": identity},
        {**base, "name": "  "},
        {**base, "identity_core": {"prompt_mode": "freeform"}},
        {**base, "identity_core": {**identity, "identity_statement": "\t\u3000\n"}},
        {**base, "identity_core": {**identity, "identity_statement": "🍃" * 12_001}},
        {**base, "identity_core": {**identity, "prompt_mode": "other"}},
        {**base, "identity_core": {**identity, "prompt_mode": None}},
        {**base, "identity_core": {"identity_statement": "Text"}},
        {**base, "registers": {"chat": {"behavior": "Hidden instruction"}}},
    ):
        invalid = {"config_json": json.dumps(config)}
        assert client.post("/api/personas/", json=invalid).status_code == 422
        assert client.put(url, json={**invalid, "expected_updated_at": original["updated_at"]}).status_code == 422
    assert client.get(url).json()["data"] == original
    assert asyncio.run(repo.count()) == 1


@pytest.mark.parametrize(
    "meta", [None, [], {"group": None}, {"order": "invalid"}, {"order": True}, {"order": 2**63}],
)
def test_invalid_registry_metadata_cannot_break_the_persona_list(tmp_path, monkeypatch, meta):
    repo = PersonaRepository(str(tmp_path / "personas.db"))
    client = _build_client(repo, monkeypatch)
    original = client.post("/api/personas/", json={"config_json": _SAMPLE_CONFIG}).json()["data"]
    payload = {"config_json": json.dumps({**json.loads(_SAMPLE_CONFIG), "meta": meta})}
    assert client.post("/api/personas/", json=payload).status_code == 422
    url = f"/api/personas/{original['persona_id']}"
    assert client.put(url, json={**payload, "expected_updated_at": original["updated_at"]}).status_code == 422
    assert client.get(url).json()["data"] == original
    assert [item["persona_id"] for item in client.get("/api/personas/").json()["data"]] == [original["persona_id"]]


def test_direct_order_changes_are_limited_to_registry_integers(tmp_path, monkeypatch):
    repo = PersonaRepository(str(tmp_path / "personas.db"))
    client = _build_client(repo, monkeypatch)
    original = client.post("/api/personas/", json={"config_json": _SAMPLE_CONFIG}).json()["data"]
    url = f"/api/personas/{original['persona_id']}"
    for order in (False, 2**63, -(2**63) - 1):
        assert client.put(url, json={"sort_order": order, "expected_updated_at": original["updated_at"]}).status_code == 422
    response = client.put(url, json={"sort_order": 0, "expected_updated_at": original["updated_at"]})
    assert response.status_code == 200
    assert response.json()["data"]["sort_order"] == 0


def test_activation_checks_readiness_before_changing_active_persona(tmp_path, monkeypatch):
    repo = PersonaRepository(str(tmp_path / "personas.db"))
    asyncio.run(repo.init())
    previous = asyncio.run(repo.create(_SAMPLE_CONFIG))
    asyncio.run(repo.set_active(previous))
    incomplete = asyncio.run(repo.create('{"name":"Incomplete"}'))
    client = _build_client(repo, monkeypatch)
    response = client.put("/api/personas/active", json={"persona_id": incomplete})
    assert response.status_code == 422
    assert asyncio.run(repo.get_active_id()) == previous


def test_create_persona_with_same_id_is_idempotent(tmp_path, monkeypatch) -> None:
    repo = PersonaRepository(str(tmp_path / "persona_registry.db"))
    asyncio.run(repo.init())
    client = _build_client(repo, monkeypatch)
    persona_id = str(uuid.uuid4())
    payload = {
        "persona_id": persona_id,
        "config_json": _SAMPLE_CONFIG,
        "locale": "en",
        "slug": "onboarding-custom-stable",
        "reference_dossier": {
            "reference_fingerprint": "stable-reference",
            "identity_status": "verified",
            "grounding_status": "verified",
            "research_level": "representative",
            "canonical_identity": {
                "source_kind": "fictional_reference",
                "name": "Reference",
                "work_title": "Example Work",
            },
            "sufficient": True,
        },
    }

    first_response = client.post("/api/personas/", json=payload)
    repeated_response = client.post("/api/personas/", json=payload)

    assert first_response.status_code == 201
    assert repeated_response.status_code == 201
    assert first_response.json()["data"]["persona_id"] == persona_id
    assert repeated_response.json()["data"]["persona_id"] == persona_id
    assert repeated_response.json()["data"]["reference_dossier"]["grounding_status"] == "verified"
    assert asyncio.run(repo.get_reference_dossier(persona_id)) is not None
    assert asyncio.run(repo.count()) == 1


def test_revised_custom_draft_requires_update_and_can_drop_old_provenance(tmp_path, monkeypatch) -> None:
    repo = PersonaRepository(str(tmp_path / "persona_registry.db"))
    asyncio.run(repo.init())
    client = _build_client(repo, monkeypatch)
    persona_id = str(uuid.uuid4())
    url = f"/api/personas/{persona_id}"
    payload = {
        "persona_id": persona_id,
        "config_json": _SAMPLE_CONFIG,
        "locale": "zh",
        "reference_dossier": {
            "reference_fingerprint": "reference",
            "identity_status": "verified",
            "grounding_status": "verified",
            "research_level": "representative",
            "canonical_identity": {"source_kind": "fictional_reference", "name": "Reference"},
            "sufficient": True,
        },
    }
    original = client.post("/api/personas/", json=payload).json()["data"]
    revised = json.loads(_SAMPLE_CONFIG)
    revised["idiolect"] = {"sentence_style": "shorter and more direct"}
    assert client.post("/api/personas/", json={**payload, "config_json": json.dumps(revised)}).status_code == 409
    assert client.post("/api/personas/", json={**payload, "locale": "en"}).status_code == 409
    assert client.post("/api/personas/", json={**payload, "reference_dossier": None}).status_code == 409
    assert client.get(url).json()["data"] == original

    edit = {"config_json": json.dumps(revised), "expected_updated_at": original["updated_at"]}
    saved = client.put(url, json=edit).json()["data"]
    assert saved["reference_dossier"] == original["reference_dossier"]
    assert saved["config"]["idiolect"]["sentence_style"] == "shorter and more direct"
    assert client.put(url, json={**edit, "reference_dossier": None}).status_code == 409
    assert client.get(url).json()["data"] == saved
    cleared = client.put(url, json={"reference_dossier": None, "expected_updated_at": saved["updated_at"]})
    assert cleared.status_code == 200
    assert cleared.json()["data"]["reference_dossier"] is None
    assert client.get(url).json()["data"]["reference_dossier"] is None
    assert asyncio.run(repo.count()) == 1


def test_delete_active_persona_returns_localized_conflict(tmp_path, monkeypatch) -> None:
    repo = PersonaRepository(str(tmp_path / "persona_registry.db"))
    asyncio.run(repo.init())
    persona_id = asyncio.run(repo.create(_SAMPLE_CONFIG, locale="en", slug="active_persona"))
    asyncio.run(repo.set_active(persona_id))
    client = _build_client(repo, monkeypatch)

    response = client.delete(
        f"/api/personas/{persona_id}", headers={"Accept-Language": "zh-CN"},
        params={"expected_updated_at": asyncio.run(repo.get(persona_id)).updated_at},
    )

    assert response.status_code == 409
    assert response.json()["detail"] == "不能删除当前启用的人格"


def test_public_persona_crud_preserves_versions_contents_and_unrelated_personas(
    tmp_path, monkeypatch
):
    repo = PersonaRepository(str(tmp_path / "persona_registry.db"))
    asyncio.run(repo.init())
    other_id = asyncio.run(
        repo.create(
            json.dumps(
                {
                    "name": "Unrelated",
                    "identity_core": {"identity_statement": "Preserve this other persona"},
                }
            ),
            slug="other",
        )
    )
    other_before = asyncio.run(repo.get_snapshot(other_id))
    client = _build_client(repo, monkeypatch)
    original = json.loads(_SAMPLE_CONFIG)
    created = client.post(
        "/api/personas/", json={"config_json": _SAMPLE_CONFIG, "locale": "en", "slug": "target"}
    )
    assert created.status_code == 201
    created_data = created.json()["data"]
    persona_id = created_data["persona_id"]
    assert persona_id != other_id
    assert created_data["slug"] == "target"
    assert (
        created_data["config"]["identity_core"]["identity_statement"]
        == original["identity_core"]["identity_statement"]
    )
    url = f"/api/personas/{persona_id}"
    version = created_data["updated_at"]
    assert client.get(url).json()["data"] == created_data
    listed = client.get("/api/personas/")
    assert listed.status_code == 200
    assert {(item["persona_id"], item["name"], item["slug"]) for item in listed.json()["data"]} == {
        (persona_id, "Trace Persona", "target"),
        (other_id, "Unrelated", "other"),
    }
    assert client.put(url, json={"name": "Missing version"}).status_code == 428
    assert client.delete(url).status_code == 428
    assert client.get(url).json()["data"] == created_data
    edited = {
        **original,
        "name": "First device",
        "identity_core": {**original["identity_core"], "identity_statement": "Changed target only"},
    }
    response = client.put(
        url, json={"config_json": json.dumps(edited), "expected_updated_at": version}
    )
    assert response.status_code == 200
    confirmed = response.json()["data"]
    assert confirmed["persona_id"] == persona_id
    assert confirmed["slug"] == "target"
    assert confirmed["name"] == "First device"
    assert confirmed["config"]["identity_core"]["identity_statement"] == "Changed target only"
    assert confirmed["config"]["description"] == original["description"]
    assert confirmed["updated_at"] > version
    assert (
        client.put(url, json={"name": "Stale device", "expected_updated_at": version}).status_code
        == 409
    )
    assert client.delete(url, params={"expected_updated_at": version}).status_code == 409
    assert client.get(url).json()["data"] == confirmed
    stored = asyncio.run(repo.get(persona_id))
    assert stored.config.to_dict() == confirmed["config"]
    assert asyncio.run(repo.get_snapshot(other_id)) == other_before
    assert (
        client.delete(url, params={"expected_updated_at": confirmed["updated_at"]}).status_code
        == 200
    )
    assert client.get(url).status_code == 404
    remaining = client.get("/api/personas/").json()["data"]
    assert [(row["persona_id"], row["name"]) for row in remaining] == [(other_id, "Unrelated")]
    archived = client.get(url, params={"include_deleted": True}).json()["data"]
    assert archived["config"] == confirmed["config"]
    assert archived["deleted_at"] is not None
    assert asyncio.run(repo.get_snapshot(other_id)) == other_before


def test_listing_personas_does_not_rewrite_builtin_configuration(tmp_path, monkeypatch) -> None:
    repo = PersonaRepository(str(tmp_path / "persona_registry.db"))
    asyncio.run(repo.init())
    persona_id = asyncio.run(repo.create(_SAMPLE_CONFIG, is_builtin=True, seed_slug="test_builtin"))
    asyncio.run(repo.update(persona_id, name="Edited builtin"))
    snapshot = asyncio.run(repo.get(persona_id))
    client = _build_client(repo, monkeypatch)
    for _ in range(2):
        assert client.get("/api/personas/").status_code == 200
    assert asyncio.run(repo.get(persona_id)) == snapshot


def test_persona_relationship_and_norm_deletion_routes_are_public_and_functional(
    tmp_path,
    monkeypatch,
    ensure_db_schema,
) -> None:
    from magi.api.routes import _PUBLIC_ROUTE_METHODS, _build_public_router
    from magi.personality.growth_memory import GrowthMemoryEngine, InteractionType
    from magi.utils.runtime import RuntimePaths

    public = _build_public_router(personas_router, _PUBLIC_ROUTE_METHODS["personas"])
    public_paths = {route.path for route in public.routes}
    assert "/{persona_id}/relationship" in public_paths
    assert "/{persona_id}/relationship/norms/{norm_id}" in public_paths

    paths = RuntimePaths(base_dir=tmp_path)
    ensure_db_schema("growth_memory", paths.growth_db_path)
    monkeypatch.setattr(personas_module, "get_runtime_paths", lambda: paths)

    repo = PersonaRepository(str(paths.persona_registry_db_path))
    asyncio.run(repo.init())
    persona_id = asyncio.run(repo.create(_SAMPLE_CONFIG, locale="zh", slug="rel_persona"))
    client = _build_client(repo, monkeypatch)

    assert client.get("/api/personas/missing-id/relationship").status_code == 404

    growth = GrowthMemoryEngine(str(paths.growth_db_path), persona_id=persona_id)
    asyncio.run(growth.init())
    asyncio.run(growth.record_interaction("local_user", InteractionType.CHAT, outcome="positive", sentiment=0.4))
    norm = asyncio.run(
        growth.upsert_norm(
            user_id="local_user",
            category="style",
            content="吐槽时先顺着听，别急着给方案",
            evidence_text="我只是想吐槽，没让你修",
            confidence=0.9,
        )
    )
    assert norm is not None

    resp = client.get(f"/api/personas/{persona_id}/relationship")
    assert resp.status_code == 200
    body = resp.json()["data"]
    assert body["persona_id"] == persona_id
    assert body["stage"] == "initial"
    assert body["total_interactions"] == 1
    assert len(body["norms"]) == 1
    assert body["norms"][0]["norm_id"] == norm.norm_id
    assert body["norms"][0]["content"] == "吐槽时先顺着听，别急着给方案"

    del_resp = client.delete(f"/api/personas/{persona_id}/relationship/norms/{norm.norm_id}")
    assert del_resp.status_code == 200
    assert del_resp.json() == {"success": True, "deleted": True}

    after_resp = client.get(f"/api/personas/{persona_id}/relationship")
    assert after_resp.status_code == 200
    assert after_resp.json()["data"]["norms"] == []

    for i in range(6):
        asyncio.run(growth.upsert_norm(user_id="local_user", category="boundary", content=f"别拿话题{i}开玩笑"))
    all_norms = client.get(f"/api/personas/{persona_id}/relationship").json()["data"]["norms"]
    assert len(all_norms) == 6
    last = all_norms[-1]["norm_id"]
    assert client.delete(f"/api/personas/{persona_id}/relationship/norms/{last}").json()["deleted"]


def test_updating_active_persona_refreshes_live_memory_immediately_via_public_router(
    tmp_path,
    monkeypatch,
    ensure_db_schema,
) -> None:
    from magi.api.routes import _PUBLIC_ROUTE_METHODS, _build_public_router
    from magi.personality import active_persona
    from magi.personality.self_memory import SelfMemory
    from magi.utils.runtime import RuntimePaths

    paths = RuntimePaths(base_dir=tmp_path)
    ensure_db_schema("emotional", paths.emotional_db_path)
    ensure_db_schema("growth_memory", paths.growth_db_path)
    monkeypatch.setattr("magi.personality.self_memory.get_runtime_paths", lambda: paths)

    repo = PersonaRepository(str(paths.persona_registry_db_path))
    asyncio.run(repo.init())
    active_id = asyncio.run(repo.create(_SAMPLE_CONFIG, locale="en", slug="active_persona"))
    other_id = asyncio.run(repo.create(_SAMPLE_CONFIG, locale="en", slug="inactive_persona"))
    asyncio.run(repo.set_active(active_id))
    active_record = asyncio.run(repo.get(active_id))
    other_record = asyncio.run(repo.get(other_id))

    live_memory = SelfMemory(
        active_record.slug,
        persona_id=active_id,
        personality_config=active_record.config,
    )
    asyncio.run(live_memory.init())
    initial_milestones = asyncio.run(live_memory.get_milestones())

    class _FakeManager:
        async def ensure_agent(self, task_agent_type, agent_id):
            _ = (task_agent_type, agent_id)
            return SimpleNamespace(memory=live_memory)

    class _FakeRuntime:
        def get_task_agent_manager(self):
            return _FakeManager()

    monkeypatch.setattr(personas_module, "_get_repo", lambda: repo)
    monkeypatch.setattr(
        "magi.core.runtime_bindings.get_optional_agent_runtime",
        lambda: _FakeRuntime(),
    )

    public_router = _build_public_router(personas_router, _PUBLIC_ROUTE_METHODS["personas"])
    app = FastAPI()
    app.include_router(public_router, prefix="/api/personas")
    client = TestClient(app)

    updated_payload = json.loads(_SAMPLE_CONFIG)
    updated_payload["identity_core"]["identity_statement"] = "Updated live identity statement."
    resp = client.put(
        f"/api/personas/{active_id}",
        json={
            "config_json": json.dumps(updated_payload, ensure_ascii=False),
            "expected_updated_at": active_record.updated_at,
        },
    )
    assert resp.status_code == 200
    assert (
        asyncio.run(live_memory.get_core_personality()).identity_core.identity_statement
        == "Updated live identity statement."
    )
    cached = active_persona.get_current_personality_config()
    assert cached is not None
    assert cached.identity_core.identity_statement == "Updated live identity statement."
    # Editing the already-active persona must not append a fake switch milestone
    assert len(asyncio.run(live_memory.get_milestones())) == len(initial_milestones)

    # Updating an inactive persona must not overwrite active live memory
    inactive_payload = json.loads(_SAMPLE_CONFIG)
    inactive_payload["identity_core"]["identity_statement"] = "Inactive persona change."
    other_resp = client.put(
        f"/api/personas/{other_id}",
        json={
            "config_json": json.dumps(inactive_payload, ensure_ascii=False),
            "expected_updated_at": other_record.updated_at,
        },
    )
    assert other_resp.status_code == 200
    assert (
        asyncio.run(live_memory.get_core_personality()).identity_core.identity_statement
        == "Updated live identity statement."
    )



@pytest.mark.asyncio
async def test_failed_or_cancelled_edit_rolls_back_and_can_retry(tmp_path, monkeypatch):
    from httpx import ASGITransport, AsyncClient
    from magi.api.routes import _PUBLIC_ROUTE_METHODS, _build_public_router

    repo = PersonaRepository(str(tmp_path / "persona.db"))
    await repo.init()
    persona_id = await repo.create(_SAMPLE_CONFIG, locale="en", slug="original")
    await repo.set_active(persona_id)
    original = await repo.get(persona_id)
    started = asyncio.Event()
    monkeypatch.setattr(personas_module, "_ACTIVE_PERSONA_SWITCH_LOCK", asyncio.Lock())
    mode = "fail"
    live = original.slug

    class Memory:
        async def reload_personality(self, slug, **kwargs):
            nonlocal live
            live = slug
            if slug == "edited" and mode == "fail":
                raise RuntimeError("Refresh failed")
            if slug == "edited" and mode == "pause":
                started.set()
                await asyncio.Future()

    cached = original.slug

    def set_cached(slug, *, config):
        nonlocal cached
        if slug == "edited" and mode == "cache-failure":
            raise RuntimeError("Cache unavailable")
        cached = slug

    monkeypatch.setattr("magi.personality.active_persona.set_current_personality", set_cached)

    async def agent(*args):
        return SimpleNamespace(memory=Memory())

    monkeypatch.setattr(personas_module, "_get_repo", lambda: repo)
    monkeypatch.setattr("magi.core.runtime_bindings.get_optional_agent_runtime", lambda:
                        SimpleNamespace(get_task_agent_manager=lambda: SimpleNamespace(ensure_agent=agent)))
    app = FastAPI()
    app.include_router(_build_public_router(personas_router, _PUBLIC_ROUTE_METHODS["personas"]), prefix="/api/personas")
    path = f"/api/personas/{persona_id}"
    payload = {"slug": "edited", "expected_updated_at": original.updated_at}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.put(path, json=payload)).status_code == 503
        assert live == original.slug and await repo.get(persona_id) == original
        mode = "cache-failure"
        assert (await client.put(path, json=payload)).status_code == 503
        assert cached == live == original.slug and await repo.get(persona_id) == original
        mode = "pause"
        editing = asyncio.create_task(client.put(path, json=payload))
        await asyncio.wait_for(started.wait(), 2)
        assert (await client.get(path)).json()["data"]["slug"] == original.slug
        editing.cancel()
        with pytest.raises(asyncio.CancelledError):
            await editing
        assert live == original.slug and await repo.get(persona_id) == original
        mode = "success"
        responses = await asyncio.gather(client.put(path, json=payload), client.put(path, json=payload))
        assert sorted(response.status_code for response in responses) == [200, 409]
        assert live == (await repo.get(persona_id)).slug == "edited"


@pytest.mark.asyncio
async def test_relationship_turning_points_follow_the_user_and_surviving_evidence(
    tmp_path, ensure_db_schema, monkeypatch,
):
    from httpx import ASGITransport, AsyncClient
    from magi.api.routes import _PUBLIC_ROUTE_METHODS, _build_public_router
    from magi.personality.growth_memory import GrowthMemoryEngine, forget_persona_growth_sources
    from magi.utils.runtime import get_runtime_paths

    paths = get_runtime_paths()
    ensure_db_schema("growth_memory", paths.growth_db_path)
    repo = PersonaRepository(str(paths.persona_registry_db_path))
    await repo.init()
    pid = await repo.create(_SAMPLE_CONFIG, locale="en")
    monkeypatch.setattr(personas_module, "_get_repo", lambda: repo)
    app = FastAPI()
    app.include_router(_build_public_router(personas_router, _PUBLIC_ROUTE_METHODS["personas"]), prefix="/api/personas")
    growth = GrowthMemoryEngine(str(paths.growth_db_path), persona_id=pid)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        async def reached(user):
            response = await client.get(f"/api/personas/{pid}/relationship", params={"user_id": user})
            assert response.status_code == 200
            return response.json()["data"]["turning_point_reached"]

        async def confirm(user, turn):
            await growth.apply_relationship_signal(
                outcome_id=turn, effect_kind="turning-point", user_id=user, milestone_key="closeness_turning_point",
                description="Relational turning point reached", source_refs=(turn,),
            )

        await confirm("alice", "a1")
        assert await reached("alice") and not await reached("bob")
        await confirm("bob", "b1")
        await confirm("alice", "a2")
        await forget_persona_growth_sources(paths.growth_db_path, ("a1",))
        assert await reached("alice") and await reached("bob")
        await forget_persona_growth_sources(paths.growth_db_path, ("a2",))
        assert not await reached("alice") and await reached("bob")
        assert (await growth._get_all_stats())["total_milestones"] == 1


def test_public_reference_checked_after_manual_overlays_and_retained_on_edit(tmp_path, monkeypatch) -> None:
    from magi.api.routes import _PUBLIC_ROUTE_METHODS, _build_public_router

    repo = PersonaRepository(str(tmp_path / "persona_registry.db"))
    monkeypatch.setattr(personas_module, "_get_repo", lambda: repo)
    app = FastAPI()
    app.include_router(_build_public_router(personas_router, _PUBLIC_ROUTE_METHODS["personas"]))
    dossier = {
        "reference_fingerprint": "reviewed-identity",
        "research_level": "none", "grounding_status": "disabled", "identity_status": "unverified",
        "canonical_identity": {
            "name": "Alex Example", "aliases": ["A. Example"], "source_kind": "public_person_reference",
        },
    }
    copied = json.dumps({**json.loads(_SAMPLE_CONFIG), "description": "My name is Alex Example."})
    freeform = json.dumps({
        "name": "Independent", "identity_core": {"prompt_mode": "freeform", "identity_statement": "I am A. Example."},
    })
    with TestClient(app) as client:
        for config in (copied, freeform):
            bad = client.post("/", json={"config_json": config, "reference_dossier": dossier})
            assert bad.status_code == 422
            assert bad.json()["detail"]["error_code"] == "PERSONA_REFERENCE_CHECK_FAILED"
        original = client.post("/", json={"config_json": _SAMPLE_CONFIG, "reference_dossier": dossier})
        assert original.status_code == 201, original.text
        initial = original.json()["data"]
        url = "/" + initial["persona_id"]
        version = {"expected_updated_at": initial["updated_at"]}
        for edit in ({"name": "A. Example"}, {"config_json": copied}, {"config_json": freeform}):
            bad = client.put(url, json={**version, **edit})
            assert bad.status_code == 422, bad.text
            assert bad.json()["detail"]["error_code"] == "PERSONA_REFERENCE_CHECK_FAILED"
            assert client.get(url).json()["data"] == initial
        saved = client.put(url, json={**version, "name": "New Name"})
        assert saved.status_code == 200, saved.text
        assert saved.json()["data"]["reference_dossier"]["canonical_identity"]["name"] == "Alex Example"
        assert saved.json()["data"]["persona_id"] == initial["persona_id"]
        # Independent originals do not inherit reference restrictions.
        detached = client.post("/", json={"config_json": copied, "slug": "original"})
        assert detached.status_code == 201
        other = detached.json()["data"]
        retroactive = client.put("/" + other["persona_id"], json={
            "expected_updated_at": other["updated_at"], "reference_dossier": dossier,
        })
        assert retroactive.status_code == 422
