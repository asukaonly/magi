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


def test_semantic_inventory_requires_deep_read_and_never_returns_content(tmp_path, monkeypatch):
    from contextlib import closing
    import sqlite3

    @asynccontextmanager
    async def guarded():
        yield

    db = tmp_path / "l1.db"
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.executescript("""
            CREATE TABLE fact_events(id INTEGER PRIMARY KEY,event_id TEXT,memory_domain INTEGER,
                content TEXT,deleted_at REAL);
            INSERT INTO fact_events VALUES(1,'private-key',1,'private-body',NULL);
            CREATE TABLE l1_event_chunks(event_id TEXT);
        """)
    reader = LocalMemoryStorageUsage((db,), events=db, archive=tmp_path / "archive", dimension=lambda: 768)
    memory = SimpleNamespace(storage_usage=reader, history_index=HistoryIndex(), memory_operation_guard=guarded)
    monkeypatch.setattr(dependencies, "_resolve_unified_memory", lambda: memory)
    client = _client()
    assert client.get("/api/memory/storage").json()["disk"]["semantic"] is None
    result = client.get("/api/memory/storage?inspect_pages=true")
    assert result.status_code == 200 and "private-" not in result.text
    counts = result.json()["disk"]["semantic"]
    assert counts["active_events"] == counts["active_chunk_floor"] == 1 and counts["active_chunks"] == 0
    assert counts["estimated_vector_bytes"] == 768 * 4
