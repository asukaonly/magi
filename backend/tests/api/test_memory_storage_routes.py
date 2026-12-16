"""Storage tools are exposed through the public router and never clear memory data."""

from contextlib import asynccontextmanager
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient

from magi.api.routers.memory import dependencies, memory_router
from magi.api.routes import _build_public_router, _PUBLIC_ROUTE_METHODS
from magi.memory.history_index import HistoryIndex, Window
from magi.memory.local_storage_usage import LocalMemoryStorageUsage


def _client():
    app = FastAPI()
    app.include_router(_build_public_router(memory_router, _PUBLIC_ROUTE_METHODS["memory"]), prefix="/api/memory")
    return TestClient(app)


def test_storage_inspection_and_cache_only_clear(tmp_path, monkeypatch):
    @asynccontextmanager
    async def guarded():
        yield

    db = tmp_path / "sensitive-path.db"
    db.write_bytes(b"original")
    index = HistoryIndex()
    epoch = index.generation
    index.publish(Window(0, None, 1, "owner", "device", None, None), [], 512)
    memory = SimpleNamespace(
        storage_usage=LocalMemoryStorageUsage((db,)), history_index=index, memory_operation_guard=guarded,
    )
    monkeypatch.setattr(dependencies, "_resolve_unified_memory", lambda: memory)
    client = _client()
    report = client.get("/api/memory/storage")
    assert report.status_code == 200 and "sensitive-path" not in report.text
    assert report.json()["cache"] == {"used_bytes": 512, "budget_bytes": index.limit}
    assert report.json()["disk"]["active"] == len(b"original")
    assert not report.json()["inspected"]
    report = client.get("/api/memory/storage", params={"inspect_pages": True})
    assert report.json()["inspected"] and report.json()["disk"]["active_pages"] is None
    result = client.delete("/api/memory/history-cache")
    assert result.status_code == 200
    assert result.json() == {"used_bytes": 0, "budget_bytes": index.limit}
    assert index.generation is not epoch and db.read_bytes() == b"original"


def test_missing_store_does_not_claim_zero_usage(monkeypatch):
    monkeypatch.setattr(dependencies, "_resolve_unified_memory", lambda: None)
    client = _client()
    assert client.get("/api/memory/storage").status_code == 503
    assert client.delete("/api/memory/history-cache").status_code == 503
