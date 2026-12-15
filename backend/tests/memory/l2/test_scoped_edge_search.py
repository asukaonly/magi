"""Governed vector recall across more than one page of relationship IDs."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from _shared.context_scope import context_scope
from magi.memory.embedding.embedding_service import EmbeddingResult
from magi.memory.embedding.sqlite_factory import SqliteVectorIndexFactory
from magi.memory.hybrid_retrieval.governed_l2_recall import GovernedL2RecallView
from magi.memory.hybrid_retrieval.grounding import (
    GroundedEntityCandidate,
    GroundedPredicateCandidate,
    L2GroundingPlan,
)
from magi.memory.hybrid_retrieval.l2_knowledge_retriever import retrieve_knowledge


@pytest.mark.asyncio
async def test_governed_edge_search_finds_old_edge_beyond_global_top_256(tmp_path, l2_store_with_schema):
    store = l2_store_with_schema
    factory = SqliteVectorIndexFactory(l1_db_path=str(tmp_path / "l1.db"), memory_db_path=store.db_path)
    index = factory.create("l2_edges")
    near = EmbeddingResult(model_name="controlled", dimension=2, vector=[1.0, 0.0])
    far = EmbeddingResult(model_name="controlled", dimension=2, vector=[0.8, 0.6])
    scope = context_scope(project="alpha")
    old = 1_600_000_000
    recent = old + 5 * 365 * 86400
    try:
        ids = []
        for i in range(258):
            at = recent if i < 256 else old
            ids.append(await store.upsert_knowledge_edge(
                subject_id="user:u1",
                subject_type="user",
                predicate="DISLIKES" if i == 257 else "LIKES",
                object_id=f"topic:{i}",
                object_type="topic",
                evidence_event_ids=[f"event-{i}"],
                confidence=0.8,
                observed_at=at,
                valid_from=at,
                source_type="conversation",
                extraction_method="explicit",
                scope=scope if i < 256 else None,
            ))
        await index.upsert_many([
            {"entity_id": key, "embedding": near if i < 256 else far, "metadata": {}}
            for i, key in enumerate(ids)
        ])
        await store.update_edge_embedding_status(triple_ids=ids)

        current = GovernedL2RecallView(store, context_scope=scope, effective_at=recent + 1)
        history = GovernedL2RecallView(
            store, context_scope=scope, effective_at=old + 100,
            effective_range=(old, old + 100), include_relationship_history=True,
        )
        global_only = GovernedL2RecallView(store, context_scope=None, effective_at=recent + 1)
        for view, predicate, expected in (
            (history, "LIKES", ids[256]),
            (global_only, "LIKES", ids[256]),
            (current, "DISLIKES", ids[257]),
        ):
            hits = await view.search_edges_by_embedding(
                vector_index=index, embedding=near, predicates=[predicate], limit=1,
            )
            assert [hit["triple_id"] for hit in hits] == [expected]

        # The caller can see the project but only owns the old edge's source.
        l1 = SimpleNamespace(filter_ids_by_user=AsyncMock(return_value=["event-256"]))
        rows = await retrieve_knowledge(
            L2GroundingPlan(
                subject_scope="explicit",
                subject_candidates=[GroundedEntityCandidate("user:u1", "user", "sample", 1.0)],
                predicate_candidates=[GroundedPredicateCandidate("LIKES")],
            ),
            current,
            embedding_service=SimpleNamespace(embed_text=AsyncMock(return_value=near)),
            edge_vector_index=index,
            l1_store=l1,
            user_id="u1",
            limit=1,
        )
        assert [row["triple_id"] for row in rows] == [ids[256]]
        assert "edge_vector" in rows[0]["_channels"]
    finally:
        await factory.close()
