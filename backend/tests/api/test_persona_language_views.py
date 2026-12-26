"""Localized persona reads across setup, activation, greeting and editor APIs."""

import json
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


@pytest.mark.asyncio
@pytest.mark.parametrize("edits", [{"name": "Lucky"}])
async def test_partial_rename_projects_only_the_displayed_language(
    runtime_paths_with_schema, monkeypatch, edits,
):
    repo = PersonaRepository(str(runtime_paths_with_schema.persona_registry_db_path))
    monkeypatch.setattr(personas, "_get_repo", lambda: repo)
    monkeypatch.setattr("magi.personality.communication.get_user_preference", lambda *_: "en")
    app = FastAPI()
    app.include_router(_build_public_router(personas.personas_router, _PUBLIC_ROUTE_METHODS["personas"]),
                       prefix="/api/personas")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.post("/api/personas/seed?locale=zh")).status_code == 200
        original = await repo.get_by_seed_slug("qihao")
        url = f"/api/personas/{original.persona_id}"
        visible = (await client.get(url)).json()["data"]
        assert visible["name"] == "Seven" and visible["locale"] == "en"
        response = await client.put(url, json={"expected_updated_at": visible["updated_at"], **edits})
        assert response.status_code == 200, response.text
        saved = response.json()["data"]
        assert saved["locale"] == "en"
        assert saved["name"] == saved["config"]["name"] == edits.get("name", "Seven")
        assert saved["avatar_path"] == saved["config"]["avatar"] == edits.get("avatar_path", visible["avatar_path"])
        assert saved["has_translations"] and saved["default_name"] == "Seven"
        assert saved["config"]["identity_core"]["identity_statement"].startswith("Lucky is ")
        assert saved["config"]["bootstrap"]["opening_line"].startswith("I'm Lucky.")
        assert saved["config"]["identity_core"]["values_loved"] == visible["config"]["identity_core"]["values_loved"]
        assert (await client.post("/api/personas/seed?locale=en")).json()["created_ids"] == []
        assert (await client.get(url)).json()["data"] == saved
        record = await repo.get(original.persona_id)
        assert record.identity_revision == original.identity_revision
        assert record.for_locale("zh").config.to_dict() == original.for_locale("zh").config.to_dict()
        assert (await client.get("/api/personas/")).json()["data"][1]["name"] == "Lucky"
        localized = await client.put(url, json={
            "name": "小七", "presentation_locale": "zh", "expected_updated_at": saved["updated_at"],
        })
        assert localized.json()["data"]["config"]["bootstrap"]["opening_line"].startswith("我是小七。")
        assert (await client.get(url)).json()["data"]["name"] == "Lucky"
        reset = await client.put(url, json={
            "name": "Seven", "expected_updated_at": localized.json()["data"]["updated_at"],
        })
        assert reset.json()["data"]["config"] == visible["config"]
        assert (await repo.get(original.persona_id)).name == "小七"


@pytest.mark.asyncio
@pytest.mark.parametrize("initial, displayed", [("zh", "en"), ("en", "zh")])
@pytest.mark.parametrize("full", [True, False])
async def test_changing_only_the_avatar_keeps_both_languages_and_one_identity(
    runtime_paths_with_schema, monkeypatch, initial, displayed, full,
):
    repo = PersonaRepository(str(runtime_paths_with_schema.persona_registry_db_path))
    monkeypatch.setattr(personas, "_get_repo", lambda: repo)
    monkeypatch.setattr("magi.personality.communication.get_user_preference", lambda *_: displayed)
    app = FastAPI()
    app.include_router(_build_public_router(personas.personas_router, _PUBLIC_ROUTE_METHODS["personas"]),
                       prefix="/api/personas")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.post(f"/api/personas/seed?locale={initial}")).status_code == 200
        original = await repo.get_by_seed_slug("qihao")
        url = f"/api/personas/{original.persona_id}"
        visible = (await client.get(url)).json()["data"]
        new_config = {**visible["config"], "avatar": "my-face.svg"}
        edits = {"name": visible["name"], "config_json": json.dumps(new_config)} if full else {
            "avatar_path": "my-face.svg",
        }
        patch = {"expected_updated_at": visible["updated_at"], **edits}
        response = await client.put(url, json=patch)
        assert response.status_code == 200, response.text
        saved = response.json()["data"]
        assert saved["locale"] == displayed
        assert saved["config"] == new_config
        assert saved["updated_at"] > original.updated_at
        assert (await client.put(url, json=patch)).status_code == 409
        assert (await client.post(f"/api/personas/seed?locale={displayed}")).json()["created_ids"] == []
        assert (await client.get(url)).json()["data"] == saved
        record = await repo.get(original.persona_id)
        assert record.locale == initial
        assert record.identity_revision == original.identity_revision
        for language in ("zh", "en"):
            view = record.for_locale(language)
            assert view.avatar_path == "my-face.svg"
            assert view.config.to_dict() == {
                **original.for_locale(language).config.to_dict(), "avatar": "my-face.svg",
            }
