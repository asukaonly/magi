"""Public-router boundaries for persona authoring and retries."""

from __future__ import annotations

from unittest.mock import AsyncMock

from fastapi import FastAPI
import httpx
import pytest

from magi.api.routers import personality_config
from magi.api.routes import _PUBLIC_ROUTE_METHODS, _build_public_router


@pytest.fixture
def authoring_app() -> FastAPI:
    app = FastAPI()
    app.include_router(_build_public_router(
        personality_config.personality_config_router,
        _PUBLIC_ROUTE_METHODS["personality_config"],
    ))
    return app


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
