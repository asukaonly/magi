"""Public-router boundaries for persona authoring and retries."""

from __future__ import annotations

from unittest.mock import AsyncMock

from fastapi import FastAPI
import httpx
import pytest

from magi.api.routers import personality_config
from magi.api.routes import _PUBLIC_ROUTE_METHODS, _build_public_router
from magi.api.services.personality_generation import jobs


@pytest.fixture
def authoring_app() -> FastAPI:
    app = FastAPI()
    app.include_router(_build_public_router(
        personality_config.personality_config_router,
        _PUBLIC_ROUTE_METHODS["personality_config"],
    ))
    return app


@pytest.mark.asyncio
async def test_freeform_text_cannot_enter_generation_or_adjustment(
    authoring_app: FastAPI, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from magi.api.routers.personality_config_schemas import PersonalityConfigModel
    from magi.api.services import personality_adjustment

    call = AsyncMock()
    monkeypatch.setattr(personality_config, "ai_generate_personality_result", call)
    monkeypatch.setattr(personality_config, "ai_start_personality_generation_job", call)
    monkeypatch.setattr(personality_adjustment, "_run_generation_stage", call)
    config = {"name": "Kai", "identity_core": {"prompt_mode": "freeform", "identity_statement": "Private text"}}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=authoring_app), base_url="http://test") as client:
        for path, field in (("/generate", "description"), ("/generation-jobs", "description"), ("/adjust", "instruction")):
            result = await client.post(path, json={field: "Change voice", "current_config": config})
            assert result.status_code == 422
    with pytest.raises(personality_adjustment.InvalidPersonaAdjustment):
        await personality_adjustment.adjust_personality_config(PersonalityConfigModel.model_validate(config), "Edit")
    call.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("confirmation", [{}, {"user_confirmed": False}, {"user_confirmed": "true"}])
async def test_confirmation_is_explicit_before_lookup_or_generation(
    authoring_app: FastAPI, monkeypatch: pytest.MonkeyPatch, confirmation: dict[str, object],
) -> None:
    verify, generate = AsyncMock(), AsyncMock()
    monkeypatch.setattr(personality_config, "ai_verify_persona_reference_identity", verify)
    monkeypatch.setattr(personality_config, "ai_start_personality_generation_job", generate)
    reference = {"source_kind": "fictional_reference", "name": "Scout", **confirmation}
    intent = {
        "source_kind": "fictional_reference", "reference": reference,
        "fidelity_level": "natural", "expression_level": "balanced",
        "research": {"preference": "auto", "identity_ambiguous": True},
    }

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=authoring_app), base_url="http://test") as client:
        verification = await client.post("/generation-intents/verify", json={
            "description": "Like Scout", "reference": reference,
        })
        job = await client.post("/generation-jobs", json={"description": "Like Scout", "intent": intent})
    assert verification.status_code == job.status_code == 422
    verify.assert_not_awaited()
    generate.assert_not_awaited()


@pytest.mark.asyncio
async def test_job_retries_are_bound_to_the_confirmed_draft_and_permissions(
    authoring_app: FastAPI, monkeypatch: pytest.MonkeyPatch,
) -> None:
    run = AsyncMock()
    monkeypatch.setattr(jobs, "_run_personality_generation_job", run)
    intent = {
        "source_kind": "fictional_reference",
        "reference": {"source_kind": "fictional_reference", "name": "Scout", "user_confirmed": True},
        "fidelity_level": "natural", "expression_level": "balanced", "research": {"preference": "disabled"},
    }
    payload = {
        "draft_id": "draft", "request_id": "retry", "description": "Like Scout",
        "current_config": {"name": "My own name"}, "target_language": "English", "intent": intent,
    }
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=authoring_app), base_url="http://test") as client:
            first = await client.post("/generation-jobs", json=payload)
            retry = await client.post("/generation-jobs", json=payload)
            assert first.status_code == retry.status_code == 200
            job = first.json()["data"]
            assert "request_digest" not in job
            assert retry.json()["data"]["job_id"] == job["job_id"]
            for change in (
                {"draft_id": "other"}, {"target_language": "Chinese"}, {"description": "Changed"},
                {"current_config": {"name": "Someone else"}},
                {"intent": {**intent, "research": {"preference": "auto"}}},
                {"intent": {**intent, "reference_focus": "Observant when tired"}},
                {"intent": {**intent, "description_only": True}},
            ):
                conflict = await client.post("/generation-jobs", json={**payload, **change})
                assert conflict.status_code == 409
            assert run.call_count == 1
            assert (await client.get("/generation-jobs/" + job["job_id"])).json()["data"]["draft_id"] == "draft"
    finally:
        async with jobs.personality_generation_user_content_clear_boundary():
            pass


@pytest.mark.asyncio
async def test_description_only_focus_is_authoring_input_and_cannot_reenable_discovery(
    authoring_app: FastAPI, monkeypatch: pytest.MonkeyPatch,
) -> None:
    start = AsyncMock(return_value={"job_id": "new-draft"})
    monkeypatch.setattr(personality_config, "ai_start_personality_generation_job", start)
    reference = {"source_kind": "public_person_reference", "name": " Scout ", "user_confirmed": True}
    intent = {
        "source_kind": reference["source_kind"], "reference": reference,
        "reference_focus": "How she notices a quiet friend", "description_only": True,
        "fidelity_level": "traits", "expression_level": "low", "research": {"preference": "disabled"},
    }
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=authoring_app), base_url="http://test") as client:
        for invalid in (
            {"reference_focus": "x" * 501}, {"fidelity_level": "faithful"},
            {"fidelity_level": "natural"},
            {"fidelity_level": "natural", "research": {"preference": "auto"}, "description_only": False},
            {"reference": {**reference, "name": "  "}},
            {"research": {"preference": "auto"}},
            {"research": {"preference": "disabled", "identity_ambiguous": True}},
            {"research": {"preference": "disabled", "verification_fingerprint": "stale"}},
            {"research": {"preference": "disabled", "identity_verified": True}},
            {"research": {"preference": "disabled", "reference_urls": ["https://example.org"]}},
            {"description_only": "false"},
        ):
            response = await client.post("/generation-jobs", json={
                "description": "Inspired by Scout", "intent": {**intent, **invalid},
            })
            assert response.status_code == 422
        start.assert_not_awaited()
        valid = await client.post("/generation-jobs", json={"description": "Inspired by Scout", "intent": intent})
    assert valid.status_code == 200
    submitted = start.await_args.kwargs["intent"]
    assert submitted.reference.name == "Scout"
    assert submitted.description_only and submitted.reference_focus == intent["reference_focus"]
    assert submitted.expression_level == "low" and submitted.fidelity_level == "traits"


@pytest.mark.asyncio
@pytest.mark.parametrize("url", ["https://", "https://a:b@example.org", "https://example.org:wrong", "http://bad host/"])
async def test_invalid_reference_links_are_rejected_before_lookup(
    authoring_app: FastAPI, monkeypatch: pytest.MonkeyPatch, url: str,
) -> None:
    verify = AsyncMock()
    monkeypatch.setattr(personality_config, "ai_verify_persona_reference_identity", verify)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=authoring_app), base_url="http://test") as client:
        response = await client.post("/generation-intents/verify", json={
            "description": "Like Scout", "reference_urls": [url],
            "reference": {"source_kind": "fictional_reference", "name": "Scout", "user_confirmed": True},
        })
    assert response.status_code == 422
    verify.assert_not_awaited()


@pytest.mark.asyncio
async def test_generate_exposes_reference_failure_codes(
    authoring_app: FastAPI, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from magi.api.services.personality_generation.reference_guard import ReferenceGenerationError

    failure = ReferenceGenerationError("PERSONA_REFERENCE_IDENTITY_CHANGED", "Confirm the changed reference")
    monkeypatch.setattr(personality_config, "ai_generate_personality_result", AsyncMock(side_effect=failure))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=authoring_app), base_url="http://test") as client:
        response = await client.post("/generate", json={"description": "Like Scout"})
    assert response.status_code == 409
    assert response.json()["detail"]["error_code"] == failure.code


@pytest.mark.asyncio
async def test_draft_adjustment_cannot_reintroduce_a_real_identity(
    authoring_app: FastAPI, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from magi.personality.persona_seed import load_preset

    # Test an unsaved draft through the filtered route with only the model proposal substituted.
    patch = AsyncMock(return_value={"bootstrap": {"opening_line": "I am Alex Example."}})
    monkeypatch.setattr("magi.api.services.personality_adjustment._run_generation_stage", patch)
    body = {
        "current_config": load_preset("qihao", "zh").to_dict(),
        "instruction": "Change the greeting",
        "scope": "voice",
        "intent": {
            "source_kind": "public_person_reference",
            "reference": {"source_kind": "public_person_reference", "name": "Alex Example", "user_confirmed": True},
            "reference_focus": "Plain spoken",
            "fidelity_level": "traits", "expression_level": "low", "research": {"preference": "disabled"},
        },
    }
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=authoring_app), base_url="http://test") as client:
        response = await client.post("/adjust", json=body)
        assert response.status_code == 409
        assert response.json()["detail"]["error_code"] == "PERSONA_REFERENCE_CHECK_FAILED"
        patch.return_value = {"bootstrap": {"opening_line": "Nice to see you."}}
        adjusted = await client.post("/adjust", json=body)
        assert adjusted.status_code == 200
        assert adjusted.json()["data"]["bootstrap"]["opening_line"] == "Nice to see you."

        saved = {"source_kind": "public_person_reference", "name": "Alex Example", "aliases": ["A. Example"]}
        body["public_reference"] = saved
        assert (await client.post("/adjust", json=body)).status_code == 422
        del body["intent"]
        body["public_reference"] = {**saved, "source_kind": "fictional_reference"}
        assert (await client.post("/adjust", json=body)).status_code == 422
        body["public_reference"] = saved
        patch.return_value = {"bootstrap": {"opening_line": "I am A. Example."}}
        response = await client.post("/adjust", json=body)
        assert response.status_code == 409
        assert response.json()["detail"]["error_code"] == "PERSONA_REFERENCE_CHECK_FAILED"
        patch.return_value = {"bootstrap": {"opening_line": "Hello again!"}}
        assert (await client.post("/adjust", json=body)).status_code == 200
