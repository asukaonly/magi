"""Shared real L1 with filtered timeline routes and an isolated note store."""

from dataclasses import replace

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
import pytest
import pytest_asyncio

from magi.api.routers.memory import dependencies
from magi.api.routers.timeline import timeline_router
from magi.api.routes import _PUBLIC_ROUTE_METHODS, _build_public_router
from magi.identity import CANONICAL_LOCAL_USER
from magi.memory.manual_entries import (
    ManualEntryAssetStore,
    ManualEntryL1Projector,
    ManualEntryStore,
)
from magi.memory.manual_entries.application import ManualEntryDependencies
from memory.test_durable_forgetting import _build_memory, _event

MONTH = {"month": "2024-07", "timezone": "Asia/Shanghai"}
CHAT = dict(MONTH, include_chat=True)
MESSAGE = {"session_id": "session-1", "message_id": "message-first"}


@pytest_asyncio.fixture
async def album(tmp_path, monkeypatch):
    memory = _build_memory(tmp_path)
    await memory.initialize(start_workers=False)
    monkeypatch.setattr(dependencies, "_resolve_unified_memory", lambda: memory)
    app = FastAPI()
    app.include_router(_build_public_router(timeline_router, _PUBLIC_ROUTE_METHODS["timeline"]))
    try:
        for key, content, metadata in (
            ("first", "a cup of coffee", {}),
            ("second", "there was a cat", {}),
            ("private", "restricted note", {"exclude_from_llm": True, "local_only": True}),
        ):
            await memory.l1.store(
                replace(
                    _event(
                        key, turn_id="turn-" + key, message_id="message-" + key, content=content
                    ),
                    user_id=CANONICAL_LOCAL_USER,
                    metadata_json=metadata,
                )
            )
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test/",
            headers={"x-magi-client-id": "local-owner"},
        ) as client:
            yield client, memory
    finally:
        await memory.shutdown()


REFLECTION = {"event_id": "first", "entry_id": "me-reflection", "text": "We still own that cup."}


@pytest.fixture
def note_services(album, tmp_path, monkeypatch):
    _, memory = album
    services = ManualEntryDependencies(
        ManualEntryStore(db_path=memory.memory_db_path),
        ManualEntryAssetStore(media_root=tmp_path / "media"),
        ManualEntryL1Projector(memory=memory),
        None,
        None,
        memory,
    )
    monkeypatch.setattr("magi.api.routers.timeline_reflections._resolve_service", lambda: services)
    return services
