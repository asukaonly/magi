"""Measure offline source recall through the memory_query tool used in chat."""

from __future__ import annotations

import json
import time
from pathlib import Path
from statistics import median
from types import SimpleNamespace
from typing import Any, Iterator
from unittest.mock import AsyncMock

import pytest
from magi_plugin_sdk.context import PluginContext
from magi_plugin_sdk.runtime import PluginConnection, SourceChange, SourceChangeBatch
from magi_plugin_sdk.sources import ActivityFacet, Source, SourceActivity, SourceNarration, SourceOutput

from _shared.memory_schema import apply_memory_shared_schema
from _shared.memory_stores import build_memory_store
from magi.awareness.ingestion_gateway import SourceIngestionGateway
from magi.awareness.source_ingestion import SourceBatchIngestor
from magi.awareness.source_store import SourceStore
from magi.bootstrap.tool_capabilities import build_tool_capabilities
from magi.core.container import get_container
from magi.memory.hybrid_retrieval.service import HybridRetrievalService
from magi.memory.l3.models import L3Candidate
from magi.memory.source_ingestion import SourceEventCommitter
from magi.memory.unified_store import UnifiedMemoryStore
from magi.plugins.projections import PluginProjectionService
from magi.plugins.sources import SourceRegistry
from magi.tools.builtin.memory_query_tool import MemoryQueryTool
from magi.tools.schema import ToolExecutionContext


CASES = json.loads((Path(__file__).parent / "fixtures" / "passive_recall.json").read_text(encoding="utf-8"))
DAY = 86400
LIMIT = 5


class FixtureSource(Source):
    async def build_output(self, item: dict[str, Any]) -> SourceOutput:
        facet = ActivityFacet(self.source_type, self.source_type, self.source_type)
        return self._build_output(
            source_item_id=item["id"],
            activity=SourceActivity(facet, ActivityFacet("observed", "observed", "Observed")),
            narration=SourceNarration(body=item["body"]),
        )


def observations() -> Iterator[tuple[str, str, int, str]]:
    yield from CASES["observations"]
    for source, snippets in CASES["noise"].items():
        for index in range(15):
            snippet = snippets[index % len(snippets)]
            yield source, f"{source}-{index}", 2 + index * 5, f"{snippet} ({index + 1})"


async def sync_sources(root: Path, memory: UnifiedMemoryStore, store: SourceStore) -> dict[str, str]:
    gateway = SourceIngestionGateway(
        event_bus=SimpleNamespace(publish=AsyncMock(return_value=True)),
        memory_committer=SourceEventCommitter(unified_memory=memory),
    )
    ingestor = SourceBatchIngestor(store=store, gateway=gateway)
    boundary = await gateway.capture_ingestion_boundary()
    now = int(time.time())
    event_ids = {}
    for kind in CASES["noise"]:
        owner = PluginConnection(connection_id=f"personal-{kind}", plugin_id=kind, display_name=kind, enabled=True)
        source = FixtureSource()
        source.source_id = source.source_type = kind
        source.bind_plugin_context(
            connection=owner,
            context=PluginContext(owner, root / kind / "state", root / kind / "resources", None),
        )
        changes = [
            SourceChange(object_id=key, version="v1", occurred_at=now - age * DAY, payload={"id": key, "body": body})
            for source_type, key, age, body in observations() if source_type == kind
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


@pytest.mark.asyncio
async def test_cross_month_passive_recall(tmp_path):
    shared_db = str(tmp_path / "memory.db")
    await apply_memory_shared_schema(shared_db)
    options = dict(memory_db_path=shared_db, l1_db_path=str(tmp_path / "l1.db"), persist_dir=str(tmp_path / "memory"))
    memory = build_memory_store(**options)
    store = SourceStore(tmp_path / "sources.db")
    context = ToolExecutionContext(
        agent_id="journey", env_vars={"user_id": "local_user"}, capabilities=build_tool_capabilities(),
    )
    source_by_key = {key: source for source, key, _, _ in observations()}

    durations = []
    response_sizes = []

    async def query(question: str, *, measure: bool = False, **params: Any) -> list[dict]:
        start = time.perf_counter()
        result = await MemoryQueryTool().execute({"query": question, "limit": LIMIT, **params}, context)
        assert result.success, result.error
        if measure:
            durations.append((time.perf_counter() - start) * 1000)
            encoded = json.dumps(result.data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            response_sizes.append(len(encoded))
        return result.data["recall"]["findings"]

    def runtime():
        return get_container().override_providers(
            unified_memory=memory,
            hybrid_retrieval_service=HybridRetrievalService(memory),
            runtime_bootstrap_context=SimpleNamespace(plugins=SimpleNamespace(source_store=store)),
            source_registry=SourceRegistry(),
            plugin_manager=SimpleNamespace(connection_store={}),
            plugin_projection_service=PluginProjectionService(iter_loaded_plugins=tuple),
        )

    try:
        await memory.initialize()
        sync_start = time.perf_counter()
        event_ids = await sync_sources(tmp_path, memory, store)
        ingest_seconds = time.perf_counter() - sync_start
        assert event_ids.keys() == source_by_key.keys()
        reports = {}
        with runtime():
            for group in ("questions", "paraphrases"):
                cases = CASES[group]
                product_complete = baseline_complete = 0
                for case in cases:
                    question = case["question"]
                    evidence = case["evidence"]
                    gold = {event_ids[key] for key in evidence}
                    lexical = await memory.l1.bm25_search(question, user_id="local_user", limit=LIMIT)
                    baseline_complete += gold.issubset(event_id for event_id, _ in lexical)

                    findings = (await query(question, measure=True))[:LIMIT]
                    by_id = {item.get("memory_ref"): item for item in findings}
                    for key, answer in evidence.items():
                        event_id = event_ids[key]
                        if event_id in by_id:
                            assert_source(by_id[event_id], source_by_key[key], key, event_id, answer)
                    product_complete += gold.issubset(by_id)
                    if group == "questions":
                        assert gold.issubset(by_id), question
                reports[group] = {"cases": len(cases), "memory_query_complete": product_complete,
                                  "bm25_complete": baseline_complete}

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
            question = "Where do cyclists board the night ferry?"
            window = {"start": timestamp - 600, "end": timestamp + 600}
            undated = await query(question)
            undated_match = any(item.get("memory_ref") == old_id for item in undated[:LIMIT])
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
            control_id = event_ids["kiln-class"]
            control = await query("青陶烧制工作坊在哪间教室？", read_event_id=control_id)
            assert_source(control[0], "calendar", "kiln-class", control_id, "北仓教室")
            print("PASSIVE_RECALL", json.dumps({
                "source_events": len(event_ids), "limit": LIMIT, "median_tool_ms": round(median(durations), 1),
                "median_result_bytes": median(response_sizes), "ingest_seconds": round(ingest_seconds, 2), **reports,
                "archived": {"undated_in_top_five": undated_match, "dated": True, "opened": True,
                             "forgotten_on_restart": True},
            }))
    finally:
        await memory.shutdown()
