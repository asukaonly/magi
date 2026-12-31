from __future__ import annotations

import sqlite3
from contextlib import closing
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from _shared.memory_stores import build_memory_store
from magi.api.routes import _PUBLIC_ROUTE_METHODS, _build_public_router
from magi.api.routers.memory import memory_router


@pytest.fixture
def dashboard(runtime_paths_with_schema, monkeypatch):
    paths = runtime_paths_with_schema
    memory = build_memory_store(
        l1_db_path=str(paths.l1_memory_db_path), memory_db_path=str(paths.memory_db_path),
        persist_dir=str(paths.memory_dir),
    )
    monkeypatch.setattr("magi.api.routers.memory.dependencies._resolve_unified_memory", lambda: memory)
    app = FastAPI()
    app.include_router(_build_public_router(memory_router, _PUBLIC_ROUTE_METHODS["memory"]), prefix="/api/memory")
    with TestClient(app) as client:
        yield client, memory


def _candidate(value, trait="preferred_language"):
    return {
        "entity_id": "user:local_user",
        "entity_type": "user",
        "trait_family": "technical_profile",
        "trait_name": trait,
        "trait_value": value,
        "confidence_score": 0.4,
        "evidence_events": ["event-" + value],
        "volatility_index": 0.2,
        "source_domain": "user_authored",
        "inference_depth": "explicit",
        "validation_state": "tentative",
        "first_inferred_at": 1710000000.0,
        "last_validated_at": 1710000000.0,
        "target_scope": "entity_bound",
        "target_entity_id": "topic:language",
        "target_entity_type": "topic",
        "temporal_scope": "stable",
        "decay_policy": "evidence_only",
        "decay_anchor_at": 1710000000.0,
    }


async def test_memory_dashboard_reports_statistics_sources_and_pending(dashboard, monkeypatch):
    client, memory = dashboard
    await memory.l2.initialize()
    monkeypatch.setattr("magi.api.routers.memory.dashboard_routes._start_of_local_today", lambda: 1710000000.0)
    expected = {
        await memory.l2.upsert_assertion_candidate(_candidate("Ada", "communication.address.preferred")),
        await memory.l2.upsert_assertion_candidate(_candidate("short", "communication.style.length")),
    }
    await memory.l2.upsert_assertion_candidate(_candidate("Rust"))
    await memory.l2.upsert_assertion_candidate({
        **_candidate("Old", "interest.old"), "first_inferred_at": 1700000000.0,
    })

    async def summarize_event_sources(**kwargs):
        assert kwargs["cognition_eligible"] is True
        assert kwargs["exclude_retention_class"] == "disposable"
        return [
            {
                "source": "chrome-history",
                "event_count": 9,
                "avg_importance": 0.6,
                "min_timestamp": 1710000000.0,
                "max_timestamp": 1710003600.0,
            },
            {
                "source": "chat",
                "event_count": 3,
                "avg_importance": 0.8,
                "min_timestamp": 1710000100.0,
                "max_timestamp": 1710000200.0,
            },
        ]

    def get_l2_pipeline_stats():
        return {
            "is_running": True,
            "reconcile_enqueued": 6,
            "reconcile_completed": 2,
            "reconcile_failed": 1,
            "snapshot_enqueued": 4,
            "snapshot_completed": 1,
            "snapshot_failed": 0,
        }

    async def get_l2_projection_backlog():
        return {"pending": 5, "claimed": 2, "completed": 8, "failed": 1}
    monkeypatch.setattr(memory, "get_l2_pipeline_stats", get_l2_pipeline_stats)
    monkeypatch.setattr(memory, "get_l2_projection_backlog", get_l2_projection_backlog)
    monkeypatch.setattr(memory.l1, "count_events", AsyncMock(side_effect=lambda **kw: 4 if kw else 12))
    monkeypatch.setattr(memory.l1, "summarize_event_sources", summarize_event_sources)
    monkeypatch.setattr(memory.l3, "count_summaries", AsyncMock(side_effect=lambda **kw: 2 if kw else 5))
    monkeypatch.setattr(memory.l4, "count_skills", AsyncMock(return_value=1))
    monkeypatch.setattr(memory.l1, "get_statistics", lambda: {})
    monkeypatch.setattr(memory.l4, "get_statistics", lambda: {})
    monkeypatch.setattr(memory.l3, "get_statistics", lambda: {
        "embedding_queue_size": 3, "embedding_worker_running": True,
        "vector_enabled": True, "async_embeddings": True,
    })
    monkeypatch.setattr(
        "magi.api.routers.memory.statistics.get_memory_ingestion_statistics",
        lambda: {"events_received": 12, "events_processed": 11, "events_skipped": 1},
    )

    response = client.get("/api/memory/dashboard", params={"pending_limit": 4})

    assert response.status_code == 200
    body = response.json()
    assert body["statistics"]["stored_records"] == 22
    assert client.get("/api/memory/statistics").json()["l2"] == body["statistics"]["l2"]
    assert client.get("/api/memory/l2/pending").json() == {"is_running": True, **body["processing_backlog"]["l2"]}
    assert body["statistics"]["integration"]["events_processed"] == 11
    assert body["deltas"] == {
        "today": {
            "stored_records": 9,
            "l1_events": 4,
            "l2_assertions": 3,
            "l3_summaries": 2,
            "disk_usage_bytes": None,
        }
    }
    assert body["source_counts"][0] == {
        "source": "chrome-history",
        "event_count": 9,
        "avg_importance": 0.6,
        "first_event_at": 1710000000.0,
        "last_event_at": 1710003600.0,
    }
    assert body["attention"]["pending_assertions"] == 2
    assert body["pending_assertions"]["total"] == 2
    items = body["pending_assertions"]["items"]
    assert {item["assertion_id"] for item in items} == expected
    assert all(item["display_text"] for item in items)
    page = client.get("/api/memory/dashboard", params={"pending_limit": 1, "pending_offset": 1}).json()
    assert page["pending_assertions"] == {"total": 2, "limit": 1, "offset": 1, "items": items[1:]}
    background = client.get("/api/memory/background/pending").json()
    assert body["processing_backlog"] == {**background, "total_pending": 16}
    assert body["processing_backlog"] == {
        "post_turn": None,
        "all_idle": False,
        "total_pending": 16,
        "l2": {
            "extract_pending": 7,
            "extract_active": 0,
            "reconcile_pending": 3,
            "reconcile_active": 0,
            "snapshot_pending": 3,
            "snapshot_active": 0,
            "projection_pending": 5,
            "projection_claimed": 2,
            "projection_failed": 1,
        },
        "l2_edge_embeddings": {
            "pending": 0,
        },
        "l1_embeddings": {
            "pending": 0,
            "queued": 0,
            "active": 0,
            "worker_running": False,
            "vector_enabled": False,
            "async_embeddings": False,
        },
        "l3_embeddings": {
            "pending": 3,
            "queued": 3,
            "active": 0,
            "worker_running": True,
            "vector_enabled": True,
            "async_embeddings": True,
        },
        "l4_embeddings": {
            "pending": 0,
            "queued": 0,
            "active": 0,
            "worker_running": False,
            "vector_enabled": False,
            "async_embeddings": False,
        },
    }


async def test_dashboard_filters_observations_private_and_inactive_rows_before_pagination(dashboard):
    client, memory = dashboard
    store = memory.l2
    db_path = store.db_path
    await store.initialize()
    old_id = await store.upsert_assertion_candidate(_candidate("Python"))
    with closing(sqlite3.connect(db_path)) as db, db:
        db.execute(
            "UPDATE tom_trait_assertions SET status='superseded', validation_state='contradicted' WHERE assertion_id=?",
            (old_id,),
        )
    current_id = await store.upsert_assertion_candidate(_candidate("Rust"))
    pending_id = await store.upsert_assertion_candidate(_candidate("Ada", "communication.address.preferred"))
    other_id = await store.upsert_assertion_candidate({
        **_candidate("Grace", "communication.address.preferred"), "entity_id": "user:other",
    })
    optional_ids = {
        await store.upsert_assertion_candidate(_candidate(f"Go-{index}", f"interest.{index}"))
        for index in range(10)
    }
    private_id = await store.upsert_assertion_candidate(_candidate("1995", "identity.birth_year"))
    with closing(sqlite3.connect(db_path)) as db, db:
        db.execute(
            "UPDATE tom_trait_assertions SET superseded_by=? WHERE assertion_id=?",
            (current_id, old_id),
        )
        db.execute(
            "UPDATE tom_trait_assertions SET status='stable', validation_state='stable' WHERE assertion_id=?",
            (current_id,),
        )
        db.execute(
            "UPDATE tom_trait_assertions SET validation_state='contradicted' WHERE assertion_id=?",
            (private_id,),
        )
    historical = await store.list_tom_assertions(
        validation_states=["tentative", "contradicted"],
        include_inactive=True,
        include_expired=False,
        limit=20,
    )
    assert {row["assertion_id"] for row in historical} == {old_id, pending_id, private_id, other_id, *optional_ids}
    response = client.get("/api/memory/dashboard", params={"pending_limit": 1})
    assert client.get("/api/memory/l2/assertions?pending_group=decision").json()["total"] == 2
    with closing(sqlite3.connect(db_path)) as db, db:
        db.execute("UPDATE tom_trait_assertions SET validation_state='stable' WHERE assertion_id=?", (pending_id,))
    after = client.get("/api/memory/dashboard", params={"pending_limit": 8}).json()
    assert after["attention"]["pending_assertions"] == 0
    assert after["pending_assertions"]["items"] == []
    assert after["pending_assertions"]["total"] == 0
    assert response.status_code == 200
    pending = response.json()["pending_assertions"]
    assert pending["total"] == 1
    assert [item["assertion_id"] for item in pending["items"]] == [pending_id]
    assert pending["items"][0].get("conflict_context") is None


async def test_live_backlog_is_shared_by_public_readers(dashboard):
    client, memory = dashboard
    await memory.l2.enqueue_projection_job(event_id="pending", source="chat", event_type="UserMessage")
    pending = client.get("/api/memory/l2/pending").json()
    assert pending["projection_pending"] == pending["extract_pending"] == 1
    assert client.get("/api/memory/l2/statistics").json()["projection_backlog"]["pending"] == 1
    background = client.get("/api/memory/background/pending").json()
    assert background["l2"]["projection_pending"] == 1
    assert not background["all_idle"]
    assert client.get("/api/memory/dashboard").json()["processing_backlog"] == {
        **background, "total_pending": 1,
    }


def test_disabled_layers_have_no_backlog(dashboard, monkeypatch):
    client, _ = dashboard
    disabled = build_memory_store(
        enable_l0=False, enable_l1=False, enable_l2=False, enable_l3=False, enable_l4=False,
    )
    monkeypatch.setattr("magi.api.routers.memory.dependencies._resolve_unified_memory", lambda: disabled)
    body = client.get("/api/memory/dashboard").json()
    assert body["statistics"]["stored_records"] == body["processing_backlog"]["total_pending"] == 0
    assert not body["pending_assertions"]["items"]
    assert client.get("/api/memory/l2/pending").json()["is_running"] is False


def test_missing_backlog_reader_does_not_claim_an_empty_queue(dashboard, monkeypatch):
    client, _ = dashboard
    monkeypatch.delattr("magi.memory.store_l2_operations.UnifiedMemoryL2OperationsMixin.get_l2_edge_embedding_backlog")
    for endpoint in ("background/pending", "dashboard"):
        with pytest.raises(AttributeError, match="get_l2_edge_embedding_backlog"):
            client.get("/api/memory/" + endpoint)
