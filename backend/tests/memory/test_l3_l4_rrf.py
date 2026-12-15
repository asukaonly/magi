"""Integration tests for L3/L4 triple-path RRF handlers.

Uses real L3SummaryStore / L4ProceduralMemoryStore with FTS5 (no vector)
to verify that BM25 + keyword paths and RRF fusion work end-to-end.
"""

from __future__ import annotations

import json
import time

import aiosqlite
import pytest

from magi.memory.hybrid_retrieval.handlers import L3Handler, L4Handler
from magi.memory.hybrid_retrieval.models import (
    L3Conditions,
    L4Conditions,
    RetrievalConfig,
    TimeRange,
)
from magi.memory.l3.summary_store import L3SummaryStore
from magi.memory.l4.procedural_memory import L4ProceduralMemoryStore
from magi.memory.hybrid_retrieval.fts_utils import tokenize_for_fts


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


async def _seed_summary(store: L3SummaryStore, **overrides) -> dict:
    """Insert a summary directly via _store_summary."""
    now = time.time()
    summary = {
        "summary_id": overrides.get("summary_id", "sum-001"),
        "summary_type": overrides.get("summary_type", "daily"),
        "summary_category": overrides.get("summary_category", "general"),
        "period_start": overrides.get("period_start", now - 86400),
        "period_end": overrides.get("period_end", now),
        "content": overrides.get("content", "test summary content"),
        "key_topics": overrides.get("key_topics", []),
        "key_entities": overrides.get("key_entities", []),
        "sentiment_summary": overrides.get("sentiment_summary", "neutral"),
        "source_event_ids": overrides.get("source_event_ids", []),
        "source_event_count": overrides.get("source_event_count", 0),
        "importance_aggregate": overrides.get("importance_aggregate", 0.5),
        "event_type_distribution": overrides.get("event_type_distribution", {}),
        "generated_by_model": overrides.get("generated_by_model", "test"),
        "generation_prompt": overrides.get("generation_prompt", ""),
        "generation_reason": overrides.get("generation_reason", "test"),
        "created_at": overrides.get("created_at", now),
        "updated_at": overrides.get("updated_at", now),
    }
    await store._store_summary(summary)
    return summary


async def _seed_skill(store: L4ProceduralMemoryStore, **overrides) -> None:
    """Insert a skill directly via SQL + FTS sync."""
    now = time.time()
    skill_id = overrides.get("skill_id", "sk-001")
    skill_name = overrides.get("skill_name", "test_skill")
    skill_category = overrides.get("skill_category", "general")
    optimized_prompt = overrides.get("optimized_prompt", None)

    async with aiosqlite.connect(store.db_path) as db:
        await db.execute(
            """
            INSERT OR REPLACE INTO procedural_skills(
                skill_id, skill_name, skill_category, skill_type,
                proficiency, total_attempts, success_count, failure_count,
                success_rate, source_event_ids, created_at, updated_at,
                optimized_prompt, circuit_breaker_state,
                circuit_breaker_failure_count, circuit_breaker_success_count
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                skill_id,
                skill_name,
                skill_category,
                overrides.get("skill_type", "tool"),
                overrides.get("proficiency", 0.5),
                overrides.get("total_attempts", 1),
                overrides.get("success_count", 1),
                overrides.get("failure_count", 0),
                overrides.get("success_rate", 1.0),
                json.dumps(overrides.get("source_event_ids", [])),
                overrides.get("created_at", now),
                overrides.get("updated_at", now),
                optimized_prompt,
                "closed",
                0,
                0,
            ),
        )
        # Sync FTS
        fts_content = f"{skill_name} {skill_category} {optimized_prompt or ''}"
        tokenized = tokenize_for_fts(fts_content)
        await db.execute("DELETE FROM l4_skills_fts WHERE skill_id = ?", (skill_id,))
        await db.execute(
            "INSERT INTO l4_skills_fts(skill_id, content) VALUES (?, ?)",
            (skill_id, tokenized),
        )
        await db.commit()


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def l3_store(tmp_path):
    return L3SummaryStore(db_path=str(tmp_path / "l3.db"), vector_enabled=False)


@pytest.fixture
def l4_store(tmp_path):
    return L4ProceduralMemoryStore(db_path=str(tmp_path / "l4.db"), vector_enabled=False)


# ---------------------------------------------------------------------------
# L3Handler triple-path integration tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
class TestL3HandlerTriplePath:
    @pytest.mark.parametrize(
        "query,positive,negative",
        [
            ("Python", "Python programming best practices", "JavaScript frontend development"),
            ("机器学习", "机器学习模型训练优化方案", "前端组件开发框架设计"),
        ],
        ids=["latin", "chinese"],
    )
    async def test_lexical_search_returns_only_matching_records(
        self, l3_store, query, positive, negative
    ):
        await l3_store.initialize()
        await _seed_summary(l3_store, summary_id="match", content=positive)
        await _seed_summary(l3_store, summary_id="control", content=negative)
        results = await L3Handler(l3_store).execute(L3Conditions(content_query=query, limit=10))
        assert [item["summary_id"] for item in results] == ["match"]

    async def test_empty_query_returns_empty(self, l3_store: L3SummaryStore) -> None:
        await l3_store.initialize()
        await _seed_summary(l3_store, content="some content")

        handler = L3Handler(l3_store)
        conds = L3Conditions(content_query="")
        results = await handler.execute(conds)
        assert results == []

    async def test_limit_respected(self, l3_store: L3SummaryStore) -> None:
        await l3_store.initialize()
        for i in range(10):
            await _seed_summary(l3_store, summary_id=f"s-{i:03d}", content=f"shared keyword topic {i}")

        handler = L3Handler(l3_store)
        conds = L3Conditions(content_query="shared keyword", limit=3)
        results = await handler.execute(conds)
        assert len(results) == 3
        assert len({item["summary_id"] for item in results}) == 3
        assert {item["summary_id"] for item in results} <= {f"s-{i:03d}" for i in range(10)}

    async def test_summary_type_filter(self, l3_store: L3SummaryStore) -> None:
        await l3_store.initialize()
        await _seed_summary(l3_store, summary_id="s-daily", summary_type="daily", content="daily report analysis")
        await _seed_summary(l3_store, summary_id="s-weekly", summary_type="weekly", content="weekly report analysis")

        handler = L3Handler(l3_store)
        conds = L3Conditions(content_query="report analysis", summary_types=["daily"], limit=10)
        results = await handler.execute(conds)

        ids = [r["summary_id"] for r in results]
        assert "s-daily" in ids
        # weekly should be filtered out by summary_type
        assert "s-weekly" not in ids

    async def test_summary_category_is_soft_preference_not_hard_filter(
        self, l3_store: L3SummaryStore
    ) -> None:
        """A mismatched ``summary_category`` must not drop matching content."""
        await l3_store.initialize()
        await _seed_summary(
            l3_store,
            summary_id="s-state",
            summary_type="insight",
            summary_category="state_change",
            content="stress pattern remained elevated",
        )
        await _seed_summary(
            l3_store,
            summary_id="s-trend",
            summary_type="insight",
            summary_category="trend_shift",
            content="stress pattern shifted toward recovery",
        )

        handler = L3Handler(l3_store)
        conds = L3Conditions(
            content_query="stress pattern",
            summary_types=["insight"],
            summary_categories=["state_change"],
            limit=10,
        )
        results = await handler.execute(conds)

        ids = [r["summary_id"] for r in results]
        assert "s-state" in ids
        assert "s-trend" in ids
        assert ids[0] == "s-state"

    async def test_time_range_filter(self, l3_store: L3SummaryStore) -> None:
        base = 1700000000.0
        await l3_store.initialize()
        await _seed_summary(
            l3_store, summary_id="s-old",
            content="old period summary data",
            period_start=base, period_end=base + 100,
        )
        await _seed_summary(
            l3_store, summary_id="s-new",
            content="new period summary data",
            period_start=base + 1000, period_end=base + 2000,
        )

        handler = L3Handler(l3_store)
        conds = L3Conditions(content_query="summary data", limit=10)
        tr = TimeRange(start=base + 500, end=base + 3000)
        results = await handler.execute(conds, tr)

        ids = [r["summary_id"] for r in results]
        assert "s-new" in ids
        assert "s-old" not in ids

    async def test_period_precedes_every_summary_candidate_limit(self, tmp_path):
        from memory.l3.test_summary_store import _BatchTrackingEmbeddingService

        store = L3SummaryStore(
            db_path=str(tmp_path / "period.db"),
            embedding_service=_BatchTrackingEmbeddingService(),
            async_embeddings=False,
        )
        await store.initialize()
        try:
            for i in range(69):
                await _seed_summary(
                    store, summary_id=f"item-{i}", period_start=i, period_end=i + 1,
                    updated_at=i, content="special prior record for planning" if not i else "career special",
                    source_event_ids=[f"event-{i}"], source_event_count=1,
                )
            ranked = await store.vector_search(query="career", limit=69)
            assert len(ranked) == 69 and ranked[-1]["summary_id"] == "item-0"

            # This date includes zero. Neither the lexical nor the semantic
            # path may spend its first slot on a newer summary.
            period = (None, 0.0)
            assert await store.keyword_search(query="special", period=period, limit=1) == ["item-0"]
            matches = await store.bm25_search("special", period=period, limit=1)
            assert [key for key, _ in matches] == ["item-0"]
            output = await L3Handler(store).execute(
                L3Conditions(content_query="career", limit=1), time_range=TimeRange(end=0.0),
            )
            assert [row["summary_id"] for row in output] == ["item-0"]
            assert await store.vector_search(query="career", period=(70.0, None), limit=1) == []
        finally:
            await store.shutdown()

    async def test_summary_chunks_share_one_parent_slot(self, tmp_path):
        from memory.l3.test_summary_store import _BatchTrackingEmbeddingService

        store = L3SummaryStore(
            db_path=str(tmp_path / "chunked.db"),
            embedding_service=_BatchTrackingEmbeddingService(),
            async_embeddings=False,
        )
        await store.initialize()
        try:
            for key, text in [("long", "career " * 1500), ("short", "planning note")]:
                await _seed_summary(
                    store, summary_id=key, content=text, source_event_ids=[key], source_event_count=1,
                )
            rows = await store.vector_search(query="career", limit=2)
            assert [row["summary_id"] for row in rows] == ["long", "short"]
            assert rows[0]["embedding_chunk_count"] > 10
            assert len(rows[0]["matched_chunks"]) > 1
        finally:
            await store.shutdown()

    async def test_no_match_returns_empty(self, l3_store: L3SummaryStore) -> None:
        await l3_store.initialize()
        await _seed_summary(l3_store, content="hello world")

        handler = L3Handler(l3_store)
        conds = L3Conditions(content_query="quantumphysics", limit=10)
        results = await handler.execute(conds)
        assert results == []


# ---------------------------------------------------------------------------
# L4Handler triple-path integration tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
class TestL4HandlerTriplePath:
    @pytest.mark.parametrize(
        "query,positive,negative",
        [("deploy", "deploy_service", "run_tests"), ("机器学习", "机器学习训练", "前端开发")],
        ids=["latin", "chinese"],
    )
    async def test_lexical_search_returns_only_matching_records(
        self, l4_store, query, positive, negative
    ):
        await l4_store.initialize()
        await _seed_skill(l4_store, skill_id="match", skill_name=positive)
        await _seed_skill(l4_store, skill_id="control", skill_name=negative)
        results = await L4Handler(l4_store).execute(L4Conditions(content_query=query, limit=10))
        assert [item["skill_id"] for item in results] == ["match"]

    async def test_empty_query_returns_empty(self, l4_store: L4ProceduralMemoryStore) -> None:
        await l4_store.initialize()
        await _seed_skill(l4_store, skill_name="some_skill")

        handler = L4Handler(l4_store)
        conds = L4Conditions(content_query="")
        results = await handler.execute(conds)
        assert results == []

    async def test_limit_respected(self, l4_store: L4ProceduralMemoryStore) -> None:
        await l4_store.initialize()
        for i in range(10):
            await _seed_skill(
                l4_store,
                skill_id=f"sk-{i:03d}",
                skill_name=f"shared_operation_{i}",
                skill_category="common",
            )

        handler = L4Handler(l4_store)
        conds = L4Conditions(content_query="shared_operation", limit=3)
        results = await handler.execute(conds)
        assert len(results) == 3
        assert len({item["skill_id"] for item in results}) == 3
        assert {item["skill_id"] for item in results} <= {f"sk-{i:03d}" for i in range(10)}

    async def test_no_match_returns_empty(self, l4_store: L4ProceduralMemoryStore) -> None:
        await l4_store.initialize()
        await _seed_skill(l4_store, skill_name="hello_world")

        handler = L4Handler(l4_store)
        conds = L4Conditions(content_query="quantumphysics", limit=10)
        results = await handler.execute(conds)
        assert results == []


    async def test_keyword_matches_optimized_prompt(self, l4_store: L4ProceduralMemoryStore) -> None:
        await l4_store.initialize()
        await _seed_skill(
            l4_store, skill_id="sk-1",
            skill_name="generic_tool",
            skill_category="misc",
            optimized_prompt="Kubernetes cluster management and scaling",
        )

        handler = L4Handler(l4_store)
        conds = L4Conditions(content_query="Kubernetes", limit=10)
        results = await handler.execute(conds)

        ids = [r["skill_id"] for r in results]
        assert "sk-1" in ids

    async def test_config_weights_reverse_competing_rankings_with_real_hydration(
        self, l4_store, monkeypatch
    ):
        from unittest.mock import AsyncMock

        await l4_store.initialize()
        for skill_id in ["bm25-first", "keyword-first"]:
            await _seed_skill(
                l4_store,
                skill_id=skill_id,
                skill_name=f"shared_operation_{skill_id}",
                created_at=1700000000.0,
                updated_at=1700000000.0,
            )
        bm25 = AsyncMock(return_value=[("bm25-first", 2.0), ("keyword-first", 1.0)])
        keyword = AsyncMock(return_value=["keyword-first", "bm25-first"])
        monkeypatch.setattr(l4_store, "bm25_search", bm25)
        monkeypatch.setattr(l4_store, "keyword_search", keyword)
        orders = []
        for weights in [(2.0, 0.1), (0.1, 2.0)]:
            config = RetrievalConfig(rrf_weight_bm25=weights[0], rrf_weight_keyword=weights[1])
            results = await L4Handler(l4_store, config=config).execute(
                L4Conditions(content_query="shared_operation", limit=2)
            )
            orders.append([item["skill_id"] for item in results])
            assert {item["skill_name"] for item in results} == {"shared_operation_bm25-first", "shared_operation_keyword-first"}
        assert orders == [["bm25-first", "keyword-first"], ["keyword-first", "bm25-first"]]
        assert bm25.await_count == keyword.await_count == 2


@pytest.mark.asyncio
async def test_source_filters_refill_summary_and_skill_paths_before_fusion(tmp_path):
    from dataclasses import replace

    from magi.memory.hybrid_retrieval.models import LayerQueryPlan, RetrievalPayload, RetrievalQuery
    from magi.memory.hybrid_retrieval.service import HybridRetrievalService
    from memory.l3.test_summary_store import _BatchTrackingEmbeddingService
    from memory.test_durable_forgetting import _build_memory, _event

    memory = _build_memory(tmp_path)
    summaries = L3SummaryStore(
        db_path=str(tmp_path / "ranked.db"),
        embedding_service=_BatchTrackingEmbeddingService(),
        async_embeddings=False,
    )
    await memory.initialize(start_workers=False)
    await summaries.initialize()
    try:
        await memory.l1.store(_event("private"))
        await memory.l1.store(replace(_event("manual"), source="manual_entry"))
        for i in range(66):
            refs = ["private" if i else "manual"]
            await _seed_summary(
                summaries, summary_id=f"summary-{i}", period_start=i, period_end=i + 1,
                content="career" if i else "planning", source_event_ids=refs, source_event_count=1,
            )
            await _seed_skill(
                memory.l4, skill_id=f"skill-{i}", skill_name=f"deploy_{i}",
                optimized_prompt="deploy deploy" if i else "a much longer note about a procedure",
                source_event_ids=refs, updated_at=i,
            )

        # The display sample omits a previous attempt from another source.
        for key in ("mixed", "missing"):
            await _seed_skill(
                memory.l4, skill_id=key, skill_name=f"deploy_{key}", optimized_prompt="deploy deploy",
                source_event_ids=["manual"], total_attempts=2,
            )
        async with aiosqlite.connect(memory.l4.db_path) as db:
            await db.execute(
                "INSERT INTO l4_skill_event_links(skill_id, event_id, created_at) VALUES ('mixed', 'private', 0)"
            )
            await db.commit()

        service = HybridRetrievalService(memory)
        service._l3 = L3Handler(summaries)
        plans = [
            LayerQueryPlan("L3", L3Conditions(content_query="career", limit=1)),
            LayerQueryPlan("L4", L4Conditions(content_query="deploy", limit=2), time_range=TimeRange(end=0.0)),
        ]

        async def recall(source: str) -> RetrievalPayload:
            result = RetrievalPayload()
            await service._execute_and_merge_plans(
                plans, result, l1=service._l1,
                request=RetrievalQuery(query="career deploy", user_id="u1", is_local_llm=True, source_filters=[source]),
            )
            return result

        selected = await recall("manual_entry")
        assert [row["summary_id"] for row in selected.l3_reflections] == ["summary-0"]
        assert [row["skill_id"] for row in selected.l4_procedures] == ["skill-0"]
        assert selected.l4_procedures[0]["source_event_ids"] == ["manual"]
        other = await recall("chat")
        assert [row["source_event_ids"] for row in other.l3_reflections] == [["private"]]
        assert [row["source_event_ids"] for row in other.l4_procedures] == [["private"], ["private"]]
    finally:
        await summaries.shutdown()
        await memory.shutdown()
