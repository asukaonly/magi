"""Measure offline source recall through the memory_query tool used in chat."""

from __future__ import annotations

import json
import os
import time
from collections.abc import Awaitable, Callable
from contextlib import AbstractContextManager
from pathlib import Path
from statistics import median
from types import SimpleNamespace
from typing import Any, Iterator
from unittest.mock import AsyncMock, patch

import pytest
from _shared.capability_tools import invoke_tool
from magi_plugin_sdk.context import PluginContext
from magi_plugin_sdk.runtime import PluginConnection, SourceChange, SourceChangeBatch
from magi_plugin_sdk.sources import ActivityFacet, Source, SourceActivity, SourceNarration, SourceOutput

from _shared.memory_schema import apply_memory_shared_schema
from _shared.memory_stores import build_memory_store
from magi.awareness.ingestion_gateway import SourceIngestionGateway
from magi.awareness.source_ingestion import SourceBatchIngestor
from magi.awareness.source_store import SourceStore
from magi.bootstrap.tool_capabilities import build_tool_capabilities
from magi.config import get_config
from magi.config.cross_encoder_registry import get_cross_encoder_registry
from magi.config.local_embedding_registry import get_local_embedding_registry
from magi.config.models import EmbeddingMode, LocalEmbeddingModelSource
from magi.core.container import get_container
from magi.memory.embedding.embedding_service import MemoryEmbeddingService
from magi.memory.hybrid_retrieval.cross_encoder import CrossEncoderReranker
from magi.memory.hybrid_retrieval.models import RetrievalConfig
from magi.memory.hybrid_retrieval.service import HybridRetrievalService
from magi.memory.l3.models import L3Candidate
from magi.memory.onnx_variants import resolve_variant_name, resolve_variant_path
from magi.memory.source_ingestion import SourceEventCommitter
from magi.memory.unified_store import MemoryStoreTuning, UnifiedMemoryStore
from magi.plugins.projections import PluginProjectionService
from magi.plugins.sources import SourceRegistry
from magi.memory.use_context import OWNER_PRIVATE, UseContext, bind_use
from magi.tools.builtin.memory_query_tool import MemoryQueryTool
from magi.core.tool_context import ToolExecutionContext
from magi.utils.runtime import RuntimePaths, get_runtime_paths
from recall_measurement import StageCapture


FIXTURES = Path(__file__).parent / "fixtures"
DAY = 86400
LIMIT = 5


def explicit_owner_read() -> AbstractContextManager[UseContext]:
    """Run the source fixtures inside a host-authorized personal search."""
    return bind_use(UseContext.capture(
        owner_id="local_user", sender_ref="local_user", persona_id=None, purpose="chat",
        visibility_scope=OWNER_PRIVATE, explicit_lookup=True,
    ))


class FixtureSource(Source):
    async def build_output(self, item: dict[str, Any]) -> SourceOutput:
        facet = ActivityFacet(self.source_type, self.source_type, self.source_type)
        return self._build_output(
            source_item_id=item["id"],
            activity=SourceActivity(facet, ActivityFacet("observed", "observed", "Observed")),
            narration=SourceNarration(body=item["body"]),
        )


def observations(events: list, noise: dict, *, repeats: int, day_step: int) -> Iterator[tuple[str, str, int, str]]:
    yield from events
    for source, snippets in noise.items():
        for index in range(repeats):
            snippet = snippets[index % len(snippets)]
            yield source, f"{source}-{index}", 2 + index * day_step, f"{snippet} ({index + 1})"


async def sync_sources(
    root: Path, memory: UnifiedMemoryStore, store: SourceStore, records: list[tuple[str, str, int, str]],
) -> dict[str, str]:
    gateway = SourceIngestionGateway(
        event_bus=SimpleNamespace(publish=AsyncMock(return_value=True)),
        memory_committer=SourceEventCommitter(unified_memory=memory),
    )
    ingestor = SourceBatchIngestor(store=store, gateway=gateway)
    boundary = await gateway.capture_ingestion_boundary()
    now = int(time.time())
    event_ids = {}
    for kind in dict.fromkeys(source for source, _, _, _ in records):
        owner = PluginConnection(connection_id=f"personal-{kind}", plugin_id=kind, display_name=kind, enabled=True)
        source = FixtureSource()
        source.source_id = source.source_type = kind
        source.bind_plugin_context(
            connection=owner,
            context=PluginContext(owner, root / kind / "state", root / kind / "resources", None),
        )
        changes = [
            SourceChange(object_id=key, version="v1", occurred_at=now - age * DAY, payload={"id": key, "body": body})
            for source_type, key, age, body in records if source_type == kind
        ]
        checkpoint = await store.checkpoint(owner, source.source_id, kind)
        pending = await store.stage_batch(owner, checkpoint, SourceChangeBatch(changes=changes, next_cursor="end"))
        await ingestor.ingest(
            connection=owner, source=source, pending=pending, boundary=boundary,
            rule_revision="fixture-v1", allowed_edge_whitelist=[],
        )
        for change in changes:
            revision = await store.version(checkpoint, change)
            receipt = revision["receipt"]
            assert receipt["outcome"] == "persisted"
            event_ids[change.object_id] = receipt["event_id"]
    return event_ids


def assert_source(finding: dict, source: str, key: str, event_id: str, answer: str) -> None:
    assert finding["memory_ref"] == event_id
    assert answer in finding["statement"]
    ref = finding["source_ref"]
    assert (ref["connection_id"], ref["source_id"], ref["object_id"], ref["version"], ref["event_id"]) == (
        f"personal-{source}", source, key, "v1", event_id,
    )


async def report_holdout(
    questions: list, event_ids: dict[str, str], records: list[tuple[str, str, int, str]],
    query: Callable[..., Awaitable[dict[str, Any]]], model_name: str | None, *, label: str, probe: StageCapture,
) -> dict[str, dict[str, int]]:
    originals = {key: (source, body) for source, key, _, body in records}
    ranks: dict[str, dict[str, int | None]] = {}
    stages = {}
    for group, question, key in questions:
        time_filter = {"time_range": {"relative": "7d"}} if group == "recent_window" else {}
        probe.clear()
        recall = await query(question, measure=True, **time_filter)
        findings = recall["findings"][:LIMIT]
        expected_id = event_ids[key]
        position = None
        for rank, finding in enumerate(findings, start=1):
            if finding.get("memory_ref") == expected_id:
                source, body = originals[key]
                assert_source(finding, source, key, expected_id, body)
                position = rank
                break
        group_ranks = ranks.setdefault(group, {})
        assert key not in group_ranks, f"Duplicate holdout case: {group}/{key}"
        group_ranks[key] = position
        stages[f"{group}/{key}"] = {
            **probe.ranks(expected_id), "tool": position, "returned": len(findings),
            "answerability": recall["answerability"],
        }
    totals = {
        group: {"cases": len(items), "top_1": sum(rank == 1 for rank in items.values()),
                "top_5": sum(rank is not None for rank in items.values())}
        for group, items in ranks.items()
    }
    print(label, json.dumps({"embedding": model_name, "events": len(event_ids),
                             "groups": totals, "ranks_at_5": ranks, "stages": stages}))
    return totals


def configure_local_models(monkeypatch: pytest.MonkeyPatch) -> tuple[dict[str, Any], RetrievalConfig]:
    """Select installed managed assets without changing the user's model settings."""
    options: dict[str, Any] = {}
    retrieval = RetrievalConfig()
    model_dir = os.environ.get("MAGI_EVAL_LOCAL_EMBEDDING_DIR")
    variant = os.environ.get("MAGI_EVAL_EMBEDDING_VARIANT")
    assert model_dir or not variant, "An embedding variant requires an embedding directory"
    if model_dir:
        assets = Path(model_dir).resolve(strict=True)
        meta = get_local_embedding_registry().get(assets.name)
        assert meta is not None, "Supply an installed Magi managed embedding directory"
        assert not variant or variant in meta.variants, f"Unknown embedding variant {variant}"
        assert resolve_variant_path(assets, meta, override=variant), "Missing selected embedding variant"
        paths = get_runtime_paths()
        model_directory = paths.managed_embedding_model_dir
        monkeypatch.setattr(paths, "managed_embedding_model_dir",
                            lambda name: assets if name == assets.name else model_directory(name))
        config = get_config().model_copy(deep=True)
        config.agent.memory.embedding.mode = EmbeddingMode.LOCAL
        config.agent.memory.embedding.local.model_source = LocalEmbeddingModelSource.MANAGED
        config.agent.memory.embedding.local.managed_model_id = assets.name
        config.agent.memory.embedding.local.variant = variant
        monkeypatch.setattr("magi.memory.embedding.embedding_service.get_config", lambda: config)
        options.update(embedding_service=MemoryEmbeddingService(None), tuning=MemoryStoreTuning(async_embeddings=False))

    reranker_dir = os.environ.get("MAGI_EVAL_LOCAL_RERANKER_DIR")
    reranker_variant = os.environ.get("MAGI_EVAL_RERANKER_VARIANT")
    assert reranker_dir or not reranker_variant, "A reranker variant requires a reranker directory"
    if reranker_dir:
        directory = Path(reranker_dir).resolve(strict=True)
        encoder = get_cross_encoder_registry().get(directory.name)
        assert encoder is not None, "Supply an installed Magi managed reranker directory"
        assert not reranker_variant or reranker_variant in encoder.variants, f"Unknown reranker variant {reranker_variant}"
        assert resolve_variant_path(directory, encoder, override=reranker_variant), "Missing selected reranker variant"
        retrieval.cross_encoder_enabled = True
        retrieval.cross_encoder_model_id = directory.name
        retrieval.cross_encoder_variant = resolve_variant_name(encoder, override=reranker_variant)
        original_dir = RuntimePaths.managed_reranker_model_dir
        monkeypatch.setattr(RuntimePaths, "managed_reranker_model_dir",
                            lambda paths, name: directory if name == directory.name else original_dir(paths, name))
        rerank = CrossEncoderReranker.rerank

        async def checked_rerank(self: CrossEncoderReranker, **kwargs: Any) -> list[dict[str, Any]]:
            results = await rerank(self, **kwargs)
            if kwargs["layer"] == "L1" and results and results[0].get("reranker_backend") != "cross_encoder":
                reason = results[0].get("retrieval_trace", {}).get("cross_encoder_skipped")
                if reason != "unsupported_query_script" or encoder.languages != ["en"] or kwargs["query"].isascii():
                    pytest.fail("Requested cross-encoder fell back to heuristic scoring")
            return results

        monkeypatch.setattr(CrossEncoderReranker, "rerank", checked_rerank)
    return options, retrieval


@pytest.mark.asyncio
async def test_cross_month_passive_recall(tmp_path, monkeypatch):
    shared_db = str(tmp_path / "memory.db")
    await apply_memory_shared_schema(shared_db)
    options, retrieval = configure_local_models(monkeypatch)
    options.update(memory_db_path=shared_db, l1_db_path=str(tmp_path / "l1.db"), persist_dir=str(tmp_path / "memory"))
    model_dir = os.environ.get("MAGI_EVAL_LOCAL_EMBEDDING_DIR")
    memory = build_memory_store(**options)
    store = SourceStore(tmp_path / "sources.db")
    context = ToolExecutionContext(
        agent_id="journey", env_vars={"user_id": "local_user"}, capabilities=build_tool_capabilities(),
    )
    holdout = os.environ.get("MAGI_EVAL_PASSIVE_HOLDOUT") == "1"
    filename = "passive_recall_holdout.json" if holdout else "passive_recall.json"
    cases = json.loads((FIXTURES / filename).read_text(encoding="utf-8"))
    records = list(observations(
        cases["events" if holdout else "observations"], cases["noise"],
        repeats=24 if holdout else 15, day_step=1 if holdout else 5,
    ))
    source_by_key = {key: source for source, key, _, _ in records}

    durations = []
    response_sizes = []

    async def query_recall(question: str, *, measure: bool = False, **params: Any) -> dict[str, Any]:
        start = time.perf_counter()
        with explicit_owner_read():
            result = await invoke_tool(MemoryQueryTool(), {"query": question, "limit": LIMIT, **params}, context)
        assert result.success, result.error
        if measure:
            durations.append((time.perf_counter() - start) * 1000)
            encoded = json.dumps(result.data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            response_sizes.append(len(encoded))
        return result.data["recall"]

    async def query(question: str, **params: Any) -> list[dict]:
        return (await query_recall(question, **params))["findings"]

    def runtime():
        return get_container().override_providers(
            unified_memory=memory,
            hybrid_retrieval_service=HybridRetrievalService(memory, config=retrieval),
            runtime_bootstrap_context=SimpleNamespace(plugins=SimpleNamespace(source_store=store)),
            source_registry=SourceRegistry(),
            plugin_manager=SimpleNamespace(connection_store={}),
            plugin_projection_service=PluginProjectionService(iter_loaded_plugins=tuple),
        )

    try:
        await memory.initialize()
        sync_start = time.perf_counter()
        event_ids = await sync_sources(tmp_path, memory, store, records)
        ingest_seconds = time.perf_counter() - sync_start
        assert event_ids.keys() == source_by_key.keys()
        if model_dir:
            vectors = await memory.l1.get_event_vectors(list(event_ids.values()))
            assert set(vectors) == set(event_ids.values()), "The local model must index the complete corpus"
        reports = {}
        paraphrase_ranks = {}
        with runtime():
            if holdout:
                probe = StageCapture()
                probe.install(monkeypatch)
                model_name = Path(model_dir).name if model_dir else None
                primary = await report_holdout(
                    cases["questions"], event_ids, records, query_recall, model_name, label="PASSIVE_HOLDOUT", probe=probe,
                )
                updates = json.loads((FIXTURES / "passive_recall_updates.json").read_text())
                revised_ids = await sync_sources(tmp_path, memory, store, updates["events"])
                assert len(revised_ids) == len(updates["events"])
                if model_dir:
                    assert set(await memory.l1.get_event_vectors(list(revised_ids.values()))) == set(revised_ids.values())
                revised = await report_holdout(
                    updates["questions"], event_ids | revised_ids, updates["events"], query_recall, model_name,
                    label="PASSIVE_UPDATES", probe=probe,
                )
                warm = sorted(durations[1:])
                variant = resolve_variant_name(
                    get_local_embedding_registry().get(model_name), override=os.environ.get("MAGI_EVAL_EMBEDDING_VARIANT")
                ) if model_name else None
                print("PASSIVE_TIMING", json.dumps({
                    "embedding": model_name, "embedding_variant": variant,
                    "reranker": retrieval.cross_encoder_model_id, "reranker_variant": retrieval.cross_encoder_variant,
                    "ingest_seconds": round(ingest_seconds, 2), "first_tool_ms": round(durations[0], 1),
                    "warm_queries": len(warm), "warm_tool_p50_ms": round(median(warm), 1),
                    "warm_tool_p95_ms": round(warm[(95 * len(warm) - 1) // 100], 1),
                    "median_result_bytes": median(response_sizes),
                }))
                if model_name == "bge-small-zh-v1.5" and variant == "fp16" and not retrieval.cross_encoder_enabled:
                    assert primary["old"]["top_5"] == 8 and primary["old"]["top_1"] >= 6, primary
                    for group in ("recent", "recent_window", "exact"):
                        assert primary[group]["top_1"] == primary[group]["cases"], primary
                    for metrics in revised.values():
                        assert metrics["top_1"] == metrics["cases"], revised
                return
            for group in ("questions", "paraphrases"):
                group_cases = cases[group]
                product_complete = baseline_complete = vector_complete = 0
                for case in group_cases:
                    question = case["question"]
                    evidence = case["evidence"]
                    gold = {event_ids[key] for key in evidence}
                    lexical = await memory.l1.bm25_search(question, user_id="local_user", limit=LIMIT)
                    baseline_complete += gold.issubset(event_id for event_id, _ in lexical)

                    findings = (await query(question, measure=True))[:LIMIT]
                    if model_dir:
                        hits = await memory.l1.vector_search(query=question, user_id="local_user", limit=LIMIT)
                        assert hits, "Local vector lookup returned no candidates"
                        vector_ids = [hit.entity_id.partition("::")[0] for hit in hits]
                        vector_complete += gold.issubset(vector_ids)
                        if group == "paraphrases":
                            for key in evidence:
                                event_id = event_ids[key]
                                ranking = {"vector": vector_ids, "bm25": [eid for eid, _ in lexical],
                                           "tool": [item.get("memory_ref") for item in findings]}
                                paraphrase_ranks[key] = {
                                    method: ids.index(event_id) + 1 if event_id in ids else None
                                    for method, ids in ranking.items()
                                }
                    by_id = {item.get("memory_ref"): item for item in findings}
                    for key, answer in evidence.items():
                        event_id = event_ids[key]
                        if event_id in by_id:
                            assert_source(by_id[event_id], source_by_key[key], key, event_id, answer)
                    product_complete += gold.issubset(by_id)
                    if group == "questions" and not model_dir:
                        assert gold.issubset(by_id), question
                reports[group] = {"cases": len(group_cases), "memory_query_complete": product_complete,
                                  "bm25_complete": baseline_complete}
                if model_dir:
                    reports[group]["vector_complete"] = vector_complete

            old_id = event_ids["rail-guide"]
            old_event = await memory.l1.get_active_event(old_id)
            timestamp = old_event["timestamp"]
            await memory.l3.upsert_candidate(
                candidate=L3Candidate(
                    summary_type="temporal", summary_category="day", content="Trip preparation notes were reviewed.",
                    source_event_ids=[old_id],
                ),
                summary_overrides={"period_start": timestamp - 1, "period_end": timestamp + 1},
            )
            cleanup = await memory.cleanup_l1_data()
            assert cleanup["archived_events"] == 1
            assert await memory.l1.get_active_event(old_id) is None
            with patch.object(memory.archives, "search", wraps=memory.archives.search) as search:
                active = await query("Foxglove quartet rehearsal")
                assert any(item.get("memory_ref") == event_ids["string-rehearsal"] for item in active)
                assert not any(call.kwargs.get("match_l1_text") for call in search.await_args_list)
            question = "Where do cyclists board the night ferry?"
            window = {"start": timestamp - 600, "end": timestamp + 600}
            undated = await query(question)
            undated_match = any(item.get("memory_ref") == old_id for item in undated[:LIMIT])
            assert undated_match, "Recent partial matches must not hide an archived original"
            original = next(item for item in undated[:LIMIT] if item.get("memory_ref") == old_id)
            assert_source(original, "browser", "rail-guide", old_id, "Juniper Pier")
            lexical = await memory.l1.bm25_search(question, user_id="local_user", limit=LIMIT)
            assert old_id not in {event_id for event_id, _ in lexical}
            for params in ({"time_range": window}, {"read_event_id": old_id}):
                retained = await query(question, **params)
                original = next(item for item in retained if item.get("memory_ref") == old_id)
                assert_source(original, "browser", "rail-guide", old_id, "Juniper Pier")
            await memory.forget_source_event(old_id)

        await memory.shutdown()
        memory = build_memory_store(**options)
        await memory.initialize()
        with runtime():
            assert not await query(question, read_event_id=old_id)
            after_forget = await query(question, time_range=window)
            assert all(item.get("memory_ref") != old_id and "Juniper Pier" not in item["statement"]
                       for item in after_forget)
            assert all(item.get("memory_ref") != old_id and "Juniper Pier" not in item["statement"]
                       for item in await query(question))
            control_id = event_ids["kiln-class"]
            control = await query("青陶烧制工作坊在哪间教室？", read_event_id=control_id)
            assert_source(control[0], "calendar", "kiln-class", control_id, "北仓教室")
            print("PASSIVE_RECALL", json.dumps({
                "embedding": Path(model_dir).name if model_dir else None, "paraphrase_ranks_at_5": paraphrase_ranks,
                "source_events": len(event_ids), "limit": LIMIT, "median_tool_ms": round(median(durations), 1),
                "median_result_bytes": median(response_sizes), "ingest_seconds": round(ingest_seconds, 2), **reports,
                "archived": {"undated_in_top_five": undated_match, "dated": True, "opened": True,
                             "forgotten_on_restart": True},
            }))
    finally:
        await memory.shutdown()


@pytest.mark.asyncio
async def test_fact_feedback_and_verbatim_verification_through_tool(tmp_path):
    """Use provider fixtures to exercise the full SDK -> storage -> recall tool boundary."""
    shared_db = str(tmp_path / "memory.db")
    await apply_memory_shared_schema(shared_db)
    memory = build_memory_store(
        memory_db_path=shared_db, l1_db_path=str(tmp_path / "l1.db"), persist_dir=str(tmp_path / "memory"),
    )
    store = SourceStore(tmp_path / "sources.db")
    context = ToolExecutionContext(
        agent_id="journey", env_vars={"user_id": "local_user"}, capabilities=build_tool_capabilities(),
    )
    question = "Where was I supposed to take my string instrument for repairs?"
    evidence = "A luthier appointment at Ember Arcade."
    verdicts = iter(["related", "invalid", "detail", "missing"])
    calls = []

    async def chat(**kwargs):
        kind = kwargs["event_context"]["request_kind"]
        calls.append(kind)
        content = kwargs["messages"][0]["content"]
        if kind == "memory:hybrid_query_expansion":
            assert content == question
            return json.dumps({"queries": ["luthier appointment"]})
        assert kind == "memory:grounding_filter"
        candidate = next(row for row in json.loads(content)["candidates"] if evidence in row["content"])
        index = candidate["idx"]
        verdict = next(verdicts)
        if verdict == "invalid":
            return json.dumps({"keep": [index], "support": [{"idx": index, "quote": candidate["content"]}]})
        return json.dumps({
            "complete": verdict != "related", "usable": False,
            "support": [{
                "idx": index, "slot": 1, "format": "text",
                "value": "Invented address" if verdict == "missing" else "Ember Arcade",
                "relation": "context" if verdict == "related" else "direct",
            }],
        })

    try:
        await memory.initialize(start_projection_workers=False)
        ids = await sync_sources(tmp_path, memory, store, [("calendar", "repair", 55, evidence)])
        config = RetrievalConfig(intent_decider_llm_enabled=False, grounding_filter_min_candidates=1)
        service = HybridRetrievalService(memory, config=config, llm_provider_bridge=SimpleNamespace(chat=chat))
        with get_container().override_providers(
            unified_memory=memory, hybrid_retrieval_service=service,
            runtime_bootstrap_context=SimpleNamespace(plugins=SimpleNamespace(source_store=store)),
            source_registry=SourceRegistry(), plugin_manager=SimpleNamespace(connection_store={}),
            plugin_projection_service=PluginProjectionService(iter_loaded_plugins=tuple),
        ):
            for expected, strategy in [
                ("partial", "qualify"), ("unreviewed", None),
                ("sufficient", "answer"), ("partial", "abstain"),
            ]:
                with explicit_owner_read():
                    result = await invoke_tool(MemoryQueryTool(), {"query": question, "limit": 1}, context)
                assert result.success, result.error
                recall = result.data["recall"]
                assert calls == ["memory:hybrid_query_expansion", "memory:grounding_filter"]
                calls.clear()
                assert_source(recall["findings"][0], "calendar", "repair", ids["repair"], evidence)
                assert recall["answerability"] == expected, recall
                assert "support_spans" not in str(recall)
                if strategy:
                    guidance = recall["answering_hints"]["fact_guidance"]
                    assert guidance["strategy"] == strategy
                    if strategy == "answer":
                        assert guidance["facts"][0]["memory_ref"] == ids["repair"]
                        assert evidence in guidance["facts"][0]["quote"]
                    elif strategy == "qualify":
                        assert guidance["facts"][0]["support"] == "contextual"
                        assert not guidance["usable"]
                    else:
                        assert not guidance["facts"] and "Invented address" not in str(recall)
    finally:
        await memory.shutdown()


@pytest.mark.asyncio
@pytest.mark.parametrize("context_kind", ["none", "withdrawn", "over_budget", "private"])
async def test_review_and_action_share_the_released_owner_original(tmp_path, context_kind, monkeypatch):
    """Exercise the full chat projection and tool window with only the model response controlled."""
    from magi.agent.execution.evidence import ToolExecutionEvidence
    from magi.agent.execution.function_calling.postprocessor import FunctionCallingPostprocessor
    from magi.agent.execution.function_calling.types import ToolCallResult
    from magi.agent.execution.memory_proposal import input_sources
    from magi.chat.projector import ChatProjector
    from magi.memory.event_translation import translate

    shared_db = str(tmp_path / "memory.db")
    await apply_memory_shared_schema(shared_db)
    memory = build_memory_store(
        memory_db_path=shared_db, l1_db_path=str(tmp_path / "l1.db"), persist_dir=str(tmp_path / "memory"),
    )
    task = "Copy my confirmed West Pier reference into a note."
    statement = "My reference for West Pier is Z-19."
    qualification = "That one isn't valid anymore."
    if context_kind == "private":
        from magi.config.memory_models import PrivacyFilterSettings

        qualification += " See https://private.invalid/revoked"
        settings = PrivacyFilterSettings(blocked_domain_patterns=["private.invalid"])
        monkeypatch.setattr("magi.memory.privacy_filter.resolve_privacy_filter_settings", lambda *_: settings)
        monkeypatch.setattr("magi.memory.hybrid_retrieval.model_egress.is_active_chat_llm_local", lambda: False)
    if context_kind == "over_budget":
        qualification += " More detail." * 400
    prompts = []
    ids = []

    async def capture(event):
        ids.append((await memory.ingest_event(translate(event)))["event_id"])
        return True

    async def chat(**kwargs):
        payload = json.loads(kwargs["messages"][0]["content"])
        prompts.append(payload)
        return json.dumps({
            "complete": True, "usable": not payload.get("owner_context"),
            "support": [{"idx": 1, "slot": 1, "value": "Z-19", "format": "identifier", "relation": "direct"}],
        })

    try:
        await memory.initialize(start_workers=False)
        projector = ChatProjector(event_bus=SimpleNamespace(publish=capture))
        messages = [("old", statement), ("other", "Keep this separate.")]
        if context_kind != "none":
            messages.append(("old", qualification))
        for i, (session, content) in enumerate(messages):
            await projector.project_user_message(
                standalone_text=True,
                message_id=f"m{i}", user_id="local_user", session_id=session, turn_id=f"turn{i}",
                content=content, created_at_ms=int((time.time() - 200 + i * 10) * 1000),
            )
        service = HybridRetrievalService(
            memory, config=RetrievalConfig(intent_decider_llm_enabled=False, query_expansion_enabled=False),
            llm_provider_bridge=SimpleNamespace(chat=chat),
        )
        context = ToolExecutionContext(
            agent_id="journey", env_vars={"user_id": "local_user", "current_user_text": task},
            capabilities=build_tool_capabilities(),
        )
        with explicit_owner_read(), get_container().override_providers(
            unified_memory=memory, hybrid_retrieval_service=service,
            runtime_bootstrap_context=SimpleNamespace(plugins=SimpleNamespace(source_store=SourceStore(tmp_path / "sources.db"))),
            source_registry=SourceRegistry(), plugin_manager=SimpleNamespace(connection_store={}),
            plugin_projection_service=PluginProjectionService(iter_loaded_plugins=tuple),
        ):
            result = await invoke_tool(
                MemoryQueryTool(), {"query": "West Pier reference", "query_mode": "exact_fact"}, context,
            )
        assert result.success, result.error
        (prompt,) = prompts
        assert prompt["query"] == task
        assert [c["content"] for c in prompt["candidates"]] == [statement]
        neighbors = prompt.get("owner_context", [])
        assert [c["content"] for c in neighbors] == ([qualification] if context_kind == "withdrawn" else [])
        assert all(c["near"] == [1] and "idx" not in c for c in neighbors)
        call = ToolCallResult("recall", "memory_query", result.success, data=result.data)
        observation = FunctionCallingPostprocessor().project_tool_result("memory_query", call, evidence_ref="read")
        assert qualification not in str(observation.message)
        record = ToolExecutionEvidence(
            tool_name="memory_query", success=True, effect_class="read_only", replay_policy="read_only",
            result=result.data, released_records=observation.released_records,
        )
        assert input_sources([record], 0) == (sorted(["owner", ids[0]]) if context_kind == "none" else ["owner"])
    finally:
        await memory.shutdown()
