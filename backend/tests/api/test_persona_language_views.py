"""Localized persona reads across setup, activation, greeting and editor APIs."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
import pytest

from magi.api.routers import personality_config, personas
from magi.api.routes import _PUBLIC_ROUTE_METHODS, _build_public_router
from magi.personality.persona_repository import PersonaRepository


@pytest.mark.asyncio
async def test_all_user_facing_views_project_one_active_identity_without_writes(
    runtime_paths_with_schema, monkeypatch,
):
    repo = PersonaRepository(str(runtime_paths_with_schema.persona_registry_db_path))
    monkeypatch.setattr(personas, "_get_repo", lambda: repo)
    monkeypatch.setattr(personality_config, "get_runtime_paths", lambda: runtime_paths_with_schema)
    status = SimpleNamespace(needs_bootstrap_init=AsyncMock(return_value=False))
    monkeypatch.setattr(personality_config, "_get_bootstrap_service", AsyncMock(return_value=status))
    preference = {"language": "en"}
    monkeypatch.setattr("magi.personality.communication.get_user_preference", lambda *_: preference["language"])
    app = FastAPI()
    app.include_router(_build_public_router(personas.personas_router, _PUBLIC_ROUTE_METHODS["personas"]),
                       prefix="/api/personas")
    app.include_router(_build_public_router(personality_config.personality_config_router,
                                            _PUBLIC_ROUTE_METHODS["personality_config"]),
                       prefix="/api/personality")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.post("/api/personas/seed?locale=zh")).status_code == 200
        assert (await client.post("/api/personas/seed?locale=en")).json()["created_ids"] == []
        record = await repo.get_by_seed_slug("xiaoman")
        await repo.set_active(record.persona_id)
        for language, header, name in (("en", "zh-CN", "May"), ("zh", "en", "小满"), ("en", "en", "May")):
            preference["language"] = language
            client.headers["Accept-Language"] = header
            previews = (await client.get(f"/api/personas/seed-previews?locale={language}")).json()["data"]
            listing = (await client.get("/api/personas/")).json()["data"]
            detail = (await client.get(f"/api/personas/{record.persona_id}")).json()["data"]
            greeting = (await client.get("/api/personality/greeting")).json()["data"]
            assert len(previews) == len(listing) == 4
            assert name == previews[0]["name"] == listing[0]["name"] == detail["config"]["name"] == greeting["name"]
            assert listing[0]["locale"] == detail["locale"] == language
            assert listing[0]["description"] == previews[0]["description"] == detail["config"]["description"]
            assert detail["avatar_path"] == listing[0]["avatar_path"] == "sumen.svg"
            assert detail["persona_id"] == listing[0]["persona_id"] == await repo.get_active_id()
            assert detail["updated_at"] == record.updated_at
            assert "translations" not in detail["config"]
            assert greeting["bootstrap_completed"] and not greeting["needs_bootstrap_init"]
        assert await repo.get(record.persona_id) == record
        assert (await client.post("/api/personas/seed?locale=invalid")).status_code == 422
    status.needs_bootstrap_init.assert_awaited_with("xiaoman", persona_id=record.persona_id)
