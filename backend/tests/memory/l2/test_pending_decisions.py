"""The product pending queue separates user decisions from optional observations."""

from contextlib import nullcontext
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from magi.api.routers.memory import dependencies, memory_router
from magi.api.routes import _PUBLIC_ROUTE_METHODS, _build_public_router


@pytest.mark.asyncio
async def test_pending_groups_are_current_self_only_before_pagination(l2_store_with_schema, monkeypatch):
    store = l2_store_with_schema
    monkeypatch.setattr(dependencies, "_resolve_unified_memory", lambda: SimpleNamespace(l2=store, memory_operation_guard=nullcontext))
    app = FastAPI()
    app.include_router(_build_public_router(memory_router, _PUBLIC_ROUTE_METHODS["memory"]))
    assertions = {}
    for trait in (
        "communication.address.preferred", "identity.birth_year", "preference.affinity",
        "communication.other", "health.expired", "communication.confirmed",
    ):
        assertions[trait] = await store.upsert_assertion_candidate({
            "entity_id": "user:other" if trait.endswith("other") else "user:local_user",
            "entity_type": "user",
            "trait_name": trait,
            "trait_value": "1995" if trait.startswith("identity") else "asuka",
            "confidence_score": 0.4,
            "evidence_events": [f"evt-{trait}"],
            "volatility_index": 0.2,
            "source_domain": "external_activity",
            "inference_depth": "direct",
            "validation_state": "tentative",
            "first_inferred_at": 1710000000.0,
            "last_validated_at": 1710000000.0,
            "expires_at": 1710000700.0 if trait.endswith("expired") else None,
            "temporal_scope": "stable",
        })
    await store.apply_user_feedback(assertion_id=assertions["communication.confirmed"], feedback="confirmed")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        decisions = []
        for offset in (0, 1):
            page = await client.get(
                f"/l2/assertions?pending_group=decision&offset={offset}&limit=1&include_inactive=true"
            )
            assert page.status_code == 200
            assert page.json()["total"] == 2
            decisions.extend(page.json()["items"])
        assert {row["trait_name"]: row["private"] for row in decisions} == {
            "communication.address.preferred": False,
            "identity.birth_year": True,
        }
        optional = (await client.get("/l2/assertions?pending_group=observation")).json()
        assert optional["total"] == 1
        assert optional["items"][0]["trait_name"] == "preference.affinity"
        assert (await client.get("/l2/assertions?pending_group=bad")).status_code == 422


@pytest.mark.parametrize("field", ["expires_at", "valid_to", "valid_from"])
@pytest.mark.parametrize("decision", ["confirmed", "rejected"])
async def test_stale_clock_rejects_pending_decisions_before_lifecycle_sweep(l2_store_with_schema, field, decision):
    import sqlite3
    import time

    from magi.memory.l2.corrections.service import MemoryCorrectionConflictError
    from memory.l2.test_profile_field_writes import _chat_address

    store = l2_store_with_schema
    aid = await store.upsert_assertion_candidate(_chat_address())
    loaded = await store.get_tom_assertion(assertion_id=aid)
    with sqlite3.connect(store.db_path) as db:
        when = time.time() + (60 if field == "valid_from" else -1)
        db.execute(f"UPDATE tom_trait_assertions SET {field} = ? WHERE assertion_id = ?", (when, aid))
    with pytest.raises(MemoryCorrectionConflictError):
        await store.apply_user_feedback(
            assertion_id=aid, feedback=decision, expected_updated_at=loaded["updated_at"],
        )
    assert not (await store.get_tom_assertion(assertion_id=aid))["user_feedback"]
