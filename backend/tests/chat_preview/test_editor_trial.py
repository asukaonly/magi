"""The settings trial compares rendered inputs and never grants tools or changes state."""

from copy import deepcopy

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from magi.api.routers.chat_preview_routes import build_default_chat_preview_router
from magi.api.routes import _build_public_router, _PUBLIC_ROUTE_METHODS
from magi.personality.persona_seed import load_preset


@pytest.fixture
def trial(monkeypatch):
    monkeypatch.setattr("magi.personality.communication.get_user_preference", lambda *_: "zh")
    calls = []

    async def invoke(**kwargs):
        calls.append(kwargs)
        yield "啊？"

    router = build_default_chat_preview_router(
        persona_loader_dep=lambda: load_preset, llm_call_dep=lambda _: invoke, core_model_dep=lambda _: "model",
    )
    app = FastAPI()
    app.include_router(_build_public_router(router, _PUBLIC_ROUTE_METHODS["chat_preview"]), prefix="/api")
    user = {"role": "user", "content": "我准备给替身鸭发工资了。"}
    body = {"persona_override": load_preset("qihao", "zh").to_dict(), "message": user, "trial": {"mode": "initial"}}
    client = TestClient(app)
    return lambda: client.post("/api/chat/preview", json=body), calls, body


def test_trial_compares_effective_inputs_not_raw_fields(trial):
    post, calls, body = trial
    first = post().json()["trial"]
    assert (first["stage"], first["active_register"], first["unchanged"]) == ("initial", "chat", False)
    body["trial"]["compare_with"] = {key: first[key] for key in ("context_key", "input_key")}
    config = body["persona_override"]
    config["description"] = "Only the card"
    config["registers"]["task"]["behavior"] = "For work"
    config["closeness_growth"]["familiar"] = "Only after meeting"
    same = post().json()
    assert same["segments"] == [] and same["trial"]["unchanged"]
    assert len(calls) == 1
    config["registers"]["chat"]["behavior"] = "A new reaction"
    assert not post().json()["trial"]["unchanged"]
    assert len(calls) == 2
    assert "A new reaction" in str(calls[-1]["messages"])
    assert not any("啊？" in str(message) for message in calls[-1]["messages"])
    body["history"] = [{"role": "user", "content": "Changed context"}]
    assert post().status_code == 409 and len(calls) == 2


@pytest.mark.parametrize("editor", [True, False])
def test_freeform_preview_preserves_the_draft_and_rejects_mixed_behavior(trial, monkeypatch, editor):
    from unittest.mock import AsyncMock
    from magi.api.routers import chat_preview_routes

    post, calls, body = trial
    if not editor:
        del body["trial"]
    statement = "  Kai 说  ‘ 好 ’\r\n\n🍃  "
    body["persona_override"] = {
        "name": "Kai", "identity_core": {"prompt_mode": "freeform", "identity_statement": statement},
    }
    build = AsyncMock(wraps=chat_preview_routes.build_preview_prompt_package)
    monkeypatch.setattr(chat_preview_routes, "build_preview_prompt_package", build)
    response = post()
    assert response.status_code == 200
    config = build.await_args.kwargs["persona_config"]
    assert config.identity_core.identity_statement == statement
    assert config.identity_core.prompt_mode == "freeform"
    assert config.registers == {} and config.bootstrap is None
    body["persona_override"]["idiolect"] = {"sentence_style": "Hidden"}
    assert post().status_code == 422
    del body["persona_override"]["idiolect"]
    body["persona_override"]["identity_core"]["identity_statement"] = " \t\n"
    assert post().status_code == 422
    assert len(calls) == build.await_count == 1


@pytest.mark.parametrize("stage", ["familiar", "close"])
def test_trial_simulates_only_guidance_and_can_resample(trial, stage):
    post, calls, body = trial
    body["trial"] = {"mode": stage, "category": "task"}
    growth = body["persona_override"]["closeness_growth"]
    growth[stage] = "Simulated behavior"
    receipt = post().json()["trial"]
    assert receipt["stage"] == stage and receipt["active_register"] == "task"
    assert "Simulated behavior" in str(calls[0]["messages"])
    assert "当前仅能对话" in str(calls[0]["messages"])
    assert "tools" not in calls[0]
    body["trial"].update(compare_with={k: receipt[k] for k in ("input_key", "context_key")}, resample=True)
    assert post().status_code == 200
    assert calls[0] == calls[1]


def test_trial_denies_unsafe_inputs_before_resolving_a_model(trial):
    post, calls, body = trial
    original = deepcopy(body)
    for fields in ({"seed_slug": "qihao"}, {"llm_override": {}}, {"message": {"role": "assistant", "content": "ok"}},
                   {"trial": {"mode": "initial", "user_id": "another"}}, {"trial": {"mode": "invalid"}}):
        body.clear()
        body.update(original, **fields)
        assert post().status_code == 422
    body.update(original)
    body["persona_override"]["identity_core"]["values_loved"] = []
    assert post().status_code == 400
    assert not calls
