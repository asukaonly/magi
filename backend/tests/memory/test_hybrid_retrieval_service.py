"""Tests for the rewritten HybridRetrievalService."""

from __future__ import annotations

from _shared.memory_stores import build_l1_store

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from _shared.context_scope import context_scope
from magi.config.models import AppConfig
from magi.memory.hybrid_retrieval.mode_registry import MODE_REGISTRY
from magi.memory.hybrid_retrieval.models import (
    IntentDecision,
    L1Conditions,
    L2Conditions,
    L2SemanticFrame,
    LayerQueryPlan,
    RetrievalConfig,
    RetrievalPayload,
    RetrievalQuery,
    SemanticConstraint,
    TimeRange,
)
from magi.memory.hybrid_retrieval.service import (
    HybridRetrievalService,
    build_retrieval_config_from_app_config,
)


def _make_memory(**stores):
    """Build a mock unified memory with optional layer stores."""
    mem = MagicMock()
    mem.memory_db_path = stores.get("memory_db_path")
    mem.l0 = stores.get("l0")
    mem.l1 = stores.get("l1")
    mem.l2 = stores.get("l2")
    if mem.l2 is not None and hasattr(mem.l2, "batch_list_tom_assertions"):

        async def _batch_current_assertions(**kwargs):
            rows = mem.l2.list_current_assertions.return_value
            if isinstance(rows, list) and rows:
                return {entity_id: list(rows) for entity_id in kwargs["entity_ids"]}
            grouped = mem.l2.batch_list_tom_assertions.return_value
            return grouped if isinstance(grouped, dict) else {}

        async def _batch_current_relationships(**kwargs):
            rows = mem.l2.list_current_relationships.return_value
            if isinstance(rows, list) and rows:
                return {entity_id: list(rows) for entity_id in kwargs["entity_ids"]}
            grouped = mem.l2.batch_get_relationships.return_value
            return grouped if isinstance(grouped, dict) else {}

        mem.l2.batch_list_current_assertions = AsyncMock(side_effect=_batch_current_assertions)
        mem.l2.batch_list_current_relationships = AsyncMock(
            side_effect=_batch_current_relationships
        )
    if mem.l2 is not None:
        async def _iter_current_assertions(**kwargs):
            rows = mem.l2.list_current_assertions.return_value
            if isinstance(rows, list) and rows:
                yield list(rows)
        mem.l2.iter_current_assertions = MagicMock(side_effect=_iter_current_assertions)
    mem.l2_entity_catalog = stores.get("l2_entity_catalog")
    mem.l3 = stores.get("l3")
    mem.l4 = stores.get("l4")
    return mem


def _set_l2_semantics(service, *, query, family="affinity", objects=(), direction="outgoing"):
    """Exercise service routing with an explicit semantic interpretation."""
    service._intent_decider.decide = AsyncMock(return_value=IntentDecision(
        query_mode="exact_fact", source="llm",
        plans=[LayerQueryPlan(layer="L2", conditions=L2Conditions(
            content_query=query,
            semantic_frame=L2SemanticFrame(
                query_family=family, subject_scope="self", subject_mode="self",
                answer_kind="unknown", object_mentions=list(objects), relation_direction=direction,
            ),
        ))],
    ))


def _make_entity_catalog():
    """Build an entity resolver without inventing optional vector capabilities."""
    catalog = MagicMock()
    catalog.resolve_query_entities = AsyncMock()
    catalog.embedding_service = None
    catalog.edge_vector_index = None
    return catalog


def _make_l1_store(events=None):
    """Build a properly mocked L1 store for triple-path L1Handler."""
    import tempfile

    l1 = AsyncMock()
    l1.db_path = tempfile.mktemp(suffix=".db")
    l1.bm25_search.return_value = [(e["event_id"], -1.0) for e in (events or [])]
    l1.vector_search.return_value = []
    l1.query_events.return_value = events or []
    l1.search_events.return_value = events or []
    l1.resolve_event_entities.return_value = []
    l1.find_events_by_entities.return_value = []
    l1.expand_by_entities.return_value = []
    l1.filter_ids_by_user.return_value = []
    l1.fetch_events.return_value = events or []
    return l1


def _make_governance_l2_store(l2=None):
    """Build an empty L2 mock whose correction governance is available."""
    import tempfile

    store = l2 or AsyncMock()
    store.db_path = tempfile.mktemp(suffix=".db")
    store.active_correction_evidence_event_ids = AsyncMock(return_value=set())
    store.get_tom_snapshot.return_value = None
    store.list_tom_assertions.return_value = []
    store.list_current_assertions.return_value = []
    store.list_current_relationships.return_value = []
    store.get_relationships.return_value = []
    store.batch_get_tom_snapshots.return_value = []
    store.batch_list_tom_assertions.return_value = {}
    store.batch_get_relationships.return_value = {}
    return store


def _summary_original(event_id, user_id="u1", **fields):
    return {
        "event_id": event_id, "user_id": user_id, "session_id": "s1",
        "source": "chat", "event_type": "UserMessage", "timestamp": 1,
        "l1_retrieval_scope": "fact_authoritative", **fields,
    }


def _make_l3_store(tmp_path, summaries=None):
    """Build a mock L3 store with a real temp db for keyword path SQL."""
    import sqlite3

    db_path = str(tmp_path / "l3_mock.db")
    conn = sqlite3.connect(db_path)
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS summaries (
            summary_id TEXT PRIMARY KEY, summary_type TEXT, summary_category TEXT,
            period_start REAL, period_end REAL, content TEXT,
            key_topics TEXT, key_entities TEXT, sentiment_summary TEXT, change_and_pattern TEXT,
            source_event_ids TEXT, source_event_count INTEGER,
            importance_aggregate REAL, event_type_distribution TEXT,
            generated_by_model TEXT, generation_prompt TEXT,
            generation_reason TEXT, created_at REAL, updated_at REAL
        );
        CREATE VIRTUAL TABLE IF NOT EXISTS l3_summaries_fts USING fts5(
            summary_id UNINDEXED, content, tokenize='unicode61'
        );
    """)
    conn.close()

    l3 = AsyncMock()
    l3.db_path = db_path
    l3.bm25_search.return_value = [(s["summary_id"], -1.0) for s in (summaries or [])]
    l3.vector_search.return_value = []
    l3.keyword_search.return_value = []
    l3.fetch_by_ids.return_value = summaries or []
    return l3


def _make_l4_store(tmp_path, skills=None):
    """Build a mock L4 store with a real temp db for keyword path SQL."""
    import sqlite3

    db_path = str(tmp_path / "l4_mock.db")
    conn = sqlite3.connect(db_path)
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS procedural_skills (
            skill_id TEXT PRIMARY KEY, skill_name TEXT NOT NULL,
            skill_category TEXT NOT NULL, skill_type TEXT NOT NULL,
            proficiency REAL DEFAULT 0, total_attempts INTEGER DEFAULT 0,
            success_count INTEGER DEFAULT 0, failure_count INTEGER DEFAULT 0,
            success_rate REAL DEFAULT 0, avg_execution_time_ms REAL,
            min_execution_time_ms REAL, max_execution_time_ms REAL,
            p95_execution_time_ms REAL, circuit_breaker_state TEXT DEFAULT 'closed',
            circuit_breaker_opened_at REAL, circuit_breaker_failure_count INTEGER DEFAULT 0,
            circuit_breaker_success_count INTEGER DEFAULT 0,
            optimized_prompt TEXT, optimized_params TEXT,
            optimization_score REAL, context_affinity TEXT,
            source_event_ids TEXT NOT NULL, last_used_at REAL,
            last_success_at REAL, last_failure_at REAL,
            created_at REAL NOT NULL, updated_at REAL NOT NULL
        );
        CREATE VIRTUAL TABLE IF NOT EXISTS l4_skills_fts USING fts5(
            skill_id UNINDEXED, content, tokenize='unicode61'
        );
    """)
    conn.close()

    l4 = AsyncMock()
    l4.db_path = db_path
    l4.bm25_search.return_value = [(s["skill_id"], -1.0) for s in (skills or [])]
    l4.keyword_search.return_value = []
    l4.fetch_by_ids.return_value = skills or []
    return l4


def _make_request(**kwargs):
    defaults = {
        "query": "test query",
        "user_id": "u1",
        "session_id": "s1",
        "time_range": {},
        "query_mode": None,
        "source_filters": [],
        "domain_filters": [],
        "limit": 10,
    }
    defaults.update(kwargs)
    return RetrievalQuery(**defaults)


@pytest.mark.asyncio
async def test_l1_handler_passes_retrieval_scopes_before_fusion():
    from magi.memory.hybrid_retrieval.l1_handler import L1Handler

    event = {
        "event_id": "evt-user-scope",
        "content": "I like oolong tea.",
        "user_id": "u1",
        "memory_domain": "user_authored",
        "l1_retrieval_scope": "fact_authoritative",
    }
    l1 = _make_l1_store([event])
    handler = L1Handler(l1).with_l1_retrieval_scopes(["fact_authoritative"])

    await handler.execute(L1Conditions(content_query="oolong tea", limit=5), user_id="u1")

    scope = l1.bm25_search.call_args.kwargs["scope"]
    assert scope["l1_retrieval_scopes"] == ["fact_authoritative"]
    assert scope["user_id"] == "u1"
    assert l1.query_events.call_args.kwargs["l1_retrieval_scopes"] == ["fact_authoritative"]
    assert l1.fetch_events.call_args.kwargs["l1_retrieval_scopes"] == ["fact_authoritative"]


def test_build_retrieval_config_reads_memory_reranker_settings():
    config = AppConfig()
    config.agent.memory.reranker.top_k = 9
    config.agent.memory.reranker.cross_encoder.enabled = True
    config.agent.memory.reranker.cross_encoder.managed_model_id = "bge-reranker-v2-m3"
    config.agent.memory.query_expansion.enabled = True

    retrieval_config = build_retrieval_config_from_app_config(config)

    assert retrieval_config.reranker_top_k == 9
    assert retrieval_config.cross_encoder_enabled is True
    assert retrieval_config.cross_encoder_model_id == "bge-reranker-v2-m3"
    assert retrieval_config.query_expansion_enabled is True


@pytest.mark.asyncio
async def test_comparison_backstop_preserves_request_scope_and_decision_time():
    svc = HybridRetrievalService(
        _make_memory(),
        config=RetrievalConfig(intent_decider_llm_enabled=False),
    )
    time_range = TimeRange(as_of=1_700_000_000.0)
    decision = IntentDecision(query_mode="exact_fact", source="llm", time_range=time_range)
    request = _make_request(context_scope=context_scope(project="magi", activity="coding"))
    svc._rule_backstop_reason = MagicMock(return_value=None)
    svc._comparison_backstop_queries = MagicMock(return_value=["expanded comparison"])
    svc._execute_and_merge_plans = AsyncMock()

    await svc._run_backstops(
        request,
        decision,
        MagicMock(),
        RetrievalPayload(),
        l1=None,
        primary_plans=[],
    )

    plans = svc._execute_and_merge_plans.await_args.args[0]
    assert len(plans) == 1
    assert plans[0].conditions.context_scope == context_scope(project="magi", activity="coding")
    assert plans[0].time_range == time_range


@pytest.mark.asyncio
@pytest.mark.parametrize("interactive, expected_timeout", [(True, 6.0), (False, 3.0)])
async def test_single_expansion_allowance_is_scoped_to_interactive_search(interactive, expected_timeout):
    service = HybridRetrievalService(_make_memory())
    bridge = SimpleNamespace(chat=AsyncMock(return_value='{"queries":[]}'))
    service._llm_provider_bridge = bridge
    request = RetrievalQuery(query="Kyoto", interactive_search=interactive)
    payload = RetrievalPayload()
    await service._run_query_expansion(
        original_query=request.query, request=request, payload=payload,
    )
    assert payload.trace["query_expansion_status"] == "empty"
    bridge.chat.assert_awaited_once()
    assert bridge.chat.await_args.kwargs["timeout_seconds"] == expected_timeout


@pytest.mark.asyncio
async def test_standalone_expansion_requires_room_for_another_original():
    from dataclasses import replace

    from magi.memory.hybrid_retrieval.recall_shape import RecallShape

    event = {"event_id": "one", "content": "My Kyoto notebook"}
    store = _make_l1_store([event])
    store.query_events = AsyncMock(return_value=[event])
    service = HybridRetrievalService(_make_memory(l1=store))
    service._memory.archives.is_empty = AsyncMock(return_value=True)
    service._llm_provider_bridge = MagicMock()
    expansion = AsyncMock()
    request = RetrievalQuery(query="Kyoto", user_id="me", interactive_search=True)
    decision = IntentDecision(query_mode="event_stream", time_range=TimeRange(start=12, end=27))

    async def run(query=request, intent=decision, mode="event_stream", events=None, **layers):
        expansion.reset_mock()
        payload = RetrievalPayload(
            l1_events=events if events is not None else [event], resolved_mode=mode, **layers,
        )
        await service._maybe_run_query_expansion(service, replace(intent, query_mode=mode), query, payload, l1=service._l1)
        return payload.trace

    with patch.object(service, "_run_query_expansion", expansion):
        trace = await run()
        expansion.assert_not_awaited()
        assert trace["query_expansion_skipped"] == "literal_scope_covered"
        browse = replace(decision, recall_shape=RecallShape(desired_coverage="sample"))
        # Punctuation alone does not turn a literal search into a request for a specific fact.
        question = await run(query=replace(request, query="Kyoto?"), events=[{"event_id": "one", "content": "Kyoto?"}])
        assert question["query_expansion_skipped"] == "literal_scope_covered"
        expansion.assert_not_awaited()
        scope = store.query_events.await_args.kwargs
        assert (scope["user_id"], scope["limit"], scope["start_time"], scope["end_time"]) == ("me", 2, 12, 27)
        assert not scope.get("query")
        service._memory.archives.is_empty.return_value = False
        await run()
        expansion.assert_awaited_once()
        service._memory.archives.is_empty.side_effect = OSError("unavailable")
        await run()
        expansion.assert_awaited_once()
        service._memory.archives.is_empty.side_effect = None
        service._memory.archives.is_empty.return_value = True
        with patch.object(service._config, "confidence_fallback_enabled", True):
            await run()
            expansion.assert_awaited_once()
        for args in (
            {"query": replace(request, interactive_search=False)},
            {"query": replace(request, query="京都")},
            {"query": replace(request, include_conversation=True)},
            {"query": replace(request, for_finding_projection=True)},
            {"mode": "exact_fact", "intent": browse},
            {"query": replace(request, archive_cursor="x" * 32)},
            {"intent": replace(decision, recall_shape=RecallShape(operation="count"))},
            {"intent": replace(decision, expanded_queries=["京都"])},
            {"mode": "current_state"}, {"mode": "exact_fact"}, {"events": []},
            {"mode": "exact_fact", "intent": replace(browse, source="rule_fallback")},
            {"mode": "exact_fact", "intent": replace(browse, planned_day="2024-04-02")},
            {"mode": "exact_fact", "intent": browse, "query": replace(request, query_mode="exact_fact")},
            {"mode": "exact_fact", "intent": browse, "events": [event, event]},
            {"l2_assertions": [{"text": "Kyoto"}]}, {"l3_reflections": [{"content": "Kyoto"}]},
        ):
            await run(**args)
            expansion.assert_awaited_once()
        store.query_events.return_value = [event, {"event_id": "two", "content": "宇治"}]
        await run()
        expansion.assert_awaited_once()
        store.query_events.side_effect = RuntimeError("no coverage proof")
        await run()
        expansion.assert_awaited_once()


@pytest.mark.asyncio
async def test_literal_coverage_cannot_skip_reranking_competing_long_records():
    from magi.memory.hybrid_retrieval.heuristic_reranker import HeuristicRetrievalReranker
    from magi.memory.hybrid_retrieval.result_fusion import ResultFusion

    originals = [
        {"event_id": key, "source": "note", "content": f"Kyoto {word}" + " journal" * 775}
        for key, word in [("a", "walk"), ("b", "travel")]
    ]
    store = _make_l1_store(originals)
    store.query_events = AsyncMock(return_value=originals)
    config = RetrievalConfig()
    service = HybridRetrievalService(_make_memory(l1=store), config=config)
    service._memory.archives.is_empty = AsyncMock(return_value=True)
    service._llm_provider_bridge = MagicMock()
    request = RetrievalQuery(query="Kyoto", interactive_search=True)
    ranker = HeuristicRetrievalReranker(config)
    primary = await ranker.rerank(
        layer="L1", results=originals, query=request.query, fused_scores={"a": 1.5 / 61, "b": 1.5 / 62},
    )
    extra = await ranker.rerank(
        layer="L1", results=[originals[1]], query="Kyoto travel", fused_scores={"b": 1.5 / 61},
    )
    fusion = ResultFusion(config)
    assert [row["event_id"] for row in fusion.apply(RetrievalPayload(l1_events=primary.copy())).l1_events] == ["a"]
    payload = RetrievalPayload(l1_events=primary, resolved_mode="event_stream")

    async def expand(*, payload, **kwargs):
        payload.l1_events.extend(extra)

    with patch.object(service, "_run_query_expansion", expand):
        await service._maybe_run_query_expansion(service, IntentDecision(query_mode="event_stream"), request, payload, l1=service._l1)
    assert [row["event_id"] for row in fusion.apply(payload).l1_events] == ["b"]


@pytest.mark.asyncio
async def test_query_expansion_preserves_request_scope_and_time():
    from magi.memory.hybrid_retrieval.query_expander import ExpansionResult

    svc = HybridRetrievalService(
        _make_memory(),
        config=RetrievalConfig(intent_decider_llm_enabled=False),
    )
    time_range = TimeRange(start=1_700_000_000.0, end=1_700_086_400.0)
    request = _make_request(context_scope=context_scope(project="magi", place="home"))
    with (
        patch(
            "magi.memory.hybrid_retrieval.query_expander.QueryExpander.expand",
            new=AsyncMock(return_value=ExpansionResult("success", ("expanded query",))),
        ),
        patch(
            "magi.memory.hybrid_retrieval.service_query_expansion.execute_layer_plan",
            new=AsyncMock(return_value=[]),
        ) as execute_mock,
    ):
        await svc._run_query_expansion(
            original_query=request.query,
            request=request,
            payload=RetrievalPayload(),
            time_range=time_range,
            l1=MagicMock(),
        )

    plan = execute_mock.await_args.args[0]
    assert plan.conditions.context_scope == context_scope(project="magi", place="home")
    assert plan.time_range == time_range


@pytest.mark.asyncio
async def test_fact_authoritative_l1_fails_closed_when_correction_lookup_breaks(
    tmp_path,
):
    l2 = MagicMock()
    l2.db_path = str(tmp_path / "memory.db")
    l2.active_correction_evidence_event_ids = AsyncMock(
        side_effect=RuntimeError("correction evidence index unavailable")
    )
    service = HybridRetrievalService(
        _make_memory(l2=l2),
        config=RetrievalConfig(intent_decider_llm_enabled=False),
    )
    payload = RetrievalPayload(
        l1_events=[
            {"event_id": "evt-1", "content": "first fact"},
            {"event_id": "evt-2", "content": "second fact"},
        ]
    )

    await service._apply_l1_correction_governance(
        payload,
        mode_plan=MODE_REGISTRY["exact_fact"],
        host=service,
    )

    assert payload.l1_events == []
    assert payload.trace["l1_correction_governance"] == "failed_closed"
    assert payload.trace["l1_correction_governance_granularity"] == "event"
    assert payload.trace["l1_correction_governance_dropped_count"] == 2


@pytest.mark.asyncio
async def test_fact_authoritative_l1_fails_closed_without_l2_governance():
    service = HybridRetrievalService(
        _make_memory(l2=None),
        config=RetrievalConfig(intent_decider_llm_enabled=False),
    )
    payload = RetrievalPayload(l1_events=[{"event_id": "evt-1", "content": "unverifiable fact"}])

    await service._apply_l1_correction_governance(
        payload,
        mode_plan=MODE_REGISTRY["exact_fact"],
        host=service,
    )

    assert payload.l1_events == []
    assert payload.trace["l1_correction_governance"] == "failed_closed"
    assert payload.trace["l1_correction_governance_reason"] == ("l2_governance_unavailable")


@pytest.mark.asyncio
async def test_fact_authoritative_l1_drops_only_unknown_id_when_lookup_succeeds(
    tmp_path,
):
    l2 = MagicMock()
    l2.db_path = str(tmp_path / "memory.db")
    l2.active_correction_evidence_event_ids = AsyncMock(return_value=set())
    service = HybridRetrievalService(
        _make_memory(l2=l2),
        config=RetrievalConfig(intent_decider_llm_enabled=False),
    )
    payload = RetrievalPayload(
        l1_events=[
            {"content": "unknown evidence identity"},
            {"event_id": "evt-known", "content": "governable record"},
        ]
    )

    await service._apply_l1_correction_governance(
        payload,
        mode_plan=MODE_REGISTRY["exact_fact"],
        host=service,
    )

    assert payload.l1_events == [{"event_id": "evt-known", "content": "governable record"}]
    assert payload.trace["l1_correction_governance"] == "failed_closed"
    assert payload.trace["l1_correction_governance_reason"] == "missing_event_id"
    assert payload.trace["l1_correction_governance_dropped_count"] == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("l2_factory", "expected_reason"),
    [
        (lambda _path: SimpleNamespace(db_path=object()), "l2_governance_unavailable"),
        (lambda path: SimpleNamespace(db_path=str(path)), "lookup_unavailable"),
    ],
)
async def test_fact_authoritative_l1_fails_closed_on_invalid_l2_contract(
    tmp_path,
    l2_factory,
    expected_reason,
):
    l2 = l2_factory(tmp_path / "memory.db")
    service = HybridRetrievalService(
        _make_memory(l2=l2),
        config=RetrievalConfig(intent_decider_llm_enabled=False),
    )
    payload = RetrievalPayload(l1_events=[{"event_id": "evt-1", "content": "unverifiable fact"}])

    await service._apply_l1_correction_governance(
        payload,
        mode_plan=MODE_REGISTRY["exact_fact"],
        host=service,
    )

    assert payload.l1_events == []
    assert payload.trace["l1_correction_governance"] == "failed_closed"
    assert payload.trace["l1_correction_governance_reason"] == expected_reason


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "lookup_result",
    [
        None,
        "evt-1",
        {"evt-1": True},
        [None],
        [""],
        ["evt-outside-candidate-batch"],
    ],
)
async def test_fact_authoritative_l1_fails_closed_on_invalid_lookup_result(
    tmp_path,
    lookup_result,
):
    l2 = MagicMock()
    l2.db_path = str(tmp_path / "memory.db")
    l2.active_correction_evidence_event_ids = AsyncMock(return_value=lookup_result)
    service = HybridRetrievalService(
        _make_memory(l2=l2),
        config=RetrievalConfig(intent_decider_llm_enabled=False),
    )
    payload = RetrievalPayload(l1_events=[{"event_id": "evt-1", "content": "unverifiable fact"}])

    await service._apply_l1_correction_governance(
        payload,
        mode_plan=MODE_REGISTRY["exact_fact"],
        host=service,
    )

    assert payload.l1_events == []
    assert payload.trace["l1_correction_governance"] == "failed_closed"
    assert payload.trace["l1_correction_governance_reason"] == ("lookup_invalid_result")


class TestServiceBasicFlow:
    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "query, mode",
        [("test query", None), ("What did I buy 10 days ago?", None), ("test query", "exact_fact")],
    )
    async def test_empty_memory_has_no_evidence_and_records_resolved_mode(self, query, mode):
        svc = HybridRetrievalService(
            _make_memory(), config=RetrievalConfig(intent_decider_llm_enabled=False)
        )
        result = await svc.query(_make_request(query=query, query_mode=mode))
        assert isinstance(result, RetrievalPayload)
        assert result == RetrievalPayload(resolved_mode="exact_fact", trace=dict(result.trace))
        assert result.trace["requested_query_mode"] == mode
        assert result.trace["resolved_query_mode"] == "exact_fact"
        assert result.resolved_mode == "exact_fact"
        assert result.trace["intent_source"] == "rule_fallback"
        assert result.trace["layer_result_counts"] == {"L1": 0, "L2": 0, "L3": 0, "L4": 0}

    @pytest.mark.asyncio
    async def test_l0_loaded_when_session_id_present(self):
        class _Projection:
            session = {"id": "s1"}

            def to_retrieval_entry(self):
                return {
                    "session": {"id": "s1"},
                    "attention_items": [
                        {
                            "item_id": "attention-1",
                            "kind": "focus",
                            "summary": "The user is investigating a login issue on macOS.",
                            "status": "active",
                        }
                    ],
                }

        l0 = AsyncMock()
        l0.get_prompt_workbench_projection.return_value = _Projection()
        mem = _make_memory(l0=l0)
        svc = HybridRetrievalService(mem, config=RetrievalConfig(intent_decider_llm_enabled=False))
        result = await svc.query(_make_request(session_id="s1"))
        assert len(result.l0_workbench) == 1
        assert result.l0_workbench[0]["session"]["id"] == "s1"
        assert result.l0_workbench[0]["attention_items"][0]["kind"] == "focus"
        assert "execution_summary" not in result.l0_workbench[0]
        l0.get_prompt_workbench_projection.assert_awaited_once_with(
            "s1",
            query="test query",
        )
        l0.get_workbench.assert_not_called()

    @pytest.mark.asyncio
    async def test_l0_not_loaded_without_session_id(self):
        l0 = AsyncMock()
        mem = _make_memory(l0=l0)
        svc = HybridRetrievalService(mem, config=RetrievalConfig(intent_decider_llm_enabled=False))
        result = await svc.query(_make_request(session_id=None))
        assert len(result.l0_workbench) == 0
        l0.get_prompt_workbench_projection.assert_not_called()


class TestServiceLayerRouting:
    @pytest.mark.asyncio
    async def test_episode_recall_query_does_not_enable_l2_episode_substrate(self):
        l1 = _make_l1_store([])
        l2 = AsyncMock()
        mem = _make_memory(l1=l1, l2=l2)
        svc = HybridRetrievalService(mem, config=RetrievalConfig(intent_decider_llm_enabled=False))

        async def execute_plan_stub(plan, **_kwargs):
            if plan.layer == "L2":
                return {
                    "entity_cards": [],
                    "relationships": [],
                    "assertions": [],
                    "episodes": [],
                    "experiences": [],
                }
            return []

        execute_plan_mock = AsyncMock(side_effect=execute_plan_stub)
        with patch(
            "magi.memory.hybrid_retrieval.service_plan_execution.execute_layer_plan",
            new=execute_plan_mock,
        ):
            await svc.query(
                _make_request(query="那次日本旅行发生了什么", query_mode="episode_recall")
            )

        l2_plans = [
            call.args[0]
            for call in execute_plan_mock.await_args_list
            if call.args and call.args[0].layer == "L2"
        ]
        assert l2_plans
        assert isinstance(l2_plans[0].conditions, L2Conditions)
        assert l2_plans[0].conditions.include_episodes is False
        assert l2_plans[0].conditions.include_experiences is True

    @pytest.mark.asyncio
    async def test_exact_fact_mode_returns_the_matching_l1_event(self):
        event = {
            "event_id": "e1",
            "content": "My workstation has 32GB RAM.",
            "timestamp": 1000.0,
            "source": "chat",
            "author_type": "user",
        }
        l1 = _make_l1_store([event])
        svc = HybridRetrievalService(
            _make_memory(l1=l1, l2=_make_governance_l2_store()),
            config=RetrievalConfig(intent_decider_llm_enabled=False),
        )
        result = await svc.query(_make_request(query="workstation RAM", query_mode="exact_fact"))
        assert [(row["event_id"], row["content"]) for row in result.l1_events] == [
            ("e1", event["content"])
        ]
        assert result.trace["requested_query_mode"] == "exact_fact"
        assert result.trace["resolved_query_mode"] == "exact_fact"
        l1.bm25_search.assert_awaited()

    @pytest.mark.asyncio
    async def test_event_stream_mode_queries_l1_only(self):
        l1 = _make_l1_store(
            [{"event_id": "e1", "content": "test query happened", "timestamp": 1000.0}]
        )
        l2 = AsyncMock()
        l2.batch_get_tom_snapshots.return_value = []
        l2.batch_list_tom_assertions.return_value = {}
        l2.batch_get_relationships.return_value = {}
        mem = _make_memory(l1=l1, l2=l2)
        svc = HybridRetrievalService(mem, config=RetrievalConfig(intent_decider_llm_enabled=False))

        result = await svc.query(_make_request(query_mode="event_stream", query="test query"))

        assert l1.bm25_search.called or l1.query_events.called
        l2.batch_get_tom_snapshots.assert_not_called()
        l2.batch_list_tom_assertions.assert_not_called()
        l2.batch_get_relationships.assert_not_called()
        assert result.trace.get("resolved_query_mode") == "event_stream"
        assert result.trace.get("executed_layers") == ["L1"]
        assert result.trace.get("layer_result_counts", {}).get("L1", 0) >= 1
        assert result.trace.get("l1_event_semantics") == "historical_record"
        assert result.l1_events[0]["evidence_semantics"] == "historical_record"

    @pytest.mark.asyncio
    async def test_summary_mode_queries_l3(self, tmp_path, runtime_paths_with_schema):
        l3 = _make_l3_store(tmp_path, [{"summary_id": "s1", "content": "summary", "source_event_ids": ["e1"]}])
        mem = _make_memory(
            l3=l3, l1=_make_l1_store([_summary_original("e1")]), l2=_make_governance_l2_store(),
            memory_db_path=runtime_paths_with_schema.memory_db_path,
        )
        svc = HybridRetrievalService(mem, config=RetrievalConfig(intent_decider_llm_enabled=False))
        result = await svc.query(_make_request(query="summary", query_mode="summary"))
        l3.bm25_search.assert_awaited_once()
        assert [(row["summary_id"], row["content"]) for row in result.l3_reflections] == [
            ("s1", "summary")
        ]
        assert result.trace["resolved_query_mode"] == "summary"

    @pytest.mark.asyncio
    @pytest.mark.parametrize("local,budget,expected", [
        (True, 16384, {"public", "private"}), (False, 16384, {"public"}), (True, 10, set()),
    ])
    async def test_eval_reflections_follow_retrieval_scope_egress_and_budget(
        self, tmp_path, runtime_paths_with_schema, local, budget, expected,
    ):
        from magi.memory.eval_support.contracts import EvalMemoryQuery
        from magi.memory.eval_support.reader import EvalMemoryReader

        l1 = _make_l1_store([
            _summary_original("allowed", "user1"),
            _summary_original("device", "user1", metadata_json={"exclude_from_llm": True}),
            _summary_original("foreign", "someone-else"),
        ])
        l3 = _make_l3_store(tmp_path, [
            {"summary_id": text, "content": text, "source_event_ids": [source]}
            for text, source in [("public", "allowed"), ("private", "device"), ("foreign", "foreign")]
        ])
        service = HybridRetrievalService(
            _make_memory(
                l1=l1, l2=_make_governance_l2_store(), l3=l3,
                memory_db_path=runtime_paths_with_schema.memory_db_path,
            ),
            config=RetrievalConfig(intent_decider_llm_enabled=False, default_max_tokens=budget),
        )
        reader = EvalMemoryReader(service)
        result = await reader.query_memory(
            EvalMemoryQuery(namespace="user1", query="summary", mode="summary"), is_local_llm=local,
        )
        assert {reflection.summary for reflection in result.l3_reflections} == expected

    @pytest.mark.asyncio
    async def test_summary_mode_picks_up_l3_initialized_after_service_construction(self, tmp_path):
        mem = _make_memory(l3=None)
        svc = HybridRetrievalService(mem, config=RetrievalConfig(intent_decider_llm_enabled=False))
        late_l3 = _make_l3_store(tmp_path, [{"summary_id": "s1", "content": "summary"}])
        mem.l3 = late_l3

        await svc.query(_make_request(query_mode="summary"))

        assert late_l3.bm25_search.called

    @pytest.mark.asyncio
    async def test_strategy_mode_queries_l4(self, tmp_path):
        l4 = _make_l4_store(tmp_path, [{"skill_id": "p1", "skill_name": "test"}])
        mem = _make_memory(l4=l4)
        svc = HybridRetrievalService(mem, config=RetrievalConfig(intent_decider_llm_enabled=False))
        result = await svc.query(_make_request(query="test", query_mode="strategy"))
        l4.bm25_search.assert_awaited_once()
        assert [(row["skill_id"], row["skill_name"]) for row in result.l4_procedures] == [
            ("p1", "test")
        ]
        assert result.trace["requested_query_mode"] == "strategy"
        assert result.trace["resolved_query_mode"] == "strategy"


    @pytest.mark.asyncio
    async def test_exact_fact_mode_returns_assertions(self):
        l2 = AsyncMock()
        assertion_data = {
            "assertion_id": "assert-1",
            "entity_id": "user:u1",
            "entity_type": "user",
            "trait_family": "preference_profile",
            "trait_name": "dislike",
            "trait_value": "rainy_weather",
            "validation_state": "corroborated",
            "confidence_score": 0.8,
        }
        l2.batch_get_tom_snapshots.return_value = []
        l2.batch_get_relationships.return_value = {}
        l2.get_relationships.return_value = []
        l2.batch_list_tom_assertions.return_value = {"user:u1": [assertion_data]}
        l2.list_tom_assertions.return_value = [assertion_data]
        l2.list_current_assertions.return_value = [assertion_data]
        l2.list_current_relationships.return_value = []
        l2.list_episodes.return_value = []
        l2.search_episodes_fts.return_value = []
        mem = _make_memory(l2=l2)
        svc = HybridRetrievalService(mem, config=RetrievalConfig(intent_decider_llm_enabled=False))

        result = await svc.query(_make_request(query_mode="exact_fact", query="rainy_weather"))

        assert [
            (row["assertion_id"], row["entity_id"], row["trait_name"], row["trait_value"])
            for row in result.l2_assertions
        ] == [("assert-1", "user:u1", "dislike", "rainy_weather")]
        assert result.trace["l2_query_trace"]["output_counts"]["assertions"] == 1
        assert result.trace["l2_query_trace"]["fusion_candidate_count"] == 1
        l2.iter_current_assertions.assert_called()

    @pytest.mark.asyncio
    async def test_exact_fact_mode_excludes_other_predicates_statuses_and_owners(self, tmp_path):
        import aiosqlite
        from magi.memory.l2.store import L2CognitionStore

        store = L2CognitionStore(db_path=str(tmp_path / "memory.db"))
        await store.initialize()
        ids = {}
        for name, subject, predicate, target, status in [
            ("eligible", "user:u1", "LIKES", "place:hangzhou", "active"),
            ("deprecated", "user:u1", "DISLIKES", "place:nanjing", "deprecated"),
            ("wrong-predicate", "user:u1", "KNOWS", "person:alice", "active"),
            ("wrong-owner", "user:other", "LIKES", "place:beijing", "active"),
        ]:
            ids[name] = await store.upsert_knowledge_edge(
                subject_id=subject,
                subject_type="user",
                predicate=predicate,
                object_id=target,
                object_type=target.split(":")[0],
                evidence_event_ids=[f"e-{name}"],
                confidence=0.9,
                observed_at=1000.0,
                source_type="chat",
                evidence_class="user_self_report",
            )
            if status == "deprecated":
                async with aiosqlite.connect(store.db_path) as db:
                    await db.execute(
                        "UPDATE knowledge_graph SET status = 'deprecated' WHERE triple_id = ?",
                        (ids[name],),
                    )
                    await db.commit()
        memory = SimpleNamespace(l0=None, l1=None, l2=store, l2_entity_catalog=None, l3=None, l4=None)
        svc = HybridRetrievalService(memory, config=RetrievalConfig(intent_decider_llm_enabled=False))
        _set_l2_semantics(svc, query="我喜欢什么地方")
        result = await svc.query(_make_request(query_mode="exact_fact", query="我喜欢什么地方"))
        assert [(row["triple_id"], row["object_id"]) for row in result.l2_relationships] == [
            (ids["eligible"], "place:hangzhou")
        ]
        assert result.trace["l2_query_trace"]["output_counts"]["relationships"] == 1

    @pytest.mark.asyncio
    @pytest.mark.parametrize("match_source", ["alias", "vector"])
    async def test_graph_grounding_distinguishes_alias_identity_from_vector_similarity(
        self, tmp_path, monkeypatch, match_source
    ):
        from magi.memory.l2.store import L2CognitionStore
        from magi.memory.l2.entities.catalog import L2EntityCatalog

        store = L2CognitionStore(db_path=str(tmp_path / "memory.db"))
        await store.initialize()
        catalog = L2EntityCatalog(db_path=store.db_path, vector_enabled=False)
        for entity_id, name in [("place:shanghai", "Shanghai"), ("place:hangzhou", "Hangzhou")]:
            await catalog.upsert_entity(entity_id=entity_id, canonical_name=name, entity_type="place")
        await catalog.add_alias(entity_id="place:shanghai", alias_text="魔都")
        ids = {}
        for name, subject, target in [
            ("eligible", "user:u1", "place:shanghai"),
            ("other-target", "user:u1", "place:hangzhou"),
            ("other-owner", "user:other", "place:shanghai"),
        ]:
            ids[name] = await store.upsert_knowledge_edge(
                subject_id=subject,
                subject_type="user",
                predicate="LIKES",
                object_id=target,
                object_type="place",
                evidence_event_ids=[f"e-{name}"],
                confidence=0.9,
                observed_at=1000.0,
                source_type="chat",
                evidence_class="user_self_report",
            )
        if match_source == "vector":
            resolver = AsyncMock(
                return_value=[
                    {
                        "entity_id": "place:shanghai",
                        "entity_type": "place",
                        "canonical_name": "Shanghai",
                        "match_source": "vector",
                    }
                ]
            )
        else:
            resolver = AsyncMock(wraps=catalog.resolve_query_entities)
        monkeypatch.setattr(catalog, "resolve_query_entities", resolver)
        memory = SimpleNamespace(
            l0=None, l1=None, l2=store, l2_entity_catalog=catalog, l3=None, l4=None
        )
        svc = HybridRetrievalService(memory, config=RetrievalConfig(intent_decider_llm_enabled=False))
        query = "我喜欢魔都吗" if match_source == "alias" else "我喜欢哪些城市"
        _set_l2_semantics(svc, query=query, objects=("魔都",) if match_source == "alias" else ())
        result = await svc.query(_make_request(query_mode="exact_fact", query=query))

        resolver.assert_awaited_once()
        expected_relationships = {(ids["eligible"], "user:u1", "place:shanghai")}
        if match_source == "vector":
            expected_relationships.add((ids["other-target"], "user:u1", "place:hangzhou"))
        assert {
            (row["triple_id"], row["subject_id"], row["object_id"])
            for row in result.l2_relationships
        } == expected_relationships
        assert len(result.l2_relationships) == len(expected_relationships)
        trace = result.trace["l2_query_trace"]
        assert trace["grounding_plan"]["subject_count"] == 1
        assert trace["grounding_plan"]["subject_entity_ids"] == ["user:u1"]
        expected_objects = ["place:shanghai"] if match_source == "alias" else []
        assert trace["grounding_plan"]["object_count"] == len(expected_objects)
        assert trace["grounding_plan"]["object_entity_ids"] == expected_objects
        assert trace["output_counts"]["relationships"] == len(expected_relationships)
        assert trace["fusion_candidate_count"] == len(expected_relationships)
        assert trace["channel_counts"]["knowledge_edges"] == len(expected_relationships)

    @pytest.mark.asyncio
    async def test_exact_fact_mode_can_query_incoming_relationships(self):
        l2 = AsyncMock()
        l2.batch_get_tom_snapshots.return_value = []
        l2.batch_get_relationships.return_value = {
            "user:u1": [
                {
                    "triple_id": "triple-in",
                    "subject_id": "user:u1",
                    "object_id": "person:x",
                    "status": "active",
                }
            ],
        }
        l2.list_current_relationships.return_value = [
            {
                "triple_id": "triple-in",
                "subject_id": "person:x",
                "object_id": "user:u1",
                "status": "active",
            }
        ]
        l2.list_current_assertions.return_value = []
        l2.batch_list_tom_assertions.return_value = {}
        l2.get_relationships.return_value = []
        l2.list_episodes.return_value = []
        l2.search_episodes_fts.return_value = []
        mem = _make_memory(l2=l2)
        svc = HybridRetrievalService(mem, config=RetrievalConfig(intent_decider_llm_enabled=False))
        _set_l2_semantics(svc, query="谁认识我", family="relationship", direction="incoming")

        result = await svc.query(
            _make_request(
                query_mode="exact_fact",
                query="谁认识我",
            )
        )

        assert len(result.l2_relationships) >= 1
        first_call_kwargs = l2.batch_list_current_relationships.call_args_list[0][1]
        assert "user:u1" in first_call_kwargs["entity_ids"]
        assert first_call_kwargs["direction"] == "incoming"

    @pytest.mark.asyncio
    async def test_exact_fact_mode_filters_assertions_by_target_entity(self):
        l2 = AsyncMock()
        l2.batch_get_tom_snapshots.return_value = []
        l2.batch_get_relationships.return_value = {}
        l2.batch_list_tom_assertions.return_value = {"user:u1": [{"assertion_id": "assert-1"}]}
        l2.list_current_assertions.return_value = [
            {"assertion_id": "assert-1", "entity_id": "user:u1"}
        ]
        l2.list_current_relationships.return_value = []
        entity_catalog = _make_entity_catalog()
        entity_catalog.resolve_query_entities.return_value = [
            {
                "entity_id": "weather_state:rainy-hangzhou",
                "entity_type": "weather_state",
                "canonical_name": "Rainy Hangzhou Weather",
                "match_source": "canonical_name",
            }
        ]
        mem = _make_memory(l2=l2, l2_entity_catalog=entity_catalog)
        svc = HybridRetrievalService(mem, config=RetrievalConfig(intent_decider_llm_enabled=False))
        _set_l2_semantics(svc, query="我讨厌杭州雨天吗", objects=("杭州雨天",))

        await svc.query(
            _make_request(
                query_mode="exact_fact",
                query="我讨厌杭州雨天吗",
            )
        )

        _, kwargs = l2.iter_current_assertions.call_args
        assert kwargs["target_entity_id"] == "weather_state:rainy-hangzhou"


    @pytest.mark.asyncio
    async def test_interaction_scoped_place_affinity_with_time_range_adds_l1_primary_plan(self):
        mem = _make_memory(
            l1=_make_l1_store([]),
            l2=_make_governance_l2_store(),
        )
        svc = HybridRetrievalService(mem, config=RetrievalConfig(intent_decider_llm_enabled=False))
        semantic_frame = L2SemanticFrame(
            query_family="affinity",
            subject_scope="self",
            answer_kind="place",
            answer_unit="place",
            constraints=[
                SemanticConstraint(
                    scope="interaction",
                    facet="located_in",
                    raw_value="杭州",
                    resolved_entity_id="place:hangzhou",
                ),
                SemanticConstraint(
                    scope="target",
                    facet="category",
                    raw_value="咖啡馆",
                    resolved_facet_value="coffee_shop",
                ),
            ],
        )
        svc._intent_decider.decide = AsyncMock(
            return_value=IntentDecision(
                query_mode="exact_fact",
                plans=[
                    LayerQueryPlan(
                        layer="L2",
                        conditions=L2Conditions(
                            content_query="最近在杭州的时候喜欢去哪些咖啡馆",
                            subject_hint="self",
                            predicate_family="preference",
                            semantic_frame=semantic_frame,
                        ),
                        time_range=TimeRange(start=100.0, end=200.0),
                        is_fallback=False,
                    )
                ],
                time_range=TimeRange(start=100.0, end=200.0),
                source="rule_fallback",
                reasoning="test",
            )
        )

        execute_plan_mock = AsyncMock(
            side_effect=[
                {
                    "entity_cards": [],
                    "relationships": [{"triple_id": "rel-1", "predicate": "VISITED"}],
                    "assertions": [],
                },
                [
                    {
                        "event_id": "evt-1",
                        "content": "Went to a cafe in Hangzhou",
                        "timestamp": 150.0,
                        "session_id": "s1",
                    }
                ],
            ]
        )
        with patch(
            "magi.memory.hybrid_retrieval.service_plan_execution.execute_layer_plan",
            new=execute_plan_mock,
        ):
            result = await svc.query(_make_request(query="最近在杭州的时候喜欢去哪些咖啡馆"))

        assert [call.args[0].layer for call in execute_plan_mock.await_args_list[:2]] == [
            "L2",
            "L1",
        ]
        l1_plan = execute_plan_mock.await_args_list[1].args[0]
        assert isinstance(l1_plan.conditions, L1Conditions)
        assert l1_plan.time_range is not None
        assert l1_plan.time_range.start == 100.0
        assert l1_plan.time_range.end == 200.0
        assert result.l2_relationships == [{"triple_id": "rel-1", "predicate": "VISITED"}]
        assert result.l1_events == [
            {
                "event_id": "evt-1",
                "content": "Went to a cafe in Hangzhou",
                "timestamp": 150.0,
                "session_id": "s1",
            }
        ]

    @pytest.mark.asyncio
    async def test_interaction_scoped_creator_affinity_with_time_range_adds_l1_primary_plan(self):
        mem = _make_memory(
            l1=_make_l1_store([]),
            l2=_make_governance_l2_store(),
        )
        svc = HybridRetrievalService(mem, config=RetrievalConfig(intent_decider_llm_enabled=False))
        semantic_frame = L2SemanticFrame(
            query_family="affinity",
            subject_scope="self",
            answer_kind="creator",
            answer_unit="identity",
            constraints=[
                SemanticConstraint(
                    scope="interaction",
                    facet="platform",
                    raw_value="B站",
                    resolved_entity_id="software:bilibili",
                )
            ],
        )
        svc._intent_decider.decide = AsyncMock(
            return_value=IntentDecision(
                query_mode="exact_fact",
                plans=[
                    LayerQueryPlan(
                        layer="L2",
                        conditions=L2Conditions(
                            content_query="最近在B站的时候喜欢看哪些up主",
                            subject_hint="self",
                            predicate_family="preference",
                            semantic_frame=semantic_frame,
                        ),
                        time_range=TimeRange(start=100.0, end=200.0),
                        is_fallback=False,
                    )
                ],
                time_range=TimeRange(start=100.0, end=200.0),
                source="rule_fallback",
                reasoning="test",
            )
        )

        execute_plan_mock = AsyncMock(
            side_effect=[
                {
                    "entity_cards": [],
                    "relationships": [{"triple_id": "rel-creator-1", "predicate": "FOLLOWS"}],
                    "assertions": [],
                },
                [
                    {
                        "event_id": "evt-creator-1",
                        "content": "Watched a Bilibili creator",
                        "timestamp": 150.0,
                        "session_id": "s1",
                    }
                ],
            ]
        )
        with patch(
            "magi.memory.hybrid_retrieval.service_plan_execution.execute_layer_plan",
            new=execute_plan_mock,
        ):
            result = await svc.query(_make_request(query="最近在B站的时候喜欢看哪些up主"))

        assert [call.args[0].layer for call in execute_plan_mock.await_args_list[:2]] == [
            "L2",
            "L1",
        ]
        l1_plan = execute_plan_mock.await_args_list[1].args[0]
        assert isinstance(l1_plan.conditions, L1Conditions)
        assert l1_plan.time_range is not None
        assert l1_plan.time_range.start == 100.0
        assert l1_plan.time_range.end == 200.0
        assert result.l2_relationships == [{"triple_id": "rel-creator-1", "predicate": "FOLLOWS"}]
        assert result.l1_events == [
            {
                "event_id": "evt-creator-1",
                "content": "Watched a Bilibili creator",
                "timestamp": 150.0,
                "session_id": "s1",
            }
        ]

    @pytest.mark.asyncio
    async def test_exact_fact_mode_self_hint_binds_user_even_without_pronoun(self):
        """When subject_hint=self is inferred, the subject should be the
        user entity even when the rewritten content_query omits first-person
        pronouns."""
        l2 = AsyncMock()
        l2.batch_get_tom_snapshots.return_value = []
        l2.batch_get_relationships.return_value = {"user:local_user": [{"triple_id": "t1"}]}
        l2.batch_list_tom_assertions.return_value = {}
        l2.list_current_relationships.return_value = [
            {"triple_id": "t1", "subject_id": "user:local_user", "status": "active"}
        ]
        l2.list_current_assertions.return_value = []
        entity_catalog = _make_entity_catalog()
        entity_catalog.resolve_query_entities.return_value = [
            {
                "entity_id": "place:abc123",
                "entity_type": "place",
                "canonical_name": "Hangzhou",
                "match_source": "vector",
            }
        ]
        mem = _make_memory(l2=l2, l2_entity_catalog=entity_catalog)
        svc = HybridRetrievalService(mem, config=RetrievalConfig(intent_decider_llm_enabled=False))
        _set_l2_semantics(svc, query="讨厌的天气")

        await svc.query(
            _make_request(
                query_mode="exact_fact",
                query="我讨厌什么天气",
                user_id="local_user",
            )
        )

        _, kwargs = l2.batch_list_current_relationships.call_args
        assert "user:local_user" in kwargs["entity_ids"]


class TestServiceFallback:
    @pytest.mark.asyncio
    async def test_empty_l1_primary_recovers_exact_summary_evidence(self, tmp_path, runtime_paths_with_schema):
        from magi.memory.hybrid_retrieval.models import L3Conditions

        summary = {"summary_id": "recovered", "content": "My workstation has 32GB RAM.", "source_event_ids": ["e1"]}
        l1 = _make_l1_store([])
        l1.fetch_events.return_value = [_summary_original("e1")]
        l3 = _make_l3_store(tmp_path, [summary])
        svc = HybridRetrievalService(
            _make_memory(
                l1=l1, l3=l3, l2=_make_governance_l2_store(),
                memory_db_path=runtime_paths_with_schema.memory_db_path,
            ),
            config=RetrievalConfig(intent_decider_llm_enabled=False),
        )
        svc._intent_decider.decide = AsyncMock(
            return_value=IntentDecision(
                source="rule_fallback",
                query_mode="summary",
                plans=[
                    LayerQueryPlan(
                        layer="L1", conditions=L1Conditions(content_query="workstation RAM")
                    ),
                    LayerQueryPlan(
                        layer="L3",
                        conditions=L3Conditions(content_query="workstation RAM"),
                        is_fallback=True,
                    ),
                ],
            )
        )
        result = await svc.query(_make_request(query="workstation RAM", query_mode="summary"))
        assert result.trace["fallback_triggered"] is True
        assert result.l1_events == []
        assert [(row["summary_id"], row["content"]) for row in result.l3_reflections] == [
            ("recovered", summary["content"])
        ]
        assert [
            (row["layer"], row["fallback"], row["status"], row["count"])
            for row in result.trace["plan_executions"]
        ] == [("L1", False, "ok", 0), ("L3", True, "ok", 1)]
        l1.bm25_search.assert_awaited_once()
        l3.bm25_search.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_no_fallback_when_primary_has_results(self):
        """If primary handler returns results, no fallback should be triggered.

        Uses a real L1EventStore (with FTS5) to get actual search results.
        """
        import tempfile
        import time
        from magi.memory.event_contracts import (
            IngestTarget,
            MemoryDomain,
            MemoryEvent,
            RetentionClass,
            TomDepth,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = f"{tmpdir}/test_l1.db"
            real_l1 = build_l1_store(db_path=db_path, vector_enabled=False)
            now = time.time()
            event = MemoryEvent(
                event_id="e1",
                correlation_id="c1",
                timestamp=now,
                created_at=now,
                event_type="Test",
                source="test",
                source_item_id=None,
                memory_domain=MemoryDomain.USER_AUTHORED,
                ingest_target=IngestTarget.L1_ONLY,
                cognition_eligible=False,
                tom_depth=TomDepth.NONE,
                retention_class=RetentionClass.COMPRESSIBLE,
                session_id=None,
                turn_id=None,
                user_id=None,
                task_id=None,
                content="something interesting here",
                author_type="user",
                content_type="text",
                importance_score=0.5,
                level=1,
            )
            await real_l1.store(event)

            # Verify the event is searchable directly
            bm25 = await real_l1.bm25_search("something", limit=5)
            assert len(bm25) > 0, f"BM25 should find the event, got: {bm25}"

            l3 = AsyncMock()
            l3.search_summaries.return_value = []
            mem = _make_memory(
                l1=real_l1,
                l2=_make_governance_l2_store(),
                l3=l3,
            )
            config = RetrievalConfig(
                intent_decider_llm_enabled=False,
            )
            svc = HybridRetrievalService(mem, config=config)
            result = await svc.query(_make_request(query="something", session_id=None, user_id=None))
            assert len(result.l1_events) >= 1, f"Expected L1 results, trace={result.trace}"
            assert result.trace.get("fallback_triggered") is not True

    @pytest.mark.asyncio
    async def test_rule_backstop_runs_when_llm_primary_returns_no_results(self):
        mem = _make_memory(l2=_make_governance_l2_store())
        svc = HybridRetrievalService(mem, config=RetrievalConfig(intent_decider_llm_enabled=False))
        llm_plan = LayerQueryPlan(
            layer="L1",
            conditions=L1Conditions(content_query="attended event first", limit=10),
            is_fallback=False,
        )
        rule_plan = LayerQueryPlan(
            layer="L1",
            conditions=L1Conditions(
                content_query="Effective Time Management Data Analysis using Python", limit=10
            ),
            is_fallback=False,
        )
        svc._intent_decider.decide = AsyncMock(
            return_value=IntentDecision(
                query_mode="event_stream",
                plans=[llm_plan],
                source="llm",
                reasoning="llm optimized away the concrete event names",
            )
        )
        svc._intent_decider._rule_engine.evaluate = MagicMock(
            return_value=IntentDecision(
                query_mode="event_stream",
                plans=[rule_plan],
                source="rule_fallback",
                reasoning="rule keeps original query",
            )
        )

        recovered_event = {
            "event_id": "evt-webinar",
            "session_id": "answer_1c6b85ea_2",
            "turn_id": "answer_1c6b85ea_2:turn-3",
            "timestamp": 15.0,
            "content": 'I participated in a webinar on "Data Analysis using Python" two months ago.',
            "author_type": "user",
        }

        async def _execute_plan_side_effect(plan, **kwargs):
            if plan.conditions.content_query == llm_plan.conditions.content_query:
                return []
            if plan.conditions.content_query == rule_plan.conditions.content_query:
                return [recovered_event]
            raise AssertionError(f"Unexpected query plan: {plan.conditions.content_query}")

        with patch(
            "magi.memory.hybrid_retrieval.service_plan_execution.execute_layer_plan",
            new=AsyncMock(side_effect=_execute_plan_side_effect),
        ):
            result = await svc.query(
                _make_request(
                    query="Which event did I attend first, the 'Effective Time Management' workshop or the 'Data Analysis using Python' webinar?"
                )
            )

        assert [event["event_id"] for event in result.l1_events] == ["evt-webinar"]
        assert result.trace["primary_count"] == 1
        assert result.trace["rule_backstop_triggered"] is True

    @pytest.mark.asyncio
    async def test_rule_backstop_runs_when_llm_primary_misses_a_quoted_candidate(self):
        mem = _make_memory(l2=_make_governance_l2_store())
        svc = HybridRetrievalService(mem, config=RetrievalConfig(intent_decider_llm_enabled=False))
        llm_plan = LayerQueryPlan(
            layer="L1",
            conditions=L1Conditions(content_query="compare learning events", limit=10),
            is_fallback=False,
        )
        rule_plan = LayerQueryPlan(
            layer="L1",
            conditions=L1Conditions(
                content_query="Effective Time Management Data Analysis using Python", limit=10
            ),
            is_fallback=False,
        )
        svc._intent_decider.decide = AsyncMock(
            return_value=IntentDecision(
                query_mode="event_stream",
                plans=[llm_plan],
                source="llm",
                reasoning="llm picked broader semantic wording",
            )
        )
        svc._intent_decider._rule_engine.evaluate = MagicMock(
            return_value=IntentDecision(
                query_mode="event_stream",
                plans=[rule_plan],
                source="rule_fallback",
                reasoning="rule preserves quoted event names",
            )
        )

        llm_events = [
            {
                "event_id": "evt-webinar",
                "session_id": "answer_1c6b85ea_2",
                "turn_id": "answer_1c6b85ea_2:turn-3",
                "timestamp": 15.0,
                "content": 'I participated in a webinar on "Data Analysis using Python" two months ago.',
                "author_type": "user",
            },
            {
                "event_id": "evt-generic",
                "session_id": "answer_1c6b85ea_1",
                "turn_id": "answer_1c6b85ea_1:turn-3",
                "timestamp": 3.0,
                "content": "I'll definitely check out these recommendations.",
                "author_type": "user",
            },
        ]
        rule_event = {
            "event_id": "evt-workshop",
            "session_id": "answer_1c6b85ea_1",
            "turn_id": "answer_1c6b85ea_1:turn-11",
            "timestamp": 11.0,
            "content": 'I attended the "Effective Time Management" workshop last Saturday.',
            "author_type": "user",
        }

        async def _execute_plan_side_effect(plan, **kwargs):
            if plan.conditions.content_query == llm_plan.conditions.content_query:
                return llm_events
            if plan.conditions.content_query == rule_plan.conditions.content_query:
                return [rule_event]
            raise AssertionError(f"Unexpected query plan: {plan.conditions.content_query}")

        with patch(
            "magi.memory.hybrid_retrieval.service_plan_execution.execute_layer_plan",
            new=AsyncMock(side_effect=_execute_plan_side_effect),
        ):
            result = await svc.query(
                _make_request(
                    query="Which event did I attend first, the 'Effective Time Management' workshop or the 'Data Analysis using Python' webinar?"
                )
            )

        assert {event["event_id"] for event in result.l1_events} == {
            "evt-webinar",
            "evt-generic",
            "evt-workshop",
        }
        assert result.trace["rule_backstop_triggered"] is True
        assert result.trace["rule_backstop_reason"] == "missing_quoted_coverage"

    @pytest.mark.asyncio
    async def test_rule_backstop_runs_when_llm_primary_misses_an_unquoted_comparison_candidate(
        self,
    ):
        mem = _make_memory(l2=_make_governance_l2_store())
        svc = HybridRetrievalService(mem, config=RetrievalConfig(intent_decider_llm_enabled=False))
        llm_plan = LayerQueryPlan(
            layer="L1",
            conditions=L1Conditions(content_query="compare February vehicle care", limit=10),
            is_fallback=False,
        )
        rule_plan = LayerQueryPlan(
            layer="L1",
            conditions=L1Conditions(content_query="bike car February", limit=10),
            is_fallback=False,
        )
        svc._intent_decider.decide = AsyncMock(
            return_value=IntentDecision(
                query_mode="event_stream",
                plans=[llm_plan],
                source="llm",
                reasoning="llm broadened the comparison into a generic maintenance query",
            )
        )
        svc._intent_decider._rule_engine.evaluate = MagicMock(
            return_value=IntentDecision(
                query_mode="event_stream",
                plans=[rule_plan],
                source="rule_fallback",
                reasoning="rule preserves both compared vehicles",
            )
        )

        llm_events = [
            {
                "event_id": "evt-bike",
                "session_id": "answer_b535969f_2",
                "turn_id": "answer_b535969f_2:turn-11",
                "timestamp": 11.0,
                "content": "I got my bike repaired back in mid-February.",
                "author_type": "user",
            }
        ]
        rule_event = {
            "event_id": "evt-car",
            "session_id": "answer_b535969f_1",
            "turn_id": "answer_b535969f_1:turn-1",
            "timestamp": 1.0,
            "content": "I washed my current Corolla on Monday, February 27th.",
            "author_type": "user",
        }

        async def _execute_plan_side_effect(plan, **kwargs):
            if plan.conditions.content_query == llm_plan.conditions.content_query:
                return llm_events
            if plan.conditions.content_query == rule_plan.conditions.content_query:
                return [rule_event]
            raise AssertionError(f"Unexpected query plan: {plan.conditions.content_query}")

        with patch(
            "magi.memory.hybrid_retrieval.service_plan_execution.execute_layer_plan",
            new=AsyncMock(side_effect=_execute_plan_side_effect),
        ):
            result = await svc.query(
                _make_request(
                    query="Which vehicle did I take care of first in February, the bike or the car?"
                )
            )

        assert {event["event_id"] for event in result.l1_events} == {"evt-bike", "evt-car"}
        assert result.trace["rule_backstop_triggered"] is True
        assert result.trace["rule_backstop_reason"] == "missing_comparison_coverage"

    @pytest.mark.asyncio
    async def test_rule_backstop_runs_when_unquoted_comparison_spans_only_appear_in_one_noisy_event(
        self,
    ):
        mem = _make_memory(l2=_make_governance_l2_store())
        svc = HybridRetrievalService(mem, config=RetrievalConfig(intent_decider_llm_enabled=False))
        llm_plan = LayerQueryPlan(
            layer="L1",
            conditions=L1Conditions(content_query="vehicle care order in February", limit=10),
            is_fallback=False,
        )
        rule_plan = LayerQueryPlan(
            layer="L1",
            conditions=L1Conditions(content_query="bike car February maintenance", limit=10),
            is_fallback=False,
        )
        svc._intent_decider.decide = AsyncMock(
            return_value=IntentDecision(
                query_mode="event_stream",
                plans=[llm_plan],
                source="llm",
                reasoning="llm found one semantically related event that mentions both vehicles",
            )
        )
        svc._intent_decider._rule_engine.evaluate = MagicMock(
            return_value=IntentDecision(
                query_mode="event_stream",
                plans=[rule_plan],
                source="rule_fallback",
                reasoning="rule broadens search to recover separate vehicle events",
            )
        )

        llm_events = [
            {
                "event_id": "evt-mixed",
                "session_id": "answer_b535969f_1",
                "turn_id": "answer_b535969f_1:turn-9",
                "timestamp": 21.0,
                "content": (
                    "I recently had to take my bike in for repairs, and it made me realize how much "
                    "I rely on my car for daily errands."
                ),
                "author_type": "user",
            }
        ]
        rule_events = [
            {
                "event_id": "evt-bike",
                "session_id": "answer_b535969f_2",
                "turn_id": "answer_b535969f_2:turn-11",
                "timestamp": 11.0,
                "content": "I got my bike repaired back in mid-February.",
                "author_type": "user",
            },
            {
                "event_id": "evt-car",
                "session_id": "answer_b535969f_1",
                "turn_id": "answer_b535969f_1:turn-1",
                "timestamp": 1.0,
                "content": "I washed my current Corolla on Monday, February 27th.",
                "author_type": "user",
            },
        ]

        async def _execute_plan_side_effect(plan, **kwargs):
            if plan.conditions.content_query == llm_plan.conditions.content_query:
                return llm_events
            if plan.conditions.content_query == rule_plan.conditions.content_query:
                return rule_events
            raise AssertionError(f"Unexpected query plan: {plan.conditions.content_query}")

        with patch(
            "magi.memory.hybrid_retrieval.service_plan_execution.execute_layer_plan",
            new=AsyncMock(side_effect=_execute_plan_side_effect),
        ):
            result = await svc.query(
                _make_request(
                    query="Which vehicle did I take care of first in February, the bike or the car?"
                )
            )

        assert {event["event_id"] for event in result.l1_events} == {
            "evt-mixed",
            "evt-bike",
            "evt-car",
        }
        assert result.trace["rule_backstop_triggered"] is True
        assert result.trace["rule_backstop_reason"] == "missing_comparison_coverage"

    @pytest.mark.asyncio
    async def test_comparison_backstop_runs_candidate_queries_when_rule_backstop_still_misses_coverage(
        self,
    ):
        mem = _make_memory(l2=_make_governance_l2_store())
        svc = HybridRetrievalService(mem, config=RetrievalConfig(intent_decider_llm_enabled=False))
        llm_plan = LayerQueryPlan(
            layer="L1",
            conditions=L1Conditions(content_query="vehicle care order in February", limit=10),
            is_fallback=False,
        )
        rule_plan = LayerQueryPlan(
            layer="L1",
            conditions=L1Conditions(
                content_query="Which vehicle did I take care of first in February, the bike or the car?",
                limit=10,
            ),
            is_fallback=False,
        )
        svc._intent_decider.decide = AsyncMock(
            return_value=IntentDecision(
                query_mode="event_stream",
                plans=[llm_plan],
                source="llm",
                reasoning="llm found one related comparison event",
            )
        )
        svc._intent_decider._rule_engine.evaluate = MagicMock(
            return_value=IntentDecision(
                query_mode="event_stream",
                plans=[rule_plan],
                source="rule_fallback",
                reasoning="rule retries the original query",
            )
        )

        mixed_event = {
            "event_id": "evt-mixed",
            "session_id": "answer_b535969f_1",
            "turn_id": "answer_b535969f_1:turn-9",
            "timestamp": 21.0,
            "content": "I recently had to take my bike in for repairs, and it made me realize how much I rely on my car.",
            "author_type": "user",
        }
        car_event = {
            "event_id": "evt-car",
            "session_id": "answer_b535969f_1",
            "turn_id": "answer_b535969f_1:turn-1",
            "timestamp": 1.0,
            "content": "I washed my current Corolla on Monday, February 27th.",
            "author_type": "user",
        }

        async def _execute_plan_side_effect(plan, **kwargs):
            query = plan.conditions.content_query
            if query == llm_plan.conditions.content_query:
                return [mixed_event]
            if query == rule_plan.conditions.content_query:
                return [mixed_event]
            if query == "bike february":
                return []
            if query == "car february":
                return [car_event]
            raise AssertionError(f"Unexpected query plan: {query}")

        with patch(
            "magi.memory.hybrid_retrieval.service_plan_execution.execute_layer_plan",
            new=AsyncMock(side_effect=_execute_plan_side_effect),
        ):
            result = await svc.query(
                _make_request(
                    query="Which vehicle did I take care of first in February, the bike or the car?"
                )
            )

        assert {event["event_id"] for event in result.l1_events} == {"evt-mixed", "evt-car"}
        assert result.trace["comparison_backstop_triggered"] is True
        assert result.trace["comparison_backstop_count"] == 3

    @pytest.mark.parametrize(
        "time_suffix, expected", [("", "missing_comparison_coverage"), (" on February 12", None)]
    )
    def test_comparison_coverage_requires_time_for_each_otherwise_distinct_event(
        self, time_suffix, expected
    ):
        payload = RetrievalPayload(
            l1_events=[
                {
                    "event_id": "bike",
                    "content": "I repaired the bike on February 10.",
                    "author_type": "user",
                },
                {
                    "event_id": "car",
                    "content": f"I repaired the car{time_suffix}.",
                    "author_type": "user",
                },
            ]
        )
        assert (
            HybridRetrievalService._rule_backstop_reason(
                query="Which vehicle did I take care of first in February, the bike or the car?",
                payload=payload,
                decision_source="llm",
            )
            == expected
        )

    def test_rule_backstop_triggers_when_l1_empty_but_l2_has_data(self):
        """When the LLM routes entirely to L2, the backstop should trigger
        so that L1 full-text search fills the conversation-context gap."""
        payload = RetrievalPayload(
            l1_events=[],
            l2_relationships=[{"subject": "user", "predicate": "owns", "object": "hamster"}],
            l2_assertions=[],
        )
        reason = HybridRetrievalService._rule_backstop_reason(
            query="What is the name of my hamster?",
            payload=payload,
            decision_source="llm",
        )
        assert reason == "l1_empty_with_l2_data"

    def test_rule_backstop_does_not_trigger_when_l1_has_events(self):
        """When L1 already has events, no backstop is needed for L1 gap."""
        payload = RetrievalPayload(
            l1_events=[{"event_id": "e1", "content": "My hamster is named Biscuit"}],
            l2_relationships=[{"subject": "user", "predicate": "owns", "object": "hamster"}],
        )
        reason = HybridRetrievalService._rule_backstop_reason(
            query="What is the name of my hamster?",
            payload=payload,
            decision_source="llm",
        )
        assert reason is None

    @pytest.mark.asyncio
    async def test_comparison_backstop_runs_for_rule_fallback_when_primary_is_empty(self):
        mem = _make_memory(l2=_make_governance_l2_store())
        svc = HybridRetrievalService(mem, config=RetrievalConfig(intent_decider_llm_enabled=False))
        rule_plan = LayerQueryPlan(
            layer="L1",
            conditions=L1Conditions(
                content_query="Which vehicle did I take care of first in February, the bike or the car?",
                limit=10,
            ),
            is_fallback=False,
        )
        svc._intent_decider.decide = AsyncMock(
            return_value=IntentDecision(
                query_mode="event_stream",
                plans=[rule_plan],
                source="rule_fallback",
                reasoning="rule routed directly to L1",
            )
        )

        bike_event = {
            "event_id": "evt-bike",
            "session_id": "answer_b535969f_2",
            "turn_id": "answer_b535969f_2:turn-11",
            "timestamp": 11.0,
            "content": "I got my bike repaired back in mid-February.",
            "author_type": "user",
        }
        car_event = {
            "event_id": "evt-car",
            "session_id": "answer_b535969f_1",
            "turn_id": "answer_b535969f_1:turn-1",
            "timestamp": 1.0,
            "content": "I washed my current Corolla on Monday, February 27th.",
            "author_type": "user",
        }

        async def _execute_plan_side_effect(plan, **kwargs):
            query = plan.conditions.content_query
            if query == rule_plan.conditions.content_query:
                return []
            if query == "bike february":
                return [bike_event]
            if query == "car february":
                return [car_event]
            raise AssertionError(f"Unexpected query plan: {query}")

        with patch(
            "magi.memory.hybrid_retrieval.service_plan_execution.execute_layer_plan",
            new=AsyncMock(side_effect=_execute_plan_side_effect),
        ):
            result = await svc.query(
                _make_request(
                    query="Which vehicle did I take care of first in February, the bike or the car?"
                )
            )

        assert {event["event_id"] for event in result.l1_events} == {"evt-bike", "evt-car"}
        assert result.trace["comparison_backstop_triggered"] is True

    @pytest.mark.asyncio
    async def test_comparison_backstop_uses_quoted_spans_for_single_quoted_entities(self):
        """When entities are single-quoted ('The Crown' or 'Game of Thrones'),
        extract_comparison_spans returns [] but extract_quoted_spans succeeds."""
        mem = _make_memory(l2=_make_governance_l2_store())
        svc = HybridRetrievalService(mem, config=RetrievalConfig(intent_decider_llm_enabled=False))
        llm_plan = LayerQueryPlan(
            layer="L1",
            conditions=L1Conditions(
                content_query="The Crown vs Game of Thrones watch order", limit=10
            ),
            is_fallback=False,
        )
        rule_plan = LayerQueryPlan(
            layer="L1",
            conditions=L1Conditions(
                content_query="Which show did I start watching first, 'The Crown' or 'Game of Thrones'?",
                limit=10,
            ),
            is_fallback=False,
        )
        svc._intent_decider.decide = AsyncMock(
            return_value=IntentDecision(
                query_mode="event_stream",
                plans=[llm_plan],
                source="llm",
                reasoning="llm found comparison question",
            )
        )
        svc._intent_decider._rule_engine.evaluate = MagicMock(
            return_value=IntentDecision(
                query_mode="event_stream",
                plans=[rule_plan],
                source="rule_fallback",
                reasoning="rule retries the original query",
            )
        )

        got_event = {
            "event_id": "evt-got",
            "session_id": "answer_fb793c87_2",
            "turn_id": "answer_fb793c87_2:turn-1",
            "timestamp": 10.0,
            "content": "I've been meaning to check out Game of Thrones for a while, and I finally started it about a month ago.",
            "author_type": "user",
        }
        crown_event = {
            "event_id": "evt-crown",
            "session_id": "answer_abc12345_1",
            "turn_id": "answer_abc12345_1:turn-3",
            "timestamp": 5.0,
            "content": "I started watching The Crown last week and I'm really enjoying it so far.",
            "author_type": "user",
        }

        async def _execute_plan_side_effect(plan, **kwargs):
            query = plan.conditions.content_query
            if query == llm_plan.conditions.content_query:
                return [got_event]
            if query == rule_plan.conditions.content_query:
                return [got_event]
            if query == "crown":
                return [crown_event]
            if query == "game throne":
                return [got_event]
            raise AssertionError(f"Unexpected query plan: {query}")

        with patch(
            "magi.memory.hybrid_retrieval.service_plan_execution.execute_layer_plan",
            new=AsyncMock(side_effect=_execute_plan_side_effect),
        ):
            result = await svc.query(
                _make_request(
                    query="Which show did I start watching first, 'The Crown' or 'Game of Thrones'?"
                )
            )

        assert {event["event_id"] for event in result.l1_events} == {"evt-got", "evt-crown"}
        assert result.trace["comparison_backstop_triggered"] is True


class TestServiceEvidencePackaging:
    @pytest.mark.asyncio
    async def test_builds_grouped_l1_evidence_bundles_with_neighbors(self):
        session_events = [
            {
                "event_id": "e1",
                "session_id": "s-car",
                "turn_id": "s-car:turn-1",
                "session_seq": 0,
                "timestamp": 1000.0,
                "content": "I scheduled the first service for my new car.",
                "author_type": "user",
            },
            {
                "event_id": "e2",
                "session_id": "s-car",
                "turn_id": "s-car:turn-2",
                "session_seq": 1,
                "timestamp": 1010.0,
                "content": "The service went smoothly at the dealership.",
                "author_type": "assistant",
            },
            {
                "event_id": "e3",
                "session_id": "s-car",
                "turn_id": "s-car:turn-3",
                "session_seq": 2,
                "timestamp": 1020.0,
                "content": "After the first service, the GPS system stopped working correctly.",
                "author_type": "user",
                "retrieval_trace": {"base_rrf_score": 0.9},
            },
            {
                "event_id": "e4",
                "session_id": "s-car",
                "turn_id": "s-car:turn-4",
                "session_seq": 3,
                "timestamp": 1030.0,
                "content": "The dealership replaced the GPS unit and fixed the problem.",
                "author_type": "assistant",
            },
        ]
        l1 = _make_l1_store(session_events)
        l1.query_events = AsyncMock(return_value=list(reversed(session_events)))
        mem = _make_memory(l1=l1, l2=_make_governance_l2_store())
        svc = HybridRetrievalService(mem, config=RetrievalConfig(intent_decider_llm_enabled=False))
        svc._intent_decider.decide = AsyncMock(
            return_value=IntentDecision(
                query_mode="event_stream",
                plans=[
                    LayerQueryPlan(
                        layer="L1", conditions=L1Conditions(content_query="gps issue", limit=5)
                    )
                ],
                source="rule_fallback",
                reasoning="test",
            )
        )

        hit = dict(session_events[2], reranker_score=0.9)
        with patch(
            "magi.memory.hybrid_retrieval.service_plan_execution.execute_layer_plan",
            new=AsyncMock(return_value=[hit]),
        ):
            result = await svc.query(
                _make_request(query="What was the first issue after the first service?")
            )

        assert len(result.l1_evidence_bundles) == 1
        bundle = result.l1_evidence_bundles[0]
        assert bundle["session_id"] == "s-car"
        assert bundle["hit_event_ids"] == ["e3"]
        assert [event["event_id"] for event in bundle["events"]] == ["e1", "e2", "e3", "e4"]
        assert bundle["neighbor_expansion_applied"] is True
        assert result.trace["l1_evidence_bundle_count"] == 1

    @pytest.mark.asyncio
    async def test_builds_timeline_summary_from_l1_evidence_bundles(self):
        session_events = [
            {
                "event_id": "e1",
                "session_id": "s-webinar",
                "turn_id": "s-webinar:turn-3",
                "timestamp": 15.0,
                "content": "I participated in the 'Data Analysis using Python' webinar two months ago.",
                "author_type": "user",
            },
            {
                "event_id": "e2",
                "session_id": "s-workshop",
                "turn_id": "s-workshop:turn-11",
                "timestamp": 21.0,
                "content": "I attended the 'Effective Time Management' workshop last Saturday.",
                "author_type": "user",
            },
        ]
        for event in session_events:
            event.update(user_id="u1", l1_retrieval_scope="fact_authoritative")
        session_events.reverse()
        l1 = _make_l1_store(session_events)
        l1.query_events = AsyncMock(side_effect=[session_events[:1], session_events[1:]])
        mem = _make_memory(l1=l1, l2=_make_governance_l2_store())
        svc = HybridRetrievalService(mem, config=RetrievalConfig(intent_decider_llm_enabled=False))
        svc._intent_decider.decide = AsyncMock(
            return_value=IntentDecision(
                query_mode="event_stream",
                plans=[
                    LayerQueryPlan(
                        layer="L1", conditions=L1Conditions(content_query="event order", limit=5)
                    )
                ],
                source="rule_fallback",
                reasoning="test",
            )
        )

        scored_events = [dict(e, reranker_score=0.8) for e in session_events]
        with patch(
            "magi.memory.hybrid_retrieval.service_plan_execution.execute_layer_plan",
            new=AsyncMock(return_value=scored_events),
        ):
            result = await svc.query(
                _make_request(
                    query="Which event did I attend first, the 'Effective Time Management' workshop or the 'Data Analysis using Python' webinar?",
                    session_id=None,
                )
            )

        assert [item["supporting_event_ids"] for item in result.l1_timeline_summary] == [
            ["e1"],
            ["e2"],
        ]
        assert [row["timestamp"] for row in result.l1_timeline_summary] == [15.0, 21.0]
        assert result.trace["l1_timeline_summary_count"] == 2

    @pytest.mark.asyncio
    async def test_timeline_summary_keeps_earlier_service_anchor_from_same_session(self):
        service_session_events = [
            {
                "event_id": "e1",
                "session_id": "s-service",
                "turn_id": "s-service:turn-1",
                "session_seq": 0,
                "timestamp": 1.0,
                "content": "I just got my new car serviced for the first time on March 15th.",
                "author_type": "user",
            },
            {
                "event_id": "e2",
                "session_id": "s-service",
                "turn_id": "s-service:turn-2",
                "session_seq": 1,
                "timestamp": 2.0,
                "content": "I'm glad to hear the first service went smoothly.",
                "author_type": "assistant",
            },
            {
                "event_id": "e3",
                "session_id": "s-service",
                "turn_id": "s-service:turn-3",
                "session_seq": 2,
                "timestamp": 3.0,
                "content": "Do you think it's a good idea to get a wax and detailing done every 3-4 months?",
                "author_type": "user",
                "retrieval_trace": {"base_rrf_score": 0.8},
            },
            {
                "event_id": "e4",
                "session_id": "s-service",
                "turn_id": "s-service:turn-4",
                "session_seq": 3,
                "timestamp": 4.0,
                "content": "Waxing every few months can help protect the paint.",
                "author_type": "assistant",
            },
        ]
        issue_session_events = [
            {
                "event_id": "e5",
                "session_id": "s-issue",
                "turn_id": "s-issue:turn-3",
                "session_seq": 0,
                "timestamp": 15.0,
                "content": "After the first service, the GPS system stopped working correctly on 3/22.",
                "author_type": "user",
                "retrieval_trace": {"base_rrf_score": 0.9},
            }
        ]
        for event in service_session_events + issue_session_events:
            event.update(user_id="u1", l1_retrieval_scope="fact_authoritative")
        l1 = _make_l1_store(service_session_events + issue_session_events)
        l1.query_events = AsyncMock(side_effect=[service_session_events, issue_session_events])
        mem = _make_memory(l1=l1, l2=_make_governance_l2_store())
        svc = HybridRetrievalService(mem, config=RetrievalConfig(intent_decider_llm_enabled=False))
        svc._intent_decider.decide = AsyncMock(
            return_value=IntentDecision(
                query_mode="event_stream",
                plans=[
                    LayerQueryPlan(
                        layer="L1",
                        conditions=L1Conditions(
                            content_query="first issue after first service", limit=5
                        ),
                    )
                ],
                source="rule_fallback",
                reasoning="test",
            )
        )

        with patch(
            "magi.memory.hybrid_retrieval.service_plan_execution.execute_layer_plan",
            new=AsyncMock(return_value=[service_session_events[2], issue_session_events[0]]),
        ):
            result = await svc.query(
                _make_request(
                    query="What was the first issue I had with my new car after its first service?",
                    session_id=None,
                )
            )

        assert [item["supporting_event_ids"] for item in result.l1_timeline_summary] == [
            ["e1"],
            ["e5"],
        ]


class TestL2TemporalInjection:
    """Verify that L2 plan is injected when query has temporal anchors but LLM routed to L1-only."""


    @pytest.mark.asyncio
    async def test_temporal_injection_does_not_guess_subject_from_prose(self):
        """A time restriction does not establish the queried subject's semantic role."""
        l1 = _make_l1_store([])
        l2 = AsyncMock()
        mem = _make_memory(l1=l1, l2=l2)
        svc = HybridRetrievalService(mem, config=RetrievalConfig(intent_decider_llm_enabled=False))
        payload = RetrievalPayload(trace={})
        request = _make_request(query="What did I buy 10 days ago?")
        parsed_range = TimeRange(start=100.0, end=200.0)

        # Simulate LLM routing to L1 only (no L2 plan)
        l1_only_plans = [
            LayerQueryPlan(
                layer="L1",
                conditions=L1Conditions(content_query=request.query, limit=10),
                time_range=parsed_range,
                is_fallback=False,
            )
        ]
        augmented = svc._augment_primary_plans(l1_only_plans, request=request, payload=payload)

        l2_plans = [p for p in augmented if p.layer == "L2"]
        assert len(l2_plans) == 1
        assert l2_plans[0].conditions.subject_hint is None
        assert l2_plans[0].time_range is parsed_range
        assert payload.trace.get("l2_temporal_injected") is True

    def test_explicit_time_range_injects_l2_without_temporal_words(self):
        mem = _make_memory(l1=_make_l1_store([]), l2=AsyncMock())
        svc = HybridRetrievalService(
            mem,
            config=RetrievalConfig(intent_decider_llm_enabled=False),
        )
        as_of = 1_700_000_000.0
        request = _make_request(
            query="Summarize my activity",
            time_range={"as_of": as_of},
            context_scope=context_scope(project="magi", activity="coding"),
        )
        decision = IntentDecision(
            query_mode="event_stream",
            plans=[
                LayerQueryPlan(
                    layer="L1",
                    conditions=L1Conditions(content_query=request.query),
                )
            ],
            time_range=TimeRange(as_of=as_of),
        )
        payload = RetrievalPayload(trace={})

        prepared = svc._prepare_primary_plans(
            decision,
            request=request,
            payload=payload,
        )

        l1_plan = next(plan for plan in prepared if plan.layer == "L1")
        l2_plan = next(plan for plan in prepared if plan.layer == "L2")
        assert l1_plan.time_range is decision.time_range
        assert l1_plan.conditions.context_scope == request.context_scope
        assert l2_plan.time_range is decision.time_range
        assert l2_plan.conditions.context_scope == request.context_scope
        assert l2_plan.time_range.as_of == as_of
        assert payload.trace["l2_temporal_injected"] is True

    @pytest.mark.asyncio
    async def test_explicit_time_range_executes_existing_l2_plan_once(self):
        svc = HybridRetrievalService(
            _make_memory(), config=RetrievalConfig(intent_decider_llm_enabled=False)
        )
        period = TimeRange(start=100.0, end=200.0)
        svc._intent_decider.decide = AsyncMock(
            return_value=IntentDecision(
                source="rule_fallback",
                query_mode="exact_fact",
                time_range=period,
                plans=[
                    LayerQueryPlan(layer="L1", conditions=L1Conditions(content_query="activity")),
                    LayerQueryPlan(layer="L2", conditions=L2Conditions(content_query="activity")),
                ],
            )
        )
        result = await svc.query(
            _make_request(query="activity", time_range={"start": 100.0, "end": 200.0})
        )
        assert result.trace.get("l2_temporal_injected") is None
        assert [row["layer"] for row in result.trace["plan_executions"]] == ["L1", "L2"]


class TestServiceErrorHandling:
    @pytest.mark.asyncio
    async def test_handler_failure_is_awaited_and_recorded_without_fabricated_evidence(self):
        svc = HybridRetrievalService(
            _make_memory(l1=_make_l1_store([])),
            config=RetrievalConfig(intent_decider_llm_enabled=False),
        )
        failure = AsyncMock(side_effect=RuntimeError("storage unavailable"))
        with patch("magi.memory.hybrid_retrieval.service_plan_execution.execute_layer_plan", failure):
            result = await svc.query(_make_request(query_mode="event_stream"))
        failure.assert_awaited_once()
        assert failure.await_args.args[0].layer == "L1"
        assert result.l1_events == []
        assert result.trace["plan_executions"] == [
            {
                "label": "Primary plan",
                "layer": "L1",
                "fallback": False,
                "status": "error",
                "error": "storage unavailable",
            }
        ]

    @pytest.mark.asyncio
    async def test_l0_failure_preserves_l1_evidence(self):
        l0 = AsyncMock()
        l0.get_prompt_workbench_projection.side_effect = RuntimeError("l0 error")
        event = {
            "event_id": "e1",
            "content": "My workstation has 32GB RAM.",
            "timestamp": 1000.0,
            "author_type": "user",
        }
        svc = HybridRetrievalService(
            _make_memory(l0=l0, l1=_make_l1_store([event])),
            config=RetrievalConfig(intent_decider_llm_enabled=False),
        )
        result = await svc.query(_make_request(query="workstation RAM", query_mode="event_stream"))
        l0.get_prompt_workbench_projection.assert_awaited_once_with("s1", query="workstation RAM")
        assert result.l0_workbench == []
        assert [(row["event_id"], row["content"]) for row in result.l1_events] == [
            ("e1", event["content"])
        ]
