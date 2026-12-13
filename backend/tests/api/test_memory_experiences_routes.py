"""The retired memory API must not expose unconfirmed experience writes."""

from fastapi import FastAPI
from fastapi.testclient import TestClient

from magi.api.routers.memory.router import memory_router
from magi.api.routes import _PUBLIC_ROUTE_METHODS, _build_public_router


def test_experience_routes_have_no_legacy_aliases():
    app = FastAPI()
    app.include_router(
        _build_public_router(memory_router, _PUBLIC_ROUTE_METHODS["memory"]), prefix="/api/memory"
    )
    paths = app.openapi()["paths"]
    assert "/api/memory/search" in paths
    assert all("/l2/experience" not in path for path in paths)
    with TestClient(app) as client:
        for path in ("experiences", "experience-seeds", "experience-drafts"):
            assert client.get(f"/api/memory/l2/{path}").status_code == 404
            assert client.post(f"/api/memory/l2/{path}", json={}).status_code == 404
