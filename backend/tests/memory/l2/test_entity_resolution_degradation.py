"""Tests for optional L2 entity-resolution degradation."""

from __future__ import annotations

import pytest

from magi.memory.l2.entities.catalog import L2EntityCatalog
from magi.memory.l2.llm_json_client import L2InvalidJsonResponseError
from magi.memory.l2.models import L2Phase1Result


class _FailingLLMService:
    async def resolve_entities_batch(self, **_kwargs):  # type: ignore[no-untyped-def]
        raise L2InvalidJsonResponseError("invalid entity resolution JSON")


@pytest.mark.asyncio
async def test_entity_resolution_json_failure_stays_unresolved(tmp_path) -> None:
    from memory.l2.test_pipeline import _make_memory_event
    from magi.memory.l2.pipeline import L2Pipeline

    catalog = L2EntityCatalog(db_path=str(tmp_path / "memory.db"), vector_enabled=False)
    await catalog.upsert_entity(entity_id="acme", canonical_name="AcmeX", entity_type="organization")
    resolver = L2Pipeline(None, entity_catalog=catalog, llm_service=_FailingLLMService())
    event = _make_memory_event(
        event_id="evt-acmex",
        content="我最近在关注 AcmeX",
    )
    phase1_result = L2Phase1Result.from_dict(
        {
            "entities": [
                {
                    "referent_kind": "entity",
                    "surface": "AcmeX",
                    "normalized_name": "AcmeX",
                    "entity_type": "organization",
                    "specificity": "concrete",
                    "confidence": 0.95,
                }
            ],
            "fact_claims": [],
            "resolved_refs": [],
        }
    )

    mentions = await resolver.entities.resolve_phase1_entities(
        event,
        phase1_result,
        evidence_event_ids=[event.event_id],
        evidence_events=[event],
    )

    assert len(mentions) == 1
    assert mentions[0].resolved_entity_id is None
    assert mentions[0].evidence_event_ids == [event.event_id]
    assert [row["entity_id"] for row in await catalog.list_entities()] == ["acme"]
    assert phase1_result.diagnostics["degraded_stages"] == ["entity_resolution"]
