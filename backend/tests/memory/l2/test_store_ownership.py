"""Cognition domain operations can run independently of the public facade."""

from unittest.mock import AsyncMock

import pytest

from magi.memory.l2.retrieval.relationships import RelationshipQueries
from magi.memory.l2.storage.database import CognitionDatabase
from magi.memory.l2.store import L2CognitionStore


def test_cognition_facade_composes_domain_owners(tmp_path) -> None:
    store = L2CognitionStore(db_path=str(tmp_path / "l2.db"))

    assert L2CognitionStore.__bases__ == (object,)
    assert store.list_grounded_claims == store.claims.list_grounded_claims
    assert store.complete_projection_jobs == store.projection_jobs.complete_projection_jobs
    assert store.forget_source_events == store.source_forgetting.forget_source_events


@pytest.mark.asyncio
async def test_relationship_reader_only_requires_initialized_database(l2_store_with_schema) -> None:
    store = l2_store_with_schema
    await store.upsert_knowledge_edge(
        subject_id="user:u1",
        subject_type="user",
        predicate="LIKES",
        object_id="topic:jazz",
        object_type="topic",
        evidence_event_ids=["event-jazz"],
        confidence=0.8,
        observed_at=100.0,
        source_type="conversation",
    )
    initialize = AsyncMock()
    reader = RelationshipQueries(CognitionDatabase(store.db_path, initialize))

    rows = await reader.list_current_relationships(subject_id="user:u1")

    initialize.assert_awaited_once_with()
    assert [(row["object_id"], row["evidence_event_ids"]) for row in rows] == [
        ("topic:jazz", ["event-jazz"]),
    ]
