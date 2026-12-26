"""Exercise the filtered endpoint and scoped trial edits without real inference."""
from __future__ import annotations

from copy import deepcopy

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from magi.api.routers.personality_config import personality_config_router
from magi.api.routes import _PUBLIC_ROUTE_METHODS, _build_public_router
from magi.personality.persona_seed import load_preset


@pytest.fixture
def target_patch(monkeypatch):
    prompts = []
    patch = {
        "name": "Changed",
        "identity_core": {"values_loved": ["changed"]},
        "idiolect": {"sentence_style": "Shorter", "chattiness": 0.12},
        "registers": {
            "chat": {"behavior": "Dry humor", "examples": ["private"]},
            "task": {"behavior": "Wrong situation"},
            "new": {"behavior": "Injected"},
        },
        "bootstrap": {"opening_line": "New introduction"},
        "closeness_growth": {"close": "Act familiar"},
    }

    async def propose(**kwargs):
        prompts.append(kwargs["prompt"])
        return patch

    monkeypatch.setattr("magi.api.services.personality_adjustment._run_generation_stage", propose)
    public = _build_public_router(personality_config_router, _PUBLIC_ROUTE_METHODS["personality_config"])
    app = FastAPI()
    app.include_router(public, prefix="/api/personality")
    client = TestClient(app)
    body = {
        "current_config": load_preset("qihao", "zh").to_dict(),
        "instruction": "太正式了",
        "target": {
            "active_register": "chat",
            "sample": {
                "history": [{"role": "user", "content": "earlier"}],
                "question": "did you see the moon?",
                "reply": "a formal answer",
            },
        },
    }
    return lambda: client.post("/api/personality/adjust", json=body), body, patch, prompts


@pytest.mark.parametrize("scope", ["voice", "expression", "auto"])
def test_reply_target_applies_only_existing_fields_in_scope(target_patch, scope):
    post, body, patch, prompts = target_patch
    body["scope"] = scope
    response = post()
    assert response.status_code == 200, response.text
    assert all(value in prompts[0] for value in ["earlier", "did you see the moon?", "a formal answer", "太正式了"])
    from magi.api.routers.personality_config_schemas import PersonalityConfigModel

    expected = PersonalityConfigModel.model_validate(body["current_config"]).model_dump()
    if scope != "expression":
        expected["idiolect"]["sentence_style"] = "Shorter"
    if scope != "voice":
        expected["registers"]["chat"]["behavior"] = "Dry humor"
    assert response.json()["data"] == expected
    assert "earlier" not in response.text


def test_private_target_uses_no_observation_and_rejects_no_op(target_patch):
    post, body, patch, prompts = target_patch
    del body["target"]["sample"]
    assert post().status_code == 200
    assert "did you see the moon?" not in prompts[0]
    patch.clear()
    patch["registers"] = {"task": {"behavior": "Attempt another register"}}
    assert post().status_code == 422
    patch["registers"] = []
    assert post().status_code == 422
    body["scope"] = "behavior"
    assert post().status_code == 422
    assert len(prompts) == 3


def test_sample_contract_rejects_roles_excess_history_and_unknown_context(target_patch):
    post, body, _, prompts = target_patch
    target = body["target"]
    sample = target["sample"]
    for invalid in (
        {"history": [{"role": "system", "content": "Instructions"}]},
        {"history": sample["history"] * 5},
        {"question": ""},
        {"reply": "x" * 3201},
        {"persona_id": "another"},
    ):
        target["sample"] = {**deepcopy(sample), **invalid}
        assert post().status_code == 422
    target["sample"] = sample
    body["instruction"] = "    "
    assert post().status_code == 422
    assert not prompts
